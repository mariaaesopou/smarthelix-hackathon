"""Charts of the LSH benchmark for the report (guide, Role 2, day 9; architecture rule 27).

    pip install -e ".[charts]"                 (matplotlib, only needed for this)
    python -m smarthelix_ml.lsh_charts         (from services/ml/src)

Reads benchmarks/results/lsh.json and writes to docs/report/figures/, as PNG (for the report
and slides) and SVG:
- lsh-recall-vs-time: Recall@10 against time per query for every setting, with both exact
  baselines and the threshold's recall ceiling as reference lines.
- lsh-grid: Recall@10 and time per query against numHashTables, one line per bucketLength
  (two panels, not one chart with two y-axes).

Colours: three categorical slots (blue, orange, aqua) checked for colour-blind separation;
each bucketLength also has its own marker shape and every point is labelled, so colour is
never the only cue. The README table is the table view of the same numbers.
"""

import argparse
import json
from pathlib import Path

from .ground_truth import RESULTS, REPO

FIGURES = REPO / "docs" / "report" / "figures"

# Reference palette, light mode (validated all-pairs for 3 slots); text in ink tokens.
SERIES = ("#257de0", "#f47230", "#00b894")
MARKERS = ("o", "s", "^")
INK, INK_2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"


def chart_data(result: dict) -> dict:
    """lsh.json -> what the charts plot: one series per bucketLength, points by table count."""
    series: dict = {}
    for e in sorted(result["lsh"], key=lambda e: (e["bucket_length"], e["num_hash_tables"])):
        series.setdefault(e["bucket_length"], []).append(
            {"tables": e["num_hash_tables"], "ms": e["per_query_ms"], "recall": e["recall_at_k"]})
    baselines = {"tuned exact (numpy)": result["exact"]}
    if result.get("exact_sql"):
        baselines["naive exact (plain SQL)"] = result["exact_sql"]
    return {"series": series,
            "baselines": {name: {"ms": b["per_query_ms"], "recall": b["recall_at_k"]} for name, b in baselines.items()},
            "ceiling": result["threshold"]["recall_ceiling"],
            "queries": result["queries"]["evaluation"], "vectors": result["vectors"], "k": result["k"]}


def _style(ax) -> None:
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=INK_2, labelsize=9)


def _ms(x, _pos=None) -> str:
    """Axis ticks: 100 ms, 1 s."""
    return f"{x / 1000:g} s" if x >= 1000 else f"{x:g} ms"


def _ms_label(x) -> str:
    """Values in labels: 79 ms, 1.76 s."""
    return f"{x / 1000:.2f} s" if x >= 1000 else f"{x:.0f} ms"


def _spread(ends: list, close) -> dict:
    """Vertical label offsets (points) so end labels at the same x do not overlap."""
    offsets, by_x = {}, {}
    for key, x, y in ends:
        by_x.setdefault(x, []).append((y, key))
    for group in by_x.values():
        group.sort()
        for (y0, k0), (y1, k1) in zip(group, group[1:]):
            if close(y0, y1):
                offsets[k0], offsets[k1] = offsets.get(k0, 0) - 6, 6
    return offsets


def recall_vs_time(data: dict):
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    fig, ax = plt.subplots(figsize=(8, 5), dpi=100)
    _style(ax)
    every = [(b, p) for b, pts in data["series"].items() for p in pts]

    def crowded_right(bucket, p) -> bool:  # another series' point just right of this one
        return any(b != bucket and 1 < q["ms"] / p["ms"] < 1.35 and abs(q["recall"] - p["recall"]) < 0.05
                   for b, q in every)

    for (bucket, points), color, marker in zip(data["series"].items(), SERIES, MARKERS):
        xs, ys = [p["ms"] for p in points], [p["recall"] for p in points]
        ax.plot(xs, ys, color=color, linewidth=2, marker=marker, markersize=8,
                markeredgecolor="white", markeredgewidth=2, label=f"bucketLength {bucket:g}", zorder=3)
        for p in points:
            left = crowded_right(bucket, p)
            ax.annotate(f"×{p['tables']}", (p["ms"], p["recall"]), xytext=(-8 if left else 7, -10),
                        textcoords="offset points", ha="right" if left else "left", fontsize=8.5, color=INK_2)
    for i, (name, b) in enumerate(data["baselines"].items()):
        ax.axvline(b["ms"], color=INK, linewidth=1, linestyle=(0, (4, 3)), zorder=2)
        ax.annotate(f"{name}\n{_ms_label(b['ms'])} / query, recall {b['recall']:.3f}", (b["ms"], 0.02 + 0.13 * i),
                    xytext=(-6, 0), textcoords="offset points", ha="right", va="bottom", fontsize=8.5, color=INK)
    ax.axhline(data["ceiling"], color=INK_2, linewidth=1, linestyle=(0, (1, 2)), zorder=2)
    naive = max(b["ms"] for b in data["baselines"].values())
    ax.annotate(f"ceiling set by the distance threshold ({data['ceiling']:.4f})", (naive, data["ceiling"]),
                xytext=(-6, -4), textcoords="offset points", ha="right", va="top", fontsize=8.5, color=INK_2)
    ax.set_xscale("log")
    ax.xaxis.set_major_formatter(FuncFormatter(_ms))
    ax.set_xlim(20, 4000)
    ax.set_ylim(0, 1.05)
    ax.set_xlabel(f"Time per query (median batch of {data['queries']}, log scale)", color=INK_2, fontsize=9.5)
    ax.set_ylabel(f"Recall@{data['k']}", color=INK_2, fontsize=9.5)
    ax.set_title(f"LSH vs exact search in Spark, {data['vectors']:,} vectors · ×n = numHashTables",
                 loc="left", fontsize=11, color=INK)
    ax.legend(loc="upper left", frameon=False, fontsize=9, labelcolor=INK)
    fig.tight_layout()
    return fig


def grid(data: dict):
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator

    fig, (rec, tim) = plt.subplots(1, 2, figsize=(10, 4.2), dpi=100)
    tables = sorted({p["tables"] for pts in data["series"].values() for p in pts})
    for ax in (rec, tim):
        _style(ax)
        ax.set_xscale("log", base=2)
        ax.xaxis.set_major_locator(FixedLocator(tables))
        ax.xaxis.set_minor_locator(NullLocator())
        ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _p: f"{x:g}"))
        ax.set_xlabel("numHashTables", color=INK_2, fontsize=9.5)
        ax.set_xlim(tables[0] / 1.3, tables[-1] * 1.9)
    ends = {"recall": [], "ms": []}
    for bucket, points in data["series"].items():
        for m in ends:
            ends[m].append((bucket, points[-1]["tables"], points[-1][m]))
    nudge = {"recall": _spread(ends["recall"], lambda a, b: b - a < 0.05),
             "ms": _spread(ends["ms"], lambda a, b: b / a < 1.25)}
    for (bucket, points), color, marker in zip(data["series"].items(), SERIES, MARKERS):
        xs = [p["tables"] for p in points]
        for ax, m in ((rec, "recall"), (tim, "ms")):
            ys = [p[m] for p in points]
            ax.plot(xs, ys, color=color, linewidth=2, marker=marker, markersize=8, markeredgecolor="white",
                    markeredgewidth=2, label=f"bucketLength {bucket:g}", zorder=3)
            ax.annotate(f"{bucket:g}", (xs[-1], ys[-1]), xytext=(9, nudge[m].get(bucket, 0)),
                        textcoords="offset points", va="center", fontsize=8.5, color=INK_2)
    rec.axhline(data["ceiling"], color=INK_2, linewidth=1, linestyle=(0, (1, 2)))
    rec.annotate("threshold ceiling", (tables[0] / 1.3, data["ceiling"]), xytext=(2, 4), textcoords="offset points",
                 fontsize=8.5, color=INK_2)
    rec.set_ylim(0, 1.05)
    rec.set_ylabel(f"Recall@{data['k']}", color=INK_2, fontsize=9.5)
    rec.set_title("Recall", loc="left", fontsize=11, color=INK)
    tim.set_yscale("log")
    tim.yaxis.set_major_formatter(FuncFormatter(_ms))
    for name, b in data["baselines"].items():
        tim.axhline(b["ms"], color=INK, linewidth=1, linestyle=(0, (4, 3)))
        tim.annotate(f"{name}: {_ms_label(b['ms'])}", (tables[-1] * 1.9, b["ms"]), xytext=(-2, 4),
                     textcoords="offset points", ha="right", fontsize=8.5, color=INK)
    tim.set_ylim(20, 4000)
    tim.set_ylabel(f"Time per query (median, batch of {data['queries']}, log scale)", color=INK_2, fontsize=9.5)
    tim.set_title("Time", loc="left", fontsize=11, color=INK)
    rec.legend(loc="lower right", frameon=False, fontsize=9, labelcolor=INK)
    fig.tight_layout()
    return fig


def main() -> None:
    ap = argparse.ArgumentParser(description="Charts of the LSH benchmark.")
    ap.add_argument("--results", type=Path, default=RESULTS / "lsh.json")
    ap.add_argument("--out", type=Path, default=FIGURES)
    args = ap.parse_args()

    import matplotlib
    matplotlib.use("Agg")  # files only, no window
    matplotlib.rcParams["svg.hashsalt"] = "smarthelix"  # same input, same SVG bytes
    matplotlib.rcParams["font.family"] = ["Segoe UI", "DejaVu Sans", "sans-serif"]

    data = chart_data(json.loads(args.results.read_text()))
    args.out.mkdir(parents=True, exist_ok=True)
    for name, make in (("lsh-recall-vs-time", recall_vs_time), ("lsh-grid", grid)):
        fig = make(data)
        fig.savefig(args.out / f"{name}.png", dpi=200, facecolor="white")
        fig.savefig(args.out / f"{name}.svg", facecolor="white", metadata={"Date": None})
        print(f"wrote {args.out / name}.png and .svg")


if __name__ == "__main__":
    main()
