"""
service/bulk_import/jobs.py
----------------------------
Runs an import without holding up the site.

    upload -> "checking" (preview, writes nothing) -> "ready" -> "saving" -> "done"

One eventlet worker serves every request, so nothing here may keep the CPU for long: the
file is parsed in a real thread, and the rows are handled in small batches, each in its own
short transaction, with a pause after it in which other requests run. One import runs at a
time. Jobs live in memory: a restart drops them, and what was already saved stays saved
(uploading the same file again finishes the rest).
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import asdict

from entity.database import SessionLocal
from service.bulk_import.base import ERROR, NEW, UNCHANGED, UPDATE, Importer
from service.bulk_import.grammar_context_importer import GrammarContextImporter
from service.bulk_import.grammar_importer import GrammarImporter
from service.bulk_import.lesson_importer import LessonImporter
from service.bulk_import.parser import ParsedFile, parse_file
from service.bulk_import.simple_importers import TranslationImporter, VocabularyImporter

IMPORTERS: dict[str, type[Importer]] = {
    "vocabulary": VocabularyImporter,
    "lesson": LessonImporter,
    "grammar": GrammarImporter,
    "grammar_context": GrammarContextImporter,
    "translation": TranslationImporter,
}

BATCH_ROWS = 100
PAUSE_SECONDS = 0.02
JOB_TTL_SECONDS = 60 * 60
MAX_LISTED_ERRORS = 200
MAX_LISTED_CHANGES = 50
_MAX_SHOWN_CHARS = 200

CHECKING, READY, SAVING, DONE, FAILED = "checking", "ready", "saving", "done", "failed"

_jobs: dict[str, "Job"] = {}
_lock = threading.Lock()


class ImportJobError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def run_blocking(function, *args):
    """Run CPU-heavy work in a real thread under eventlet, so other requests go on."""
    try:
        from eventlet import patcher, tpool
        if patcher.is_monkey_patched("thread"):
            return tpool.execute(function, *args)
    except ImportError:
        pass
    return function(*args)


def _short(value):
    if isinstance(value, list):
        value = " | ".join(map(str, value))
    if isinstance(value, str) and len(value) > _MAX_SHOWN_CHARS:
        return value[:_MAX_SHOWN_CHARS] + "…"
    return value


def make_batches(importer: Importer, rows: list) -> list[list]:
    """Batches of about BATCH_ROWS rows; rows that belong together are never split."""
    groups: dict[str, list] = {}
    for number, cells in rows:
        # Rows without a group stand alone.
        groups.setdefault(importer.group_key(cells) or f"\x00{number}", []).append((number, cells))
    batches: list[list] = [[]]
    for group in groups.values():
        if batches[-1] and len(batches[-1]) + len(group) > BATCH_ROWS:
            batches.append([])
        batches[-1].extend(group)
    return batches


class Job:
    def __init__(self, kind: str, user_id: int, filename: str, parsed: ParsedFile):
        self.id = secrets.token_urlsafe(16)
        self.kind = kind
        self.user_id = user_id
        self.filename = filename
        self.ignored_columns = parsed.ignored_columns
        self.total = len(parsed.rows)
        self.batches = make_batches(IMPORTERS[kind](), parsed.rows)
        self.touched_at = time.monotonic()
        self.message: str | None = None
        self._start(CHECKING)

    def _start(self, status: str) -> None:
        self.status = status
        self.processed = 0
        self.counts = {NEW: 0, UPDATE: 0, UNCHANGED: 0, ERROR: 0}
        self.errors: list[dict] = []
        self.changes: list[dict] = []

    @property
    def busy(self) -> bool:
        return self.status in (CHECKING, SAVING)

    def _tally(self, outcomes) -> None:
        for outcome in outcomes:
            self.counts[outcome.action] += 1
            if outcome.action == ERROR:
                if len(self.errors) < MAX_LISTED_ERRORS:
                    self.errors.append(
                        {"row": outcome.row, "key": outcome.key, "error": outcome.error})
            elif outcome.action == UPDATE and len(self.changes) < MAX_LISTED_CHANGES:
                shown = asdict(outcome)
                self.changes.append({
                    "row": shown["row"], "key": shown["key"],
                    "changes": {name: [_short(v) for v in pair]
                                for name, pair in shown["changes"].items()}})
        self.processed += len(outcomes)

    def _run_batch(self, importer: Importer, batch: list, save: bool) -> None:
        session = SessionLocal()
        try:
            outcomes = importer.process(session, batch)
            if save:
                session.flush()
                importer.after_flush(session)
                session.commit()
            else:
                session.rollback()
        except Exception:
            session.rollback()
            raise
        finally:
            SessionLocal.remove()
        self._tally(outcomes)

    def run(self) -> None:
        save = self.status == SAVING
        importer = IMPORTERS[self.kind]()
        try:
            for batch in self.batches:
                self._run_batch(importer, batch, save)
                self.touched_at = time.monotonic()
                time.sleep(PAUSE_SECONDS)
        except Exception as exc:
            print(f"Import {self.kind} failed after {self.processed} rows: {exc}")
            self.message = (
                f"Stopped after {self.processed} of {self.total} rows. What was saved stays "
                "saved: upload the file again to continue." if save
                else "The file could not be checked. Please try again.")
            self.batches = []
            self.status = FAILED
            return
        if save:
            self.batches = []
        self.status = DONE if save else READY

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "filename": self.filename,
            "status": self.status,
            "total": self.total,
            "processed": self.processed,
            "counts": dict(self.counts),
            "errors": list(self.errors),
            "changes": list(self.changes),
            "ignored_columns": self.ignored_columns,
            "message": self.message,
        }


def _begin(job: Job, status: str) -> None:
    job._start(status)
    threading.Thread(target=job.run, daemon=True).start()


def _refuse_if_busy() -> None:
    if any(job.busy for job in _jobs.values()):
        raise ImportJobError("Another import is running. Try again when it has finished.", 409)


def create_job(kind: str, user_id: int, filename: str, data: bytes) -> dict:
    """
    Parse the file and start checking its rows. Replaces the user's previous job.

    Raises:
        ImportFileError: the file cannot be read.
        ImportJobError(409): another import is running.
    """
    with _lock:
        _refuse_if_busy()
    importer = IMPORTERS[kind]
    parsed = run_blocking(
        parse_file, filename, data, importer.columns, importer.required, importer.sheet_name)
    job = Job(kind, user_id, filename, parsed)
    with _lock:
        _refuse_if_busy()
        expired = time.monotonic() - JOB_TTL_SECONDS
        for old in list(_jobs.values()):
            if old.user_id == user_id or old.touched_at < expired:
                del _jobs[old.id]
        _jobs[job.id] = job
        _begin(job, CHECKING)
    return job.to_dict()


def find_job(job_id: str, user_id: int) -> Job:
    """The user's own job. Raises ImportJobError(404) for anyone else's."""
    job = _jobs.get(job_id)
    if not job or job.user_id != user_id:
        raise ImportJobError("This import is no longer available. Upload the file again.", 404)
    return job


def save_job(job: Job) -> dict:
    """Start saving a checked file; rows with errors are left out."""
    with _lock:
        if job.status != READY:
            raise ImportJobError("This import is not ready to be saved.", 409)
        if not job.counts[NEW] + job.counts[UPDATE]:
            raise ImportJobError("There is nothing to save.", 400)
        _refuse_if_busy()
        _begin(job, SAVING)
    return job.to_dict()
