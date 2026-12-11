"""Lesson-task sizing tables cover every HSK level (1-9)."""

import os
import sys

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from service.lesson_task_service import (
    DEFAULT_LESSON_TASK_COUNT,
    LESSON_MASTER_COUNTS,
    LESSON_PART_COUNTS,
    normalize_hsk_level,
)

LEVELS = [f"HSK{n}" for n in range(1, 10)]


@pytest.mark.parametrize("table", [LESSON_PART_COUNTS, LESSON_MASTER_COUNTS])
def test_every_level_has_a_count_that_grows_with_the_level(table):
    counts = [table[level] for level in LEVELS]
    assert counts == sorted(counts)
    assert all(count > DEFAULT_LESSON_TASK_COUNT - 1 for count in counts)


@pytest.mark.parametrize("raw,expected", [("H7", "HSK7"), ("9", "HSK9"), ("hsk8", "HSK8")])
def test_normalize_hsk_level_handles_upper_levels(raw, expected):
    assert normalize_hsk_level(raw) == expected
