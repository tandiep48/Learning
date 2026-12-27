-- Adds profile details, activity dates, Google sign-in and email verification to users.
-- Run BEFORE deploying the matching API: its user queries read these columns.
-- Re-runnable. schema.sql carries the same definitions.
BEGIN;

-- Profile details the learner fills in (all optional).
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS full_name          VARCHAR(100);
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS target_level       SMALLINT;
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS learning_goal      VARCHAR(20);
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS daily_goal_minutes SMALLINT;

-- Activity dates. The default is set afterwards, so accounts that exist now keep
-- created_at NULL (unknown) instead of getting today's date.
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS created_at    TIMESTAMPTZ;
ALTER TABLE public.users ALTER COLUMN created_at SET DEFAULT NOW();
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ;

-- Added as TRUE, then defaulted to FALSE: accounts that exist now count as verified,
-- later ones start unverified. A re-run skips the ADD, so it verifies nobody.
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE public.users ALTER COLUMN email_verified SET DEFAULT FALSE;

-- Google sign-in: such an account has no password until its owner sets one.
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS google_sub VARCHAR(255);
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_google_sub ON public.users (google_sub);
ALTER TABLE public.users ALTER COLUMN password DROP NOT NULL;
ALTER TABLE public.users ALTER COLUMN email TYPE VARCHAR(254);

-- The latest code emailed to each unverified account (hashed).
CREATE TABLE IF NOT EXISTS public.email_verifications (
    user_id    BIGINT PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    email      VARCHAR(254) NOT NULL,
    code_hash  CHAR(64)     NOT NULL,
    attempts   SMALLINT     NOT NULL DEFAULT 0,
    sent_at    TIMESTAMPTZ  NOT NULL,
    expires_at TIMESTAMPTZ  NOT NULL
);

COMMIT;
