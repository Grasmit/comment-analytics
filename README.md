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

## Data model

The first four tables mirror the CSV files. Later tables (runs, quarantine, openFDA
cache, classifications) are added by their own migrations as the pipeline grows.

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

## Project layout

| Path | Purpose |
|------|---------|
| `raw-data/` | Deliveries as received (`delivery_1/`, `delivery_2/`) and `labelled_sample.csv` |
| `docker-compose.yml` | Local PostgreSQL |
| `database/models.py` | Table definitions (SQLAlchemy) |
| `database/migrations/` | Alembic migrations, one file per schema change |
| `settings.py` | Reads `DATABASE_URL` from `.env` |
