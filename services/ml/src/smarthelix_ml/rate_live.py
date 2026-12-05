"""A human-rated sample of the matches the app shows on real data (the seed labels do not exist there).

    python -m smarthelix_ml.rate_live sample     (from services/ml/src, stack up, ML results current)
    python -m smarthelix_ml.rate_live summary

`sample` picks N random similar profiles, N potential partners and N cluster assignments from
the results the app is showing now (ml_current), and writes them to
data/report/ml-rating-live.csv. data/ is git-ignored: the sheet holds real names, which must
not reach git (architecture rule 29). Partners are split evenly between stated and inferred
needs when both exist, because the two are judged separately. Scores are left out of the
sheet so they do not sway the rater.

Raters fill in `rating`: 2 good, 1 partly, 0 bad, and may leave a `note`. One sheet per rater
works too: copy it to ml-rating-live-<name>.csv. The sheet is never overwritten: to rate a
new version of the models, rename or delete the old sheet first, and keep its summary. The
run ids in the sheet say which ML results were rated, so two summaries can be compared.

`summary` prints, and writes to data/report/ml-rating-live.md, the share rated good (2) and at
least partly good (>= 1) for each kind, with partners also split by stated and inferred needs.
"""

import argparse
import datetime as dt
import os
import random
import sys
from pathlib import Path

import pandas as pd

from .examples import _table

REPO = Path(__file__).resolve().parents[4]
SHEET = REPO / "data" / "report" / "ml-rating-live.csv"
COLUMNS = ["item", "kind", "profile_id", "match_id", "run_id", "profile", "match", "why", "rating", "note"]
N_PER_KIND = 20
SHOWN = 10  # the API shows the top 10
SEED = 7
# A match through inferred needs: reasons.inferred_from now; "(inferred:" in sheets sampled before.
INFERRED_MARK = r'"inferred_from"|\(inferred:'

PROFILES = """
SELECT p.id::text AS id, p.type, p.name, p.description, p.sector, p.region, p.skills, p.services, p.needs,
       (SELECT string_agg(DISTINCT sr.source, ',') FROM profile_sources ps
          JOIN source_records sr ON sr.id = ps.source_record_id WHERE ps.profile_id = p.id) AS sources
FROM profiles p WHERE p.deleted_at IS NULL AND p.merged_into IS NULL
"""
CURRENT = {
    "similar": "SELECT s.profile_id::text, s.similar_id::text AS match_id, s.rank, s.run_id::text "
               "FROM similar_profiles s JOIN ml_current c ON c.kind = 'similarity' AND c.run_id = s.run_id "
               f"WHERE s.rank <= {SHOWN}",
    "partners": "SELECT s.profile_id::text, s.partner_id::text AS match_id, s.rank, s.run_id::text, "
                "s.reasons::text AS reasons "
                "FROM potential_partners s JOIN ml_current c ON c.kind = 'matching' AND c.run_id = s.run_id "
                f"WHERE s.rank <= {SHOWN}",
    "clusters": "SELECT s.profile_id::text, s.cluster_id, s.label, s.run_id::text "
                "FROM cluster_assignments s JOIN ml_current c ON c.kind = 'clustering' AND c.run_id = s.run_id",
}


def _short(text: str, n: int = 300) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def describe(p: pd.Series) -> str:
    """What a rater needs to judge a profile: who it is, what it does, what it needs."""
    parts = [f"{p['type']}, {p['sector'] or 'no sector'}, {p['region'] or 'no region'}, from {p['sources'] or '?'}"]
    if p["description"]:
        parts.append(_short(p["description"]))
    for col in ("skills", "services", "needs"):
        if len(p[col]):
            parts.append(f"{col}: {_short(', '.join(p[col]), 200)}")
    return f"{p['name']} ({'; '.join(parts)})"


def pick(rows: pd.DataFrame, n: int, rng: random.Random) -> pd.DataFrame:
    """n rows from n different profiles where possible, so one profile cannot fill the sheet."""
    if rows.empty:
        return rows
    rows = rows.sort_values([c for c in ("profile_id", "rank") if c in rows]).reset_index(drop=True)
    one_each = rows.groupby("profile_id", sort=True).sample(n=1, random_state=rng.randrange(2**31))
    take = one_each if len(one_each) >= n else rows
    return take.sample(n=min(n, len(take)), random_state=rng.randrange(2**31))


def build_sample(profiles: pd.DataFrame, current: dict[str, pd.DataFrame], n: int = N_PER_KIND,
                 seed: int = SEED) -> pd.DataFrame:
    """The rating sheet: n of each kind; partners half stated, half inferred when both exist."""
    rng = random.Random(seed)
    info = profiles.set_index("id")
    rows = []
    for r in pick(current["similar"], n, rng).itertuples():
        rows.append(("similar profile", r.profile_id, r.match_id, r.run_id, describe(info.loc[r.profile_id]),
                     describe(info.loc[r.match_id]), f"rank {r.rank} of {SHOWN}"))
    par = current["partners"]
    inferred = par.reasons.str.contains(INFERRED_MARK, regex=True)
    halves = [par[~inferred], par[inferred]] if inferred.any() and (~inferred).any() else [par]
    for i, part in enumerate(halves):
        size = n // len(halves) + (n % len(halves) if i == 0 else 0)
        for r in pick(part, size, rng).itertuples():
            rows.append(("potential partner", r.profile_id, r.match_id, r.run_id, describe(info.loc[r.profile_id]),
                         describe(info.loc[r.match_id]), f"rank {r.rank} of {SHOWN}; {r.reasons}"))
    for r in pick(current["clusters"], n, rng).itertuples():
        rows.append(("cluster", r.profile_id, "", r.run_id, describe(info.loc[r.profile_id]),
                     f"cluster {r.cluster_id}: {r.label}", "does the label describe this profile?"))
    out = pd.DataFrame(rows, columns=["kind", "profile_id", "match_id", "run_id", "profile", "match", "why"])
    out.insert(0, "item", range(1, len(out) + 1))
    out["rating"], out["note"] = "", ""
    return out[COLUMNS]


def summarise(sheet: pd.DataFrame) -> pd.DataFrame:
    """Good / at least partly good shares per kind; partners also by stated or inferred needs."""
    rated = sheet[pd.to_numeric(sheet["rating"], errors="coerce").notna()].copy()
    rated["rating"] = pd.to_numeric(rated["rating"])
    if rated.empty:
        return pd.DataFrame(columns=["Kind", "Ratings", "Good (2)", "At least partly (≥1)", "Mean (0-2)"])
    rated["group"] = rated["kind"]
    par = rated["kind"] == "potential partner"
    rated.loc[par, "group"] = "potential partner, " + rated.loc[par, "why"].str.contains(
        INFERRED_MARK, regex=True).map({True: "inferred needs", False: "stated needs"})
    rows = [(g, len(x), f"{(x.rating >= 2).mean():.0%}", f"{(x.rating >= 1).mean():.0%}", f"{x.rating.mean():.2f}")
            for g, x in rated.groupby("group", sort=True)]
    return pd.DataFrame(rows, columns=["Kind", "Ratings", "Good (2)", "At least partly (≥1)", "Mean (0-2)"])


def load_sheets(path: Path = SHEET) -> pd.DataFrame | None:
    """The main sheet plus any per-rater copies (ml-rating-live-<name>.csv) stacked together."""
    sheets = [p for p in [path, *sorted(path.parent.glob(path.stem + "-*.csv"))] if p.exists()]
    if not sheets:
        return None
    return pd.concat([pd.read_csv(p, dtype=str, keep_default_na=False, encoding="utf-8-sig") for p in sheets],
                     ignore_index=True)


def _read(spark, query: str) -> pd.DataFrame:
    from .db import LOCAL_DATABASE_URL, jdbc_options
    url = os.environ.get("ML_DATABASE_URL") or LOCAL_DATABASE_URL
    return spark.read.format("jdbc").options(**jdbc_options(url)).option("query", query).load().toPandas()


def main() -> None:
    ap = argparse.ArgumentParser(description="Human-rated sample of the live ML results.")
    ap.add_argument("command", choices=["sample", "summary"])
    ap.add_argument("--sheet", type=Path, default=SHEET)
    ap.add_argument("-n", type=int, default=N_PER_KIND, help="items per kind")
    args = ap.parse_args()

    if args.command == "summary":
        sheet = load_sheets(args.sheet)
        if sheet is None:
            sys.exit(f"no sheet at {args.sheet}; run `sample` first")
        table = summarise(sheet)
        runs = ", ".join(sorted(set(sheet["run_id"])))
        text = (f"# Human ratings of the live ML results\n\nSummarised on {dt.date.today()} from {args.sheet.name} "
                f"(ML runs {runs}).\n\n" + _table(table) + "\n")
        out = args.sheet.with_suffix(".md")
        out.write_text(text, encoding="utf-8")
        print(text)
        print(f"wrote {out}")
        return

    if args.sheet.exists():
        sys.exit(f"{args.sheet} exists and may hold ratings; rename or delete it first")
    from .session import get_spark
    spark = get_spark(jdbc=True)
    spark.sparkContext.setLogLevel("ERROR")
    profiles = _read(spark, PROFILES)
    current = {k: _read(spark, q) for k, q in CURRENT.items()}
    spark.stop()
    if any(v.empty for v in current.values()):
        sys.exit("some ML results are missing (ml_current); let the worker finish an ML run first")
    sheet = build_sample(profiles, current, args.n)
    args.sheet.parent.mkdir(parents=True, exist_ok=True)
    sheet.to_csv(args.sheet, index=False, encoding="utf-8-sig")  # BOM: Excel then shows Greek correctly
    print(f"wrote {len(sheet)} items to {args.sheet}")


if __name__ == "__main__":
    main()
