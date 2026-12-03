# smarthelix-hackathon

[![CI](https://github.com/mariaaesopou/smarthelix-hackathon/actions/workflows/ci.yml/badge.svg)](https://github.com/mariaaesopou/smarthelix-hackathon/actions/workflows/ci.yml)

SmartHelix Hackathon, Project 2: one place to find Greek SMEs, young entrepreneurs and
freelancers. Profiles are imported from two independent platforms, cleaned, merged when
the same business appears on both, and searchable in Greek or English. Spark ML adds
similar profiles, potential partners (who offers what a profile needs) and clusters.

**Status: Day 8.** Both sources sync through the API and the worker (full or partial),
duplicates across sources are merged, the Spark jobs fill similar profiles, partners and
clusters and start by themselves after a sync, the web app runs on the real API, the API
is documented at `/docs`, and CI runs every test on every pull request. Still open: soft
delete of records that vanish from a source, and the LSH benchmark results.

## Contents

- [Quick start](#quick-start)
- [Architecture](#architecture)
- [Install](#install)
- [Run](#run)
- [Tests and CI](#tests-and-ci)
- [Data and seeds](#data-and-seeds)
- [Benchmark](#benchmark)
- [Troubleshooting](#troubleshooting)
- [Team and roles](#team-and-roles)
- [Contributing](#contributing)

## Quick start

Needs Docker with Compose and Node 22+ with pnpm (see [Install](#install)).

```bash
pnpm install
docker compose up --build -d --wait   # first build takes a few minutes
pnpm db:seed                          # 2,000 synthetic profiles

# import both sources through the API (the worker runs the connectors)
curl -X POST "http://localhost:3000/sync/source_a?mode=full"
curl -X POST "http://localhost:3000/sync/source_b?mode=full"

# compute similar profiles, partners and clusters with Spark (about 2 minutes)
docker compose --profile tools run --rm pipeline python -m pipeline ml
```

Then open http://localhost:5173 for the web app and http://localhost:3000/docs for the
API reference. Each `POST /sync` answers with a run id; `GET /sync/runs/{id}` shows its
progress and counts.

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
                       mock-sources ◀── python -m pipeline etl ───────────────┘   │
                     (source A API,      extract → validate → clean → upsert      │
                      source B export)   → resolve profiles → merge duplicates    │
                                                                                  │
                                         python -m pipeline ml (PySpark) ─────────┘
                                         similar profiles, partners, clusters
```

| Service | What it does |
|---|---|
| `web` | Search page with filters and paging, profile page with its sources, similar profiles, potential partners and cluster; works on phone widths, with clear loading, empty and error states |
| `api` | REST API: search, profiles, recommendations, clusters, analytics, sync; reads PostgreSQL only and never runs Spark |
| `worker` | Consumes the `etl` and `ml` queues and starts the Python jobs as child processes (exit codes 0 ok, 75 retry, 65 permanent) |
| `postgres` | All data: source records, profiles, ML results, sync runs; Greek full-text search |
| `redis` | BullMQ job queues |
| `migrate` | Applies `db/migrations` with dbmate, then exits; `api` and `worker` wait for it |
| `mock-sources` | The two platforms we import from: source A (SMEs and startups, paged API with `updated_since`) and source B (freelancers, one JSON export) |

### How data moves

1. **Sync.** `POST /sync/{source}` inserts a `sync_runs` row and adds an `etl` job whose
   id is that row's id. The worker runs `python -m pipeline etl` for the source.
2. **ETL** ([services/pipeline](services/pipeline/README.md)). The connector reads the
   source page by page; each record is validated against its source schema, mapped to the
   common schema, cleaned (canonical regions, links, lists) and upserted into
   `source_records` on `(source, source_id)`. Only allowlisted fields are stored; each
   page commits together with the run's cursor.
3. **Partial sync.** A content hash skips records that did not change; source A is also
   asked only for records changed since the last successful run (`updated_since`).
4. **Resolution.** Every changed record creates or updates its profile; profiles of the
   same business from different sources (same normalised name and region) are merged,
   and the merged id answers with a 307 redirect to the survivor.
5. **ML** ([services/ml](services/ml/README.md)). Spark computes TF-IDF similarity, needs →
   offers matching and KMeans clusters into new ML runs. A run becomes visible only after
   it is validated, by switching that kind's pointer in `ml_current`, so the API never
   shows half-written results.
6. **API** ([apps/api](apps/api/README.md)) reads profiles and the current ML runs and
   serves them to the web app.

### Main design choices

- **ETL, not ELT:** records are validated and cleaned before they are stored, so the
  database only holds data in the common shape.
- **One contract, three languages:** JSON Schemas in `packages/shared` generate the
  TypeScript and Python types, and every API response is validated against them in tests.
- **Spark stays out of the request path:** the API only reads results Spark has written.
- **Privacy:** logs and job payloads hold internal ids only; an erasure blocklist (HMAC of
  source and source id) stops a deleted person from being imported again.

More: [architecture rules and schedule](docs/architecture.md),
[ER diagram](docs/er-diagram.md), [API reference](apps/api/README.md) (also live at
`/docs`), [pipeline](services/pipeline/README.md), [ML](services/ml/README.md),
[shared schemas](packages/shared/README.md).

### Repository layout

| Folder | Contents |
|---|---|
| `apps/web`, `apps/api`, `apps/worker` | React front-end; Fastify API; queue worker |
| `services/pipeline` | Python: connectors, ETL, resolution and dedup, Spark job runner |
| `services/ml` | PySpark ML functions: preprocessing, similarity, matchmaking, clustering, evaluation, benchmark ground truth |
| `services/mock-sources` | The two mock source platforms and their fixture data |
| `packages/shared` | JSON Schemas, examples, generated types, constants |
| `db` | `migrations`, `seeds`, `tests` |
| `benchmarks` | `generate`, `ground_truth`, `run`, `results` |
| `data` | Local data (benchmark vectors, ML reports), git-ignored |
| `docs` | Architecture, ER diagram, `openapi.json`, `report`, `slides` |
| `.github/workflows` | CI: every test on every pull request to `main` |

## Install

- **Docker with Compose** (Docker Desktop on Windows and macOS). Give Docker at least
  6 GB of memory: the worker is capped at 4 GB for Spark. The images take about 6 GB of
  disk.
- **Node 22+ and pnpm 12.23.0** (`npm install -g pnpm@12.23.0`), for `pnpm` commands and
  the API tests.
- **No local Python or Java is needed.** Every Python job, Spark included, runs in the
  worker image through `docker compose --profile tools run --rm pipeline ...`.

```bash
git clone https://github.com/mariaaesopou/smarthelix-hackathon.git
cd smarthelix-hackathon
pnpm install
cp .env.example .env      # optional: the defaults work as they are
```

`.env.example` explains every variable. The database password there is a local
placeholder; never commit real secrets.

## Run

```bash
docker compose up --build       # or: pnpm dev
```

Services start in order once their dependencies are healthy, and restart if they crash.
The web app reloads when you save a file in `apps/web/src`; after pulling other changes,
run `docker compose up --build` again.

| Service | Address |
|---|---|
| Web | http://localhost:5173 |
| API | http://localhost:3000/health |
| API reference (Swagger) | http://localhost:3000/docs, also http://localhost:5173/api/docs |
| Mock sources | http://localhost:4000/health |
| PostgreSQL / Redis | localhost:5432 / localhost:6379 |

### Everyday commands

```bash
pnpm db:migrate     # apply new migrations
pnpm db:seed        # load the synthetic profiles (safe to run again)
pnpm generate       # after editing packages/shared/schemas; commit the result

# import a source: through the API (queued, the worker runs it) ...
curl -X POST "http://localhost:3000/sync/source_a?mode=incremental"
# ... or directly, without the queue
pnpm etl:a --mode full
pnpm etl:b --mode full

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
| `GET /profiles` | Search (`q`, Greek or English) with filters (`type`, `sector`, `region`, `skill`, `source`, `cluster`) and paging |
| `GET /profiles/{id}` | One profile with its sources and cluster; 307 for a merged id |
| `GET /profiles/{id}/similar`, `/partners` | Recommendations from the current Spark runs |
| `GET /clusters` | The clusters of the current run, with labels and sizes |
| `GET /analytics` | Live profiles counted per source, type, sector and region |
| `POST /sync/{source}`, `GET /sync/runs/{id}` | Start an import, follow its progress |
| `GET /docs` | Swagger UI; the OpenAPI document is at `/docs/json` and in `docs/openapi.json` |

Details, parameters and status codes: [apps/api/README.md](apps/api/README.md).

## Tests and CI

```bash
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

`pnpm db:seed` loads, in order (all safe to run again):

- `db/seeds/001_dev.sql`: 4 hand-written profiles with hand-made ML results.
- `db/seeds/002_profiles.sql`: 2,000 generated profiles, plus 40 businesses planted in
  both sources to test dedup.
- `db/seeds/003_dev_partners.sql`: hand-made partners, shown until the first Spark run
  replaces them.

The sources themselves come from a migration, so a database without seeds still has
`source_a` and `source_b`. To regenerate the profiles and the mock-source data (the
planted pairs and their true labels go to `benchmarks/ground_truth/dedup_pairs.csv`, for
measuring dedup):

```bash
python benchmarks/generate/generate_seed_profiles.py
```

The data is synthetic: no real person or business is in it.

## Benchmark

Exact search vs LSH in Spark on 1M vectors; plan in
[architecture.md](docs/architecture.md#benchmark). Results: TBD.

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
| After `git pull` something behaves like the old version | `docker compose up --build`: the images hold the code (only `apps/web/src` is mounted) |
| `/similar` or `/partners` return `[]`, or the cluster is `null` | Run the ML command above; a fresh database has no Spark results yet |
| `POST /sync` answers 409 | A run of that source is already queued or running; the message names it |
| `POST /sync` answers 503 | Redis is not reachable; `docker compose ps` and start it |
| Docker Desktop stopped: `cannot find ... dockerDesktopLinuxEngine` | Start Docker Desktop again, then `docker compose up -d` |
| VS Code: `Import "pyspark..." could not be resolved` | Only the editor: PySpark is installed in the worker image, not on your machine. The code runs and is tested in Docker |
| Paths like `/repo/...` break in Git Bash | Prefix the command with `MSYS_NO_PATHCONV=1` |

## Team and roles

| Role | Person | Owns |
|---|---|---|
| 1 · Pipeline and worker | George ([@GTRIANTAF](https://github.com/GTRIANTAF)) | Worker queues and launcher, Spark job runner, cross-source dedup, mock sources, benchmark data |
| 2 · Machine learning | Mario ([@marioskoukoutsis](https://github.com/marioskoukoutsis)) | Similarity, matchmaking, clustering, evaluation, benchmark ground truth |
| 3 · Back-end, DB, connectors and infra | Maria ([@mariaaesopou](https://github.com/mariaaesopou)) | Repository and Compose, database and ER diagram, shared schemas, API, source connectors and ETL, partial sync, API docs, CI |
| 4 · Front-end | Taxiarchis ([@TaxiarchisVaxevanis](https://github.com/TaxiarchisVaxevanis)) | React web app: search, filters, profile page, recommendations |

## Contributing

- `main` is protected: work on your branch (`backend`, `pipeline-spark`, `ml`,
  `frontend`) and open a pull request; it needs 1 approval. CI runs on every pull
  request: do not merge one with a red check.
- Merge pull requests with "Create a merge commit". Before opening one, merge `main` into
  your branch so CI tests what will land.
- Force pushes to `main` and deleting it are blocked.
- When a route changes, refresh `docs/openapi.json` with
  `pnpm --filter @smarthelix/api openapi`; when a schema changes, run `pnpm generate`.
