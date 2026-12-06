import random

import pytest
from pyspark.sql import functions as F

from smarthelix_ml.clusters import add_sector_tokens, cluster_profiles, compute_clusters, surface_forms
from smarthelix_ml.schema import PROFILE_COLUMNS, PROFILE_SCHEMA

FAST = dict(k_range=(2, 3), n_init=2)

BAKERY = ["ψωμί", "ζαχαροπλαστική", "αρτοποιία"]
WEB = ["react", "javascript", "frontend"]
TOURS = ["guided", "tours", "hiking"]


def profile(pid, skills, sector=None, description=""):
    p = dict(id=pid, type="sme", name=f"Shop {pid}", description=description, sector=sector, region=None,
             skills=list(skills), services=[], needs=[], languages=[])
    return tuple(p[c] for c in PROFILE_COLUMNS)


def groups(spark, sizes=(6, 5, 4)):
    rows = [profile(f"b{i}", BAKERY, "food") for i in range(sizes[0])]
    rows += [profile(f"w{i}", WEB, "it_services") for i in range(sizes[1])]
    rows += [profile(f"t{i}", TOURS, "tourism") for i in range(sizes[2])]
    return spark.createDataFrame(rows, PROFILE_SCHEMA)


def by_profile(result):
    return {r.profile_id: (r.cluster_id, r.label) for r in result.assignments.collect()}


def test_obvious_groups_become_clusters_and_k_is_chosen_by_silhouette(spark):
    r = cluster_profiles(groups(spark), **FAST)
    a = by_profile(r)
    assert r.k == 3 and r.silhouette > r.silhouette_by_k[2]
    for prefix in "bwt":
        assert len({a[p][0] for p in a if p.startswith(prefix)}) == 1  # each group in one cluster
    assert len({v[0] for v in a.values()}) == 3


def test_ids_are_renumbered_by_size_largest_first(spark):
    r = cluster_profiles(groups(spark, sizes=(6, 5, 4)), **FAST)
    a = by_profile(r)
    assert a["b0"][0] == 0 and a["w0"][0] == 1 and a["t0"][0] == 2
    assert r.sizes == {0: 6, 1: 5, 2: 4}


def test_labels_use_distinctive_words_sector_names_and_accents(spark):
    a = by_profile(cluster_profiles(groups(spark), **FAST))
    bakery, web = a["b0"][1], a["w0"][1]
    # The three bakery words tie, so the two after "food" are the first alphabetically, every time.
    assert bakery == "food · αρτοποιία · ζαχαροπλαστική"                    # accented spelling kept
    assert "it services" in web                                            # sector code shown as a name
    assert not ({"react", "javascript", "frontend"} & set(bakery.split(" · ")))


def test_same_input_gives_the_same_result(spark):
    df = groups(spark)
    assert by_profile(cluster_profiles(df, **FAST)) == by_profile(cluster_profiles(df, **FAST))


def test_row_order_and_partitioning_do_not_change_the_result(spark):
    # A database returns rows in no fixed order. KMeans draws its random start from the
    # rows partition by partition, so without a fixed layout the same profiles could
    # cluster differently. Overlapping word mixes, so the start really matters.
    rng = random.Random(0)
    pool = BAKERY + WEB + TOURS + ["design", "export", "training"]
    rows = [profile(f"p{i:02d}", rng.sample(pool, 4), rng.choice(["food", "tourism", None])) for i in range(40)]
    settings = dict(k_range=(3, 5), n_init=1)
    results = [cluster_profiles(spark.createDataFrame(order, PROFILE_SCHEMA).repartition(parts), **settings)
               for order, parts in ((rows, 1), (rows[::-1], 3), (rng.sample(rows, len(rows)), 5))]
    first = results[0]
    for other in results[1:]:
        assert (other.k, other.labels) == (first.k, first.labels)
        assert by_profile(other) == by_profile(first)
        # Spark adds partial sums in the order its tasks finish, so the last digits may differ
        assert other.silhouette == pytest.approx(first.silhouette, rel=1e-9)


def test_profile_without_words_gets_no_cluster(spark):
    rows = [profile(f"b{i}", BAKERY) for i in range(5)] + [profile(f"w{i}", WEB) for i in range(5)]
    rows.append(profile("empty", []))
    a = by_profile(cluster_profiles(spark.createDataFrame(rows, PROFILE_SCHEMA), k_range=(2, 2), n_init=1))
    assert "empty" not in a and len(a) == 10


def test_sector_tokens_are_added_weight_times_and_skipped_without_sector(spark):
    df = spark.createDataFrame([("a", ["web"], "IT Services"), ("b", ["web"], None)], "id string, tokens array<string>, sector string")
    out = {r.id: r.tokens for r in add_sector_tokens(df, weight=3).collect()}
    assert out == {"a": ["web"] + ["sector_it_services"] * 3, "b": ["web"]}


def test_surface_forms_pick_the_most_common_accented_spelling(spark):
    rows = [profile("a", ["Ιστοσελίδων"]), profile("b", ["ιστοσελίδων"]), profile("c", ["ιστοσελιδων"])]
    forms = surface_forms(spark.createDataFrame(rows, PROFILE_SCHEMA))
    assert forms["ιστοσελιδ"] == "ιστοσελίδων"  # keyed by the stem the vocabulary uses


def test_surface_forms_prefer_accents_over_capitals_without_them(spark):
    # ΓΕΜΗ writes in capitals, which have no accents in Greek: three of them must not
    # outvote the one accented spelling. A word only ever written in capitals stays as it is.
    rows = [profile(f"g{i}", ["ΥΠΗΡΕΣΙΕΣ", "ΕΜΠΟΡΙΟ"]) for i in range(3)] + [profile("a", ["υπηρεσίες"])]
    forms = surface_forms(spark.createDataFrame(rows, PROFILE_SCHEMA))
    assert "υπηρεσίες" in forms.values() and "υπηρεσιες" not in forms.values()
    assert "εμποριο" in forms.values()


def test_k_range_is_capped_by_the_number_of_profiles(spark):
    rows = [profile(f"b{i}", BAKERY) for i in range(2)] + [profile(f"w{i}", WEB) for i in range(2)]
    r = cluster_profiles(spark.createDataFrame(rows, PROFILE_SCHEMA), k_range=(2, 12), n_init=1, min_df=1)
    assert max(r.silhouette_by_k) == 3  # 4 profiles: at most 3 clusters


def test_output_columns_types_and_metrics(spark):
    r = cluster_profiles(groups(spark), **FAST)
    assert r.assignments.columns == ["profile_id", "cluster_id", "label"]
    assert dict(r.assignments.dtypes) == {"profile_id": "string", "cluster_id": "int", "label": "string"}
    assert r.assignments.where(F.col("cluster_id") < 0).count() == 0
    assert set(r.metrics()) == {"k", "silhouette", "silhouette_by_k", "sizes"}
    assert compute_clusters(groups(spark), **FAST).columns == ["profile_id", "cluster_id", "label"]


def test_bad_settings_and_too_few_profiles_raise(spark):
    df = groups(spark)
    with pytest.raises(ValueError):
        cluster_profiles(df, k_range=(1, 3))
    with pytest.raises(ValueError):
        cluster_profiles(df, k_range=(5, 3))
    with pytest.raises(ValueError):
        cluster_profiles(df, n_init=0)
    tiny = spark.createDataFrame([profile("a", BAKERY), profile("b", WEB)], PROFILE_SCHEMA)
    with pytest.raises(ValueError, match="need more"):
        cluster_profiles(tiny, k_range=(2, 4), n_init=1, min_df=1)
