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
| `utils/dates.py` | Reads the date formats found in the deliveries |
