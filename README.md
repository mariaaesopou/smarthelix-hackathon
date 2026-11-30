# smarthelix-hackathon

[![CI](https://github.com/mariaaesopou/smarthelix-hackathon/actions/workflows/ci.yml/badge.svg)](https://github.com/mariaaesopou/smarthelix-hackathon/actions/workflows/ci.yml)

## Project purpose

SmartHelix Hackathon, Project 2: an aggregator for SMEs, young entrepreneurs and
freelancers, with Spark ML recommendations.

**Status: Day 7.** Both sources sync through the API and the worker (full or partial),
duplicates across sources are merged, the Spark jobs fill similar profiles, partners
and clusters, and the web app searches the real API. API reference:
http://localhost:3000/docs.

## Architecture

React, Fastify, PostgreSQL, Redis + BullMQ and PySpark. Spark never runs in the
request path.

- [Architecture, rules and schedule](docs/architecture.md)
- [ER diagram](docs/er-diagram.md)

## Repository layout

| Folder | Contents |
|---|---|
| `apps/web`, `apps/api`, `apps/worker` | React front-end; Fastify API; queue worker |
| `services/pipeline` | Python: connectors, ETL, resolution, Spark job runner |
| `services/ml` | PySpark ML functions: preprocessing, similarity, matchmaking, clustering, benchmark |
| `services/mock-sources` | Mock external sources |
| `packages/shared` | JSON Schemas, examples, generated types, constants |
| `db` | `migrations`, `seeds`, `tests` |
| `benchmarks` | `generate`, `ground_truth`, `run`, `results` |
| `data` | Local data, git-ignored |
| `docs` | Architecture, ER diagram, `report`, `slides` |
| `.github/workflows` | CI: every test on every pull request to `main` |

## Prerequisites

- Docker with Compose, to run the stack.
- Node 22+ and pnpm (`npm install -g pnpm@12.23.0`), to develop.

## Setup

```bash
cp .env.example .env
docker compose up --build
```

Defaults work as they are; edit `.env` only to change them.

Services start in order once their dependencies are healthy, and restart if they
crash. The web app reloads when you save a file in `apps/web/src`; for other
changes, run `docker compose up --build` again.

| Service | Address |
|---|---|
| Web | http://localhost:5173 |
| API | http://localhost:3000/health |
| API reference (Swagger) | http://localhost:3000/docs, also http://localhost:5173/api/docs |
| Mock sources | http://localhost:4000/health |
| PostgreSQL / Redis | localhost:5432 / localhost:6379 |

## Running

```bash
pnpm install
pnpm dev          # same as docker compose up --build
pnpm db:migrate   # apply new migrations
pnpm generate     # after editing packages/shared/schemas; commit the result
```

Never edit an applied migration; add a new file in `db/migrations`.
Never edit files in a `generated` folder.

## Tests

```bash
pnpm typecheck
pnpm --filter @smarthelix/shared test   # schemas against their examples
pnpm --filter @smarthelix/api test      # API, on fixtures and on the database (stack running)
pnpm db:test                            # schema and search checks (stack running)
pnpm test:pipeline                      # adapters, ETL, dedup, ML job; needs pnpm db:seed
```

### CI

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

```bash
pnpm db:seed      # synthetic data; needs the stack running
pnpm etl:a --mode full   # import source A through its connector
pnpm etl:b --mode full   # import source B (freelancers)
pnpm etl:a --mode incremental   # partial sync: only what changed since the last run
```

Connectors and how a run works: [services/pipeline/README.md](services/pipeline/README.md).

`db:seed` loads `db/seeds/001_dev.sql` (4 hand-written profiles with ML results)
and `db/seeds/002_profiles.sql` (2,000 generated profiles plus 40 businesses planted in both sources), then
`db/seeds/003_dev_partners.sql` (hand-made partners until the Spark matchmaking
job exists). All are safe to run
again. To regenerate the profiles and the mock-source data (the planted pairs and their
true labels go to `benchmarks/ground_truth/dedup_pairs.csv`, for measuring dedup):

```bash
python benchmarks/generate/generate_seed_profiles.py
```

The sources themselves come from a migration, so a database without seeds still
has `source_a` and `source_b`. Files in `data/` are git-ignored.

## Benchmark

Exact search vs LSH in Spark on over 1M vectors; plan in
[architecture.md](docs/architecture.md#benchmark). Results: TBD.

The data is synthetic: 1M dense 128-dimensional vectors in 100 uneven, partly overlapping
Gaussian clusters, not built from the TF-IDF pipeline. Clusters differ in tightness, and ones
in the same group overlap, so some true neighbours lie in other clusters and LSH recall is
not trivially 100%. Needs numpy and pyarrow:

```bash
uv run --with numpy --with pyarrow python benchmarks/generate/generate_benchmark_vectors.py
```

It takes about 10 seconds and writes, git-ignored, to `data/benchmark/`:
`vectors.parquet` (532 MB; `id`, `cluster`, `features`), `queries.parquet` (200 held-out
queries, not in the vectors) and `vectors.meta.json` (the settings). The same `--seed` gives
the same files. In Spark, `pyspark.ml.functions.array_to_vector` turns `features` into a
vector. `--n`, `--dim`, `--clusters`, `--spread` and `--queries` change the shape.

## Team and roles

TBD.

## Contributing

- `main` is protected: work on a branch and open a pull request with 1 approval.
- Name branches by type, for example `feat/search-page` or `chore/day1-repo`.
- Force pushes to `main` and deleting it are blocked. CI checks: TBD.
