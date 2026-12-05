"""Evaluation against baselines, noisy text and a fresh data set (architecture rule 19).

    python -m smarthelix_ml.evaluate      (from services/ml/src, stack up, seeds loaded and synced)

Writes docs/report/ml-evaluation.md:

1. Baselines. The three features against a random baseline and a same-sector baseline, and the
   partners also against the simple needs rule of db/seeds/003_dev_partners.sql, on the same
   profiles and measured the same way as in ml-examples.md.
2. Noisy text. The same measures after typos are added to a share of the words, the way real
   listings are misspelt.
3. A fresh data set. The seed generator run again with other random seeds, in memory, and the
   three features scored with every setting left as it was tuned on the dev seed. This checks
   that the settings were not fitted to one random draw.
4. Human-rated sample, only once someone has rated it. 30 matches picked at random (10 similar
   profiles, 10 partners, 10 cluster assignments) in docs/report/ml-rating-sample.csv. Raters fill
   in the `rating` column (2 = good, 1 = partly, 0 = bad) without seeing the true fields (in Excel,
   save as "CSV UTF-8"); with several raters, one sheet each as ml-rating-sample-<name>.csv. The next
   run summarises them. The sheet is written only once, so a new run never overwrites ratings.

The true fields, and which field needs which (NEED_LINKS), come from the same generator that
wrote the profiles, so every score here measures how well the models recover what the generator
planted, not how good the matches are on real listings. The models never read the labels.
"""

import argparse
import datetime as dt
import random
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from pyspark.sql.types import StringType, StructField, StructType

from .examples import DEFAULT_TRUTH, REPO, _table, fingerprint, generator, need_links, nmi_ari
from .schema import PROFILE_COLUMNS, PROFILE_SCHEMA

DEFAULT_OUT = REPO / "docs" / "report" / "ml-evaluation.md"
DEFAULT_SAMPLE = REPO / "docs" / "report" / "ml-rating-sample.csv"
K = 10                       # top-k judged, as in the report
INFERRED_MARK = "(inferred:"  # how partners.py marks a match through an inferred need
NOISE_RATES = (0.1, 0.3)     # share of words given a typo
SAMPLE_PER_KIND = 10
SEED = 42
FRESH_SEEDS = (1, 2, 3)      # generator seeds never used for tuning (the dev seed is 42)
FRESH_COUNT = 2000
START_SEEDS = (42, 52, 62, 72, 82)  # KMeans tries seed .. seed + 9, so these never share a start
RATING_COLUMNS = ["item", "kind", "profile_id", "match_id", "profile", "match", "why", "rating", "note"]


# ---------------------------------------------------------------- noisy text
def typo(word: str, rng: random.Random) -> str:
    """Swap two neighbouring inner letters ("social" -> "soical"). Words under 4 letters stay."""
    spots = [i for i in range(1, len(word) - 2) if word[i] != word[i + 1]]
    if len(word) < 4 or not word.isalpha() or not spots:
        return word
    i = rng.choice(spots)
    return word[:i] + word[i + 1] + word[i] + word[i + 2:]


def add_typos(text: str | None, rate: float, rng: random.Random) -> str | None:
    """Give each word a typo with probability `rate`."""
    if not text or rate <= 0:
        return text
    return re.sub(r"\w+", lambda m: typo(m.group(), rng) if rng.random() < rate else m.group(), text)


def noisy_profiles(profiles, rate: float, seed: int = SEED):
    """The same profiles with typos in every text field the models read (name, sector and region stay)."""
    rng = random.Random(seed)
    rows = []
    for r in profiles.orderBy("id").collect():
        d = r.asDict()
        d["description"] = add_typos(d["description"], rate, rng)
        for c in ("skills", "services", "needs"):
            d[c] = [add_typos(x, rate, rng) for x in (d[c] or [])]
        rows.append(d)
    return profiles.sparkSession.createDataFrame(rows, profiles.schema)


# ---------------------------------------------------------------- a fresh data set
def fresh_data(spark, seed: int, count: int = FRESH_COUNT):
    """`count` new profiles from the seed generator with random seed `seed`, and their true fields.

    The same calls as the generator's main(), without the planted duplicates, kept in memory so
    the dev database is never touched.
    """
    gen = generator()
    rng, keys, used = random.Random(seed), list(gen.ARCHETYPES), set()
    made = [gen.make_profile(rng, i, keys[i % len(keys)], used) for i in range(1, count + 1)]
    rows = [(*(str(p["id"]) if c == "id" else p[c] for c in PROFILE_COLUMNS), p.get("website")) for p in made]
    field = pd.Series({str(p["id"]): p["archetype"] for p in made}, name="archetype")
    # As in the database: inferred needs read the website. A copy: add() would change PROFILE_SCHEMA itself.
    schema = StructType([*PROFILE_SCHEMA.fields, StructField("website", StringType(), True)])
    return spark.createDataFrame(rows, schema), field


# ---------------------------------------------------------------- measures
def same_field_share(pairs: pd.DataFrame, field: pd.Series) -> float:
    """Share of (profile_id, other_id) pairs where both are labelled and from the same field."""
    a, b = pairs.profile_id.map(field), pairs.other_id.map(field)
    known = a.notna() & b.notna()
    return float((a[known] == b[known]).mean())


def needed_field_share(pairs: pd.DataFrame, field: pd.Series, links: dict[str, list[str]]) -> float:
    """Share of (profile_id, other_id) pairs where the other is from a field the profile needs."""
    a, b = pairs.profile_id.map(field), pairs.other_id.map(field)
    known = a.notna() & b.notna()
    return float(np.mean([fb in links.get(fa, []) for fa, fb in zip(a[known], b[known])]))


def cluster_scores(assignment: pd.Series, field: pd.Series) -> tuple[float, float, float]:
    """NMI, ARI and purity of profile_id -> cluster against the true fields."""
    lab = pd.DataFrame({"cluster": assignment}).join(field.rename("field"), how="inner").dropna()
    nmi, ari = nmi_ari(lab["field"], lab["cluster"])
    purity = lab.groupby("cluster")["field"].agg(lambda x: x.value_counts().iloc[0]).sum() / len(lab)
    return float(nmi), float(ari), float(purity)


# ---------------------------------------------------------------- baselines
def random_pairs(ids, candidates, k: int = K, seed: int = SEED) -> pd.DataFrame:
    """k random others for each profile in ids, drawn from candidates."""
    rng = np.random.default_rng(seed)
    cand = np.asarray(sorted(candidates))
    rows = []
    for pid in sorted(ids):
        pool = cand[cand != pid]
        for other in rng.choice(pool, size=min(k, len(pool)), replace=False):
            rows.append((pid, other))
    return pd.DataFrame(rows, columns=["profile_id", "other_id"])


def f_norm(term: str) -> str:
    """The database's public.f_norm in Python: accents removed, lowercase, final ς as σ."""
    plain = "".join(c for c in unicodedata.normalize("NFD", term) if not unicodedata.combining(c))
    return plain.lower().replace("ς", "σ")


def needs_rule_pairs(info: pd.DataFrame, ids, k: int = K) -> pd.DataFrame:
    """The hand-made partner rule of db/seeds/003_dev_partners.sql: B ranks by how many of A's needs it
    offers (skills or services, compared with f_norm), then by its number of offers, then by id."""
    offered_by: dict[str, set] = defaultdict(set)
    n_offers = {}
    for pid, r in info.iterrows():
        offers = list(r["skills"]) + list(r["services"])
        n_offers[pid] = len(offers)
        for term in offers:
            offered_by[f_norm(term)].add(pid)
    rows = []
    for pid in sorted(ids):
        matched = Counter(b for need in set(info.at[pid, "needs"]) for b in offered_by.get(f_norm(need), ())
                          if b != pid)
        best = sorted(matched, key=lambda b: (-matched[b], -n_offers[b], b))[:k]
        rows += [(pid, b) for b in best]
    return pd.DataFrame(rows, columns=["profile_id", "other_id"])


def same_sector_pairs(info: pd.DataFrame, ids, k: int = K, seed: int = SEED) -> pd.DataFrame:
    """k random profiles with the same sector code; a profile without a sector gets k random ones."""
    rng = np.random.default_rng(seed)
    by_sector = {s: np.asarray(sorted(g.index)) for s, g in info.groupby("sector")}
    everyone = np.asarray(sorted(info.index))
    rows = []
    for pid in sorted(ids):
        sector = info.at[pid, "sector"]
        pool = by_sector.get(sector, everyone) if sector else everyone
        pool = pool[pool != pid]
        for other in rng.choice(pool, size=min(k, len(pool)), replace=False):
            rows.append((pid, other))
    return pd.DataFrame(rows, columns=["profile_id", "other_id"])


# ---------------------------------------------------------------- the models
def run_models(profiles, cluster_settings: dict | None = None) -> dict:
    """The three features on these profiles, as pandas frames."""
    from .clusters import cluster_profiles
    from .partners import compute_partners
    from .similarity import compute_similar

    sim = compute_similar(profiles).toPandas()
    par = compute_partners(profiles).toPandas()
    clu = cluster_profiles(profiles, **(cluster_settings or {}))
    return {"similar": sim, "partners": par, "clusters": clu,
            "assignment": clu.assignments.toPandas().set_index("profile_id")}


def measure(models: dict, field: pd.Series, links: dict, with_needs: int) -> dict:
    sim = models["similar"].query("rank <= @K").rename(columns={"similar_id": "other_id"})
    par = models["partners"].query("rank <= @K").rename(columns={"partner_id": "other_id"})
    # Stated and inferred needs are judged apart: the main number keeps its old meaning.
    guessed = par["reasons"].str.contains(INFERRED_MARK, regex=False)
    inf, par = par[guessed], par[~guessed]
    nmi, ari, purity = cluster_scores(models["assignment"]["cluster_id"], field)
    return {"similar": same_field_share(sim, field), "partners": needed_field_share(par, field, links),
            "inferred": needed_field_share(inf, field, links) if len(inf) else float("nan"),
            "inferred_profiles": int(inf.profile_id.nunique()),
            "covered": f"{par.profile_id.nunique():,} of {with_needs:,}", "k": models["clusters"].k,
            "silhouette": models["clusters"].silhouette, "nmi": nmi, "ari": ari, "purity": purity}


# ---------------------------------------------------------------- human-rated sample
def _text(info: pd.DataFrame, pid: str) -> str:
    r = info.loc[pid]
    parts = [f"{r['type']}, {r['sector'] or 'no sector'}, {r['region'] or 'no region'}",
             f"skills: {', '.join(r['skills']) or '-'}", f"services: {', '.join(r['services']) or '-'}"]
    if len(r["needs"]):
        parts.append(f"needs: {', '.join(r['needs'])}")
    return f"{r['name']} ({'; '.join(parts)})"


def rating_sample(models: dict, info: pd.DataFrame, field: pd.Series, n: int = SAMPLE_PER_KIND,
                  seed: int = SEED) -> pd.DataFrame:
    """n random similar pairs, n random partner pairs and n random cluster assignments, labelled profiles only."""
    rng = np.random.default_rng(seed)
    labelled = set(field.dropna().index)
    rows = []
    sim = models["similar"].query("rank <= @K")
    sim = sim[sim.profile_id.isin(labelled) & sim.similar_id.isin(labelled)].sort_values(["profile_id", "rank"])
    for _, r in sim.iloc[rng.choice(len(sim), size=min(n, len(sim)), replace=False)].iterrows():
        rows.append(("similar profile", r.profile_id, r.similar_id, _text(info, r.profile_id),
                     _text(info, r.similar_id), f"rank {r['rank']}, score {float(r.score):.3f}"))
    par = models["partners"].query("rank <= @K")
    par = par[par.profile_id.isin(labelled) & par.partner_id.isin(labelled)].sort_values(["profile_id", "rank"])
    for _, r in par.iloc[rng.choice(len(par), size=min(n, len(par)), replace=False)].iterrows():
        rows.append(("potential partner", r.profile_id, r.partner_id, _text(info, r.profile_id),
                     _text(info, r.partner_id), f"rank {r['rank']}, reasons {r.reasons}"))
    ass = models["assignment"].loc[sorted(labelled & set(models["assignment"].index))]
    for pid, r in ass.iloc[rng.choice(len(ass), size=min(n, len(ass)), replace=False)].iterrows():
        rows.append(("cluster", pid, "", _text(info, pid), f"cluster {r.cluster_id}: {r.label}", "the cluster label"))
    out = pd.DataFrame(rows, columns=["kind", "profile_id", "match_id", "profile", "match", "why"])
    out.insert(0, "item", range(1, len(out) + 1))
    out["rating"], out["note"] = "", ""
    return out[RATING_COLUMNS]


def rating_summary(sample: pd.DataFrame, field: pd.Series, links: dict, models: dict) -> list[str]:
    """Markdown lines summarising the filled-in ratings (rows without a rating are skipped)."""
    rated = sample[pd.to_numeric(sample["rating"], errors="coerce").notna()].copy()
    rated["rating"] = pd.to_numeric(rated["rating"])
    clusters = models["assignment"]["cluster_id"]
    main_field = clusters.to_frame().join(field.rename("f"), how="inner").dropna() \
        .groupby("cluster_id")["f"].agg(lambda x: x.value_counts().index[0])

    def labelled_ok(r):
        """What the true fields say about the same match, to compare with the human rating."""
        a = field.get(r.profile_id)
        if r.kind == "similar profile":
            return a == field.get(r.match_id)
        if r.kind == "potential partner":
            return field.get(r.match_id) in links.get(a, [])
        return main_field.get(clusters.get(r.profile_id)) == a
    rated["labels say good"] = [labelled_ok(r) for r in rated.itertuples()]
    rows = []
    for kind, g in rated.groupby("kind", sort=False):
        good = g["rating"] >= 2
        rows.append((kind, len(g), f"{good.mean():.0%}", f"{(g['rating'] >= 1).mean():.0%}",
                     f"{(good == g['labels say good']).mean():.0%}"))
    table = pd.DataFrame(rows, columns=["Kind", "Ratings", "Good (2)", "At least partly (≥1)",
                                        "Agree with the true fields"])
    return [_table(table), ""]


def load_ratings(sample_path: Path) -> pd.DataFrame | None:
    """The main sheet plus any per-rater sheets (ml-rating-sample-<name>.csv) stacked together."""
    sheets = [p for p in [sample_path, *sorted(sample_path.parent.glob(sample_path.stem + "-*.csv"))] if p.exists()]
    if not sheets:
        return None
    read = lambda p: pd.read_csv(p, dtype=str, keep_default_na=False, encoding="utf-8-sig")  # noqa: E731
    return pd.concat([read(p) for p in sheets], ignore_index=True)


# ---------------------------------------------------------------- the document
def _rated(ratings: pd.DataFrame | None) -> bool:
    return ratings is not None and pd.to_numeric(ratings["rating"], errors="coerce").notna().any()


def build(profiles, truth: pd.DataFrame, cluster_settings: dict | None = None, noise_rates=NOISE_RATES,
          ratings: pd.DataFrame | None = None, start_seeds=START_SEEDS, fresh_seeds=FRESH_SEEDS,
          fresh_count: int = FRESH_COUNT) -> tuple[str, pd.DataFrame]:
    """The evaluation document as Markdown, and the rating sample drawn from this run."""
    from .clusters import cluster_profiles

    profiles = profiles.cache()
    info = profiles.select("id", "name", "type", "sector", "region", "needs", "skills", "services") \
        .toPandas().set_index("id").sort_index()  # by id: random baselines must not follow the row order
    for c in ("needs", "skills", "services"):
        info[c] = info[c].map(list)
    field = truth["archetype"].reindex(info.index)
    links = need_links()
    with_needs = info[info["needs"].map(len) > 0].index
    settings = dict(cluster_settings or {})
    first = {**settings, "seed": start_seeds[0]} if start_seeds else settings
    clean = run_models(profiles, first)
    ours = measure(clean, field, links, len(with_needs))

    rnd_sim = same_field_share(random_pairs(info.index, info.index), field)
    sec_sim = same_field_share(same_sector_pairs(info, info.index), field)
    rnd_par = needed_field_share(random_pairs(with_needs, info.index), field, links)
    sec_par = needed_field_share(same_sector_pairs(info, with_needs), field, links)
    rule_par = needed_field_share(needs_rule_pairs(info, with_needs), field, links)
    k = ours["k"]
    rng = np.random.default_rng(SEED)
    rnd_clu = cluster_scores(pd.Series(rng.integers(0, k, len(info)), index=info.index), field)
    sec_clu = cluster_scores(info["sector"].fillna("(none)"), field)

    pct = lambda x: f"{x:.1%}"  # noqa: E731
    three = lambda s: f"{s[0]:.3f} / {s[1]:.3f} / {s[2]:.1%}"  # noqa: E731
    base = pd.DataFrame([
        ("Similar profiles", f"top-{K} from the same field", pct(rnd_sim), pct(sec_sim), "–", pct(ours["similar"])),
        ("Potential partners", f"top-{K} from a needed field", pct(rnd_par), pct(sec_par), pct(rule_par),
         pct(ours["partners"])),
        ("Clusters", "NMI / ARI / purity", three(rnd_clu), three(sec_clu), "–",
         three((ours["nmi"], ours["ari"], ours["purity"]))),
    ], columns=["Feature", "Measure", "Random", "Same sector", "Needs rule (SQL seed)", "Our model"])

    noise_rows = [("none", pct(ours["similar"]), pct(ours["partners"]), ours["covered"],
                   f"{ours['k']} / {ours['nmi']:.3f}")]
    for rate in noise_rates:
        m = measure(run_models(noisy_profiles(profiles, rate), first), field, links, len(with_needs))
        noise_rows.append((f"{rate:.0%} of words", pct(m["similar"]), pct(m["partners"]), m["covered"],
                           f"{m['k']} / {m['nmi']:.3f}"))
    noise = pd.DataFrame(noise_rows, columns=["Typos added", f"Similar: top-{K} same field",
                                              f"Partners: top-{K} needed field", "Profiles with a partner",
                                              "Clusters: k / NMI"])

    n_init = settings.get("n_init", 10)
    starts = []
    for i, seed in enumerate(start_seeds):
        r = clean["clusters"] if i == 0 else cluster_profiles(profiles, **{**settings, "seed": seed})
        nmi, ari, purity = cluster_scores(r.assignments.toPandas().set_index("profile_id")["cluster_id"], field)
        starts.append((f"{seed} to {seed + n_init - 1}", r.k, f"{r.silhouette:.3f}", f"{nmi:.3f}", f"{ari:.3f}",
                       pct(purity)))
    starts = pd.DataFrame(starts, columns=["Random starts (seeds)", "k", "Silhouette", "NMI", "ARI", "Purity"])

    fresh_rows = [("dev seed (42), in the database", f"{len(info):,}", pct(ours["similar"]), pct(ours["partners"]),
                   f"{ours['k']} / {ours['nmi']:.3f} / {ours['purity']:.1%}")]
    for seed in fresh_seeds:
        df, f_field = fresh_data(profiles.sparkSession, seed, fresh_count)
        f_needs = int(df.where("size(needs) > 0").count())
        m = measure(run_models(df, first), f_field, links, f_needs)
        fresh_rows.append((f"fresh seed {seed}", f"{fresh_count:,}", pct(m["similar"]), pct(m["partners"]),
                           f"{m['k']} / {m['nmi']:.3f} / {m['purity']:.1%}"))
    fresh = pd.DataFrame(fresh_rows, columns=["Data set", "Profiles", f"Similar: top-{K} same field",
                                              f"Partners: top-{K} needed field", "Clusters: k / NMI / purity"])

    sample = rating_sample(clean, info, field)
    out = [
        "# ML evaluation: baselines, noisy text and fresh data",
        "",
        f"Generated by `python -m smarthelix_ml.evaluate` on {dt.date.today().isoformat()} from {len(info):,} "
        f"live profiles, id fingerprint `{fingerprint(info.index)}` (architecture rule 19). A run on other "
        "profiles (a different seed or sync state) has another fingerprint and other numbers. Do not edit "
        "by hand; run the command again.",
        "",
        f"Judged against the seed generator's true fields ({int(field.notna().sum()):,} of {len(info):,} profiles "
        "labelled), which the models never see. Random draws use fixed seeds, and the clusters do not depend on "
        "the row order or the number of CPU cores, so the same profiles give the same tables.",
        "",
        "## What these numbers can and cannot show",
        "",
        "The profiles, their true fields and the list of which field needs which (`NEED_LINKS`) all come from "
        "the same seed generator. So every score below measures how well a model recovers the structure the "
        "generator planted, not how good the matches would be on real listings:",
        "",
        "- **Similar profiles** are judged by the generator's fields, and its vocabulary keeps the fields "
        "far apart.",
        "- **Potential partners** are judged by `NEED_LINKS`, the same rule that wrote each profile's needs.",
        "- **Clusters** are judged by the fields too, and the sector code they use follows the fields closely.",
        "",
        "The settings (a word must be in 4 profiles, sector weight 3, 10 KMeans starts, the partner formula) "
        "were also chosen on this seed. The fresh data sets below test that part: same generator, new random "
        "draws, settings unchanged. Real listings would need people to judge the matches.",
        "",
        "## Baselines",
        "",
        f"- **Random:** {K} random profiles as neighbours or partners, and random clusters (same k as ours).",
        f"- **Same sector:** {K} random profiles with the same sector code, and one cluster per sector code. "
        "A profile without a sector gets random ones.",
        "- **Needs rule (SQL seed):** partners only. The hand-made rule of `db/seeds/003_dev_partners.sql`: "
        "the profiles that offer the most of A's needs, ties to the one with more offers.",
        "",
        _table(base),
        "",
        f"Partners are judged on profiles that state needs. The {ours['inferred_profiles']:,} profiles without "
        "stated needs get needs inferred from their type, sector and missing website (`phrases.py`); "
        + (f"{pct(ours['inferred'])} of their top-{K} partners are from a field the generator says they need. "
           if ours["inferred_profiles"] else "")
        + "The rules were not written from `NEED_LINKS`, so this is a loose check of the guesses, not a target.",
        "",
        "## Noisy text",
        "",
        "Typos (two neighbouring letters swapped, as in \"soical\") are added to a share of the words in the "
        "description, skills, services and needs. Names, sectors and regions stay the same.",
        "",
        _table(noise),
        "",
        "## How much the random starts matter",
        "",
        f"KMeans starts from random centres. The clusters above use starts {start_seeds[0]} to "
        f"{start_seeds[0] + n_init - 1}. With other starts, on the same profiles:" if start_seeds else "",
        "",
        _table(starts),
        "",
        "## A fresh data set, settings unchanged",
        "",
        f"The seed generator run again with seeds it was never tuned on ({fresh_count:,} profiles each, "
        "without the planted duplicates), and the three features run with every setting as it is.",
        "",
        _table(fresh),
        "",
    ]
    if _rated(ratings):
        out += ["## Human-rated sample", "",
                f"{len(sample)} matches picked at random from labelled profiles ({SAMPLE_PER_KIND} each of similar "
                "profiles, partners and clusters), in `docs/report/ml-rating-sample.csv`, rated without the true "
                "fields.", ""]
        out += rating_summary(ratings, field, links, clean)
    return "\n".join(out), sample


def main() -> None:
    from .db import load_profiles_jdbc
    from .session import get_spark

    ap = argparse.ArgumentParser(description="Evaluate the ML features against baselines and noisy text.")
    ap.add_argument("--truth", default=str(DEFAULT_TRUTH), help="labels CSV from the seed generator")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="the Markdown report")
    ap.add_argument("--sample", default=str(DEFAULT_SAMPLE), help="the rating sheet, written only if missing")
    args = ap.parse_args()

    truth = pd.read_csv(args.truth).set_index("profile_id")
    spark = get_spark(jdbc=True)
    spark.sparkContext.setLogLevel("ERROR")
    sample_path = Path(args.sample)
    text, sample = build(load_profiles_jdbc(spark), truth, ratings=load_ratings(sample_path))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    if not sample_path.exists():
        sample.to_csv(sample_path, index=False, encoding="utf-8-sig")  # with a BOM, so Excel shows the Greek
        print(f"wrote {sample_path}")
    spark.stop()


if __name__ == "__main__":
    main()
