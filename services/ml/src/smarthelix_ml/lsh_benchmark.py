"""Exact search vs LSH in Spark on the 1M benchmark vectors (guide, Role 2, days 8-9).

    python -m smarthelix_ml.lsh_benchmark        (from services/ml/src; needs the data from
                                                  generate_benchmark_vectors.py and ground_truth)

Writes benchmarks/results/lsh.json: one entry per (bucketLength, numHashTables), plus the
exact baseline, for the day-9 chart. Architecture rules 25-27:

Primary (rule 26): one batch of evaluation queries goes through
- the exact join: every vector against every query, inside Spark. Each partition does one
  numpy matrix product with the broadcast queries and keeps its local top k, so this is a
  strong exact baseline, not a slow one that would flatter LSH;
- approxSimilarityJoin(queries, vectors, threshold): the pairs that share a bucket in at
  least one hash table, kept if their distance is within the threshold.
Both go through the same top-k step (row_number by distance, then id) on the same engine.
Reported: batch time / queries (median of --runs timed runs after a warm-up, everything
cached) and Recall@1, @5 and @10 against the exact ground truth.

A second, naive exact baseline (--sql-runs): a plain SQL cross join with the distance as a
SQL expression, filtered by the same threshold as the LSH join. The comparison depends on
the baseline, so both are reported: LSH against a naive and against a tuned exact search.

The threshold is set from separate calibration queries (a quantile of their distance to the
k-th neighbour), never from the evaluation batch. Its own recall loss (true neighbours
beyond it, which no LSH setting could return) is reported separately as recall_ceiling.

Secondary (rule 27): p50/p95 of single approxNearestNeighbors calls. Each one is a Spark
job that scans every row, so these times include job overhead. Build time (hashing and
caching the 1M vectors) is reported separately for every setting.

Spark's BucketedRandomProjectionLSH has one random projection per hash table (no AND of
several projections inside a table), and tables are OR-ed. So more tables raise recall and
the number of candidate pairs; a wider bucket does the same for every table. A bucket is
floor(projection / bucketLength), so even a very wide one splits the data at 0.
"""

import argparse
import datetime
import json
import os
import platform
import statistics
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .ground_truth import DATA, RESULTS, content_sha256, load_matrix

K = 10
SEED = 2026
BUCKET_LENGTHS = (0.02, 0.05, 0.1)
NUM_HASH_TABLES = (1, 2, 4, 8)
# The measured grid. 8 tables only for the narrowest bucket: at 0.05 and 0.1, 4 tables were
# already 3-4x slower than the exact join, and 8 tables double the candidate pairs again.
DEFAULT_GRID = ((0.02, 1), (0.02, 2), (0.02, 4), (0.02, 8),
                (0.05, 1), (0.05, 2), (0.05, 4),
                (0.1, 1), (0.1, 2), (0.1, 4))


def split_queries(query_ids: np.ndarray, n_calibration: int, n_evaluation: int,
                  seed: int = SEED) -> tuple[np.ndarray, np.ndarray]:
    """Disjoint calibration and evaluation positions, from a seeded shuffle of the queries."""
    if n_calibration + n_evaluation > len(query_ids):
        raise ValueError(f"{n_calibration} + {n_evaluation} queries asked, {len(query_ids)} available")
    order = np.random.default_rng(seed).permutation(len(query_ids))
    return order[:n_calibration], order[n_calibration:n_calibration + n_evaluation]


def load_truth(path: Path, k: int = K) -> pd.DataFrame:
    """ground_truth.parquet -> query_id, rank, vector_id, distance, ranks 1..k only."""
    truth = pd.read_parquet(path)
    if truth["rank"].max() < k:
        raise ValueError(f"{path} has only {truth['rank'].max()} neighbours per query, k = {k}")
    return truth[truth["rank"] <= k]


def calibrate_threshold(truth: pd.DataFrame, calibration_ids, quantile: float, k: int = K) -> float:
    """Distance threshold for the join: a quantile of the calibration queries' k-th distance."""
    kth = truth[(truth["rank"] == k) & truth["query_id"].isin(calibration_ids)]["distance"]
    if kth.empty:
        raise ValueError("no calibration queries in the ground truth")
    return float(np.quantile(kth.to_numpy(), quantile))


def recall_ceiling(truth: pd.DataFrame, evaluation_ids, threshold: float, k: int = K) -> float:
    """Best Recall@k any join with this threshold can reach: true neighbours within it."""
    t = truth[truth["query_id"].isin(evaluation_ids)]
    return float((t["distance"] <= threshold).sum() / (k * t["query_id"].nunique()))


def recall_at_k(found: dict, truth: pd.DataFrame, query_ids, k: int = K) -> float:
    """Mean over queries of |found top k ∩ true top k| / k (a query with nothing found counts 0).

    found holds each query's ids by rank; only its first k count.
    """
    true_sets = truth[truth["rank"] <= k].groupby("query_id")["vector_id"].apply(set).to_dict()
    return float(np.mean([len(true_sets[int(q)] & set(found.get(int(q), [])[:k])) / k for q in query_ids]))


RECALL_AT = (1, 5, 10)


def recalls(found: dict, truth: pd.DataFrame, query_ids, k: int = K) -> dict:
    """Recall@1, @5 and @k: with near-equal distances around rank k, @10 alone can hide misses at the top."""
    return {str(j): recall_at_k(found, truth, query_ids, j) for j in sorted({*RECALL_AT, k}) if j <= k}


def top_k(pairs, k: int = K):
    """The shared top-k step: (query_id, vector_id, distance) -> the k nearest per query."""
    from pyspark.sql import Window, functions as F

    order = Window.partitionBy("query_id").orderBy("distance", "vector_id")
    return pairs.withColumn("rank", F.row_number().over(order)).where(F.col("rank") <= k)


def exact_pairs(spark, vectors, query_ids: np.ndarray, queries: np.ndarray, k: int = K):
    """Exact candidate pairs: each partition's own k nearest vectors for every query.

    vectors: DataFrame (id long, features array<float>) of L2-normalised vectors, so
    |a - b| = sqrt(2 - 2 a.b). The global top k is among the partitions' top k.
    """
    shared = spark.sparkContext.broadcast((np.asarray(query_ids, np.int64), np.asarray(queries, np.float64)))

    def per_partition(batches):
        ids, q = shared.value
        for pdf in batches:
            if pdf.empty:
                continue
            x = np.stack(pdf["features"].to_numpy()).astype(np.float64)
            d = np.sqrt(np.maximum(2.0 - 2.0 * (q @ x.T), 0.0))
            keep = min(k, d.shape[1])
            part = np.argpartition(d, keep - 1, axis=1)[:, :keep]
            yield pd.DataFrame({"query_id": np.repeat(ids, keep),
                                "vector_id": pdf["id"].to_numpy()[part].ravel(),
                                "distance": np.take_along_axis(d, part, 1).ravel()})

    return vectors.mapInPandas(per_partition, "query_id long, vector_id long, distance double")


def sql_pairs(spark, vectors, query_ids: np.ndarray, queries: np.ndarray, threshold: float):
    """Exact pairs with plain Spark SQL: every (query, vector) pair, filtered by the threshold.

    The naive baseline: a cross join with the distance as a SQL expression, no numpy. It
    filters by the same threshold as approxSimilarityJoin, so it is an exact similarity join
    that differs from LSH only in checking every pair instead of the candidates.
    """
    from pyspark.sql import functions as F

    qdf = spark.createDataFrame([(int(i), [float(v) for v in row]) for i, row in zip(query_ids, queries)],
                                "query_id long, q array<double>")
    sq = F.aggregate(F.zip_with("features", "q", lambda a, b: (a.cast("double") - b) * (a.cast("double") - b)),
                     F.lit(0.0), lambda acc, v: acc + v)
    return (vectors.crossJoin(F.broadcast(qdf))
            .select("query_id", F.col("id").alias("vector_id"), F.sqrt(sq).alias("distance"))
            .where(F.col("distance") <= threshold))


def lsh_pairs(model, hashed_queries, hashed_vectors, threshold: float):
    """approxSimilarityJoin pairs as (query_id, vector_id, distance)."""
    from pyspark.sql import functions as F

    return (model.approxSimilarityJoin(hashed_queries, hashed_vectors, threshold, distCol="distance")
            .select(F.col("datasetA.id").alias("query_id"), F.col("datasetB.id").alias("vector_id"), "distance"))


def collect_top_k(pairs, k: int = K) -> dict:
    """Run the top-k step and return {query_id: [vector ids by rank]}."""
    out: dict = {}
    for r in top_k(pairs, k).orderBy("query_id", "rank").select("query_id", "vector_id").collect():
        out.setdefault(r.query_id, []).append(r.vector_id)
    return out


def timed_runs(fn, runs: int, warmup: int = 1) -> tuple[list[float], object]:
    """Seconds for each of `runs` calls after `warmup` untimed ones, and the last result."""
    result = None
    for _ in range(warmup):
        result = fn()
    seconds = []
    for _ in range(runs):
        t0 = time.perf_counter()
        result = fn()
        seconds.append(time.perf_counter() - t0)
    return seconds, result


def batch_summary(seconds: list[float], n_queries: int) -> dict:
    return {"runs_s": [round(s, 2) for s in seconds],
            "median_batch_s": round(statistics.median(seconds), 2),
            "per_query_ms": round(1000 * statistics.median(seconds) / n_queries, 1)}


def cached_mb(spark) -> dict:
    """How much of everything cached sits in memory and how much spilled to disk."""
    infos = spark.sparkContext._jsc.sc().getRDDStorageInfo()
    return {"memory": round(sum(i.memSize() for i in infos) / 2**20), "disk": round(sum(i.diskSize() for i in infos) / 2**20)}


def run_info(args, spark, runs: int, warmup: int, cached: str, load_s: float) -> dict:
    """How one entry was measured: entries can come from separate invocations."""
    return {"date": datetime.date.today().isoformat(), "runs": runs, "warmup_runs": warmup,
            "statistic": "median", "cached": cached, "load_and_cache_s": round(load_s, 1),
            "driver_memory": args.driver_memory, "partitions": args.partitions, "spark": spark.version,
            "numpy": np.__version__, "cores": os.cpu_count(), "os": platform.platform(),
            "master": spark.sparkContext.master}


def main() -> None:
    ap = argparse.ArgumentParser(description="Exact search vs BucketedRandomProjectionLSH in Spark.")
    ap.add_argument("--data", type=Path, default=DATA)
    ap.add_argument("--out", type=Path, default=RESULTS / "lsh.json")
    ap.add_argument("--k", type=int, default=K)
    ap.add_argument("--calibration", type=int, default=200, help="queries that set the threshold")
    ap.add_argument("--evaluation", type=int, default=200, help="queries in the timed batch")
    ap.add_argument("--quantile", type=float, default=0.99, help="of the calibration k-th distances")
    ap.add_argument("--bucket-lengths", type=float, nargs="+",
                    help=f"every bucketLength with every table count replaces the measured grid {DEFAULT_GRID}; "
                         f"default {BUCKET_LENGTHS} when only --hash-tables is given")
    ap.add_argument("--hash-tables", type=int, nargs="+",
                    help=f"table counts for that grid; default {NUM_HASH_TABLES} when only --bucket-lengths is given")
    ap.add_argument("--runs", type=int, default=5, help="timed runs per setting (median reported)")
    ap.add_argument("--single", type=int, default=20, help="single approxNearestNeighbors calls (0 = skip)")
    ap.add_argument("--partitions", type=int, default=2 * (os.cpu_count() or 4))
    ap.add_argument("--driver-memory", default="4g")
    ap.add_argument("--skip-exact", action="store_true", help="keep the exact baseline already in --out")
    ap.add_argument("--sql-runs", type=int, default=0,
                    help="timed runs of the plain SQL exact join (slow; 0 = keep the one in --out)")
    ap.add_argument("--no-lsh", action="store_true", help="measure only the baselines")
    ap.add_argument("--recall-only", action="store_true",
                    help="one untimed LSH join per setting: add recall_at to its entry in --out, keep its timings")
    args = ap.parse_args()
    if args.recall_only:
        args.skip_exact = True
    k = args.k

    # The data the ground truth was computed from, checked by content hash.
    gt_meta = json.loads((args.data / "ground_truth.meta.json").read_text())
    query_ids, queries = load_matrix(args.data / "queries.parquet")
    if content_sha256(query_ids, queries) != gt_meta["queries_content_sha256"]:
        raise SystemExit("queries.parquet is not the data the ground truth was computed from")
    vector_ids, vectors_np = load_matrix(args.data / "vectors.parquet")
    if content_sha256(vector_ids, vectors_np) != gt_meta["vectors_content_sha256"]:
        raise SystemExit("vectors.parquet is not the data the ground truth was computed from")
    del vector_ids, vectors_np
    truth = load_truth(args.data / "ground_truth.parquet", k)

    cal, ev = split_queries(query_ids, args.calibration, args.evaluation)
    cal_ids, ev_ids, ev_queries = query_ids[cal], query_ids[ev], queries[ev]
    threshold = calibrate_threshold(truth, cal_ids, args.quantile, k)
    ev_truth = truth[truth["query_id"].isin(ev_ids)]

    # Settings can be measured in several invocations; they merge into one file when
    # everything that defines the comparison is the same.
    setup = {
        "k": k, "dim": int(queries.shape[1]),
        "data": {"vectors_content_sha256": gt_meta["vectors_content_sha256"],
                 "queries_content_sha256": gt_meta["queries_content_sha256"]},
        "queries": {"calibration": len(cal_ids), "evaluation": len(ev_ids), "split_seed": SEED,
                    "evaluation_ids": [int(i) for i in ev_ids]},
        "threshold": {"quantile_of_calibration_kth_distance": args.quantile, "value": round(threshold, 4),
                      "recall_ceiling": recall_ceiling(ev_truth, ev_ids, threshold, k)},
    }
    previous = json.loads(args.out.read_text()) if args.out.exists() else None
    if previous and any(previous.get(key) != value for key, value in setup.items()):
        previous = None  # a different comparison: start a new file
    if args.skip_exact and not (previous and previous.get("exact")):
        raise SystemExit(f"--skip-exact needs a matching exact baseline in {args.out}")

    from pyspark.ml.feature import BucketedRandomProjectionLSH
    from pyspark.ml.functions import array_to_vector
    from pyspark.ml.linalg import Vectors

    from .session import get_spark

    spark = get_spark("lsh-benchmark", driver_memory=args.driver_memory)
    spark.sparkContext.setLogLevel("ERROR")
    spark.conf.set("spark.sql.shuffle.partitions", str(args.partitions))

    t0 = time.perf_counter()
    vectors = spark.read.parquet(str(args.data / "vectors.parquet")).select("id", "features") \
        .repartition(args.partitions).cache()
    n_vectors = vectors.count()
    load_s = time.perf_counter() - t0

    # Exact baseline, same batch and the same top-k step.
    if args.skip_exact:
        exact = previous["exact"]
    else:
        seconds, found = timed_runs(lambda: collect_top_k(exact_pairs(spark, vectors, ev_ids, ev_queries, k), k),
                                    args.runs)
        exact = {"method": "batched exact join: numpy matrix product per partition, local top k",
                 **batch_summary(seconds, len(ev_ids)), "recall_at_k": recall_at_k(found, ev_truth, ev_ids, k),
                 "recall_at": recalls(found, ev_truth, ev_ids, k),
                 "run": run_info(args, spark, args.runs, 1, "vectors", load_s)}
        print("exact", json.dumps(exact), flush=True)

    # The naive exact baseline: plain SQL, every pair, same threshold and top-k step. About
    # 6 minutes a run (200 queries). A deliberate exception to rule 26's 5 runs: 3 runs and
    # no warm-up (the vectors are already cached); its runs differ by under 1%.
    if args.sql_runs:
        seconds, found = timed_runs(
            lambda: collect_top_k(sql_pairs(spark, vectors, ev_ids, ev_queries, threshold), k),
            args.sql_runs, warmup=0)
        exact_sql = {"method": "plain SQL cross join, distance by zip_with/aggregate, threshold, same top-k step",
                     "warmup_runs": 0, **batch_summary(seconds, len(ev_ids)),
                     "recall_at_k": recall_at_k(found, ev_truth, ev_ids, k),
                     "recall_at": recalls(found, ev_truth, ev_ids, k),
                     "run": run_info(args, spark, args.sql_runs, 0, "vectors", load_s)}
        print("exact_sql", json.dumps(exact_sql), flush=True)
    else:
        exact_sql = (previous or {}).get("exact_sql")

    # Only the hashed copy is needed while LSH is timed. Releasing the plain copy keeps the
    # cache well inside a 4 GB driver, so nothing spills to disk (cache_mb records it).
    baselines_here = not args.skip_exact or args.sql_runs

    query_df = spark.createDataFrame([(int(i), [float(v) for v in row]) for i, row in zip(ev_ids, ev_queries)],
                                     "id long, features array<double>")
    as_vec = lambda df: df.select("id", array_to_vector("features").alias("v"))
    settings = []
    if args.bucket_lengths or args.hash_tables:
        grid = [(b, t) for b in (args.bucket_lengths or BUCKET_LENGTHS) for t in (args.hash_tables or NUM_HASH_TABLES)]
    else:
        grid = list(DEFAULT_GRID)
    if args.no_lsh:
        grid = []
    for bucket_length, tables in grid:
        vectors.cache().count()  # cached again if a previous setting released it (not timed)
        t0 = time.perf_counter()
        model = BucketedRandomProjectionLSH(inputCol="v", outputCol="hashes", bucketLength=bucket_length,
                                            numHashTables=tables, seed=SEED).fit(as_vec(vectors))
        hashed = model.transform(as_vec(vectors)).cache()
        hashed.count()
        build_s = time.perf_counter() - t0
        hashed_q = model.transform(as_vec(query_df)).cache()
        hashed_q.count()
        if not baselines_here:
            vectors.unpersist(blocking=True)
        cache = cached_mb(spark)

        if args.recall_only:
            old = next((e for e in (previous or {}).get("lsh", [])
                        if (e["bucket_length"], e["num_hash_tables"]) == (bucket_length, tables)), None)
            if old is None:
                raise SystemExit(f"--recall-only: no timed entry for {bucket_length} x {tables} in {args.out}")
            found = collect_top_k(lsh_pairs(model, hashed_q, hashed, threshold), k)
            entry = {**old, "recall_at": recalls(found, ev_truth, ev_ids, k)}
            if abs(entry["recall_at"][str(k)] - old["recall_at_k"]) > 1e-9:  # same seed, same answer
                raise SystemExit(f"{bucket_length} x {tables}: recall differs from the timed run")
            hashed.unpersist()
            hashed_q.unpersist()
            settings.append(entry)
            print("lsh", json.dumps(entry["recall_at"]), bucket_length, tables, flush=True)
            continue

        seconds, found = timed_runs(lambda: collect_top_k(lsh_pairs(model, hashed_q, hashed, threshold), k),
                                    args.runs)
        entry = {"bucket_length": bucket_length, "num_hash_tables": tables, "build_s": round(build_s, 1),
                 **batch_summary(seconds, len(ev_ids)),
                 "recall_at_k": recall_at_k(found, ev_truth, ev_ids, k),
                 "recall_at": recalls(found, ev_truth, ev_ids, k),
                 "queries_with_fewer_than_k": int(sum(len(found.get(int(q), ())) < k for q in ev_ids)),
                 "cache_mb": cache,
                 "run": run_info(args, spark, args.runs, 1, "hashed vectors only" if not baselines_here
                                 else "hashed and plain vectors", load_s)}

        if args.single:
            single_ids, single_q = ev_ids[:args.single], ev_queries[:args.single]
            call = lambda q: [r.id for r in model.approxNearestNeighbors(hashed, Vectors.dense(q), k)
                              .select("id").collect()]
            call(single_q[0])  # warm-up
            times, single_found = [], {}
            for qid, q in zip(single_ids, single_q):
                t1 = time.perf_counter()
                single_found[int(qid)] = call(q)
                times.append(time.perf_counter() - t1)
            entry["single_query"] = {
                "calls": len(times), "includes_job_overhead": True,
                "p50_ms": round(1000 * float(np.percentile(times, 50)), 1),
                "p95_ms": round(1000 * float(np.percentile(times, 95)), 1),
                "recall_at_k": recall_at_k(single_found, ev_truth, single_ids, k),
                "recall_at": recalls(single_found, ev_truth, single_ids, k)}

        hashed.unpersist()
        hashed_q.unpersist()
        settings.append(entry)
        print("lsh", json.dumps(entry), flush=True)

    # Merge with settings measured before; a re-measured setting replaces the old entry.
    key = lambda e: (e["bucket_length"], e["num_hash_tables"])
    merged = {key(e): e for e in (previous or {}).get("lsh", [])}
    merged.update({key(e): e for e in settings})
    result = {
        **setup, "vectors": n_vectors,
        "note": "entries may come from separate invocations (same data, split and threshold); "
                "each records how it was measured under 'run'",
        "exact": exact,
        "exact_sql": exact_sql,
        "lsh": [merged[kk] for kk in sorted(merged)],
    }
    spark.stop()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
