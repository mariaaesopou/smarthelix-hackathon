# smarthelix-hackathon

[![CI](https://github.com/mariaaesopou/smarthelix-hackathon/actions/workflows/ci.yml/badge.svg)](https://github.com/mariaaesopou/smarthelix-hackathon/actions/workflows/ci.yml)

SmartHelix Hackathon, Project 2: one place to find Greek SMEs, young entrepreneurs and
freelancers. Profiles are imported from two mock platforms and three live sources
(Freelancer.com, OpenStreetMap and the ΓΕΜΗ business registry), cleaned, merged when the
same business appears in more than one, and searchable in Greek or English. Spark ML adds
similar profiles, potential partners (who offers what a profile needs) and clusters.

**Status: Day 9.** All five sources sync through the API and the worker (full or
partial), duplicates across sources are merged, the Spark jobs fill similar profiles,
partners and clusters and start by themselves after a sync, the web app runs on the real
API with an overview page, the API is documented at `/docs`, CI runs every test on every
pull request, and the ML evaluation and the LSH benchmark are in
[docs/report](docs/report/ml.md). Still open: soft delete of records that vanish from a
source (architecture rule 3), and the human-rated sample of the ML evaluation.

## Contents

- [Quick start](#quick-start)
- [Architecture](#architecture)
- [Install](#install)
- [Run](#run)
- [Tests and CI](#tests-and-ci)
- [Data and seeds](#data-and-seeds)
- [ML results](#ml-results)
- [Benchmark](#benchmark)
- [Troubleshooting](#troubleshooting)
- [Team and roles](#team-and-roles)
- [Contributing](#contributing)

## Quick start

Needs only **Docker with Compose** and **make** (see [Install](#install)).

```bash
make up      # build and start everything (the first build takes a few minutes)
make demo    # from an empty database: seed, import every source, compute the ML results
make down    # stop everything; the data stays
```

`make demo` takes about 15 minutes from an empty database (7,329 live profiles on a test
run). Without a `GEMI_API_KEY` in `.env` only the ΓΕΜΗ import is skipped; the rest of the
demo still loads. Then open http://localhost:5173 for the web app and
http://localhost:3000/docs for the API reference. `make` on its own lists every command.

The same steps by hand, through the API (the worker runs the connectors):

```bash
make up && make seed
curl -X POST "http://localhost:3000/sync/source_a?mode=full"
curl -X POST "http://localhost:3000/sync/source_b?mode=full"
curl -X POST "http://localhost:3000/sync/freelancer?mode=full"   # live sources: real data
curl -X POST "http://localhost:3000/sync/osm"
curl -X POST "http://localhost:3000/sync/gemi?mode=full"         # needs GEMI_API_KEY in .env
```

Similar profiles, partners and clusters are computed by Spark by themselves about a
minute after the last import (a few minutes of work). Each `POST /sync` answers with a run
id; `GET /sync/runs/{id}` shows its progress and counts.

## Architecture

React, Fastify (TypeScript), PostgreSQL 17, Redis + BullMQ and PySpark, all started by
one `docker compose up`.

```
 Browser ──▶ web (React, Vite) ──/api──▶ api (Fastify) ──────────────▶ PostgreSQL 17
                                           │ POST /sync: sync_runs row       ▲   ▲
                                           ▼ + job with the same id           │   │
                                         Redis ──▶ worker (Node, BullMQ)       │   │
                                                     │ spawns                 │   │
                                                     ▼                        │   │
            mock-sources, live APIs ◀── python -m pipeline etl ───────────────┘   │
                     (A, B, Freelancer,  extract → validate → clean → upsert      │
                      OSM, ΓΕΜΗ)         → resolve profiles → merge duplicates    │
                                                                                  │
                                         python -m pipeline ml (PySpark) ─────────┘
                                         similar profiles, partners, clusters
```

| Service | What it does |
|---|---|
| `web` | Search page with filters and paging, profile page with its sources, similar profiles, potential partners (guessed needs marked "Suggested", each score with a window that explains it) and cluster, and an overview page (`/analytics`) with counts and a region map; works on phone widths, with clear loading, empty and error states |
| `api` | REST API: search, profiles, recommendations, clusters, analytics, sync; reads PostgreSQL only and never runs Spark |
| `worker` | Consumes the `etl` and `ml` queues and starts the Python jobs as child processes (exit codes 0 ok, 75 retry, 65 permanent) |
| `postgres` | All data: source records, profiles, ML results, sync runs; Greek full-text search |
| `redis` | BullMQ job queues |
| `migrate` | Applies `db/migrations` with dbmate, then exits; `api` and `worker` wait for it |
| `mock-sources` | The two mock platforms: source A (SMEs and startups, paged API with `updated_since`) and source B (freelancers, one JSON export) |

### Sources

| Source | Data | Sync | Notes |
|---|---|---|---|
| `source_a`, `source_b` | Synthetic SMEs, startups and freelancers (`mock-sources`) | A: incremental; B: full export | No real person or business |
| `freelancer` | Public profiles of freelancers in Greece (Freelancer.com API) | Full only | Used with Freelancer's written permission; capped at 1,000 by default |
| `osm` | Named offices and workshops in Greece (OpenStreetMap, Overpass API) | Really incremental (edit times) | Open data, © OpenStreetMap contributors (ODbL) |
| `gemi` | Active companies, newest first (ΓΕΜΗ open data API) | Full only | Needs a personal `GEMI_API_KEY`; 2,000 per run by default; sole traders skipped |

The live connectors keep only the fields they need before validating: no personal
fields (phones, emails, tax numbers, addresses, rates...). A business name may still
contain a person's name (an OpenStreetMap entry named after its owner, a founder's
surname in a ΓΕΜΗ company name). Details and caps:
[services/pipeline](services/pipeline/README.md).

### How data moves

1. **Sync.** `POST /sync/{source}` inserts a `sync_runs` row and adds an `etl` job whose
   id is that row's id. The worker runs `python -m pipeline etl` for the source. The
   worker can also do this on a clock: with `SYNC_SCHEDULE` set (see below), its scheduler
   starts each named source when it is due, the same way, longest source first.
2. **ETL** ([services/pipeline](services/pipeline/README.md)). The connector reads the
   source page by page; each record is validated against its source schema, mapped to the
   common schema, cleaned (canonical regions, links, lists) and upserted into
   `source_records` on `(source, source_id)`. Only allowlisted fields are stored; each
   page commits together with the run's cursor.
3. **Partial sync.** A content hash skips records that did not change; source A and
   OpenStreetMap are also asked only for records changed since the last successful run.
4. **Resolution.** Every changed record creates or updates its profile; profiles of the
   same business from different sources (same normalised name and region) are merged,
   and the merged id answers with a 307 redirect to the survivor.
5. **ML** ([services/ml](services/ml/README.md)). Spark computes TF-IDF similarity, needs →
   offers matching and KMeans clusters into new ML runs. The live sources state no needs,
   so a few rules guess them (no website listed, a new business...); a partner found
   through a guessed need carries the rule in `inferred_from` and scores lower. A run
   becomes visible only after it is validated, by switching that kind's pointer in
   `ml_current`, so the API never shows half-written results. The worker's sweep starts
   a batch by itself once the profiles have changed and imports have been quiet for 60 s.
6. **API** ([apps/api](apps/api/README.md)) reads profiles and the current ML runs and
   serves them to the web app.

### Scheduled syncs

Off by default, so nothing calls a live API (Freelancer.com, OpenStreetMap, ΓΕΜΗ) unasked.
Set `SYNC_SCHEDULE` in `.env` to the sources the worker should sync by itself, as
`source:mode:every`, comma separated (`every` is `30m`, `12h` or `7d`, at least `1m`):

```bash
SYNC_SCHEDULE=osm:incremental:1d,freelancer:full:7d,gemi:full:7d
docker compose up -d worker       # the log says: scheduler on: ...
```

- Every `SCHEDULER_INTERVAL_MS` (default 1 minute) the scheduler reads `sync_runs` and starts
  a sync for each scheduled source whose last run began at least `every` ago, or that never
  ran. It does what `POST /sync` does: the row first, then the `etl` job with the row's id.
- The database is the source of truth, not Redis: a restarted worker does not run every
  source again, and a source with a run still queued, importing or resolving is never
  started twice (the one-active-run index).
- After a failed run a source is tried again after `SCHEDULE_RETRY_FAILED_AFTER_MS` (default
  1 hour) or its own period if that is shorter. The queue has already retried the job 3 times.
- Due sources are queued longest first, by how long their last successful run took, because
  the worker runs two imports at a time and the slowest source then finishes soonest.
- Check each source's terms before scheduling it: Freelancer.com is used with written
  permission (see the pipeline README), so confirm that it allows scheduled runs; ΓΕΜΗ
  allows 40 requests a minute per key.

### Main design choices

- **ETL, not ELT:** records are validated and cleaned before they are stored, so the
  database only holds data in the common shape.
- **One contract, three languages:** JSON Schemas in `packages/shared` generate the
  TypeScript and Python types, and every API response is validated against them in tests.
- **Spark stays out of the request path:** the API only reads results Spark has written.
- **Privacy:** connectors drop personal fields before validating; logs and job payloads
  hold internal ids only; an erasure blocklist (HMAC of source and source id) stops a
  deleted person from being imported again.

More: [architecture rules and schedule](docs/architecture.md),
[ER diagram](docs/er-diagram.md), [API reference](apps/api/README.md) (also live at
`/docs`), [pipeline](services/pipeline/README.md), [ML](services/ml/README.md),
[shared schemas](packages/shared/README.md).

### Repository layout

| Folder | Contents |
|---|---|
| `apps/web`, `apps/api`, `apps/worker` | React front-end; Fastify API; queue worker |
| `services/pipeline` | Python: connectors (two mock, three live), ETL, resolution and dedup, Spark job runner |
| `services/ml` | PySpark ML functions: preprocessing, similarity, matchmaking, clustering, evaluation, LSH benchmark and its charts |
| `services/mock-sources` | The two mock source platforms and their fixture data |
| `packages/shared` | JSON Schemas, examples, generated types, constants |
| `db` | `migrations`, `seeds`, `tests` |
| `benchmarks` | `generate`, `ground_truth`, `run`, `results` |
| `data` | Local data (benchmark vectors, ML reports), git-ignored |
| `docs` | Architecture, ER diagram, `openapi.json`, `report` (ML section, evaluation, figures), `slides` |
| `.github/workflows` | CI: every test on every pull request to `main` |

## Install

- **Docker with Compose** (Docker Desktop on Windows and macOS). Give Docker at least
  6 GB of memory: the worker is capped at 4 GB for Spark. The images take about 6 GB of
  disk.
- **make**, for the commands in [Run](#run):
  - Windows: `winget install ezwinports.make --source winget`, then open a new terminal.
    It works in Git Bash and in PowerShell.
  - macOS: `xcode-select --install`. Linux: `sudo apt install make` (or your distribution's
    package).
- **Only for development:** Node 22+ and pnpm 12.23.0 (`npm install -g pnpm@12.23.0`), for
  the `pnpm` commands, the API and web tests, and editor support. Running the project
  does not need them.
- **No local Python or Java is needed.** Every Python job, Spark included, runs in the
  worker image through `docker compose --profile tools run --rm pipeline ...`.

```bash
git clone https://github.com/mariaaesopou/smarthelix-hackathon.git
cd smarthelix-hackathon
cp .env.example .env      # optional: the defaults work as they are
pnpm install              # only for development
```

`.env.example` explains every variable. The database password there is a local
placeholder; never commit real secrets. `.env` is git-ignored, so it is the place for:

- `GEMI_API_KEY`: your personal key for the ΓΕΜΗ source (register at
  opendata.businessportal.gr). Without it only the ΓΕΜΗ import fails; everything else works.
- `ERASURE_HMAC_SECRET`: any long random string, set once and never changed (changing it
  breaks the erasure blocklist). Without it imports warn that the blocklist is not checked.
- `FREELANCER_MAX_PROFILES`, `OSM_MAX_PROFILES`, `GEMI_MAX_COMPANIES`: caps for a shorter
  demo; more profiles make each ML batch slower.

## Run

| Command | What it does |
|---|---|
| `make up` | Build and start everything, wait until it is healthy, print the addresses |
| `make down` | Stop everything; the data stays |
| `make demo` | From an empty database: `up`, `seed`, `sync`, Freelancer, OpenStreetMap, ΓΕΜΗ (200 companies), then `ml` |
| `make seed` | Load the 2,000 synthetic profiles, unless they are already loaded |
| `make sync` | Import the two mock sources (full) |
| `make live` | Import Freelancer, OpenStreetMap and ΓΕΜΗ (real data). `make live GEMI_MAX=n` (also for `demo`) sets the ΓΕΜΗ companies per import, default 200, and wins over `GEMI_MAX_COMPANIES` in `.env` |
| `make ml` | Compute what is out of date (`make ml-force`: everything) |
| `make restart`, `make logs`, `make ps` | Restart, follow the logs, list the containers |
| `make test` | The pipeline tests, in their own Compose project and database: demo data is never touched |
| `make test-ml` | The ML tests (Spark), in the same isolated project, no database needed; about 8 minutes |
| `make reset CONFIRM=yes` | Delete ALL data and containers |

Without make, the same through Docker Compose:

```bash
docker compose up --build       # or: pnpm dev
```

Services start in order once their dependencies are healthy, and restart if they crash.
The web app reloads when you save a file in `apps/web/src`; after pulling other changes,
run `docker compose up --build` again.

| Service | Address |
|---|---|
| Web | http://localhost:5173 (overview: http://localhost:5173/analytics) |
| API | http://localhost:3000/health |
| API reference (Swagger) | http://localhost:3000/docs, also http://localhost:5173/api/docs |
| Mock sources | http://localhost:4000/health |
| PostgreSQL / Redis | localhost:5432 / localhost:6379 |

### Everyday commands

```bash
pnpm db:migrate     # apply new migrations
pnpm db:seed        # load the synthetic profiles (same as make seed; skipped if already loaded)
pnpm generate       # after editing packages/shared/schemas; commit the result

# import a source: through the API (queued, the worker runs it) ...
curl -X POST "http://localhost:3000/sync/source_a?mode=incremental"
# ... or directly, without the queue
pnpm etl:a --mode full
pnpm etl:b --mode full
pnpm etl:freelancer      # live sources: real data, minutes each
pnpm etl:osm
pnpm etl:gemi            # needs GEMI_API_KEY in .env; 27 minutes for the default 2,000 on 5 Dec
GEMI_MAX_COMPANIES=200 pnpm etl:gemi   # a few minutes: set it low for a demo
```

The ΓΕΜΗ API's speed varies a lot (from 5 s to about 40 s a page), and the worker allows an import 20 minutes, so
a default `POST /sync/gemi` may time out and resume from its page. For a demo, put a low
`GEMI_MAX_COMPANIES` in `.env`.

```bash
# the Spark jobs (similar profiles, partners, clusters) start by themselves; to run them now:
docker compose --profile tools run --rm pipeline python -m pipeline ml
```

- `mode=full` reads everything; `mode=incremental` (the default) reads only what changed
  since the last successful run. In both, unchanged records cost nothing.
- **The ML jobs start by themselves after a sync.** Every 30 s the worker's sweep checks
  whether the profiles changed since the current ML results; once nothing has changed for
  60 s and no import is running, it queues one ML batch (about 2 minutes), so several syncs
  make one batch. For a live demo, shorten the waits:
  `SWEEP_INTERVAL_MS=5000 ML_QUIET_MS=5000 docker compose up -d worker` (compose passes
  them to the worker; unset or empty means the defaults). The `ml` command above still works by hand and skips
  kinds that are already up to date; it waits while a sweep batch is queued or running.
- Running the database tests while the worker is up: the sweep may start a batch during
  them. Stop the worker first (`docker compose stop worker`).
- Never edit an applied migration; add a new file in `db/migrations`. Never edit files in
  a `generated` folder.

### API at a glance

| Route | Returns |
|---|---|
| `GET /profiles` | Search (`q`, Greek or English) with filters (`type`, `sector`, `region`, `skill`, `source`, `cluster`) and paging; ranked by relevance with `q`, most complete profiles first without it |
| `GET /profiles/{id}` | One profile with its sources and cluster; 307 for a merged id |
| `GET /profiles/{id}/similar`, `/partners`, `/clients` | Recommendations from the current Spark runs; partners list the needs they cover and, for guessed needs, the rules behind them (`inferred_from`). Clients are the same pairs read the other way round: the profiles that list this one as a partner |
| `GET /clusters` | The clusters of the current run, with labels and sizes |
| `GET /analytics` | Live profiles counted per source, type, sector and region |
| `POST /sync/{source}`, `GET /sync/runs/{id}` | Start an import (`source_a`, `source_b`, `freelancer`, `osm`, `gemi`), follow its progress |
| `GET /docs` | Swagger UI; the OpenAPI document is at `/docs/json` and in `docs/openapi.json` |

Details, parameters and status codes: [apps/api/README.md](apps/api/README.md).

## Tests and CI

```bash
make test                               # pipeline tests in their own project (needs Compose 2.24+)
make test-ml                            # ML tests (Spark), same isolated project, about 8 minutes
pnpm typecheck
pnpm --filter @smarthelix/shared test   # schemas against their examples
pnpm --filter @smarthelix/api test      # API, on fixtures and on the database (stack running)
pnpm db:test                            # schema and search checks (stack running)
pnpm test:pipeline                      # adapters, ETL, dedup, ML job; needs pnpm db:seed
docker compose --profile tools run --rm -w /repo/services/ml pipeline python -m pytest -q   # ML
```

End-to-end tests (Playwright) drive the site in a browser against the running stack with the
seed loaded: search, open a profile from the results, and the same on a phone-sized screen.

```bash
pnpm --filter @smarthelix/web exec playwright install chromium   # once
pnpm --filter @smarthelix/web test:e2e
```

They expect the site at `http://127.0.0.1:5173` (`E2E_BASE_URL` changes it); `PW_CHANNEL=chrome`
uses an installed Chrome instead of the downloaded Chromium. They are not part of CI yet.

Database tests roll back everything they write. When the database is not reachable they
fail instead of passing silently; `SKIP_DB_TESTS=1` skips them on purpose.

[.github/workflows/ci.yml](.github/workflows/ci.yml) runs on every pull request to `main`,
every push to `main`, and by hand from the Actions tab. Two jobs run in parallel:

| Job | What it runs |
|---|---|
| Typecheck, schemas, API on fixtures, web build | `pnpm typecheck`, the shared schemas against their examples, that the generated TypeScript and Python types match the schemas, the API tests without a database, `vite build` |
| Database, pipeline, ML and worker | Postgres and Redis from `docker-compose.yml`, the migrations and the seed, then the schema checks, the API tests on the database, and the pipeline, ML and worker tests (including retried jobs) in the worker image |

A red check on a pull request names the step that failed; the second job prints the
container logs when something fails. If the generated-types step fails, run
`pnpm generate` and commit the result.

## Data and seeds

`make seed` (or `pnpm db:seed`) runs `db/seeds/load.sh`, which loads, in order:

- `db/seeds/001_dev.sql`: 4 hand-written profiles with hand-made ML results.
- `db/seeds/002_profiles.sql`: 2,000 generated profiles, plus 40 businesses planted in
  both sources to test dedup.
- `db/seeds/003_dev_partners.sql`: hand-made partners, shown until the first Spark run
  replaces them.

**The seeds are not safe to load twice.** On a database where they are already loaded and
synced, they would add the 40 planted duplicate pairs (80 profiles) back as separate,
unmerged profiles. So `load.sh` checks each file on its own and loads only the ones that
are missing: 001 if its hand-made dev profile is absent, 002 if there are no seed records
(ids like `a-seed-184`), 003 if its hand-made partners run is absent. A database with only
live data gets all three; a load that stopped halfway gets the rest. To start again from
nothing: `make reset CONFIRM=yes` (deletes ALL data), then `make up` and `make seed`.

The sources themselves come from migrations, so a database without seeds still has
all five (`source_a`, `source_b`, `freelancer`, `osm`, `gemi`). To regenerate the profiles and the mock-source data (the
planted pairs and their true labels go to `benchmarks/ground_truth/dedup_pairs.csv`, for
measuring dedup):

```bash
python benchmarks/generate/generate_seed_profiles.py
```

The seed data is synthetic: no real person or business is in it. The live sources
(Freelancer.com, OpenStreetMap, ΓΕΜΗ) bring real public data into your local database
only; it is never committed, and each profile links to its public page as the credit.

## ML results

Full write-up: [docs/report/ml.md](docs/report/ml.md); numbers in
[ml-evaluation.md](docs/report/ml-evaluation.md), examples in
[ml-examples.md](docs/report/ml-examples.md). On the seed (2,050 profiles after both syncs):

| Feature | Measure | Random | Same sector | Ours |
|---|---|---|---|---|
| Similar profiles | top 10 from the same field | 9.7% | 85.4% | 97.5% |
| Potential partners | top 10 from a needed field | 26.3% | 6.1% | 95.9% |
| Clusters | NMI against the true fields | 0.009 | 0.774 | 0.997 |

The seed's fields come from our own generator, so these show how well the models recover
what was planted, not quality on real listings. To measure again (about 20 minutes, stack
up, seed loaded and synced):

```bash
MSYS_NO_PATHCONV=1 docker compose --profile tools run --rm -w /repo/services/ml/src pipeline python -m smarthelix_ml.evaluate
```

## Benchmark

Exact search vs LSH in Spark on 1M vectors; plan in
[architecture.md](docs/architecture.md#benchmark), write-up in
[docs/report/ml.md](docs/report/ml.md#exact-search-against-lsh-on-one-million-vectors),
all numbers in `benchmarks/results/lsh.json`.

**Results** (one batch of 200 queries, median of 5 cached runs, 12 cores):

| Method | Time per query | Recall@10 |
|---|---|---|
| Exact, plain Spark SQL | 1,761 ms | 1 |
| Exact, tuned (numpy per partition) | 79 ms | 1 |
| LSH, 4 hash tables, bucket 0.1 | 363 ms | 0.94 |
| LSH, 1 hash table, bucket 0.02 (cheapest) | 33 ms | 0.15 |

LSH beats the naive exact search at every setting, but the tuned exact search beats every
LSH setting except the cheapest one. The join's distance threshold (0.912) caps Recall@10 at
0.9915; single `approxNearestNeighbors` calls take 149–395 ms at p50 (job overhead included);
building the index takes 4.1–5.0 s. Charts: `docs/report/figures/lsh-recall-vs-time.png`
and `lsh-grid.png`. To run it again (after the data and ground truth below):

```bash
MSYS_NO_PATHCONV=1 docker compose --profile tools run --rm -w /repo/services/ml/src pipeline python -m smarthelix_ml.lsh_benchmark
MSYS_NO_PATHCONV=1 docker compose --profile tools run --rm -w /repo/services/ml/src pipeline python -m smarthelix_ml.lsh_charts
```

The data is synthetic: 1M dense 128-dimensional vectors in 100 uneven, partly overlapping
Gaussian clusters, not built from the TF-IDF pipeline. Clusters differ in tightness, and ones
in the same group overlap, so some true neighbours lie in other clusters and LSH recall is
not trivially 100%. Needs numpy and pyarrow:

```bash
uv run --with numpy --with pyarrow python benchmarks/generate/generate_benchmark_vectors.py --queries 1000
# without local Python:
docker run --rm -v "$PWD:/repo" -w /repo python:3.11-slim sh -c \
  "pip install -q numpy pyarrow && python benchmarks/generate/generate_benchmark_vectors.py --queries 1000"
```

It takes about 10 seconds and writes, git-ignored, to `data/benchmark/`:
`vectors.parquet` (532 MB; `id`, `cluster`, `features`), `queries.parquet` (held-out
queries, not in the vectors) and `vectors.meta.json` (the settings). The same `--seed` gives
the same files. In Spark, `pyspark.ml.functions.array_to_vector` turns `features` into a
vector. `--n`, `--dim`, `--clusters`, `--spread` and `--queries` change the shape.
The exact top 10 of each query, the answer key LSH is graded against, comes from
`python -m smarthelix_ml.ground_truth` ([services/ml](services/ml/README.md)).

## Troubleshooting

| Problem | Fix |
|---|---|
| `localhost` is slow on Windows (about 200 ms per request) | Use `127.0.0.1` instead: Windows tries IPv6 first |
| Port 5432, 6379, 3000, 4000 or 5173 is already in use | Stop the other program, or the other Compose project using it |
| `make: command not found` | Install make (see [Install](#install)), then open a new terminal |
| `make seed` says "seed skipped" | The seeds are already loaded; to start over: `make reset CONFIRM=yes` |
| `make demo` ends with an ML lock message or exit 75 | The worker started the ML results by itself after the imports and is still computing them; `make logs` shows it. Nothing to fix |
| After `git pull` something behaves like the old version | `docker compose up --build`: the images hold the code (only `apps/web/src` is mounted) |
| `/similar`, `/partners` or `/clients` return `[]`, or the cluster is `null` | Run the ML command above; a fresh database has no Spark results yet |
| `POST /sync` answers 409 | A run of that source is already queued or running; the message names it |
| `POST /sync` answers 503 | Redis is not reachable; `docker compose ps` and start it |
| The ΓΕΜΗ import fails at once (exit 65) | `GEMI_API_KEY` is missing from `.env` or refused; add it, then `docker compose up -d` so the worker sees it |
| The OpenStreetMap import fails with "no Overpass server answered" | The public servers are busy; try again later. Import once before a demo |
| An ML batch takes many minutes | Many live profiles; lower the caps in `.env` (see Install) |
| Docker Desktop stopped: `cannot find ... dockerDesktopLinuxEngine` | Start Docker Desktop again, then `docker compose up -d` |
| VS Code: `Import "pyspark..." could not be resolved` | Only the editor: PySpark is installed in the worker image, not on your machine. The code runs and is tested in Docker |
| Paths like `/repo/...` break in Git Bash | Prefix the command with `MSYS_NO_PATHCONV=1` |

## Team and roles

| Role | Person | Owns |
|---|---|---|
| 1 · Pipeline and worker | George ([@GTRIANTAF](https://github.com/GTRIANTAF)) | Worker queues and launcher, the sweep that starts ML after syncs, Spark job runner, cross-source dedup, mock sources, live sources (Freelancer.com, OpenStreetMap, ΓΕΜΗ), benchmark data |
| 2 · Machine learning | Marios ([@marioskoukoutsis](https://github.com/marioskoukoutsis)) | Similarity, matchmaking (with inferred needs), clustering, evaluation, LSH benchmark and charts, ML report |
| 3 · Back-end, DB, connectors and infra | Maria ([@mariaaesopou](https://github.com/mariaaesopou)) | Repository and Compose, database and ER diagram, shared schemas, API and search, mock-source connectors and ETL, partial sync, API docs, CI, README |
| 4 · Front-end | Taxiarchis ([@TaxiarchisVaxevanis](https://github.com/TaxiarchisVaxevanis)) | React web app: search, filters, profile page, recommendations, overview page, end-to-end tests |

## Contributing

- `main` is protected: work on your branch (`backend`, `pipeline-spark`, `ml`,
  `frontend`) and open a pull request; it needs 1 approval. CI runs on every pull
  request: do not merge one with a red check.
- Merge pull requests with "Create a merge commit". Before opening one, merge `main` into
  your branch so CI tests what will land.
- Force pushes to `main` and deleting it are blocked.
- When a route changes, refresh `docs/openapi.json` with
  `pnpm --filter @smarthelix/api openapi`; when a schema changes, run `pnpm generate`.
