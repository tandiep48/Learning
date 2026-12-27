import os
import sys
import json
import re
import subprocess
import tempfile
import wave
import pandas as pd
from datetime import datetime
from flask import Blueprint, request, jsonify
from flask_login import login_required, current_user

# Add web_app directory to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from entity.learning.service import (
    get_unlearned_words_from_db,
    get_unsure_words_from_db,
    get_review_words_flat,
    get_recent_review_words,
)
from entity.record.service import (
    insert_learning_progress_batch,
    has_vocab_history,
)
from entity.vocabulary.service import (
    get_course_vocab,
    get_existing_vocab_words,
    get_vocabulary_by_words,
)
from entity.passage_vocabulary.service import get_passage_vocab
from entity.passage.service import get_passage_book_code, get_passage_content
from routes.auth.lesson_access import is_guest, lesson_access_error
from entity.progress.service import get_saved_books
from number_part import is_number_part, number_vocab_rows
from service.i18n_service import get_current_lang
from entity.user_saved_word.schemas import SavedWordBody
from entity.user_saved_word.service import (
    add_saved_word,
    remove_saved_word,
    get_saved_senses,
    get_user_saved_vocab,
    get_user_saved_vocab_by_book,
    get_user_saved_vocab_by_book_passages,
    UserSavedWordServiceError,
)
from routes.validation import parse_body, RequestValidationError
from routes.vocab.query_schemas import VocabSearchQuery, VocabReviewQuery, VocabTableQuery
from service.rate_limit import limiter, HEAVY_LIMIT


vocab_bp = Blueprint('vocab', __name__, url_prefix='/api/vocab')

SPEAKING_SCORE_THRESHOLD = int(os.getenv("SPEAKING_SCORE_THRESHOLD", "80"))
SPEAKING_MAX_AUDIO_BYTES = int(os.getenv("SPEAKING_MAX_AUDIO_BYTES", str(5 * 1024 * 1024)))
SPEAKING_SAMPLE_RATE = int(os.getenv("SPEAKING_SAMPLE_RATE", "16000"))
DEFAULT_VOSK_MODEL_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "models",
    "vosk-model-small-cn-0.22"
)
_SPEAKING_ASR_MODEL = None


def get_speaking_asr_model():
    global _SPEAKING_ASR_MODEL
    if _SPEAKING_ASR_MODEL is not None:
        return _SPEAKING_ASR_MODEL

    from vosk import Model

    model_path = os.getenv("VOSK_MODEL_PATH", DEFAULT_VOSK_MODEL_PATH)
    if not os.path.isdir(model_path):
        raise FileNotFoundError(
            f"Vosk model folder not found at {model_path}. "
            "Download a Chinese Vosk model and set VOSK_MODEL_PATH."
        )

    _SPEAKING_ASR_MODEL = Model(model_path)
    return _SPEAKING_ASR_MODEL


def convert_audio_to_vosk_wav(input_path):
    output_path = tempfile.NamedTemporaryFile(delete=False, suffix=".wav").name
    command = [
        "ffmpeg",
        "-y",
        "-i",
        input_path,
        "-ac",
        "1",
        "-ar",
        str(SPEAKING_SAMPLE_RATE),
        "-f",
        "wav",
        output_path,
    ]
    try:
        subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        return output_path
    except FileNotFoundError as e:
        if os.path.exists(output_path):
            os.remove(output_path)
        raise RuntimeError("ffmpeg is required to decode browser audio for Vosk.") from e
    except subprocess.CalledProcessError as e:
        if os.path.exists(output_path):
            os.remove(output_path)
        raise RuntimeError("ffmpeg could not convert this recording.") from e


def transcribe_with_vosk(model, wav_path):
    from vosk import KaldiRecognizer

    parts = []
    with wave.open(wav_path, "rb") as wav_file:
        if wav_file.getnchannels() != 1 or wav_file.getsampwidth() != 2:
            raise ValueError("Vosk requires mono 16-bit PCM WAV audio.")

        recognizer = KaldiRecognizer(model, wav_file.getframerate())
        recognizer.SetWords(False)

        while True:
            data = wav_file.readframes(4000)
            if not data:
                break
            if recognizer.AcceptWaveform(data):
                partial = json.loads(recognizer.Result()).get("text", "")
                if partial:
                    parts.append(partial)

        final = json.loads(recognizer.FinalResult()).get("text", "")
        if final:
            parts.append(final)

    return "".join(parts)


def normalize_spoken_text(value):
    value = str(value or "").strip()
    return re.sub(r"[^\u3400-\u9fffA-Za-z0-9]+", "", value)


def text_to_tone_pinyin(value):
    from pypinyin import Style, lazy_pinyin

    cleaned = normalize_spoken_text(value)
    return " ".join(lazy_pinyin(cleaned, style=Style.TONE3, errors="ignore")).lower().strip()


def score_spoken_word(expected_word, audio_path):
    from rapidfuzz import fuzz

    model = get_speaking_asr_model()
    wav_path = None
    try:
        wav_path = convert_audio_to_vosk_wav(audio_path)
        recognized_text = normalize_spoken_text(transcribe_with_vosk(model, wav_path))
    finally:
        if wav_path and os.path.exists(wav_path):
            try:
                os.remove(wav_path)
            except OSError:
                pass

    expected_pinyin = text_to_tone_pinyin(expected_word)
    recognized_pinyin = text_to_tone_pinyin(recognized_text)

    score = 0
    if expected_pinyin and recognized_pinyin:
        score = round(float(fuzz.ratio(expected_pinyin, recognized_pinyin)), 1)

    return {
        "recognized_text": recognized_text,
        "expected_pinyin": expected_pinyin,
        "recognized_pinyin": recognized_pinyin,
        "score": score,
        "threshold": SPEAKING_SCORE_THRESHOLD,
        "is_correct": score >= SPEAKING_SCORE_THRESHOLD
    }

def normalize_hsk_level(hsk_level):
    if not hsk_level:
        return ""
    hsk_level = str(hsk_level).upper()
    if hsk_level.startswith("H") and not hsk_level.startswith("HSK") and len(hsk_level) == 2:
        return "HSK" + hsk_level[1]
    return hsk_level

def hsk_to_passage_prefix(hsk_level):
    hsk_level = normalize_hsk_level(hsk_level)
    if hsk_level.startswith("HSK"):
        return "H" + hsk_level[3:]
    return hsk_level

def clean_vocab_value(value):
    if pd.isna(value):
        return ""
    return value

def normalize_vocab_row(row):
    word = clean_vocab_value(row.get("word", row.get("cn", "")))
    return {
        "word": word,
        "cn": word,
        "pinyin": clean_vocab_value(row.get("pinyin", "")),
        "meaning_vn": clean_vocab_value(row.get("meaning_vn", "")),
        "meaning_en": clean_vocab_value(row.get("meaning_en", "")),
        "audio_key": clean_vocab_value(row.get("audio_key", "")),
        "level": clean_vocab_value(row.get("level", row.get("hsk_level", "")))
    }

def get_full_lesson_records(hsk_level=None):
    df = get_course_vocab(hsk_level)
    if not df.empty:
        return df[['word','pinyin','meaning_en','meaning_vn', 'audio_key', 'level']].dropna(subset=['word']).drop_duplicates(subset=['word']).reset_index(drop=True)
    return pd.DataFrame()

def get_records_for_words(words):
    if not words:
        return pd.DataFrame()

    full_lesson_records = get_full_lesson_records()
    if full_lesson_records.empty:
        return pd.DataFrame()

    cleaned_words = []
    seen = set()
    for word in words:
        word = str(word).strip()
        if word and word not in seen:
            cleaned_words.append(word)
            seen.add(word)

    subset_df = full_lesson_records[full_lesson_records["word"].isin(cleaned_words)].copy()
    number_rows = [normalize_vocab_row(row) for row in number_vocab_rows(include_all=True)]
    number_df = pd.DataFrame([row for row in number_rows if row["word"] in cleaned_words])
    if not number_df.empty:
        subset_df = pd.concat([subset_df, number_df], ignore_index=True).drop_duplicates("word")
    if subset_df.empty:
        return subset_df

    order_map = {word: index for index, word in enumerate(cleaned_words)}
    subset_df["__selected_order"] = subset_df["word"].map(order_map)
    return subset_df.sort_values("__selected_order").drop(columns=["__selected_order"]).reset_index(drop=True)

def paginate_rows(rows, page, page_size):
    total = len(rows)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    end = start + page_size
    return rows[start:end], total, total_pages, page

_word_cache: dict = {}

def _lesson_words(lesson_id):
    passage = get_passage_content(lesson_id) or {"lines": []}
    return {token for line in passage["lines"] for token in line["tokens"]}


@vocab_bp.route('/lookup-batch', methods=['GET'])
def lookup_batch():
    # A visitor can look up only the words of a free lesson.
    lesson_id = request.args.get('lesson_id', '')
    denied = lesson_access_error(lesson_id)
    if denied:
        return denied
    raw = request.args.get('words', '').strip()
    if not raw:
        return jsonify({})
    words = list({w for w in raw.split(',') if w})[:80]
    if is_guest():
        allowed = _lesson_words(lesson_id)
        words = [w for w in words if w in allowed]

    result = {}
    missing = []
    for w in words:
        if w in _word_cache:
            if _word_cache[w] is not None:
                result[w] = _word_cache[w]
        else:
            missing.append(w)

    if missing:
        found = set()
        for row in get_vocabulary_by_words(missing):
            entry = {
                "pinyin": row["pinyin"],
                "meaning_vn": row["meaning_vn"],
                "meaning_en": row["meaning_en"],
                "audio_key": row["audio_key"],
                "senses": row["senses"],
            }
            _word_cache[row["word"]] = entry
            result[row["word"]] = entry
            found.add(row["word"])
        for w in missing:
            if w not in found:
                _word_cache[w] = None

    return jsonify(result)

def _vocab_search_response(query: str, page: int, page_size: int) -> dict:
    """Shared search logic for the GET and the validated POST /search/query."""
    query = (query or "").strip()
    page = max(1, page)
    page_size = min(100, max(5, page_size))

    if not query:
        return {"rows": [], "page": 1, "page_size": page_size, "total": 0, "total_pages": 1}

    full_records = get_full_lesson_records()
    if full_records.empty:
        return {"rows": [], "page": 1, "page_size": page_size, "total": 0, "total_pages": 1}

    q_lower = query.lower()
    mask = (
        full_records["word"].str.contains(query, na=False, regex=False) |
        full_records["pinyin"].str.lower().str.contains(q_lower, na=False, regex=False) |
        full_records["meaning_vn"].str.lower().str.contains(q_lower, na=False, regex=False) |
        full_records["meaning_en"].str.lower().str.contains(q_lower, na=False, regex=False)
    )
    matched = full_records[mask].reset_index(drop=True)
    rows = [normalize_vocab_row(row) for row in matched.to_dict("records")]
    page_rows, total, total_pages, page = paginate_rows(rows, page, page_size)
    return {"rows": page_rows, "page": page, "page_size": page_size, "total": total, "total_pages": total_pages}


@vocab_bp.route('/search/query', methods=['POST'])
@login_required
def search_vocab_query():
    """Search vocabulary by word/pinyin/meaning from a validated JSON body."""
    try:
        params = parse_body(VocabSearchQuery)
    except RequestValidationError as exc:
        return exc.response()
    return jsonify(_vocab_search_response(params.q or "", params.page, params.page_size))


def _vocab_table_response(*, mode, hsk_level, lesson, part, passages, book_code, page, page_size):
    """Shared table logic for the GET and the validated POST /table/query.

    Returns (body_dict, status_code). `hsk_level` is already normalized by the
    caller; `passages` is a list (the GET splits its CSV, the POST sends a list).
    """
    page = max(1, page)
    page_size = min(100, max(5, page_size))

    rows = []
    passage_id = None

    if mode == "standard":
        # Multiple lessons/parts: the client sends the selected passage_ids. Fall back
        # to a single lesson/part pair for backward compatibility.
        passage_ids = [p for p in (passages or []) if p]
        if not passage_ids and hsk_level and lesson and part:
            passage_ids = [f"{hsk_to_passage_prefix(hsk_level)}_{lesson}_{part}"]

        if not passage_ids:
            return {
                "rows": [], "page": 1, "page_size": page_size,
                "total": 0, "total_pages": 1, "lesson_id": None,
            }, 200

        seen = set()
        for pid in passage_ids:
            for row in get_passage_vocab(pid):
                normalized = normalize_vocab_row(row)
                word = normalized.get("word")
                if word and word not in seen:
                    seen.add(word)
                    rows.append(normalized)
        passage_id = passage_ids[0] if len(passage_ids) == 1 else None

    elif mode == "free":
        if not hsk_level:
            return {"rows": [], "page": 1, "page_size": page_size, "total": 0, "total_pages": 1}, 200

        rows = [
            normalize_vocab_row(row)
            for row in get_full_lesson_records(hsk_level).to_dict("records")
        ]

    elif mode == "book":
        book_code = (book_code or "").strip()
        if not book_code:
            return {
                "rows": [], "page": 1, "page_size": page_size,
                "total": 0, "total_pages": 1, "lesson_id": None,
            }, 200
        # Lesson/Part filter (passage_ids), mirroring standard mode. With none chosen
        # the whole book's saved vocab loads, as before.
        passage_ids = [p for p in (passages or []) if p]
        saved = (
            get_user_saved_vocab_by_book_passages(current_user.id, book_code, passage_ids)
            if passage_ids
            else get_user_saved_vocab_by_book(current_user.id, book_code)
        )
        rows = [normalize_vocab_row(row) for row in saved]

    elif mode in ("unlearn", "unsure"):
        if mode == "unlearn":
            words = get_unlearned_words_from_db(current_user.id)
        else:
            words = get_unsure_words_from_db(current_user.id)

        subset_df = get_records_for_words(words)
        if not subset_df.empty:
            rows = [normalize_vocab_row(row) for row in subset_df.to_dict("records")]
    else:
        return {"error": "Invalid table mode."}, 400

    page_rows, total, total_pages, page = paginate_rows(rows, page, page_size)
    return {
        "rows": page_rows, "page": page, "page_size": page_size,
        "total": total, "total_pages": total_pages, "lesson_id": passage_id,
    }, 200


@vocab_bp.route('/table/query', methods=['POST'])
@login_required
def get_vocab_table_query():
    """Load a page of the training-selection table from a validated JSON body."""
    try:
        params = parse_body(VocabTableQuery)
    except RequestValidationError as exc:
        return exc.response()
    body, status = _vocab_table_response(
        mode=params.mode,
        hsk_level=normalize_hsk_level(params.hsk_level or ""),
        lesson=params.lesson,
        part=params.part,
        passages=params.passages,
        book_code=params.book_code,
        page=params.page,
        page_size=params.page_size,
    )
    return jsonify(body), status

@vocab_bp.route('/saved-books', methods=['GET'])
@login_required
def list_saved_books():
    """Books the current user has saved words in — populates the vocab "Book" mode picker."""
    return jsonify({"books": get_saved_books(current_user.id, get_current_lang())})


@vocab_bp.route('/saved', methods=['GET'])
@login_required
def list_saved_words():
    """The words the current user saved for a passage (`words`, each once) and the
    senses saved for them (`senses`: `{word_id, cn}`)."""
    passage_id = (request.args.get("lesson_id") or "").strip()
    if not passage_id:
        return jsonify({"error": "lesson_id is required."}), 400
    senses = get_saved_senses(current_user.id, passage_id)
    return jsonify({
        "lesson_id": passage_id,
        "words": list(dict.fromkeys(s["cn"] for s in senses)),
        "senses": senses,
    })


def _saved_word_change(action, success_status):
    try:
        body = parse_body(SavedWordBody)
    except RequestValidationError as exc:
        return exc.response()
    try:
        return jsonify(action(current_user.id, body.lesson_id, body.word_id)), success_status
    except UserSavedWordServiceError as e:
        return jsonify({"error": e.message}), e.status_code


@vocab_bp.route('/saved', methods=['POST'])
@login_required
def add_saved_word_route():
    """Save one sense (`word_id`) of a word to the user's list for a passage."""
    return _saved_word_change(add_saved_word, 201)


@vocab_bp.route('/saved', methods=['DELETE'])
@login_required
def remove_saved_word_route():
    """Remove one saved sense (`word_id`) from the user's list for a passage."""
    return _saved_word_change(remove_saved_word, 200)


@vocab_bp.route('/words', methods=['POST'])
def resolve_words():
    """Resolve a selection (explicit words and/or lesson_ids) into normalized word rows
    for the batch vocab trainer. No task generation — the client builds the activities."""
    data = request.json or {}
    words = data.get("words") or []
    passage_ids = list(data.get("lesson_ids") or [])
    single = data.get("lesson_id")
    if single:
        passage_ids.insert(0, single)
    # Bare words come from the account-only vocabulary page.
    denied = lesson_access_error(*passage_ids, *words)
    if denied:
        return denied

    # Passage rows already carry their own meaning_vn / meaning_en / pinyin / audio.
    # Keep them as-is: re-resolving every word through the master vocabulary table
    # (get_records_for_words) blanked out the Vietnamese meaning whenever the master
    # row's meaning_vn was empty, so the trainer showed English in VI mode while the
    # lesson's own vocab table (which reads these same passage rows) showed Vietnamese.
    # Only bare `words` strings, which have no row data, still go to the master table.
    rows_by_word = {}
    order = []

    def add_row(row):
        word = str(row.get("cn") or row.get("word") or "").strip()
        if word and word not in rows_by_word:
            rows_by_word[word] = row
            order.append(word)

    if passage_ids:
        for pid in passage_ids:
            if is_number_part(pid):
                source_rows = number_vocab_rows()
            else:
                source_rows = get_passage_vocab(pid)
                # Book lessons keep their words in the user's personal list, not
                # passage_vocabulary — fold those in so the trainer can run.
                if get_passage_book_code(pid):
                    source_rows = source_rows + get_user_saved_vocab(current_user.id, pid)
            for row in source_rows:
                add_row(row)

    # Bare words (no row data) are resolved against the master table, skipping any a
    # passage above already supplied so the richer passage row is the one that wins.
    extra_words = [
        w for w in (str(x or "").strip() for x in words) if w and w not in rows_by_word
    ]
    if extra_words:
        subset_df = get_records_for_words(extra_words)
        if not subset_df.empty:
            for row in subset_df.to_dict("records"):
                add_row(row)

    if not order:
        return jsonify({"words": []})

    return jsonify({"words": [normalize_vocab_row(rows_by_word[w]) for w in order]})

def _vocab_review_response(page: int, page_size: int) -> dict:
    """Shared review-list logic for the GET and the validated POST /review/query."""
    page = max(1, page)
    page_size = min(200, max(5, page_size))

    empty = {"rows": [], "page": 1, "page_size": page_size, "total": 0, "total_pages": 1}

    words = get_review_words_flat(current_user.id)
    if not words:
        return empty

    subset_df = get_records_for_words(words)
    if subset_df.empty:
        return empty

    rows = [normalize_vocab_row(row) for row in subset_df.to_dict("records")]
    page_rows, total, total_pages, page = paginate_rows(rows, page, page_size)
    return {
        "rows": page_rows, "page": page, "page_size": page_size,
        "total": total, "total_pages": total_pages,
    }


@vocab_bp.route('/review/query', methods=['POST'])
@limiter.limit(HEAVY_LIMIT)
@login_required
def get_review_list_query():
    """Combined prioritized review list (critical > unsure > incomplete) as
    normalized word rows, paged from a validated JSON body."""
    try:
        params = parse_body(VocabReviewQuery)
    except RequestValidationError as exc:
        return exc.response()
    return jsonify(_vocab_review_response(params.page, params.page_size))


# The "Review word" tab shows at most this many words (the most recently practised
# unlearned/unsure words), matching the "Recent learn word" tab's cap.
RECENT_REVIEW_LIMIT = 100


def _recent_review_response(page: int, page_size: int) -> dict:
    """Shared logic for the recency-ordered review tab: unlearned ∪ unsure words,
    newest attempt first, capped at RECENT_REVIEW_LIMIT, hydrated to normalized rows
    and paged. get_records_for_words() preserves the input word order, so the
    recency order the service produced carries through to the page."""
    page = max(1, page)
    page_size = min(100, max(5, page_size))

    empty = {"rows": [], "page": 1, "page_size": page_size, "total": 0, "total_pages": 1}

    words = get_recent_review_words(current_user.id, limit=RECENT_REVIEW_LIMIT)
    if not words:
        return empty

    subset_df = get_records_for_words(words)
    if subset_df.empty:
        return empty

    # get_records_for_words() can reorder to its own word order; re-impose the
    # recency order the service returned so the page stays newest-first.
    order_map = {word: index for index, word in enumerate(words)}
    rows = [normalize_vocab_row(row) for row in subset_df.to_dict("records")]
    rows.sort(key=lambda r: order_map.get(r.get("word"), len(order_map)))

    page_rows, total, total_pages, page = paginate_rows(rows, page, page_size)
    return {
        "rows": page_rows, "page": page, "page_size": page_size,
        "total": total, "total_pages": total_pages,
    }


@vocab_bp.route('/review-recent/query', methods=['POST'])
@login_required
def get_recent_review_list_query():
    """The "Review word" tab: unlearned ∪ unsure words ordered by most recent
    practice attempt, capped at RECENT_REVIEW_LIMIT, paged from a validated body."""
    try:
        params = parse_body(VocabReviewQuery)
    except RequestValidationError as exc:
        return exc.response()
    return jsonify(_recent_review_response(params.page, params.page_size))

@vocab_bp.route('/review/count', methods=['GET'])
@login_required
def get_review_count():
    """How many words are waiting in the review list, without building the list.

    Returns the SAME number as /review's `total`, but skips get_records_for_words()
    — which loads the entire vocabulary table into a DataFrame (uncached) purely to
    hydrate the rows. Callers that only need the number (e.g. a dashboard badge that
    loads on every visit) must use this route, not /review with a small page_size:
    /review paginates in Python after all the work is already done, so a small page
    costs exactly as much as a large one.

    The count must stay in step with get_review_list(): it is the number of review
    words that exist EITHER in the vocabulary table OR in the static number rows,
    deduplicated by word — the same union get_records_for_words() builds.
    """
    words = get_review_words_flat(current_user.id)

    cleaned_words = []
    seen = set()
    for word in words:
        word = str(word).strip()
        if word and word not in seen:
            cleaned_words.append(word)
            seen.add(word)

    if not cleaned_words:
        return jsonify({"total": 0})

    matched = get_existing_vocab_words(cleaned_words)
    # number_vocab_rows is a static in-memory list, so this union costs nothing.
    number_words = {
        normalize_vocab_row(row)["word"] for row in number_vocab_rows(include_all=True)
    }
    matched |= number_words & seen

    return jsonify({"total": len(matched)})

@vocab_bp.route('/has_history', methods=['GET'])
@login_required
def check_has_history():
    """Returns whether the current user has any vocab learning history."""
    result = has_vocab_history(current_user.id)
    return jsonify({"has_history": result})

@vocab_bp.route('/submit-batch', methods=['POST'])
@login_required
def submit_progress_batch():
    """Insert several vocab_records rows in one request. Used by the batch vocab trainer,
    which submits a whole group's answers at once instead of one POST per answer."""
    data = request.json or {}
    session_id = data.get("session_id")
    records = data.get("records") or []

    prepared = []
    if isinstance(records, list):
        for r in records:
            if not isinstance(r, dict) or not r.get("word") or not r.get("type"):
                continue
            prepared.append({
                "mode": r.get("type"),
                "word": r.get("word"),
                "round_num": r.get("round_num", 1),
                "game_info": json.dumps(r.get("game_info") or {}, ensure_ascii=False),
                "user_answer": r.get("user_answer"),
                "is_correct": r.get("is_correct"),
                "response_time_ms": r.get("response_time_ms", 0),
            })

    if not prepared:
        return jsonify({"status": "success", "inserted": 0})

    insert_learning_progress_batch(
        user_id=current_user.id,
        session_id=session_id,
        records=prepared,
        updated_at=datetime.now(),
    )

    return jsonify({"status": "success", "inserted": len(prepared)})


@vocab_bp.route('/speaking/score', methods=['POST'])
@limiter.limit(HEAVY_LIMIT)
@login_required
def score_speaking_attempt():
    word = (request.form.get("word") or "").strip()
    audio = request.files.get("audio")

    if not word:
        return jsonify({"error": "Missing target word."}), 400
    if not audio or not audio.filename:
        return jsonify({"error": "Missing audio recording."}), 400

    content_length = request.content_length or 0
    if content_length > SPEAKING_MAX_AUDIO_BYTES:
        return jsonify({"error": "Audio recording is too large. Please try a shorter attempt."}), 413

    suffix = os.path.splitext(audio.filename)[1] or ".webm"
    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as temp_file:
            temp_path = temp_file.name
            audio.save(temp_file)

        result = score_spoken_word(word, temp_path)
        if not result["recognized_text"]:
            result["message"] = "I could not detect clear speech. Please try again."
        elif result["is_correct"]:
            result["message"] = "Nice pronunciation."
        else:
            result["message"] = "Try again and listen closely to the pinyin."

        return jsonify(result)
    except ImportError as e:
        return jsonify({
            "error": f"Speaking dependencies are not installed: {e.name or str(e)}."
        }), 503
    except FileNotFoundError as e:
        return jsonify({"error": str(e)}), 503
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 503
    except Exception as e:
        print(f"[WARN] speaking score failed: {e}")
        return jsonify({
            "error": "Could not score this recording. Please try again."
        }), 500
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
