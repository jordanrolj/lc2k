#!/usr/bin/env python3
"""Discover operations, archive bounded search runs, and replay the frozen proofs."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from synthesis import masked_update, recipes

CONFIG = ROOT / "configs/synthesis.json"
POOL = ROOT / "results/synthesis/proofs.json"
MASK_PROOF = ROOT / "results/synthesis/integration/masked-update-proof.json"
HEADER = ROOT / "backend/LC2K/LC2KRecipePool.inc"
TOOLS = ROOT / "build/llvm/bin"


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def discover(sources, tools=TOOLS):
    rows = {}
    for source in sources:
        reported = subprocess.check_output([str(tools.resolve() / "lc2k-prepare"), "--discover", str(source)], text=True)
        rows[str(source.resolve().relative_to(ROOT)) if source.resolve().is_relative_to(ROOT)
             else str(source)] = json.loads(reported)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--z3", default="z3")
    parser.add_argument("--tools", type=Path, default=TOOLS)
    parser.add_argument("--pool", type=Path)
    parser.add_argument("--header", type=Path, default=HEADER)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("replay").add_argument("--export", action="store_true")
    sub.add_parser("import-candidates", help="prove ADD/NOR candidates and add them to a pool").add_argument(
        "candidates", type=Path)
    sub.add_parser("discover").add_argument("sources", type=Path, nargs="+")
    search = sub.add_parser("search")
    search.add_argument("sources", type=Path, nargs="*")
    search.add_argument("--archive", type=Path, required=True)
    search.add_argument("--all", action="store_true", help="also search requests already in the frozen pool")
    search.add_argument("--request", action="append", default=[], help="additional operation key")
    args = parser.parse_args()
    config = json.loads(CONFIG.read_text())
    if args.action == "discover":
        print(json.dumps(discover(args.sources, args.tools), indent=2))
        return
    if args.action == "search":
        rows = discover(args.sources, args.tools)
        operations = sorted(set(args.request) | {
            row["recipe_key"] for instructions in rows.values() for row in instructions
            if row["classification"] == "synthesis-eligible" and (args.all or row["search_request"])
        })
        if not operations:
            parser.error("no recipe requests")
        version = recipes.solver_version(args.z3)
        archive, records = [], []
        for limit in config["search_lengths"]:
            for operation in operations:
                row, found = recipes.search(operation, limit, config, args.z3, version)
                archive.append(row)
                if limit == max(config["search_lengths"]):
                    records.extend(found)
        bundle = {"configuration_sha256": recipes.digest(config),
                  "semantics_sha256": recipes.digest(recipes.SEMANTICS),
                  "recipes": sorted(records, key=lambda r: (r["operation"], r["id"]))}
        recipes.replay(bundle, config, args.z3)
        save(args.pool or ROOT / "build/synthesis-proposed-proofs.json", bundle)
        save(args.archive, {"configuration": config, "operations": operations, "solver": version,
                            "command": sys.argv, "runs": archive})
        print(f"Verified {len(records)} recipes for {len({r['operation'] for r in records})} operations")
        return
    pool = args.pool or POOL
    bundle = json.loads(pool.read_text())
    if args.action == "import-candidates":
        records = {r["id"]: r for r in recipes.replay(bundle, config, args.z3)}
        version = recipes.solver_version(args.z3)
        for proposal in json.loads(args.candidates.read_text())["candidates"]:
            record = recipes.candidate(proposal["operation"], proposal["code"], config, version)
            records.setdefault(record["id"], record)
        original_count = len(bundle["recipes"])
        bundle["recipes"] = sorted(records.values(), key=lambda r: (r["operation"], r["id"]))
        recipes.replay(bundle, config, args.z3)
        save(pool, bundle)
        print(f"Added {len(records) - original_count} verified recipes. Run replay --export before rebuilding.")
        return

    records = recipes.replay(bundle, config, args.z3)
    if pool.resolve() == POOL:
        fixtures = ROOT / "tests/synthesis"
        masked_update.replay(json.loads(MASK_PROOF.read_text()), (fixtures / "masked-update.ll").read_text(),
                             (fixtures / "masked-update-fused.ll").read_text(), config, args.z3)
        print("Replayed the verified four-NOR masked-update benchmark")
    generated = recipes.header(records)
    if args.export:
        args.header.write_text(generated)
    elif generated != args.header.read_text():
        raise ValueError("compiled recipe header differs from replayed proofs")
    print(f"Replayed {len(records)} proofs with {recipes.solver_version(args.z3)}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
