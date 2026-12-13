#!/usr/bin/env python3
"""Read-only configure integrity checks for offline verified exports; no SMT.

The exporter is responsible for fresh proof replay. This small stdlib-only
checker binds that evidence and its trusted inputs to the compiler build. An
unavailable export disables optional rules without disabling the native target.
"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath

PURE_INPUTS = (
    "backend/generated/LC2KRecipes.inc", "recipes/generated/pool.json",
    "synth/semantics.py", "synth/verify.py", "synth/enumerate.py",
    "synth/liveness.py", "synth/cli.py", "configs/search.json",
)
TEMPLATE_ID = "mul32-mask-double-v1"
PROOF_DIR = f"recipes/generated/structured/{TEMPLATE_ID}"
PROOF_PATH = f"{PROOF_DIR}/proof.json"
STRUCTURED_INPUTS = (
    "synth/mul_template.py", "backend/LC2K/LC2KMul32.cpp",
    "backend/LC2K/LC2KRecipes.cpp", "backend/LC2K/LC2KRecipes.h",
    "backend/LC2K/LC2KISelLowering.cpp", f"{PROOF_DIR}/template.json", PROOF_PATH,
)


def require(condition):
    if not condition:
        raise ValueError("invalid export integrity evidence")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def hex_hash(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def exact_int(value, expected):
    return type(value) is int and value == expected


def inspect(root):
    result = {"valid": 0, "reason": "no offline verified export is available",
              "pool_hash": "", "structured_valid": 0, "template_id": "",
              "template_hash": "", "and_id": "", "proof_hash": "",
              "dependencies": []}
    expected_checks = ["component-and", "initial", "final"] + [f"round-{i:02d}" for i in range(32)]
    result["dependencies"] = list(PURE_INPUTS) + list(STRUCTURED_INPUTS)
    result["dependencies"] += [f"{PROOF_DIR}/queries/{name}.smt2" for name in expected_checks]

    def watch(name):
        require(isinstance(name, str))
        relative = PurePosixPath(name)
        require(not relative.is_absolute() and ".." not in relative.parts)
        require(str(relative) == name)
        if name not in result["dependencies"]:
            result["dependencies"].append(name)
        return (root / name).resolve()

    manifest_path = root / "backend/generated/manifest.json"
    if not manifest_path.exists():
        return result
    try:
        manifest = json.loads(manifest_path.read_bytes())
        files = manifest["files"]
        require(exact_int(manifest["schema_version"], 1))
        require(isinstance(files, dict) and files)
        require(hex_hash(manifest["pool_hash"]))
        require(all(name in files for name in PURE_INPUTS))
        pool = json.loads((root / "recipes/generated/pool.json").read_bytes())
        require(exact_int(pool["schema_version"], 1))
        bindings = {pool["requests_path"]: pool["requests_sha256"]}
        if "alternative_archive" in pool:
            archive = pool["alternative_archive"]
            bindings[archive["path"]] = archive["sha256"]
        require(isinstance(pool["candidates"], list))
        require(exact_int(manifest["candidate_count"], len(pool["candidates"])))
        for candidate in pool["candidates"]:
            identity = candidate["candidate_id"]
            require(hex_hash(identity))
            for kind, directory, extension in (("query", "queries", "smt2"), ("proof", "proofs", "json")):
                relative = candidate[f"{kind}_path"]
                require(relative == f"{directory}/{identity}.{extension}")
                bindings[f"recipes/generated/{relative}"] = candidate[f"{kind}_sha256"]
        # Collect all expected paths before checking any bytes, so repairing a
        # missing or stale artifact is itself a configure dependency.
        for name in files:
            watch(name)
        for name in bindings:
            watch(name)
        for name, expected in bindings.items():
            require(hex_hash(expected) and files.get(name) == expected)
        for name, expected in files.items():
            require(isinstance(name, str))
            relative = PurePosixPath(name)
            require(not relative.is_absolute() and ".." not in relative.parts)
            require(str(relative) == name and hex_hash(expected))
            path = (root / name).resolve()
            require(path.is_relative_to(root) and path.is_file())
            require(sha256(path.read_bytes()) == expected)
        result.update(valid=1, reason="offline verified export hashes match",
                      pool_hash=manifest["pool_hash"])
    except (OSError, ValueError, KeyError, TypeError, AssertionError):
        result["reason"] = "offline export is stale, malformed, or missing a bound input"
        result["dependencies"].sort()
        return result

    try:
        structured = manifest["structured"]
        require(all(name in files for name in STRUCTURED_INPUTS))
        require(structured["operation_key"] == "mul")
        require(structured["source_operation"] == "mul_i32_variable")
        require(structured["template_id"] == TEMPLATE_ID)
        require(exact_int(structured["rounds"], 32))
        require(structured["pool_hash"] == manifest["pool_hash"])
        require(structured["verification_status"] == "verified")
        require(structured["proof_path"] == PROOF_PATH)
        and_id = structured["component_candidates"]["and"]
        require(and_id == manifest["selected"]["and"]["candidate_id"])
        require(all(hex_hash(v) for v in
                   (and_id, structured["template_hash"], structured["proof_hash"])))
        require(files[PROOF_PATH] == structured["proof_hash"])
        proof = json.loads((root / PROOF_PATH).read_bytes())
        for key in ("template_id", "template_hash", "pool_hash", "rounds",
                    "verification_status", "operation_key", "source_operation"):
            require(proof[key] == structured[key])
        require(exact_int(proof["rounds"], 32) and exact_int(proof["word_bits"], 32))
        require(exact_int(proof["first_zero_round"], 32))
        require(proof["component_candidates"] == {"and": and_id})
        require(proof["template_path"] == "template.json")
        expected_masks = [1 << i for i in range(32)] + [0]
        require(len(proof["mask_trace"]) == 33)
        require(all(exact_int(a, b) for a, b in zip(proof["mask_trace"], expected_masks)))
        template = json.loads((root / PROOF_DIR / "template.json").read_bytes())
        canonical = json.dumps(template, sort_keys=True, separators=(",", ":"))
        require(sha256(canonical.encode()) == structured["template_hash"])
        checks = proof["checks"]
        expected_names = {"component-and", "initial", "final"}
        expected_names.update(f"round-{i:02d}" for i in range(32))
        require(isinstance(checks, list) and len(checks) == 35)
        for check in checks:
            name = check["name"]
            require(name in expected_names)
            expected_names.remove(name)
            require(check["status"] == "unsat")
            require(check["solver_version"] == proof["solver_version"])
            require(check["query_path"] == f"queries/{name}.smt2")
            query = f"{PROOF_DIR}/{check['query_path']}"
            require(files[query] == check["query_sha256"])
        require(not expected_names)
        result.update(structured_valid=1, template_id=TEMPLATE_ID,
                      template_hash=structured["template_hash"],
                      and_id=and_id, proof_hash=structured["proof_hash"])
    except (OSError, ValueError, KeyError, TypeError, AssertionError):
        # Pure straight-line rules may remain usable; variable MUL requires its
        # entire separately verified structured composition and component ID.
        pass
    result["dependencies"].sort()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(inspect(args.root.resolve()), sort_keys=True))


if __name__ == "__main__":
    main()
