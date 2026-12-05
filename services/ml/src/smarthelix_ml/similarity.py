"""Similar profiles (guide, Role 2, day 4-5): TF-IDF + cosine, top k per profile.

Vectors from build_features have length 1, so cosine(a, b) = a . b. The dot
products are computed as a sparse join: explode each vector into
(profile, word, weight) rows, join two copies on the word, and sum
weight_a * weight_b per profile pair. Built-in Spark operations only, exact, and
pairs that share no word (cosine 0) are never generated.

The cost grows with the square of each word's document frequency (a word in 636
profiles makes 636^2 pairs). That is fine for the live data; the 1M-vector
benchmark uses LSH instead.

Output matches the similar_profiles table without run_id, which the runner adds:
(profile_id, similar_id, rank, score). k defaults to 20 because the API stores
20 and shows 10 (docs/architecture.md, items 15 and 21).

Ties and near-empty profiles (real data, 2026-12-05). Thin texts give many exact ties:
277 OpenStreetMap accountants share one generated description, so each saw ten others
at 100%, ordered by id, i.e. at random. Equal scores are now ordered by what a user would
look at next: same sector, then same region, then same type, then id. These only order
ties; they are not features, so a nearby but different business never outranks a closer
text (making region a feature would turn "similar" into "nearby"). Profiles with fewer
than MIN_WORDS distinct words after preprocessing neither get a list nor appear in one:
a 1-2 word text matches anything sharing that word at a high score, which says nothing.
"""

from pyspark.ml.functions import vector_to_array
from pyspark.sql import DataFrame, Window, functions as F

from .features import DEFAULT_MIN_DF, build_features
from .preprocess import preprocess
from .schema import to_profile_frame

DEFAULT_K = 20
MIN_WORDS = 3
TIE_COLUMNS = ("sector", "region", "type")  # equal scores: same sector first, then region, then type


def featurize(profiles: DataFrame, min_df: float = DEFAULT_MIN_DF):
    """profiles -> (DataFrame with `tokens` and `features`, fitted feature model)."""
    return build_features(preprocess(to_profile_frame(profiles)), min_df=min_df)


def top_k_similar(
    df: DataFrame,
    k: int = DEFAULT_K,
    id_col: str = "id",
    features_col: str = "features",
    tie_columns: tuple[str, ...] = (),
) -> DataFrame:
    """Top k most similar other profiles for each profile, by cosine of `features_col`.

    Equal scores go first to the profile that matches on tie_columns (in that order),
    then by similar_id, so results are stable between runs. A profile with an all-zero
    vector, or sharing no word with anyone, gets no rows.
    """
    if k < 1:
        raise ValueError("k must be at least 1")

    entries = (
        df.select(F.col(id_col).alias("pid"), F.posexplode(vector_to_array(features_col)))
        .where(F.col("col") != 0)
        .select("pid", F.col("pos").alias("term"), F.col("col").alias("weight"))
    )
    a = entries.select(F.col("pid").alias("profile_id"), "term", F.col("weight").alias("wa"))
    b = entries.select(F.col("pid").alias("similar_id"), "term", F.col("weight").alias("wb"))

    scores = (
        a.join(b, "term")
        .where(F.col("profile_id") != F.col("similar_id"))
        .groupBy("profile_id", "similar_id")
        # least(): rounding can give 1.0000001 for identical vectors
        .agg(F.least(F.sum(F.col("wa") * F.col("wb")), F.lit(1.0)).alias("score"))
    )
    same = []
    if tie_columns:
        attrs = df.select(F.col(id_col).alias("pid"), *tie_columns)
        left = attrs.select(F.col("pid").alias("profile_id"), *[F.col(c).alias(f"a_{c}") for c in tie_columns])
        right = attrs.select(F.col("pid").alias("similar_id"), *[F.col(c).alias(f"b_{c}") for c in tie_columns])
        scores = scores.join(left, "profile_id").join(right, "similar_id")
        # Unknown on either side counts as different (NULL = NULL is not a match).
        same = [F.desc(F.coalesce(F.col(f"a_{c}") == F.col(f"b_{c}"), F.lit(False))) for c in tie_columns]
    order = Window.partitionBy("profile_id").orderBy(F.desc("score"), *same, F.asc("similar_id"))
    return (
        scores.withColumn("rank", F.row_number().over(order))
        .where(F.col("rank") <= k)
        .select("profile_id", "similar_id", F.col("rank").cast("int"), F.col("score").cast("float"))
    )


def compute_similar(profiles: DataFrame, k: int = DEFAULT_K, min_words: int = MIN_WORDS,
                    tie_columns: tuple[str, ...] = TIE_COLUMNS, min_df: float = DEFAULT_MIN_DF) -> DataFrame:
    """profiles (the agreed columns) -> (profile_id, similar_id, rank, score), top k each.

    Profiles with fewer than min_words distinct words are left out on both sides.
    """
    features, _ = featurize(profiles, min_df)
    features = features.where(F.size(F.array_distinct("tokens")) >= min_words)
    return top_k_similar(features, k, tie_columns=tie_columns)
