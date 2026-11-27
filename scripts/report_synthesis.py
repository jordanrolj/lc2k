#!/usr/bin/env python3
"""Regenerate the LC2K benchmark report, aggregate JSON, and three figures."""

import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
from statistics import mean

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

ROOT = Path(__file__).resolve().parents[1]
DYNAMIC = ("executed_instructions", "executed_spills", "executed_reloads", "memory_traffic")
STATIC = ("static_instructions", "static_spills", "static_reloads", "scheduled_mir_pressure")
LABELS = {"masked-update": "Masked update", "dot": "Dot product",
          "dot-sparse": "Sparse dot product", "rolling-hash": "Rolling hash",
          "multiply": "Multiply", "multiply-pressure": "Multiply under pressure",
          "and-pressure": "AND under pressure"}


def read(path):
    if path.suffix == ".gz":
        with gzip.open(path, "rt") as archive:
            return json.load(archive)
    return json.loads(path.read_text())


def observations(directory):
    manifest = read(directory / "run.json")
    settings = {int(k): v for k, v in manifest["configurations"].items()}
    rows = defaultdict(dict)
    with gzip.open(directory / "rows.jsonl.gz", "rt") as stream:
        for line in stream:
            row = json.loads(line)
            rows[row["configuration"]][row["case"]] = row
    return manifest, settings, rows


def paired(left, right, rows, settings):
    samples = [(rows[left][case], rows[right][case]) for case in sorted(rows[left].keys() & rows[right].keys())
               if rows[left][case]["status"] == rows[right][case]["status"] == "pass"]
    result = {"passing_pairs": len(samples), "dynamic": {}, "static": {}}
    if not samples:
        return result
    result["same_results_and_memory"] = all(a["result"] == b["result"] and a["memory"] == b["memory"]
                                            for a, b in samples)
    for key in DYNAMIC:
        base = [a[key] for a, _ in samples]
        variant = [b[key] for _, b in samples]
        delta = [b - a for a, b in zip(base, variant)]
        result["dynamic"][key] = {
            "baseline_mean": mean(base), "comparison_mean": mean(variant),
            "delta_mean": mean(delta), "min_delta": min(delta), "max_delta": max(delta),
            "mean_absolute_delta": mean(map(abs, delta)), "max_absolute_delta": max(map(abs, delta)),
            "changed_from_zero": sum(a == 0 and b != 0 for a, b in zip(base, variant)),
            "wins": sum(d < 0 for d in delta), "ties": delta.count(0), "regressions": sum(d > 0 for d in delta),
        }
    for key in STATIC:
        base, variant = (settings[i]["metrics"][key] for i in (left, right))
        result["static"][key] = {"baseline": base, "comparison": variant,
                                 "absolute_delta": abs(variant - base),
                                 "changed_from_zero": base == 0 and variant != 0}
    return result


def aggregate(directory, design):
    run, settings, rows = observations(directory)
    standard = {(c["workload"], c["policy"], c["delta"]): i for i, c in settings.items() if not c["forced"]}
    applications = design["applications"]
    variant = design["variant"]
    count = {name: standard[name, "count-first", 0] for name in design["workloads"]}
    runtime = {}
    for name in ("multiply", "multiply-pressure"):
        i = count[name]
        good = [r for r in rows[i].values() if r["status"] == "pass"]
        runtime[name] = {
            **settings[i]["metrics"],
            "observations": len(good),
            "means": {metric: mean(r[metric] for r in good) for metric in DYNAMIC} if good else {},
            "loop_visits": dict(Counter(r["loop_visits"][0] for r in good)),
        }
    return {
        "suite": run["suite"], "statuses": run["statuses"], "configurations": len(settings),
        "applications": applications, "runtime": runtime, "delta": design["delta"],
        "policies": {
            name: {
                str(delta): paired(count[name], standard[name, "register-first", delta], rows, settings)
                for delta in (0, design["delta"])
            } for name in design["workloads"]
        },
        "sweep": {name: {
            c["forced"].split("=")[1]: paired(count[name], i, rows, settings)
            for i, c in settings.items() if c["workload"] == name and c["forced"]
        } for name in design["candidate_sweep"]["workloads"]},
        "variant": paired(standard[variant["baseline"], variant["policy"], 0],
                          standard[variant["variant"], variant["policy"], 0], rows, settings),
    }


def figures(summary, search, proofs, out):
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.axisbelow": True, "svg.hashsalt": "lc2k-synthesis"})
    colors = {"and": "#3462a4", "or": "#c56a39", "mul:15": "#358172"}
    fig, ax = plt.subplots(figsize=(7.2, 4.2), layout="constrained")
    points = defaultdict(Counter)
    for record in proofs:
        cost = (record["length"], record["demand_by_live_mask"][-1])
        points[cost][record["operation"]] += 1
    for (length, demand), colocated in points.items():
        for index, (operation, count) in enumerate(sorted(colocated.items())):
            x = length + 0.18 * (index - (len(colocated) - 1) / 2)
            ax.scatter(x, demand, s=140, color=colors[operation])
            ax.annotate(str(count), (x, demand), color="white", weight="bold", ha="center", va="center")
    for operation, color in colors.items():
        ax.scatter([], [], color=color, label=operation)
    ax.set(title="Verified recipe length and local register demand",
           xlabel="ADD/NOR instructions (overlapping costs offset horizontally)",
           ylabel="Peak live values with all inputs live out", xlim=(1.5, 5.5), ylim=(1.5, 4.5))
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    ax.grid(alpha=0.18)
    ax.legend(title="Request", frameon=False)
    save_figure(fig, out / "recipe-costs.svg")

    bounds = sorted({row["max_length"] for row in search["runs"]})
    groups = [[row for row in search["runs"] if row["max_length"] == bound] for bound in bounds]
    fig, axes = plt.subplots(1, 2, figsize=(9.2, 4.2), layout="constrained")
    for rows in groups:
        bound = rows[0]["max_length"]
        coverage = len([r for r in rows if r["verified"]])
        for ax, x in zip(axes, (sum(r["candidates_examined"] for r in rows), sum(r["seconds"] for r in rows))):
            ax.scatter(x, coverage, color="#3462a4", s=60)
            ax.annotate(f"L={bound}", (x, coverage), xytext=(5, -12 if coverage == 3 else 6),
                        textcoords="offset points")
    for ax, label in zip(axes, ("Candidate sequences examined", "Offline search seconds")):
        ax.set(xlabel=label, ylabel="Requested operations with a proof", ylim=(-0.2, 3.4),
               yticks=range(len(search["operations"]) + 1), xscale="log")
        ax.grid(alpha=0.18)
    fig.suptitle("Search coverage at fixed length bounds")
    save_figure(fig, out / "search-coverage.svg")

    names = summary["applications"] + ["dot variant"]
    delta = str(summary["delta"])
    pairs = [summary["policies"][name][delta] for name in summary["applications"]] + [summary["variant"]]
    fig, axes = plt.subplots(2, 2, figsize=(12.5, 6.3), layout="constrained")
    specs = (("static", "static_instructions", "Static instructions"),
             ("dynamic", "executed_instructions", "Mean executed instructions"),
             ("dynamic", "executed_spills", "Mean executed spill stores"),
             ("dynamic", "executed_reloads", "Mean executed reloads"))
    for ax, (kind, key, title) in zip(axes.flat, specs):
        metrics = [p[kind].get(key) for p in pairs]
        starts = [m.get("baseline", m.get("baseline_mean")) if m else 0 for m in metrics]
        ends = [m.get("comparison", m.get("comparison_mean")) if m else 0 for m in metrics]
        y = list(range(len(pairs)))
        ax.barh([n - 0.19 for n in y], starts, height=0.34, color="#8da7bb", label="Count-first")
        ax.barh([n + 0.19 for n in y], ends, height=0.34, color="#296575",
                label=f"Register-first Δ={delta} / sparse variant")
        ax.set(yticks=y, yticklabels=[LABELS.get(n, "Dot → sparse") for n in names], title=title)
        ax.invert_yaxis()
        ax.grid(axis="x", alpha=0.18)
        for position, (left, right, metric) in enumerate(zip(starts, ends, metrics)):
            text = f"{left:.1f} / {right:.1f}"
            if kind == "dynamic" and key != "executed_instructions" and metric:
                text += f"   |Δ|={metric['mean_absolute_delta']:.1f}"
            ax.annotate(text if metric else "No passing pairs", (max(left, right), position),
                        xytext=(5, 0), textcoords="offset points", va="center", fontsize=8)
        ax.set_xlim(0, max(1, *(starts + ends)) * 1.52)
    axes[0, 0].legend(frameon=False, fontsize=8)
    fig.suptitle("Paired program counts on the same inputs")
    save_figure(fig, out / "paired-counts.svg")


def save_figure(fig, path):
    fig.savefig(path, metadata={"Date": None})
    # Matplotlib pads path lines with spaces. SVG path parsing treats the
    # remaining line breaks as separators, so keep the archived text clean.
    path.write_text("\n".join(line.rstrip() for line in path.read_text().splitlines()) + "\n")
    plt.close(fig)


def markdown(full, smoke, search, cycles):
    verified = len({op for row in search["runs"] for op in row["verified"]})
    text = [
        "# LC2K synthesis benchmark results", "",
        f"Smoke passed **{smoke['statuses'].get('pass', 0):,}** observations and full passed "
        f"**{full['statuses'].get('pass', 0):,}** across **{full['configurations']}** compiler configurations. "
        f"All row statuses in the full run were `{full['statuses']}`. "
        f"The archived search verified **{verified}** distinct recipe IDs.", "",
        "![Recipe length against local register demand](recipe-costs.svg)", "",
        "![Search coverage against candidates examined and elapsed time](search-coverage.svg)", "",
        "![Absolute counts and paired spill differences](paired-counts.svg)", "",
        "## Policy and candidate comparison", "",
    ]
    delta = str(full["delta"])
    for name in full["applications"]:
        pair = full["policies"][name][delta]
        if not pair["passing_pairs"]:
            text.append(f"- **{LABELS[name]}** had no passing pairs.")
            continue
        inst = pair["dynamic"]["executed_instructions"]
        stores, loads = (pair["dynamic"][k] for k in ("executed_spills", "executed_reloads"))
        text.append(
            f"- **{LABELS[name]}** averaged {inst['baseline_mean']:.2f} versus {inst['comparison_mean']:.2f} "
            f"executed instructions. Mean absolute spill-store and reload differences were "
            f"{stores['mean_absolute_delta']:.2f} and {loads['mean_absolute_delta']:.2f}. "
            f"Instruction wins, ties, and regressions were {inst['wins']}, {inst['ties']}, and {inst['regressions']}."
        )
    text += ["", "The candidate sweep and all Δ=0 comparisons are recorded in [summary.json](summary.json).", "",
             "## Full-width runtime multiplication", ""]
    for name, result in full["runtime"].items():
        m = result["means"]
        if not m:
            text.append(f"- **{LABELS[name]}** had no passing observations.")
            continue
        text.append(f"- **{LABELS[name]}** peaked at {result['scheduled_mir_pressure']} live scheduled virtual registers. "
                    f"It emitted {result['static_instructions']} static instructions including the wrapper, "
                    f"{result['static_spills']} static spill stores, and {result['static_reloads']} static reloads. "
                    f"It averaged {m['executed_instructions']:.2f} executed instructions, "
                    f"{m['executed_spills']:.2f} spill stores, {m['executed_reloads']:.2f} reloads, and "
                    f"{m['memory_traffic']:.2f} total memory accesses. Loop visit histogram {result['loop_visits']}.")
    variant = full["variant"]
    if variant["passing_pairs"]:
        static = variant["static"]["static_instructions"]
        inst = variant["dynamic"]["executed_instructions"]
        traffic = variant["dynamic"]["memory_traffic"]
        equivalence = "matched" if variant["same_results_and_memory"] else "differed from"
        text += ["", "## Application variant", "",
                 f"The sparse dot product is benchmark-only IR. Its return and memory {equivalence} the dense "
                 f"dot product across {variant['passing_pairs']} passing pairs. Static size rose from {static['baseline']} to "
                 f"{static['comparison']} instructions, while the mean executed count changed from "
                 f"{inst['baseline_mean']:.2f} to {inst['comparison_mean']:.2f}. "
                 f"Mean memory traffic changed from {traffic['baseline_mean']:.2f} to {traffic['comparison_mean']:.2f}. "
                 f"The executed count improved on {inst['wins']} inputs, tied on {inst['ties']}, "
                 f"and regressed on {inst['regressions']}."]
    if cycles:
        rows = {(r["workload"], r["case"]): r for r in cycles["rows"]}
        text += ["", "## Optional cycle estimates", ""]
        for latency in map(str, cycles["memory_latencies"]):
            dense, sparse = [mean(r["timing"][latency]["cycles"] for (n, _), r in rows.items() if n == name)
                             for name in ("dot", "dot-sparse")]
            text.append(f"- With {latency}-cycle data memory, the dense and sparse dot products averaged "
                        f"{dense:.2f} and {sparse:.2f} cycles under `{cycles['model']}`.")
    text += ["", "Only passing pairs contribute to comparisons. Counts exclude static data and include the wrapper "
             "and HALT in execution. Search seconds time the offline tool. The separate fresh toolchain build is recorded "
             "in [verification.json](verification.json).", "",
             "[Smoke rows](smoke/rows.jsonl.gz) · [Full rows](full/rows.jsonl.gz) · "
             "[Frozen inputs](manifest.json) · [Search archive](search.json)", ""]
    return "\n".join(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", type=Path, required=True)
    parser.add_argument("--full", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cycles", type=Path)
    args = parser.parse_args()
    results = ROOT / "results/synthesis"
    design = read(results / "manifest.json")["config"]
    search = read(results / "search.json")
    proofs = read(results / "proofs.json")["recipes"]
    smoke, full = (aggregate(directory, design) for directory in (args.smoke, args.full))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.json").write_text(json.dumps({"smoke": smoke, "full": full}, indent=2) + "\n")
    figures(full, search, proofs, args.out)
    (args.out / "REPORT.md").write_text(markdown(full, smoke, search, read(args.cycles) if args.cycles else None))


if __name__ == "__main__":
    main()
