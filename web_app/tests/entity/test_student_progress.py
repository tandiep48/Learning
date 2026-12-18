"""Student progress: who is visible, how lessons and games are summed up, and the
gap-free activity buckets. Repositories are mocked; statements are compiled only."""
import os
import sys
from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from entity.student_progress import service
from entity.student_progress.repository import StudentProgressRepository


def _sql(session):
    return str(session.execute.call_args.args[0].compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _at(day):
    return datetime(2026, 11, day, tzinfo=timezone.utc)


@pytest.fixture
def repo():
    repo = MagicMock()
    with patch.object(service, "SessionLocal", MagicMock()), \
            patch.object(service, "StudentProgressRepository", return_value=repo):
        yield repo


# --- visibility -----------------------------------------------------------

def test_only_the_student_role_is_listed_and_search_is_escaped():
    session = MagicMock()
    StudentProgressRepository(session).list_students(2, 20, "a%")
    sql = _sql(session)
    assert "users.role = 'student'" in sql
    assert "a/%%" in sql
    assert "email" not in sql


def test_single_student_lookup_checks_the_role():
    session = MagicMock()
    StudentProgressRepository(session).get_student(7)
    assert "users.role = 'student'" in _sql(session)


@pytest.mark.parametrize("call", [
    lambda: service.get_student_progress(1),
    lambda: service.get_activity(1, "day", date(2026, 11, 1), date(2026, 11, 2)),
])
def test_anyone_but_a_student_is_404(repo, call):
    repo.get_student.return_value = None
    with pytest.raises(service.StudentProgressError) as exc:
        call()
    assert exc.value.status_code == 404
    repo.get_activity.assert_not_called()


# --- list -----------------------------------------------------------------

def test_list_merges_key_numbers_in_page_order(repo):
    students = [{"id": 5, "username": "an", "level": 2}, {"id": 3, "username": "bo", "level": 1}]
    numbers = {"words_learned": 4, "lessons_done": 1, "study_ms": 9, "active_days": 2}
    repo.list_students.return_value = (students, 41)
    repo.get_summaries.return_value = {
        3: {**numbers, "last_active_at": None},
        5: {**numbers, "last_active_at": _at(2)},
    }
    result = service.list_students(1, 20, "x")
    assert [i["id"] for i in result["items"]] == [5, 3]
    assert result["items"][0]["last_active_at"] == "2026-11-02T00:00:00+00:00"
    assert result["items"][1]["last_active_at"] is None
    assert result["total_pages"] == 3


def test_empty_list_skips_the_summary_query(repo):
    repo.list_students.return_value = ([], 0)
    assert service.list_students(1, 20)["total_pages"] == 1
    repo.get_summaries.assert_not_called()


# --- lessons and games ----------------------------------------------------

def test_lessons_merge_progress_answers_and_milestones(repo):
    repo.get_part_progress.return_value = [{
        "lesson_id": "H1_1_2", "lesson_trainer_completed_at": _at(1),
        "score_pct": 90, "updated_at": _at(1),
    }]
    repo.get_lesson_answers.return_value = [
        {"lesson_id": "H1_2_1", "answers": 4, "correct": 3, "last_at": _at(5)},
    ]
    repo.get_milestone_steps.return_value = [
        {"lesson_id": "H1_3_1", "step": 2, "completed_at": _at(3)},
    ]
    repo.get_lesson_words.return_value = {"H1_2_1": {"你"}, "H1_3_1": {"你", "好"}}
    repo.get_titles.return_value = {"H1_1_1": "Hello"}

    lessons = service._lessons(repo, 1, {"你"})

    assert [(l["lesson_id"], l["steps_done"]) for l in lessons] == [
        ("H1_2_1", 3),  # every word learned ticks the vocab step and those below
        ("H1_3_1", 2),  # one word is still missing
        ("H1_1_2", 6),  # passing the lesson trainer ticks everything
    ]
    assert lessons[0]["answers"] == 4
    assert lessons[2]["title"] == "Hello"  # stored on the lesson's first part
    assert lessons[2]["score_pct"] == 90


def test_solo_games_are_not_wins():
    game = {"session_id": 1, "points": 100, "rank": 1, "finished_at": _at(1)}
    result = service._competition([
        {**game, "players": 1}, {**game, "players": 2}, {**game, "players": 2, "rank": 2},
    ])
    assert (result["games"], result["games_against_others"], result["wins"], result["points"]) \
        == (3, 2, 1, 300)


# --- activity -------------------------------------------------------------

@pytest.mark.parametrize("period,start,end,expected", [
    ("day", date(2026, 2, 27), date(2026, 3, 1), ["2026-02-27", "2026-02-28", "2026-03-01"]),
    # Weeks start on Monday, like date_trunc('week').
    ("week", date(2026, 12, 2), date(2026, 12, 14), ["2026-11-30", "2026-12-07", "2026-12-14"]),
    ("month", date(2025, 12, 31), date(2026, 2, 1), ["2025-12-01", "2026-01-01", "2026-02-01"]),
])
def test_bucket_starts(period, start, end, expected):
    assert [d.isoformat() for d in service._bucket_starts(period, start, end)] == expected


def test_activity_fills_empty_buckets_and_sums_totals(repo):
    row = dict(vocab=5, lesson=2, practice=1, competition=0, correct=6, study_ms=9000, active_days=1)
    repo.get_activity.return_value = [
        {"bucket": date(2026, 11, 1), **row}, {"bucket": date(2026, 11, 3), **row},
    ]
    result = service.get_activity(1, "day", date(2026, 11, 1), date(2026, 11, 3))
    assert result["totals"] == {name: value * 2 for name, value in row.items()}
    assert result["items"][1] == {"date": "2026-11-02", **dict.fromkeys(row, 0)}


@pytest.mark.parametrize("include_old,filters", [(False, 1), (True, 0)])
def test_activity_skips_old_data_unless_asked(include_old, filters):
    session = MagicMock()
    StudentProgressRepository(session).get_activity(
        9, "day", date(2026, 11, 1), date(2026, 11, 2), include_old)
    sql = _sql(session)
    assert sql.count("answers.is_old IS false") == filters
    assert sql.count("user_id IN (9)") == 4  # every source is limited to the student
