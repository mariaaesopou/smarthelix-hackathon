# API

Fastify (TypeScript). Every response body follows a schema in `packages/shared`.
Through the web app the same routes are under `/api`, for example
`http://localhost:5173/api/profiles`.

## Routes

| Route | Returns | Errors |
|---|---|---|
| `GET /health` | `{ "status": "ok" }` | 503 when the database is down |
| `GET /profiles` | `ProfilePage` (`profile-page.json`) | 400 |
| `GET /profiles/{id}` | `Profile` (`profile.json`) | 307, 400, 404 |
| `GET /profiles/{id}/similar` | `Recommendation[]` (`recommendation.json`) | 307, 400, 404 |
| `GET /profiles/{id}/partners` | `Recommendation[]` (`recommendation.json`) | 307, 400, 404 |
| `GET /profiles/{id}/clients` | `Recommendation[]` (`recommendation.json`) | 307, 400, 404 |
| `GET /clusters` | `Cluster[]` (`cluster.json`) | — |
| `GET /analytics` | `Analytics` (`analytics.json`) | — |
| `GET /docs` | This reference as a Swagger page; the OpenAPI document is `/docs/json` | — |
| `POST /sync/{source}` | 202 + `SyncRun` (`sync-run.json`) | 400, 404, 409, 422, 503 |
| `GET /sync/runs/{id}` | `SyncRun` (`sync-run.json`) | 400, 404 |

Errors use `error.json`: `{ "statusCode", "error", "message" }`.

### `GET /profiles`

| Parameter | Meaning |
|---|---|
| `q` | Words to find in name, skills, services and description, Greek or English; accents and case are ignored, and similar names match |
| `type` | `sme`, `young_entrepreneur` or `freelancer` |
| `sector`, `region`, `source` | Exact value, for example `region=Attica` or `source=source_b`. Repeat to match any of several: `region=Attica&region=Crete` (at most 20 each) |
| `skill` | Exact skill, for example `skill=React` |
| `cluster` | Cluster id of the current clustering run (see `GET /clusters`). Repeat to match any of several: `cluster=1&cluster=4` |
| `page` | From 1, default 1 |
| `per_page` | 1–100, default 20 |

With `q`, results are ranked by relevance. Without it, the most complete profiles
come first, then by name: one point each for a description of at least 8 words,
skills, services, a website, a sector and a region (0–6). Thin profiles sort lower
but are never hidden. At most 1,000
results can be skipped (`page` × `per_page`); deeper pages return 400. Merged and
deleted profiles are never listed.

### `GET /profiles/{id}`

- **200:** the profile, its sources with links, and its cluster (`null` before the
  first clustering run).
- **307:** the id was merged into another profile; `Location` is the survivor's id,
  relative to `/profiles/`, so it also works behind `/api`.
- **404:** unknown or deleted id. **400:** not a UUID.

### `GET /profiles/{id}/similar` and `/partners`

Recommendations the Spark jobs wrote, read from the run in `ml_current`
(`similarity` → `similar_profiles`, `matching` → `potential_partners`). The API
never computes them, and a half-written run is never visible.

- **200:** a list of `{ profile: ProfileCard, rank, score, matched_needs, inferred_from }`,
  best first. `matched_needs` lists the needs of the requested profile that a partner
  offers; it is empty for similar profiles. `inferred_from` is `[]` unless the requested
  profile states no needs and the ML job guessed them by rules: then it names every rule
  behind the match (["no website listed"]), and the web shows the match as a suggestion. No current run, or
  no rows, gives `[]`; the two cases are not told apart yet.
- `score` is the job's value at full precision (cosine similarity for similar
  profiles, 0–1 for partners); round it where it is displayed.
- `limit`: 1–20, default 10 (the jobs store 20 per profile).
- A target that was merged is replaced by its survivor; deleted targets and the
  profile itself are dropped; each profile appears once, at its best rank, and
  ranks restart at 1 (architecture rule 21).
- **307** for a merged id (`Location: ../{survivor}/similar`), **404** for an
  unknown or deleted one, **400** for a malformed id or limit.

### `GET /profiles/{id}/clients`

Potential clients: the profiles whose potential partners include this one. The same rows
of `potential_partners` (current `matching` run) as `/partners`, read the other way round,
so nothing new is computed and the score is the one the client's list has.

- **200:** the same items as `/partners`. `matched_needs` are the client's needs that the
  requested profile offers; `inferred_from` names the rules when the client states no needs
  and they were guessed.
- **Order:** best `score` first, then by id, and ranks restart at 1. Each client ranked its
  own partners, so ranks from different lists cannot be compared; scores can (all 0–1, one
  formula).
- Rows that point at a profile merged into the requested one count as its own (a merge can
  come after the ML run). A merged client is replaced by its survivor and keeps its best
  score; deleted clients and the profile itself are dropped.
- `limit`, 307, 404 and 400 as for `/partners`. The web shows this list on freelancers only,
  as "Potential clients".

`pnpm db:seed` loads hand-made partners (`db/seeds/003_dev_partners.sql`: a partner
offers something the profile needs) until the first Spark run replaces them. The
worker runs the Spark jobs after a sync; by hand:
`docker compose --profile tools run --rm pipeline python -m pipeline ml`.

### `GET /clusters`

The clusters of the current clustering run (`ml_current` kind `clustering`):
`{ id, label, size }`, ordered by `id`. `label` is the cluster's top terms, and
`size` counts live profiles only. Before the first clustering run the list is `[]`.
Use `id` as the `cluster` filter of `GET /profiles`; ids belong to one run, so a
new run can renumber them.

### `GET /analytics`

Live profiles counted per source, type, sector and region, for charts:
`{ total, by_source, by_type, by_sector, by_region }`, each list made of
`{ value, count }`, largest count first.

- Merged and deleted profiles are not counted.
- A profile merged from two sources counts once in each, so `by_source` can add up
  to more than `total`. The other lists add up to `total` exactly.
- `value: null` counts the profiles where that field is empty (no sector, no region).
- Every number comes from one SQL statement, so they all describe the same moment.

### `GET /docs`

The Swagger page: every route, its parameters, its responses with their schemas,
and a "Try it out" button. The OpenAPI 3.1 document itself is at `/docs/json`. It is
built from the route schemas, so it cannot drift from the code. Through the web app it
is at `http://localhost:5173/api/docs`, and "Try it out" then calls `/api/...`.

A copy is kept in [docs/openapi.json](../../docs/openapi.json) for the report. A test
fails when the copy is out of date; after changing a route, run:

```bash
pnpm --filter @smarthelix/api openapi
```

### `POST /sync/{source}`

Starts an import of one source; the worker runs its connector. `?mode=full` reads
everything, `?mode=incremental` (the default) only what changed since the last
successful run.

1. Inserts a `sync_runs` row (`queued`), then adds an `etl` job whose id is that
   row's id (architecture rule 8). The connector continues the same row
   (`--sync-run-id`) through `etl_running` to `resolved` or `failed`.
2. Answers **202** with the `SyncRun` and `Location: runs/{id}`. Poll
   `GET /sync/runs/{id}` for progress and counts.

| Status | When |
|---|---|
| 409 | A run of this source is already queued or running; the message names it |
| 404 | No such source |
| 422 | The source has no connector yet (`syncSources` in `packages/shared/constants.json`) |
| 503 | Redis is unavailable; the row is marked `failed` (`queue_unavailable`) so it does not block the next sync |

```bash
curl -X POST "http://localhost:3000/sync/source_a?mode=full"
curl "http://localhost:3000/sync/runs/<id>"
```

`/sync` is enabled when the API runs on the database and `REDIS_URL` is set; with
`PROFILES_SOURCE=fixtures` it is off. Add a source to `syncSources` when its
connector exists.

## Data source

`PROFILES_SOURCE` (in `.env`) chooses where profiles come from:

- `database` (default): PostgreSQL, with the search in `db/migrations/*_search_functions.sql`.
- `fixtures`: the four profiles and their hand-made similar profiles and partners in
  `src/repositories/fixtures/profiles.json`, no database needed.

## Code

`routes` (paths and schemas) → `controllers` (HTTP replies) → `services` (paging
rules) → `repositories` (fixtures or SQL). The SQL is plain and parameterised: the
search uses PostgreSQL functions that an ORM would not express.

## Tests

```bash
pnpm --filter @smarthelix/api test
```

The database tests use the local compose database (`TEST_DATABASE_URL` overrides
it) and roll back everything they write. When it is not reachable they fail, so a
stopped stack never looks like a pass; `SKIP_DB_TESTS=1` skips them on purpose.
