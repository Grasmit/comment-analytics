# Campaign Comment Insights

Pipeline for WEFRA LIFE: turns Halvoria Pharma social-media exports into a clean
PostgreSQL database, classifies every comment with an LLM (topic, sentiment,
possible side effect), and serves a report.

> Work in progress. This README grows with each step of the build.

## Setup

Prerequisites: [Docker](https://docs.docker.com/get-docker/) and [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env        # fill in the values; the password in DATABASE_URL must equal POSTGRES_PASSWORD
docker compose up -d db     # PostgreSQL 17, waits until healthy
uv sync                     # install dependencies
uv run alembic upgrade head # create or update the tables
```

Process a delivery (one folder per run):

```bash
uv run python main.py raw-data/delivery_1
```

Each run is recorded in `pipeline_runs` with its status and row counts.

## Data model

The first four tables mirror the CSV files. `pipeline_runs` and `quarantine` belong to
the pipeline (below). Later tables (openFDA cache, classifications) are added by their
own migrations as the pipeline grows.

```mermaid
erDiagram
    products ||--o{ campaigns : has
    campaigns ||--o{ posts : has
    posts ||--o{ comments : has
```

Design decisions:

- **Orphans are kept.** `campaigns`, `posts` and `comments` store the parent id twice:
  `*_id_raw` is the value as delivered, `*_id` is a foreign key that is `NULL` when the
  parent does not exist. Nothing is dropped, and the link can be filled in when a later
  delivery brings the parent. Example: campaign `C07` points to product `P1`, which does not exist.
- **Raw text is never changed.** `comments.text_raw` is stored exactly as delivered.
  `text_hash` is a hash of the normalized text and detects edited comments.
- **No lookup tables** for category, form, ingredient or platform. With three products they
  would add joins and no benefit.
- **Types.** Ids are text. Times are stored as UTC (`timestamptz`). Money is `numeric(12,2)`.
  Source formats such as German `25.000` or `dd.mm.yyyy` are converted by the pipeline, not the database.
- **Privacy.** Only a salted hash of the author handle is stored.

## Pipeline

A run takes one delivery folder and runs its steps in order. So far there is one step.

**Extract** reads each CSV and checks every row for a usable id. It never changes a
value and writes only rejected rows. A file missing from a delivery counts as not
delivered. Each row goes one of three ways:

- valid: kept for the next step
- exact duplicate: same id and every column equal, counted and dropped
- quarantined: saved in `quarantine` with the raw row, its record number and a reason

Empty cells are fine. Only the id must have a value. Extra columns in a file are not
stored. They are logged and listed in the run stats.

Quarantine reasons (`pipeline/reasons.py`):

| Reason | Meaning |
|--------|---------|
| `missing_id` | No usable primary key, so the row cannot be tracked |
| `malformed_row` | Has an id but fails the row schema, for example too few cells |
| `conflicting_duplicate` | Same id, different content, no edit time to tell which is newer |
| `superseded_by_edit` | Older version of a comment that was edited later |

When one file holds the same id twice with different content, the row with the later
`edited_at` wins and the other goes to quarantine. A tie or an unreadable date keeps
the first row. Record numbers count CSV records after the header, not editor lines,
because a comment can contain a line break.

**Load** reads the same folder again, cleans every valid row (see Cleaning) and writes it
in one transaction, so a failed load leaves no half-written tables. Parents are written
before children: products, campaigns, posts, comments.

- Each table is written with `INSERT ... ON CONFLICT DO UPDATE ... WHERE`. The database
  decides per row: insert it, rewrite it, or leave it alone. Products, campaigns and posts
  are rewritten only when a value differs, so a second run writes nothing.
- A stored comment is replaced only when its text hash differs and its `edited_at` is
  later than the stored one. An older copy never overwrites a newer one. A second
  statement moves `last_seen_run` for the comments that were seen but not changed.
  `first_seen_run` is never updated.
- Links to parents are filled in one step at the end, for every row whose parent exists
  now. A row whose parent arrives in a later delivery is linked then. A stored link is
  kept on update and cleared only when the delivered parent id changes. Rows with no
  parent stay as orphans, counted in the run stats.

The research behind this design is in `docs/research/bulk-load-and-upsert.md`. With about
3,000 rows per delivery, plain batched inserts take about a second. A staging table with
`COPY` is worth it only above roughly 50,000 rows per table and delivery.

**Enrich** looks up, for each active ingredient, the reactions most often reported to
the FDA (openFDA drug adverse events). It runs only for ingredients that have no stored
reactions yet and never fetches again, so a second run makes no API calls.

- `pipeline/enrich.py` maps each ingredient to its openFDA substance name with a small
  lookup (`Diphenhydramine HCl 50 mg` is `DIPHENHYDRAMINE HYDROCHLORIDE`). A new
  ingredient without an entry is skipped and logged.
- The query searches `patient.drug.activesubstance.activesubstancename.exact` and counts
  `patient.reaction.reactionmeddrapt.exact`. `.exact` matches the whole substance name
  and counts whole terms. Without it, `DRY MOUTH` would be counted as `DRY` and `MOUTH`.
  The reported substance is used, not the `openfda.generic_name` annotation, because
  openFDA adds that annotation only to the reports it could match.
- It fetches the top 100 terms, drops terms that describe use rather than a reaction
  (`OFF LABEL USE`, `DRUG INEFFECTIVE`, `CONDITION AGGRAVATED` and four `PRODUCT ...`
  terms) and stores the top 10 in `ingredient_reactions`.
- **What the numbers mean.** A report lists every drug the patient took, and a reaction
  is counted for all of them. So the count means "reported together with this
  ingredient", not "caused by it". That is why diseases such as `CHRONIC KIDNEY DISEASE`
  can appear for calcium carbonate.
- If openFDA fails, nothing is stored for that ingredient and the next run tries again.

## Cleaning

`pipeline/clean.py` turns the text values from Extract into the types of the tables. It
touches no database. Only the rules the data needed are listed.

| Column | Found in the data | Stored as |
|--------|-------------------|-----------|
| Timestamps (`created_at`, `edited_at`, `published_at`) | ISO with and without seconds, ISO with `T` and `Z`, `dd.mm.yyyy hh:mm`, `mm/dd/yyyy hh:mm AM/PM`, Unix seconds | UTC `timestamptz`. Times without a zone are read as UTC. |
| Dates (`launch_date`, `start_date`, `end_date`) | ISO, `dd.mm.yyyy` | `date`. Dotted dates are day first. |
| `budget_eur`, `impressions`, `likes` | German thousands dot (`25.000`, `86.073`) | `25.000` is 25000. A dot with exactly three digits after it is a thousands mark. |
| Empty `impressions`, `edited_at` | Empty cell | `NULL`, never 0 |
| `platform` | 12 spellings (`YT`, `youtube`, `FB`, `IG` and others) | `YouTube`, `Facebook`, `TikTok`, `Instagram`. An unknown name is kept and logged. |
| Comment text | HTML entities (`&lt;3`), text saved in the wrong encoding (`verÃ¤ndert`) | `text_raw` is stored as delivered. For `text_hash` the text is decoded once, repaired with `ftfy`, put in Unicode NFC form and trimmed. |
| Author | `author_handle` | A salted hash (HMAC-SHA256). The handle is never stored. |

A value that is not empty but cannot be read is stored as `NULL` and logged with the row
id. The row is not dropped, because the comment text matters more than its date.

## Project layout

| Path | Purpose |
|------|---------|
| `raw-data/` | Deliveries as received (`delivery_1/`, `delivery_2/`) and `labelled_sample.csv` |
| `docker-compose.yml` | Local PostgreSQL |
| `database/models.py` | Table definitions (SQLAlchemy) |
| `database/migrations/` | Alembic migrations, one file per schema change |
| `settings.py` | Reads `DATABASE_URL` from `.env` |
| `main.py` | Command line entry: runs the pipeline on one delivery folder |
| `pipeline/base.py` | `Step`, `Pipeline` and the run record |
| `pipeline/extract.py` | Extract step: reads, checks and sorts rows |
| `pipeline/schemas.py` | Row shape per CSV file |
| `pipeline/reasons.py` | Quarantine reason codes |
| `pipeline/clean.py` | Cleaning rules per table |
| `pipeline/load.py` | Load step: upserts, edit rule for comments, parent links |
| `pipeline/enrich.py` | Enrich step: openFDA reactions per active ingredient |
| `utils/dates.py` | Reads the date formats found in the deliveries |
| `utils/numbers.py` | Reads amounts and counts, including the German thousands dot |
