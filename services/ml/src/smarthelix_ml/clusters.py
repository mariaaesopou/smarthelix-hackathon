"""Profile clusters (guide, Role 2, day 6-7): KMeans on TF-IDF, k by silhouette.

Features: the TF-IDF tokens of description + services + skills, plus the profile's
sector as an extra token repeated SECTOR_WEIGHT times (the brief asks to cluster on
"sector, content and skills"). Why the sector weight: TF-IDF cannot link a Greek
word to its English translation, so with text alone some fields split into a Greek
and an English cluster (on the 2k seed: logistics and finance; silhouette keeps
rising up to k = 20 = 10 fields x 2 languages). The sector is stored as an English
code whatever the text language, so it bridges the two halves. Measured on the 2k
seed with the generator's labels for inspection only:

    sector x1: k=12, NMI 0.928, purity 96.2%, 5 single-language clusters
    sector x2: k=11, NMI 0.980, purity 99.8%, 2
    sector x3: k=10, NMI 0.999, purity 100%,  0     <- chosen
    sector x4: k=12, NMI 0.928, purity 94.5%, 0     (clusters start to follow sector codes)

The weight was chosen on these same labels, so the table shows the tuning, not a
test. docs/report/ml-evaluation.md runs the chosen settings on freshly generated
data sets. The near-perfect score is partly the synthetic data, whose sectors follow
the fields closely; real industry fields are messier.

Method: KMeans with cosine distance (the measure used everywhere else), k from
4 to 20, N_INIT random starts per k; the start with the best cosine silhouette
wins, then the k with the best silhouette. Why 10 starts: with 5, two of three
seeds missed the best k=10 solution (silhouette 0.204 or 0.208 instead of 0.228),
so a k=11 that splits one field by language won instead. With 10, all three seeds
pick k=10 at 0.228 (k=11 scores 0.227: silhouette prefers 10 only narrowly).

Why up to 20: the range was 4 to 12, enough for the seed's 10 fields, but on the live
sources (7,633 profiles with words, 2026-12-05) the silhouette rose at every k up to
the cap (0.156 at k=4, 0.307 at k=12), so 12 was the cap, not the best k. Squeezed
into 12, Freelancer developers, writers and marketers shared one cluster
("software · development · writing"); with up to 20 the same data picks k=20
(silhouette 0.335, flat from k=17 at 0.330) and they split into "software ·
development · website", "writing · data · translator" and "design · logo · graphic",
with "advertising · marketing · media" on its own. Clustering took 297 s instead of 89 s.
Not higher, because past about 20 the extra clusters mostly split a field by language
("workshops · craft · handmade" next to "χειροποίητα · εργαστήρια · δημιουργίας"),
which the sector token cannot bridge when both halves share a sector, and each k adds
N_INIT fits. On the seed the wider range changes nothing: no k above 12 scores higher
(dev seed 42 and fresh seeds 1-3 keep k = 10, 11, 10, 10).

Same profiles, same result, on any machine. Spark's KMeans draws its random starting
centres from the rows partition by partition, so with a fixed seed the result still
depends on the row order and the number of partitions. The database returns rows in no
fixed order, and Spark splits a list by the number of CPU cores. So the profiles are
first spread over a fixed PARTITIONS by a hash of their id and sorted by id inside each
one. This layout depends only on the ids, and the work still runs in parallel.

Cluster ids are renumbered by size (0 = largest, ties by label) so the same data
gives the same ids. Labels are the cluster's most distinctive words: its centroid
minus the mean centroid of the other clusters, top LABEL_WORDS, joined with " · ";
a sector token shows as the sector name, and a word shows in its most common accented
spelling in the profiles, or its most common one if none has accents ("ιστοσελίδων", not
the stem "ιστοσελιδ", even where ΓΕΜΗ writes it in capitals without accents). Labels
never use names: each profile's own name tokens are already removed in preprocessing.

A profile whose vector is all zero (no word kept) has no cosine distance, so it
gets no row: the API shows cluster: null for it.

Output matches cluster_assignments without run_id: (profile_id, cluster_id, label).
"""

from dataclasses import dataclass

import numpy as np
from pyspark.ml.clustering import KMeans
from pyspark.ml.evaluation import ClusteringEvaluator
from pyspark.ml.functions import vector_to_array
from pyspark.sql import DataFrame, functions as F

from .features import DEFAULT_MIN_DF, build_features, vocabulary
from .preprocess import DEFAULT_TEXT_COLUMNS, GREEK_ACCENTS, SPLIT_PATTERN, normalize, preprocess, stem
from .schema import to_profile_frame

K_RANGE = (4, 20)
N_INIT = 10
SECTOR_WEIGHT = 3
LABEL_WORDS = 3
SECTOR_PREFIX = "sector_"
PARTITIONS = 8  # fixed, not the core count: the layout KMeans starts from must not depend on the machine


@dataclass
class ClusterResult:
    assignments: DataFrame          # (profile_id, cluster_id, label)
    k: int
    silhouette: float
    silhouette_by_k: dict[int, float]
    labels: dict[int, str]
    sizes: dict[int, int]

    def metrics(self) -> dict:
        """For ml_runs.metrics."""
        return {"k": self.k, "silhouette": round(self.silhouette, 4),
                "silhouette_by_k": {str(k): round(v, 4) for k, v in self.silhouette_by_k.items()},
                "sizes": {str(c): n for c, n in self.sizes.items()}}


def add_sector_tokens(df: DataFrame, weight: int = SECTOR_WEIGHT) -> DataFrame:
    """Append the sector to `tokens` as `sector_<code>`, `weight` times."""
    if weight <= 0:
        return df
    sector = F.lower(F.trim(F.col("sector")))
    token = F.array_repeat(F.concat(F.lit(SECTOR_PREFIX), F.regexp_replace(sector, r"\s+", "_")), weight)
    return df.withColumn(
        "tokens", F.when(sector.isNotNull() & (sector != ""), F.concat("tokens", token)).otherwise(F.col("tokens")))


def surface_forms(df: DataFrame, text_columns=DEFAULT_TEXT_COLUMNS) -> dict[str, str]:
    """Normalised, stemmed word -> how a label shows it: lowercase, accents kept.

    A spelling with Greek accents wins over one without, then the most common one. ΓΕΜΗ
    writes in capitals, and Greek capitals carry no accents, so lowercased they read
    "υπηρεσιες"; counted alone, those would outvote the accented "υπηρεσίες" of the other
    sources. The final ς is not an accent: a capital word lowercases to a plain σ ending.
    """
    text = F.concat_ws(" ", *[F.array_join(c, " ") if dict(df.dtypes)[c].startswith("array") else F.col(c)
                              for c in text_columns])
    words = df.select(F.explode(F.split(F.lower(text), SPLIT_PATTERN)).alias("surface")).where(F.length("surface") >= 2)
    counted = words.groupBy(stem(normalize("surface")).alias("key"), "surface").count() \
        .withColumn("accented", F.col("surface").rlike(f"[{GREEK_ACCENTS}]"))
    best = counted.groupBy("key").agg(F.max(F.struct("accented", "count", "surface")).alias("top"))
    return {r["key"]: r["top"]["surface"] for r in best.collect()}


def _display(word: str, spelling: dict[str, str]) -> str:
    if word.startswith(SECTOR_PREFIX):
        return word[len(SECTOR_PREFIX):].replace("_", " ")
    return spelling.get(word, word)


def _label(centroids: np.ndarray, c: int, vocab: list[str], words: int, spelling: dict[str, str]) -> str:
    others = np.delete(centroids, c, axis=0)
    distinct = centroids[c] - (others.mean(axis=0) if len(others) else 0)
    picked, seen = [], set()
    # Highest first; equal weights (to 12 decimals, so rounding noise cannot reorder them)
    # in vocabulary order, which is alphabetical, so a tie always resolves the same way.
    for i in np.lexsort((np.arange(len(distinct)), -np.round(distinct, 12))):
        if distinct[i] <= 0 or len(picked) == words:
            break
        shown = _display(vocab[i], spelling)
        if shown not in seen:  # a sector code and a word can read the same
            picked.append(shown)
            seen.add(shown)
    return " · ".join(picked) or f"cluster {c}"


def cluster_profiles(
    profiles: DataFrame,
    k_range: tuple[int, int] = K_RANGE,
    n_init: int = N_INIT,
    sector_weight: int = SECTOR_WEIGHT,
    label_words: int = LABEL_WORDS,
    min_df: float = DEFAULT_MIN_DF,
    seed: int = 42,
) -> ClusterResult:
    """Fit KMeans for each k in k_range (n_init starts each) and keep the best by silhouette."""
    k_min, k_max = k_range
    if k_min < 2 or k_max < k_min:
        raise ValueError("k_range must satisfy 2 <= k_min <= k_max")
    if n_init < 1:
        raise ValueError("n_init must be at least 1")

    frame = to_profile_frame(profiles).repartition(PARTITIONS, "id").sortWithinPartitions("id")
    tokens = add_sector_tokens(preprocess(frame), sector_weight)
    feats, model = build_features(tokens, min_df=min_df)
    arr = vector_to_array("features")
    feats = feats.where(F.exists(arr, lambda x: x != 0)).select("id", "features").cache()
    n = feats.count()
    k_max = min(k_max, n - 1)  # silhouette needs at least one cluster with two members
    if k_max < k_min:
        raise ValueError(f"only {n} profiles with words; need more than {k_min} to cluster")

    evaluator = ClusteringEvaluator(featuresCol="features", distanceMeasure="cosine")
    best, by_k = None, {}
    for k in range(k_min, k_max + 1):
        best_k = None
        for start in range(n_init):
            km = KMeans(k=k, seed=seed + start, distanceMeasure="cosine", maxIter=50, featuresCol="features")
            fitted = km.fit(feats)
            sil = evaluator.evaluate(fitted.transform(feats))
            if best_k is None or sil > best_k[0]:
                best_k = (sil, fitted)
        by_k[k] = best_k[0]
        if best is None or best_k[0] > best[0]:
            best = (best_k[0], k, best_k[1])
    silhouette, k, fitted = best

    pred = fitted.transform(feats).select(F.col("id").alias("profile_id"), F.col("prediction").alias("raw"))
    centroids = np.array([c.toArray() if hasattr(c, "toArray") else np.asarray(c) for c in fitted.clusterCenters()])
    vocab = vocabulary(model)
    spelling = surface_forms(frame)
    raw_labels = {c: _label(centroids, c, vocab, label_words, spelling) for c in range(k)}
    raw_sizes = {r["raw"]: r["count"] for r in pred.groupBy("raw").count().collect()}
    order = sorted(raw_sizes, key=lambda c: (-raw_sizes[c], raw_labels[c]))
    renumber = {raw: new for new, raw in enumerate(order)}

    mapping = pred.sparkSession.createDataFrame(
        [(raw, renumber[raw], raw_labels[raw]) for raw in order], "raw int, cluster_id int, label string")
    assignments = pred.join(F.broadcast(mapping), "raw").select("profile_id", "cluster_id", "label")
    return ClusterResult(
        assignments=assignments,
        k=k,
        silhouette=float(silhouette),
        silhouette_by_k={kk: float(v) for kk, v in by_k.items()},
        labels={renumber[r]: raw_labels[r] for r in order},
        sizes={renumber[r]: raw_sizes[r] for r in order},
    )


def compute_clusters(profiles: DataFrame, **kwargs) -> DataFrame:
    """profiles (the agreed columns) -> (profile_id, cluster_id, label)."""
    return cluster_profiles(profiles, **kwargs).assignments
