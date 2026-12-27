-- ============================================================================
-- YiChinese database schema (PostgreSQL)
-- ============================================================================
-- The canonical definition of every table, index and seed row. Run it with
-- schema_sql_file/update_schema.py (from inside schema_sql_file/).
--
-- Rules for this file:
--   * Re-runnable: every statement is IF NOT EXISTS / ON CONFLICT DO NOTHING, so it
--     can be applied any number of times to a fresh or an up-to-date database.
--   * New columns go straight into their CREATE TABLE, plus an
--     `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` in section 9 so databases that
--     already have the table pick them up too.
--   * Renames, type changes and data fixes are NOT re-runnable as plain DDL: write
--     them as a separate, guarded migration script and run it BEFORE this file.
--     (e.g. rename_passage_id_to_lesson_id.sql must run before this file on any
--     database that still has passage_id / vocab_records / passage_vocabulary.)
--
-- Sections
--   0. Extensions and types         5. Question bank
--   1. Users and access control     6. Learner progress and records
--   2. Vocabulary                   7. Learn Together (competition)
--   3. Lessons and books            8. Support tickets
--   4. Grammar                      9. Upgrade columns + seed data
-- ============================================================================


-- ============================================================================
-- 0. Extensions and types
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";   -- uuid_generate_v4() for vocab_trainer_record

DO $$ BEGIN
    CREATE TYPE question_category AS ENUM ('practice', 'exam');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TYPE question_skill AS ENUM ('listening', 'reading');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;


-- ============================================================================
-- 1. Users and access control
-- ============================================================================
-- roles:            who a user can be (default 'student').
-- permissions:      what can be done, named '<resource>:<read|write|delete>', plus 'manage:access'.
-- role_permissions: which permissions each role holds (seeded in section 9).

CREATE TABLE IF NOT EXISTS roles (
    name        VARCHAR(30) PRIMARY KEY,
    description VARCHAR(200)
);

CREATE TABLE IF NOT EXISTS permissions (
    name        VARCHAR(60) PRIMARY KEY,
    description VARCHAR(200)
);

CREATE TABLE IF NOT EXISTS role_permissions (
    role       VARCHAR(30) NOT NULL REFERENCES roles(name)       ON DELETE CASCADE ON UPDATE CASCADE,
    permission VARCHAR(60) NOT NULL REFERENCES permissions(name) ON DELETE CASCADE ON UPDATE CASCADE,
    PRIMARY KEY (role, permission)
);

-- 'student' must exist before users.role can default to it.
INSERT INTO roles (name, description) VALUES
    ('student', 'Learner with no access to the manage area'),
    ('editor',  'Edits content and answers support tickets, without user management'),
    ('analyst', 'Views student progress, read-only'),
    ('admin',   'Full access to the manage area')
ON CONFLICT (name) DO NOTHING;

CREATE TABLE IF NOT EXISTS users (
    id           BIGSERIAL PRIMARY KEY,
    username     VARCHAR(50)  NOT NULL UNIQUE,
    email        VARCHAR(254) NOT NULL UNIQUE,
    password     VARCHAR(255),              -- NULL: signs in with Google only
    level        SMALLINT DEFAULT 1,
    avatar_path  TEXT,
    hanzi_font   TEXT DEFAULT 'Noto Sans',
    hanzi_script TEXT DEFAULT 'simplified',
    ui_language  TEXT DEFAULT 'en',
    role         VARCHAR(30) NOT NULL DEFAULT 'student' REFERENCES roles(name) ON UPDATE CASCADE,
    full_name          VARCHAR(100),
    target_level       SMALLINT,            -- HSK level aimed for (1-9)
    learning_goal      VARCHAR(20),         -- see LEARNING_GOALS in entity/user/profile_service.py
    daily_goal_minutes SMALLINT,
    created_at         TIMESTAMPTZ DEFAULT NOW(),  -- NULL: account older than this column
    last_login_at      TIMESTAMPTZ,
    email_verified     BOOLEAN NOT NULL DEFAULT FALSE,
    google_sub         VARCHAR(255)         -- Google account id, unique (uq_users_google_sub)
);

-- The latest code emailed to each unverified account (hashed).
CREATE TABLE IF NOT EXISTS email_verifications (
    user_id    BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    email      VARCHAR(254) NOT NULL,
    code_hash  CHAR(64)     NOT NULL,
    attempts   SMALLINT     NOT NULL DEFAULT 0,
    sent_at    TIMESTAMPTZ  NOT NULL,
    expires_at TIMESTAMPTZ  NOT NULL
);


-- ============================================================================
-- 2. Vocabulary
-- ============================================================================

-- One row per sense, so a word (cn) can have several rows.
CREATE TABLE IF NOT EXISTS vocabulary (
    id                        SERIAL PRIMARY KEY,
    cn                        VARCHAR(100) NOT NULL,
    pinyin                    VARCHAR(100),
    meaning_en                TEXT,
    meaning_vn                TEXT,
    audio_key                 VARCHAR(100),
    hsk_level                 VARCHAR(10),
    source                    VARCHAR(50),
    zh                        VARCHAR(100),
    total_strokes_cn          INTEGER,
    total_strokes_zh          INTEGER,
    strokes_cn                TEXT,
    strokes_zh                TEXT,
    word_length               INTEGER,
    strokes_difficult_cn      NUMERIC,
    strokes_difficult_cn_norm NUMERIC,
    strokes_difficult_zh      NUMERIC,
    strokes_difficult_zh_norm NUMERIC,
    semantic_difficulty       NUMERIC,
    semantic_tags             TEXT,
    freq                      NUMERIC,
    pos                       VARCHAR(50),
    tags                      TEXT,
    corpus_count              INTEGER,
    CONSTRAINT uq_vocab_id_cn UNIQUE (id, cn)
);

CREATE INDEX IF NOT EXISTS idx_vocab_cn     ON vocabulary(cn);
CREATE INDEX IF NOT EXISTS idx_vocab_source ON vocabulary(source);
CREATE INDEX IF NOT EXISTS idx_vocab_hsk    ON vocabulary(hsk_level);


-- ============================================================================
-- 3. Lessons and books
-- ============================================================================
-- A lesson part is one lesson_info row. lesson_id encodes
--   H<level>_<lesson>_<part>   for HSK lessons (hsk_level set, book_code NULL)
--   <CODE>_<lesson>_<part>     for book lessons (book_code set, hsk_level NULL)

-- Per-book metadata (name shown on the Books tab); imported from content_info.xlsx.
CREATE TABLE IF NOT EXISTS books (
    book_code VARCHAR(20) PRIMARY KEY,
    name_en   VARCHAR(200),
    name_vn   VARCHAR(200)
);

-- An older database still has this table as lesson_passages: rename it (and its
-- indexes) before the CREATE below, which would otherwise add an empty lesson_info
-- beside it. Same steps as rename_lesson_passages_to_lesson_info.sql.
DO $$
BEGIN
    IF to_regclass('public.lesson_passages') IS NOT NULL
       AND to_regclass('public.lesson_info') IS NULL THEN
        ALTER TABLE public.lesson_passages RENAME TO lesson_info;
    END IF;
    IF to_regclass('public.idx_passages_hsk') IS NOT NULL
       AND to_regclass('public.idx_lesson_info_hsk') IS NULL THEN
        ALTER INDEX public.idx_passages_hsk RENAME TO idx_lesson_info_hsk;
    END IF;
    IF to_regclass('public.idx_passages_book') IS NOT NULL
       AND to_regclass('public.idx_lesson_info_book') IS NULL THEN
        ALTER INDEX public.idx_passages_book RENAME TO idx_lesson_info_book;
    END IF;
END $$;

-- title_en / title_vn: localized lesson title, stored on the lesson's part-1 row;
-- NULL for untitled parts.
CREATE TABLE IF NOT EXISTS lesson_info (
    lesson_id VARCHAR(100) PRIMARY KEY,
    hsk_level VARCHAR(10),
    book_code VARCHAR(20),
    title_en  VARCHAR(255),
    title_vn  VARCHAR(255),
    content   JSONB
);

CREATE INDEX IF NOT EXISTS idx_lesson_info_hsk  ON lesson_info(hsk_level);
CREATE INDEX IF NOT EXISTS idx_lesson_info_book ON lesson_info(book_code);

-- Dialogue lines of a lesson part (used by the lesson learner / trainer).
-- line_id restarts at 1 per lesson, so (lesson_id, line_id) is the unique key.
-- flag: 1 = line introduces a new word (the trainer only quizzes these); 0 = review-only.
CREATE TABLE IF NOT EXISTS lesson_lines (
    id             SERIAL PRIMARY KEY,
    lesson_id      VARCHAR(100) REFERENCES lesson_info(lesson_id) ON DELETE CASCADE,
    line_id        INTEGER,
    speaker        VARCHAR(50),
    content        TEXT,
    pinyin         TEXT,
    audio_key      VARCHAR(100),
    translation_en TEXT,
    translation_vi TEXT,
    tokens         JSONB,
    flag           SMALLINT DEFAULT 1
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_lesson_lines_passage_line ON lesson_lines(lesson_id, line_id);

-- New words of a lesson part. word_id is the sense it teaches; cn repeats the word of that
-- sense, because learner records are stored by word.
CREATE TABLE IF NOT EXISTS lesson_vocab_info (
    lesson_id VARCHAR(100),
    cn        VARCHAR(100) NOT NULL,
    word_id   INTEGER,
    PRIMARY KEY (lesson_id, word_id),
    CONSTRAINT fk_passage           FOREIGN KEY (lesson_id)   REFERENCES lesson_info(lesson_id) ON DELETE CASCADE,
    CONSTRAINT fk_lesson_vocab_word FOREIGN KEY (word_id, cn) REFERENCES vocabulary(id, cn)     ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_lesson_vocab_word ON lesson_vocab_info(word_id);

-- Sentence translations for the lesson translation page. translation_id follows
-- H<level>_<lesson>_<index> (e.g. H1_2_1): a lesson is read with LIKE 'H1_2_%'.
CREATE TABLE IF NOT EXISTS translation (
    translation_id VARCHAR(100) PRIMARY KEY,
    cn             TEXT,
    vn             TEXT,
    en             TEXT
);


-- ============================================================================
-- 4. Grammar
-- ============================================================================

CREATE TABLE IF NOT EXISTS grammar_rule (
    id                 SERIAL PRIMARY KEY,
    grammar_id         VARCHAR(50) NOT NULL,
    type               SMALLINT,
    passage_number     SMALLINT,
    vietnamese_content TEXT,
    english_content    TEXT
);

CREATE INDEX IF NOT EXISTS idx_grammar_rule_id_passage ON grammar_rule(grammar_id, passage_number);

CREATE TABLE IF NOT EXISTS grammar_context (
    id           SERIAL PRIMARY KEY,
    grammar_id   VARCHAR(50) NOT NULL,
    content_json JSON
);


-- ============================================================================
-- 5. Question bank (practice / exam) and recommendation units
-- ============================================================================

CREATE TABLE IF NOT EXISTS question_bank (
    id        SERIAL PRIMARY KEY,
    level     SMALLINT          NOT NULL,
    category  question_category NOT NULL,
    lesson    INTEGER           NOT NULL,
    no        INTEGER           NOT NULL,
    skill     question_skill,
    type      SMALLINT          NOT NULL,
    content   TEXT,
    question  TEXT,
    answer    VARCHAR(50),
    audio_key TEXT,
    image     VARCHAR(255),
    options   JSONB,
    progress  VARCHAR(30)       NOT NULL,
    unit_id   VARCHAR(20)       NOT NULL DEFAULT ''
);

-- The unique key also serves (category, level, lesson) lookups.
CREATE UNIQUE INDEX IF NOT EXISTS idx_qb_unique   ON question_bank(category, level, lesson, no);
CREATE INDEX        IF NOT EXISTS idx_qb_progress ON question_bank(level, lesson, progress);
-- Covering index for the recommend coverage step (unit -> group without a heap hit);
-- also serves plain unit_id lookups.
CREATE INDEX IF NOT EXISTS idx_qb_unit_group ON question_bank(unit_id, category, level, lesson, progress);

CREATE TABLE IF NOT EXISTS learning_units (
    id          SERIAL PRIMARY KEY,
    unit_id     VARCHAR(20)  NOT NULL,
    unique_word VARCHAR(100) NOT NULL
);

-- Covering index for the recommend coverage join; also serves plain unit_id lookups.
CREATE INDEX IF NOT EXISTS idx_lu_unit_word ON learning_units(unit_id, unique_word);
CREATE INDEX IF NOT EXISTS idx_lu_word      ON learning_units(unique_word);


-- ============================================================================
-- 6. Learner progress and records
-- ============================================================================

-- The learner's most recent lesson part (home "continue" card); one row per user.
CREATE TABLE IF NOT EXISTS user_learning_state (
    user_id           BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    current_lesson_id VARCHAR(255) NOT NULL,
    updated_at        TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Lesson trainer completion per part. score_pct: percent correct (0-100) from the
-- master trainer, drives the lesson progress bar; NULL until a master round runs.
-- The primary key also serves "all parts of a user" lookups.
CREATE TABLE IF NOT EXISTS user_lesson_part_progress (
    user_id                     BIGINT REFERENCES users(id) ON DELETE CASCADE,
    lesson_id                   VARCHAR(255) NOT NULL,
    lesson_trainer_completed_at TIMESTAMP WITH TIME ZONE,
    updated_at                  TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    score_pct                   SMALLINT,
    PRIMARY KEY (user_id, lesson_id)
);

-- One row per completed step of a lesson part's six-step milestone (vocab summary ->
-- vocab learner -> vocab trainer -> lesson summary -> lesson learner -> lesson trainer).
-- Append-only (ON CONFLICT DO NOTHING keeps the first timestamp). Only the passive
-- steps 1, 2, 4, 5 are stored; step 3 is derived from word mastery and step 6 from
-- user_lesson_part_progress, so the milestone cannot drift from the lesson picker.
-- The primary key is the ON CONFLICT target and the only index needed.
CREATE TABLE IF NOT EXISTS user_lesson_milestone (
    user_id      BIGINT REFERENCES users(id) ON DELETE CASCADE,
    lesson_id    VARCHAR(255) NOT NULL,
    step         SMALLINT     NOT NULL,
    completed_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, lesson_id, step),
    CONSTRAINT user_lesson_milestone_step_range CHECK (step BETWEEN 1 AND 6)
);

-- Personal word list: the senses a user saved from a book lesson, one row per sense.
-- word_id is the sense; cn repeats its word, kept in step by the foreign key. Unioned into
-- the book lesson's word summary. The primary key also serves (user_id, lesson_id) lookups.
-- Databases that still key it by cn: run link_saved_words_to_senses.sql first.
CREATE TABLE IF NOT EXISTS user_saved_word (
    user_id    BIGINT       REFERENCES users(id)                  ON DELETE CASCADE,
    lesson_id  VARCHAR(100) REFERENCES lesson_info(lesson_id) ON DELETE CASCADE,
    word_id    INTEGER,
    cn         VARCHAR(100) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, lesson_id, word_id),
    CONSTRAINT fk_saved_word_sense FOREIGN KEY (word_id, cn) REFERENCES vocabulary(id, cn) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_saved_word_word ON user_saved_word(word_id);

-- Lesson trainer answers, one row per answered line.
CREATE TABLE IF NOT EXISTS lesson_records (
    id               SERIAL PRIMARY KEY,
    user_id          BIGINT REFERENCES users(id) ON DELETE CASCADE,
    session_id       BIGINT,
    lesson_id        VARCHAR(255),
    line_id          INTEGER,
    mode             SMALLINT,
    game_info        TEXT,
    user_answer      TEXT,
    is_correct       BOOLEAN,
    response_time_ms INTEGER,
    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_old_data      BOOLEAN NOT NULL DEFAULT FALSE   -- HSK content since replaced; hidden from learner queries
);

-- Vocab trainer answers, one row per answered word per round.
CREATE TABLE IF NOT EXISTS vocab_trainer_record (
    id               UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id          BIGINT REFERENCES users(id) ON DELETE CASCADE,
    session_id       BIGINT       NOT NULL,
    mode             VARCHAR(50)  NOT NULL,   -- e.g. 'listen', 'typing', 'meaning'
    word             VARCHAR(100) NOT NULL,
    round_num        INTEGER DEFAULT 1,       -- retry round for missed words
    game_info        JSONB,                   -- presented options, pinyin, HSK level, source...
    user_answer      TEXT,
    is_correct       BOOLEAN NOT NULL,
    response_time_ms INTEGER,
    created_at       TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMP WITH TIME ZONE,  -- when the user answered
    is_old_data      BOOLEAN NOT NULL DEFAULT FALSE   -- HSK content since replaced; hidden from learner queries
);

CREATE INDEX IF NOT EXISTS idx_user_learning_session ON vocab_trainer_record(session_id);
-- Serves user_id and (user_id, word) lookups too.
CREATE INDEX IF NOT EXISTS idx_vocab_records_user_word_updated ON vocab_trainer_record(user_id, word, updated_at);
-- Mastery lookup for recommendations (user_id + round_num + mode).
CREATE INDEX IF NOT EXISTS idx_vocab_records_user_round_mode   ON vocab_trainer_record(user_id, round_num, mode);

-- Practice / exam answers. category: 'practice' or 'exam'.
CREATE TABLE IF NOT EXISTS practice_record (
    id               SERIAL PRIMARY KEY,
    user_id          BIGINT REFERENCES users(id) ON DELETE CASCADE,
    session_id       BIGINT NOT NULL,
    hsk_level        INTEGER,
    lesson           VARCHAR(50),
    question_no      INTEGER,
    skill            VARCHAR(50),
    question_type    INTEGER,
    user_answer      TEXT,
    is_correct       BOOLEAN,
    response_time_ms INTEGER,
    category         VARCHAR(20) DEFAULT 'practice',
    created_at       TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_practice_record_user_session ON practice_record(user_id, session_id);
CREATE INDEX IF NOT EXISTS idx_practice_record_lesson       ON practice_record(hsk_level, lesson);
-- Review page session list (newest sessions per user first).
CREATE INDEX IF NOT EXISTS idx_practice_record_user_created ON practice_record(user_id, created_at DESC);


-- ============================================================================
-- 7. Learn Together (competition)
-- ============================================================================
-- A room picks a category ('vocab' or the lesson trainer), the lesson parts it draws
-- from (lesson_ids) and a skill focus (activity_type: 'all' or a CSV of types).
-- lesson / progress / section_timeout_minutes are left over from the original
-- exam-section design and stay nullable / defaulted.

CREATE TABLE IF NOT EXISTS competition_rooms (
    id                      BIGSERIAL PRIMARY KEY,
    room_code               VARCHAR(12) NOT NULL UNIQUE,
    host_user_id            BIGINT      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category                VARCHAR(20) NOT NULL DEFAULT 'vocab',
    activity_type           VARCHAR(64) NOT NULL DEFAULT 'all',
    level                   SMALLINT    NOT NULL,
    lesson                  INTEGER,
    progress                VARCHAR(30),
    lesson_ids              JSONB       NOT NULL DEFAULT '[]'::jsonb,
    word_count              INTEGER     NOT NULL DEFAULT 0,
    max_users               SMALLINT    NOT NULL DEFAULT 8,
    section_timeout_minutes SMALLINT    NOT NULL DEFAULT 15,
    status                  VARCHAR(30) NOT NULL DEFAULT 'waiting',
    created_at              TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at              TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_competition_rooms_host_created   ON competition_rooms(host_user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_competition_rooms_status_created ON competition_rooms(status, created_at);

CREATE TABLE IF NOT EXISTS competition_room_members (
    id           BIGSERIAL PRIMARY KEY,
    room_id      BIGINT      NOT NULL REFERENCES competition_rooms(id) ON DELETE CASCADE,
    user_id      BIGINT      NOT NULL REFERENCES users(id)             ON DELETE CASCADE,
    role         VARCHAR(20) NOT NULL DEFAULT 'participant',
    status       VARCHAR(30) NOT NULL DEFAULT 'online',
    joined_at    TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    left_at      TIMESTAMP WITH TIME ZONE,
    last_seen_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (room_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_competition_members_room_status ON competition_room_members(room_id, status);
CREATE INDEX IF NOT EXISTS idx_competition_members_user_joined ON competition_room_members(user_id, joined_at);

CREATE TABLE IF NOT EXISTS competition_chat_messages (
    id         BIGSERIAL PRIMARY KEY,
    room_id    BIGINT NOT NULL REFERENCES competition_rooms(id) ON DELETE CASCADE,
    user_id    BIGINT NOT NULL REFERENCES users(id)             ON DELETE CASCADE,
    message    TEXT   NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_competition_chat_room_created ON competition_chat_messages(room_id, created_at);
CREATE INDEX IF NOT EXISTS idx_competition_chat_user_created ON competition_chat_messages(user_id, created_at);

-- lesson_tasks: the shared task set generated at start for lesson-category sessions
-- (every participant answers the same questions); NULL for vocab sessions.
CREATE TABLE IF NOT EXISTS competition_sessions (
    id                 BIGSERIAL PRIMARY KEY,
    room_id            BIGINT      NOT NULL REFERENCES competition_rooms(id) ON DELETE CASCADE,
    status             VARCHAR(30) NOT NULL DEFAULT 'listening',
    current_section    VARCHAR(20) NOT NULL DEFAULT 'listening',
    section_started_at TIMESTAMP WITH TIME ZONE,
    section_ends_at    TIMESTAMP WITH TIME ZONE,
    started_at         TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    finished_at        TIMESTAMP WITH TIME ZONE,
    lesson_tasks       JSONB,
    created_at         TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_competition_sessions_room_created   ON competition_sessions(room_id, created_at);
CREATE INDEX IF NOT EXISTS idx_competition_sessions_status_started ON competition_sessions(status, started_at);
CREATE INDEX IF NOT EXISTS idx_competition_sessions_finished       ON competition_sessions(finished_at);

-- One row per (participant, word, activity type): each word is scored once per activity.
CREATE TABLE IF NOT EXISTS competition_vocab_answers (
    id               BIGSERIAL PRIMARY KEY,
    session_id       BIGINT      NOT NULL REFERENCES competition_sessions(id) ON DELETE CASCADE,
    user_id          BIGINT      NOT NULL REFERENCES users(id)                ON DELETE CASCADE,
    word             TEXT        NOT NULL,
    activity_type    VARCHAR(20) NOT NULL,
    user_answer      TEXT,
    is_correct       BOOLEAN     NOT NULL,
    response_time_ms INTEGER     NOT NULL DEFAULT 0,
    points           INTEGER     NOT NULL DEFAULT 0,
    submitted_at     TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (session_id, user_id, word, activity_type)
);

CREATE INDEX IF NOT EXISTS idx_competition_vocab_answers_session_user ON competition_vocab_answers(session_id, user_id);

CREATE TABLE IF NOT EXISTS competition_scores (
    id                     BIGSERIAL PRIMARY KEY,
    session_id             BIGINT  NOT NULL REFERENCES competition_sessions(id) ON DELETE CASCADE,
    user_id                BIGINT  NOT NULL REFERENCES users(id)                ON DELETE CASCADE,
    listening_points       INTEGER NOT NULL DEFAULT 0,
    reading_points         INTEGER NOT NULL DEFAULT 0,
    total_points           INTEGER NOT NULL DEFAULT 0,
    total_response_time_ms INTEGER NOT NULL DEFAULT 0,
    finished_at            TIMESTAMP WITH TIME ZONE,
    rank                   INTEGER,
    created_at             TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at             TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (session_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_competition_scores_session_rank
    ON competition_scores(session_id, total_points DESC, total_response_time_ms ASC);
CREATE INDEX IF NOT EXISTS idx_competition_scores_user_created ON competition_scores(user_id, created_at);


-- ============================================================================
-- 8. Support tickets (students <-> editors/admins)
-- ============================================================================
-- A ticket is a thread a student opens about an item (item_type/item_id, optional for
-- a general question); staff reply and resolve it from /manage.

CREATE TABLE IF NOT EXISTS support_tickets (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT       NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject     VARCHAR(200) NOT NULL,
    item_type   VARCHAR(30),
    item_id     VARCHAR(100),
    page_url    VARCHAR(500),
    status      VARCHAR(20)  NOT NULL DEFAULT 'open',
    assignee_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_support_tickets_user   ON support_tickets(user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_support_tickets_status ON support_tickets(status, updated_at DESC);

CREATE TABLE IF NOT EXISTS support_messages (
    id         BIGSERIAL PRIMARY KEY,
    ticket_id  BIGINT  NOT NULL REFERENCES support_tickets(id) ON DELETE CASCADE,
    sender_id  BIGINT  NOT NULL REFERENCES users(id)           ON DELETE CASCADE,
    is_staff   BOOLEAN NOT NULL DEFAULT FALSE,
    body       TEXT    NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_support_messages_ticket ON support_messages(ticket_id, id);


-- ============================================================================
-- 9. Upgrade columns + seed data
-- ============================================================================

-- Columns added after their table first shipped. On a fresh database these are no-ops
-- (the CREATE TABLEs above already include them); on an older one they add the column.
ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_path  TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS hanzi_font   TEXT DEFAULT 'Noto Sans';
ALTER TABLE users ADD COLUMN IF NOT EXISTS hanzi_script TEXT DEFAULT 'simplified';
ALTER TABLE users ADD COLUMN IF NOT EXISTS ui_language  TEXT DEFAULT 'en';
ALTER TABLE users ADD COLUMN IF NOT EXISTS role VARCHAR(30) NOT NULL DEFAULT 'student'
    REFERENCES roles(name) ON UPDATE CASCADE;

-- Same steps as add_user_profile_and_verification.sql, which explains their order.
ALTER TABLE users ADD COLUMN IF NOT EXISTS full_name          VARCHAR(100);
ALTER TABLE users ADD COLUMN IF NOT EXISTS target_level       SMALLINT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS learning_goal      VARCHAR(20);
ALTER TABLE users ADD COLUMN IF NOT EXISTS daily_goal_minutes SMALLINT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS created_at         TIMESTAMPTZ;
ALTER TABLE users ALTER COLUMN created_at SET DEFAULT NOW();
ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login_at      TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified     BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE users ALTER COLUMN email_verified SET DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub         VARCHAR(255);
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_google_sub ON users (google_sub);
ALTER TABLE users ALTER COLUMN password DROP NOT NULL;
ALTER TABLE users ALTER COLUMN email TYPE VARCHAR(254);

ALTER TABLE lesson_info     ADD COLUMN IF NOT EXISTS book_code VARCHAR(20);
ALTER TABLE lesson_info     ADD COLUMN IF NOT EXISTS title_en  VARCHAR(255);
ALTER TABLE lesson_info     ADD COLUMN IF NOT EXISTS title_vn  VARCHAR(255);
ALTER TABLE lesson_info     ADD COLUMN IF NOT EXISTS content   JSONB;
ALTER TABLE lesson_lines    ADD COLUMN IF NOT EXISTS flag      SMALLINT DEFAULT 1;

ALTER TABLE user_lesson_part_progress ADD COLUMN IF NOT EXISTS score_pct SMALLINT;

ALTER TABLE lesson_records       ADD COLUMN IF NOT EXISTS is_old_data BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE vocab_trainer_record ADD COLUMN IF NOT EXISTS is_old_data BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE practice_record ADD COLUMN IF NOT EXISTS response_time_ms INTEGER;
ALTER TABLE practice_record ADD COLUMN IF NOT EXISTS category VARCHAR(20) DEFAULT 'practice';

ALTER TABLE competition_rooms    ADD COLUMN IF NOT EXISTS activity_type VARCHAR(64) NOT NULL DEFAULT 'all';
ALTER TABLE competition_rooms    ADD COLUMN IF NOT EXISTS lesson_ids JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE competition_rooms    ADD COLUMN IF NOT EXISTS word_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE competition_sessions ADD COLUMN IF NOT EXISTS lesson_tasks JSONB;

-- Permissions: '<resource>:<read|write|delete>' for each managed resource, plus extras.
INSERT INTO permissions (name, description)
SELECT r || ':' || a, 'Can ' || a || ' ' || r
FROM unnest(ARRAY['vocab', 'passage', 'book', 'question', 'grammar_rule', 'grammar_context', 'user']) AS r
CROSS JOIN unnest(ARRAY['read', 'write', 'delete']) AS a
ON CONFLICT (name) DO NOTHING;

INSERT INTO permissions (name, description) VALUES
    ('manage:access', 'Can sign in to the manage area'),
    ('support:read',  'Can read support tickets'),
    ('support:write', 'Can reply to and update support tickets'),
    ('student_progress:read', 'Can view students'' learning progress')
ON CONFLICT (name) DO NOTHING;

-- admin holds every permission; editor holds all but users and their progress;
-- analyst only views student progress. Re-running picks up
-- permissions added later.
INSERT INTO role_permissions (role, permission)
SELECT 'admin', name FROM permissions
ON CONFLICT DO NOTHING;

INSERT INTO role_permissions (role, permission)
SELECT 'editor', name FROM permissions
WHERE name NOT LIKE 'user:%' AND name NOT LIKE 'student_progress:%'
ON CONFLICT DO NOTHING;

INSERT INTO role_permissions (role, permission) VALUES
    ('analyst', 'manage:access'),
    ('analyst', 'student_progress:read')
ON CONFLICT DO NOTHING;
