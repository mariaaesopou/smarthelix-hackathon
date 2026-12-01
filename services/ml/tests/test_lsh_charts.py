import pytest

from smarthelix_ml.lsh_charts import _free_offset, _ms_label, _spread, _subtitle, chart_data, grid, recall_vs_time


def result():
    entry = lambda b, t, ms, r: {"bucket_length": b, "num_hash_tables": t, "per_query_ms": ms, "recall_at_k": r}
    return {"k": 10, "vectors": 1000, "queries": {"evaluation": 20}, "threshold": {"recall_ceiling": 0.99},
            "exact": {"per_query_ms": 80.0, "recall_at_k": 1.0},
            "exact_sql": {"per_query_ms": 1800.0, "recall_at_k": 0.99},
            "lsh": [entry(0.1, 2, 240.0, 0.78), entry(0.02, 2, 97.0, 0.26), entry(0.02, 1, 33.0, 0.15),
                    entry(0.1, 1, 200.0, 0.56)]}


def test_chart_data_groups_by_bucket_length_in_table_order():
    data = chart_data(result())
    assert list(data["series"]) == [0.02, 0.1]
    assert [p["tables"] for p in data["series"][0.02]] == [1, 2]
    assert data["baselines"]["tuned exact (numpy)"] == {"ms": 80.0, "recall": 1.0}
    assert "naive exact (plain SQL)" in data["baselines"]


def test_chart_data_without_the_naive_baseline():
    r = result()
    del r["exact_sql"]
    assert list(chart_data(r)["baselines"]) == ["tuned exact (numpy)"]


def test_labels_and_spreading():
    assert (_ms_label(78.9), _ms_label(1760.9)) == ("79 ms", "1.76 s")
    offsets = _spread([("a", 4, 340.0), ("b", 4, 363.0), ("c", 8, 352.0)], lambda lo, hi: hi / lo < 1.25)
    assert offsets == {"a": -6, "b": 6}          # close at the same x: pushed apart; c alone


def test_label_goes_where_nothing_is():
    assert _free_offset((100, 100), []) == ((7, -9), "left")                  # right-below by default
    line = [(100 + i, 100 - i, 1.5) for i in range(30)]                        # a line going right-down
    assert _free_offset((100, 100), line) == ((-7, -9), "right")
    # left-below is free of lines but nearer to another point: skipped
    assert _free_offset((100, 100), line, others=[(85, 88)]) == ((7, 9), "left")


def test_subtitle_names_what_was_generated_and_searched():
    data = chart_data(result(), {"vectors": 1000, "queries": 50})
    assert _subtitle(data) == "1,050 generated vectors: 1,000 searched and 50 held out as queries (20 timed per batch)"
    assert _subtitle(chart_data(result())) == "1,000 vectors searched, batch of 20 queries"


def test_both_charts_render():
    pytest.importorskip("matplotlib")            # optional extra: skipped where it is not installed
    import matplotlib
    matplotlib.use("Agg")
    data = chart_data(result())
    for make in (recall_vs_time, grid):
        fig = make(data)
        assert fig.axes and fig.axes[0].lines
