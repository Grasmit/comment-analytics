# AI log

I started the project on paper. I read the brief, went through the four CSV files of delivery 1
to see what was wrong with them, and designed the database, the pipeline steps and the order I
would build them in. Only then did I bring in Claude Code, and I used it for one job: to write
the code I specified. For each feature I gave it the design, the rules and the edge cases, and
it wrote that module. When a design question had more than one reasonable answer, I asked it to
research the options in primary sources, and I made the choice.

I reviewed every diff, ran it against the real deliveries and checked the result in the
database before committing it. I made every `git add` and `git commit` myself, so each commit
in the history is a step I reviewed and can explain.

## Tools

| Tool | Role |
|------|------|
| Claude Code | Assistant during development: drafts of single modules, design reviews, research from primary sources (PostgreSQL, SQLAlchemy, Alembic and openFDA docs, EMA GVP Module VI, ICH E2D), SQL checks on results |
| TypeSafe Jev | Part of the product: screens each comment for a possible side effect |
| Nemotron Bolt and Mistral Large (NVIDIA API) | Part of the product: topic, sentiment and reason for each comment |

## How I worked with it

Each feature lived on its own branch (`feat/database`, `feat/pipeline`, `feat/evalutions`,
`feat/containerised`). The classification cascade is a good example of the level of detail I specified. In short:

> Run the keyword net on every comment. Score every comment with Jev and store the score with
> the version that produced it. Band A: score ≥ `classify_hi`. Band B: between `classify_lo`
> and `classify_hi`, or Jev failed. Band C: below `classify_lo`; C+ if the keyword net hit. A,
> B and C+ are always flagged. In C only the LLM may raise the flag. No model ever removes a
> flag. B goes to the reasoning model, everything else to the cheap one. An LLM without a
> valid answer means a fail-safe flag. Thresholds in `settings.py`, prompts in `prompts.py`,
> the rules as pure functions so they can be tested without I/O.

Before a step started I wrote down how I would prove it, for example "a second run of the same
delivery writes zero rows and sends zero comments to a model". I reviewed every draft for
correctness on the messy rows, cost relative to the size of the change, safety on a second run,
and what data leaves the machine.

After review I ran the step on the real deliveries and audited the result with SQL: row counts
against the input (Extract refuses to continue unless input rows equal valid plus quarantined
plus duplicate rows), orphan counts, and a sample of the stored values. A step was committed
only when the audit matched the acceptance check. The same rule applied to statements from the
assistant: a claim about the data counted once the query behind it had been run.

## Three things the AI got wrong

### 1. A load step that did the database's work in Python

| | |
|---|---|
| Context | Load has to write each delivery into the database without creating duplicates, and a second run of the same delivery should change nothing. |
| What the AI gave | The first draft read every stored row into Python, compared it with the delivery to sort comments into new, edited and unchanged, and then upserted all of them. Each upsert also reset the parent links to `NULL`, so a second pass had to write them again. |
| Why it was wrong | The cost of a run grew with the size of the stored tables instead of the size of the change. Every run rewrote rows that had not changed, which in PostgreSQL means dead tuples and index churn, and the links were written twice. |
| How I noticed | In code review, before the step was committed. The complexity question on my review checklist (does the cost grow with the change or with the table?) failed. |
| Correction | The database now decides per row with `INSERT ... ON CONFLICT DO UPDATE ... WHERE <a value differs>`, batched at 1,000 rows; a second run writes zero rows. Commit d303659. |

### 2. A connection string that made every database call wait a minute

| | |
|---|---|
| Context | The pipeline and Alembic connect to PostgreSQL in Docker, with the port bound to `127.0.0.1` for security. |
| What the AI gave | `.env.example` with `DATABASE_URL` pointing at `localhost`. |
| Why it was wrong | On Windows, `localhost` resolves to the IPv6 address first. Docker published the port on IPv4 only, so every new connection waited about 60 seconds for IPv6 to time out before it fell back to IPv4. Alembic and the pipeline looked frozen. |
| How I noticed | Alembic and the pipeline appeared frozen. A stack dump showed the process waiting inside the connect call, and a timing test confirmed it: 60.6 s with `localhost` against 0.1 s with `127.0.0.1`. |
| Correction | `.env.example` uses `127.0.0.1`, with a comment that explains why. Commit 3dcaa22. |

### 3. A prompt that made the reasons repeat the comment

| | |
|---|---|
| Context | The brief asks for a short reason with every label. A reviewer reads that reason to decide whether a flagged comment needs a closer look. |
| What the AI gave | An LLM prompt that asked for a sentence "that names the words in the comment that decided the label". |
| Why it was wrong | The small model took the instruction literally and copied the comment. For "Ich hatte danach Herzrasen" the reason was "Ich hatte danach Herzrasen". The counts and the labels looked fine, but the reason column told a reviewer nothing. |
| How I noticed | I read a sample of the stored classifications row by row, not only the summary counts, and saw reasons identical to the comment text. |
| Correction | The prompt in `prompts.py` now asks for an explanation in the model's own words with at most three quoted words, tested on twelve comments with both models before relabelling. |

## Other corrections

- The first `docker-compose.yml` published PostgreSQL on all network interfaces. An automated
  security review flagged it, and the port is bound to `127.0.0.1`. Commit 545b8ff.
- Extract and Load each read and validated the whole delivery. Claude proposed passing Extract's
  result through the shared run object. I merged both into one ETL step instead, so the files
  are read once and quarantine rows and data are committed in a single transaction. Commit
  95ce8a0.
- While I audited labels without a product, the assistant explained them as "`P1` is not in the
  products table" and reported the classify run as dead. Both were inferences; the query and the
  process list showed a formatting problem and a run that was still working. This is why my
  audit rule covers the assistant's statements too.
- The pipeline caught `Exception`, so a run stopped with Ctrl+C stayed `running`. It now records
  any interruption as `failed`. Commit b846c03.
- A progress check on the relabel showed 100 of 3,464 comments after two hours: the free NVIDIA
  endpoint for Mistral Large was timing out and retrying. I stopped the run, which is recorded as
  `failed`; the finished labels are kept and the next run continues from there.
- Asked to update the documentation, Claude rewrote the whole README and this log. I reverted
  both and wrote the documentation last, section by section.

The engineering standards I reviewed against (cost and complexity, data protection,
traceability and code structure) are in the README under Engineering notes.

## Decisions where I went against the AI, and where it changed my mind

- After an audit found 236 labels without a product, I traced them to campaign `C07`, delivered
  with product `P1` while products use `P01`. The schema kept a raw copy of every parent id next
  to the foreign key, which recorded the broken link but never resolved it. I replaced that with
  a rule: ids are normalized to one format per entity in Extract (`P1` becomes `P01`), an id that
  cannot be normalized goes to quarantine, and a parent that does not exist yet waits in
  `unresolved_links`, which every run retries. The migration backed up the old columns first,
  and the 242 comments under `C07` were relabelled with their product. Commit 95ce8a0.
- The first `classifications` table had `is_current` and `llm_flag`, and neither told the expert
  reviewer anything. I had the retention question researched (EMA GVP Module VI, ICH E2D,
  21 CFR Part 11): an overwrite could clear a flag nobody has reviewed yet, so the table became
  append-only, `is_current` became `classified_at` with a view for the newest row, and a failed
  model is recorded as `flag_source = 'failsafe'`. Commit 7b52243.
- Claude suggested trimming the schema to about six tables. I kept `pipeline_runs` and
  `quarantine`, because they are what make "nothing lost" and "a second run changes nothing"
  provable.
- Claude planned a `text_clean` column and lookup tables for category, form and platform. Its
  own research (Kimball, Databricks, dbt) supported plain text columns once I questioned it, so
  cleaning happens in code before hashing and there are no lookup tables.
- For duplicate rows Claude proposed that a row with `edited_at` always wins, to avoid date
  parsing in Extract. With two edited copies that keeps the first and can lose the newest edit.
  The later `edited_at` wins now, and a tie or an unreadable date goes to quarantine.
- Sending every comment to one strong LLM would have been the simplest design. I chose a
  cascade instead: a fast screener scores every comment in about 200 ms, and only the comments
  it is unsure about go to the slow reasoning model. A keyword net sits underneath as an
  independent second check, because a missed side effect is the one failure the brief does not
  accept.
- Claude planned three classification tables. After I dropped the NLI screener, one was enough.
- I tested a zero-shot NLI model as a second screener. It caught no side effect Jev missed on
  the labelled sample and needed about 70 minutes of CPU, so I dropped it.
- Claude proposed a delivery fingerprint to skip repeated runs. Upserts already make a repeat
  run write nothing, so I left it out.
- I kept every setting in one `settings.py`, overridable from `.env`, and every prompt in one
  `prompts.py`. A prompt or threshold change is then one diff, and it changes the config hash,
  so the pipeline knows which labels are out of date.
- I gave no model the power to clear a flag in band B, even when the reasoning model disagrees
  with the screener. Only a person clears a flag.
- I wanted the review page to show only comments whose topic is `side_effect`. Claude argued
  that the brief asks for every flagged comment, including pregnancy questions and comments Jev
  is unsure about. I agreed; the page lists every flag and has a topic filter for the narrower
  view.
- I wanted to present the screening cascade as a large cost saving. My research notes, which
  Claude pointed me back to, show that every comment needs an LLM reason anyway, so the cascade
  does not reduce LLM calls, and at 3,500 comments the API cost is small either way. What it
  saves is time and reasoning tokens on the slow model, and the README says exactly that.
- A rotated Jev key kept failing with 401. The new key was in `.env`, but an old value was still
  exported in my terminal and took priority over the file. `.env.example` now says to open a new
  terminal after changing a key.
- For the web report I asked for plain Bootstrap components, shared Jinja macros and no custom
  CSS, so a reviewer can read the templates as quickly as the Python. The evaluation page first
  showed 95% confidence ranges next to every number; I removed them from the page because they
  distracted more than they informed, and they are still stored with each evaluation.
