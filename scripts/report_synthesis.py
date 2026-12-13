#!/usr/bin/env python3
"""Regenerate the LC2K benchmark report, aggregate JSON, and three figures."""

import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
from statistics import mean

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

ROOT = Path(__file__).resolve().parents[1]
DYNAMIC = ("executed_instructions", "executed_spills", "executed_reloads", "memory_traffic")
STATIC = ("static_instructions", "static_nors", "static_spills", "static_reloads", "scheduled_mir_pressure")
LABELS = {"masked-update": "Masked update", "dot": "Dot product",
          "dot-sparse": "Sparse dot product", "rolling-hash": "Rolling hash",
          "multiply": "Multiply", "multiply-pressure": "Multiply under pressure",
          "and-pressure": "AND under pressure", "mul15-pressure": "15× under pressure",
          "masked-update-fused": "Fused masked update"}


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


def aggregate(directory, design, proofs, manifest_hash):
    run, settings, rows = observations(directory)
    if run["frozen_manifest_sha256"] != manifest_hash:
        raise ValueError(f"run references a different frozen manifest: {directory}")
    standard = {(c["workload"], c["policy"], c["delta"]): i for i, c in settings.items() if not c["forced"]}
    count = {name: standard[name, "count-first", 0] for name in design["workloads"]}
    sweeps = {}
    for sweep in design["candidate_sweeps"]:
        shortest = min((r for r in proofs if r["operation"] == sweep["operation"]),
                       key=lambda r: (r["length"], r["demand_by_live_mask"][-1], r["id"]))["id"]
        for name in sweep["workloads"]:
            forced = {c["forced"].split("=")[1]: i for i, c in settings.items()
                      if c["workload"] == name and c["forced"]}
            sweeps[name] = {"policy": sweep["policy"], "delta": sweep["delta"], "baseline": shortest,
                            "candidates": {recipe: paired(forced[shortest], i, rows, settings)
                                           for recipe, i in forced.items()}}
    variants = {}
    for variant in design["variants"]:
        baseline, other, policy = (variant[k] for k in ("baseline", "variant", "policy"))
        variants[other] = {"baseline": baseline, "policy": policy,
                           **paired(standard[baseline, policy, 0], standard[other, policy, 0], rows, settings)}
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
        "applications": design["applications"], "runtime": runtime,
        "delta": max(design["register_first_deltas"]),
        "policies": {
            name: {
                str(delta): paired(count[name], standard[name, "register-first", delta], rows, settings)
                for delta in design["register_first_deltas"]
            } for name in design["workloads"]
        },
        "sweep": sweeps,
        "variants": variants,
    }


def figures(summary, search, proofs, out):
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.axisbelow": True, "svg.hashsalt": "lc2k-synthesis"})
    operations = sorted({r["operation"] for r in proofs})
    colors = {operation: plt.get_cmap("tab10")(i % 10) for i, operation in enumerate(operations)}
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
        label = operation
        if operation.startswith("mul:"):
            coefficient = int(operation[4:])
            if coefficient >= 2**31:
                label = f"mul:−{2**32 - coefficient}"
        ax.scatter([], [], color=color, label=label)
    ax.set(title="Verified recipe length and local register demand",
           xlabel="ADD/NOR instructions (overlapping costs offset horizontally)",
           ylabel="Peak live values with all inputs live out", xlim=(1.5, max(k[0] for k in points) + 0.6),
           ylim=(1.5, 4.5))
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

    delta = str(summary["delta"])
    names = [f"{LABELS[name]} (Δ={delta})" for name in summary["applications"]]
    pairs = [summary["policies"][name][delta] for name in summary["applications"]]
    names.append("15× under pressure (Δ=1)")
    pairs.append(summary["policies"]["mul15-pressure"]["1"])
    names.extend(LABELS[name] for name in summary["variants"])
    pairs.extend(summary["variants"].values())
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
        ax.barh([n - 0.19 for n in y], starts, height=0.34, color="#8da7bb", label="Baseline")
        ax.barh([n + 0.19 for n in y], ends, height=0.34, color="#296575", label="Paired comparison")
        ax.set(yticks=y, yticklabels=names, title=title)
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


def markdown(full, smoke, search, proofs, cycles):
    verified = len({op for row in search["runs"] for op in row["verified"]})
    text = [
        "# LC2K synthesis benchmark results", "",
        f"Smoke passed **{smoke['statuses'].get('pass', 0):,}** observations and full passed "
        f"**{full['statuses'].get('pass', 0):,}** across **{full['configurations']}** compiler configurations. "
        f"All row statuses in the full run were `{full['statuses']}`. "
        f"The compiled pool contains **{len(proofs)}** verified recipes. "
        f"The original bounded search verified **{verified}** distinct recipe IDs.", "",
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
             "## Constant multiplication under pressure", ""]
    pressure = full["policies"]["mul15-pressure"]["1"]
    if pressure["passing_pairs"]:
        text += ["Count-first uses the five-ADD recipe. Register-first at Δ=1 can select the six-ADD recipe "
                 "with lower local demand. The measurement includes the case that bypasses multiplication.", "",
                 "| Metric | Count-first | Register-first |", "|---|---:|---:|"]
        peak = pressure["static"]["scheduled_mir_pressure"]
        text.append(f"| Peak scheduled virtual registers | {peak['baseline']} | {peak['comparison']} |")
        for key, label in (("executed_instructions", "Executed instructions"),
                           ("executed_spills", "Executed spill stores"),
                           ("executed_reloads", "Executed reloads")):
            metric = pressure["dynamic"][key]
            text.append(f"| {label} (mean) | {metric['baseline_mean']:.2f} | {metric['comparison_mean']:.2f} |")
        inst = pressure["dynamic"]["executed_instructions"]
        text += ["", f"Register-first executed fewer instructions on {inst['wins']} inputs, tied on "
                      f"{inst['ties']}, and executed more on {inst['regressions']}.", ""]
    text += ["See the [full configuration record](full/run.json) for selected IDs and scheduled MIR pressure. "
             "The plain multiply and pressure candidate sweeps use one fixed register-first policy at Δ=1.", "",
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
    text += ["", "## Application variants", "",
             "These are paired LLVM IR benchmarks compiled at the same count-first setting. "
             "The [masked-update proof](masked-update-proof.json) verifies the four-NOR expression.", ""]
    for name, variant in full["variants"].items():
        if not variant["passing_pairs"]:
            text.append(f"- **{LABELS[name]}** had no passing pairs.")
            continue
        static = variant["static"]["static_instructions"]
        inst = variant["dynamic"]["executed_instructions"]
        traffic = variant["dynamic"]["memory_traffic"]
        equivalence = "matched" if variant["same_results_and_memory"] else "differed from"
        line = (f"- **{LABELS[name]}.** Return and memory {equivalence} the {LABELS[variant['baseline']].lower()} "
                f"across {variant['passing_pairs']} passing pairs. Static size changed from {static['baseline']} to "
                f"{static['comparison']} instructions, while the mean executed count changed from "
                f"{inst['baseline_mean']:.2f} to {inst['comparison_mean']:.2f}. "
                f"Mean memory traffic changed from {traffic['baseline_mean']:.2f} to {traffic['comparison_mean']:.2f}. "
                f"The executed count improved on {inst['wins']} inputs, tied on {inst['ties']}, "
                f"and regressed on {inst['regressions']}.")
        if name == "masked-update-fused":
            nors = variant["static"]["static_nors"]
            line += f" The final assembly used {nors['comparison']} NORs instead of {nors['baseline']}."
        text.append(line)
    if cycles:
        rows = defaultdict(dict)
        for r in cycles["rows"]:
            rows[r["workload"], r["policy"], r["delta"]][r["case"]] = r["timing"]
        text += ["", "## Optional cycle estimates", ""]
        trades = (("Dense and sparse dot products", "dot", "count-first", 0, "dot-sparse"),
                  ("15× pressure count-first and register-first", "mul15-pressure", "register-first", 1, "mul15-pressure"))
        for latency in map(str, cycles["memory_latencies"]):
            for label, base_name, policy, delta, name in trades:
                base, other = rows[base_name, "count-first", 0], rows[name, policy, delta]
                pairs = base.keys() & other.keys()
                if pairs:
                    a, b = (mean(x[case][latency]["cycles"] for case in pairs) for x in (base, other))
                    text.append(f"- **{label}.** At {latency}-cycle memory latency, the two means were "
                                f"{a:.2f} and {b:.2f} cycles under `{cycles['model']}`.")
    text += ["", "Only passing pairs contribute to comparisons. Counts exclude static data and include the wrapper "
             "and HALT in execution. Search seconds time the offline tool. The separate fresh toolchain build is recorded "
             "in [verification.json](verification.json).", "",
             "[Smoke rows](smoke/rows.jsonl.gz) · [Full rows](full/rows.jsonl.gz) · "
             "[Frozen inputs](manifest.json) · [Original search archive](../search.json)", ""]
    return "\n".join(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    results = ROOT / "results/synthesis"
    parser.add_argument("--smoke", type=Path, required=True)
    parser.add_argument("--full", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cycles", type=Path)
    parser.add_argument("--manifest", type=Path, default=results / "integration/manifest.json")
    args = parser.parse_args()
    manifest_hash = hashlib.sha256(args.manifest.read_bytes()).hexdigest()
    manifest = read(args.manifest)
    search = read(results / "search.json")
    proof_path = results / "proofs.json"
    if hashlib.sha256(proof_path.read_bytes()).hexdigest() != manifest["pool_sha256"]:
        parser.error("current recipe pool differs from frozen inputs")
    proofs = read(proof_path)["recipes"]
    cycles = read(args.cycles) if args.cycles else None
    if cycles and cycles["frozen_manifest_sha256"] != manifest_hash:
        parser.error("cycle estimate input manifest differs from benchmark runs")
    smoke, full = (aggregate(directory, manifest["config"], proofs, manifest_hash)
                   for directory in (args.smoke, args.full))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.json").write_text(json.dumps({"smoke": smoke, "full": full}, indent=2) + "\n")
    figures(full, search, proofs, args.out)
    (args.out / "REPORT.md").write_text(markdown(full, smoke, search, proofs, cycles))


if __name__ == "__main__":
    main()
