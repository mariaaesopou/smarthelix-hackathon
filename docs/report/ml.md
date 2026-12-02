# Machine learning

This section covers three things:

- the three ML features: similar profiles, potential partners and clusters
- how each one is scored
- the results, including a benchmark of exact against approximate (LSH) search on one
  million vectors

The code is in `services/ml`. Each feature is a plain PySpark function, DataFrame in and
DataFrame out, which the Spark runner calls (see the pipeline section). The runner writes
each result under a new run and switches to it only once all its rows are written, so the
API always reads a complete run.

## 1. The ML pipeline

**Preprocessing.**

1. The description, services and skills are joined into one text and lowercased.
2. Greek accents are removed (final ς becomes σ), so "Ιστοσελίδες" and "ιστοσελιδες" are the
   same word.
3. The text is split into words. Words shorter than 2 letters and pure numbers are dropped.
4. The profile's own name is removed, so two businesses never match just because both are
   called "Aegean".
5. English stopwords (Spark's list) and Greek stopwords (our own list) are removed.

All of this uses built-in Spark functions, no Python UDFs.

**Features.** Words → CountVectorizer → IDF → L2 normaliser.

- **TF-IDF** makes rare words count for more: "ceramics" says more about a profile than
  "services".
- **The L2 normaliser** gives every vector length 1, so the dot product of two profiles is
  their cosine similarity, from 0 to 1.
- **Why CountVectorizer and not HashingTF.** Its vocabulary maps each position back to a
  word, which the cluster labels need.
- **A word must appear in at least 4 profiles.** On the seed data, every word found in only
  1 to 3 profiles was a typo, and every real word was in 6 or more.

Names and the seed's true fields are never features. The fields are used only to evaluate.

## 2. Scoring logic

**Similar profiles.** The score is the cosine similarity of the two TF-IDF vectors.

- It is computed exactly, as a sparse join on shared words, so pairs with no word in common
  are never generated.
- The top 20 per profile are stored and the API shows 10. That leaves room to drop merged or
  deleted profiles.
- Ties go to the lower id, so every run gives the same result.
- The 2,004 seed profiles take about 4 s.

**Potential partners.** A partner offers what a profile needs. The terms are whole phrases
("website maintenance" is one term), normalised like the words above. A phrase counts only
if at least 4 profiles offer it, which filters out typos. For a profile A and a candidate B:

```
idf(p) = log((n + 1) / (df(p) + 1))          df(p) = number of profiles offering p
w_A(p) = idf(p) / ‖idf of A's needs‖         w_B(p) = idf(p) / ‖idf of B's offers‖
base   = Σ over p in needs(A) ∩ offers(B) of w_A(p) · w_B(p)       (cosine, 0 to 1)
score  = (base + 0.05 · [same region] + 0.05 · [different profile type]) / 1.10
```

- **Rare needs weigh more,** and dividing by the size of B's offer list favours focused
  providers over long, padded lists.
- **The two small boosts** prefer a nearby partner and a different kind of business, such as
  a freelancer for an SME. They reorder close candidates but never outweigh covering a need.
- **Dividing by 1.10,** the largest possible value, keeps the score between 0 and 1 without
  changing the ranking.
- **Every match carries `reasons`:** the matched needs in A's own words, which the UI shows
  as "why this partner".
- **One direction only.** A partner is ranked by how well it covers A's needs, not by whether
  A also covers B's. Whether A helps B shows up in B's own partner list.

The formula was chosen by measurement on the seed data. We counted the share of top-10
partners that come from a field the profile really needs:

| Formula | Share from a needed field |
|---|---|
| Cosine (above, without the boosts) | 95.8% |
| Simple SQL rule: the share of A's needs that B covers | 93.9% |
| IDF-weighted coverage | 92.7% |
| Cosine with the boosts | 94.4% |

The boosts cost little accuracy and changed the mix a lot: same-region partners in the top
10 rose from 14% to 34%, and different-type partners from 62% to 84%.

**Clusters.**

- **Features.** The same TF-IDF words, plus the profile's sector code added as a word 3
  times. The brief asks for clusters by "sector, content and skills". The sector code also
  bridges languages: with text alone, some fields split into a Greek and an English
  cluster.
- **The sector weight** was chosen on the seed's true fields: ×3 matched them best (NMI
  0.999), and ×1, ×2 and ×4 gave 0.93, 0.98 and 0.93. Section 3 checks the choice on freshly
  generated data.
- **Choosing k.** KMeans with cosine distance runs for k = 4 to 12, with 10 random starts
  each. The best silhouette score picks the start and then k.
- **Labels.** Each cluster is named after its 3 most distinctive words: those where its
  centre is furthest above the other centres.

## 3. Results

### Quality of the three features

The numbers below were measured on the database after both syncs (2,050 profiles), against
the seed's true fields, which the models never see. `docs/report/ml-examples.md` lists good
and bad examples, each picked by a fixed rule rather than by hand.

**What these scores can show.** The profiles, their true fields and the rule for which field
needs which all come from our seed generator. So each score measures how well a model
recovers what the generator planted, not how good the matches would be on real listings:

- similar profiles and clusters are judged by the generator's fields;
- partners are judged by the same rule that wrote each profile's needs.

The settings were also tuned on this seed. A fresh data set (below) checks the tuning. Only
people judging real matches could check the rest.

Each feature is compared with two baselines (`docs/report/ml-evaluation.md`):

- **Random:** 10 random profiles, or random clusters.
- **Same sector:** 10 random profiles with the same sector code, or one cluster per code.

| Feature | Measure | Random | Same sector | Ours |
|---|---|---|---|---|
| Similar profiles | top-10 neighbours from the same field | 9.7% | 85.4% | 97.5% |
| Potential partners | top-10 partners from a field the profile needs | 26.3% | 6.1% | 94.5% |
| Clusters | NMI against the true fields | 0.008 | 0.774 | 0.997–0.999 |

- **Similar profiles.** The sector code alone is a strong baseline. The text adds 12 points,
  because several fields share a code (food and crafts both use "retail") and 9% of
  profiles have none.
- **Potential partners.** A business rarely needs its own sector, so the sector baseline
  falls below random. That is why partners are matched by needs against offers rather than
  by similarity. 1,832 of the 1,852 profiles with needs get a partner.
- **Clusters.** Silhouette picks k = 10 (score 0.230). KMeans starts from random centres, so
  we ran it with 5 different sets of 10 starts. Four give NMI 0.999, with 1 of the 2,046
  labelled profiles in a cluster whose main field is not its own. One gives NMI 0.997
  (purity 99.9%). The ten clusters match the ten fields, with labels such as "finance ·
  consulting · funding" and "tourism · hospitality · τουριστικές".
- **Same profiles, same numbers.** The clusters do not depend on the order in which the
  database returns rows or on the number of CPU cores. The evaluation prints a fingerprint
  of the profile ids, so a rerun shows whether it used the same profiles.

Most "bad" matches come from profiles whose own text describes another field. For example, a
guesthouse that lists "app prototypes" and "farm data platform" as its services gets
agritech neighbours. The models follow what a profile says, not its name.

**Noisy text.** We swapped two neighbouring letters (as in "soical") in a share of the words
of every description, skill, service and need, and ran the three features again:

| Typos added | Similar profiles | Potential partners | Profiles with a partner | Clusters: k / NMI |
|---|---|---|---|---|
| none | 97.5% | 94.5% | 1,832 | 10 / 0.999 |
| 10% of words | 96.9% | 92.5% | 1,668 | 10 / 0.997 |
| 30% of words | 95.2% | 91.9% | 1,489 | 11 / 0.964 |

The rankings hardly change, because a misspelt word is too rare to become a feature and the
other words still match. Coverage is what suffers: a need with a typo matches no offer, so
at 10% typos 164 more profiles get no partner at all.

**Fresh data, settings unchanged.** We ran the seed generator again with three seeds never
used for tuning (2,000 profiles each) and scored the three features with every setting as it
was:

| Data set | Similar profiles | Potential partners | Clusters: k / NMI |
|---|---|---|---|
| Dev seed (tuned on) | 97.5% | 94.5% | 10 / 0.999 |
| Fresh seeds 1, 2, 3 | 97.0–97.4% | 93.0–93.9% | 10–11 / 0.985–0.997 |

The scores drop by about one point, so the settings were not fitted to one random draw. On
one fresh seed, silhouette picks k = 11 and one field splits in two.

**Limits.**

- **Exact words only.** TF-IDF matches identical words, so Greek-only and English-only
  profiles rarely match. Multilingual embeddings would fix this.
- **Typos in needs.** A misspelt need such as "soical media management" matches nothing.
  Fuzzy matching of needs would recover them.
- **Graded by the generator.** All three scores use labels from the generator that made the
  data, and its fields are far apart. Real listings are messier, so expect lower scores on
  them.

### Exact search against LSH on one million vectors

**Setup.** Role 1's generator made 1,001,000 clustered vectors with 128 dimensions:
1,000,000 to search and 1,000 held-out queries.

- **Ground truth.** The exact top 10 for each query, computed by brute force in numpy.
- **Queries.** 200 queries set the LSH distance threshold, and a separate 200 are timed.
- **Methods,** all in Spark:
  - `BucketedRandomProjectionLSH` with `approxSimilarityJoin`.
  - A tuned exact search: a numpy matrix product in each partition.
  - A naive exact search: plain Spark SQL over every pair.
- **Timing.** Time per query is the batch time divided by 200, the median of 5 runs with
  the data cached.
- **Recall ceiling.** The threshold keeps 99.15% of the true neighbours, which caps
  Recall@10 at 0.9915.

![Recall@10 against time per query](figures/lsh-recall-vs-time.png)

*Figure 1. Recall@10 against time per query. ×n is the number of hash tables. The dashed
lines are the two exact searches.*

![Recall@10 and time per query against the number of hash tables](figures/lsh-grid.png)

*Figure 2. More hash tables or wider buckets raise recall and time together.*

| Method (bucketLength × tables) | Time per query | Recall@10 |
|---|---|---|
| Exact, naive (plain SQL) | 1,761 ms | 0.992 |
| Exact, tuned (numpy) | 79 ms | 1.000 |
| LSH 0.02 × 1 / 2 / 4 / 8 | 33 / 97 / 229 / 352 ms | 0.15 / 0.26 / 0.44 / 0.67 |
| LSH 0.05 × 1 / 2 / 4 | 152 / 249 / 340 ms | 0.36 / 0.56 / 0.79 |
| LSH 0.1 × 1 / 2 / 4 | 200 / 239 / 363 ms | 0.56 / 0.78 / 0.94 |

*Table: the numbers behind the figures. 12 cores, local Spark, one session. Building the
index took 4–5 s.*

**LSH beats the naive exact search and loses to the tuned one.**

- **Against the naive search,** every LSH setting is faster: 4.9× at recall 0.94, up to 53×
  at recall 0.15.
- **Against the tuned search,** only the cheapest setting is faster, at recall 0.15.
  Reaching recall 0.94 takes 4.6 times as long.
- **Recall@1 ≈ Recall@10 in every setting.** LSH misses the nearest neighbour as often as
  the tenth, so the loss comes from the hashing itself.

There are two reasons:

1. **One projection per table.** Spark's LSH has one random projection per hash table and
   combines tables with OR. So every extra table or wider bucket adds candidates, and
   checking them costs more than numpy's matrix product over everything.
2. **Flat neighbourhoods.** The median distance is 0.639 to a query's nearest neighbour and
   0.670 to its tenth, so true neighbours barely stand out.

Absolute times vary with the machine and session. An earlier session gave LSH 0.5–1.4× these
times, and the conclusion held. Because the data is clustered, searching only the KMeans
clusters nearest to each query is a natural next step.

All numbers, with each run's settings, are in `benchmarks/results/lsh.json`.
