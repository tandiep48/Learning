"""Trainer activity: gap-free buckets aligned with date_trunc, and the old-data filter."""
import os
import sys
from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from entity.trainer_record import service
from entity.trainer_record.repository import TrainerRecordRepository


@pytest.mark.parametrize("period,start,end,expected", [
    ("day", date(2026, 2, 27), date(2026, 3, 1), ["2026-02-27", "2026-02-28", "2026-03-01"]),
    # Weeks start on Monday, like date_trunc('week').
    ("week", date(2026, 12, 2), date(2026, 12, 14), ["2026-11-30", "2026-12-07", "2026-12-14"]),
    ("month", date(2025, 12, 31), date(2026, 2, 1), ["2025-12-01", "2026-01-01", "2026-02-01"]),
])
def test_bucket_starts(period, start, end, expected):
    assert [d.isoformat() for d in service._bucket_starts(period, start, end)] == expected


def test_get_activity_fills_empty_buckets_with_zeros():
    row = dict(vocab_answers=5, lesson_answers=2, correct_answers=6, study_ms=9000, active_learners=1)
    repo = MagicMock()
    repo.get_activity.return_value = [{"bucket": date(2026, 11, 2), **row}]
    repo.get_activity_totals.return_value = row
    with patch.object(service, "SessionLocal", MagicMock()), \
            patch.object(service, "TrainerRecordRepository", return_value=repo):
        result = service.get_activity("day", date(2026, 11, 1), date(2026, 11, 2))
    assert result["totals"] == row
    assert result["items"] == [
        {"date": "2026-11-01", **dict.fromkeys(row, 0)},
        {"date": "2026-11-02", **row},
    ]


@pytest.mark.parametrize("include_old,filters", [(False, 2), (True, 0)])
def test_activity_skips_old_data_unless_asked(include_old, filters):
    session = MagicMock()
    TrainerRecordRepository(session).get_activity(
        "day", date(2026, 11, 1), date(2026, 11, 2), include_old)
    sql = str(session.execute.call_args.args[0].compile(dialect=postgresql.dialect()))
    assert sql.count("is_old_data IS false") == filters
