-- Links each saved word to the sense (vocabulary.id) the learner saved, so user_saved_word
-- matches lesson_vocab_info: key (user_id, lesson_id, word_id), and a foreign key on
-- (word_id, cn) that keeps the word and its sense in step.
-- Old rows stored only the word, so each one becomes one row per sense of that word: the
-- learner keeps seeing every sense, as before. Rows whose word is not in `vocabulary` could
-- never be shown, and are deleted.
-- Run ONCE, with the app stopped, AFTER migrate_vocabulary.py and BEFORE the current
-- schema.sql. It refuses to run before the vocabulary migration, and does nothing on a
-- database that already has user_saved_word.word_id.
BEGIN;

DO $$
DECLARE
    old_key   TEXT;
    before    BIGINT;
    orphans   BIGINT;
    after     BIGINT;
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'user_saved_word' AND column_name = 'word_id'
    ) THEN
        RAISE NOTICE 'user_saved_word already has word_id; nothing changed.';
        RETURN;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'uq_vocab_id_cn'
    ) THEN
        RAISE EXCEPTION 'Run migrate_vocabulary.py first; nothing changed.';
    END IF;

    LOCK TABLE user_saved_word IN ACCESS EXCLUSIVE MODE;
    SELECT count(*) INTO before FROM user_saved_word;

    SELECT conname INTO old_key FROM pg_constraint
    WHERE conrelid = 'public.user_saved_word'::regclass AND contype = 'p';
    IF old_key IS NOT NULL THEN
        EXECUTE format('ALTER TABLE user_saved_word DROP CONSTRAINT %I', old_key);
    END IF;
    ALTER TABLE user_saved_word ADD COLUMN word_id INTEGER;

    INSERT INTO user_saved_word (user_id, lesson_id, cn, created_at, word_id)
    SELECT s.user_id, s.lesson_id, s.cn, s.created_at, v.id
    FROM user_saved_word s
    JOIN vocabulary v ON v.cn = s.cn
    WHERE s.word_id IS NULL;

    DELETE FROM user_saved_word s
    WHERE s.word_id IS NULL
      AND NOT EXISTS (SELECT 1 FROM vocabulary v WHERE v.cn = s.cn);
    GET DIAGNOSTICS orphans = ROW_COUNT;
    DELETE FROM user_saved_word WHERE word_id IS NULL;

    ALTER TABLE user_saved_word
        ALTER COLUMN cn SET NOT NULL,
        ADD PRIMARY KEY (user_id, lesson_id, word_id),
        ADD CONSTRAINT fk_saved_word_sense FOREIGN KEY (word_id, cn)
            REFERENCES vocabulary(id, cn) ON DELETE CASCADE;
    CREATE INDEX IF NOT EXISTS idx_saved_word_word ON user_saved_word(word_id);

    SELECT count(*) INTO after FROM user_saved_word;
    RAISE NOTICE 'saved words: % before, % unknown words deleted, % sense rows after',
        before, orphans, after;
END $$;

COMMIT;
