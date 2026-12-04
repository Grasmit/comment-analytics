# Campaign Comment Insights

Pipeline for WEFRA LIFE: turns Halvoria Pharma social-media exports into a clean
PostgreSQL database, classifies every comment with an LLM (topic, sentiment,
possible side effect), and serves a report.

> Work in progress. This README grows with each step of the build.

## Setup

Prerequisites: [Docker](https://docs.docker.com/get-docker/) and [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env        # then set your own password
docker compose up -d db     # PostgreSQL 17, waits until healthy
```

## Project layout

| Path | Purpose |
|------|---------|
| `raw-data/` | Deliveries as received (`delivery_1/`, `delivery_2/`) and `labelled_sample.csv` |
| `docker-compose.yml` | Local PostgreSQL |
