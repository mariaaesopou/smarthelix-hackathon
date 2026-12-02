# Machine learning

Three features run as plain PySpark functions (DataFrame in, DataFrame out) in `services/ml`:
similar profiles, potential partners and clusters. The Big Challenge compares exact and
approximate (LSH) search on one million vectors.

## 1. The ML pipeline

**Preprocessing,** with built-in Spark functions only (no Python UDFs):

1. The description, services and skills are joined into one text and lowercased.
2. Greek accents are removed (final ς becomes σ), so "Ιστοσελίδες" and "ιστοσελιδες" match.
3. The text is split into words. Words under 2 letters, pure numbers, the profile's own name
   and English and Greek stopwords are dropped.

**Features.** Words → CountVectorizer → IDF → L2 normaliser.

- **TF-IDF** makes rare words count for more: "ceramics" says more than "services".
- **L2 normalisation** gives every vector length 1, so a dot product is a cosine similarity.
- **CountVectorizer, not HashingTF,** because its vocabulary maps positions back to words,
  which the cluster labels need.
- **A word must appear in at least 4 profiles.** On the seed, every rarer word was a typo.

Names and the seed's true fields are never features; the fields are used only to evaluate.

## 2. Scoring logic

**Similar profiles.** The cosine similarity of two TF-IDF vectors, computed exactly as a
sparse join on shared words. The top 20 are stored (the API shows 10); ties go to the lower id.

**Potential partners.** A partner offers what a profile needs. Needs and offers are whole
phrases ("website maintenance"), normalised as above, and a phrase counts only if at least 4
profiles offer it. For a profile A and a candidate B:

```
idf(p) = log((n + 1) / (df(p) + 1))          df(p) = number of profiles offering p
w_A(p) = idf(p) / ‖idf of A's needs‖         w_B(p) = idf(p) / ‖idf of B's offers‖
base   = Σ over p in needs(A) ∩ offers(B) of w_A(p) · w_B(p)       (cosine, 0 to 1)
score  = (base + 0.05 · [same region] + 0.05 · [different profile type]) / 1.10
```

- **Rare needs weigh more,** and dividing by B's offers favours focused providers.
- **The boosts** prefer a nearby partner and a different kind of business. They reorder close
  candidates but never outweigh a covered need.
- **Dividing by 1.10** keeps the score between 0 and 1 without changing the ranking.
- **Every match carries `reasons`:** the matched needs in A's own words ("why this partner").

**Clusters.** KMeans with cosine distance on the same words, plus the sector code added as a
word 3 times. The brief asks for clusters by "sector, content and skills", and the code also
bridges Greek and English profiles. The weight was tuned on the seed (×3: NMI 0.999; ×1, ×2,
×4: 0.93, 0.98, 0.93). k runs from 4 to 12 with 10 random starts each; the best silhouette
picks the start and then k. Each cluster is named after the 3 words where its centre stands
furthest above the others. Before KMeans, the profiles get a fixed layout (8 partitions by a
hash of the id, sorted by id), so the result does not depend on row order or CPU cores.

## 3. Results

### Quality of the three features

Measured on the database after both syncs: 2,050 profiles, id fingerprint `5f636e22aa26`
(`docs/report/ml-evaluation.md`; good and bad examples, picked by fixed rules, are in
`ml-examples.md`).

**What these scores can show.** The profiles, their true fields and the rule for which field
needs which all come from our seed generator, and the settings were tuned on this seed. So
the scores measure how well the models recover what the generator planted, not match quality
on real listings.

| Feature | Measure | Random | Same sector | Needs rule (SQL) | Ours |
|---|---|---|---|---|---|
| Similar profiles | top 10 from the same field | 9.7% | 85.4% | – | 97.5% |
| Potential partners | top 10 from a needed field | 26.3% | 6.1% | 90.9% | 94.5% |
| Clusters | NMI against the true fields | 0.009 | 0.774 | – | 0.997–0.999 |

- **Similar profiles.** The sector code is a strong baseline; the text adds 12 points because
  some fields share a code and 9% of profiles have none.
- **Potential partners.** A business rarely needs its own sector, so same-sector partners do
  worse than random. The fair opponent is the simple rule our dev seed used (the profiles that
  offer most of A's needs): ours beats it by 3.6 points.
- **Clusters.** Silhouette picks k = 10 (0.230), matching the ten fields, with labels such as
  "finance · consulting · funding". Five sets of random starts give NMI 0.997 to 0.999.

**Robustness.** The same settings on three freshly generated data sets (seeds never used for
tuning), and on the seed with typos (two neighbouring letters swapped) in 10% or 30% of words:

| Data | Similar profiles | Potential partners | Clusters: NMI |
|---|---|---|---|
| Seed, as tuned | 97.5% | 94.5% | 0.999 |
| Fresh seeds 1–3 | 97.0–97.4% | 93.0–93.9% | 0.985–0.997 |
| 10% typos | 96.9% | 92.5% | 0.997 |
| 30% typos | 95.2% | 91.9% | 0.964 |

Fresh data costs about one point, so the settings were not fitted to one draw. Typos hardly
move the rankings, because a misspelt word is too rare to count, but a misspelt need matches
no offer: at 10% typos, 164 more profiles get no partner.

**Limits.** TF-IDF matches identical words only, so Greek-only and English-only profiles
rarely match (multilingual embeddings would fix this). Misspelt needs need fuzzy matching.
Real listings are messier than the generator's fields, so expect lower scores on them.

### Exact search against LSH on one million vectors

**Setup.** 1,000,000 clustered vectors (128 dimensions) from Role 1's generator, and 1,000
held-out queries whose exact top 10 (numpy, brute force) is the ground truth. In Spark we
compare `BucketedRandomProjectionLSH` with a tuned exact search (a numpy matrix product per
partition) and a naive one (plain Spark SQL). 200 queries set the LSH threshold and another
200 are timed (median of 5 cached runs).

![Recall@10 against time per query](figures/lsh-recall-vs-time.png)

*Figure 1. Recall@10 against time per query; ×n is the number of hash tables, the dashed
lines are the two exact searches. 12 cores, local Spark.*

**LSH beats the naive exact search and loses to the tuned one.** Plain SQL takes 1,761 ms per
query and every LSH setting is faster (4.9× at recall 0.94, up to 53× at 0.15). The tuned
search takes 79 ms; only the cheapest LSH setting beats it (33 ms, recall 0.15), and reaching
recall 0.94 takes 363 ms, 4.6 times as long. Two
reasons: Spark's LSH combines its hash tables with OR, so every extra table adds candidates
that cost more to check than numpy's product over everything; and the neighbourhoods are flat
(median distance 0.639 to the nearest neighbour, 0.670 to the tenth). Searching only the
KMeans clusters nearest to each query is the natural next step. Every setting's time and
recall is in `benchmarks/results/lsh.json`.
