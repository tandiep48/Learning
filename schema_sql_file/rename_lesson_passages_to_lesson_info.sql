-- Idempotent in-place schema adjustment: lesson_passages -> lesson_info
-- PostgreSQL automatically preserves and updates all PKs, FKs, and indexes on RENAME.

BEGIN;

-- 1. Rename table lesson_passages -> lesson_info
DO $$
BEGIN
    IF to_regclass('public.lesson_passages') IS NOT NULL
       AND to_regclass('public.lesson_info') IS NULL THEN
        ALTER TABLE public.lesson_passages RENAME TO lesson_info;
    END IF;
END $$;

-- 2. Rename associated indexes to match the new table name
DO $$
BEGIN
    IF to_regclass('public.idx_passages_hsk') IS NOT NULL
       AND to_regclass('public.idx_lesson_info_hsk') IS NULL THEN
        ALTER INDEX public.idx_passages_hsk RENAME TO idx_lesson_info_hsk;
    END IF;

    IF to_regclass('public.idx_passages_book') IS NOT NULL
       AND to_regclass('public.idx_lesson_info_book') IS NULL THEN
        ALTER INDEX public.idx_passages_book RENAME TO idx_lesson_info_book;
    END IF;
END $$;

COMMIT;
