# AI_LOG

## Tools

| Tool | Used for | Not used for |
|------|----------|--------------|
| Claude Code | Reviewing my plan, drafting code one piece at a time, researching design questions from primary sources | Schema decisions, scope, build order |

## Corrections

**1. Database port open to the network.** The compose file Claude wrote published Postgres on all interfaces. An automated security review caught it. Now bound to `127.0.0.1`. Commit: 545b8ff.

**2. A one-minute database connection.** `.env.example` used `localhost`. With the port bound to IPv4 only, every new connection waited about 60 seconds for IPv6 to time out first, so Alembic and the pipeline looked frozen. I found it with a stack dump and then a timing test (60.6 s against 0.1 s). Switched to `127.0.0.1` and wrote the reason into `.env.example`. Commit: 3dcaa22.

**3. A load step that rewrote every row twice.** Claude's first Load step fetched the stored rows into Python, sorted comments into new, edited and unchanged there, and set every parent link to NULL on each upsert, so the link step had to write it again. I found the code immature and had the upsert pattern researched against the PostgreSQL 17 and SQLAlchemy docs. Now the database decides with `ON CONFLICT DO UPDATE ... WHERE`, unchanged rows are not written, links are kept, and the index on `last_seen_run` is dropped because it blocked in-place updates. Commit: tbd.

## Decisions against AI advice

- Claude suggested trimming the schema to about six tables. I kept the full design, because run tracking and quarantine are what make idempotency and "nothing lost" provable.
- I questioned the planned `text_clean` column and lookup tables. Claude's research against Kimball, Databricks and dbt docs backed plain text columns. I dropped `text_clean`: cleaning happens in code before the hash is made.
- Claude proposed that a duplicate row with `edited_at` beats one without, to avoid date parsing in Extract. I pointed out that two edited copies would then keep the first and could lose the latest edit. Latest `edited_at` wins now, and a tie or an unreadable date goes to quarantine.
- Claude proposed a delivery fingerprint to skip repeated runs. I skipped it. Upserts by primary key and `text_hash` already prevent duplicates. I will revisit it for the watcher.
