"""Search, verify, and export LC2K synthesis candidates offline."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from .enumerate import search
from .liveness import live_steps, register_demand
from .semantics import (ISA_SPEC_HASH, operation_arity, source_expression,
                        source_spec_hash, validate_sequence)
from .verify import verify_candidate
from .mul_template import (TEMPLATE_ID, TEMPLATE_HASH, ROUNDS, template_definition,
                           verify_template)

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs/search.json"
RECIPES = ROOT / "recipes/generated"
EXPORT = ROOT / "backend/generated"
INPUT_FILES = ("configs/search.json", "synth/semantics.py", "synth/verify.py",
               "synth/enumerate.py", "synth/liveness.py", "synth/mul_template.py", "synth/cli.py")
MUL_BACKEND_FILES = ("backend/LC2K/LC2KMul32.cpp", "backend/LC2K/LC2KRecipes.cpp",
                     "backend/LC2K/LC2KISelLowering.cpp", "backend/LC2K/LC2KRecipes.h")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def stable_digest(value):
    return digest(canonical_json(value).encode())


def read_json(path):
    def checked_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON field {key}")
            result[key] = value
        return result
    def invalid_constant(value):
        raise ValueError(f"invalid JSON numeric constant {value}")
    return json.loads(path.read_text(), object_pairs_hook=checked_object,
                      parse_constant=invalid_constant)


def write_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text() != content:
        path.write_text(content)


def write_json(path, value):
    write_text(path, json.dumps(value, sort_keys=True, indent=2) + "\n")


def checked_config(config):
    limits = {"schema_version": (1, 1), "boolean_max_instructions": (0, 6),
              "multiply_max_instructions": (0, 6), "candidate_budget": (1, 1000000),
              "seconds_per_key": (1, 600), "verification_timeout_ms": (1, 60000),
              "verified_candidate_limit": (1, 100), "seed": (0, 2**32 - 1),
              "random_vectors": (0, 100)}
    if not isinstance(config, dict) or set(config) != set(limits):
        raise ValueError("unknown or missing search configuration fields")
    for key, (lo, hi) in limits.items():
        if type(config[key]) is not int or not lo <= config[key] <= hi:
            raise ValueError(f"invalid search configuration field {key}")
    return config


def candidate_identity(key, instructions, output, config_hash):
    arity = operation_arity(key)
    return {"schema_version": 1, "operation_key": key, "word_bits": 32,
            "input_order": [f"x{i}" for i in range(arity)], "available_constants": [0],
            "instructions": [list(step) for step in instructions], "output_value": output,
            "source_expression": source_expression(key), "source_spec_hash": source_spec_hash(key),
            "isa_spec_hash": ISA_SPEC_HASH,
            "search_config_hash": config_hash}


def candidate_costs(instructions, output, arity):
    return {"instruction_count": len(instructions), "register_demand_by_preservation_mask": {
        str(mask): register_demand(instructions, output, arity, mask)
        for mask in range(1 << arity)
    }}


def generator_file_hashes():
    return {path: digest((ROOT / path).read_bytes()) for path in INPUT_FILES
            if path != "configs/search.json"}


def frozen_proof(proof):
    """Keep deterministic solver evidence; run timings belong to search stats."""
    return {key: value for key, value in proof.items() if key != "elapsed_seconds"}


def pool_identity_hash(candidates):
    """Bind verified recipes and selection costs, independently of search history.

    Candidate IDs already bind source/ISA/configuration semantics and the SSA
    program. A repository HEAD, wallclock limit, or later search stop does not
    change a frozen pool containing the same verified candidates and costs.
    """
    fields = ("candidate_id", "query_sha256", "proof_sha256", "solver_version",
              "verification_status", "instruction_count", "register_demand_by_preservation_mask")
    records = [{field: candidate[field] for field in fields} for candidate in candidates]
    records.sort(key=lambda record: record["candidate_id"])
    return stable_digest({"schema_version": 1, "verified_candidates": records})


def select_candidate(candidates, mask, mode="synth-count", extra_instructions=0):
    """Reference policy for export and for checking the compiler's actual hits."""
    mask = str(mask)
    if not candidates:
        raise ValueError("no verified candidates for this operation")
    if type(extra_instructions) is not int or extra_instructions < 0:
        raise ValueError("extra instruction allowance must be a nonnegative integer")

    def count_rank(candidate):
        return (candidate["instruction_count"], candidate["register_demand_by_preservation_mask"][mask],
                candidate["candidate_id"])

    if mode == "synth-count":
        return min(candidates, key=count_rank)
    if mode != "synth-regs":
        raise ValueError(f"unknown synthesis selection policy {mode}")
    bound = min(c["instruction_count"] for c in candidates) + extra_instructions

    def register_rank(candidate):
        length, demand, identity = count_rank(candidate)
        return demand, length, identity

    return min((c for c in candidates if c["instruction_count"] <= bound), key=register_rank)


def selected_candidates(pool):
    groups = defaultdict(list)
    for candidate in pool["candidates"]:
        groups[candidate["operation_key"]].append(candidate)
    return {key: select_candidate(group, (1 << operation_arity(key)) - 1)
            for key, group in groups.items()}


def read_alternatives(path):
    """Load previously searched representatives with their original configurations."""
    archive = read_json(path)
    if canonical_json(archive["schema_version"]) != "1":
        raise ValueError("unsupported alternative archive")
    configs = {}
    for config_hash, entry in archive["sources"].items():
        config = entry["config"]
        timeout = config["verification_timeout_ms"]
        if stable_digest(config) != config_hash or type(timeout) is not int or not 1 <= timeout <= 60000:
            raise ValueError("invalid alternative search configuration")
        configs[config_hash] = timeout
    alternatives = {}
    for record in archive["candidates"]:
        key, output = record["operation_key"], record["output_value"]
        config_hash = record["search_config_hash"]
        instructions = validate_sequence(record["instructions"], operation_arity(key), output)
        identity = candidate_identity(key, instructions, output, config_hash)
        candidate_id = stable_digest(identity)
        if (record["candidate_id"] != candidate_id or candidate_id in alternatives
                or "mul" == key or len(instructions) > 64):
            raise ValueError(f"{key}: invalid or duplicate archived alternative")
        alternatives[candidate_id] = (identity, configs[config_hash])
    return alternatives


def add_alternatives(pool, archive, destination, z3_path):
    alternative_path = archive.resolve().relative_to(ROOT).as_posix()
    known = {candidate["candidate_id"] for candidate in pool["candidates"]}
    for candidate_id, (identity, timeout) in read_alternatives(archive).items():
        key, code, output = (identity[field] for field in ("operation_key", "instructions", "output_value"))
        if candidate_id in known:
            raise ValueError(f"{key}: alternative duplicates the base pool")
        proof = verify_candidate(key, code, output, config_hash=identity["search_config_hash"],
                                 timeout_ms=timeout, z3_path=z3_path)
        if proof["status"] != "unsat" or not proof["accepted"]:
            raise ValueError(f"{key}: alternative {candidate_id} failed fresh proof ({proof['status']})")
        query_path = f"queries/{candidate_id}.smt2"
        proof_path = f"proofs/{candidate_id}.json"
        write_text(destination / query_path, proof["query"])
        write_json(destination / proof_path, frozen_proof(proof))
        pool["candidates"].append({
            **identity, **candidate_costs(code, output, operation_arity(key)),
            "candidate_id": candidate_id, "query_path": query_path, "proof_path": proof_path,
            "query_sha256": proof["query_sha256"], "proof_sha256": digest((destination / proof_path).read_bytes()),
            "solver_version": proof["solver_version"], "verification_status": "unsat",
        })
    pool["alternative_archive"] = {"path": alternative_path, "sha256": digest(archive.read_bytes())}
    pool["candidates"].sort(key=lambda c: (c["operation_key"], c["candidate_id"]))


def generate(requests_file, config_file, destination, z3_path, alternatives=None):
    requests = read_json(requests_file)
    config = checked_config(read_json(config_file))
    config_hash = stable_digest(config)
    if canonical_json(requests["schema_version"]) != "1" or not isinstance(requests["requests"], list):
        raise ValueError("unrecognized synthesis request schema")
    keys = sorted({request["operation_key"] for request in requests["requests"]})
    structured = requests.get("structured_requests", [])
    if not isinstance(structured, list) or any(request.get("operation_key") != "mul" for request in structured):
        raise ValueError("unsupported structured synthesis request")
    if "mul" in keys:
        raise ValueError("runtime multiplication belongs in structured_requests")
    if structured and "and" not in keys:
        keys = sorted([*keys, "and"])
    if not keys:
        raise ValueError("discovery produced no synthesis requests")
    generator_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                               text=True).strip() if (ROOT / ".git").exists() else None
    generator_files = generator_file_hashes()
    candidates = []
    searches = []
    attempts = []
    def save_attempt(key, instructions, output, proof):
        candidate_id = stable_digest(candidate_identity(key, instructions, output, config_hash))
        relative = f"proofs/{candidate_id}.json"
        write_json(destination / relative, frozen_proof(proof))
        attempts.append({"candidate_id": candidate_id, "operation_key": key,
                         "status": proof["status"], "proof_path": relative,
                         "proof_sha256": digest((destination / relative).read_bytes()),
                         "elapsed_seconds": proof["elapsed_seconds"]})
    for key in keys:
        solutions, stats = search(key, config, config_hash, z3_path, on_verdict=save_attempt)
        searches.append(stats)
        for instructions, output, proof in solutions:
            arity = operation_arity(key)
            identity = candidate_identity(key, instructions, output, config_hash)
            candidate_id = stable_digest(identity)
            query_path = f"queries/{candidate_id}.smt2"
            write_text(destination / query_path, proof["query"])
            proof_path = f"proofs/{candidate_id}.json"
            candidates.append({**identity, **candidate_costs(instructions, output, arity),
                               "candidate_id": candidate_id, "query_path": query_path,
                               "proof_path": proof_path,
                               "proof_sha256": digest((destination / proof_path).read_bytes()),
                               "query_sha256": digest(proof["query"].encode()),
                               "solver_version": proof["solver_version"], "verification_status": "unsat",
                               "search_bounds": {"max_instructions": stats["max_instructions"],
                                                 "grammar": stats["grammar"]},
                               "candidates_examined": stats["candidates_examined"],
                               "stop_reason": stats["stop_reason"],
                               "completeness_status": stats["completeness_status"]})
        print(f"{key}: {len(solutions)} verified from {stats['candidates_examined']} candidates "
              f"({stats['stop_reason']})", flush=True)
    pool = {"schema_version": 1, "config": config, "search_config_hash": config_hash,
            "generator_commit": generator_commit,
            "requests_sha256": digest(requests_file.read_bytes()),
            "requests_path": requests_file.resolve().relative_to(ROOT).as_posix(),
            "structured_requests": structured,
            "generator_file_hashes": generator_files, "searches": searches,
            "verification_attempts": attempts,
            "candidates": sorted(candidates, key=lambda c: (c["operation_key"], c["candidate_id"]))}
    if alternatives is not None:
        add_alternatives(pool, alternatives, destination, z3_path)
    if generator_file_hashes() != generator_files:
        raise ValueError("generator files changed during bounded search; rerun with frozen inputs")
    write_json(destination / "pool.json", pool)
    return pool


def verify_pool(recipes, config_file, z3_path):
    pool = read_json(recipes / "pool.json")
    config = checked_config(read_json(config_file))
    config_hash = stable_digest(config)
    if (canonical_json(pool["schema_version"]) != "1" or
            canonical_json(pool["config"]) != canonical_json(config) or
            pool["search_config_hash"] != config_hash):
        raise ValueError("stale or unsupported pool configuration")
    if not isinstance(pool["candidates"], list) or not pool["candidates"]:
        raise ValueError("pool has no candidates to verify")
    if canonical_json(pool["generator_file_hashes"]) != canonical_json(generator_file_hashes()):
        raise ValueError("stale generator file hashes")
    requests_path = checked_input_path(pool["requests_path"])
    if digest(requests_path.read_bytes()) != pool["requests_sha256"]:
        raise ValueError("stale synthesis request provenance")
    snapshot = read_json(requests_path)
    if canonical_json(pool.get("structured_requests", [])) != canonical_json(snapshot.get("structured_requests", [])):
        raise ValueError("structured request provenance does not match discovery")
    alternatives = {}
    if "alternative_archive" in pool:
        bound = pool["alternative_archive"]
        archive = checked_input_path(bound["path"])
        if digest(archive.read_bytes()) != bound["sha256"]:
            raise ValueError("stale alternative archive")
        alternatives = read_alternatives(archive)
    for attempt in pool.get("verification_attempts", []):
        path = checked_recipe_path(recipes, attempt["proof_path"])
        if digest(path.read_bytes()) != attempt["proof_sha256"]:
            raise ValueError("stale verification-attempt evidence")
        if read_json(path)["status"] != attempt["status"]:
            raise ValueError("inconsistent verification-attempt verdict")
    seen = set()
    for candidate in pool["candidates"]:
        key, output = candidate["operation_key"], candidate["output_value"]
        arity = operation_arity(key)
        instructions = validate_sequence(candidate["instructions"], arity, output,
                                         word_bits=candidate["word_bits"])
        archived = alternatives.get(candidate["candidate_id"])
        if archived is None:
            candidate_config = config_hash
            timeout = config["verification_timeout_ms"]
        else:
            archived_identity, timeout = archived
            candidate_config = archived_identity["search_config_hash"]
        identity = candidate_identity(key, instructions, output, candidate_config)
        candidate_id = stable_digest(identity)
        expected = {**identity, **candidate_costs(instructions, output, arity),
                    "candidate_id": candidate_id, "verification_status": "unsat",
                    "query_path": f"queries/{candidate_id}.smt2"}
        # Python's equality treats True and 1, and 1 and 1.0, as equal. Compiler
        # data must use canonical JSON types before it becomes C++ initializers.
        actual = {k: candidate[k] for k in expected}
        if candidate_id in seen or canonical_json(actual) != canonical_json(expected):
            raise ValueError(f"{key}: duplicate candidate or invalid identity, costs, or hashes")
        seen.add(candidate_id)
        if live_steps(instructions, output, arity) != len(instructions):
            raise ValueError(f"{key}: candidate contains dead instructions")
        saved = (recipes / expected["query_path"]).read_bytes()
        if digest(saved) != candidate["query_sha256"]:
            raise ValueError(f"{key}: stale saved query hash")
        proof = verify_candidate(key, instructions, output, config_hash=candidate_config,
                                 timeout_ms=timeout, z3_path=z3_path)
        if (proof["status"] != "unsat" or proof["accepted"] is not True or
                proof["query"].encode() != saved or proof["solver_version"] != candidate["solver_version"]):
            raise ValueError(f"{key}: fresh proof did not match saved UNSAT evidence ({proof['status']})")
        proof_path = f"proofs/{candidate_id}.json"
        if candidate.get("proof_path") != proof_path:
            raise ValueError(f"{key}: invalid proof path")
        saved_proof_path = recipes / proof_path
        if digest(saved_proof_path.read_bytes()) != candidate.get("proof_sha256"):
            raise ValueError(f"{key}: stale saved proof hash")
        if canonical_json(read_json(saved_proof_path)) != canonical_json(frozen_proof(proof)):
            raise ValueError(f"{key}: fresh proof did not match saved solver provenance")
    if not alternatives.keys() <= seen:
        raise ValueError("the pool omits candidates from the frozen alternative archive")
    return pool


def checked_input_path(relative):
    if not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError("provenance input path must be repository-relative")
    path = (ROOT / relative).resolve()
    path.relative_to(ROOT)
    if not path.is_file():
        raise ValueError(f"missing provenance input {relative}")
    return path


def checked_recipe_path(recipes, relative):
    if not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError("recipe evidence path must be relative")
    path = (recipes / relative).resolve()
    path.relative_to(recipes.resolve())
    return path


def _stored_template_proof(proof):
    result = {key: value for key, value in proof.items() if key != "checks"}
    result["template_path"] = "template.json"
    result["checks"] = [{**{key: value for key, value in check.items() if key != "query"},
                         "query_path": f"queries/{check['name']}.smt2"} for check in proof["checks"]]
    return result


def prove_structured(pool, recipes, config, z3_path):
    selected = selected_candidates(pool)
    if "and" not in selected:
        raise ValueError("structured multiplication has no generated AND component")
    proof = verify_template(selected["and"], pool_identity_hash(pool["candidates"]),
                            stable_digest(config), timeout_ms=config["verification_timeout_ms"],
                            z3_path=z3_path)
    directory = recipes / "structured" / TEMPLATE_ID
    write_json(directory / "template.json", template_definition())
    for check in proof["checks"]:
        write_text(directory / f"queries/{check['name']}.smt2", check["query"])
    write_json(directory / "proof.json", _stored_template_proof(proof))
    return proof


def verify_structured(pool, recipes, config, z3_path):
    directory = recipes / "structured" / TEMPLATE_ID
    required = bool(pool.get("structured_requests"))
    if not (directory / "proof.json").is_file():
        if required:
            raise ValueError("structured multiplication proof is missing; run prove-template offline")
        return None
    selected = selected_candidates(pool)
    if "and" not in selected:
        raise ValueError("structured multiplication proof has no generated AND component")
    if canonical_json(read_json(directory / "template.json")) != canonical_json(template_definition()):
        raise ValueError("structured multiplication descriptor is stale")
    proof = verify_template(selected["and"], pool_identity_hash(pool["candidates"]),
                            stable_digest(config), timeout_ms=config["verification_timeout_ms"],
                            z3_path=z3_path)
    expected = _stored_template_proof(proof)
    if canonical_json(read_json(directory / "proof.json")) != canonical_json(expected):
        raise ValueError("structured multiplication proof or component provenance is stale")
    for check in proof["checks"]:
        path = directory / f"queries/{check['name']}.smt2"
        if path.read_text() != check["query"]:
            raise ValueError(f"structured multiplication query {check['name']} is stale")
    return {"operation_key": "mul", "source_operation": "mul_i32_variable",
            "template_id": TEMPLATE_ID, "template_hash": TEMPLATE_HASH,
            "component_candidates": {"and": selected["and"]["candidate_id"]},
            "proof_hash": digest((directory / "proof.json").read_bytes()),
            "proof_path": (directory / "proof.json").resolve().relative_to(ROOT).as_posix(),
            "template_path": (directory / "template.json").resolve().relative_to(ROOT).as_posix(),
            "rounds": ROUNDS, "verification_status": "verified",
            "pool_hash": pool_identity_hash(pool["candidates"]),
            "backend_file_hashes": {path: digest((ROOT / path).read_bytes()) for path in MUL_BACKEND_FILES}}


def export_pool(pool, recipes, directory, config_file, structured=None):
    """Emit a pool already checked by verify_pool and verify_structured."""
    directory.resolve().relative_to(ROOT)
    pool_hash = pool_identity_hash(pool["candidates"])
    selected = selected_candidates(pool)
    lines = ["// Generated by python3 -m synth.cli export. Do not edit.",
             f'static constexpr char GeneratedPoolHash[] = "{pool_hash}";']
    values = {"StructuredMulTemplateID": structured["template_id"] if structured else "",
              "StructuredMulTemplateHash": structured["template_hash"] if structured else "",
              "StructuredMulAndCandidateID": structured["component_candidates"]["and"] if structured else "",
              "StructuredMulProofHash": structured["proof_hash"] if structured else ""}
    lines.extend(f'static constexpr char {name}[] = "{value}";' for name, value in values.items())
    lines.append(f"static constexpr unsigned StructuredMulRounds = {structured['rounds'] if structured else 0};")
    rows = []
    candidates = sorted(pool["candidates"], key=lambda c: (c["operation_key"], c["candidate_id"]))
    for i, c in enumerate(candidates):
        key = c["operation_key"]
        size = c["instruction_count"]
        source = "nullptr"
        if size:
            source = f"Instructions{i}"
            body = ", ".join(f"{{{int(op == 'NOR')}, {lhs}, {rhs}}}" for op, lhs, rhs in c["instructions"])
            lines.append(f"static constexpr RecipeInstruction {source}[] = {{{body}}};")
        demand = c["register_demand_by_preservation_mask"]
        demands = ", ".join(str(demand.get(str(mask), 0)) for mask in range(4))
        rows.append(f'  {{"{key}", "{c["candidate_id"]}", {operation_arity(key)}, '
                    f'{c["output_value"]}, {source}, {size}, {{{demands}}}}},')
    lines.extend((f"static constexpr std::array<Recipe, {len(rows)}> GeneratedRecipes = {{{{", *rows, "}};"))
    include = directory / "LC2KRecipes.inc"
    write_text(include, "\n".join(lines) + "\n")
    tracked_inputs = [*(ROOT / f for f in INPUT_FILES if f != "configs/search.json"),
                      config_file, recipes / "pool.json", checked_input_path(pool["requests_path"]), include]
    tracked_inputs.extend(recipes / c["query_path"] for c in pool["candidates"])
    tracked_inputs.extend(recipes / c["proof_path"] for c in pool["candidates"])
    tracked_inputs.extend(checked_recipe_path(recipes, attempt["proof_path"])
                          for attempt in pool.get("verification_attempts", []))
    if "alternative_archive" in pool:
        tracked_inputs.append(checked_input_path(pool["alternative_archive"]["path"]))
    if structured:
        proof_path = ROOT / structured["proof_path"]
        tracked_inputs.extend((ROOT / path for path in MUL_BACKEND_FILES))
        tracked_inputs.extend((proof_path, ROOT / structured["template_path"]))
        tracked_inputs.extend(proof_path.parent / record["query_path"]
                              for record in read_json(proof_path)["checks"])
    manifest = {"schema_version": 1, "pool_hash": pool_hash,
                "candidate_count": len(candidates),
                "files": {p.resolve().relative_to(ROOT).as_posix(): digest(p.read_bytes())
                          for p in tracked_inputs},
                "selected": {key: {"candidate_id": c["candidate_id"], "instruction_count": c["instruction_count"]}
                             for key, c in sorted(selected.items())}}
    if structured:
        manifest["structured"] = structured
    write_json(directory / "manifest.json", manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("search", "prove-template", "verify", "export"):
        command = commands.add_parser(name)
        command.add_argument("--config", type=Path, default=CONFIG)
        command.add_argument("--recipes", type=Path, default=RECIPES)
        command.add_argument("--z3", default="z3")
        if name == "search":
            command.add_argument("--requests", type=Path, required=True)
            command.add_argument("--alternatives", type=Path,
                                 help="recheck and include a compact archive of longer search results")
        if name == "export":
            command.add_argument("--output", type=Path, default=EXPORT)
    args = parser.parse_args()
    try:
        if args.command == "search":
            generate(args.requests, args.config, args.recipes, args.z3, args.alternatives)
        else:
            pool = verify_pool(args.recipes, args.config, args.z3)
            print(f"Fresh UNSAT verification passed for {len(pool['candidates'])} candidates")
            config = checked_config(read_json(args.config))
            if args.command == "prove-template":
                proof = prove_structured(pool, args.recipes, config, args.z3)
                print(f"Verified supplied {TEMPLATE_ID}: {len(proof['checks'])} UNSAT checks, 32 rounds")
                return 0
            structured = verify_structured(pool, args.recipes, config, args.z3)
            if args.command == "export":
                manifest = export_pool(pool, args.recipes, args.output, args.config, structured)
                print(f"Exported {manifest['candidate_count']} candidates (pool {manifest['pool_hash']})")
    except (OSError, TypeError, KeyError, ValueError, subprocess.SubprocessError) as error:
        print(f"synthesis: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
