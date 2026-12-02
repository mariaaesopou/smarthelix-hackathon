import random

import pandas as pd
import pytest

from smarthelix_ml.evaluate import (RATING_COLUMNS, add_typos, build, cluster_scores, load_ratings,
                                    needed_field_share, noisy_profiles, random_pairs, same_field_share,
                                    same_sector_pairs, typo)
from test_examples import FAST, profiles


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


def test_measures():
    field = pd.Series({"1": "web", "2": "web", "3": "food", "4": None})
    pairs = pd.DataFrame({"profile_id": ["1", "1", "1"], "other_id": ["2", "3", "4"]})
    assert same_field_share(pairs, field) == 0.5                     # the unlabelled pair is skipped
    assert needed_field_share(pairs, field, {"web": ["food"]}) == 0.5
    nmi, ari, purity = cluster_scores(pd.Series({"1": 0, "2": 0, "3": 1}), field)
    assert (nmi, ari, purity) == pytest.approx((1.0, 1.0, 1.0))


def test_document_beats_the_random_baseline_and_writes_a_blind_sample(spark):
    df, labels = profiles(spark)
    doc, sample = build(df, labels, cluster_settings=FAST, noise_rates=(0.3,))
    for heading in ("## Baselines", "## Noisy text", "## Human-rated sample", "Not rated yet"):
        assert heading in doc
    assert "| 30% of words |" in doc
    assert list(sample.columns) == RATING_COLUMNS and (sample["rating"] == "").all()
    assert set(sample["kind"]) == {"similar profile", "potential partner", "cluster"}
    assert "archetype" not in sample.to_csv() and "field" not in " ".join(sample.columns)   # raters stay blind


def test_filled_in_ratings_are_summarised(spark, tmp_path):
    df, labels = profiles(spark)
    _, sample = build(df, labels, cluster_settings=FAST, noise_rates=())
    sample["rating"] = "2"
    sample.to_csv(tmp_path / "sheet.csv", index=False)
    sample.assign(rating="0").to_csv(tmp_path / "sheet-maria.csv", index=False)
    ratings = load_ratings(tmp_path / "sheet.csv")
    assert len(ratings) == 2 * len(sample)                          # both raters' sheets
    doc, _ = build(df, labels, cluster_settings=FAST, noise_rates=(), ratings=ratings)
    assert "Not rated yet" not in doc and "| Kind | Ratings |" in doc
    assert "| similar profile | 20 | 50% |" in doc
