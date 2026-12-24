-- Clears learners' progress on the old HSK lessons. The HSK v3 lessons reuse the same ids
-- with other content, so the old rows would show new lessons as done.
-- Run ONCE, with the app stopped, after the HSK v3 lessons are loaded and BEFORE
-- migrate_vocabulary.py. It refuses to run on a migrated database, where the rows could be
-- progress on the new lessons. Make a full dump first: the deleted rows cannot be recovered.
-- Book lessons, vocabulary answers and saved words are not touched.
BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'lesson_vocab_info' AND column_name = 'word_id'
    ) THEN
        RAISE EXCEPTION 'This database is already migrated; nothing was cleared.';
    END IF;
END $$;

DELETE FROM user_lesson_part_progress WHERE lesson_id ~ '^H[1-9]_[0-9]+_[0-9]+$';

-- The "continue" bookmark. The next lesson a learner opens sets it again.
DELETE FROM user_learning_state WHERE current_lesson_id ~ '^H[1-9]_[0-9]+_[0-9]+$';

-- Answers are kept but hidden from learners; staff can still count them.
UPDATE lesson_records SET is_old_data = TRUE
WHERE lesson_id ~ '^H[1-9]_[0-9]+_[0-9]+$' AND NOT is_old_data;

COMMIT;
