# lead-pipeline

[![tests](https://github.com/shivmsingh/lead-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/shivmsingh/lead-pipeline/actions/workflows/ci.yml)

Builds a clean, scored list of companies for a sales team and keeps it in sync with HubSpot.

It pulls company records from public sources, tidies them, merges records that refer to the
same company, scores each company against rules you can edit, and sends only new or changed
companies to the CRM. It runs on a schedule and alerts on failure.

## How it works

```
sources ──> extract ──> raw_records ──> transform ──> companies ──> score ──> sync ──> HubSpot
                                    (clean, match, merge)
            every step writes a row to run_log; failures go to Slack
```

| Step | What it does |
|---|---|
| extract | Fetches from each source and stores every record untouched, so a cleaning bug can be fixed without calling the APIs again. |
| transform | Cleans new records, decides which company each belongs to, and merges them. |
| score | Gives each company 0 to 100 points from the rules in `scoring.yml`, with the reasons. |
| sync | Sends companies that are new or changed since their last sync to HubSpot. |

Sources today:

| Source | Kind | What it gives |
|---|---|---|
| `yc` | discovery | Y Combinator companies in a region, with team size and industry (yc-oss dataset). |
| `github` | discovery | GitHub organisations in a set of cities, most-followed first. |
| `github_lookup` | enrichment | Looks up companies already in the database on GitHub and attaches the organisation only when the website matches, or the names are equal and the organisation lists no website. |

A new source is one class with a `fetch()` method in `src/lead_pipeline/sources/` plus a
cleaner in `clean.py`.

`github_lookup` works through the companies best-scored first, a fixed number per run, and
remembers which ones it has checked. With no GitHub token that is about 25 companies a run;
with `GITHUB_TOKEN` set, raise `GITHUB_MAX_LOOKUPS` to cover everything in one go.

## Design decisions

- **Safe to re-run.** Running the pipeline twice gives the same result as running it once:
  no duplicate rows, no duplicate HubSpot records, nothing re-sent.
- **Incremental.** A raw record is only re-processed when its content hash changes. A company
  is only re-synced when one of its cleaned fields changes, so noisy source fields such as
  follower counts do not cause CRM writes.
- **Conservative matching.** Same domain means same company. Names are compared only when one
  side has no domain, and never across different countries. A wrong merge is worse than a
  missed one, because it hides a company from sales.
- **Subdomains are judged, not stripped.** `tech.zalando.com` counts as `zalando.com`, but
  `vision.in.tum.de` stays whole. The first real run merged four separate university research
  groups into one company because they all sat under `tum.de`; this rule and its test came
  from that.
- **Failures are contained.** One source failing does not stop the others. One company
  failing to sync does not stop the rest, and is retried on the next run. A failed transform
  stops the run before anything reaches the CRM.
- **Polite to APIs.** Retries with backoff on temporary errors, waits for as long as
  `Retry-After` says, and stops cleanly when a quota resets too far in the future.

## Run it

Needs Python 3.12, [uv](https://docs.astral.sh/uv/) and a Postgres database.

```bash
createdb lead_pipeline          # or: docker compose up -d
cp .env.example .env
uv sync
uv run alembic upgrade head
uv run lead-pipeline run
uv run lead-pipeline stats
```

After changing a cleaning or matching rule, rebuild every company from the stored records
without calling any API:

```bash
uv run lead-pipeline run --sources '' --reprocess
```

Without `HUBSPOT_TOKEN` the sync step only reports how many companies it would send.
To sync for real, create a free HubSpot account, create a service key
(Development > Keys > Service keys) with the scopes listed in `.env.example`, and put its
token in `.env`. HubSpot stopped allowing new private apps in October 2026; service keys
replace them and are used the same way, as a bearer token.

## Schedule it

`.github/workflows/pipeline.yml` runs the pipeline daily. Set `DATABASE_URL`,
`HUBSPOT_TOKEN` and `SLACK_WEBHOOK_URL` as repository secrets. `DATABASE_URL` must be a
hosted Postgres (the connection string exactly as the provider shows it), because the pipeline's memory of what it has already processed lives there.

## Tests

```bash
uv run pytest
```

The tests use an in-memory database and fake HTTP servers, so they need no network and no
accounts.
