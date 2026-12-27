# Release: word senses and HSK v3

Moves production to one `vocabulary` row per sense. The backend, the frontend and the database must change together: the new API fails on a database that is not migrated, and the old API fails on one that is.

**Do not merge into `main_2.0` or `master` before step 7.** Both pushes deploy at once.

Rehearsed on 2026-12-24 on a local copy of the dump of 2026-10-03 (PostgreSQL 17): path A below ran without errors in under a minute, and the new API answered on the result. Not rehearsed: path B, and the Docker commands on the VM.

All commands run on the VM in `/opt/yi-chinese` unless noted.

## 1. Before the maintenance window

From the workstation, in `YiChinese/`, copy the four files the migration reads. They are not in git.

```bash
scp vocabulary_filled.csv vocabulary_clean.csv vocabulary_changes.csv lesson_vocab_sense_review.csv <GCE_USER>@<VM_IP>:/opt/yi-chinese/
```

On the VM, check out the release beside the running code. This deploys nothing.

```bash
cd /opt/yi-chinese
git -C Learning fetch origin
git -C Learning worktree add --detach /opt/yi-chinese/release origin/dev_version_2.0
```

Define two helpers for the session:

```bash
sql() { docker compose exec -T db sh -c 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$1"; }
ask() { docker compose exec -T db sh -c 'psql -X -At -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<< "$1"; }
```

## 2. Find out which path applies

`main_2.0` has carried the code of `a36597b` since 2026-12-19, so production may be further along than the last dump that was examined (2026-11-01).

```bash
ask "SELECT to_regclass('lesson_passages') AS old_table, to_regclass('lesson_info') AS new_table"
ask "SELECT count(*) FROM information_schema.columns WHERE table_name = 'lesson_vocab_info' AND column_name = 'word_id'"
ask "SELECT count(*) FROM lesson_lines WHERE lesson_id ~ '^H[7-9]_'"   # path B only: fails on lesson_passages databases
```

| Result | Path |
| --- | --- |
| `lesson_passages` exists | **A**: run every step |
| `lesson_info` exists, no `word_id`, no HSK 7 to 9 lines | **A**, but skip the two renames in step 4 |
| `lesson_info` exists, no `word_id`, HSK 7 to 9 lines exist | **B**: the HSK v3 lessons are already live. Skip step 4 completely, and read the warning there |
| `word_id` exists | Already migrated. Stop |

## 3. Stop the app and back up

```bash
docker compose stop web api
mkdir -p backups
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > backups/full_before_senses.dump
docker compose exec -T db pg_restore -l < backups/full_before_senses.dump | grep -c "TABLE DATA"
```

The last command must print the number of tables. Copy the dump off the VM before going on.

## 4. Load the HSK v3 lessons (path A)

`schema.sql` and the two seeds must be the versions of `a36597b` here: the current ones need `word_id`.

```bash
cd /opt/yi-chinese
D=release/schema_sql_file
mkdir -p base
for f in schema insert_hsk_v3_lesson_lines insert_hsk_v3_lesson_vocab_info; do
  git -C release show a36597b:schema_sql_file/$f.sql > base/$f.sql
done
sql $D/rename_passage_id_to_lesson_id.sql
sql $D/rename_lesson_passages_to_lesson_info.sql
sql base/schema.sql
sql base/insert_hsk_v3_lesson_lines.sql
sql base/insert_hsk_v3_lesson_vocab_info.sql
sql $D/clear_old_hsk_progress.sql
```

Stop at the first error. Each file is one transaction, except `schema.sql`.

> **Path B: do not run `clear_old_hsk_progress.sql` without a decision.** It deletes completed HSK parts and hides HSK lesson answers. Once the v3 lessons are live, those rows can be real progress on the new lessons, and the script cannot tell them apart.

## 5. Migrate the vocabulary

Open a shell in a one-off container. The release is mounted at its real path, because the script finds the CSV files from its own location.

```bash
docker compose run --rm --no-deps -v /opt/yi-chinese:/opt/yi-chinese \
  -w /opt/yi-chinese/release/web_app --entrypoint bash api
```

Inside it, install `pg_dump` 18 (the image has none, and an older one refuses this server), then do the trial run:

```bash
apt-get update && apt-get install -y postgresql-common
/usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
apt-get install -y postgresql-client-18
python scripts/migrate_vocabulary.py
```

It must end with `all checks passed; rolled back`. Then commit, with the database name that it printed:

```bash
python scripts/migrate_vocabulary.py --apply <DB_NAME>
exit
```

It must end with `all checks passed; committed`. On any failure nothing has changed; do not go on.

## 6. Finish the schema and content

```bash
for f in link_saved_words_to_senses schema add_is_old_data add_analyst_role \
         insert_hsk_v3_lesson_lines insert_hsk_v3_lesson_vocab_info \
         insert_hsk_v3_grammar insert_hsk_v3_translation \
         delete_empty_hsk_parts clear_old_hsk_titles \
         insert_hsk_v3_lesson_info_titles; do
  echo "== $f"; sql release/schema_sql_file/$f.sql || break
done
```

Optional: `insert_books_lesson_info_titles.sql` also adds 100 books that have no lesson text in production. Run it only if they should be listed.

Every user starts as `student`. If production had no roles before this release, name the admins:

```bash
docker compose run --rm --no-deps -v /opt/yi-chinese:/opt/yi-chinese \
  -w /opt/yi-chinese/release/web_app --entrypoint python api ../schema_sql_file/set_user_role.py <username> admin
```

Check the result:

```bash
ask "SELECT hsk_level, count(DISTINCT cn) FROM vocabulary WHERE hsk_level IS NOT NULL GROUP BY 1 ORDER BY 1"
```

Expected, HSK1 to HSK9: 533, 756, 937, 967, 1059, 1115, 1863, 1861, 1870.

## 7. Deploy the code

1. Merge `dev_version_2.0` into `main_2.0` (Learning). Wait until its deploy workflow succeeds; it starts `api`.
2. Merge `dev` into `master` (yi-chinese-manage). Its workflow starts `web`.

In this order: starting `web` also starts `api`, which would still be the old image.

## 8. Verify

```bash
docker compose ps
docker compose logs --since 10m api | grep -iE "error|traceback"
```

In a browser:

- Sign in, and open an HSK lesson and its vocabulary.
- Free mode shows words for HSK 1 and HSK 9.
- In a book lesson, tap a word with several meanings, save one, and reload.
- In `/manage/passage`, add and remove one meaning of a word.

Then clean up:

```bash
git -C Learning worktree remove /opt/yi-chinese/release
```

## Roll back

This loses everything learners did after step 3.

```bash
cd /opt/yi-chinese
docker compose stop web api
docker compose exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
docker compose exec -T db sh -c 'pg_restore --exit-on-error -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < backups/full_before_senses.dump
git -C Learning checkout a7b31f4
git -C yi-chinese-manage checkout 2b78020
docker compose up -d --build api web
```

Before the next deploy, revert the merges on GitHub and check out `main_2.0` and `master` again on the VM.

## Mobile app

Saving a word needs `word_id`. Versions of `chinese_learning` that send the word itself get a 422 on save after this release; the rest of the app is not affected by that change.
