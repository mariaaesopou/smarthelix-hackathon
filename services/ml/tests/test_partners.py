import json
import math

import pytest

from smarthelix_ml.partners import compute_partners
from smarthelix_ml.schema import PROFILE_COLUMNS, PROFILE_SCHEMA


def profile(pid, needs=(), skills=(), services=(), region=None, type="sme"):
    p = dict(id=pid, type=type, name=f"Name {pid}", description="", sector=None, region=region,
             skills=list(skills), services=list(services), needs=list(needs), languages=[])
    return tuple(p[c] for c in PROFILE_COLUMNS)


def partners(spark, rows, **kw):
    kw.setdefault("min_df", 1)  # tests state the rule they check, not the seed's default
    df = compute_partners(spark.createDataFrame(rows, PROFILE_SCHEMA), **kw)
    out = {}
    for r in df.orderBy("profile_id", "rank").collect():
        out.setdefault(r.profile_id, []).append(
            (r.partner_id, r.rank, r.score, json.loads(r.reasons)["matched_needs"]))
    return out


def test_partner_offers_what_a_needs_and_reasons_name_it(spark):
    out = partners(spark, [profile("a", needs=["web development"]),
                           profile("b", services=["web development"]),
                           profile("c", services=["fresh bread"])])
    assert [(p, rank, needs) for p, rank, _, needs in out["a"]] == [("b", 1, ["web development"])]


def test_reasons_keep_the_needers_own_wording(spark):
    out = partners(spark, [profile("a", needs=["  Κατασκευή   Ιστοσελίδων "]),
                           profile("b", skills=["κατασκευη ιστοσελιδων"])])
    assert out["a"][0][3] == ["  Κατασκευή   Ιστοσελίδων "]


def test_whole_phrases_only_no_credit_for_a_shared_word(spark):
    out = partners(spark, [profile("a", needs=["website maintenance"]),
                           profile("b", services=["website development"])])
    assert "a" not in out


def test_not_symmetric_self_excluded_and_no_needs_no_rows(spark):
    out = partners(spark, [profile("a", needs=["seo"], services=["seo"]),
                           profile("b", services=["seo"])])
    assert [p for p, *_ in out["a"]] == ["b"]   # a never lists itself
    assert "b" not in out                        # b needs nothing


def test_a_focused_partner_beats_a_long_padded_list(spark):
    out = partners(spark, [profile("a", needs=["seo"]),
                           profile("focused", services=["seo"]),
                           profile("padded", services=["seo", "baking", "pastry", "tours"]),
                           profile("x", services=["baking", "pastry", "tours"])])
    assert [p for p, *_ in out["a"]] == ["focused", "padded"]


def test_a_rare_need_weighs_more_than_a_common_one(spark):
    rows = [profile("a", needs=["hotel photography", "api integration"]),
            profile("rare", services=["hotel photography"]),
            profile("common", services=["api integration"])]
    rows += [profile(f"o{i}", services=["api integration"]) for i in range(5)]
    assert out_first(partners(spark, rows)["a"]) == "rare"


def out_first(rows):
    return rows[0][0]


BOOST_ROWS = [("near_other", "Attica", "freelancer"), ("near_same", "Attica", "sme"),
              ("far_other", "Crete", "freelancer"), ("unknown", None, "sme")]


def boost_case(spark, **kw):
    rows = [profile("a", needs=["seo"], region="Attica", type="sme")]
    rows += [profile(pid, services=["seo"], region=r, type=t) for pid, r, t in BOOST_ROWS]
    return partners(spark, rows, **kw)["a"]


def test_score_is_cosine_plus_the_documented_boosts_scaled_to_0_1(spark):
    s = {p: score for p, _, score, _ in boost_case(spark)}
    # each partner offers exactly a's one need, so the cosine is 1; raw / (1 + 0.10 + 0.05)
    assert s["near_other"] == pytest.approx(1.15 / 1.15)
    assert s["near_same"] == pytest.approx(1.10 / 1.15)
    assert s["far_other"] == pytest.approx(1.05 / 1.15)
    assert s["unknown"] == pytest.approx(1.00 / 1.15)   # an unknown region gets no boost


def test_scores_never_exceed_1_and_scaling_keeps_the_ranking(spark):
    scaled = boost_case(spark)
    assert max(score for _, _, score, _ in scaled) <= 1.0 + 1e-6
    # same order as ranking by the unscaled raw score (cosine 1 + boosts)
    raw = {"near_other": 1.15, "near_same": 1.10, "far_other": 1.05, "unknown": 1.00}
    assert [p for p, *_ in scaled] == sorted(raw, key=lambda p: (-raw[p], p))


def test_boosts_must_not_be_negative(spark):
    with pytest.raises(ValueError, match="boosts"):
        compute_partners(spark.createDataFrame([profile("a")], PROFILE_SCHEMA), region_boost=-0.1)


def test_partial_cover_matches_the_formula(spark):
    rows = [profile("a", needs=["seo", "logo design"]), profile("b", services=["seo", "tours"]),
            profile("c", services=["logo design"]), profile("d", services=["tours"])]
    out = partners(spark, rows, region_boost=0, type_boost=0)
    n = 4
    idf = {"seo": math.log(5 / 2), "logo design": math.log(5 / 2), "tours": math.log(5 / 3)}
    na = math.hypot(idf["seo"], idf["logo design"])
    nb = math.hypot(idf["seo"], idf["tours"])
    b = next(r for r in out["a"] if r[0] == "b")
    assert n == len(rows) and b[2] == pytest.approx(idf["seo"] ** 2 / (na * nb), rel=1e-5)
    assert b[3] == ["seo"]


def test_phrases_offered_by_too_few_are_ignored(spark):
    rows = [profile("a", needs=["seo", "photorgaphy"]), profile("b", services=["photorgaphy"]),
            profile("c", services=["seo"]), profile("d", services=["seo"])]
    out = partners(spark, rows, min_df=2)
    assert sorted(p for p, *_ in out["a"]) == ["c", "d"]   # the typo is offered by 1 < 2 profiles


def test_k_limits_rows_ranks_run_1_to_k_and_ties_are_stable(spark):
    rows = [profile("a", needs=["seo"])] + [profile(p, services=["seo"]) for p in ("z", "m", "b", "q")]
    a = partners(spark, rows, k=3)["a"]
    assert [rank for _, rank, *_ in a] == [1, 2, 3] and len({score for *_, score, _ in a}) == 1
    assert a == partners(spark, rows[::-1], k=3)["a"]      # same ties, same order, whatever the row order


def test_equal_scores_are_spread_over_the_providers_not_given_to_the_lowest_id(spark):
    # 40 profiles with the same need and 10 equal providers: by id, all 40 would list p0 first.
    rows = [profile(f"a{i:02d}", needs=["seo"]) for i in range(40)]
    rows += [profile(f"p{i}", services=["seo"]) for i in range(10)]
    firsts = {lst[0][0] for lst in partners(spark, rows, k=1, infer_needs=False).values()}
    assert len(firsts) >= 5


def test_output_columns_types_and_reasons_json(spark):
    df = compute_partners(spark.createDataFrame(
        [profile("a", needs=["seo"]), profile("b", services=["seo"])], PROFILE_SCHEMA), min_df=1)
    assert df.columns == ["profile_id", "partner_id", "rank", "score", "reasons"]
    assert dict(df.dtypes) == {"profile_id": "string", "partner_id": "string", "rank": "int",
                               "score": "float", "reasons": "string"}
    assert json.loads(df.first().reasons) == {"matched_needs": ["seo"]}


def test_nothing_offered_often_enough_is_a_clear_error(spark):
    with pytest.raises(ValueError, match="min_df"):
        compute_partners(spark.createDataFrame(
            [profile("a", needs=["seo"]), profile("b", services=["seo"])], PROFILE_SCHEMA))


def test_k_must_be_positive(spark):
    with pytest.raises(ValueError):
        compute_partners(spark.createDataFrame([profile("a")], PROFILE_SCHEMA), k=0)


# ---------------------------------------------------------------- both languages, inferred needs
def lang_profile(pid, needs=(), skills=(), services=(), type="sme", sector=None, languages=()):
    p = dict(id=pid, type=type, name=f"Name {pid}", description="", sector=sector, region=None,
             skills=list(skills), services=list(services), needs=list(needs), languages=list(languages))
    return tuple(p[c] for c in PROFILE_COLUMNS)


def with_websites(spark, rows, sites):
    from pyspark.sql import functions as F
    df = spark.createDataFrame(rows, PROFILE_SCHEMA)
    site = F.lit(None).cast("string")
    for k, v in sites.items():
        site = F.when(F.col("id") == k, F.lit(v)).otherwise(site)
    return df.withColumn("website", site)


def test_a_greek_need_meets_an_english_offer_of_the_same_service(spark):
    out = partners(spark, [profile("a", needs=["Τήρηση βιβλίων"]), profile("b", services=["bookkeeping"])],
                   infer_needs=False)
    assert [(p, needs) for p, _, _, needs in out["a"]] == [("b", ["Τήρηση βιβλίων"])]


def test_greek_inflection_still_matches(spark):
    out = partners(spark, [profile("a", needs=["κατασκευή ιστοσελίδας"]),
                           profile("b", services=["κατασκευή ιστοσελίδων"])], infer_needs=False)
    assert out["a"][0][0] == "b"


YOUNG = "new business (young entrepreneur)"


def test_young_entrepreneur_without_needs_gets_inferred_needs_with_the_reason(spark):
    rows = [lang_profile("a", type="young_entrepreneur"), lang_profile("b", services=["bookkeeping"], type="freelancer")]
    df = with_websites(spark, rows, {"a": "https://a.gr"})
    out = {r.profile_id: r for r in compute_partners(df, min_df=1).collect()}
    assert json.loads(out["a"].reasons) == {"matched_needs": ["bookkeeping"], "inferred_from": [YOUNG]}
    # the same match as a stated need, times the inferred weight
    stated = with_websites(spark, [lang_profile("a", needs=["bookkeeping"], type="young_entrepreneur"), rows[1]],
                           {"a": "https://a.gr"})
    s = {r.profile_id: r for r in compute_partners(stated, min_df=1).collect()}["a"]
    assert json.loads(s.reasons) == {"matched_needs": ["bookkeeping"]}   # stated: no inferred_from at all
    assert out["a"].score == pytest.approx(s.score * 0.8, rel=1e-6)


def test_inferred_wording_follows_a_greek_only_profile(spark):
    rows = [lang_profile("a", type="young_entrepreneur", languages=["el"]),
            lang_profile("b", services=["τήρηση βιβλίων"], type="freelancer")]
    out = compute_partners(with_websites(spark, rows, {"a": "https://a.gr"}), min_df=1).collect()
    assert json.loads(out[0].reasons) == {"matched_needs": ["τήρηση βιβλίων"], "inferred_from": [YOUNG]}


def test_stated_needs_replace_every_guess(spark):
    rows = [lang_profile("a", needs=["fresh bread"], type="young_entrepreneur"),
            lang_profile("b", services=["bookkeeping"], type="freelancer")]
    assert compute_partners(with_websites(spark, rows, {}), min_df=1).where("profile_id = 'a'").count() == 0


def test_no_website_infers_a_website_unless_the_profile_builds_them(spark):
    rows = [lang_profile("shop", sector="consulting"), lang_profile("studio", services=["κατασκευή ιστοσελίδων"]),
            lang_profile("dev", services=["website development"], type="freelancer")]
    out = {r.profile_id: json.loads(r.reasons)
           for r in compute_partners(with_websites(spark, rows, {}), min_df=1).collect()}
    assert out["shop"] == {"matched_needs": ["website development"], "inferred_from": ["no website listed"]}
    assert "studio" not in out  # it offers the service itself
    assert "dev" not in out     # freelancers are not asked about a business website


def test_no_website_is_not_guessed_for_a_profile_with_nothing_but_a_name(spark):
    # An OSM chain record keeps only the brand: no sector, services or website (on purpose).
    rows = [lang_profile("chain"), lang_profile("shop", services=["bakery"]), lang_profile("store", sector="retail"),
            lang_profile("dev", services=["website development"], type="freelancer")]
    out = {r.profile_id for r in compute_partners(with_websites(spark, rows, {}), min_df=1).collect()}
    assert "chain" not in out and {"shop", "store"} <= out


def test_sector_rules_and_switching_inference_off(spark):
    rows = [lang_profile("bakery", sector="Food"), lang_profile("hotel", sector="tourism"),
            lang_profile("dev", services=["online store", "social media management"], type="freelancer")]
    df = with_websites(spark, rows, {"bakery": "x.gr", "hotel": "y.gr"})
    out = {r.profile_id: json.loads(r.reasons) for r in compute_partners(df, min_df=1).collect()}
    assert out["bakery"] == {"matched_needs": ["online store"], "inferred_from": ["sells products"]}
    assert out["hotel"] == {"matched_needs": ["social media management"], "inferred_from": ["serves visitors"]}
    assert compute_partners(df, min_df=1, infer_needs=False).count() == 0


def test_young_entrepreneurs_are_not_offered_company_registration(spark):
    # The ΓΕΜΗ ones are registered companies by definition (review, 2026-12-05).
    rows = [lang_profile("a", type="young_entrepreneur"),
            lang_profile("b", services=["company registration", "bookkeeping"], type="freelancer")]
    out = compute_partners(with_websites(spark, rows, {"a": "a.gr"}), min_df=1).collect()
    assert json.loads(out[0].reasons) == {"matched_needs": ["bookkeeping"], "inferred_from": [YOUNG]}


def test_a_match_through_two_rules_names_both_in_rule_order(spark):
    # A young entrepreneur with no website; one partner covers a need from each rule.
    rows = [lang_profile("a", type="young_entrepreneur", sector="consulting"),
            lang_profile("b", services=["website development", "bookkeeping"], type="freelancer")]
    out = compute_partners(with_websites(spark, rows, {}), min_df=1).collect()
    assert json.loads(out[0].reasons) == {"matched_needs": ["bookkeeping", "website development"],
                                          "inferred_from": [YOUNG, "no website listed"]}


def test_no_website_is_the_weakest_guess(spark):
    rows = [lang_profile("shop", sector="consulting"), lang_profile("dev", services=["website development"], type="freelancer")]
    guessed = compute_partners(with_websites(spark, rows, {}), min_df=1).collect()[0].score
    rows[0] = lang_profile("shop", needs=["website development"])
    stated = compute_partners(with_websites(spark, rows, {}), min_df=1).collect()[0].score
    assert guessed == pytest.approx(stated * 0.5, rel=1e-6)


def test_one_partner_fills_at_most_the_cap_of_inferred_lists(spark):
    rows = [lang_profile(f"shop{i}", sector="consulting") for i in range(6)]                       # no website: inferred need
    rows += [lang_profile(f"dev{i}", services=["website development"], type="freelancer") for i in range(3)]
    rows += [lang_profile("stated", needs=["website development"])]
    df = with_websites(spark, rows, {"stated": "s.gr"})
    out = compute_partners(df, min_df=1, max_inferred_lists=2).collect()
    inferred = [r for r in out if r.profile_id != "stated"]
    per_partner = {}
    for r in inferred:
        per_partner[r.partner_id] = per_partner.get(r.partner_id, 0) + 1
    assert len(per_partner) == 3 and max(per_partner.values()) <= 2   # without the cap: 6 lists each
    assert sum(r.profile_id == "stated" for r in out) == 3                                 # stated needs: no cap
    with pytest.raises(ValueError):
        compute_partners(df, max_inferred_lists=0)
