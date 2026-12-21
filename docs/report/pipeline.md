# Data sources, the Spark runner and deduplication

Five sources feed one database. Python connectors fetch and clean them, a resolution step merges
the same business seen in several sources, and a Node worker starts the Spark jobs that
`services/ml` defines. Everything starts with `make up` and `make demo` (Docker only).

## 1. Data sources

| Source | What it is | How it is read | In our demo database |
|---|---|---|---|
| Source A (mock) | SMEs and start-ups, synthetic | API, 100 per page, `updated_since` | about 2,000 profiles, shared with B |
| Source B (mock) | Freelancers, synthetic | one export, cut into pages | (see A) |
| Freelancer.com | Freelancers in Greece, real | public directory API, written permission | 961 |
| OpenStreetMap | Businesses (`office=*`, `craft=*`), real | Overpass API, edited-since filter | 4,230 |
| ΓΕΜΗ | Greek business registry, real | open data API, newest first, personal key | 810 |

**One path for every source.** A connector yields pages of raw records. Each record is checked
against its own JSON Schema, mapped to one normalised shape and cleaned (trimmed text, canonical
region names, http(s) links only). A record that fails is counted as invalid and skipped, and
only its field names are logged, never its values. The load step upserts on
`(source, source_id)`, stores only allow-listed fields, and commits each page together with the
run's cursor. A record whose content hash is unchanged costs nothing, so a repeated or
incremental run does only the work that changed. Adding a source means writing one connector.

**What the real sources taught us.**
- *Privacy first.* Each connector drops fields before validating: Freelancer.com's hourly rate,
  last name and email; OpenStreetMap's phone numbers and editor names; ΓΕΜΗ's partners, tax
  number, phone and address. ΓΕΜΗ sole traders are skipped, because their registered name is a
  person's own name.
- *No source states needs.* So the connectors turn skills and activities into the phrases that
  needs use ("Shopify" becomes "online store"; an accountant's ΚΑΔ offers "bookkeeping"), and
  the matching job guesses needs for profiles that state none (see Section 4.2).
- *OpenStreetMap repeats itself.* One brand appeared as 26 branches. The connector now
  collapses branches that share a brand tag into one profile and skips names that only say what
  the business is ("Λογιστικό γραφείο"): 4,400 records became 4,230. Most real branches carry
  no brand tag, so ΔΕΗ, ΟΤΕ and Cosmote still repeat; a list of known chains is the next step.
- *ΓΕΜΗ is slow and variable.* About 5 to 40 seconds a page at 40 requests a minute. 2,000
  companies took 27 minutes on 5 December, while 200 took seconds on 6 December. The demo
  therefore caps it at 200 (`GEMI_MAX`), and a missing key skips only that import.

## 2. The Spark runner

Spark never runs in the request path. The API writes a `sync_runs` row and queues a job; a Node
worker (one replica) runs imports, then resolution, and a sweep every 30 seconds decides when
Spark should run. After the last change the sweep waits 60 seconds of quiet (at most 10
minutes), then creates one batch, so ten imports in a row cause one ML run, not ten.

The worker starts `python -m pipeline ml` as a child process with asynchronous `spawn` and
reads its exit code: 0 success, 75 try later, 65 permanent failure. A timeout kills the whole
process tree. The three kinds (similar profiles, potential partners, clusters) share one
Spark session on one snapshot of the profiles, and each follows the same life cycle:

1. Start a run row stamped with the `data_version` read before loading. If data changes during
   the run, the run is stale and the sweep runs again.
2. Take two advisory locks on one dedicated connection: erasure shared, ML exclusive. A second
   ML run exits 75 instead of running twice (`make demo` can end with that message when the
   worker has already started the batch; nothing is wrong).
3. Compute with the PySpark functions of `services/ml`, write through JDBC, and validate what
   actually landed in Postgres (row counts, score ranges).
4. In one transaction, mark the run succeeded and move the `ml_current` pointer to it. A failed
   run deletes its partial rows and leaves the pointer alone.

The API reads only through `ml_current`, so a reader sees the old complete results or the new
complete ones, never a mixture, and one kind failing does not block the others. A batch on all
sources (7,816 profiles) took about 4 minutes.

## 3. Deduplication

**Rule.** Two profiles are one business when their normalised name (lowercase, no accents or
punctuation, `Α.Ε.` equal to `ΑΕ`) and their region are equal and they come from different
sources. Type is not compared, since each connector has its own types. Profiles in the same
source, without a region, or with different websites are never merged, and a one-word name
needs the same website domain. A merge moves the source records to the survivor, rebuilds it
from all its records, and sets `merged_into` on the other profile; nothing is deleted, and the
API answers a merged id with a redirect to the survivor. Confidence is 0.8, or 0.9 when the
websites share a domain.

**Measured.** The seed plants 40 pairs across A and B with known labels (34 the same business
in different spellings, 6 decoys with the same name and region but different websites). On the
clean-room run of `make demo` (6 December, fresh clone):

| | Merged | Kept apart |
|---|---|---|
| 34 true pairs (case, spacing, accents, company form, missing website) | 34 | 0 |
| 6 decoys (different websites) | 0 | 6 |

All 34 were found with no false merge, so precision and recall are both 1.0 on the seed. As
with the ML scores, the seed is our own generator: this shows the rule does what we designed,
not how often real businesses match. On real data the same run merged one more pair, an
OpenStreetMap business named "Atlas Consulting" with a synthetic profile of the same name. It
is a coincidence between synthetic and real names, and it would not occur without mock data.

**Limits.** Names that differ in more than case, accents and company form are not merged.
Near-matches are meant to create a review candidate (the `match_candidates` table exists, but
nothing writes to it: the review flow was cut). Merges are never undone automatically. A source
that deletes a record does not delete our profile, because soft delete is not built.

## 4. Does it work from scratch?

A fresh clone of `main` (`git clone`, then `cp .env.example .env`, no ΓΕΜΗ key) ran
`make demo` to the end in 9 minutes 22 seconds, with no manual step. It built the images, loaded
the seeds, imported both mock sources, Freelancer.com and OpenStreetMap, merged the duplicates,
reported the missing ΓΕΜΗ key as a skipped import, and left the worker computing the ML results.
With a key, ΓΕΜΗ adds a few minutes (200 companies); the earlier full run took 14 minutes 9
seconds. Tests: `make test` (282 passed) and `make test-ml` (116 passed, 1 skipped) run in
their own Compose project and never touch the demo data.
