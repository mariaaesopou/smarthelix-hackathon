"""Generate clustered, L2-normalised vectors for the LSH benchmark (Role 1, day 7).

Output, both Parquet with columns  id (int64), cluster (int32), features (list<float32>[dim]):
- vectors.parquet: the indexed data (default 1M rows)
- queries.parquet: held-out query vectors from the same clusters, NOT in vectors.parquet
  (architecture.md decision 25: otherwise every query finds itself at distance 0 and
  recall is inflated). Their ids start at 0 and are a separate id space.
Read them in Spark and turn `features` into a Vector with
`pyspark.ml.functions.array_to_vector`.

Why these choices (the design decisions, so the report can cite them):
- Dense Gaussian clusters, not text -> TF-IDF. The benchmark needs controllable
  structure and a known ground truth; LSH (BucketedRandomProjectionLSH) works on
  Euclidean vectors. These vectors do NOT come from the real TF-IDF pipeline: say so.
- Mixed spread. Each cluster gets its own noise level, from tight to loose, and
  clusters sit in super-groups so some overlap. With identical tight, far-apart
  clusters LSH recall is ~100% at any setting and the recall-vs-parameters charts are
  flat. Overlap puts true neighbours in other clusters, which is where LSH loses recall.
- 128 dimensions, float32: about 0.5 GB for 1M vectors (fits local-mode Spark), and the
  classic ANN benchmark width, so the numbers are comparable to the literature.
- L2-normalised, so |a-b|^2 = 2 - 2cos(a,b): Euclidean LSH ranks like cosine.
- Written in chunks, so memory stays bounded whatever --n is.
- Deterministic: the same --seed and arguments give the same files.

Usage:
    python benchmarks/generate/generate_benchmark_vectors.py            # 1M vectors
    python benchmarks/generate/generate_benchmark_vectors.py --n 20000 --out small/vectors.parquet
Needs numpy and pyarrow (e.g. `uv run --with numpy --with pyarrow python ...`).
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "data" / "benchmark" / "vectors.parquet"  # git-ignored
MIX = (0.85, 0.53)  # weight of the group direction and of the cluster's own: sets the overlap


def normalise(m: np.ndarray) -> np.ndarray:
    return m / np.linalg.norm(m, axis=1, keepdims=True)


def make_clusters(rng, k, dim, groups, spread_range):
    """Cluster centres on the unit sphere, their noise levels and their sizes."""
    group_dirs = normalise(rng.standard_normal((groups, dim)))
    own = normalise(rng.standard_normal((k, dim)))
    group_of = rng.integers(0, groups, size=k)
    # 0.85 shared + 0.53 own: centres in one group have cosine ~0.7, so their clouds overlap.
    centres = normalise(MIX[0] * group_dirs[group_of] + MIX[1] * own)
    # s = length of the noise vector relative to the unit centre: 0.3 tight, 1.2 very loose.
    s = rng.uniform(*spread_range, size=k)
    sigma = s / np.sqrt(dim)  # per-coordinate std giving that noise length
    # Uneven sizes: a few big clusters, many small.
    weights = rng.dirichlet(np.full(k, 1.5))
    return centres, sigma, weights


def sample(rng, labels, centres, sigma, dim):
    """Vectors for the given cluster labels: centre plus noise, L2-normalised, float32."""
    noise = rng.standard_normal((len(labels), dim)) * sigma[labels, None]
    return normalise(centres[labels] + noise).astype(np.float32)


def table(ids, labels, vectors, dim, schema):
    return pa.table({
        "id": ids,
        "cluster": labels,
        "features": pa.FixedSizeListArray.from_arrays(pa.array(vectors.ravel(), pa.float32()), dim),
    }, schema=schema)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--n", type=int, default=1_000_000, help="number of vectors")
    ap.add_argument("--dim", type=int, default=128)
    ap.add_argument("--clusters", type=int, default=100)
    ap.add_argument("--groups", type=int, default=10, help="super-groups; cluster overlap")
    ap.add_argument("--spread", type=float, nargs=2, default=(0.3, 1.2),
                    metavar=("MIN", "MAX"), help="noise length relative to the centre")
    ap.add_argument("--queries", type=int, default=200, help="held-out query vectors (0 = none)")
    ap.add_argument("--chunk", type=int, default=50_000)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    rng = np.random.default_rng(args.seed)
    centres, sigma, weights = make_clusters(
        rng, args.clusters, args.dim, args.groups, tuple(args.spread))
    sizes = rng.multinomial(args.n, weights)
    labels = np.repeat(np.arange(args.clusters, dtype=np.int32), sizes)
    labels = labels[rng.permutation(args.n)]  # shuffle: no ordering by cluster

    schema = pa.schema([("id", pa.int64()), ("cluster", pa.int32()),
                        ("features", pa.list_(pa.float32(), args.dim))])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with pq.ParquetWriter(args.out, schema, compression="snappy") as w:
        for start in range(0, args.n, args.chunk):
            lab = labels[start:start + args.chunk]
            vec = sample(rng, lab, centres, sigma, args.dim)
            ids = np.arange(start, start + len(lab), dtype=np.int64)
            w.write_table(table(ids, lab, vec, args.dim, schema))

    # Drawn after the data, so adding or changing --queries never changes vectors.parquet.
    # Same cluster weights as the data: queries are as uneven as the data they search.
    if args.queries:
        qlab = rng.choice(args.clusters, size=args.queries, p=weights).astype(np.int32)
        qvec = sample(rng, qlab, centres, sigma, args.dim)
        pq.write_table(table(np.arange(args.queries, dtype=np.int64), qlab, qvec, args.dim, schema),
                       args.out.with_name("queries.parquet"), compression="snappy")

    meta = {"n": args.n, "dim": args.dim, "clusters": args.clusters, "groups": args.groups,
            "spread": list(args.spread), "mix": list(MIX), "seed": args.seed,
            "queries": args.queries,
            "cluster_sizes": {"min": int(sizes.min()), "max": int(sizes.max())}}
    args.out.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta))


if __name__ == "__main__":
    main()
