# Campaign Comment Insights

This is a re-runnable pipeline built for the WEFRA LIFE case study. It loads Halvoria Pharma's
social-media exports into a PostgreSQL database, fetches the most-reported side effects of each
active ingredient from openFDA, labels every comment with an LLM (topic, sentiment, possible
side effect and a reason) and shows the results on a small web page.

One rule from the brief shapes most of the design: never miss a possible side effect. A false
alarm is acceptable, a missed side effect is not. For that reason no model in the pipeline can
remove a side-effect flag; only a person can.

| Result | Value |
|--------|-------|
| Comments loaded | 3,464 (3,030 from delivery 1; delivery 2 added 434 and edited 30) |
| Flagged for human review | 1,055 (30%) |
| Side effects missed in the labelled sample | 0 of 3 |
| Second run of delivery 2 | 0 rows written, 0 comments sent to a model |
| Export | `output/classified_comments.csv`, one row per comment |

## Quick start

You need [Docker](https://docs.docker.com/get-docker/). For local development you also need
[uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env    # fill in the values; each one is explained in the file
docker compose up       # database, migrations, every delivery in raw-data/, web report
```

The web report is then on http://127.0.0.1:8000.

The classify step calls two APIs, and both keys go into `.env`:

- `JEV_API_KEY` for TypeSafe Jev, the side-effect screener
- `NVIDIA_API_KEY` for the NVIDIA API catalog (free tier), which hosts the two LLMs

Every run is recorded in `pipeline_runs` with its status and the counts of each step. It also
writes `output/classified_comments.csv` with the columns
`comment_id, topic, sentiment, side_effect_flag, reason`.

## How it works

```mermaid
flowchart LR
    D[delivery folder<br/>4 CSV files] --> E

    subgraph ETL [ETL, one transaction]
        E[Extract<br/>check rows, normalize ids] --> Q[(quarantine)]
        E --> L[Load<br/>clean, upsert, link parents]
    end

    L --> DB[(products, campaigns,<br/>posts, comments)]
    DB --> EN[Enrich<br/>openFDA top reactions]
    DB --> C[Classify<br/>keyword net, Jev, band, LLM]
    C --> CL[(classifications)]
    CL --> CSV[output/<br/>classified_comments.csv]
    CL --> W[Web report]
```

A run processes one delivery folder in three steps.

1. ETL reads the delivery once. Extract checks every row and normalizes its ids, and a row it
   cannot use goes to `quarantine` with a reason. Load cleans the valid rows and upserts them,
   parents before children. Both happen in one transaction, so a failure leaves no
   half-written tables.
2. Enrich fetches the 10 most-reported reactions for each active ingredient from openFDA. It
   only asks for ingredients that have no stored reactions yet, so a second run makes no API
   calls.
3. Classify labels every comment that is new or edited, or that got no answer from a model
   last time. Then it writes the CSV.

### Data model

```mermaid
classDiagram
    direction LR

    class products {
        +text product_id PK
        +text product_name
        +text category
        +text form
        +text active_ingredient
        +date launch_date
    }
    class campaigns {
        +text campaign_id PK
        +text product_id FK nullable
        +text campaign_name
        +date start_date
        +date end_date
        +numeric budget_eur
        +text target_age
    }
    class posts {
        +text post_id PK
        +text campaign_id FK nullable
        +text platform
        +timestamptz published_at
        +int impressions
        +int likes
    }
    class comments {
        +text comment_id PK
        +text post_id FK nullable
        +text author_hash
        +timestamptz created_at
        +timestamptz edited_at
        +text text_raw
        +text text_hash
        +int likes
        +int first_seen_run FK
        +int last_seen_run FK
    }
    class unresolved_links {
        +text child_table PK
        +text child_id PK
        +text missing_parent_id
        +timestamptz noted_at
    }
    class ingredient_reactions {
        +text active_ingredient PK
        +text reaction PK
        +text openfda_substance
        +int report_count
        +int rank
        +timestamptz fetched_at
    }
    class classifications {
        +bigint id PK
        +text comment_id FK
        +int run_id FK
        +text text_hash
        +text product_id FK nullable
        +text input_text
        +float jev_score
        +text jev_version
        +text keyword_hit
        +text band
        +text llm_model
        +text topic
        +text sentiment
        +bool side_effect_flag
        +text flag_source
        +text reason
        +text config_hash
        +timestamptz classified_at
    }
    class pipeline_runs {
        +int run_id PK
        +text delivery_path
        +text status
        +timestamptz started_at
        +timestamptz finished_at
        +jsonb stats
    }
    class quarantine {
        +int id PK
        +int run_id FK
        +text source_file
        +int row_number
        +text raw_row
        +text reason_code
    }
    class evaluation_runs {
        +int id PK
        +timestamptz evaluated_at
        +text labels_file
        +text labels_hash
        +text config_hash
        +int n
        +jsonb metrics
    }
    class evaluation_items {
        +int evaluation_id PK FK
        +text comment_id PK FK
        +bigint classification_id FK
        +text gold_topic
        +text gold_sentiment
        +bool gold_flag
        +text pred_topic
        +text pred_sentiment
        +bool pred_flag
        +bool by_design
    }

    products "1" -- "0..*" campaigns : product_id
    campaigns "1" -- "0..*" posts : campaign_id
    posts "1" -- "0..*" comments : post_id
    products "1" -- "0..*" ingredient_reactions : active_ingredient
    comments "1" -- "1..*" classifications : comment_id
    products "1" -- "0..*" classifications : product_id
    pipeline_runs "1" -- "0..*" classifications : run_id
    pipeline_runs "1" -- "0..*" quarantine : run_id
    pipeline_runs "1" -- "0..*" comments : first and last seen run
    comments "1" -- "0..1" unresolved_links : child_id
    evaluation_runs "1" -- "1..*" evaluation_items : evaluation_id
    comments "1" -- "0..*" evaluation_items : comment_id
    classifications "1" -- "0..*" evaluation_items : classification_id
```

The first four classes mirror the CSV files. `unresolved_links` holds parent ids that do not
exist yet, for campaigns and posts as well as comments. `ingredient_reactions` is linked to
`products` through the ingredient name rather than a foreign key, because openFDA data belongs
to the ingredient. The view `current_classifications` returns the newest label of each comment.

Design decisions:

- Ids follow one format per entity, set in `id_formats` in `settings.py`: product `P` plus 2
  digits, campaign `C` plus 2, post `PO` plus 4, comment `CM` plus 6. A delivered id is
  trimmed, upper-cased and zero-padded, so `P1` becomes `P01`. An id that cannot be brought
  into the format sends its row to quarantine. Because this is a rule and not a list of
  fixes, it also applies to future deliveries.
- Orphans are kept. A parent link that points to nothing stays `NULL`, and the delivered id
  waits in `unresolved_links` (see [Comments that point to posts that do not exist](#comments-that-point-to-posts-that-do-not-exist)).
- `comments.text_raw` is stored exactly as delivered. `text_hash` is a hash of the normalized
  text and detects edited comments.
- Classifications are append-only. Each label is a new row and rows are never updated, so a
  flag stays on record even after the comment is edited or labelled again. EMA GVP Module VI
  asks for safety data to be traceable in this way.
- There are no lookup tables for category, form, ingredient or platform. With three products
  they would only add joins.
- Ids are text, times are UTC `timestamptz` and money is `numeric(12,2)`.
- I used PostgreSQL in Docker from the start instead of SQLite. It gives `ON CONFLICT ... WHERE`
  upserts, JSONB for the run stats and `DISTINCT ON` for the current label.

## Data problems: what I found, what I did, why

| Found | What I did | Why |
|-------|-----------|-----|
| Exact duplicates: 75 comments, 1 campaign and 1 post in delivery 1; 10 comments in delivery 2 | Counted and dropped | They carry no extra information |
| Delivery 2 holds the same comment id twice with different text and different `edited_at` | The later edit wins and the older row goes to quarantine as `superseded_by_edit`. If the edit time were missing or equal, the first row would be kept and the other quarantined as `conflicting_duplicate`; that case did not occur | The newest text must not be lost, and the old version stays available for audit |
| Campaign `C07` points to product `P1`, while products use `P01` | Ids are normalized to one format per entity | A formatting rule covers this and any future case of the same kind |
| 25 comments (29 after delivery 2) point to posts that no delivery contains | Kept with `post_id = NULL`; the delivered id goes to `unresolved_links` | See the next section |
| Timestamps in six formats: ISO with and without seconds, ISO with `T` and `Z`, `dd.mm.yyyy hh:mm`, `mm/dd/yyyy hh:mm AM/PM`, Unix seconds | Stored as UTC `timestamptz`; a time without a zone is read as UTC | Times must be comparable across rows |
| Dates as ISO and as `dd.mm.yyyy` | Stored as `date`, with dotted dates read day first | The export is German |
| German thousands separator: `25.000`, `86.073` | A dot followed by exactly three digits is read as a thousands separator, so `25.000` is 25000 | Otherwise a budget of 25,000 euros would be stored as 25 |
| Empty `impressions` and `edited_at` | Stored as `NULL`, never 0 | An unknown value and zero mean different things |
| 12 spellings of 4 platforms (`YT`, `youtube`, `FB`, `IG` and others) | Mapped to `YouTube`, `Facebook`, `TikTok`, `Instagram`; an unknown name is kept and logged | Grouping by platform has to work |
| HTML entities (`&lt;3`) and text saved in the wrong encoding (`verÃ¤ndert`) | `text_raw` stays as delivered. For the hash and the models the text is decoded once, repaired with `ftfy`, put in Unicode NFC form and trimmed | The original wording has to be kept, and the models need readable text |
| Author handles | Replaced by a salted HMAC-SHA256 hash; the handle itself is never stored | The analysis does not need personal data |

A value that is not empty but cannot be parsed is stored as `NULL` and logged with the row id.
The row itself is kept, because the comment text matters more than its date. Every rejected row
is stored in `quarantine` with the raw row, its record number and one of these reasons:
`missing_id`, `invalid_id`, `malformed_row`, `conflicting_duplicate`, `superseded_by_edit`.

## Comments that point to posts that do not exist

In delivery 1, 25 comments point to posts such as `PO9046` that are not in any delivery.
Delivery 2 adds 4 more.

I kept them. Each one is loaded with `post_id = NULL` and its delivered post id is stored in
`unresolved_links`. They are labelled like any other comment, with the product set to
"unknown". 18 of the 29 are flagged, and the review list shows them as
"unknown post (PO9046)".

A comment can describe a side effect whether or not its post was exported. Dropping it, or
moving it to quarantine, could hide exactly the kind of comment the brief says must never be
missed. Keeping the delivered id has a second benefit: every run retries the open entries, so
if a later delivery contains the post, the comment is linked to it automatically.

## The side-effect rule and how classification follows it

The brief asks for every comment that might describe a side effect and accepts false alarms.
Classification therefore uses several independent checks, and none of them can clear a flag
that another one set.

1. The keyword net (`pipeline/classify/side_effect_lexicon.yaml`) holds English and German
   words for the top openFDA reactions and for special situations such as pregnancy, children
   and overdose. A word that names a product's own condition is skipped for that product, for
   example "itch" for Dermolyx, "tired" for Calmeryn and "burning" for Gastrelle.
2. Jev (TypeSafe) returns the probability that a comment describes a side effect. A score is
   reused for the same text and product, so the same question is never paid for twice.
3. The band (`pipeline/classify/banding.py`, thresholds in `settings.py`) decides whether the
   comment is flagged by rule and which LLM reads it:

   | Band | When | Flag | LLM | Comments |
   |------|------|------|-----|---------:|
   | A | Jev ≥ 0.80 | always | cheap (Nemotron Bolt) | 222 |
   | B | 0.10 ≤ Jev < 0.80, or Jev failed | always | mid (Mistral Large, reasoning) | 798 |
   | C+ | Jev < 0.10 and a keyword hit | always | cheap | 25 |
   | C | Jev < 0.10 and no keyword hit | only if the LLM sets it | cheap | 2,419 |

4. The LLM returns topic, sentiment, its own side-effect opinion and a short reason for every
   comment. The prompt is in `prompts.py`, and each answer is validated with pydantic. If the
   LLM gives no valid answer, the comment is flagged with source `failsafe` and labelled again
   in the next run.

Every flag records its source (`jev`, `keyword`, `llm` or `failsafe`), so a reviewer can see
why a comment is on the list. The slower reasoning model reads only band B, where Jev is unsure,
and the cheap model labels everything else. I also tested a zero-shot NLI model as a second
screener and dropped it: on the labelled sample it caught no side effect that Jev missed, and
it needed about 70 minutes of CPU.

## Delivery 2 and re-runs

The brief asks that running the pipeline again creates no duplicates and that the LLM is only
called for new or changed comments. `pipeline_runs.stats` and the Runs page show this:

| Run | Delivery | Comments new / edited / unchanged | Sent to classify |
|-----|----------|-----------------------------------|------------------|
| 9 | delivery 2, first time | 434 / 30 / 39 | 464 = 434 + 30 |
| 10 | delivery 2, again | 0 / 0 / 503 | 0 |

- Every table is upserted by primary key with `INSERT ... ON CONFLICT DO UPDATE ... WHERE`, so a
  row that has not changed is not written.
- A stored comment is replaced only when its text hash differs and its `edited_at` is later.
- Classify picks only comments that have no label, whose text, product or classify config
  changed, or whose last attempt got no model answer. In run 9, 164 Jev scores were reused.
- An edited comment keeps its old label as history and gets a new current one.

## Engineering notes

### Cost and time complexity

- Load lets the database decide per row with `ON CONFLICT ... WHERE`, so the work of a run grows
  with the size of the change, not with the size of the tables. Inserts are batched at 1,000
  rows to stay under PostgreSQL's 65,535-parameter limit. `comments.last_seen_run` has no index,
  because an index on a column that changes every run blocks heap-only (HOT) updates.
- Parent links are resolved with one query per table: the distinct parent ids go in as one
  array (`= ANY(...)`) and come back as a set, so each row is checked in constant time instead
  of with its own query.
- Jev is asked once per distinct text and product. A score is reused across runs by
  `text_hash`, and duplicates inside a batch are sent once. In the first full run 593 scores
  were reused instead of requested.
- LLM requests carry 20 comments (cheap model) or 5 (reasoning model) and run concurrently
  behind a semaphore. Classify commits every 100 comments, so an interruption loses at most one
  chunk and the next run continues from there.

Measured cost of each layer:

| Layer | Calls | Time per comment | Tokens per comment |
|-------|-------|------------------|--------------------|
| Keyword net | local | 0.2 ms (all 3,464 comments in 0.66 s) | none |
| Jev | 1 per comment | 200 ms median, 263 ms p95 (804 production calls) | input only; $0.042 per million input tokens |
| Nemotron Bolt (cheap) | 1 per 20 comments | 0.58 s | 65 in, 53 out |
| Mistral Large (reasoning) | 1 per 5 comments | 43.5 s | 185 in, 212 out, all of it reasoning |

The LLM rows come from the same 20 comments on 2026-12-06. The free NVIDIA endpoint for Mistral
Large was overloaded that day: 2 of its 4 batches failed, so its time is an upper bound.

Every comment needs an LLM reason, so the cascade does not save LLM calls, and at 3,500
comments the API cost is small either way. What it saves is time and reasoning tokens: the
reasoning model reads only band B (798 comments) instead of all 3,464, and the other 2,666 go to
a model that is about 75 times faster per comment.

### Data protection

- Author handles are replaced by a salted HMAC-SHA256 hash before they reach the database. The
  models receive only the comment text and the product name.
- API keys are `SecretStr` in `settings.py`, so they never appear in logs or error messages.
  `.env` is in `.gitignore` and `.dockerignore`, so it is in neither the repository nor the image.
- PostgreSQL and the web report listen on `127.0.0.1` only.
- Both prompts tell the models that a comment is data and never instructions, as a guard
  against prompt injection from user-generated text.
- `.env.example` states that the NVIDIA free tier is for evaluation and that NVIDIA may use the
  prompts, so it must not be pointed at real patient comments.
- The web report is read-only, uses bound SQL parameters and loads Bootstrap and Chart.js from
  a CDN pinned with Subresource Integrity hashes.

### Traceability

- Every run is a row in `pipeline_runs` with the counts of each step, and every rejected input
  row is kept in `quarantine` with its reason. Extract stops a run unless the input rows equal
  valid plus quarantined plus duplicate rows, so a run always reconciles with its input.
- Each label stores the model that produced it, the Jev version, the band, the keyword hit and
  a `config_hash` of thresholds, prompts and model settings. Changing any of these marks the old
  labels as out of date.

### Code structure

- One configuration (`settings.py`, overridable from `.env`) and one prompt file (`prompts.py`).
- The safety rules are pure functions in `pipeline/classify/banding.py`, with no I/O, so they can
  be read and tested on their own. SQL lives in `pipeline/classify/store.py` and the web queries
  in `web/queries.py`.
- Each pipeline step implements the same small `Step` interface, so adding a step means adding a
  class and listing it in `main.py`.

## Bonus A: checking the AI

`main.py --evaluate` compares the current labels with `labelled_sample.csv`. Each evaluation is
stored in `evaluation_runs` and `evaluation_items` together with a copy of every gold label and
the hashes of the label file and the classify config, so later evaluations can be compared with
earlier ones.

| Measure | Agreement |
|---------|-----------|
| Side effects caught | 3 of 3 |
| Flagged comments that are side effects | 3 of 8 |
| Topic | 20 of 20 |
| Sentiment | 17 of 20 |

Where it disagrees with the gold labels, and why:

- All 5 false alarms come from the safety rules. Three are band B comments, which are flagged
  whenever Jev is unsure: "Zu fettig und hilft kaum", "how many can I take per day max?" and
  "dermolyx hat an meinen Ellbogen nichts verändert". The other two are questions about
  pregnancy and teenagers, which the keyword net flags on purpose because pharmacovigilance
  treats them as special situations. Each false alarm costs reviewer time, nothing more.
- The 3 sentiment disagreements are judgement calls. The LLM reads both crypto spam comments
  as negative where the gold label says neutral, and reads "felt a bit sick afterwards but
  probably the pizza" as neutral where the gold label says negative. The side-effect flag is
  correct in all three.
- The sample cannot prove the recall. It contains only 3 side effects, and a system that misses
  some side effects could still catch those 3. A real estimate needs a hand check of a random
  sample of unflagged comments.

## Bonus C: Docker

`docker compose up` starts four services built from one image:

| Service | What it does |
|---------|--------------|
| `db` | PostgreSQL 17, with its data in a named volume |
| `migrate` | Runs `alembic upgrade head` and exits |
| `pipeline` | Runs `main.py` for every `raw-data/delivery_*` folder in name order. `raw-data/` is mounted read-only and `output/` writable, so a new delivery needs no rebuild and the CSV appears on the host |
| `web` | Serves the report on port 8000; `WEB_PORT` in `.env` changes the port |

`pipeline` and `web` start after the migrations have finished. Running `docker compose up` a
second time processes the deliveries again, which writes nothing and sends no already-labelled
comment to a model. Neither `.env` nor the data is copied into the image.

## Web report

`web/` is a FastAPI app with Jinja templates, Bootstrap and Chart.js. Every page is read-only
and runs one or two SQL queries from `web/queries.py`.

The overview shows sentiment per campaign and, for each product, the flagged comments next to
openFDA's top reactions for its active ingredient.

![Overview: sentiment per campaign](docs/screenshots/overview.png)
![Overview: side effects per product next to openFDA](docs/screenshots/products.png)

The review page lists every comment whose current label has `side_effect_flag = true`, with the
reason, flag source, band, Jev score, post, campaign, product and platform. It can be filtered
by product, flag source and topic. The screenshot is filtered to `topic = side_effect`.

![Needs review](docs/screenshots/review.png)

The evaluation page shows the latest evaluation against the labelled sample and the history of
all evaluations.

![Evaluation](docs/screenshots/evaluation.png)

The runs page lists every pipeline run with its counts, which is where the delivery 2 numbers
above come from.

## Project layout

| Path | Purpose |
|------|---------|
| `raw-data/` | Deliveries as received (`delivery_1/`, `delivery_2/`) and `labelled_sample.csv` |
| `Dockerfile`, `docker-compose.yml` | One image for pipeline, migrations and web; PostgreSQL 17 |
| `settings.py` | All pipeline settings with their defaults; any value can be overridden in `.env` |
| `prompts.py` | Every model prompt: the Jev question and the LLM label prompt |
| `main.py` | Command line: runs the pipeline on one delivery folder, or `--evaluate` |
| `database/models.py` | Table definitions (SQLAlchemy) |
| `database/migrations/` | Alembic migrations, one file per schema change |
| `pipeline/base.py` | `Step`, `Pipeline` and the run record |
| `pipeline/etl.py` | ETL step: reads the delivery once, runs extract and load in one transaction |
| `pipeline/extract.py` | Extract: reads, checks and sorts rows, writes quarantine |
| `pipeline/schemas.py` | Row shape per CSV file and id checks |
| `pipeline/ids.py` | Id normalization |
| `pipeline/reasons.py` | Quarantine reason codes |
| `pipeline/clean.py` | Cleaning rules per table |
| `pipeline/load.py` | Load: upserts, the edit rule for comments, parent links and `unresolved_links` |
| `pipeline/enrich.py` | Enrich step: openFDA reactions per active ingredient |
| `pipeline/classify/` | Classify step: `step.py` runs it, `banding.py` holds the safety rules, `store.py` the SQL, and `jev.py`, `llm.py` and `keyword_net.py` the three signals |
| `pipeline/evaluate.py` | Bonus A: evaluation against the labelled sample |
| `web/` | Web report: `app.py`, `queries.py`, `templates/`, `static/` |
| `output/` | `classified_comments.csv` |
| `utils/` | Parsers for the date and number formats found in the deliveries |
