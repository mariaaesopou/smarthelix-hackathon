import pandas as pd
import pytest

from smarthelix_ml.examples import build, need_links, nmi_ari
from smarthelix_ml.schema import PROFILE_COLUMNS, PROFILE_SCHEMA

FIELDS = {
    "web": dict(skills=["react", "javascript", "frontend"], services=["web development"], needs=["seo optimization"]),
    "marketing": dict(skills=["seo", "copywriting", "campaigns"], services=["seo optimization"], needs=["web development"]),
    "food": dict(skills=["bread", "pastry", "baking"], services=["fresh bread"], needs=["web development"]),
}


def profiles(spark, unlabelled=False):
    rows, truth = [], []
    for f, words in FIELDS.items():
        for i in range(6):
            pid = f"{f}{i}"
            p = dict(id=pid, type="sme" if i % 2 else "freelancer", name=f"{f.title()} {i}", description="",
                     sector=f, region="Attica" if i < 3 else "Crete", languages=[], **words)
            rows.append(tuple(p[c] for c in PROFILE_COLUMNS))
            truth.append((pid, f, "en"))
    if unlabelled:  # like the hand-made dev profiles: in the data, not in the label file
        p = dict(id="demo", type="sme", name="Demo Web", description="", sector="web", region="Attica",
                 languages=[], **FIELDS["web"])
        rows.append(tuple(p[c] for c in PROFILE_COLUMNS))
    labels = pd.DataFrame(truth, columns=["profile_id", "archetype", "language_mode"]).set_index("profile_id")
    return spark.createDataFrame(rows, PROFILE_SCHEMA), labels


FAST = dict(k_range=(2, 3), n_init=2)


def test_nmi_ari_are_1_for_the_same_grouping_whatever_the_numbers():
    nmi, ari = nmi_ari(["a", "a", "b", "b", "c"], [7, 7, 2, 2, 5])
    assert nmi == pytest.approx(1.0) and ari == pytest.approx(1.0)


def test_nmi_ari_are_low_for_an_unrelated_grouping():
    nmi, ari = nmi_ari(["a", "b"] * 50, [0] * 50 + [1] * 50)
    assert nmi == pytest.approx(0.0, abs=1e-9) and ari < 0.05


def test_need_links_come_from_the_seed_generator():
    links = need_links()
    assert "web" in links["food"] and all(isinstance(v, list) for v in links.values())


def test_document_with_labels_judges_matches_and_skips_unlabelled_profiles(spark):
    df, labels = profiles(spark, unlabelled=True)
    doc = build(df, labels, cluster_settings=FAST)
    for heading in ("## Summary", "## Similar profiles", "### Good", "## Potential partners", "## Clusters"):
        assert heading in doc
    assert "✓" in doc and "18 of 19 profiles labelled" in doc
    assert "**Demo Web**" not in doc   # never picked as an example: it has no true field
    assert "top-10 neighbours from the same field" in doc


def test_document_without_labels_falls_back_to_scores(spark):
    df, _ = profiles(spark)
    doc = build(df, None, cluster_settings=FAST)
    assert "### Highest scores" in doc and "| ✓ |" not in doc and "| ✗ |" not in doc
