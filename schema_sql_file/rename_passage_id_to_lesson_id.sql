-- Idempotent in-place schema adjustment: passage_id -> lesson_id
-- PostgreSQL automatically preserves and updates all PKs, FKs, and indexes on RENAME.

BEGIN;

-- 1. Rename passage_id -> lesson_id across all 7 tables
DO $$
DECLARE
    tbl TEXT;
    target_tables TEXT[] := ARRAY[
        'lesson_passages',
        'lesson_lines',
        'passage_vocabulary',
        'lesson_records',
        'user_lesson_part_progress',
        'user_lesson_milestone',
        'user_saved_word'
    ];
BEGIN
    FOREACH tbl IN ARRAY target_tables LOOP
        IF EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = tbl
              AND column_name = 'passage_id'
        ) AND NOT EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = tbl
              AND column_name = 'lesson_id'
        ) THEN
            EXECUTE format('ALTER TABLE public.%I RENAME COLUMN passage_id TO lesson_id', tbl);
        END IF;
    END LOOP;
END $$;

-- 2. Rename table vocab_records -> vocab_trainer_record
DO $$
BEGIN
    IF to_regclass('public.vocab_records') IS NOT NULL
       AND to_regclass('public.vocab_trainer_record') IS NULL THEN
        ALTER TABLE public.vocab_records RENAME TO vocab_trainer_record;
    END IF;
END $$;

-- 3. Rename table passage_vocabulary -> lesson_vocab_info
-- Runs AFTER step 1 so step 1 finds passage_vocabulary on first run.
DO $$
BEGIN
    IF to_regclass('public.passage_vocabulary') IS NOT NULL
       AND to_regclass('public.lesson_vocab_info') IS NULL THEN
        ALTER TABLE public.passage_vocabulary RENAME TO lesson_vocab_info;
    END IF;
END $$;

-- Ensure (lesson_id, cn) has a unique index (needed for ON CONFLICT (lesson_id, cn)
-- when lesson_vocab_info uses a surrogate id PK).
CREATE UNIQUE INDEX IF NOT EXISTS idx_lesson_vocab_info_lesson_cn
ON public.lesson_vocab_info(lesson_id, cn);

-- 4. Rename related columns (current_passage_id -> current_lesson_id, passage_ids -> lesson_ids)
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'user_learning_state' AND column_name = 'current_passage_id'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'user_learning_state' AND column_name = 'current_lesson_id'
    ) THEN
        ALTER TABLE public.user_learning_state RENAME COLUMN current_passage_id TO current_lesson_id;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'competition_rooms' AND column_name = 'passage_ids'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'competition_rooms' AND column_name = 'lesson_ids'
    ) THEN
        ALTER TABLE public.competition_rooms RENAME COLUMN passage_ids TO lesson_ids;
    END IF;
END $$;

-- 5. [OPTIONAL] Rename tables (lesson_passages -> lesson_info, lesson_records -> lesson_trainer_record)
-- Run AFTER step 1 so step 1 finds the original table names on first run.
-- DO $$
-- BEGIN
--     IF to_regclass('public.lesson_passages') IS NOT NULL
--        AND to_regclass('public.lesson_info') IS NULL THEN
--         ALTER TABLE public.lesson_passages RENAME TO lesson_info;
--     END IF;
--
--     IF to_regclass('public.lesson_records') IS NOT NULL
--        AND to_regclass('public.lesson_trainer_record') IS NULL THEN
--         ALTER TABLE public.lesson_records RENAME TO lesson_trainer_record;
--     END IF;
-- END $$;

-- 6. lesson_passages.content (JSONB) is mapped by the backend and written by the HSK v3 insert files.
ALTER TABLE public.lesson_passages ADD COLUMN IF NOT EXISTS content JSONB;

COMMIT;
