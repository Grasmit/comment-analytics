# AI_LOG

## Tools

| Tool | Used for | Not used for |
|------|----------|--------------|
| Claude Code | Reviewing my plan, drafting code one piece at a time, researching design questions from primary sources | Schema decisions, scope, build order |

## Corrections

**1. Database port open to the network.** The compose file Claude wrote published Postgres on all interfaces. An automated security review caught it after my first commit. Now bound to `127.0.0.1`. Commit: tbd.

**2. A one-minute database connection.** `.env.example` used `localhost`. With the port bound to IPv4 only, every new connection waited about 60 seconds for IPv6 to time out first, so Alembic and the pipeline looked frozen. I found it with a stack dump and then a timing test (60.6 s against 0.1 s). Switched to `127.0.0.1`. Commit: tbd.

## Decisions against AI advice

- Claude suggested trimming the schema to about six tables. I kept the full design, because run tracking and quarantine are what make idempotency and "nothing lost" provable.
- I questioned the planned `text_clean` column and lookup tables. Claude's research against Kimball, Databricks and dbt docs backed plain text columns. I dropped `text_clean`: cleaning happens in code before the hash is made.
- Claude proposed that a duplicate row with `edited_at` beats one without, to avoid date parsing in Extract. I pointed out that two edited copies would then keep the first and could lose the latest edit. Latest `edited_at` wins now, and a tie or an unreadable date goes to quarantine.
- Claude proposed a delivery fingerprint to skip repeated runs. I skipped it. Upserts by primary key and `text_hash` already prevent duplicates. I will revisit it for the watcher.
