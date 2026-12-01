import numpy as np
import pandas as pd
import pytest

from smarthelix_ml.ground_truth import exact_top_k
from smarthelix_ml.lsh_benchmark import (calibrate_threshold, collect_top_k, exact_pairs, lsh_pairs,
                                         recall_at_k, recall_ceiling, recalls, split_queries, sql_pairs)


def unit(rng, n, dim):
    m = rng.standard_normal((n, dim)).astype(np.float32)
    return m / np.linalg.norm(m, axis=1, keepdims=True)


def truth_frame(ids, dists):
    """exact_top_k output -> the ground_truth.parquet layout, ranks 1..k."""
    q, k = ids.shape
    return pd.DataFrame({"query_id": np.repeat(np.arange(q), k), "rank": np.tile(np.arange(1, k + 1), q),
                         "vector_id": ids.ravel(), "distance": dists.ravel()})


def test_split_is_disjoint_and_seeded():
    ids = np.arange(100, 1100)
    cal, ev = split_queries(ids, 200, 200)
    assert len(set(cal) | set(ev)) == 400                      # no query in both
    assert np.array_equal(cal, split_queries(ids, 200, 200)[0])  # same seed, same split
    with pytest.raises(ValueError):
        split_queries(ids, 600, 500)


def test_threshold_uses_calibration_only_and_ceiling_counts_what_fits():
    truth = pd.DataFrame({"query_id": [0, 0, 1, 1], "rank": [1, 2, 1, 2], "vector_id": [5, 6, 7, 8],
                          "distance": [0.1, 0.2, 0.5, 0.9]})
    assert calibrate_threshold(truth, [0], 1.0, k=2) == 0.2     # query 1 is not calibration
    assert recall_ceiling(truth, [1], 0.6, k=2) == 0.5           # 0.5 fits, 0.9 does not


def test_recall_counts_missing_queries_as_zero():
    truth = pd.DataFrame({"query_id": [0, 0, 1, 1], "rank": [1, 2, 1, 2], "vector_id": [5, 6, 7, 8],
                          "distance": [0.1, 0.2, 0.3, 0.4]})
    assert recall_at_k({0: [6, 9]}, truth, [0, 1], k=2) == 0.25


def test_recall_at_smaller_cutoffs_uses_only_the_top_ranks():
    truth = pd.DataFrame({"query_id": [0] * 3, "rank": [1, 2, 3], "vector_id": [5, 6, 7], "distance": [.1, .2, .3]})
    found = {0: [6, 5, 9]}                                      # top 2 swapped, third wrong
    assert recalls(found, truth, [0], k=3) == {"1": 0.0, "3": pytest.approx(2 / 3)}
    assert recall_at_k(found, truth, [0], k=2) == 1.0


def test_plain_sql_join_is_exact_within_the_threshold(spark):
    rng = np.random.default_rng(9)
    x, q = unit(rng, 300, 8), unit(rng, 5, 8)
    vectors = spark.createDataFrame([(i, row.tolist()) for i, row in enumerate(x)], "id long, features array<float>")
    ids, dists = exact_top_k(x, np.arange(300, dtype=np.int64), q, k=10)
    threshold = float(dists[:, 9].max())                        # every true top 10 fits
    found = collect_top_k(sql_pairs(spark, vectors, np.arange(5), q, threshold), k=10)
    assert all(found[i] == ids[i, :10].tolist() for i in range(5))
    # Just above the single nearest pair (SQL sums in another order than numpy: 1e-6 margin).
    tight = collect_top_k(sql_pairs(spark, vectors, np.arange(5), q, float(dists[:, 0].min()) + 1e-6), k=10)
    assert sum(map(len, tight.values())) == 1                   # nothing beyond the threshold


def test_exact_join_in_spark_matches_numpy(spark):
    rng = np.random.default_rng(7)
    x, q = unit(rng, 300, 8), unit(rng, 5, 8)
    vectors = spark.createDataFrame([(i, row.tolist()) for i, row in enumerate(x)], "id long, features array<float>") \
        .repartition(3)                                           # top k per partition, then merged
    found = collect_top_k(exact_pairs(spark, vectors, np.arange(5), q, k=10), k=10)
    expected, _ = exact_top_k(x, np.arange(300, dtype=np.int64), q, k=10)
    assert all(found[i] == expected[i, :10].tolist() for i in range(5))


def test_lsh_with_one_wide_bucket_finds_the_exact_answer(spark):
    from pyspark.ml.feature import BucketedRandomProjectionLSH
    from pyspark.ml.functions import array_to_vector

    rng = np.random.default_rng(8)
    x, q = unit(rng, 200, 8), unit(rng, 4, 8)
    vec = spark.createDataFrame([(i, row.tolist()) for i, row in enumerate(x)], "id long, features array<float>") \
        .select("id", array_to_vector("features").alias("v"))
    qdf = spark.createDataFrame([(i, row.tolist()) for i, row in enumerate(q)], "id long, features array<float>") \
        .select("id", array_to_vector("features").alias("v"))
    # Buckets wider than any projection still split at 0 (floor(p / w) is -1 or 0), so one
    # table halves the data; with 20 tables a near pair shares a bucket in at least one.
    model = BucketedRandomProjectionLSH(inputCol="v", outputCol="h", bucketLength=10.0, numHashTables=20,
                                        seed=1).fit(vec)
    found = collect_top_k(lsh_pairs(model, model.transform(qdf), model.transform(vec), 2.0), k=5)
    ids, dists = exact_top_k(x, np.arange(200, dtype=np.int64), q, k=5)
    assert recall_at_k(found, truth_frame(ids[:, :5], dists[:, :5]), range(4), k=5) == 1.0
