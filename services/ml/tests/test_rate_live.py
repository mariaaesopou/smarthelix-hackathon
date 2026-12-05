import pandas as pd

from smarthelix_ml.rate_live import COLUMNS, build_sample, load_sheets, summarise


def frames(n_profiles=30):
    ids = [f"p{i:02d}" for i in range(n_profiles)]
    profiles = pd.DataFrame({"id": ids, "type": "sme", "name": [f"Shop {i}" for i in ids], "description": "x",
                             "sector": "retail", "region": "Attica", "skills": [["a"]] * n_profiles,
                             "services": [["b"]] * n_profiles, "needs": [[]] * n_profiles, "sources": "osm"})
    pairs = [(a, b, r) for a in ids for r, b in enumerate([x for x in ids if x != a][:3], start=1)]
    similar = pd.DataFrame(pairs, columns=["profile_id", "match_id", "rank"]).assign(run_id="s1")
    partners = similar.assign(run_id="m1", reasons=['{"matched_needs": ["online store"], "inferred_from": ["sells products"]}'
                                                    if int(a[1:]) % 2 else '{"matched_needs": ["seo"]}'
                                                    for a in similar.profile_id])
    clusters = pd.DataFrame({"profile_id": ids, "cluster_id": 0, "label": "retail · shop", "run_id": "c1"})
    return profiles, {"similar": similar, "partners": partners, "clusters": clusters}


def test_sample_has_every_kind_one_item_per_profile_and_no_scores():
    profiles, current = frames()
    sheet = build_sample(profiles, current, n=10)
    assert list(sheet.columns) == COLUMNS and len(sheet) == 30 and (sheet["rating"] == "").all()
    assert sheet.groupby("kind").size().to_dict() == {"cluster": 10, "potential partner": 10, "similar profile": 10}
    for kind, g in sheet.groupby("kind"):
        assert g.profile_id.is_unique                                       # one item per profile
    par = sheet[sheet.kind == "potential partner"]
    assert par.why.str.contains('"inferred_from"', regex=False).sum() == 5  # half stated, half inferred
    assert "score" not in " ".join(sheet.why)                               # scores would sway the rater


def test_same_data_gives_the_same_sheet():
    profiles, current = frames()
    assert build_sample(profiles, current).equals(build_sample(profiles, current))


def test_summary_splits_partners_by_stated_and_inferred_needs(tmp_path):
    profiles, current = frames()
    sheet = build_sample(profiles, current, n=4)
    sheet["rating"] = ["2", "1", "0", ""] * 3
    path = tmp_path / "ml-rating-live.csv"
    sheet.to_csv(path, index=False, encoding="utf-8-sig")
    table = summarise(load_sheets(path))
    assert set(table["Kind"]) >= {"similar profile", "cluster"}
    assert any(k.startswith("potential partner, ") for k in table["Kind"])
    assert table["Ratings"].sum() == 9                                       # empty ratings are skipped
