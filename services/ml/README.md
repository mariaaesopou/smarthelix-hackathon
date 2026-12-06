# services/ml (Role 2)

PySpark ML functions. Each is `DataFrame in -> DataFrame out`; Role 1's Spark runner
loads `profiles`, calls them and writes the ML tables.

| Function | Status | Output |
| --- | --- | --- |
| `to_profile_frame(df)` | done | the contract columns of `profiles`, NULLs -> empty |
| `preprocess(df)` | done | adds `tokens` |
| `build_features(df)` | done | adds `features` (L2-normalised TF-IDF) and returns the fitted model |
| `compute_similar(df)` | done | `similar_profiles`: `profile_id, similar_id, rank, score` (top 20 stored, API shows 10) |
| `compute_partners(df)` | done | `potential_partners`: `profile_id, partner_id, rank, score, reasons` (top 20) |
| `ground_truth` (CLI) | done | exact top 10 for the LSH benchmark (day 8) |
| `lsh_benchmark` (CLI) | done | exact vs LSH in Spark: `benchmarks/results/lsh.json` (days 8-9) |
| `lsh_charts` (CLI) | done | the benchmark charts in `docs/report/figures/` (day 9) |
| `compute_clusters(df)` | done | `cluster_assignments`: `profile_id, cluster_id, label`; `cluster_profiles(df)` also gives k, silhouettes and sizes |

`run_id` is added by the runner when it writes. Names and ground-truth labels are never features.

## Preprocessing

description + services + skills -> lowercase -> Greek accents stripped (ς -> σ) ->
split on non-letters -> tokens under 2 characters and digit-only tokens dropped ->
the profile's own name tokens dropped -> English (Spark) and Greek stopwords removed ->
Greek words stemmed. Built-in Spark functions only, no Python UDFs.

The stemmer cuts the longest inflectional ending (`GREEK_ENDINGS`) off Greek words of 5
letters or more, keeping at least 3: "ιστοσελίδα", "ιστοσελίδας", "ιστοσελίδων" all become
"ιστοσελιδ". Before it, TF-IDF saw them as different words. Endings only, no derivational
suffixes, so different words are not merged. Cluster labels still show real words: each stem
is shown in its most common spelling in the profiles.

## Features

`tokens` -> CountVectorizer (min_df=4) -> IDF -> Normalizer (L2). Every vector has
length 1, so the dot product of two vectors is their cosine similarity.

- CountVectorizer rather than HashingTF: the vocabulary maps each position back to its
  word (`vocabulary(model)`), which cluster labels and match reasons need.
- min_df=4: on the 2k seed every word in 1-3 profiles is a typo and every real word is
  in 6 or more (376 words kept). A word in every profile gets IDF 0.
- A vocabulary that comes out empty (too few profiles) raises a clear `ValueError`.

## Similar profiles

`compute_similar(profiles, k=20)` runs preprocess -> features -> top k. Cosine is the dot
product of the unit vectors, computed as a sparse join on shared words (exact, built-in
Spark only; pairs with no shared word are never generated). Ties are broken by
`similar_id`. The plan's top 10 is what the API shows; 20 are stored so the API can drop
merged or deleted profiles (docs/architecture.md, items 15 and 21).

Equal scores are ordered by same sector, then same region, then same type, then a fixed
hash of the pair (they only order ties, they are not features: a nearby but different
business never outranks a closer text). On the live sources many OpenStreetMap businesses
have a one-word text ("plumber") and matched each other at 100% in id order; now a
plumber sees plumbers nearby first, and equal ones are spread over the lists instead of
always the lowest ids. Short texts keep their list (`MIN_WORDS` = 1): at 3 words, 2,679 of
7,501 live profiles lost theirs, and other plumbers are the right answer for a plumber.

Hand check on the 2k seed (`python -m smarthelix_ml`): 5 profiles from 5 sectors all get
neighbours from their own field; about 4 s for all 2,004 profiles. Known limit: TF-IDF
matches identical words only, so Greek-only and English-only profiles almost never match
each other; bilingual profiles are the bridge (multilingual embeddings are CUT-2).

## Potential partners

`compute_partners(profiles, k=20)`: who offers what a profile needs. Whole phrases are the
terms ("website maintenance" is one term), normalised like the tokens, and only phrases
offered by at least 4 profiles count (on the 2k seed typo phrases are offered by at most 3,
real ones by 10 or more).

```
idf(p) = log((n + 1) / (df(p) + 1))            df = profiles offering p
w_A(p) = idf(p) / ||idf over A's needs||       w_B(p) = idf(p) / ||idf over B's offers||
base   = sum over p in needs(A) and offers(B) of w_A(p) * w_B(p)       (cosine, 0..1)
raw    = base + 0.05 * [same region] + 0.05 * [different profile type]
score  = raw / 1.10                                                    (0..1)
```

Dividing by the largest possible raw value (1 + both boosts) keeps partner scores in 0..1,
like similar-profile scores, so the UI can show them as percentages; the ranking is the same
as ranking by `raw`. Profiles with no needs (198 on the seed) or only typo'd needs (19) get
no partners, so the UI needs an empty state for the panel.

B is a candidate only if it covers at least one of A's needs; `reasons` is the JSON text
`{"matched_needs": [...]}` with those needs in A's own wording (the runner writes it to the
jsonb column). Chosen by measurement on the unsynced seed (2,004 profiles), when the formula
was tuned, labels used for inspection only. The evaluation below repeats the SQL rule as a
baseline on the synced 2,050 profiles, so those are the numbers to quote. Share
of top-10 partners from an archetype A really needs is 95.8% for cosine, 93.9% for the SQL
rule in `db/seeds/003_dev_partners.sql`, 92.7% for idf-weighted coverage. Cosine favours
focused providers (5.8 offers on average) over padded lists (8.5). The 0.05 boosts raise
same-region partners in the top 10 from 14% to 34% and different-type from 62% to 84%,
at 94.4%. Known limit: a need with a typo never matches (19 of 1,806 profiles get no
partner for that reason).

Changes for the live sources (2026-12-05):

- **Both languages.** A Greek wording is replaced by its English pair (`phrases.PAIRS`, the
  26 service phrases the ETL also translates), so "τήρηση βιβλίων" meets "bookkeeping".
  Greek words in phrases are stemmed like the tokens, so "κατασκευή ιστοσελίδας" meets
  "κατασκευή ιστοσελίδων". On the seed this lifts the needed-field share from 94.5% to 96.2%
  (at the old region boost); part of that is circular, since the pairs are also the seed
  generator's own pairs.
- **Inferred needs.** The live sources state no needs, so their profiles had no partners.
  A profile without stated needs now gets a few guessed ones: a young entrepreneur needs
  bookkeeping, tax filing and legal support (not company registration: the ΓΕΜΗ ones are
  registered companies); a business with no website needs a website; a retail, food or
  crafts business needs an online store; a tourism business needs social media management.
  A need it offers itself is skipped. The rules behind a match go in
  `reasons.inferred_from` (`{"matched_needs": ["website development"], "inferred_from":
  ["no website listed"]}`), left out for stated needs; the app shows such a match as
  "Suggested" with the rule.
  Guessed matches score ×0.8, or ×0.5 for "no website" (OSM and ΓΕΜΗ often leave the field
  empty, so it fired for 4,124 businesses), and any stated need replaces all guesses.
- **No crowding.** With one guess shared by thousands of profiles, the same few providers
  filled every list (on the live data: one partner in 2,629 lists, the top 10 partners in
  31% of all slots). Now a partner fills at most 100 guessed lists, and equal scores are
  ordered by a fixed hash of the pair instead of the lowest id.
- **Region boost 0.10** (was 0.05): same-region partners in the top 10 go from 41% to 59%
  for 0.3 points of needed-field share (table in `partners.py`).

## Rating real matches

The seed labels exist only for synthetic data. For the live sources, people have to judge:
`python -m smarthelix_ml.rate_live sample` writes 20 similar profiles, 20 partners (half
through inferred needs) and 20 cluster labels from what the app shows now to
`data/report/ml-rating-live.csv` (git-ignored: real names). Fill in `rating` (2 good,
1 partly, 0 bad), then `python -m smarthelix_ml.rate_live summary` gives the share rated good
per kind. Rate again after a change, on a new sheet, to see whether it helped.

## Clusters

`cluster_profiles(profiles)` → `ClusterResult` (`assignments`, `k`, `silhouette`,
`silhouette_by_k`, `labels`, `sizes`, `metrics()` for `ml_runs.metrics`);
`compute_clusters(profiles)` returns just the assignments.

- Features: the TF-IDF tokens plus the sector as a token repeated 3 times (the brief asks for
  "sector, content and skills"). With text alone, TF-IDF splits some fields into a Greek and
  an English cluster; the sector is an English code in both, so it bridges them.
- KMeans with cosine distance, k from 4 to 20, 10 random starts per k; the best cosine
  silhouette picks the start and then k. With 5 starts, the result depended on the seed.
  The range was 4 to 12 until the live sources arrived: their silhouette was still rising
  at 12, and the cap squeezed Freelancer developers, writers and marketers into one
  "software · development · writing" cluster. Up to 20 they get a cluster each; beyond
  that, the extra clusters mostly split one field into a Greek and an English half. The
  seed is unaffected: no k above 12 scores higher, so it keeps k=10.
- Cluster ids are renumbered by size (0 = largest). Labels are the 3 most distinctive words
  of each cluster (centroid minus the other centroids), in their usual spelling with
  accents; a sector token shows as the sector name. Names are never used.
- A profile with no words gets no cluster (the API shows `cluster: null`).

On the 2k seed (the tuning run, on the same labels the weight was chosen by; the evaluation
below checks it on fresh data):

| Sector weight | k picked | NMI | purity | single-language clusters |
|---|---|---|---|---|
| ×1 | 12 | 0.928 | 96.2% | 5 |
| ×2 | 11 | 0.980 | 99.8% | 2 |
| **×3 (used)** | **10** | **0.999** | **100%** | **0** |
| ×4 | 12 | 0.928 | 94.5% | 0 |

Result: k=10, silhouette 0.228 (k=11 scores 0.227), clusters of about 200 such as
"finance · consulting · funding" and "tourism · hospitality · τουριστικές"; about 60 s.
The near-perfect match is partly the synthetic data, whose sectors follow the fields
closely; real industry fields are messier, and the best weight is sensitive (×2 and ×4
already differ).

## Examples for the report

`python -m smarthelix_ml.examples` (from `src/`, stack up, seeds loaded) writes
`docs/report/ml-examples.md`: a summary of the three features and good and bad examples of
similar profiles, partners and clusters. Every example is picked by a fixed rule written in
the document, never by hand. Good and bad are judged against the seed's true fields
(`benchmarks/ground_truth/seed_profiles.csv`), used for evaluation only; profiles without a
label are never judged. With real data, `--truth none` picks examples by score instead, writes
to `data/report/ml-examples.md` (git-ignored) and shows every profile as a short internal id,
never its name (architecture rule 29), so real names do not reach git.

Regenerate it on a synced database, so it matches what the app shows (after both full syncs,
cross-source dedup leaves fewer live profiles than the seed loads). The examples are
recomputed, not read from `ml_current`, so after a data change they can differ from the API
until the next ML job.
The labels match only a database seeded from the same `002_profiles.sql`; the document says
how many profiles matched.

On the seed, most "bad" matches are profiles whose own skills and services describe another
field (the generator mixes in other fields' terms, like padded real listings): the models
follow the text, not the business's name. The document prints that text under each bad
example.

## Evaluation: baselines, noisy text, fresh data (rule 19)

`python -m smarthelix_ml.evaluate` (from `src/`, same database as the examples) writes
`docs/report/ml-evaluation.md`, measured the same way as the examples. It takes about
20 minutes.

**What it can show.** The profiles, their true fields and `NEED_LINKS` (which field needs
which) all come from the seed generator. So every score measures how well a model recovers
what the generator planted, not match quality on real listings, and the settings were tuned
on the same seed.

- **Baselines.** Each feature against random picks and against "same sector code" picks
  (10 per profile, or one cluster per code), with a fixed random seed. Partners also face
  the hand-made needs rule of `db/seeds/003_dev_partners.sql`, the strongest simple opponent.
- **Noisy text.** The features run again after typos (two neighbouring letters swapped) are
  added to 10% and 30% of the words in the description, skills, services and needs.
- **Random starts.** The clusters again with 4 other sets of 10 KMeans starts, to show how
  much the result depends on them.
- **Fresh data.** The generator run in memory with seeds 1, 2 and 3 (never used for tuning),
  and the three features scored with every setting unchanged.
- **Human-rated sample, once rated.** 30 random matches in `docs/report/ml-rating-sample.csv`,
  without the true fields, so raters stay blind. Raters fill in `rating` (2 good, 1 partly,
  0 bad), one sheet each as `ml-rating-sample-<name>.csv`. The section appears in the
  document only once at least one rating is filled in. The sheet is written only when it is
  missing, so ratings are never overwritten.

**Reproducible.** The header prints the number of live profiles and a fingerprint of their
ids. The same profiles give the same document: the clusters no longer depend on the row
order or the number of CPU cores (see `clusters.py`), and the TF-IDF vocabulary is sorted
alphabetically, so words with equal counts, and cluster labels that tie, never change places
between runs (see `features.py`). A database with another sync state has
another fingerprint, and its numbers differ.

Results on the synced seed (2,050 profiles, fingerprint `5f636e22aa26`):

| | Random | Same sector | Needs rule (SQL) | Ours | Fresh seeds 1–3 |
|---|---|---|---|---|---|
| Similar: top 10 from the same field | 9.7% | 85.4% | – | 97.5% | 97.0–97.5% |
| Partners: top 10 from a needed field | 26.3% | 6.1% | 90.9% | 95.9% | 94.7–95.3% |
| Clusters: NMI | 0.009 | 0.774 | – | 0.997 | 0.997–1.000 |

Partners are judged on profiles that state needs; the 90 that state none get inferred needs,
and 75.0% of their top-10 partners are from a needed field (a loose check: the rules were not
written from `NEED_LINKS`). Four of 5 sets of random starts give k=10 and NMI 0.997–0.999;
the fifth picks k=11 (silhouette 0.229 against 0.231) and gives 0.984, a reminder that
KMeans can tip on small differences. At 10% and 30% typos, similar profiles fall to 96.9%
and 95.3% and partners to 94.3% and 92.3%. Profiles with a partner fall from 1,832 to 1,669
and 1,493, because a misspelt need matches no offer.

## LSH benchmark: ground truth (day 8)

```bash
python benchmarks/generate/generate_benchmark_vectors.py --queries 1000   # from the repo root; needs pyarrow
cd services/ml/src && python -m smarthelix_ml.ground_truth
```

Exact top 10 (Euclidean, float64, ties by id) of 1,000 held-out queries over the 1M vectors,
by brute force in numpy: the answer key is computed independently of the systems being
measured. `--check-spark 5` (default) recomputes 5 queries in Spark from the Parquet file and
stops if any differs. Writes `data/benchmark/ground_truth.parquet` (git-ignored) and the
summary `benchmarks/results/ground_truth.json` (committed). Its `*_content_sha256` hash the
decoded ids and vectors, not the Parquet files: a file records the pyarrow version that wrote
it, so the same data has a different file hash on another version (checked: pyarrow 20 and 26
give different files and the same content hash). The JSON also records numpy and pyarrow versions.

1,000 queries, not 200: the benchmark needs separate calibration queries (for the LSH distance
threshold) and evaluation queries (architecture rule 26). Asking the generator for more
queries does not change `vectors.parquet` (checked byte for byte).

On the seed-2026 data: 27.5 s for the exact top 10; Spark agrees on 5 of 5 queries; no ties
at rank 10/11 (smallest gap 2.7e-6); median distance 0.639 to the 1st and 0.670 to the 10th
neighbour, so neighbours are packed tightly and LSH will lose recall near rank 10. A plain
Spark cross join takes about 6.5 s per query (one query at a time, full sort); batched with a
threshold it takes 1.76 s (next section).

`pyarrow` is pinned below 21: newer versions need numpy 2, which PySpark 3.5 cannot use.

## LSH benchmark: exact vs LSH in Spark (days 8-9)

```bash
cd services/ml/src && python -m smarthelix_ml.lsh_benchmark     # needs the ground truth above
```

Architecture rules 25-27. All vectors are read from Parquet, cached and warmed up first.

- **Queries.** A seeded shuffle of the 1,000 queries gives 200 calibration queries and a
  separate batch of 200 evaluation queries.
- **Two exact baselines, both in Spark (rule 26).** The comparison depends on the baseline,
  so both are reported:
  - *Tuned:* a batched exact join. Each partition multiplies its vectors by the 200 broadcast
    queries (one numpy matrix product) and keeps its local top 10.
  - *Naive:* a plain SQL cross join with the distance as a SQL expression (`zip_with` +
    `aggregate`), filtered by the same threshold as the LSH join. It is an exact similarity
    join that differs from LSH only in checking every pair.
- **LSH (rule 26).** `approxSimilarityJoin(queries, vectors, threshold)` with
  `BucketedRandomProjectionLSH`.
- **Same top-k step.** All three go through the same `row_number()` (by distance, then id).
- **Timing.** The batch time divided by 200, the median of 5 timed runs after 1 warm-up. The
  build (hashing and caching 1M vectors) is timed separately. While LSH is timed only the
  hashed copy of the vectors is cached; `cache_mb` records memory and disk use.
- **The naive baseline is a deliberate exception to rule 26:** 3 runs instead of 5, with no
  warm-up. Each run takes about 6 minutes and the runs differ by under 1%, and the vectors
  are already cached.
- **Grid.** `bucketLength` 0.02, 0.05 and 0.1 with 1, 2 and 4 tables, and 8 tables only for
  0.02. At 0.05 and 0.1, 4 tables were already 3–4× slower than the tuned exact join, and 8
  tables would double the candidate pairs again. `--bucket-lengths` and `--hash-tables` run
  any other grid.
- **Threshold.** The 99th percentile of the calibration queries' distance to their 10th
  neighbour (0.912). Its own loss is reported separately: 99.15% of the evaluation queries'
  true neighbours lie within it, so no setting can exceed Recall@10 = 0.9915. The naive
  exact join, limited by the same threshold, reaches exactly that.
- **Recall@1, @5 and @10.** The distances around rank 10 are nearly equal, so @10 alone could
  hide misses at the top.
- **Secondary (rule 27).** p50/p95 of 20 single `approxNearestNeighbors` calls. Each call is
  a Spark job that scans all rows, so these times include job overhead.
- **Resumable.** Settings can be measured in separate runs (`--bucket-lengths`,
  `--hash-tables`, `--skip-exact`, `--sql-runs`, `--no-lsh`). They merge into
  `benchmarks/results/lsh.json` only if the data hashes, split and threshold match. Each
  entry records how it was measured under `run` (date, runs, warm-up, what was cached,
  driver memory, versions). `--recall-only` adds the recall columns to timed entries
  without re-timing them, and stops if it does not reproduce their Recall@10.

Results on the seed-2026 data, every entry measured with this code in one session
(1 Dec 2026; 12 cores, local Spark, 4 GB driver, 0 MB spilled to disk in every LSH setting):

| Setting (`bucketLength` × `numHashTables`) | Per query (batch of 200) | Batch runs, min–max | Recall@1 / @5 / @10 | Single call p50 / p95 | Build |
|---|---|---|---|---|---|
| **Exact, naive (plain SQL)** | **1,761 ms** | 350–366 s | 0.995 / 0.993 / 0.992 | | |
| **Exact, tuned (numpy)** | **79 ms** | 15.7–16.0 s | 1.000 / 1.000 / 1.000 | | |
| 0.02 × 1 | 33 ms | 6.1–8.4 s | 0.145 / 0.147 / 0.147 | 149 / 201 ms | 4.6 s |
| 0.02 × 2 | 97 ms | 14–24 s | 0.250 / 0.271 / 0.263 | 208 / 240 ms | 4.1 s |
| 0.02 × 4 | 229 ms | 42–48 s | 0.450 / 0.440 / 0.439 | 257 / 310 ms | 5.0 s |
| 0.02 × 8 | 352 ms | 67–79 s | 0.675 / 0.669 / 0.673 | 395 / 421 ms | 4.8 s |
| 0.05 × 1 | 152 ms | 22–33 s | 0.370 / 0.364 / 0.357 | 169 / 197 ms | 4.3 s |
| 0.05 × 2 | 249 ms | 36–54 s | 0.585 / 0.572 / 0.558 | 208 / 249 ms | 4.3 s |
| 0.05 × 4 | 340 ms | 47–85 s | 0.815 / 0.802 / 0.787 | 283 / 311 ms | 4.6 s |
| 0.1 × 1 | 200 ms | 36–48 s | 0.585 / 0.579 / 0.564 | 196 / 240 ms | 4.5 s |
| 0.1 × 2 | 239 ms | 47–53 s | 0.800 / 0.797 / 0.782 | 215 / 254 ms | 4.4 s |
| 0.1 × 4 | 363 ms | 70–91 s | 0.920 / 0.945 / 0.944 | 297 / 325 ms | 4.7 s |

**LSH wins against a naive exact join and loses against a tuned one.**

- *Against the naive plain-SQL join (1.76 s per query):* every setting is faster, from 4.9×
  (0.1 × 4, recall 0.94) to 53× (0.02 × 1, recall 0.15).
- *Against the tuned exact join (79 ms per query):* only 0.02 × 1 is faster (33 ms, at recall
  0.15). The next cheapest, 0.02 × 2, already takes 97 ms for recall 0.26. Reaching 0.94
  takes 4.6× the exact time.
- *Recall@1 ≈ @5 ≈ @10 in every row:* LSH misses the nearest neighbour as often as the 10th.
  The loss comes from the hashing, not from the near-ties at rank 10.

Why LSH in Spark does not beat the tuned exact join:

- **Spark's hashing.** `BucketedRandomProjectionLSH` has one random projection per hash table
  and ORs the tables. It cannot AND several projections inside a table, the usual way to keep
  buckets small. So every extra table or wider bucket adds candidate pairs, and checking them
  costs more than the exact matrix product. A bucket is `floor(projection / bucketLength)`,
  so even a very wide one splits the data at 0.
- **The data.** Neighbourhoods are flat: the median distance is 0.639 to the 1st neighbour
  and 0.670 to the 10th. On a random projection, true neighbours are spread almost as widely
  as everything else.

Spark's suggested `bucketLength` for normalised data is about n^(−1/dim) ≈ 0.9. That would
make nearly every vector a candidate.

Caveats:

- The tuned baseline is mostly numpy's BLAS. The naive one is the cost of the same exact
  answer in Spark's own SQL functions.
- On a cluster, LSH's candidate pairs spread across machines just as exact search's do, so
  the ratios are what carry over, not the milliseconds.
- Times depend on the session. An earlier session (other programs open, both copies of the
  vectors cached) measured the tuned exact join at 133 ms and the LSH settings at 0.53× to
  1.37× the times above, with the same recall. That is why every number in the table comes
  from one session. Within a session the batch runs still vary (min–max column), most where
  there are many candidate pairs; the medians are used, and `lsh.json` keeps every run.
  Individual ratios moved between the sessions (0.02 × 4 was level with the tuned exact join
  then, and is 2.9× slower now), but the conclusion held in both: LSH beats the tuned exact
  join only at low recall (≤ 0.44 then, 0.15 now).
- Possible next step, not in the plan: partition the vectors by KMeans cluster and search
  only the nearest few clusters. The data is clustered, so this is likely to beat random
  projections.

## LSH benchmark: charts (day 9)

```bash
cd services/ml && pip install -e ".[charts]"          # matplotlib, only needed here
cd src && python -m smarthelix_ml.lsh_charts           # reads benchmarks/results/lsh.json
```

Writes PNG (for the report and slides) and SVG to `docs/report/figures/`. The same
`lsh.json` gives byte-identical files.

**Recall against time per query** (the plan's day-9 chart; both exact searches as
baselines). Each line is one `bucketLength` and ×n is `numHashTables`. Points left of the
tuned-exact line are faster than exact search. Only 0.02 × 1 is, at recall 0.15.

![Recall@10 against time per query](../../docs/report/figures/lsh-recall-vs-time.png)

**Recall and time against `numHashTables` and `bucketLength`** (architecture rule 27). These
are two panels, not one chart with two y-axes. Each `bucketLength` is shifted slightly
sideways so that close points (0.05 and 0.1 at 2 and 4 tables) do not hide each other. More
tables or wider buckets raise recall and time together. No setting gets near the ceiling in less time than the tuned exact join.

![Recall@10 and time per query against numHashTables](../../docs/report/figures/lsh-grid.png)

Chart choices:

- Log time axes, because the times run from 33 ms to 1.76 s.
- Three colours, checked for colour-blind separation.
- Each `bucketLength` also has its own marker shape and a label, so colour is never the only
  cue.
- The ×n labels are placed automatically where no line or marker is, and never nearer to
  another point than to their own.
- The subtitle gives the data size: 1,001,000 generated vectors, of which 1,000,000 are
  searched and 1,000 are held-out queries.
- Light background only: the figures are for a printed report.
- The table in the previous section holds the same numbers.

`matplotlib` is an optional extra (`charts`): the worker image and CI do not install it,
and the test that renders the charts is skipped there.

## Run

Python 3.11 and Java 17. From the repo root, with the stack up and seeds loaded:

```bash
pnpm db:seed                          # 4 dev + 2,000 generated profiles
cd services/ml
python -m pytest                      # unit tests, no database needed
cd src && python -m smarthelix_ml     # load profiles over JDBC, print token and feature stats
```

Database: `ML_DATABASE_URL` (postgres://...), default is the local compose database.
On Windows, Git Bash rewrites `/seeds/...`: prefix `pnpm db:seed` with `MSYS_NO_PATHCONV=1`.
PySpark 3.5 needs numpy < 2, and `vector_to_array` imports pandas, which must then be < 3 (both pinned in pyproject.toml).
Windows without `winutils.exe`: reading and computing work (the JDBC jar goes on the
driver classpath); writing Parquet for the benchmark will need winutils or Docker.
