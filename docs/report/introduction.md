# Purpose and scope

## 1. The problem

Greek SMEs, young entrepreneurs and freelancers are listed in many places: business
registries, map data, freelance marketplaces, sector platforms. Each lists them in its own
shape, none says who works with whom, and the same business often appears in several. A
company looking for a bookkeeper, a web developer or a partner in its region has to search
each source on its own.

SmartHelix (Hackathon Project 2) brings these profiles into one searchable directory and adds
three things no single source gives:

- **Similar profiles:** businesses that do the same kind of work.
- **Potential partners:** who offers what a profile needs.
- **Clusters:** groups of profiles by sector, content and skills.

## 2. What we built

| Part | What it does | Section |
|---|---|---|
| Data pipeline | Imports five sources (two mock platforms, Freelancer.com, OpenStreetMap, the ΓΕΜΗ registry), cleans them, and merges a business seen in more than one | Data sources, the Spark runner and deduplication |
| Back-end | PostgreSQL database, REST API with search, filters and partial sync, API documentation, CI | Back-end, database and API |
| Machine learning | TF-IDF similarity, needs-based partner matching, KMeans clusters, and the exact-against-LSH benchmark on one million vectors | Machine learning |
| Web app | Search, profile page with recommendations, overview of the directory, on desktop and phone | The web app |

The whole project runs from a fresh clone with Docker only (`make up`, then `make demo`), and
CI runs every test on every pull request. A fresh `make demo` on 6 December, without a ΓΕΜΗ
key, loaded 7,218 profiles: 4,232 from OpenStreetMap, 937 from Freelancer.com and 2,084 from
the two mock platforms, less 35 duplicates merged across sources. A ΓΕΜΗ key adds up to 200
companies. The live sources change from day to day, so other runs differ by a few dozen.

## 3. Scope

**In scope.** Full and incremental imports through the API and a background worker;
deduplication across sources by name and region; search in Greek and English, with or without
accents; the three ML features, refreshed by Spark after each import; an evaluation of each
feature; privacy by design (personal fields are dropped before validation, and an erasure
blocklist keeps a removed record from coming back).

**Cut or left open,** in the order agreed at the start (`docs/architecture.md`):

- **Review of near-duplicates.** Only exact name and region matches merge; the table for
  review candidates exists, but nothing fills it.
- **Embeddings.** TF-IDF matches identical words only, so Greek-only and English-only profiles
  rarely match. Multilingual embeddings would fix this.
- **Automated erasure.** The blocklist works; the full procedure is a manual checklist.
- **Soft delete.** A record that disappears from a source stays in the directory.
- **Accounts and editing.** The directory is read-only: nobody signs in, and profiles are
  edited only at their source.

**What the numbers mean.** The mock platforms, their true fields and the needs rule come from
our own generator, and the ML settings were tuned on it. Scores on that data show that the
models recover what the generator planted, not how good the matches are on real listings.
Each section states this where it reports a number.
