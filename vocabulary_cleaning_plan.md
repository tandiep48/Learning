# Clean and Normalize `vocabulary.csv`

## Goal

Turn `YiChinese/vocabulary.csv` (51,165 rows, 50,269 words) into a clean source for rebuilding the `vocabulary` table, and set `hsk_level` from `lesson_vocab_info` instead of from `tags`.

Done means: every check in [Acceptance checks](#acceptance-checks) passes, and every change is either made by a listed rule or approved in the review file.

This plan runs **before** the sense mapping in `vocab_word_id_consolidation_plan.md`. Lessons must not be mapped to senses that are about to be repaired or merged.

All counts below were measured on the CSV and the local database before it was migrated. Production: see [Production trial](#production-trial).

## Order of work

| Step | Work | Output |
| --- | --- | --- |
| 1 (**done**) | Automatic text cleanup | Safe fixes, all logged |
| 2 (**done**) | Repair the multi-sense words | Reviewed senses |
| 3 (**done**, except listening to the recordings) | Fix the remaining rows by hand | Reviewed rows |
| 4 (**local database migrated 2026-12-21; not released**) | Rebuild `vocabulary` from the clean CSV, and drop `sematic_diffculty` and `chinese_stroke_info` | One table |
| 5 (**local database migrated 2026-12-21; not released**) | Map lessons to senses (`word_id`) | `lesson_vocab_info` |
| 6 (**local database migrated 2026-12-21; not released**) | Set `hsk_level` from `lesson_vocab_info` | Final levels |

The schema for `word_id` is described in the consolidation plan. Where the two plans differ, this one applies.

## Ground rules

- Work only on the `dev_version_2.0` branch. Do not merge `dev` or any other branch into it, and do not commit until asked.
- `vocabulary.csv` is never edited. The script reads `vocabulary_filled.csv`, which is the original with the [empty values](#empty-values) fixed, and writes new files.
- An `id` is never changed or reused. When two rows merge, the lowest id stays.
- `audio_key` is never renamed, because it names a real file in Cloud Storage.
- Manual fixes live in an overrides file, so a rerun gives the same result.
- Anything a rule cannot decide goes to the review file. The script does not guess.

## Step 1: Automatic cleanup

**Done** by `web_app/scripts/clean_vocabulary.py`. It made 64,295 changes: 51,100 only turn `corpus_count` into an integer, 11,760 are tags, and the other 1,435 are text, `pos`, semantic tag and stroke fixes. No id or `audio_key` changed. What is left for a decision is listed in `vocabulary_review.csv`.

| Column | Rule | Rows |
| --- | --- | --- |
| All text | Unicode NFC, trim, remove non-breaking and zero-width characters, collapse double spaces | `16831` (`争夺`), `21935`, `11383`; NFC: 13 in `vn`; double spaces: 17 in `en`, 52 in `vn` |
| `en`, `vn` | Remove trailing `,` `;` `，` `；` | Trailing punctuation, including the `:` headers handled in step 2: 430 in `en`, 754 in `vn` |
| `en`, `vn` | Full-width punctuation to normal punctuation. Rows that contain Chinese text go to review instead | 1 in `en`, 7 in `vn`; 5 to review |
| `en`, `vn` | Fix spaces around commas; keep `...` and numbers such as `1,000` | 18 in `en`, 21 in `vn` |
| `vn` | Remove a Sino-Vietnamese reading before the meaning (`PHÚC: hạnh phúc`). Added in step 2 | 196 |
| `pos` | Always use `Noun / Verb` spacing; map `Number` to `Numeral` and `Verb phrase` to `Verb Phrase` | 16 without spaces, 2 renamed |
| `semantic_tags` | Remove a tag outside the six normal values when a normal one remains (`Adjective, Abstract`). Added in step 3 | 43 |
| `tags` | Trim, lowercase, remove duplicates, **remove `h1` to `h7`** | 11,695 rows have a level tag; 65 more are only lowercased. 干涉 (6837) had no other tag, so its `tags` is now empty |
| `word_length`, stroke lists | Recalculate after `cn` or `zh` changes | `16831`, `11383` |
| `corpus_count`, `freq` | Empty becomes `NULL`, not 0 | 67 each |
| `corpus_count` | Decimal to integer | All |

Column names change to match the table: `py` → `pinyin`, `en` → `meaning_en`, `vn` → `meaning_vn`, `sematic_difficulty` → `semantic_difficulty`, `sematic_tags` → `semantic_tags`.

The level tags are removed so that the table does not hold two conflicting levels. They remain in the original CSV.

## Empty values

**Done** in `YiChinese/vocabulary_filled.csv` (51,167 rows). Each filled value is listed in `YiChinese/vocabulary_null_fixes.csv` with how it was found.

| Empty value | Rows | Filled with |
| --- | --- | --- |
| `sematic_difficulty`, `sematic_tags` | 65 (ids 51864 to 51928) | Judged against similar words already in the file. Please review |
| `愈演愈烈`, `损人利己` (missing from the CSV) | 2, added as ids 51929 and 51930 | Pinyin, meanings and audio from the database; strokes calculated with the formula that reproduces every existing row; difficulty and tags judged |
| `corpus_count` | 67 | **Left empty.** It is a count from a text collection, so it cannot be worked out |

- **Cleared:** the same 65 rows had `freq = 1.0`, which was wrong. `freq` is calculated from `corpus_count`, and 1.0 is the score of `的`, the most common word. They are now empty.
- In the database, `vocabulary.hsk_level` is empty for 39,493 words. That is correct for words that no HSK lesson teaches, and step 6 sets the rest.
- New ids for database-only words now start at 51931.

## Step 2: Repair the multi-sense words

This is the largest data problem. It affects 689 words (1,585 rows), and 579 of those words are used in lessons.

The rows appear to come from one merged definition that was split, with English and Vietnamese then paired **by position**. The pairing is often wrong:

| Word | Row | English | Vietnamese | Problem |
| --- | --- | --- | --- | --- |
| 苗 | 4538 | sprout | `MIÊU:` | A reading, not a meaning |
| 苗 | 29214 | Hmong or Miao ethnic group | mầm, mạ | Means "sprout", so it belongs to 4538 |
| 吨 | 3073 | metric ton | `tấn (` | Cut in half |
| 吨 | 29161 | thousand kilograms | `000 kg)` | The other half |
| 平台 | 3734 / 29188 | platform / platform | sân thượng / nền tảng | Same English for two meanings |

What is affected:

- **137 words** have a first row whose Vietnamese is only a reading header such as `BẠT:`. 119 of them are in lessons.
- **28 words** have senses with the same or nearly the same English.
- Some definitions were cut at a number, such as `吨` above and row `10402` (`1 mu=` / `0667 hectares)`).

Method:

1. Export all 689 words with every sense, the old merged definition from the database, and a lesson example.
2. For each word, propose one action per row: `keep`, `edit`, `merge into <id>` or `delete`.
3. Pair English and Vietnamese by meaning, not by position.
4. Merge rows that are only wording differences. Split only when a learner would see a different meaning.
5. Give senses that stay separate a different English text, for example "platform (terrace)" and "platform (online, forum)".
6. You review the proposals, starting with the 137 header words.

Removed readings such as `MIÊU:` are kept in the change log. 196 more rows had a reading before the meaning (`PHÚC: hạnh phúc`); an automatic rule now removes it.

### Proposals

`YiChinese/vocabulary_sense_review.csv` has one line per sense: 1,591 lines for the 689 words, plus 6 single-sense words whose reading header left a wrong meaning. The words with a header come first.

| Action | Rows |
| --- | --- |
| `keep` | 386 |
| `edit` | 942 |
| `merge` | 261 |
| `delete` | 2 (`29450` 梅花 "apricot", `29639` 增 "surname Zeng") |

All were approved on 2026-12-20. 547 words still have several senses (1,180 rows), and the file has 50,904 rows. Besides the meanings, the proposals correct `pos`, 33 pinyin values and the traditional form of 16 rows (`发` "hair" is 髮, `钟` is 鐘). Strokes are recalculated from the new form.

The proposals were written from the data and the lesson sentences, not checked against a printed dictionary. Look closely at:

- **Corrected pinyin.** The audio name did not change, so these 33 recordings are in the listening list of step 3.
- **Meanings the lesson teaches but the row did not have**, such as 背 "memorize" (2195) or 及 "and" (13408). The reason says "Added".
- **Meanings that no row holds:** 潮 "damp", 扎 `zā` "tie", 糊 "batter", 核 "verify". Step 3 proposes to add the first, third and fourth to a row with the same character and no new audio. 扎 `zā` stays out, because it has its own reading and no recording.

### How to approve

1. Correct any proposed column in the file if needed.
2. Write `yes` in `approved` on any line of a word, or `no` to hold it back. One mark covers the whole word.
3. Run `approve_vocabulary_senses.py` (add `--all` to approve every word not marked `no`). It reads the review files of steps 2 and 3 and writes `vocabulary_overrides.csv`. For a row in both files, step 3 counts.
4. Run `clean_vocabulary.py`.

## Step 3: Rows to fix by hand

| Problem | Rows | Example |
| --- | --- | --- |
| Vietnamese text in the English column | 15 | `20003` 铁饭碗 is swapped; `15181` 林芝 is cut across both columns |
| Unclosed brackets in single-sense words | 19 | `13590` `split heaven and earth apart (idiom` |
| Exact duplicate | 1 pair | `极了` (the merge is proposed in step 2) |
| Two spellings of one word | 11 pairs | `T恤` / `T 恤`, `比尔·盖茨` / `比尔盖茨` |
| Audio name does not match the pinyin | 2, plus the 33 rows whose pinyin step 2 corrected | `304` 长 `cháng` uses `zhang_304`; `828` 还 `huán` uses `hai_828` |
| `semantic_tags` outside the six normal values | 110 | `Adjective`, `Pronoun`, `Location` |
| Wrong simplified form | 1 | `51906` `馀额` is `余额`, which already exists as `9650` |
| Missing tone mark | 1 | `51924` 子账户 `zi` should be `zǐ` |

**Proposals.** `YiChinese/vocabulary_row_review.csv` has 126 rows: 111 edits, 13 merges and 2 deletes. All were approved on 2026-12-20. `vocabulary_clean.csv` now exists with 50,889 rows and no problem left, and every lesson word is in it.

- `另…` and `…分之…` stay separate from `另` and `分之`, because they are sentence patterns.
- The six names written twice, and `比尔·盖茨`, keep the lowest id but take the standard spelling with the dot.
- `12882` 比起彼伏, a typo, merges into the higher id `15727` 此起彼伏, because its audio says `bǐ`. This is the one exception to "the lowest id stays".
- The typo `17840` 自已 merges into `533` 自己. `learning_units` uses the typo in 6 rows, so step 4 must correct them there too.
- `15186` and `15475` are not words, and are deleted.
- 66 rows have only a part of speech as semantic tag; each gets a proposed normal tag.

**Recordings.** `YiChinese/vocabulary_audio_check.csv` lists 35 recordings to listen to: the 33 rows whose pinyin was corrected in step 2, and 304 and 828. Without counting tones, only 6 audio names in the whole file differ from the pinyin, not 234.

- Not every spelling pair is a duplicate: `另` and `另…` may both be wanted. Check `learning_units` before merging, because it stores words as text.
- Most audio differences are only `ü` written as `u`. The script treats `ü`, `u` and `v` as equal and lists only the rest. Those need listening, because the recording itself may be the wrong reading.

## Left unchanged on purpose

- **English capitals.** 26,696 entries start with a capital, but names such as `王明` are tagged `Noun`, so a rule would damage names.
- **Pinyin spacing.** 13,284 of 32,547 two-character words are written `zhú bù` rather than `zhúbù`. Admin vocabulary search already ignores spacing.
- **`;` inside a meaning.** It separates groups of synonyms.
- **Neutral-tone pinyin** such as `de`, `ma`, `le`. It is correct.
- **Words with letters or digits**, such as `卡拉OK` and `90后`. Their 0-stroke entries are correct.

## Step 4: One `vocabulary` table

`vocabulary` replaces `sematic_diffculty` and `chinese_stroke_info`, and both are dropped.

### What was checked

- `vocabulary` has **none** of these columns today. It has only `id`, `cn`, `pinyin`, `meaning_en`, `meaning_vn`, `audio_key`, `hsk_level` and `source`.
- `vocabulary.csv` has **all** of them. For every word in both places, the old value matches the CSV: 0 differences.
- **164 words** have data in the old tables but are not in the CSV. Their values must be copied before the drop.
- No view, function or trigger uses the old tables.

### New columns

| Old table and column | New `vocabulary` column | Type |
| --- | --- | --- |
| `sematic_diffculty.sematic_difficulty` | `semantic_difficulty` | `NUMERIC` |
| `sematic_diffculty.tags` | `semantic_tags` | `TEXT` |
| `chinese_stroke_info.zh` | `zh` | `VARCHAR(100)` |
| `total_strokes_cn`, `total_strokes_zh`, `word_length` | Same names | `INTEGER` |
| `strokes_cn`, `strokes_zh` | Same names | `TEXT` |
| `strokes_difficult_cn`, `strokes_difficult_cn_norm`, `strokes_difficult_zh`, `strokes_difficult_zh_norm` | Same names | `NUMERIC` |
| Only in the CSV: `freq` | `freq` | `NUMERIC` |
| Only in the CSV: `pos` | `pos` | `VARCHAR(50)` |
| Only in the CSV: `tags` | `tags` | `TEXT` |
| Only in the CSV: `corpus_count` | `corpus_count` | `INTEGER` |

`sematic_diffculty.tags` holds values such as `Object, Action`, so it becomes `semantic_tags`. It is not the CSV's `tags` column.

All new columns allow `NULL`. They need no index, because nothing filters by them.

### Code to change

No app calls the stroke API, and no route calls the hard-word functions. They were removed on 2026-12-20 instead of rewritten. Not released yet.

| Code | Action |
| --- | --- |
| `entity/vocabulary/entity.py` | With the migration: add the 16 columns as `deferred`, so existing word queries do not load them. Remove `unique=True` from `cn` as part of the `word_id` change |
| `entity/sematic_difficulty/` | Deleted |
| `entity/chinese_stroke_info/`, `routes/chinese_stroke_info/` | Deleted, and the blueprint removed from `app.py` |
| `get_hard_semantic_*` and `get_hard_stroke_*` in `entity/learning/` | Deleted |
| `tests/entity/test_chinese_stroke_info_service.py`, `tests/routes/test_chinese_stroke_info_routes.py` | Deleted |
| `tests/entity/test_learning_service.py`, `tests/entity/test_trainer_record_old_data.py` | Hard-word cases removed |
| `scripts/update_h4_and_dict.py` | Deleted, because it writes to both old tables. It also loaded the HSK 4 lessons from `H4_flag.json`; restore that half from git if it is needed again |
| `schema_sql_file/schema.sql` | With the migration: add the columns and remove both tables |
| `CLAUDE.md` | Both entities, the route and the "hard words" mention removed |

If hard words return later, they need one query on `vocabulary`. It must take the highest difficulty per word, because 317 words have senses with different scores.

### Order

1. **Release the code removal.** This is safe now, because nothing uses that code. Do it first, so no running version reads a table that is about to be dropped.
2. **Back up** both tables and `vocabulary` with `pg_dump`.
3. **In one transaction:**
   1. Add the new columns.
   2. Empty `vocabulary` and load the clean CSV with its own ids. Do not use `ON CONFLICT (id) DO UPDATE` on the old rows: about 27,800 live ids belong to a different word. Drop the foreign keys on `cn` first, so that no linked row is deleted.
   3. Copy the old-table values for the 164 words that are not in the CSV.
   4. Run the checks below, and roll back if any fails.
   5. Drop both tables. This also removes the foreign key that blocks dropping `UNIQUE (cn)`.

```sql
DROP TABLE sematic_diffculty;
DROP TABLE chinese_stroke_info;
```

Do not add `CASCADE`. If something unexpected depends on a table, the drop should fail and not remove it silently.

### Migration script

`web_app/scripts/migrate_vocabulary.py` does parts 2 and 3, and then links the lessons (step 5) and sets the levels (step 6) in the same transaction. Without `--apply` it runs everything and rolls back.

Tried on 2026-12-20 on `chinese_migration_test`, a full copy of the local database. The local database `chinese` was migrated on 2026-12-21 with the same result; its backup is `YiChinese/backups/chinese_20261221_000853.dump`. Production is unchanged.

- `vocabulary` goes from 50,436 to 51,054 rows: 50,890 from the CSV and 164 live words that are not in it. These 164 take new ids from 51932 to 52095, because 157 of their old ids belong to other words in the CSV.
- `learning_units`: 6 rows move from 自已 to 自己. No other linked row changes.
- The tables are locked for about 10 seconds, also in a trial run.
- Wrong stroke values, empty values, a lesson that uses a deleted word, conflicting scores, an unknown foreign key and a view on an old table were each refused, and nothing changed.
- Restoring the backup brought back all 7 tables exactly. Drop the new foreign key first; the commands are at the top of the script. The corrected pinyin stays.

**The code and the database must change together.** The app now reads `lesson_vocab_info.word_id`, so its lessons fail on a database that is not migrated. The old app would show every sense as its own card on a migrated one:

| Measured on the copy | Before | Migrated, old code | Migrated, new code |
| --- | --- | --- | --- |
| HSK 1 to 6 lesson parts with a repeated word | 0 | 277 of 845 | 0 |
| Free mode, HSK1 words | 505 | 544 | 533 after step 6 |
| Repeated words on one page of 100 mastered words | 0 | 4 | 0 |

So steps 4, 5 and 6 go live as one release.

Seven of the 164 kept words have a level but are typos or notes: 嬴得, 诼步, 讲攻, 那(连), 站(动）, 把(介), 把(量). Step 6 removes their level. Learners have 28 records for 那(连) and 站(动）.

### Checks before the drop

1. Every word in `chinese_stroke_info` is in `vocabulary` with the same 10 values, except rows changed on purpose in steps 1 to 3.
2. Every word in `sematic_diffculty` has a `semantic_difficulty` in `vocabulary`.
3. No word lacks semantic or stroke data, because the empty values are already filled.
4. The same checks pass on production, which may hold other words.

## Step 5: Choose the `word_id` for each lesson word

`lesson_vocab_info` stores only the text of a word today, so the lesson's dialogue is the only evidence of which sense it teaches. Each pair of lesson and word is decided once, and `word_id` then stores the answer.

- **One sense:** 10,537 pairs need no decision. They take the only matching id.
- **Several senses:** 544 pairs (469 words) need one. All of them have at least one sentence in their lesson. Counted after steps 2 and 3.
- **The 2 added words** use ids 51929 and 51930.

### Rules, in order

1. **Translation first.** Compare the English and Vietnamese translations of the lines that contain the word with the meaning of each sense.
2. **Look at the whole word in the sentence.** In 行业, 行 is `háng`, not `xíng`.
3. **Prefer the new sense.** If a lesson uses two senses and an earlier lesson already teaches one, choose the other. If both are new, link both.
4. **Pinyin is only a hint.** Lesson pinyin has mistakes: `H2_25_2` writes 一只狗 as `zhǐ` instead of `zhī`.
5. **Never use the `h1` to `h7` tags.**

### Examples to use as tests

| Lesson | Word | Sentence | `word_id` |
| --- | --- | --- | --- |
| `H1_17_1` | 会 | 你会做面条儿吗？ | 70 "can" |
| `H1_20_1` | 会 | 小孩儿会很高兴。 | 29025 "will" |
| `H1_30_2` | 读 | 这个汉字我会读 | 88 "read" |
| `H1_8_2` | 读 | 在读大学 | 29027 "learn" |
| `H2_25_2` | 只 | 一只狗 | 237 `zhī`, although the lesson pinyin says `zhǐ` |
| `H2_8_1` | 站 | 地铁站 | 29049 "station", because `H1_10_2` already teaches "stand" |
| `H3_7_1` | 还 | 怎么还没到 | 310 `hái` "still", not 828 `huán` |

### Note: give 还 `huán` (828) a lesson

**Status:** decided. 828 is taught in `H2_19_2` as an `HSK2` word. Nothing has been changed yet.

**Problem.** Two lessons list 还 as a word, `H1_30_1` and `H3_7_1`, and both use `hái` (310). Sense 828 `huán` "return" would have no lesson and so no HSK level.

**Finding.** `H2_19_2` already uses `huán` twice, but does not list 还 as a word. Its pinyin is also wrong:

| Line | Sentence | Translation | Pinyin now | Correct |
| --- | --- | --- | --- | --- |
| `H2_19_2_4` | 你借了我的钱，要还我多少？ | how much do you need to return to me? | `yào hái wǒ` | `yào huán wǒ` |
| `H2_19_2_5` | 我借了十块，现在还给你一张。 | now I return one note to you | `xiànzài hái gěi nǐ` | `xiànzài huán gěi nǐ` |

**Plan.** Link 828 to `H2_19_2`. The lesson dialogue needs no new sentence, but translation practice does (see below).

1. **Done:** add the pair `H2_19_2`, 还 → 828 to the sense mapping, marked as an added link. The lesson seed deletes and reloads all HSK links, so a row added only in the database would be lost.
2. Correct the pinyin of the two lines in `lesson_lines`, in `lesson_info.content` and in the two lesson seeds, so that a reload does not bring the mistake back. **Done**
3. Listen to three recordings: `H2_19_2_4`, `H2_19_2_5` and the word audio `hai_828`. Record again any that says `hái`. Keep the same file names.
4. Add the four translation sentences below, with their audio.
5. Run step 6. 828 becomes `HSK2`, and 310 stays `HSK1`.

**Translation practice.** The `translation` table has 31 sentences for HSK2 lesson 19 (`H2_19_1` to `H2_19_31`). None of them uses 还 `huán`. The only 还 is in `H2_19_28` (这一部分数字我还算不清楚), which is `hái`. Add these, using only words taught by this point:

| New id | Chinese | Pinyin of 还 | English | Vietnamese |
| --- | --- | --- | --- | --- |
| `H2_19_32` | 你借了我五十块，什么时候还我？ | `huán` | You borrowed fifty yuan from me; when will you pay me back? | Bạn mượn tôi năm mươi tệ, khi nào thì trả lại tôi? |
| `H2_19_33` | 我明天去图书馆还书。 | `huán` | I'm going to the library tomorrow to return the books. | Ngày mai tôi đến thư viện trả sách. |
| `H2_19_34` | 他数清楚了钱，就还给我了。 | `huán` | Once he had counted the money clearly, he gave it back to me. | Anh ấy đếm tiền rõ ràng xong liền trả lại cho tôi. |
| `H2_19_35` | 这本书我看完了，现在还给你。 | `huán` | I've finished reading this book, so I'm giving it back to you now. | Quyển sách này tôi đọc xong rồi, bây giờ trả lại cho bạn. |

- Add them to the source file of `generate_hsk_v3_translation_sql.py`. The seed empties the `translation` table before loading, so rows added only in the database would be lost.
- Upload the audio as `translation_audio/H2/H2_19_32.mp3` to `H2_19_35.mp3`. Check that each recording says `huán`, because automatic voices often read 还 as `hái`.
- In a translation id, the last number counts sentences in the whole lesson. The existing translation `H2_19_2` is sentence 2 of lesson 19, not part 2.
- The web app practises 15 random sentences at a time, so about 9 in 10 sessions will include at least one of these. The mobile app shows all of them.

**Effects**

- `H2_19_2` goes from 6 words to 7, and the HSK2 word total goes up by 1.
- Progress is stored by word, so a learner who has mastered 还 `hái` also counts as having mastered 还 `huán`.
- A learner who finished `H2_19_2` without mastering 还 will see its vocabulary step as not finished, unless a later step is already done.

The dictionary tags 828 as `h3`. That tag is not used, because levels come from the lessons.

**Check the other lines too.** The same wrong pinyin (`hái` for `huán`) appears in later lessons, such as `H4_19_3` (还给你), `H4_27_3` (还书), `H6_19_2` (把钱还上) and `H9_70_2` (还钱). The opposite mistake is in `H3_29_4` and `H3_37_2`, which say `huán` but mean `hái`. **Done:** `migrate_vocabulary.py` corrects these 9 lines, and both lesson seeds are corrected.

### Review

`YiChinese/lesson_vocab_sense_review.csv` has a proposal for every one of the 544 pairs, plus the added link of 还 828 to `H2_19_2`. Each row shows the sentence, its translations, all meanings, the proposed `word_id`, a confidence level and the reason. Low-confidence rows come first.

**Status:** all rows approved on 2026-12-20. The migration stops if a pair has no decision, or if a row is not approved.

- 560 rows: 521 high, 30 medium and 9 low confidence. 15 words use two meanings in the same lesson and are linked to both, such as 得 `de` and `děi` in `H2_3_4`.
- All examples in the table above come out right.

**Meanings that no row had.** Approved and added to the clean file:

| Lesson | Word | Use | Proposal |
| --- | --- | --- | --- |
| `H6_55_2` | 扎 | 扎紧 "tie tightly" | New row 51931 `zā`. It needs a recording |
| `H1_18_1` | 正 | 正好 "just right" | Add "exactly, just" to 822 |
| `H2_35_3` | 名 | 三十名客人 | Add the measure word for people to 10305 |
| `H6_49_3` | 赖 | 赖在别人头上 | Add "blame (sb. else)" to 29783 |
| `H7_64_3` | 筋 | Steel bars in concrete | Add "steel bar" to 29859 |

The 164 kept words therefore start at 51932.

**Wrong pinyin in other lesson lines.** Found while checking. **Decided on 2026-12-20: leave these as they are.** Only the 还 lines are corrected.

| Lesson | Word | Now | Correct |
| --- | --- | --- | --- |
| `H2_3_4` | 得 in 还得 | `dé` | `děi` |
| `H2_3_4`, `H2_19_2`, `H3_15_2` | 得 after a verb | `dé` | `de` |
| `H2_19_2` | 数 | `shù` | `shǔ` |
| `H2_25_2` | 只 | `zhǐ` | `zhī` |
| `H3_36_3` | 调 | `diào` | `tiáo` |
| `H6_17_2` | 同行 "peer" | `tóngxíng` | `tóngháng` |
| `H6_55_1` | 同行 "travel together" | `tóngháng` | `tóngxíng` |
| `H6_27_1` | 尽 | `jǐn` | `jìn` |
| `H6_36_3` | 蒙 "deceive" | `méng` | `mēng` |
| `H6_55_2` | 扎 | `zhā` | `zā` |
| `H7_5_1` | 闷 "stuffy" | `mèn` | `mēn` |
| `H7_7_1` | 盛 "fill" | `shèng` | `chéng` |
| `H7_74_2` | 曲 "song" | `qū` | `qǔ` |

Only the words in the review file were checked, so other lines may have the same problem.

### Code

| Part | Behaviour |
| --- | --- |
| `lesson_vocab_info` | The key is `(lesson_id, word_id)`. A foreign key on `(word_id, cn)` keeps the word and its sense in step, so a word that a lesson uses cannot be renamed |
| Lesson word cards | One card per word, with only the senses that lesson teaches |
| Search, word lookup and mastered words | One card per word, with all its senses, as today. Word lookup also lists each sense with its `word_id` in `senses` |
| Saved words (`user_saved_word`) | One row per saved sense: key `(user_id, lesson_id, word_id)`, foreign key on `(word_id, cn)`. `POST`/`DELETE /api/vocab/saved` take `{lesson_id, word_id}`; `GET` adds `senses`. A card shows only the saved senses. `link_saved_words_to_senses.sql` turns each old row into one row per sense of its word |
| Free mode | One card per word, with the senses of the chosen level |
| `POST /api/admin/passage/<id>/vocabulary` | Accepts `word_id`. For a word with several senses it is required; the 400 reply lists them in `details.senses` |
| `DELETE /api/admin/passage/<id>/vocabulary/<cn>` | Accepts `?word_id=`. Required only if the lesson links several senses of the word |
| Lesson seed `insert_hsk_v3_lesson_vocab_info.sql` | Holds the `word_id` of each link, and no longer creates words |

**Still open for the release**

- The admin page in `yi-chinese-manage` must show the senses and send `word_id`. Until then, adding a word with several senses gives an error.
- The saved-word popups in `yi-chinese-manage` and `chinese_learning` must let the learner pick a sense and send `word_id`. Until then, saving a word fails with 422. (`chinese_learning` also sends `passage_id` instead of `lesson_id`.)
- 扎 `za_51931` needs a recording.
- The four translation sentences with their audio, and the three 还 recordings to listen to (above).
- The release itself, in the order under [Production trial](#production-trial).

## Step 6: `hsk_level` from `lesson_vocab_info`

**Rule:** a sense's level is the lowest HSK level among the lessons that link to its `word_id`. A sense that no HSK lesson teaches gets `NULL`.

- Read the level from `lesson_id` (`H3_7_1` → 3), not from `lesson_info.hsk_level`, which mixes `H1` and `HSK1`.
- Store it as `HSK1` to `HSK9`, the format in `HSK_LEVELS`.
- Ignore book lessons such as `AML_1_1`.

The rule is in `web_app/entity/vocabulary/levels.py`. The migration, the admin API and the lesson seed all apply it.

### What changes

Measured by word, before the senses were mapped:

| Result | Words |
| --- | --- |
| Same level | 7,142 |
| HSK7 becomes HSK8 or HSK9 | 3,721 |
| Other level change, such as `苹果` 3 → 1 | 42 |
| Gains a level | 39 |
| Loses its level | 37 |

On the migrated copy, 11,025 senses have a level. Words per level, HSK1 to HSK9: 533, 756, 937, 967, 1,059, 1,115, 1,863, 1,861, 1,870. HSK1 includes the 11 number words. A word whose senses are taught at different levels counts in each.

49 words are taught at more than one level. They use the lowest level, unless the lessons teach different senses.

### Number words

`零` and `一` to `十` are among the 37 words that lose their level. They are taught in the Number part (`H1_5_99`), which is written in `number_part.py` and has no rows in `lesson_vocab_info`.

**Decided:** these 11 words are `HSK1`, as one named exception (ids 59 to 69). The other 26 words become `NULL`.

### HSK 7 to 9 in the apps

The API accepts HSK 1 to 9, but the vocabulary level lists in both apps stopped at 6. That hid the 5,594 words first taught at HSK 7 to 9.

| App | Change | Status |
| --- | --- | --- |
| `yi-chinese-manage` | Vocabulary filter, admin filters and forms, admin home page and level badges go up to HSK 9, from one shared list | Code changed, not committed |
| `chinese_learning` | Vocabulary filter goes up to HSK 9 | Code changed, not committed |
| `chinese_learning` | Free mode sends `HSK3` instead of `3`. The API matched no words for the old value | Code changed, not committed |

HSK 8 and HSK 9 show no words in free mode until step 6 has run. HSK 7 also lists the HSK 8 and HSK 9 words until then.

Practice, recommendations and review stay at HSK 1 to 6, because `question_bank` has no questions above HSK 6.

### Keeping it correct later

- **Done:** adding or removing a lesson word, or deleting a lesson, recalculates the levels of its words in the same transaction.
- **Done:** the vocabulary create and update API ignores `hsk_level`. The admin form in `yi-chinese-manage` still shows the field, so a change there has no effect until the form is updated.
- **Done:** the lesson seed ends by setting the levels.
- `_live_vocab_answers` in `entity/trainer_record/repository.py` has a branch for words that have a level but no lesson. It now matches only the number words. So marking a level's answers as old no longer covers the 26 words that lose their level.
- `update_h4_and_dict.py` reads levels from tags, so it was deleted in step 4.

## Files

| File | Purpose |
| --- | --- |
| `web_app/scripts/clean_vocabulary.py` | Runs step 1, applies the overrides and checks the file; `--check` validates without writing. Created |
| `web_app/scripts/approve_vocabulary_senses.py` | Turns the approved rows of both review files into overrides. Created |
| `web_app/tests/scripts/test_approve_vocabulary_senses.py` | Its tests. Created |
| `web_app/scripts/migrate_vocabulary.py` | Runs steps 4 to 6: backup, load, checks, drop, lesson links, levels, 还 pinyin. Created |
| `web_app/tests/scripts/test_migrate_vocabulary.py` | Its tests. Created |
| `YiChinese/vocabulary_sense_review.csv` | Step 2 proposals, approved. Created |
| `YiChinese/vocabulary_row_review.csv` | Step 3 proposals, approved. Created |
| `YiChinese/vocabulary_audio_check.csv` | Recordings to listen to. Created |
| `web_app/tests/scripts/test_clean_vocabulary.py` | One test per rule, using the real rows above. Created |
| `YiChinese/vocabulary_filled.csv` | Input for the script: the original plus the filled values. Created |
| `YiChinese/vocabulary_null_fixes.csv` | List of the filled values. Created |
| `YiChinese/vocabulary_overrides.csv` | Approved manual fixes: `id, action, column, new_value, merge_into`. Created |
| `YiChinese/vocabulary_review.csv` | Problems waiting for a decision. Created |
| `YiChinese/lesson_vocab_sense_review.csv` | Sense for each lesson word that has several, approved. Created |
| `YiChinese/vocabulary_draft.csv` | Result while problems remain. Do not load it. Replaced by the clean file |
| `YiChinese/vocabulary_clean.csv` | Final result. Written only when no problem is left. Created |
| `YiChinese/vocabulary_changes.csv` | Every change: `id, cn, column, before, after, rule`. Created |

## Acceptance checks

1. Every original `id` is in the clean file or in the change log as merged or deleted.
2. No duplicate `id`, and no duplicate `(cn, pinyin, meaning_en, meaning_vn)`.
3. No empty `cn`, `pinyin`, `meaning_en` or `meaning_vn`.
4. No two senses of a word with the same English, and no header-only meanings, unclosed brackets, trailing commas or hidden characters.
5. `word_length` and the stroke totals match the word.
6. No `h1` to `h7` left in `tags`.
7. Every lesson word is present, including `损人利己` and `愈演愈烈`.
8. After step 6, every linked sense has a level, and the only unlinked senses with a level are the 11 number words.
9. Running the script twice gives identical files.
10. 还 310 is linked to `H1_30_1` and `H3_7_1` and is `HSK1`. 还 828 is linked to `H2_19_2` and is `HSK2`.
11. The `translation` table has `H2_19_32` to `H2_19_35`, and each has an audio file that says `huán`.

## Production trial

Run on 2026-12-21 on a temporary copy of the production dump of 2026-11-01. All checks passed. `vocabulary`, the HSK lessons and their word links, `learning_units` and `translation` ended up the same as in the local database. Every learner row was kept. Production itself is unchanged.

Production is further behind than the local database was: it still has the old table and column names, no roles or support tables, and the old HSK 1 to 6 lessons. The migration refuses to run there until the HSK v3 lessons are loaded.

**Release order**, with the app stopped:

1. Make a full dump. The script's own backup covers only 7 tables. Production runs PostgreSQL 18, so both need `pg_dump` 18 or later.
2. `rename_passage_id_to_lesson_id.sql`, then `rename_lesson_passages_to_lesson_info.sql`.
3. `schema.sql`, `insert_hsk_v3_lesson_lines.sql` and `insert_hsk_v3_lesson_vocab_info.sql` **as they are in commit `a36597b`** (`git show a36597b:schema_sql_file/<file>`). The current versions need `word_id`, which does not exist yet.
4. `clear_old_hsk_progress.sql` (approved 2026-12-21). It must run here: after step 5 it refuses, so it can never remove progress on the new lessons.
5. `migrate_vocabulary.py`, first without `--apply`, then with it. Then `link_saved_words_to_senses.sql`.
6. The current `schema.sql`, `add_is_old_data.sql`, `add_analyst_role.sql`, and the current seeds for lesson lines, lesson words, book titles, grammar and translations. Then `delete_empty_hsk_parts.sql` and `clear_old_hsk_titles.sql`.
7. Give the admins their role with `set_user_role.py`: every user starts as `student`.
8. Deploy the new code and start the app.

**Old HSK lesson progress**

The new lessons reuse the old ids with other content, so old progress would show new lessons as done. On the production copy, `clear_old_hsk_progress.sql`:

- deleted 398 completed lesson parts of 10 learners, and 15 "continue" bookmarks;
- marked 7,158 lesson answers as `is_old_data`: kept, but hidden from learners, so their time on lessons in the profile restarts;
- left book progress, 40,320 vocabulary answers, 396 saved words and the learners' levels as they were.

**Empty HSK lesson parts**

165 parts of the old HSK 1 to 6 lessons have no lines, words or content in the new ones, but still counted as parts, so their lessons could never reach 100%. `delete_empty_hsk_parts.sql` removes them. Deleted from the local database on 2026-12-21; the rows are saved in `YiChinese/backups/deleted_empty_hsk_parts_20261221.csv`. On the production copy it deleted the same number, and nothing else.

**Old HSK lesson titles**

436 HSK 1 to 6 lesson parts kept the title of the old lesson with the same id. `clear_old_hsk_titles.sql` clears exactly those titles, so titles written later are safe. Cleared in the local database on 2026-12-21; the old titles are saved in `YiChinese/backups/old_hsk_titles_20261221.csv`. The production dump holds the same 436. No HSK lesson has a title now; new ones still have to be written.

**To decide before the release**

- The book titles seed adds 100 books that have no lesson text in production.

Repeat the trial with a new dump shortly before the release, because this one is seven weeks old.
