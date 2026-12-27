# Project Overview

YiChinese: an e-learning platform for Chinese (HSK 1–9). This repo (`Learning/`) is the **JSON-only Flask API**. Jinja templates and `static/` have been removed; every UI lives in a sibling repo:

| Client | Location | Talks to the API via |
| --- | --- | --- |
| Learner + admin web (Next.js, basePath `/manage`) | `../yi-chinese-manage` (separate git repo) | Session cookie, `credentials: "include"` |
| Mobile app (Flutter) | `../chinese_learning` | `Authorization: Bearer <token>` |

Work only inside `Learning/` unless the request explicitly names another repo.

# Tech Stack

- **API:** Python 3.12, Flask, Flask-Login, Flask-SocketIO, Flask-Limiter, Pydantic v2
- **Database:** PostgreSQL via SQLAlchemy ORM (`web_app/entity/database.py`)
- **Media:** Google Cloud Storage (`service/gcs_service.py`); Flask routes only `redirect` to GCS URLs
- **Speech check:** Vosk (`models/vosk-model-small-cn-0.22`) + ffmpeg
- **Prod:** Docker, `gunicorn -k eventlet`, deployed to GCE by `.github/workflows/deploy.yml` on push to `main_2.0`

# Global Execution Rules

## 1. Clarify Intent Before Planning

Every plan starts from a **clear intent**: you can state in one sentence _what_ changes, _for whom_ (learner, admin, mobile, DB), and _what done looks like_. When you cannot, ask before planning or writing code.

Ask the user (batch all questions into one message, each with your recommended answer) when any of these hold:

- The goal, user-facing outcome, or acceptance criteria are vague ("improve", "fix up", "make better", "clean").
- The request admits two or more reasonable implementation strategies with different trade-offs.
- It duplicates or conflicts with existing functionality (search `entity/` and `routes/` first, and name what you found).
- It changes an API contract consumed by `yi-chinese-manage` or `chinese_learning` (URL, request body, response shape, auth).
- It touches the DB schema, deletes data, or needs a migration / seed SQL.
- It needs third-party services, paid subscriptions, credentials, or manual human setup.
- Scope is unclear: which HSK levels, which roles, which clients, learner vs. admin API.

Proceed without asking only when the intent is clear and the change is local (a bug with an obvious fix, a rename, a test for existing code you were asked to test).

## 2. Communication Constraints

- **No conversational filler:** Do not explain every action, provide summaries for each item, or narrate your thought process.
- **Output only code:** Execute the task directly. Only provide explanations if explicitly asked to do so.
- **No Git operations:** Do not commit code after completing a task.

## 3. Coding Standards

- **Performance:** Prioritize optimal performance and readability in all code structures.
- **Database Queries:** Use SQLAlchemy ORM methods exclusively in new or updated code. Raw SQL survives only in legacy spots (`entity/record/`, `scripts/`); convert it when you touch it.
- **Layering:** Follow the entity layering below. Routes never touch `SessionLocal` or ORM objects directly.
- **Testing:** Always write unit tests for **new** code and ensure they pass. For **old/existing** code, only write or update tests if explicitly requested.
- **Housekeeping:** When modifying files in a directory, clean up unused imports, dead code, or unneeded items within that specific scope.

# Architecture

## Request flow (layering)

`routes/<domain>/*_routes.py` → `entity/<model>/service.py` → `entity/<model>/repository.py` → `entity/<model>/entity.py`

| Layer | Responsibility |
| --- | --- |
| `entity.py` | SQLAlchemy model on `entity.database.Base` |
| `repository.py` | DB queries only; receives a session |
| `service.py` | Validation (`entity/validation.py` helpers), session lifecycle (`SessionLocal` commit / rollback / `remove()`), returns **plain dicts**; raises `<Model>ServiceError` with `status_code` |
| `schemas.py` | Pydantic v2 request models (e.g. `VocabQuery`) |
| `routes/` | Blueprint; parses body with `routes/validation.parse_body`, maps `ServiceError` to JSON |

Response envelope everywhere: `{"success": true, "data": ...}` or `{"success": false, "error": "...", "details"?: ...}` (422 for schema failures, 401 signed-out, 403 missing permission).

## Adding an endpoint / feature

1. Model + repository + service + (schemas) under `entity/<model>/`; export from its `__init__.py`.
2. Blueprint under `routes/<domain>/`; export from its `__init__.py`.
3. Register the blueprint in `web_app/app.py`.
4. Admin blueprints: prefix `/api/admin/<resource>` and call `guard_admin_blueprint(bp, "<resource>")` (`routes/auth/permissions.py`: GET / `POST .../query` → `read`, DELETE → `delete`, other writes → `write`).
5. Heavy routes: apply `limiter` / `HEAVY_LIMIT` from `service/rate_limit.py`.
6. Tests in `tests/entity/` (service/repository) and `tests/routes/` (blueprint).

## Auth

- Web: Flask-Login session cookie. Mobile: signed bearer token (`service/token_service.py`), loaded by `request_loader` in `app.py`, so any `@login_required` route accepts both.
- Unauthenticated requests return JSON 401 (no login page).
- Free learning: visitors may read lessons 1-2 of each HSK level. Lesson content routes call `lesson_access_error(*lesson_ids)` (`routes/auth/lesson_access.py`) instead of `@login_required`; keep it in step with `yi-chinese-manage/lib/lessons/freeLessons.ts`. Routes that save progress stay `@login_required`. Visitors send their language in `X-UI-Language`.
- Roles/permissions: `entity/role/`; permission strings are `<resource>:read|write|delete`, plus `manage:access`. Roles: `student`, `editor` (content), `analyst` (only `student_progress:read`), `admin`.

## Runtime gotchas

- Prod runs under eventlet: `app.py` applies the `psycogreen` patch before any DB import, and `entity/database.py` uses `NullPool`. Keep both; a pooled engine causes 504 gateway timeouts.
- `get_session()` is a generator; services use `SessionLocal()` + `SessionLocal.remove()` directly.
- CORS allows only origins in `FRONTEND_ORIGIN` (comma-separated) with credentials.

# Project Structure

```text
Learning/
├── CLAUDE.md
├── FE_CHANGES_FROM_DEV.md      # Port list: legacy Jinja features still to rebuild in Next.js, with API contracts
├── FRONTEND_GUIDELINES.md      # Legacy Jinja design system (colors, layout); reference when porting UI
├── .github/workflows/deploy.yml
├── schema_sql_file/
│   ├── schema.sql              # Full schema, grouped by domain
│   ├── insert_hsk_v3_*.sql     # HSK v3 seed data (grammar, lesson lines, vocab info, translation, part titles; titles go after clear_old_hsk_titles.sql)
│   ├── rename_*.sql            # One-off migrations
│   ├── clear_old_hsk_progress.sql # One-off: clears progress on the old HSK lessons, run before migrate_vocabulary.py
│   ├── delete_empty_hsk_parts.sql # Deletes old HSK lesson parts that have no lines, words or content
│   ├── clear_old_hsk_titles.sql # Clears the titles HSK 1-6 parts kept from the old lessons
│   ├── link_saved_words_to_senses.sql # One-off, after migrate_vocabulary.py: keys user_saved_word by sense (word_id), one row per sense of each old saved word
│   ├── add_user_profile_and_verification.sql # Profile, Google sign-in and email verification columns; run before deploying that API
│   ├── RELEASE_WORD_SENSES.md  # Production runbook: order of the scripts above, checks, rollback
│   ├── update_schema.py
│   ├── set_user_role.py        # Grant a role to a user
│   └── change_password.py
├── scripts/
│   ├── run-pre-dev.ps1 / .bat  # Create web_app/.venv (Python 3.12) + install requirements
│   ├── run-dev.ps1 / .bat      # Start the dev server (python app.py)
│   ├── run-pre-prod.sh / run-prod.sh
│   └── import-books.sh
└── web_app/                    # App root: imports are relative to here (`from entity...`, `from routes...`)
    ├── app.py                  # Flask app, CORS, Flask-Login, blueprint registration, GCS media redirects
    ├── number_part.py          # Hardcoded HSK 1 Lesson 5 (numbers) vocab, used by lesson/vocab routes
    ├── Dockerfile, docker-entrypoint.sh, requirements.txt, .env.example
    ├── entity/
    │   ├── database.py         # Engine (NullPool), Base, SessionLocal
    │   ├── validation.py       # Shared field validators, HSK_LEVELS
    │   ├── query_schemas.py    # Shared Pydantic query/pagination models
    │   └── <model>/            # entity.py, repository.py, service.py, schemas.py
    ├── routes/
    │   ├── validation.py       # parse_body / RequestValidationError
    │   └── <domain>/           # *_routes.py (learner) and *_crud_routes.py (admin)
    ├── service/                # Cross-cutting services (see below)
    ├── scripts/                # One-off data import/update scripts; clean_vocabulary.py cleans the vocabulary CSV, approve_vocabulary_senses.py turns reviewed fixes into its overrides, migrate_vocabulary.py loads the result into `vocabulary`, drops the two old tables, links each lesson word to its sense and sets the HSK levels (trial run unless `--apply`)
    ├── i18n/                   # en.json, vi.json
    ├── models/                 # Vosk speech-to-text model
    └── tests/                  # entity/, routes/, scripts/, service/ + a few top-level route tests
```

## Entities (`web_app/entity/`)

| Model | Purpose |
| --- | --- |
| `book` | Topic book metadata (`book_code` e.g. `AML`, localized names) |
| `passage`, `lesson_line`, `passage_vocabulary` | Lessons (passages), their lines, and their vocab links (`lesson_vocab_info`, one row per sense: `word_id`) |
| `learning_unit` | Question-bank unit → its words; feeds the practice recommender |
| `vocabulary` | Dictionary words, one row per sense, so `cn` is not unique; `cards.word_cards` gives one card per word; `hsk_level` is read-only and comes from the lessons (`levels.py`: call `VocabRepository.refresh_levels` after changing `lesson_vocab_info`); `pinyin_search.py` for pinyin lookup. Use this, never `chinese_dict` (does not exist) |
| `grammar_rule`, `grammar_context` | Grammar points and their example contexts |
| `translation` | Multilingual translations of lesson content |
| `question` | Practice/quiz questions |
| `learning` | Read-only learner state: mastered, unsure, review, recommendations |
| `progress`, `record` | Practice/lesson progress records (record still has raw SQL) |
| `user_learning_state`, `user_lesson_milestone`, `user_lesson_part_progress` | Per-user progress |
| `user_saved_word` | Senses a user saved from a book lesson: one row per `word_id` (`cn` repeats its word). `/api/vocab/saved` takes `{lesson_id, word_id}`; `/api/vocab/lookup-batch` lists each word's `senses` to pick from |
| `competition` | Learn Together rooms (vocab / lesson / book modes) |
| `user`, `role` | Accounts, roles, permissions. `user/profile_service.py`: optional learner details; `user/google_service.py`: finds or creates the account of a Google identity (`password` is NULL until the owner sets one) |
| `email_verification` | The latest emailed code per unverified account (hashed, 15 minutes, 5 tries) |
| `support` | Support tickets |

## Routes (`web_app/routes/`)

| Prefix | Blueprint(s) | Audience |
| --- | --- | --- |
| `/api/vocab` | `vocab_bp` | Learner: vocab study, review, speaking check |
| `/api/lesson` | `lesson_bp` | Learner: lessons, lesson trainer tasks, milestones |
| `/api/practice` | `practice_bp` | Learner: practice sessions |
| `/api/competition` | `competition_bp` (+ Socket.IO in `service/competition_socket.py`) | Learn Together |
| `/api/translation`, `/api/i18n` | read endpoints | Learner |
| `/api/support` | `support_bp` | Learner |
| `/api/auth` | `auth_bp`, `verification_bp` | Login, register, logout, `me`, mobile `token`, `config`, `google`, `verify-email` (`/send`) |
| `/api/user` | `user_bp`, `profile_bp` | Profile (`PUT /profile`), stats, preferences (font, script, UI language), change password |
| `/api/admin/{vocab,user,passage,question,book,grammar_rule,grammar_context,support}` | `*_crud_bp` | Admin (permission-guarded) |
| `/api/admin/passage/<id>/lines`, `/api/admin/passage/<id>/vocabulary` | `passage_line_crud_bp`, `passage_vocab_crud_bp` | Admin |
| `/api/admin/import` | `bulk_import_bp` | Admin: spreadsheet import of vocabulary, lessons, grammar rules, grammar contexts, translations (checks the permission of each kind itself) |
| `/practice_image`, `/practice_audio`, `/audio`, `/lesson_audio`, `/lesson-image`, `/lesson-cover` | `app.py` | GCS redirects |

## Services (`web_app/service/`)

| File | Purpose |
| --- | --- |
| `bulk_import/` | Spreadsheet import: `parser.py` reads the file, one importer per kind, `jobs.py` checks then saves in small background batches. Jobs are in memory, so it needs the single worker; importers must not flush (the preview rolls back) |
| `competition_socket.py` | Socket.IO events for Learn Together rooms |
| `gcs_service.py` | Builds GCS URLs for audio/images/covers |
| `google_auth_service.py` | Verifies Google ID tokens (`GOOGLE_CLIENT_ID`; unset = off) |
| `i18n_service.py` | Current UI language (`get_current_lang`) |
| `lesson_task_service.py` | Lesson trainer task sampling and HSK-level normalization |
| `mail_service.py` | Plain-text mail over SMTP (`SMTP_*`, `MAIL_FROM`; unset = off, and nobody is asked to verify) |
| `rate_limit.py` | Flask-Limiter setup, `limiter`, `HEAVY_LIMIT` |
| `token_service.py` | Signed mobile bearer tokens |

# Commands (run from `web_app/`)

```powershell
.\.venv\Scripts\python.exe app.py
```

```powershell
.\.venv\Scripts\python.exe -m pytest tests
```

Tests use no `conftest.py`: each file appends `web_app/` to `sys.path`, builds a fresh Flask app per fixture, and monkeypatches services so no DB is touched. Follow that pattern.

# Keeping This File Current

When a change adds, removes, or renames an entity, blueprint, URL prefix, service, script, or env var, update the matching table above in the same task.
