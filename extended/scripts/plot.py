#!/usr/bin/env python3
"""Validate Week 4 measurements and generate tables, figures, and a short report."""
from collections import defaultdict
import argparse
import csv
import json
import os
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from synth.cli import pool_identity_hash, read_json, select_candidate, stable_digest, write_json

POOL = ROOT / "recipes/generated/pool.json"
SEARCH = ROOT / "results/week4/search-coverage.json"
INSTRUCTIONS = "dynamic_complete_program_instructions"
SPILL_STORES = "dynamic_allocator_spill_stores"
SPILL_LOADS = "dynamic_allocator_reload_loads"


def write_csv(path, rows, columns):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def read_measurements(directory, row):
    if row["status"] != "passed":
        return []
    path = directory / row["evidence"] / "execution.jsonl"
    observations = [json.loads(line) for line in path.read_text().splitlines()]
    if len(observations) != row["cases"]:
        raise ValueError(f"{row['workload']}: observed case count differs from the runner")
    for index, observation in enumerate(observations):
        if (observation["index"] != index or "error" in observation
                or observation["return_word"] != observation["expected_return"]):
            raise ValueError(f"{row['workload']}: invalid execution evidence at case {index}")
    for metric, expected in row["dynamic_totals"].items():
        observed = sum(case["metrics"][metric] for case in observations)
        if observed != expected:
            raise ValueError(f"{row['workload']}: {metric} total disagrees with case records")
    return observations


def mean_metric(observations, metric):
    return statistics.mean(case["metrics"].get(metric, 0) for case in observations)


def flatten_rows(rows, measurements):
    output = []
    for index, row in enumerate(rows):
        record = {"workload": row["workload"], "family": row["family"],
                  "variant": row["metadata"].get("variant", ""),
                  "pair_group": row["metadata"].get("pair_group", ""),
                  "mode": row["mode"], "allowance": row["allowance"],
                  "candidate_id": row.get("forced_candidate") or "",
                  "status": row["status"], "cases": row.get("cases", 0),
                  "error": row.get("error", ""), "evidence": row["evidence"],
                  "input_hash": row["input_hash"], "oracle_hash": row["oracle_hash"],
                  "compile_median_seconds": row.get("compile_median_seconds")}
        if row["status"] == "passed":
            record.update(row["static"])
            for metric in row["dynamic_totals"]:
                record["mean_" + metric] = mean_metric(measurements[index], metric)
            record["peak_live_virtual_gprs"] = row["mir"]["peak_live_virtual_gprs"]
            record["scheduled_recipe_instructions"] = row["mir"].get("scheduled_recipe_instructions")
            record["live_through_source_count"] = row["mir"].get("source_count")
            record["selected_ids"] = ",".join(item["candidate_id"] for item in row["recipes"])
            for column, field in (("recipe_instruction_counts", "instruction_count"),
                                  ("recipe_register_demands", "register_demand"),
                                  ("recipe_preservation_masks", "preservation_mask")):
                record[column] = ",".join(str(item[field]) for item in row["recipes"])
            record["compile_samples_seconds"] = json.dumps(row["compile_seconds"])
        output.append(record)
    return output


def compare(base, variant, base_data, variant_data, kind):
    if (base["input_hash"] != variant["input_hash"]
            or base["oracle_hash"] != variant["oracle_hash"]
            or len(base_data) != len(variant_data)):
        raise ValueError(f"{base['workload']}: comparisons require identical cases")
    for a, b in zip(base_data, variant_data):
        if a["index"] != b["index"] or a["expected_return"] != b["expected_return"]:
            raise ValueError("comparison pairs do not share the same oracle output")
    count = len(base_data)
    differences = [a["metrics"][INSTRUCTIONS] - b["metrics"][INSTRUCTIONS]
                   for a, b in zip(base_data, variant_data)]
    base_mean = mean_metric(base_data, INSTRUCTIONS)
    variant_mean = mean_metric(variant_data, INSTRUCTIONS)
    record = {"kind": kind, "family": base["family"], "group": base["metadata"].get("pair_group", base["workload"]),
              "baseline": base["workload"] + " / " + base["mode"] + f" Δ={base['allowance']}",
              "comparison": variant["workload"] + " / " + variant["mode"] + f" Δ={variant['allowance']}",
              "baseline_candidate": base.get("forced_candidate") or "",
              "comparison_candidate": variant.get("forced_candidate") or "",
              "input_hash": base["input_hash"], "oracle_hash": base["oracle_hash"],
              "cases": count,
              "baseline_static_kernel_instructions": base["static"]["static_kernel_instructions"],
              "comparison_static_kernel_instructions": variant["static"]["static_kernel_instructions"],
              "baseline_mean_dynamic_instructions": base_mean,
              "comparison_mean_dynamic_instructions": variant_mean,
              "mean_dynamic_instructions_saved": statistics.mean(differences),
              "dynamic_reduction_percent": 100 * (base_mean - variant_mean) / base_mean,
              "wins": sum(delta > 0 for delta in differences),
              "ties": sum(delta == 0 for delta in differences),
              "regressions": sum(delta < 0 for delta in differences),
              "baseline_mean_spill_stores": mean_metric(base_data, SPILL_STORES),
              "comparison_mean_spill_stores": mean_metric(variant_data, SPILL_STORES),
              "baseline_mean_spill_loads": mean_metric(base_data, SPILL_LOADS),
              "comparison_mean_spill_loads": mean_metric(variant_data, SPILL_LOADS),
              "mean_spill_stores_saved": mean_metric(base_data, SPILL_STORES) - mean_metric(variant_data, SPILL_STORES),
              "mean_spill_loads_saved": mean_metric(base_data, SPILL_LOADS) - mean_metric(variant_data, SPILL_LOADS),
              "baseline_mean_total_loads": mean_metric(base_data, "dynamic_loads"),
              "comparison_mean_total_loads": mean_metric(variant_data, "dynamic_loads"),
              "baseline_mean_total_stores": mean_metric(base_data, "dynamic_stores"),
              "comparison_mean_total_stores": mean_metric(variant_data, "dynamic_stores"),
              "mean_total_loads_saved": mean_metric(base_data, "dynamic_loads") - mean_metric(variant_data, "dynamic_loads"),
              "mean_total_stores_saved": mean_metric(base_data, "dynamic_stores") - mean_metric(variant_data, "dynamic_stores"),
              "baseline_mean_branches": mean_metric(base_data, "dynamic_beq"),
              "comparison_mean_branches": mean_metric(variant_data, "dynamic_beq"),
              "baseline_mean_multiply_header_visits": mean_metric(base_data, "multiply_header_visits"),
              "comparison_mean_multiply_header_visits": mean_metric(variant_data, "multiply_header_visits"),
              "baseline_compile_median_seconds": base.get("compile_median_seconds"),
              "comparison_compile_median_seconds": variant.get("compile_median_seconds")}
    return record


def pairs(rows, measurements, pool):
    result = []
    by_workload = defaultdict(list)
    for index, row in enumerate(rows):
        by_workload[row["workload"]].append(index)
    for indices in by_workload.values():
        base_index = next((i for i in indices if rows[i]["status"] == "passed"
                           and rows[i]["mode"] == "synth-count" and rows[i]["allowance"] == 0
                           and not rows[i].get("forced_candidate")), None)
        if base_index is None:
            continue
        for index in indices:
            row = rows[index]
            if index == base_index or row["status"] != "passed":
                continue
            result.append(compare(rows[base_index], row, measurements[base_index], measurements[index], "policy"))

    baseline_variants = {"mask": ("separate", "fused"),
                         "runtime": ("one-bit", "two-bit"),
                         "filter": ("one-bit", "two-bit"),
                         "sparse": ("dense", "skip")}
    groups = defaultdict(dict)
    for index, row in enumerate(rows):
        if row["status"] == "passed" and row["mode"] == "synth-count" and row["allowance"] == 0:
            key = (row["family"], row["metadata"].get("pair_group"))
            groups[key][row["metadata"].get("variant")] = index
    for (family, _), members in groups.items():
        if family in baseline_variants:
            a, b = baseline_variants[family]
            if a in members and b in members:
                left, right = members[a], members[b]
                result.append(compare(rows[left], rows[right], measurements[left], measurements[right], "application-variant"))

    candidates = defaultdict(dict)
    for c in pool["candidates"]:
        candidates[c["operation_key"]][c["candidate_id"]] = c
    for indices in by_workload.values():
        sweep = [i for i in indices if rows[i]["family"] == "sweep" and rows[i]["status"] == "passed"]
        if not sweep:
            continue
        key = rows[sweep[0]]["metadata"]["operation_key"]
        group = list(candidates[key].values())
        baseline_id = select_candidate(group, 1)["candidate_id"]
        base_index = next((i for i in sweep if rows[i]["forced_candidate"] == baseline_id), None)
        if base_index is None:
            raise ValueError(f"{key} sweep omitted the count-first candidate")
        for index in sweep:
            if index != base_index:
                result.append(compare(rows[base_index], rows[index], measurements[base_index], measurements[index], "candidate-sweep"))
    return result


def candidate_frontiers(pool):
    groups = defaultdict(list)
    for c in pool["candidates"]:
        groups[c["operation_key"]].append(c)
    frontiers = []
    for key, candidates in sorted(groups.items()):
        arity = len(candidates[0]["input_order"])
        for mask in range(1 << arity):
            points = defaultdict(list)
            for c in candidates:
                point = (c["instruction_count"], c["register_demand_by_preservation_mask"][str(mask)])
                points[point].append(c["candidate_id"])
            for length, demand in sorted(points):
                if any((other_length, other_demand) != (length, demand)
                       and other_length <= length and other_demand <= demand
                       for other_length, other_demand in points):
                    continue
                frontiers.append({"operation_key": key, "preservation_mask": mask,
                                  "instruction_count": length, "register_demand": demand,
                                  "candidate_count": len(points[length, demand]),
                                  "candidate_ids": ",".join(sorted(points[length, demand])),
                                  "count_selected": select_candidate(candidates, mask)["candidate_id"] in points[length, demand],
                                  "regs_one_selected": select_candidate(candidates, mask, "synth-regs", 1)["candidate_id"] in points[length, demand]})
    return frontiers


def search_rows(search):
    runs = sorted(search["bounds"], key=lambda r: (r["grammar"], r["length"]))
    cumulative = defaultdict(lambda: {"extensions": 0, "live": 0, "seconds": 0.0})
    output = []
    for row in runs:
        total = cumulative[row["grammar"]]
        total["extensions"] += row["operand_extensions_examined"]
        total["live"] += row["live_programs_evaluated"]
        total["seconds"] += row["seconds"]
        output.append({"grammar": row["grammar"], "length": row["length"],
                       "stop_reason": row["stop_reason"], "target_count": row["target_count"],
                       "solved_targets": row["solved_targets"],
                       "target_coverage_percent": 100 * row["solved_targets"] / row["target_count"],
                       "verified_sequences": row["verified_sequences"],
                       "sample_matches": row["sample_matches"],
                       "shortlisted_sequences": row["shortlisted_sequences"],
                       "operand_extensions_examined": row["operand_extensions_examined"],
                       "live_programs_evaluated": row["live_programs_evaluated"],
                       "search_seconds": row["seconds"], "cumulative_extensions": total["extensions"],
                       "cumulative_live_programs": total["live"], "cumulative_seconds": total["seconds"]})
    return output


def chart_style():
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10,
                         "axes.spines.top": False, "axes.spines.right": False,
                         "figure.facecolor": "white", "axes.facecolor": "white",
                         "axes.titleweight": "bold", "savefig.facecolor": "white",
                         "axes.grid": True, "grid.alpha": .18, "grid.linewidth": .8})
    return plt


def save_figure(fig, directory, name):
    fig.savefig(directory / f"{name}.png", dpi=220, bbox_inches="tight")
    fig.savefig(directory / f"{name}.pdf", bbox_inches="tight",
                metadata={"CreationDate": None, "ModDate": None})


def application_chart(paired, figures):
    plt = chart_style()
    selected = [p for p in paired if p["kind"] == "application-variant"
                and p["family"] in ("mask", "runtime", "filter")]
    selected += [p for p in paired if p["kind"] == "policy" and p["family"] in ("filter", "hash")
                 and p["comparison"].endswith("Δ=1")]
    if not selected:
        return
    selected.sort(key=lambda p: (p["family"], p["group"]))
    labels = [p["group"] + (" / register policy" if p["kind"] == "policy" else "") for p in selected]
    values = [p["dynamic_reduction_percent"] for p in selected]
    palette = {"mask": "#2A9D8F", "runtime": "#2176AE", "sparse": "#815AC0", "filter": "#D96C3F", "hash": "#D96C3F"}
    fig, ax = plt.subplots(figsize=(11, max(4, .54 * len(selected) + 1.6)))
    bars = ax.barh(range(len(selected)), values, color=[palette[p["family"]] for p in selected], height=.7)
    ax.axvline(0, color="#17243A", lw=1.1)
    ax.set_yticks(range(len(selected)), labels)
    ax.invert_yaxis()
    ax.set_xlabel("Mean complete-program instructions saved (%)")
    ax.set_title("Application kernels on the frozen input set", loc="left", pad=14)
    ax.set_axisbelow(True)
    for bar, value in zip(bars, values):
        ax.text(value + (0.4 if value >= 0 else -.4), bar.get_y() + bar.get_height()/2,
                f"{value:+.1f}%", va="center", ha="left" if value >= 0 else "right", fontsize=9)
    ax.margins(x=.13)
    fig.text(.125, .01, "Positive means fewer simulated instructions. Wrapper and HALT are included; these are not cycle measurements.",
             fontsize=8, color="#536173")
    save_figure(fig, figures, "applications")
    plt.close(fig)


def sparsity_chart(rows, figures):
    plt = chart_style()
    values = defaultdict(dict)
    for row in rows:
        if row["family"] == "sparse" and row["status"] == "passed" and row["mode"] == "synth-count":
            values[row["metadata"]["zero_count"]][row["metadata"]["variant"]] = row
    if not values:
        return
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    for variant, color in (("dense", "#2176AE"), ("skip", "#2A9D8F")):
        x = sorted(z for z in values if variant in values[z])
        axes[0].plot(x, [values[z][variant]["dynamic_totals"][INSTRUCTIONS] / values[z][variant]["cases"] for z in x],
                     marker="o", lw=2.2, color=color, label=variant)
        axes[1].plot(x, [(values[z][variant]["dynamic_totals"]["dynamic_loads"]
                          + values[z][variant]["dynamic_totals"]["dynamic_stores"]) / values[z][variant]["cases"] for z in x],
                     marker="o", lw=2.2, color=color, label=variant)
    for ax in axes:
        ax.set_xticks(sorted(values))
        ax.set_xlabel("Known zero products among eight")
        ax.legend(frameon=False)
        ax.set_axisbelow(True)
    axes[0].set_ylabel("Mean complete-program instructions")
    axes[1].set_ylabel("Mean executed loads + stores, all sources")
    fig.suptitle("Sparse dot product under identical input pairs", x=.11, ha="left", weight="bold")
    fig.tight_layout(rect=(0, .04, 1, .94))
    save_figure(fig, figures, "sparsity")
    plt.close(fig)


def policy_chart(paired, figures):
    plt = chart_style()
    selected = [p for p in paired if p["kind"] == "policy" and p["comparison"].endswith("Δ=1")
                and p["family"] in ("filter", "hash", "control", "multiply-context", "runtime")]
    if not selected:
        return
    selected.sort(key=lambda p: (p["family"], p["group"]))
    labels = [p["group"] for p in selected]
    y = list(range(len(selected)))
    fig, (left, right) = plt.subplots(1, 2, figsize=(13, max(3.7, .55 * len(selected) + 1.5)), sharey=True)
    instruction_savings = [p["mean_dynamic_instructions_saved"] for p in selected]
    spill_savings = [p["mean_spill_stores_saved"] + p["mean_spill_loads_saved"] for p in selected]
    for ax, values in ((left, instruction_savings), (right, spill_savings)):
        ax.barh(y, values, height=.65,
                color=["#2A9D8F" if value > 0 else "#D96C3F" if value < 0 else "#A7B0BE"
                       for value in values])
        ax.axvline(0, color="#17243A", lw=1)
        ties = [index for index, value in enumerate(values) if value == 0]
        ax.scatter([0] * len(ties), ties, color="#A7B0BE", s=18, zorder=3)
        ax.margins(x=.08)
        ax.set_axisbelow(True)
    left.set_yticks(y, labels)
    left.invert_yaxis()
    left.set_xlabel("Mean complete-program instructions saved")
    right.set_xlabel("Mean executed spill loads + stores saved")
    fig.suptitle("Register-first policy vs instruction-first in fixed contexts", x=.1, ha="left", weight="bold")
    fig.text(.1, .015, "Positive values favor register-first. Gray dots mark exact ties.",
             fontsize=8, color="#536173")
    fig.tight_layout(rect=(0, .035, 1, .94))
    save_figure(fig, figures, "policy-pressure")
    plt.close(fig)


def multiplication_chart(paired, figures):
    plt = chart_style()
    selected = sorted((p for p in paired if p["kind"] == "application-variant" and p["family"] in ("runtime", "filter")),
                      key=lambda p: p["group"])
    if not selected:
        return
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2))
    x = list(range(len(selected)))
    for ax, before, after, ylabel in (
        (axes[0], "baseline_mean_dynamic_instructions", "comparison_mean_dynamic_instructions",
         "Mean complete-program instructions"),
        (axes[1], "baseline_static_kernel_instructions", "comparison_static_kernel_instructions",
         "Static kernel instructions"),
    ):
        ax.bar([v - .19 for v in x], [p[before] for p in selected], width=.36, color="#2176AE", label="one bit / round")
        ax.bar([v + .19 for v in x], [p[after] for p in selected], width=.36, color="#E8A347", label="two bits / round")
        ax.set_xticks(x, [p["group"] for p in selected])
        ax.set_ylabel(ylabel)
        ax.set_axisbelow(True)
    axes[0].legend(frameon=False)
    fig.suptitle("Runtime multiply in fixed-size kernels", x=.1, ha="left", weight="bold")
    fig.tight_layout(rect=(0, .02, 1, .94))
    save_figure(fig, figures, "runtime-multiplication")
    plt.close(fig)


def frontier_chart(frontiers, figures):
    plt = chart_style()
    by_key = defaultdict(list)
    for row in frontiers:
        if row["preservation_mask"] in (1, 3):
            by_key[row["operation_key"]].append(row)
    interesting = [key for key, points in by_key.items() if len(points) > 1]
    if not interesting:
        return
    interesting.sort(key=lambda key: (int(key.split(":")[1]) if key.startswith("mul:") else 0, key))
    columns = 3
    rows = (len(interesting) + columns - 1) // columns
    fig, axes = plt.subplots(rows, columns, figsize=(12, max(4, rows * 2.45)), squeeze=False)
    for key, ax in zip(interesting, axes.flat):
        points = sorted(by_key[key], key=lambda p: p["instruction_count"])
        ax.plot([p["instruction_count"] for p in points], [p["register_demand"] for p in points],
                color="#2176AE", marker="o", lw=1.6)
        for p in points:
            if p["count_selected"]:
                ax.scatter(p["instruction_count"], p["register_demand"], s=75, marker="s", color="#D96C3F", zorder=3)
            if p["regs_one_selected"]:
                ax.scatter(p["instruction_count"], p["register_demand"], s=45, marker="o", color="#2A9D8F", zorder=4)
        ax.set_title(key.replace("mul:", "× "), loc="left", fontsize=10)
        ax.set_xticks(sorted({p["instruction_count"] for p in points}))
        ax.set_yticks(sorted({p["register_demand"] for p in points}))
        ax.set_axisbelow(True)
    for ax in list(axes.flat)[len(interesting):]:
        ax.axis("off")
    fig.suptitle("Verified frontier when all inputs survive", x=.08, ha="left", weight="bold")
    fig.text(.08, .015, "Orange square: instruction first. Green circle: register first with Δ=1. Every preservation mask appears in frontiers.csv.",
             fontsize=8, color="#536173")
    fig.tight_layout(rect=(0, .03, 1, .96))
    save_figure(fig, figures, "frontier-highlights")
    plt.close(fig)


def all_frontiers(frontiers, figures):
    from matplotlib.backends.backend_pdf import PdfPages
    plt = chart_style()
    by_key = defaultdict(lambda: defaultdict(list))
    for point in frontiers:
        by_key[point["operation_key"]][point["preservation_mask"]].append(point)
    keys = sorted(by_key, key=lambda key: (0, key) if not key.startswith("mul:") else (1, int(key.split(":")[1])))
    colors = ("#2176AE", "#2A9D8F", "#D96C3F", "#815AC0")
    with PdfPages(figures / "frontiers-all-masks.pdf",
                  metadata={"Title": "LC2K verified per-operation frontiers", "CreationDate": None, "ModDate": None}) as pdf:
        for page_number, start in enumerate(range(0, len(keys), 9), 1):
            fig, axes = plt.subplots(3, 3, figsize=(11.7, 9.3), squeeze=False)
            for key, ax in zip(keys[start:start + 9], axes.flat):
                for mask, points in sorted(by_key[key].items()):
                    ordered = sorted(points, key=lambda p: p["instruction_count"])
                    ax.plot([p["instruction_count"] for p in ordered],
                            [p["register_demand"] for p in ordered],
                            color=colors[mask], marker="o", lw=1.6, label=f"mask {mask}")
                ax.set_title(key, fontsize=9, loc="left")
                ax.set_xlabel("Instructions", fontsize=8)
                ax.set_ylabel("Live registers", fontsize=8)
                ax.legend(frameon=False, fontsize=7, ncol=2)
                ax.set_axisbelow(True)
            for ax in list(axes.flat)[len(keys[start:start + 9]):]:
                ax.axis("off")
            fig.suptitle(f"Verified frontier by input-preservation mask · page {page_number}",
                         x=.06, ha="left", weight="bold")
            fig.tight_layout(rect=(0, .015, 1, .965))
            fig.savefig(figures / f"frontiers-all-masks-{page_number:02d}.png", dpi=180,
                        bbox_inches="tight")
            pdf.savefig(fig, bbox_inches="tight")
            plt.close(fig)


def search_chart(search, figures):
    plt = chart_style()
    by_grammar = defaultdict(list)
    for row in search:
        by_grammar[row["grammar"]].append(row)
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    colors = ("#2176AE", "#2A9D8F", "#D96C3F", "#815AC0")
    for (grammar, runs), color in zip(sorted(by_grammar.items()), colors):
        axes[0].plot([r["length"] for r in runs], [r["operand_extensions_examined"] for r in runs],
                     color=color, marker="o", label=grammar)
        axes[0].scatter([r["length"] for r in runs if r["stop_reason"] != "complete"],
                        [r["operand_extensions_examined"] for r in runs if r["stop_reason"] != "complete"],
                        marker="x", s=70, color=color)
    axes[0].set_yscale("log")
    axes[0].set_xlabel("Attempted sequence length")
    axes[0].set_ylabel("Operand extensions examined, log scale")
    axes[0].legend(frameon=False)
    for (grammar, runs), color in zip(sorted(by_grammar.items()), colors):
        axes[1].plot([r["length"] for r in runs], [r["target_coverage_percent"] for r in runs],
                     color=color, marker="o", label=grammar)
    axes[1].set_ylim(-2, 103)
    axes[1].set_xlabel("Attempted sequence length")
    axes[1].set_ylabel("Verified target coverage within grammar (%)")
    for ax in axes:
        ax.set_axisbelow(True)
    fig.suptitle("Bounded search effort and verified target coverage", x=.1, ha="left", weight="bold")
    fig.text(.1, .01, "Crosses mark budget stops. Denominators are grammar target counts in search.csv. Inconclusive queries are excluded.",
             fontsize=8, color="#536173")
    fig.tight_layout(rect=(0, .03, 1, .94))
    save_figure(fig, figures, "search-effort")
    plt.close(fig)


def sweep_chart(rows, pool, figures):
    plt = chart_style()
    candidates = {c["candidate_id"]: c for c in pool["candidates"]}
    selected = [r for r in rows if r["family"] == "sweep" and r["status"] == "passed"]
    if not selected:
        return
    contexts = sorted({r["metadata"]["context"] for r in selected},
                      key=lambda c: {"low": 0, "medium": 1, "high": 2}.get(c, 3))
    fig, axes = plt.subplots(1, len(contexts), figsize=(4.4 * len(contexts), 4.2), sharey=True, squeeze=False)
    for ax, context in zip(axes.flat, contexts):
        points = [r for r in selected if r["metadata"]["context"] == context]
        for row in points:
            candidate = candidates[row["forced_candidate"]]
            length = candidate["instruction_count"]
            demand = candidate["register_demand_by_preservation_mask"]["1"]
            avg = row["dynamic_totals"][INSTRUCTIONS] / row["cases"]
            spills = (row["dynamic_totals"][SPILL_STORES] + row["dynamic_totals"][SPILL_LOADS]) / row["cases"]
            ax.scatter(length, avg, s=50 + spills * 18, c="#D96C3F" if demand == 2 else "#2176AE",
                       alpha=.65, edgecolors="white", linewidths=.5)
        ax.set_title(context + " pressure", fontsize=10)
        ax.set_xlabel("Local recipe instructions")
        ax.set_axisbelow(True)
    axes.flat[0].set_ylabel("Mean complete-program instructions")
    fig.suptitle("Individual verified candidate sweep", x=.08, ha="left", weight="bold")
    fig.text(.08, .015, "Orange: local demand two. Blue: demand three. Marker area grows with actual spill traffic.",
             fontsize=8, color="#536173")
    fig.tight_layout(rect=(0, .03, 1, .94))
    save_figure(fig, figures, "candidate-sweep")
    plt.close(fig)


def render_table(records, columns):
    lines = ["| " + " | ".join(label for label, _ in columns) + " |",
             "|" + "|".join("---" for _ in columns) + "|"]
    for record in records:
        values = []
        for _, key in columns:
            value = record.get(key, "")
            if isinstance(value, float):
                value = f"{value:,.2f}"
            values.append(str(value).replace("|", "\\|"))
        lines.append("| " + " | ".join(values) + " |")
    return "\n".join(lines)


def report(rows, paired, frontiers, search, candidate_count, output, lock, checks, pair_checks):
    passed = sum(r["status"] == "passed" for r in rows)
    failures = [r for r in rows if r["status"] != "passed"]
    cases = sum(r.get("cases", 0) for r in rows if r["status"] == "passed")
    variants = [p for p in paired if p["kind"] == "application-variant"]
    application_variants = [p for p in variants if p["family"] in ("mask", "runtime", "filter")]
    sparse_variants = [p for p in variants if p["family"] == "sparse"]
    policies = [p for p in paired if p["kind"] == "policy" and p["comparison"].endswith("Δ=1")]
    runtime = [p for p in variants if p["family"] in ("runtime", "filter")]
    sweeps = [p for p in paired if p["kind"] == "candidate-sweep"]
    sweep_groups = defaultdict(list)
    for item in sweeps:
        sweep_groups[item["group"]].append(item)
    sweep_summary = []
    for group, items in sorted(sweep_groups.items()):
        best = min(items, key=lambda p: (p["comparison_mean_dynamic_instructions"], p["comparison_candidate"]))
        sweep_summary.append({"group": group, "alternatives": len(items),
                              "best_id": best["comparison_candidate"][:12],
                              "baseline_mean": items[0]["baseline_mean_dynamic_instructions"],
                              "best_mean": best["comparison_mean_dynamic_instructions"],
                              "worst_mean": max(p["comparison_mean_dynamic_instructions"] for p in items),
                              "better": sum(p["mean_dynamic_instructions_saved"] > 0 for p in items),
                              "tied": sum(p["mean_dynamic_instructions_saved"] == 0 for p in items),
                              "worse": sum(p["mean_dynamic_instructions_saved"] < 0 for p in items)})
    contexts = [r for r in rows if r["family"] == "multiply-context" and r["status"] == "passed"
                and r["mode"] == "synth-count" and r["allowance"] == 0]
    success = max(application_variants, key=lambda p: p["dynamic_reduction_percent"], default=None)
    regression = min((p for p in application_variants if p["dynamic_reduction_percent"] < 0),
                     key=lambda p: p["dynamic_reduction_percent"], default=None)
    compile_times = [r["compile_median_seconds"] for r in rows if r.get("compile_median_seconds") is not None]
    check_count = sum(item.get("status") == "rejected_as_expected" for item in checks.values()) if checks else 0
    pair_count = sum(value is True for value in pair_checks.values()) if pair_checks else 0
    lines = ["# LC2K Week 4 benchmark report", "",
             f"Validated {passed} measured rows and {cases:,} simulator executions. "
             f"The result file contains {len(failures)} failed or unsupported rows. "
             "Instruction counts include wrapper and HALT; static kernel counts exclude data words.", "",
             "## Application comparisons", "",
             render_table(application_variants, (("Workload", "group"), ("Baseline mean instructions", "baseline_mean_dynamic_instructions"),
                                     ("Variant mean instructions", "comparison_mean_dynamic_instructions"),
                                     ("Change (%)", "dynamic_reduction_percent"), ("Wins", "wins"),
                                     ("Ties", "ties"), ("Regressions", "regressions"))), "",
             "Positive change means fewer executed instructions in the variant. Each pair uses identical input and oracle hashes.", "",
             (f"The largest application reduction is {success['group']} at "
              f"{success['dynamic_reduction_percent']:+.2f}%." if success else "No application pairs were available."),
             (f"The largest application regression is {regression['group']} at "
              f"{regression['dynamic_reduction_percent']:+.2f}%." if regression else "No application variant regressed in this comparison."), "",
             "![Application instruction comparisons](figures/applications.png)", "",
             "## Sparse dot product sensitivity", "",
             render_table(sparse_variants, (("Known zero products", "group"),
                                            ("Dense mean", "baseline_mean_dynamic_instructions"),
                                            ("Skip mean", "comparison_mean_dynamic_instructions"),
                                            ("Change (%)", "dynamic_reduction_percent"),
                                            ("Wins", "wins"), ("Ties", "ties"),
                                            ("Regressions", "regressions"))), "",
             "At zero known zeros, the skip path adds work. Gains increase as more products can be skipped. "
             "Total load/store traffic is shown separately from allocator spills in the normalized tables.", "",
             "![Sparse dot product](figures/sparsity.png)", "",
             "## Instruction count and register demand policies", "",
             render_table(policies, (("Kernel", "group"), ("Count mean", "baseline_mean_dynamic_instructions"),
                                     ("Regs mean", "comparison_mean_dynamic_instructions"),
                                     ("Count static kernel", "baseline_static_kernel_instructions"),
                                     ("Regs static kernel", "comparison_static_kernel_instructions"),
                                     ("Mean stores saved", "mean_spill_stores_saved"),
                                     ("Mean reloads saved", "mean_spill_loads_saved"),
                                     ("Mean total loads saved", "mean_total_loads_saved"))), "",
             "![Application policy and spill comparison](figures/policy-pressure.png)", "",
             "## Full-width runtime multiplication", "",
             render_table(runtime, (("Kernel", "group"), ("One-bit kernel code", "baseline_static_kernel_instructions"),
                                    ("Two-bit kernel code", "comparison_static_kernel_instructions"),
                                    ("One-bit mean instructions", "baseline_mean_dynamic_instructions"),
                                    ("Two-bit mean instructions", "comparison_mean_dynamic_instructions"),
                                    ("Mean spill stores saved", "mean_spill_stores_saved"),
                                    ("Mean reloads saved", "mean_spill_loads_saved"))), "",
             "![Runtime multiplication in dot products](figures/runtime-multiplication.png)", "",
             render_table(runtime, (("Kernel", "group"), ("One-bit mean branches", "baseline_mean_branches"),
                                    ("Two-bit mean branches", "comparison_mean_branches"),
                                    ("One-bit mean header visits", "baseline_mean_multiply_header_visits"),
                                    ("Two-bit mean header visits", "comparison_mean_multiply_header_visits"))), "",
             render_table(contexts, (("Production context", "workload"),
                                     ("Mean executed instructions", "mean_dynamic_complete_program_instructions"),
                                     ("Mean loop header visits", "mean_multiply_header_visits"),
                                     ("Mean spill stores", "mean_dynamic_allocator_spill_stores"),
                                     ("Mean spill reloads", "mean_dynamic_allocator_reload_loads"))), "",
             "The two-bit loop is an experimental inline IR variant. The one-bit version uses the production, proof-bound 32-round template. Exact loop visits and correctness for each input are in the execution evidence.", "",
             "## Search and proof scope", "",
             f"The frozen pool contains {candidate_count} verified candidates. "
             f"The frontier table contains {len(frontiers)} nondominated cost points across every input-preservation mask. "
             f"The archived search log contains {len(search)} bounded runs. Search costs and compilation times are separate.", "",
             "![Verified recipe frontiers](figures/frontier-highlights.png)", "",
             "Every operation and preservation mask appears in the [frontier pages](figures/frontiers-all-masks.pdf).", "",
             "![Search effort and coverage](figures/search-effort.png)", "",
             "## Candidate sweep", "",
             f"{len(sweeps)} fixed-context candidate comparisons hold every other recipe fixed. "
             "The detailed candidate IDs and paired outcome counts are in pairs.csv.", "",
             render_table(sweep_summary, (("Context", "group"), ("Alternatives", "alternatives"),
                                           ("Baseline mean", "baseline_mean"), ("Best mean", "best_mean"),
                                           ("Worst mean", "worst_mean"), ("Best ID prefix", "best_id"),
                                           ("Better", "better"), ("Tied", "tied"), ("Worse", "worse"))), "",
             "![Fixed-context candidate sweep](figures/candidate-sweep.png)", "",
             "## Limitations and reproducibility", "",
             "Real-looking kernels here are controlled direct LLVM IR with fixed-size, constant-index word arrays. "
             "The project does not provide a cycle model or general C multiplication. Values in the charts are simulated instruction and memory counts.", "",
             "The complete normalized data are in [rows.csv](rows.csv), [pairs.csv](pairs.csv), "
             "[frontiers.csv](frontiers.csv), and [search.csv](search.csv). "
             "Figures are under [figures](figures/). "
             "The input manifest is [benchmark-lock.json](benchmark-lock.json).", ""]
    if compile_times:
        lines.extend((f"Compilation was measured as {lock['settings']['timing']}. "
                      f"Across {len(compile_times)} rows, median per-row compile time was "
                      f"{statistics.median(compile_times)*1000:.2f} ms. The range was "
                      f"{min(compile_times)*1000:.2f}–{max(compile_times)*1000:.2f} ms. "
                      "Offline search and LLVM build time are excluded.", ""))
    else:
        lines.extend(("Compilation timing was not recorded for this suite.", ""))
    if failures:
        lines.extend(("## Failed or unsupported rows", "",
                      render_table(failures, (("Workload", "workload"), ("Status", "status"), ("Reason", "error"))), ""))
    if checks or pair_checks:
        lines.extend(("## Validation checks", "",
                      f"{check_count} of {len(checks or {})} deliberate bad cases rejected as expected; "
                      f"{pair_count} of {len(pair_checks or {})} paired-consistency checks passed. "
                      "See [negative checks](checks.json) and [pair checks](pair-checks.json).", ""))
    (output / "summary.md").write_text("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True, help="Week 4 runner directory containing rows.json")
    parser.add_argument("--output", type=Path, default=ROOT / "results/week4")
    parser.add_argument("--lock", type=Path, help="the exact benchmark lock used for this run")
    args = parser.parse_args()
    run = args.results.resolve()
    output = args.output.resolve()
    default_lock = run / "benchmark-lock.json"
    if not default_lock.is_file():
        default_lock = ROOT / "results/week4/benchmark-lock.json"
    lock = read_json(args.lock or default_lock)
    metadata = read_json(run / "run.json")
    if metadata["lock_hash"] != stable_digest(lock):
        raise SystemExit("run manifest and frozen benchmark lock differ")
    rows = read_json(run / "rows.json")
    checks = read_json(run / "checks.json") if (run / "checks.json").is_file() else None
    pair_checks = read_json(run / "pair-checks.json") if (run / "pair-checks.json").is_file() else None
    suite = metadata["suite"]
    specs = {spec["workload"]: spec for spec in lock["suites"][suite]}
    for row in rows:
        spec = specs.get(row["workload"])
        selection = [row["mode"], row["allowance"], row.get("forced_candidate")]
        if (spec is None or row["input_hash"] != spec["input_hash"]
                or selection not in spec["variants"]
                or (row["status"] == "passed" and row["cases"] != spec["cases"])):
            raise SystemExit(f"{row['workload']}: result disagrees with frozen benchmark lock")
        row["oracle_hash"] = spec["oracle_hash"]
    measurements = [read_measurements(run, row) for row in rows]
    pool = read_json(POOL)
    if pool_identity_hash(pool["candidates"]) != lock["pool_hash"] or lock["pool_hash"] != metadata["pool_hash"]:
        raise SystemExit("run and frozen recipe pool differ")
    normalized = flatten_rows(rows, measurements)
    paired = pairs(rows, measurements, pool)
    frontiers = candidate_frontiers(pool)
    coverage = read_json(SEARCH)
    searches = search_rows(coverage)
    output.mkdir(parents=True, exist_ok=True)
    cache = ROOT / "build/matplotlib-cache"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("XDG_CACHE_HOME", str(cache))
    os.environ.setdefault("MPLCONFIGDIR", str(cache))
    os.environ.setdefault("MPLBACKEND", "Agg")
    figures = output / "figures"
    figures.mkdir(exist_ok=True)
    write_json(output / "benchmark-lock.json", lock)
    if checks:
        write_json(output / "checks.json", checks)
    if pair_checks:
        write_json(output / "pair-checks.json", pair_checks)
    write_json(output / "analysis.json", {"schema_version": 1, "run_lock_hash": metadata["lock_hash"],
                                          "pool_hash": metadata["pool_hash"], "rows": len(rows),
                                          "passed": sum(r["status"] == "passed" for r in rows),
                                          "failed": sum(r["status"] != "passed" for r in rows),
                                          "checked_cases": sum(r.get("cases", 0) for r in rows if r["status"] == "passed"),
                                          "pair_count": len(paired), "frontier_points": len(frontiers),
                                          "search_runs": len(searches),
                                          "search_coverage_sha256": stable_digest(coverage),
                                          "archived_verified_sequences": coverage["distinct_verified_sequences"]})
    write_csv(output / "rows.csv", normalized, tuple(dict.fromkeys(k for row in normalized for k in row)))
    write_csv(output / "pairs.csv", paired, tuple(dict.fromkeys(k for row in paired for k in row)))
    write_csv(output / "frontiers.csv", frontiers, tuple(frontiers[0]))
    write_csv(output / "search.csv", searches, tuple(searches[0]))
    application_chart(paired, figures)
    sparsity_chart(rows, figures)
    policy_chart(paired, figures)
    multiplication_chart(paired, figures)
    frontier_chart(frontiers, figures)
    all_frontiers(frontiers, figures)
    search_chart(searches, figures)
    sweep_chart(rows, pool, figures)
    report(normalized, paired, frontiers, searches, len(pool["candidates"]), output, lock, checks, pair_checks)
    print(f"Validated {len(rows)} rows and wrote {len(paired)} paired comparisons to {output}")


if __name__ == "__main__":
    main()
