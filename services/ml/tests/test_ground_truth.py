import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from smarthelix_ml.ground_truth import content_sha256, exact_top_k, load_matrix, spark_top_k


def brute_force(x, ids, q, k):
    """Reference: full float64 sort of every distance, ties by id."""
    d = np.sqrt(((q[:, None, :].astype(np.float64) - x[None, :, :].astype(np.float64)) ** 2).sum(-1))
    order = np.lexsort((np.broadcast_to(ids, d.shape), d), axis=1)[:, :k + 1]
    return np.take_along_axis(np.broadcast_to(ids, d.shape), order, 1), np.take_along_axis(d, order, 1)


def unit(rng, n, dim):
    m = rng.standard_normal((n, dim)).astype(np.float32)
    return m / np.linalg.norm(m, axis=1, keepdims=True)


@pytest.mark.parametrize("chunk", [7, 50, 10_000])  # chunk boundaries must not change the answer
def test_matches_a_full_sort_whatever_the_chunk_size(chunk):
    rng = np.random.default_rng(1)
    x, q = unit(rng, 300, 16), unit(rng, 20, 16)
    ids = np.arange(1000, 1300, dtype=np.int64)
    got_ids, got_d = exact_top_k(x, ids, q, k=10, chunk=chunk)
    ref_ids, ref_d = brute_force(x, ids, q, 10)
    assert np.array_equal(got_ids, ref_ids)
    assert np.allclose(got_d, ref_d, atol=1e-12)
    assert got_ids.shape == (20, 11)          # k + 1, to measure the gap after rank k


def test_ties_are_broken_by_id():
    x = np.array([[1, 0], [1, 0], [0, 1], [1, 0]], dtype=np.float32)   # three identical vectors
    ids = np.array([30, 10, 99, 20], dtype=np.int64)
    got, _ = exact_top_k(x, ids, np.array([[1, 0]], dtype=np.float32), k=2, chunk=2)
    assert got[0].tolist() == [10, 20, 30]


def test_rejects_bad_k_and_dimension_mismatch():
    x = np.zeros((5, 3), dtype=np.float32)
    with pytest.raises(ValueError):
        exact_top_k(x, np.arange(5), np.zeros((1, 3), np.float32), k=5)   # needs k + 1 <= n
    with pytest.raises(ValueError, match="dimension"):
        exact_top_k(x, np.arange(5), np.zeros((1, 4), np.float32), k=2)


@pytest.mark.parametrize("fixed", [True, False])  # the generator writes fixed-size lists
def test_load_matrix_reads_both_list_types(tmp_path, fixed):
    m = np.arange(12, dtype=np.float32).reshape(4, 3)
    values = pa.array(m.ravel(), pa.float32())
    feats = pa.FixedSizeListArray.from_arrays(values, 3) if fixed else pa.ListArray.from_arrays(
        pa.array([0, 3, 6, 9, 12], pa.int32()), values)
    pq.write_table(pa.table({"id": pa.array([5, 6, 7, 8], pa.int64()), "features": feats}), tmp_path / "v.parquet")
    ids, got = load_matrix(tmp_path / "v.parquet")
    assert ids.tolist() == [5, 6, 7, 8] and np.array_equal(got, m) and got.dtype == np.float32


def test_load_matrix_rejects_ragged_vectors(tmp_path):
    feats = pa.ListArray.from_arrays(pa.array([0, 2, 5], pa.int32()), pa.array([1, 2, 3, 4, 5], pa.float32()))
    pq.write_table(pa.table({"id": pa.array([1, 2], pa.int64()), "features": feats}), tmp_path / "v.parquet")
    with pytest.raises(ValueError, match="different lengths"):
        load_matrix(tmp_path / "v.parquet")


def test_spark_gives_the_same_top_k_as_numpy(spark, tmp_path):
    rng = np.random.default_rng(3)
    x, q = unit(rng, 400, 8), unit(rng, 3, 8)
    ids = np.arange(400, dtype=np.int64)
    pq.write_table(pa.table({"id": ids, "features": pa.FixedSizeListArray.from_arrays(pa.array(x.ravel()), 8)}),
                   tmp_path / "vectors.parquet")
    expected, _ = exact_top_k(x, ids, q, k=10)
    got = spark_top_k(spark, tmp_path / "vectors.parquet", [0, 1, 2], q, k=10)
    assert all(got[i] == expected[i, :10].tolist() for i in range(3))


def test_content_hash_ignores_how_the_file_was_written(tmp_path):
    rng = np.random.default_rng(5)
    x = unit(rng, 500, 8)
    table = pa.table({"id": np.arange(500, dtype=np.int64), "features": pa.FixedSizeListArray.from_arrays(pa.array(x.ravel()), 8)})
    pq.write_table(table, tmp_path / "a.parquet", compression="snappy")
    pq.write_table(table, tmp_path / "b.parquet", compression="zstd", row_group_size=100)
    assert (tmp_path / "a.parquet").read_bytes() != (tmp_path / "b.parquet").read_bytes()   # files differ
    assert content_sha256(*load_matrix(tmp_path / "a.parquet")) == content_sha256(*load_matrix(tmp_path / "b.parquet"))


def test_content_hash_changes_with_the_data():
    ids, m = np.arange(3, dtype=np.int64), np.zeros((3, 2), np.float32)
    base = content_sha256(ids, m)
    m2 = m.copy(); m2[1, 1] = 1e-7
    assert content_sha256(ids, m2) != base                       # one value
    assert content_sha256(ids[::-1].copy(), m) != base           # the ids
    assert content_sha256(np.arange(2, dtype=np.int64), np.zeros((2, 3), np.float32)) != base  # the shape
