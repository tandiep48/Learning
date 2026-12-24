-- Deletes HSK lesson parts left over from the old lessons: they have no lines, no words and
-- no content, but still count in a lesson's number of parts, so it could never reach 100%.
-- Run after the HSK v3 lesson lines and lesson words are loaded. Re-runnable.
-- Book lessons are not touched.
BEGIN;

DELETE FROM lesson_info i
WHERE i.lesson_id ~ '^H[1-9]_[0-9]+_[0-9]+$'
  AND i.content IS NULL
  AND NOT EXISTS (SELECT 1 FROM lesson_lines l WHERE l.lesson_id = i.lesson_id)
  AND NOT EXISTS (SELECT 1 FROM lesson_vocab_info v WHERE v.lesson_id = i.lesson_id)
  AND NOT EXISTS (SELECT 1 FROM user_saved_word s WHERE s.lesson_id = i.lesson_id);

COMMIT;
