import random

import pandas as pd
import pytest

from smarthelix_ml.evaluate import (RATING_COLUMNS, add_typos, build, cluster_scores, f_norm, fresh_data,
                                    load_ratings, needed_field_share, needs_rule_pairs, noisy_profiles,
                                    random_pairs, same_field_share, same_sector_pairs, typo)
from smarthelix_ml.schema import PROFILE_COLUMNS, PROFILE_SCHEMA
from test_examples import FAST, profiles

QUICK = dict(cluster_settings=FAST, start_seeds=(42,), fresh_seeds=())   # skip the slow extra runs


def test_typo_swaps_two_neighbouring_inner_letters():
    rng = random.Random(0)
    out = typo("social", rng)
    assert out != "social" and sorted(out) == sorted("social")
    assert out[0] == "s" and out[-1] == "l"                       # first and last letters stay
    assert typo("seo", rng) == "seo" and typo("2026", rng) == "2026"  # short words and numbers stay
    assert typo("aaaa", rng) == "aaaa"                            # nothing to swap


def test_add_typos_follows_the_rate_and_the_seed():
    text = "web development and search engine optimisation for small businesses"
    assert add_typos(text, 0.0, random.Random(1)) == text
    assert add_typos(None, 0.5, random.Random(1)) is None
    every = add_typos(text, 1.0, random.Random(1))
    assert every.split()[0] == "web" and every.split()[1] != "development"
    assert add_typos(text, 0.5, random.Random(7)) == add_typos(text, 0.5, random.Random(7))


def test_noisy_profiles_keep_names_sectors_and_the_schema(spark):
    df, _ = profiles(spark)
    noisy = noisy_profiles(df, 1.0)
    assert noisy.schema == df.schema and noisy.count() == df.count()
    a = df.orderBy("id").collect()[0]
    b = noisy.orderBy("id").collect()[0]
    assert (a.name, a.sector, a.region) == (b.name, b.sector, b.region)
    assert a.skills != b.skills


def test_baselines_draw_k_others_never_the_profile_itself():
    info = pd.DataFrame({"sector": ["a", "a", "a", "b", "b", None]}, index=list("123456"))
    pairs = random_pairs(info.index, info.index, k=3)
    assert (pairs.groupby("profile_id").size() == 3).all() and (pairs.profile_id != pairs.other_id).all()
    same = same_sector_pairs(info, info.index, k=3)
    assert set(same[same.profile_id == "1"].other_id) == {"2", "3"}   # only 2 others in sector a
    assert set(same[same.profile_id == "4"].other_id) == {"5"}
    assert len(same[same.profile_id == "6"]) == 3                      # no sector: random ones


def test_needs_rule_matches_the_sql_seed():
    info = pd.DataFrame({
        "needs":    [["Ιστοσελίδες", "SEO"], [], [], [], []],
        "skills":   [["web"], ["ιστοσελιδες"], ["seo"], ["SEO", "ιστοσελίδες"], ["SEO", "Ιστοσελίδες", "x", "y"]],
        "services": [[], [], [], [], []],
    }, index=["a", "b", "c", "d", "e"])
    assert f_norm("Ιστοσελίδες") == "ιστοσελιδεσ"
    pairs = needs_rule_pairs(info, ["a"], k=3)
    assert list(pairs.other_id) == ["e", "d", "b"]   # both needs, more offers first; then one need, lower id
    assert needs_rule_pairs(info, ["b"]).empty      # no needs, no partners


def test_measures():
    field = pd.Series({"1": "web", "2": "web", "3": "food", "4": None})
    pairs = pd.DataFrame({"profile_id": ["1", "1", "1"], "other_id": ["2", "3", "4"]})
    assert same_field_share(pairs, field) == 0.5                     # the unlabelled pair is skipped
    assert needed_field_share(pairs, field, {"web": ["food"]}) == 0.5
    nmi, ari, purity = cluster_scores(pd.Series({"1": 0, "2": 0, "3": 1}), field)
    assert (nmi, ari, purity) == pytest.approx((1.0, 1.0, 1.0))


def test_fresh_data_comes_from_the_generator_with_its_own_seed(spark):
    df, field = fresh_data(spark, seed=1, count=50)
    assert df.schema.fields[:-1] == PROFILE_SCHEMA.fields and df.columns[-1] == "website"  # as in the database
    assert df.count() == 50 and len(PROFILE_SCHEMA.fields) == len(PROFILE_COLUMNS)       # the shared schema untouched
    assert set(field.index) == {r.id for r in df.select("id").collect()}
    assert field.nunique() == 10                                      # every field, 5 profiles each
    again, _ = fresh_data(spark, seed=1, count=50)
    other, _ = fresh_data(spark, seed=2, count=50)
    text = lambda d: sorted(r.description for r in d.collect())      # noqa: E731
    assert text(again) == text(df) and text(other) != text(df)


def test_document_has_every_part_and_writes_a_blind_sample(spark):
    df, labels = profiles(spark)
    doc, sample = build(df, labels, cluster_settings=FAST, noise_rates=(0.3,), start_seeds=(42, 52),
                        fresh_seeds=(1,), fresh_count=100)
    for heading in ("## What these numbers can and cannot show", "## Baselines", "## Noisy text",
                    "## How much the random starts matter", "## A fresh data set, settings unchanged"):
        assert heading in doc
    assert "## Human-rated sample" not in doc                       # shown only once someone rates it
    assert "| 30% of words |" in doc and "| 42 to 43 |" in doc and "| 52 to 53 |" in doc
    assert "| fresh seed 1 | 100 |" in doc
    assert list(sample.columns) == RATING_COLUMNS and (sample["rating"] == "").all()
    assert set(sample["kind"]) == {"similar profile", "potential partner", "cluster"}
    assert "archetype" not in sample.to_csv() and "field" not in " ".join(sample.columns)   # raters stay blind


def test_filled_in_ratings_are_summarised(spark, tmp_path):
    df, labels = profiles(spark)
    _, sample = build(df, labels, noise_rates=(), **QUICK)
    sample["rating"] = "2"
    sample.to_csv(tmp_path / "sheet.csv", index=False)
    sample.assign(rating="0").to_csv(tmp_path / "sheet-maria.csv", index=False)
    ratings = load_ratings(tmp_path / "sheet.csv")
    assert len(ratings) == 2 * len(sample)                          # both raters' sheets
    doc, _ = build(df, labels, noise_rates=(), ratings=ratings, **QUICK)
    assert "## Human-rated sample" in doc and "| Kind | Ratings |" in doc
    assert "| similar profile | 20 | 50% |" in doc
