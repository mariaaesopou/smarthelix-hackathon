"""Example outputs for the report (guide, Role 2, day 7): good and bad matches.

    python -m smarthelix_ml.examples                 (from services/ml/src, stack up, seeds loaded)
    python -m smarthelix_ml.examples --truth none    (real data: no labels, examples by score only)

Writes docs/report/ml-examples.md (seed, labelled). With --truth none (real data) it writes to
data/report/ml-examples.md instead, which git ignores, and shows every profile as a short
internal id instead of its name (architecture rule 29), so real names never reach git. Every example is picked by a fixed rule written in the
document, never by hand, so the report shows typical successes and failures, not the best
cases only. "Good" and "bad" are judged against the seed generator's true fields
(benchmarks/ground_truth/seed_profiles.csv). Those labels are read here for evaluation only;
the models never see them.
"""

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[4]
DEFAULT_TRUTH = REPO / "benchmarks" / "ground_truth" / "seed_profiles.csv"
DEFAULT_OUT = REPO / "docs" / "report" / "ml-examples.md"
PRIVATE_OUT = REPO / "data" / "report" / "ml-examples.md"  # data/ is git-ignored
GENERATOR = REPO / "benchmarks" / "generate" / "generate_seed_profiles.py"
SHOW = 3  # examples per category


def fingerprint(ids) -> str:
    """Short hash of the sorted profile ids: two runs with the same fingerprint saw the same profiles."""
    return hashlib.sha256("\n".join(sorted(map(str, ids))).encode()).hexdigest()[:12]


def generator():
    """The seed generator script as a module (benchmarks/ is not a package)."""
    spec = importlib.util.spec_from_file_location("seed_generator", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def need_links() -> dict[str, list[str]]:
    """Which fields need which, straight from the seed generator (no copy to drift)."""
    return generator().NEED_LINKS


def nmi_ari(a, b) -> tuple[float, float]:
    """Normalised mutual information and adjusted Rand index of two labelings."""
    ct = pd.crosstab(np.asarray(a), np.asarray(b)).values.astype(float)
    n = ct.sum()
    pi, pj, pij = ct.sum(1) / n, ct.sum(0) / n, ct / n
    nz = pij > 0
    mi = float((pij[nz] * np.log(pij[nz] / np.outer(pi, pj)[nz])).sum())
    h = lambda p: float(-(p[p > 0] * np.log(p[p > 0])).sum())  # noqa: E731
    pairs = lambda x: x * (x - 1) / 2  # noqa: E731
    s, sa, sb = pairs(ct).sum(), pairs(ct.sum(1)).sum(), pairs(ct.sum(0)).sum()
    expected = sa * sb / pairs(n)
    return mi / ((h(pi) + h(pj)) / 2), (s - expected) / ((sa + sb) / 2 - expected)


def _table(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    rows = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        rows.append("| " + " | ".join(str(r[c]).replace("|", "/") for c in cols) + " |")
    return "\n".join(rows)


def _mark(ok) -> str:
    return "" if ok is None or (isinstance(ok, float) and np.isnan(ok)) else ("✓" if ok else "✗")


def build(profiles_spark, truth: pd.DataFrame | None, cluster_settings: dict | None = None,
          anonymous: bool | None = None) -> str:
    """The examples document as Markdown. cluster_settings go to cluster_profiles (tests use a small k).

    anonymous (default: True when there are no labels, i.e. real data) shows each profile as a short
    internal id instead of its name.
    """
    if anonymous is None:
        anonymous = truth is None
    from .clusters import cluster_profiles
    from .partners import compute_partners
    from .similarity import compute_similar

    info = profiles_spark.select("id", "name", "type", "sector", "region", "needs", "skills", "services").toPandas().set_index("id")
    sim = compute_similar(profiles_spark).toPandas()
    par = compute_partners(profiles_spark).toPandas()
    par["matched_needs"] = par["reasons"].map(lambda r: json.loads(r)["matched_needs"])
    par["inferred_from"] = par["reasons"].map(lambda r: json.loads(r).get("inferred_from", []))
    clu = cluster_profiles(profiles_spark, **(cluster_settings or {}))
    ass = clu.assignments.toPandas().set_index("profile_id")

    labelled = truth is not None
    name = lambda pid: f"profile {pid[:8]}" if anonymous else info.at[pid, "name"]  # noqa: E731
    if labelled:
        info = info.join(truth[["archetype", "language_mode"]], how="left")
        matched = int(info["archetype"].notna().sum())
        links = need_links()
    def label(pid, col):
        """A profile's true field or language, or None when unknown (no labels, or not in the file)."""
        if not labelled or pid not in info.index or pd.isna(info.at[pid, col]):
            return None
        return info.at[pid, col]
    field = lambda pid: label(pid, "archetype")  # noqa: E731
    lang = lambda pid: label(pid, "language_mode")  # noqa: E731

    out = [
        "# ML examples: good and bad matches",
        "",
        f"Generated by `python -m smarthelix_ml.examples` on {dt.date.today().isoformat()} from "
        f"{len(info)} live profiles (id fingerprint `{fingerprint(info.index)}`). Do not edit by hand; "
        "run the command again.",
        "",
        "The models are recomputed here from the live profiles, not read from the stored current runs "
        "(`ml_current`), so on changed data an example can differ from what `/similar` and `/partners` "
        "return until the next ML job.",
        "",
    ]
    if anonymous:
        out += ["Profiles are shown by a short internal id, not by name (architecture rule 29).", ""]
    if labelled:
        out += [f"Judged against the seed generator's true fields (`benchmarks/ground_truth/seed_profiles.csv`; "
                f"{matched} of {len(info)} profiles labelled). The labels are used here only, never by the models. "
                "✓ = the match is from the right field, ✗ = it is not.", ""]
    else:
        out += ["No labels: examples are chosen by score only (highest and lowest), without ✓/✗.", ""]

    # ---------------------------------------------------------------- summary
    # Stated and inferred needs are counted apart, as in evaluate.py: needs are inferred only for
    # profiles that state none, so mixing them would count more profiles than state needs.
    guessed = par["inferred_from"].map(len) > 0
    rows = [("Similar profiles", "neighbours per profile (stored)", f"{sim.groupby('profile_id').size().mean():.1f}"),
            ("Potential partners", "profiles with needs that get a partner",
             f"{par[~guessed].profile_id.nunique()} of {int((info['needs'].map(len) > 0).sum())}"),
            ("Potential partners", "profiles without needs that get a partner from inferred needs",
             f"{par[guessed].profile_id.nunique()}"),
            ("Clusters", "k chosen by silhouette", f"{clu.k} (silhouette {clu.silhouette:.3f})")]
    if labelled:
        sim["ok"] = [field(a) == field(b) if field(a) and field(b) else np.nan for a, b in zip(sim.profile_id, sim.similar_id)]
        par["ok"] = [(field(b) in links.get(field(a), [])) if field(a) and field(b) else np.nan
                     for a, b in zip(par.profile_id, par.partner_id)]
        top10 = lambda d: d[d["rank"] <= 10]["ok"].mean()  # noqa: E731
        lab = ass.join(info["archetype"], how="inner").dropna(subset=["archetype"])  # unlabelled: not judged
        nmi, ari = nmi_ari(lab["archetype"], lab["cluster_id"])
        purity = lab.groupby("cluster_id")["archetype"].agg(lambda x: x.value_counts().iloc[0]).sum() / len(lab)
        rows += [("Similar profiles", "top-10 neighbours from the same field", f"{top10(sim):.1%}"),
                 ("Potential partners", "top-10 partners from a field the profile needs", f"{top10(par[~guessed]):.1%}"),
                 ("Potential partners", "the same, for inferred needs (a loose check)",
                  f"{top10(par[guessed]):.1%}" if guessed.any() else "–"),
                 ("Clusters", "NMI / ARI / purity vs the true fields", f"{nmi:.3f} / {ari:.3f} / {purity:.1%}")]
    out += ["## Summary", "", _table(pd.DataFrame(rows, columns=["Feature", "Measure", "Value"])), ""]

    def person(pid):
        r = info.loc[pid]
        extra = f", {lang(pid) or 'language unknown'}" if labelled else ""
        return f"**{name(pid)}** ({r['type']}, {r['sector'] or 'no sector'}, {r['region'] or 'no region'}{extra})"

    # ---------------------------------------------------------------- similar profiles
    top5 = sim[sim["rank"] <= 5].copy()
    score = top5.groupby("profile_id").agg(first=("score", "max"), ok=("ok", "mean") if labelled else ("score", "size"))
    def pick(frame, by, ascending):
        chosen, fields = [], set()
        for pid in frame.sort_values(by, ascending=ascending).index:
            if labelled and not field(pid):
                continue  # unlabelled (e.g. the hand-made dev profiles): cannot be judged
            f = field(pid) if labelled else info.at[pid, "sector"]
            if f not in fields:  # one example per field, so the examples are not all alike
                chosen.append(pid)
                fields.add(f)
            if len(chosen) == SHOW:
                break
        return chosen

    def offers(pid):
        """What a profile says it does: the text the models actually see."""
        r = info.loc[pid]
        return f"skills: {', '.join(r['skills']) or '-'}; services: {', '.join(r['services']) or '-'}"

    def sim_block(pid, explain=False):
        t = top5[top5.profile_id == pid].sort_values("rank")
        d = pd.DataFrame({"rank": t["rank"], "score": t["score"].astype(float).round(3),
                          "neighbour": [name(s) for s in t.similar_id],
                          "sector": [info.at[s, "sector"] for s in t.similar_id]})
        if labelled:
            d["field"] = [field(s) or "unknown" for s in t.similar_id]
            d["language"] = [lang(s) or "unknown" for s in t.similar_id]
            d["ok"] = [_mark(x) for x in t["ok"]]
        head = person(pid) + (f", true field *{field(pid)}*" if labelled else "")
        if explain:
            head += f"  \nIts own text, {offers(pid)}"  # two spaces + newline: a Markdown line break
        return [head, "", _table(d), ""]

    out += ["## Similar profiles", ""]
    if labelled:
        good = pick(score.reset_index().assign(key=lambda d: list(zip(-d.ok, -d["first"], d.profile_id))).set_index("profile_id"), "key", True)
        bad = pick(score.reset_index().assign(key=lambda d: list(zip(d.ok, -d["first"], d.profile_id))).set_index("profile_id"), "key", True)
        out += ["### Good", "", f"Rule: all top 5 from the same field, highest first score; one per field ({SHOW}).", ""]
        for pid in good:
            out += sim_block(pid)
        out += ["### Bad", "", f"Rule: fewest top-5 neighbours from the same field, then highest first score; one per field ({SHOW}).", ""]
        for pid in bad:
            out += sim_block(pid, explain=True)
    else:
        out += ["### Highest scores", ""]
        for pid in pick(score, "first", False):
            out += sim_block(pid)
        out += ["### Lowest scores", ""]
        for pid in pick(score, "first", True):
            out += sim_block(pid)

    # ---------------------------------------------------------------- potential partners
    def par_block(pid, n=3, explain=False):
        t = par[par.profile_id == pid].sort_values("rank").head(n)
        d = pd.DataFrame({"rank": t["rank"], "score": t["score"].astype(float).round(3),
                          "partner": [name(b) for b in t.partner_id],
                          "type": [info.at[b, "type"] for b in t.partner_id],
                          "region": [info.at[b, "region"] for b in t.partner_id],
                          "matched needs": [", ".join(m) + (f" (inferred: {'; '.join(r)})" if r else "")
                                            for m, r in zip(t.matched_needs, t.inferred_from)]})
        if labelled:
            d["field"] = [field(b) or "unknown" for b in t.partner_id]
            d["ok"] = [_mark(x) for x in t["ok"]]
        needs = ", ".join(info.at[pid, "needs"])
        lines = [person(pid) + f" needs: *{needs}*", "", _table(d), ""]
        if explain:
            top = t.partner_id.iloc[0]
            lines += [f"Top partner {name(top)}'s own text, {offers(top)}", ""]
        return lines

    out += ["## Potential partners", ""]
    first = par[par["rank"] == 1].set_index("profile_id")
    covers = par.assign(n=par.matched_needs.map(len)).groupby("profile_id")["n"].max()
    if labelled:
        cand = first.join(covers.rename("covers"))
        cand = cand[cand.ok.notna()].assign(key=lambda d: list(zip(~d.ok.astype(bool), -d.covers, -d.score, d.index)))
        good = pick(cand[cand.ok == True], "key", True)  # noqa: E712
        bad = pick(cand[cand.ok == False].assign(key=lambda d: list(zip(-d.score, d.index))), "key", True)  # noqa: E712
        out += ["### Good", "", f"Rule: the top partner is from a needed field and covers the most needs; one per field ({SHOW}).", ""]
        for pid in good:
            out += par_block(pid)
        out += ["### Bad", "", f"Rule: the top partner is from a field the profile does not need, highest score first; one per field ({SHOW}).", ""]
        for pid in bad:
            out += par_block(pid, explain=True)
    else:
        out += ["### Highest scores", ""]
        for pid in pick(first, "score", False):
            out += par_block(pid)
    without = [pid for pid in info.index if len(info.at[pid, "needs"]) and pid not in set(par.profile_id)]
    out += ["### No partner", "", f"{len(without)} profiles have needs but no partner. Rule: first {SHOW} by name.", ""]
    for pid in sorted(without, key=name)[:SHOW]:
        out += [f"- {person(pid)} needs *{', '.join(info.at[pid, 'needs'])}*"]
    out += [""]

    # ---------------------------------------------------------------- clusters
    out += ["## Clusters", "", f"k = {clu.k}, chosen by silhouette from {min(clu.silhouette_by_k)} to "
            f"{max(clu.silhouette_by_k)}: " + ", ".join(f"k={k}: {v:.3f}" for k, v in clu.silhouette_by_k.items()), ""]
    rows = []
    for c in sorted(clu.labels):
        members = ass[ass.cluster_id == c].index
        row = {"cluster": c, "label": clu.labels[c], "profiles": clu.sizes[c],
               "examples": ", ".join(sorted(name(m) for m in members)[:3])}
        if labelled:
            fields = info.loc[members, "archetype"].dropna()
            row["main field"] = fields.value_counts().index[0] if len(fields) else ""
            row["purity"] = f"{fields.value_counts().iloc[0] / len(fields):.0%}" if len(fields) else ""
        rows.append(row)
    out += [_table(pd.DataFrame(rows)), ""]
    if labelled:
        main = {r["cluster"]: r["main field"] for r in rows}
        wrong = [pid for pid in ass.index if field(pid) and field(pid) != main[ass.at[pid, "cluster_id"]]]
        out += ["### Bad", "", f"Rule: profiles whose cluster's main field is not their own; first {SHOW} by name "
                f"({len(wrong)} in total).", ""]
        if wrong:
            for pid in sorted(wrong, key=name)[:SHOW]:
                c = ass.at[pid, "cluster_id"]
                out += [f"- {person(pid)}, true field *{field(pid)}*, put in cluster {c} *{clu.labels[c]}*; "
                        f"its own text, {offers(pid)}"]
        else:
            out += ["- none: every labelled profile is in the cluster of its own field."]
        out += [""]
    unclustered = len(info) - len(ass)
    out += [f"Profiles without a cluster (no words): {unclustered}.", ""]
    return "\n".join(out)


def main() -> None:
    from .db import load_profiles_jdbc
    from .session import get_spark

    ap = argparse.ArgumentParser(description="Write good and bad ML examples for the report.")
    ap.add_argument("--truth", default=str(DEFAULT_TRUTH), help="labels CSV, or 'none' for real data")
    ap.add_argument("--out", default=None,
                    help=f"default: {DEFAULT_OUT.relative_to(REPO)} with labels, "
                         f"{PRIVATE_OUT.relative_to(REPO)} (git-ignored) with --truth none")
    args = ap.parse_args()

    truth = None if args.truth == "none" else pd.read_csv(args.truth).set_index("profile_id")
    spark = get_spark(jdbc=True)
    spark.sparkContext.setLogLevel("ERROR")
    profiles = load_profiles_jdbc(spark).cache()
    out = Path(args.out) if args.out else (DEFAULT_OUT if truth is not None else PRIVATE_OUT)
    text = build(profiles, truth)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    spark.stop()


if __name__ == "__main__":
    main()
