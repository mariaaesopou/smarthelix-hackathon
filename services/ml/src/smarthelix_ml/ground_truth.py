"""Exact top-k ground truth for the LSH benchmark (guide, Role 2, day 8).

    python -m smarthelix_ml.ground_truth          (from services/ml/src; data from
                                                   benchmarks/generate/generate_benchmark_vectors.py)

Reads data/benchmark/vectors.parquet and queries.parquet and writes, next to them:
- ground_truth.parquet: query_id, rank (1..k), vector_id, distance  (the exact top-k)
- ground_truth.meta.json: what it was computed from and how long it took
and copies the meta to benchmarks/results/ground_truth.json (small, committed).

Why these choices:
- Exact brute force in numpy, not Spark: the ground truth is the answer key LSH is graded
  against, so it is computed independently of the system under test (standard practice in
  ANN benchmarks). The timed exact search in Spark, the baseline LSH is compared with, is
  part of the benchmark itself (day 8-9). A few queries are also recomputed in Spark
  (--check-spark) and must give the same neighbours.
- Euclidean distance in float64. The vectors are L2-normalised, so it ranks like cosine
  (|a-b|^2 = 2 - 2 cos), and it is what BucketedRandomProjectionLSH measures. float64
  avoids rounding swapping two nearly equal neighbours.
- Chunks of the 1M vectors, so memory stays around 200 MB whatever the size.
- Content hashes of the decoded vectors and queries (not of the Parquet files, which record
  the writing library's version), so anyone can check they have the same data.
- Ties broken by vector id, so every run gives the same answer. The (k+1)-th neighbour is
  kept to measure the gap after rank k: a near-zero gap means the top k is ambiguous.
- 1,000 queries (the plan's 500-1,000): the benchmark needs separate calibration queries
  for the LSH distance threshold and evaluation queries for recall (architecture rule 26),
  so day 9 can split them without regenerating anything.
"""

import argparse
import hashlib
import json
import shutil
import time
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

REPO = Path(__file__).resolve().parents[4]
DATA = REPO / "data" / "benchmark"  # git-ignored
RESULTS = REPO / "benchmarks" / "results"
K = 10
CHUNK = 20_000
TIE_GAP = 1e-9  # distances closer than this at rank k / k+1 count as a tie


def load_matrix(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Parquet with columns id and features (a list of floats) -> (ids int64, matrix float32)."""
    table = pq.read_table(path, columns=["id", "features"])
    ids = table.column("id").to_numpy()
    feats = table.column("features").combine_chunks()
    if len(ids) == 0:
        raise ValueError(f"{path} has no rows")
    flat = feats.flatten().to_numpy(zero_copy_only=False)
    if len(flat) % len(ids):
        raise ValueError(f"{path}: vectors of different lengths")
    dim = len(flat) // len(ids)
    if pa.types.is_list(feats.type) and not np.all(np.diff(feats.offsets.to_numpy()) == dim):
        raise ValueError(f"{path}: vectors of different lengths")
    return ids.astype(np.int64), flat.reshape(len(ids), dim).astype(np.float32, copy=False)


def exact_top_k(vectors: np.ndarray, vector_ids: np.ndarray, queries: np.ndarray, k: int = K,
                chunk: int = CHUNK) -> tuple[np.ndarray, np.ndarray]:
    """Exact k+1 nearest vectors (Euclidean, float64) for every query.

    Returns (ids, distances), both of shape (queries, k+1), sorted by distance then id.
    """
    if k < 1 or k + 1 > len(vectors):
        raise ValueError(f"k must be between 1 and {len(vectors) - 1}")
    if vectors.shape[1] != queries.shape[1]:
        raise ValueError(f"dimension mismatch: vectors {vectors.shape[1]}, queries {queries.shape[1]}")
    keep = k + 1
    q = queries.astype(np.float64)
    q_sq = (q * q).sum(axis=1)[:, None]
    best_d2 = np.full((len(q), 0), np.inf)
    best_id = np.empty((len(q), 0), dtype=np.int64)

    for start in range(0, len(vectors), chunk):
        x = vectors[start:start + chunk].astype(np.float64)
        d2 = np.maximum(q_sq + (x * x).sum(axis=1)[None, :] - 2.0 * (q @ x.T), 0.0)
        ids = np.broadcast_to(vector_ids[start:start + chunk], d2.shape)
        if d2.shape[1] > keep:  # keep only this chunk's candidates
            part = np.argpartition(d2, keep - 1, axis=1)[:, :keep]
            d2, ids = np.take_along_axis(d2, part, 1), np.take_along_axis(ids, part, 1)
        best_d2 = np.concatenate([best_d2, d2], axis=1)
        best_id = np.concatenate([best_id, ids], axis=1)
        order = np.lexsort((best_id, best_d2), axis=1)[:, :keep]  # by distance, then id
        best_d2, best_id = np.take_along_axis(best_d2, order, 1), np.take_along_axis(best_id, order, 1)

    return best_id, np.sqrt(best_d2)


def spark_top_k(spark, vectors_path: Path, query_ids: list[int], queries: np.ndarray, k: int = K) -> dict:
    """The same top k for a few queries, computed in Spark from the Parquet file (a cross-check)."""
    from pyspark.sql import Window, functions as F

    vec = spark.read.parquet(str(vectors_path)).select(F.col("id").alias("vector_id"), F.col("features").alias("x"))
    qdf = spark.createDataFrame([(int(i), [float(v) for v in row]) for i, row in zip(query_ids, queries)],
                                "query_id long, q array<double>")
    d2 = F.aggregate(F.zip_with("x", "q", lambda a, b: (a.cast("double") - b) * (a.cast("double") - b)),
                     F.lit(0.0), lambda acc, v: acc + v)
    order = Window.partitionBy("query_id").orderBy("d2", "vector_id")
    rows = (vec.crossJoin(F.broadcast(qdf)).select("query_id", "vector_id", d2.alias("d2"))
            .withColumn("rank", F.row_number().over(order)).where(F.col("rank") <= k)
            .orderBy("query_id", "rank").collect())
    out: dict = {}
    for r in rows:
        out.setdefault(r.query_id, []).append(r.vector_id)
    return out


def content_sha256(ids: np.ndarray, matrix: np.ndarray) -> str:
    """SHA-256 of the decoded data: shape, ids (int64) and values (float32), little-endian.

    Not the file's bytes: a Parquet file records the library version that wrote it and its
    encoding can change between versions, so the same vectors give a different file hash on
    another pyarrow. This hash depends only on the data.
    """
    h = hashlib.sha256()
    h.update(np.asarray(matrix.shape, dtype="<i8").tobytes())
    h.update(np.ascontiguousarray(ids, dtype="<i8").tobytes())
    h.update(np.ascontiguousarray(matrix, dtype="<f4").tobytes())
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description="Exact top-k ground truth for the LSH benchmark.")
    ap.add_argument("--data", type=Path, default=DATA)
    ap.add_argument("--k", type=int, default=K)
    ap.add_argument("--chunk", type=int, default=CHUNK)
    ap.add_argument("--check-spark", type=int, default=5, help="queries to recompute in Spark (0 = skip)")
    args = ap.parse_args()

    vectors_path, queries_path = args.data / "vectors.parquet", args.data / "queries.parquet"
    started = time.perf_counter()
    vector_ids, vectors = load_matrix(vectors_path)
    query_ids, queries = load_matrix(queries_path)
    loaded = time.perf_counter()
    ids, dist = exact_top_k(vectors, vector_ids, queries, args.k, args.chunk)
    computed = time.perf_counter()

    k = args.k
    rows = pa.table({
        "query_id": np.repeat(query_ids, k),
        "rank": np.tile(np.arange(1, k + 1, dtype=np.int32), len(query_ids)),
        "vector_id": ids[:, :k].ravel(),
        "distance": dist[:, :k].ravel(),
    })
    pq.write_table(rows, args.data / "ground_truth.parquet")

    gap = dist[:, k] - dist[:, k - 1]
    generator = json.loads((args.data / "vectors.meta.json").read_text()) \
        if (args.data / "vectors.meta.json").exists() else None
    meta = {
        "k": k, "vectors": len(vectors), "queries": len(queries), "dim": vectors.shape[1],
        "distance": "euclidean (float64); vectors are L2-normalised, so it ranks like cosine",
        # Hashes of the decoded data, not of the files, so they reproduce on any pyarrow.
        "vectors_content_sha256": content_sha256(vector_ids, vectors),
        "queries_content_sha256": content_sha256(query_ids, queries),
        "versions": {"numpy": np.__version__, "pyarrow": pa.__version__},
        "generator": generator,
        "seconds": {"load": round(loaded - started, 1), "exact_top_k": round(computed - loaded, 1)},
        "distance_at_rank_1": {"median": float(np.median(dist[:, 0])), "max": float(dist[:, 0].max())},
        "distance_at_rank_k": {"median": float(np.median(dist[:, k - 1])), "max": float(dist[:, k - 1].max())},
        "gap_after_rank_k": {"median": float(np.median(gap)), "min": float(gap.min()),
                             "ties": int((gap < TIE_GAP).sum())},
    }

    if args.check_spark:
        from .session import get_spark

        spark = get_spark("ground-truth-check", driver_memory="4g")
        spark.sparkContext.setLogLevel("ERROR")
        n = min(args.check_spark, len(queries))
        t0 = time.perf_counter()
        got = spark_top_k(spark, vectors_path, [int(i) for i in query_ids[:n]], queries[:n], k)
        spark.stop()
        agree = sum(got.get(int(q), []) == [int(v) for v in ids[i, :k]] for i, q in enumerate(query_ids[:n]))
        meta["spark_check"] = {"queries": n, "identical_top_k": agree, "seconds": round(time.perf_counter() - t0, 1)}
        if agree != n:
            raise SystemExit(f"Spark and numpy disagree on {n - agree} of {n} queries: {meta['spark_check']}")

    text = json.dumps(meta, indent=2)
    (args.data / "ground_truth.meta.json").write_text(text)
    RESULTS.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.data / "ground_truth.meta.json", RESULTS / "ground_truth.json")
    print(text)


if __name__ == "__main__":
    main()
