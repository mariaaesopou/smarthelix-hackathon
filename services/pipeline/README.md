# services/pipeline

Python: connectors, ETL, resolution and the Spark job runner. Every job runs as
`python -m pipeline <job>` (`cli.py`); the worker starts jobs the same way.

## Run

No local Python needed; these commands run in a container (the stack must be up):

```bash
pnpm etl:a --mode full           # import every profile of source A
pnpm etl:a --mode incremental    # only profiles changed since the last run
pnpm etl:b --mode full           # import source B's freelancer export
pnpm test:pipeline               # unit tests and database tests
```

Through the API, `POST /sync/source_a` or `POST /sync/source_b` queues the same
run for the worker (see `apps/api/README.md`).

Output: the run id and counts (`fetched`, `inserted`, `updated`, `unchanged`,
`invalid`, `blocked`, `profiles_created`, `profiles_updated`, `profiles_merged`). Exit codes: 0
success, 75 retry later (source down, another run active), 65 permanent failure
(`errors.py`). Inside the worker image the same run is
`python -m pipeline etl --source source_a --mode full`.

## Sources

| | Source A (SMEs, startups) | Source B (freelancers) |
|---|---|---|
| Connector | `connectors/source_a.py` | `connectors/source_b.py` |
| Reads | `GET /a/profiles`, 100 per page | `GET /b/export.json`, the whole export, cut into pages of 100 |
| Schema | `source-a-record.json` | `source-b-record.json` |
| Type | `SME` → `sme`, `Startup` → `young_entrepreneur` | always `freelancer` |
| Partial sync | `updated_since` = last watermark − 5 min, plus the hash | the hash only: B has no `updated_since`, so every run reads the export and unchanged records are counted `unchanged` |
| Not stored | — | `hourlyRate`, `availability` (validated, never mapped) |

## How one run works (ETL)

1. **Extract:** the connector reads the source page by page (`pages`).
2. **Transform:** each raw record is validated against its source schema, mapped
   to `NormalizedRecord` and cleaned (`etl/clean.py`): trimmed text, no
   duplicate list items, canonical region names, http(s) links only. A record
   that fails is counted as `invalid` and skipped; its field names are reported,
   never its values.
3. **Load:** upsert into `source_records` on `(source, source_id)`, storing only
   the normalised fields in `raw`. A record whose hash did not change is
   `unchanged`. Each page and the run's cursor are committed together. Erased
   records (blocklist in `erasures`) are skipped.
4. **Resolve:** every record whose hash changed creates or updates its profile,
   then profiles of the same business from different sources are merged
   (`resolution/dedup.py`); `data_version` goes up only if something changed.

Every run is a `sync_runs` row: `etl_running` → `etl_done` → `resolved`, or
`failed` with the error type. A run started by `POST /sync` continues the row
the API created (`--sync-run-id`).

## Full or partial sync

| Mode | Reads | Work done |
|---|---|---|
| `full` | every record of the source | only for records whose hash changed |
| `incremental` (the API's default) | source A: records changed since the last watermark − 5 min; source B: the whole export | the same |

- The watermark is the newest `updated_at` the source sent in the last
  successful run. It moves only when a run succeeds and never moves back: a run
  that finds nothing new keeps it, and a failed run leaves the previous one.
- The 5-minute overlap re-reads a few records on purpose, so nothing changed at
  the edge is missed; their hash is unchanged, so they cost nothing.
- A run where nothing changed leaves `data_version` as it is, so the ML jobs do
  not run again.
- Fields that are never stored (source B's `hourlyRate`, `availability`) are not
  in the hash: a change in them alone is not a change.
- Deletions are not detected yet: a record that disappears from a source stays
  (architecture rule 3).

## The live source: Freelancer.com

`connectors/freelancer.py` imports public profiles of freelancers in Greece from
the Freelancer.com API (`GET /users/0.1/users/directory`, about 4,300 profiles,
100 per request with a 1 s pause). It is used with Freelancer's written permission:
their User Agreement (section 33) forbids automated access to the API without it.
Run it with `pnpm etl:freelancer`, or `POST /sync/freelancer?mode=full`.

- **Privacy.** The API returns about 40 fields per user; the connector keeps only
  the ones in `freelancer-record.json` before validating, so the hourly rate, last
  name, email and reputation never enter the pipeline. Coordinates only place the
  profile in a region. Employer-only accounts are skipped.
- **Mapping.** Skills become `skills`; `services` holds them too, plus the phrases
  they amount to in the words needs use ("Shopify" → "online store", see
  `etl/vocabulary.py`), so SMEs that need them get these freelancers as partners; the most frequent skill category becomes the
  sector, in the sector names the other sources use. Profiles state no needs.
- **Full runs only.** The directory has no "changed since" filter and no modified
  date, so every run reads it all and the content hash skips unchanged profiles.
- **Settings.** `FREELANCER_MAX_PROFILES` caps a run (default 1000 in docker-compose; 0 means no cap);
  `FREELANCER_API_URL` points elsewhere (tests never call the real API).

## The live source: OpenStreetMap

`connectors/osm.py` imports named businesses in Greece (OSM `office=*` and
`craft=*`: accountants, architects, IT firms, wineries, workshops... about 4,500
after skipping government offices, embassies, schools and other non-businesses)
through the Overpass API. The data is open (© OpenStreetMap contributors, ODbL):
no key or permission, only credit. Run it with `pnpm etl:osm`, or
`POST /sync/osm`.

- **Really incremental.** Every element has its last edit time, so an incremental
  run asks Overpass only for businesses edited since the last run.
- **Privacy.** Phone numbers, emails and the editor's user name and id are dropped
  before validating (`osm-record.json`); coordinates only place the region.
- **Mapping.** The kind gives the sector, in the other sources' names, and the
  services: its own word plus the phrases needs use, in English and Greek (an
  accountant offers "bookkeeping", "τήρηση βιβλίων", "tax filing"...; see
  `etl/vocabulary.py`), so SMEs that need them find these businesses as partners. Most businesses have no description and none states needs.
- **Chains: one profile each.** Branches tagged with the same brand (`brand:wikidata`, else
  the `brand` text, folded) become ONE profile named by the brand, under the source id
  `chain/<key>`. Dedup rightly never merges two records of one source (rule 5), so the
  connector does it; it keeps no state, because an incremental run sees only the branches
  edited since the last one. A chain record holds only the brand: no region, description,
  website, sector or services (branches differ in kind and in whether they list a site), and
  no timestamp. Otherwise the branch seen last would change the record, and every such change
  starts a new ML batch. A branch with no `brand` tag is not a chain; with a wikidata id the
  brand text may still be spelled differently by branches, so the name can differ between runs.
- **Generic names are skipped.** A name that only says what the business is ("Λογιστικό
  γραφείο", "Τεχνικό Γραφείο") tells one business from another no better than its kind does.
  Every word must be a generic one (`GENERIC_WORDS`: a stem of 5+ letters covers its endings),
  a word of the business's own kind, a stopword or a legal form (ΟΕ, ΑΕ, ΕΠΕ, ΙΚΕ, also dotted);
  a surname, a distinctive word or a number ("2 architects") keeps the profile. The run counts
  them as skipped with the reason "generic name".
- **After changing the connector, re-import.** There is no soft delete yet (rule 3), so records
  the new rules would skip or collapse stay next to the new ones until they are cleared. Clear
  and re-import (the ML batch then starts by itself):

  ```sql
  BEGIN;
  CREATE TEMP TABLE osm_only ON COMMIT DROP AS
    SELECT p.id FROM profiles p
    WHERE EXISTS (SELECT 1 FROM profile_sources ps JOIN source_records sr ON sr.id = ps.source_record_id
                  WHERE ps.profile_id = p.id AND sr.source = 'osm')
      AND NOT EXISTS (SELECT 1 FROM profile_sources ps JOIN source_records sr ON sr.id = ps.source_record_id
                      WHERE ps.profile_id = p.id AND sr.source <> 'osm');
  DELETE FROM source_records WHERE source = 'osm';
  DELETE FROM profiles WHERE id IN (SELECT id FROM osm_only);
  COMMIT;
  ```

  then `docker compose --profile tools run --rm pipeline python -m pipeline etl --source osm --mode full`
  (full: an incremental run would ask only for edits since the last run). Profiles that also
  come from another source are kept.
- **Busy servers.** Overpass servers are public and often overloaded: the connector
  tries each of `OVERPASS_URLS` in turn, and an answer cut short by a server error
  is never imported. Before a demo, import once so the data is already there.
- **Settings.** `OSM_MAX_PROFILES` caps a run (docker-compose passes it, and
  `FREELANCER_MAX_PROFILES`, to the worker and to `pnpm etl:*`; 0 means no cap).
  A capped run takes the businesses edited longest ago first, so its watermark
  never passes one it left out: the next incremental run brings the rest.

## The live source: ΓΕΜΗ (Greek business registry)

`connectors/gemi.py` imports active companies from the ΓΕΜΗ open data API
(Κεντρική Υπηρεσία ΓΕΜΗ, opendata.businessportal.gr), **newest first**: ΓΕΜΗ
numbers grow over time, so the most recently registered companies come first. A
company founded in the last three years is a `young_entrepreneur`, an older one an
`sme`. Run it with `pnpm etl:gemi`, or `POST /sync/gemi`.

- **Key.** The API needs a personal key: put `GEMI_API_KEY=...` in `.env` (never
  commit it; `.env.example` has the empty line). A missing or refused key fails
  the run at once (exit 65) instead of retrying.
- **Rate limit and speed.** 40 requests a minute: the connector pauses 1.6 s
  between pages and honours Retry-After on a 429. The sorted search is slow
  whatever its size, so pages hold the maximum of 200. `GEMI_MAX_COMPANIES` caps a
  run (default 2000: 27 minutes on 5 Dec 2026, two full runs at 26:58 and 26:46, but
  a 200-company page took 5 seconds on 6 Dec, so it varies with the API's load; 0 means
  no ceiling, which would take days for the ~1 million active companies; 200 takes a few
  minutes at most, use it for a demo). The worker allows an import 20 minutes, so a slow
  default 2000 run times out once and resumes from its page.
- **Wrong address.** The search answers "no results" with an empty 404. A 404 on
  the first page, or one with an HTML page (a typo in `GEMI_API_URL`), fails the
  run instead of looking like an empty registry.
- **Full runs only.** The API has no "changed since" filter; the content hash skips
  companies that did not change.
- **Privacy.** `persons` (partners and managers), the tax number (ΑΦΜ), phone, fax,
  email and street address are dropped before validating (`gemi-record.json`).
  A company's name can still hold a person's name, so **sole traders (ΑΤΟΜΙΚΗ) are
  skipped** (the registered name is the owner's own name; about half of new
  registrations), and **partnerships** (ΟΕ or Ο.Ε., ΕΕ, civil companies, co-ownerships),
  whose registered name must by law include a partner's name, are imported only
  under their distinctive title and skipped without one. Other companies (ΙΚΕ, ΑΕ...)
  may keep a founder's surname that is part of their public company name.
  Branches are skipped too.
- **Mapping.** The distinctive title (else the registered name) is the name; the
  stated objective is the description, cleaned: the registry often gives it as a list
  of activities led by their ΚΑΔ numbers ("47110000 - ..., 47520507 - ..."), so the
  numbers and repeats are dropped and the text is cut between items to at most 300
  characters (`describe()`); the prefecture gives the region; the main
  activity code (ΚΑΔ, a NACE code) gives the sector, in the other sources' names.
  Services are the main activity and the next four, plus the phrases needs use
  (ΚΑΔ 6920, accounting, offers "bookkeeping", "tax filing"...; see
  `etl/vocabulary.py`). The registry says nothing about needs.
- **Credit.** Data © Κεντρική Υπηρεσία ΓΕΜΗ, open data; each profile links to its
  public ΓΕΜΗ page.

A live run of 400 companies (2026-12-04) imported 172 (170 young businesses),
every one with a region; 226 sole traders and 2 branches were skipped.

## Limits of the live data

- **Young businesses = young companies.** ΓΕΜΗ's `young_entrepreneur` means a
  company founded in the last three years; the registry does not give the
  founder's age (and the persons list is never kept). Because a run takes the
  newest registrations, almost every ΓΕΜΗ profile is young; the established SMEs
  come mostly from OpenStreetMap.
- **Profiles never disappear.** Every live import is "insert or update": a
  Freelancer.com account that is deleted or a ΓΕΜΗ company that closes stays in the
  database until someone removes it (the erasure job handles requests to forget).
- **Caps.** By default Freelancer.com is capped at 1000 profiles and ΓΕΜΗ at 2000
  companies; OpenStreetMap is not capped. With these, an ML batch on all sources
  took about 4 minutes (7,816 profiles, 2026-12-04); the worker allows 30.
- **Freelancer.com permission.** Automated access is used with Freelancer's
  written permission (User Agreement §33); keep a copy where the team can show it.

## Add a source

Write `connectors/source_x.py` with a `pages(since)` that yields `Page`s and a
`map(raw)` that returns a `NormalizedRecord`, using the helpers in
`etl/clean.py`. Register it in `jobs/etl.py` and add it to `syncSources` in
`packages/shared/constants.json` so `POST /sync` accepts it. Loading,
resolution and `sync_runs` need no change.

## Tests

`tests/test_source_a.py` and `tests/test_source_b.py` check mapping and
cleaning, including every record of each mock source and that source B's private
fields are never kept. `tests/test_etl_db.py` runs the ETL against the database
inside a transaction that is rolled back. When the database is not reachable it
fails rather than skips; `SKIP_DB_TESTS=1` skips it on purpose.
