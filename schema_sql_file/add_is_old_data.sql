-- Adds is_old_data to the two trainer-record tables. Run BEFORE deploying the backend
-- that maps the column: its queries fail without it. Re-runnable, and the constant
-- default means no table rewrite. schema.sql section 9 carries the same statements.
BEGIN;
ALTER TABLE public.lesson_records       ADD COLUMN IF NOT EXISTS is_old_data BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE public.vocab_trainer_record ADD COLUMN IF NOT EXISTS is_old_data BOOLEAN NOT NULL DEFAULT FALSE;
COMMIT;
