import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from service.bulk_import import jobs
from service.bulk_import.base import ERROR, NEW, Outcome
from service.bulk_import.simple_importers import VocabularyImporter


class FakeImporter(VocabularyImporter):
    """Every word is new, except that "bad" is refused and "crash" breaks the batch."""
    def process(self, session, rows):
        if any(cells["cn"] == "crash" for _, cells in rows):
            raise RuntimeError("boom")
        return [Outcome(row, cells["cn"], ERROR, error="no") if cells["cn"] == "bad"
                else Outcome(row, cells["cn"], NEW) for row, cells in rows]


class InlineThread:
    def __init__(self, target, daemon):
        self.start = target


@pytest.fixture
def session(monkeypatch):
    session = MagicMock()
    monkeypatch.setattr(jobs, "SessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(jobs, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(jobs, "BATCH_ROWS", 2)
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs.threading, "Thread", InlineThread)
    monkeypatch.setitem(jobs.IMPORTERS, "vocabulary", FakeImporter)
    return session


def _upload(*words, user_id=1):
    return jobs.create_job("vocabulary", user_id, "a.csv", "\n".join(["cn", *words]).encode())


def _job(user_id=1):
    return next(job for job in jobs._jobs.values() if job.user_id == user_id)


def test_check_writes_nothing_then_save_commits_each_batch(session):
    created = _upload("a", "b", "bad", "c", "d")
    job = _job()
    assert job.to_dict()["counts"] == {"new": 4, "update": 0, "unchanged": 0, "error": 1}
    assert job.to_dict()["errors"] == [{"row": 4, "key": "bad", "error": "no"}]
    assert job.status == "ready" and created["id"] == job.id
    session.commit.assert_not_called()

    jobs.save_job(job)
    assert job.status == "done" and job.processed == 5
    assert session.commit.call_count == 3


def test_failure_while_saving_keeps_earlier_batches(session):
    _upload("a", "b", "c")
    job = _job()
    session.commit.side_effect = [None, RuntimeError("lost connection")]
    jobs.save_job(job)
    assert job.status == "failed" and "after 2 of 3 rows" in job.message
    session.rollback.assert_called()


def test_failed_check(session):
    _upload("crash")
    assert _job().status == "failed"
    with pytest.raises(jobs.ImportJobError):
        jobs.save_job(_job())


def test_one_import_at_a_time_and_no_double_save(session):
    _upload("a")
    _job().status = "saving"
    for call in (lambda: _upload("b", user_id=2), lambda: jobs.save_job(_job())):
        with pytest.raises(jobs.ImportJobError) as exc:
            call()
        assert exc.value.status_code == 409


def test_nothing_to_save(session):
    _upload("bad")
    with pytest.raises(jobs.ImportJobError) as exc:
        jobs.save_job(_job())
    assert exc.value.status_code == 400


def test_jobs_are_private_and_replaced(session):
    first = _upload("a")["id"]
    with pytest.raises(jobs.ImportJobError):
        jobs.find_job(first, 2)
    _upload("b")
    with pytest.raises(jobs.ImportJobError):
        jobs.find_job(first, 1)


def test_batches_keep_groups_whole(monkeypatch):
    monkeypatch.setattr(jobs, "BATCH_ROWS", 3)
    rows = list(enumerate([{"cn": c} for c in "aabbbcda"], start=2))
    batches = jobs.make_batches(VocabularyImporter(), rows)
    assert ["".join(cells["cn"] for _, cells in batch) for batch in batches] == ["aaa", "bbb", "cd"]
