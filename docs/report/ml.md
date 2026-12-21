# Machine learning

Three features run as plain PySpark functions (DataFrame in, DataFrame out) in `services/ml`:
similar profiles, potential partners and clusters. The Big Challenge compares exact and
approximate (LSH) search on one million vectors.

## 1. The ML pipeline

**Preprocessing,** with built-in Spark functions only (no Python UDFs): the description,
services and skills are joined and lowercased; Greek accents are removed (final ς becomes σ),
so "Ιστοσελίδες" and "ιστοσελιδες" match; the text is split into words, and words under 2
letters, pure numbers, the profile's own name and English and Greek stopwords are dropped.
Greek words then lose their inflectional ending (a light stemmer of endings only), so
"ιστοσελίδα", "ιστοσελίδας" and "ιστοσελίδων" are one word.

**Features.** Words → CountVectorizer → IDF → L2 normaliser.

- **TF-IDF** makes rare words count for more: "ceramics" says more than "services".
- **L2 normalisation** gives every vector length 1, so a dot product is a cosine similarity.
- **CountVectorizer, not HashingTF,** because its vocabulary maps positions back to words,
  which the cluster labels need.
- **A word must appear in at least 4 profiles.** On the seed, every rarer word was a typo.

Names and the seed's true fields are never features; the fields are used only to evaluate.

## 2. Scoring logic

**Similar profiles.** The cosine similarity of two TF-IDF vectors, computed exactly as a
sparse join on shared words. The top 20 are stored (the API shows 10). Equal scores go to the
profile with the same sector, then the same region, then the same type, then a fixed hash of
the pair; these only order ties. On the live sources, one-word texts ("plumber") all matched
each other at 100%: a plumber now sees plumbers nearby first, spread over the lists.

**Potential partners.** A partner offers what a profile needs. Needs and offers are whole
phrases ("website maintenance"), normalised and stemmed as above, with a Greek wording replaced
by its English pair ("τήρηση βιβλίων" = "bookkeeping"), and a phrase counts only if at least 4
profiles offer it. For a profile A and a candidate B:

```
idf(p) = log((n + 1) / (df(p) + 1))          df(p) = number of profiles offering p
w_A(p) = idf(p) / ‖idf of A's needs‖         w_B(p) = idf(p) / ‖idf of B's offers‖
base   = Σ over p in needs(A) ∩ offers(B) of w_A(p) · w_B(p)       (cosine, 0 to 1)
score  = (base + 0.10 · [same region] + 0.05 · [different profile type]) / 1.15
         × 0.8 (× 0.5 for "no website") when A's needs were inferred
```

- **Rare needs weigh more,** and dividing by B's offers favours focused providers.
- **The boosts** prefer a nearby partner and a different kind of business. They reorder close
  candidates but never outweigh a covered need; dividing by 1.15 keeps the score in 0–1.
  The region boost was raised from 0.05 to 0.10: on the seed, same-region partners in the
  top 10 rise from 41% to 59% for 0.3 points of quality.
- **Inferred needs.** The live sources state no needs, so a profile without any gets a few
  guessed from its type, sector and missing website (a young entrepreneur needs bookkeeping,
  a business without a website needs one). The reason is shown with the match, and a stated
  need always replaces the guesses. A partner fills at most 100 guessed lists, and equal
  scores are spread over the providers, so one guess shared by thousands of profiles does
  not send them all to the same few.
- **Every match carries `reasons`:** the matched needs in A's own words ("why this partner").
- **Potential clients** read the same results the other way round: for a freelancer, the
  profiles whose partner lists include them, best score first, with the same score and
  reasons. No model runs for this, so the partner evaluation covers these pairs too. A
  freelancer appears only where it ranks in a profile's top 20, so a provider that many
  focused providers outrank has few or no clients listed.

**Clusters.** KMeans with cosine distance on the same words, plus the sector code added as a
word 3 times (tuned on the seed): the brief asks for clusters by "sector, content and
skills", and the code also bridges Greek and English profiles. k runs from 4 to 20 with 10
random starts each; the best silhouette picks the start and then k. (The range was 4 to 12,
enough for the seed's 10 fields; on the live sources the silhouette was still rising at 12,
and developers, writers and marketers shared one cluster.) Each cluster is named
after the 3 words where its centre stands furthest above the others. A fixed row layout and
an alphabetical vocabulary make the result independent of row order and CPU cores.

## 3. Results

### Quality of the three features

Measured on the database after both syncs: 2,050 profiles, id fingerprint `5f636e22aa26`
(`docs/report/ml-evaluation.md`; good and bad examples, picked by fixed rules, are in
`docs/report/ml-examples.md`).

**What these scores can show.** The profiles, their true fields and the rule for which field
needs which all come from our seed generator, and the settings were tuned on this seed. So
the scores measure how well the models recover what the generator planted, not match quality
on real listings.

| Feature | Measure | Random | Same sector | Needs rule (SQL) | Ours |
|---|---|---|---|---|---|
| Similar profiles | top 10 from the same field | 9.7% | 85.4% | – | 97.5% |
| Potential partners | top 10 from a needed field | 26.3% | 6.1% | 90.9% | 95.9% |
| Clusters | NMI against the true fields | 0.009 | 0.774 | – | 0.997 |

- **Similar profiles.** The sector code is a strong baseline; the text adds 12 points because
  some fields share a code and 9% of profiles have none.
- **Potential partners.** A business rarely needs its own sector, so same-sector partners do
  worse than random. The fair opponent is the simple rule our dev seed used (the profiles that
  offer most of A's needs): ours beats it by 5 points. These are profiles that state needs; the
  90 that state none get inferred needs, and 75% of their top-10 partners are from a needed
  field, a loose check since the rules were not written from the generator.
- **Clusters.** Silhouette picks k = 10 (0.231), matching the ten fields, with labels such as
  "finance · consulting · funding". Four of five sets of random starts give k = 10 and NMI
  0.997–0.999; the fifth picks k = 11 (silhouette 0.229 against 0.231) and gives 0.984, a
  reminder that KMeans can tip on small differences.

**Robustness.** The same settings on three freshly generated data sets (seeds never used for
tuning), and on the seed with typos (two neighbouring letters swapped) in 10% or 30% of words:

| Data | Similar profiles | Potential partners | Clusters: NMI |
|---|---|---|---|
| Seed, as tuned | 97.5% | 95.9% | 0.997 |
| Fresh seeds 1–3 | 97.0–97.5% | 94.7–95.3% | 0.997–1.000 |
| 10% typos | 96.9% | 94.3% | 0.997 |
| 30% typos | 95.3% | 92.3% | 0.938 |

Fresh data costs about one point, so the settings were not fitted to one draw. Typos hardly
move the rankings, but a misspelt need matches no offer (163 more profiles get no partner at
10%). **Limits:** TF-IDF matches identical words only, so Greek-only and English-only
profiles rarely match (multilingual embeddings would fix this), and misspelt needs need fuzzy
matching.

### Exact search against LSH on one million vectors

**Setup.** 1,000,000 clustered vectors (128 dimensions) from Role 1's generator and 1,000
held-out queries. In Spark we compare `BucketedRandomProjectionLSH` with a tuned exact search
(a numpy matrix product per partition) and a naive one (plain Spark SQL), on one batch of
200 queries (median of 5 cached runs, 3 for SQL; 12 cores; numbers in `benchmarks/results/lsh.json`).

![Recall@10 against time per query](figures/lsh-recall-vs-time.png)

*Figure 1. Recall@10 against time per query (×n: number of hash tables; dashed: exact searches).*

**LSH beats the naive exact search and loses to the tuned one.** Plain SQL takes 1,761 ms per
query and every LSH setting is faster (4.9× at recall 0.94, up to 53× at 0.15). The tuned
search takes 79 ms; only the cheapest LSH setting beats it (33 ms, recall 0.15), and recall
0.94 takes 4.6 times as long. Spark's LSH ORs its hash tables, so every extra table adds
candidates that cost more to check than numpy's product over everything, and the
neighbourhoods are flat (median distance 0.639 to the 1st neighbour, 0.670 to the 10th).

![Recall@10 and time per query against numHashTables](figures/lsh-grid.png)

*Figure 2. Recall@10 and time per query against `numHashTables` (dotted: recall ceiling).*

**Threshold, single calls, build.** The join's distance threshold (0.912, set on 200 other
queries) alone keeps 99.15% of the true neighbours, so Recall@10 cannot exceed 0.9915. Single
`approxNearestNeighbors` calls take 149–395 ms at p50 and 197–421 ms at p95, including Spark
job overhead; building the index takes 4.1–5.0 s.
