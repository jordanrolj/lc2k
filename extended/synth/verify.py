"""Fresh-process, fail-closed Z3 equivalence checks for the 32-bit grammar.

A query asks whether the independent source expression differs from the saved
target sequence. Only a successful pinned solver process returning exactly
``unsat`` is accepted. replay_query checks solver evidence only: callers enabling
saved recipes must also regenerate the expected query and validate source, ISA,
candidate, and configuration hashes. No solver is used during normal compilation.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

from .semantics import (
    ISA_SPEC_HASH, WORD_BITS, evaluate_sequence, isa_expression, operation_arity,
    source_expression, source_spec_hash, source_value, validate_sequence,
)

PINNED_Z3_VERSION = "5.1.0"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _timeout(timeout_ms: int) -> None:
    if type(timeout_ms) is not int or timeout_ms <= 0:
        raise ValueError("timeout_ms must be a positive integer")


def _solver_path(z3_path: str) -> str:
    return (os.environ.get("LC2K_Z3") or os.environ.get("Z3") or z3_path) if z3_path == "z3" else z3_path


def build_query(key, instructions, output, *, timeout_ms: int = 1000,
                word_bits: int = WORD_BITS) -> str:
    """Deterministically construct the complete 32-bit inequivalence query."""
    _timeout(timeout_ms)
    arity = operation_arity(key)
    checked = validate_sequence(instructions, arity, output, word_bits=word_bits)
    lines = ["; LC2K source != target, 32-bit modular arithmetic",
             "(set-logic QF_BV)", f"(set-option :timeout {timeout_ms})",
             "(set-option :produce-models true)"]
    lines.extend(f"(declare-fun x{i} () (_ BitVec 32))" for i in range(arity))
    lines.append("(define-fun v0 () (_ BitVec 32) #x00000000)")
    lines.extend(f"(define-fun v{i + 1} () (_ BitVec 32) x{i})" for i in range(arity))
    for index, (opcode, lhs, rhs) in enumerate(checked):
        destination = arity + index + 1
        expression = isa_expression(opcode, f"v{lhs}", f"v{rhs}")
        lines.append(f"(define-fun v{destination} () (_ BitVec 32) {expression})")
    lines.extend([f"(define-fun source () (_ BitVec 32) {source_expression(key)})",
                  f"(assert (not (= source v{output})))", "(check-sat)"])
    return "\n".join(lines) + "\n"


def _run_solver(query: str, *, timeout_ms: int, z3_path: str) -> dict:
    result = {"status": "error", "accepted": False, "solver_version": None,
              "solver_version_output": None, "returncode": None,
              "stdout": "", "stderr": "", "reason": None}
    command = [_solver_path(z3_path)]
    try:
        version = subprocess.run([*command, "-version"], capture_output=True,
                                 text=True, timeout=2.0)
        result["solver_version_output"] = version.stdout.strip()
        match = re.fullmatch(r"Z3 version ([0-9]+\.[0-9]+\.[0-9]+) - .+", version.stdout.strip())
        if version.returncode or version.stderr or not match:
            raise ValueError("could not identify the Z3 version")
        result["solver_version"] = match.group(1)
        if match.group(1) != PINNED_Z3_VERSION:
            raise ValueError(f"Z3 version {match.group(1)} differs from pin {PINNED_Z3_VERSION}")
        process = subprocess.run([*command, "-in", "-smt2"], input=query,
                                 capture_output=True, text=True,
                                 timeout=max(1.0, timeout_ms / 1000 + 0.5))
        result.update(returncode=process.returncode, stdout=process.stdout,
                      stderr=process.stderr)
        response = process.stdout.strip()
        if process.returncode or process.stderr:
            raise ValueError("solver process failed or wrote diagnostics")
        if response not in ("unsat", "sat", "unknown"):
            raise ValueError("solver response is malformed or contains extra output")
        result.update(status=response, accepted=response == "unsat",
                      reason=None if response != "unknown" else "solver returned unknown")
    except subprocess.TimeoutExpired as error:
        result.update(status="timeout", reason=str(error))
    except Exception as error:
        # This is the external-tool trust boundary. Unexpected library/process
        # errors reject just like known solver failures; cancellation is not
        # caught because KeyboardInterrupt/SystemExit inherit BaseException.
        result.update(status="error", reason=str(error))
    return result


def replay_query(query: str, *, expected_sha256: str | None = None,
                 timeout_ms: int = 1000, z3_path: str = "z3") -> dict:
    """Replay exact SMT text in a new process; stale text never reaches Z3."""
    started = time.perf_counter()
    result = {"status": "error", "accepted": False, "query": query,
              "query_sha256": None, "solver_version": None,
              "solver_version_output": None, "returncode": None,
              "stdout": "", "stderr": "", "reason": None}
    try:
        _timeout(timeout_ms)
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be nonempty SMT text")
        result["query_sha256"] = _sha256(query)
        if expected_sha256 is not None and result["query_sha256"] != expected_sha256:
            raise ValueError("stale or corrupted query SHA256")
        result.update(_run_solver(query, timeout_ms=timeout_ms, z3_path=z3_path))
    except Exception as error:
        result["reason"] = str(error)
    result["elapsed_seconds"] = time.perf_counter() - started
    return result


def _counterexample(key, instructions, output, query, *, timeout_ms, z3_path):
    arity = operation_arity(key)
    names = " ".join(f"x{i}" for i in range(arity))
    model_query = query + f"(get-value ({names}))\n"
    try:
        process = subprocess.run([_solver_path(z3_path), "-in", "-smt2"], input=model_query,
                                 capture_output=True, text=True,
                                 timeout=max(1.0, timeout_ms / 1000 + 0.5))
        if process.returncode or process.stderr or not process.stdout.startswith("sat\n"):
            return None, model_query
        pattern = r"\(x([0-9]+)\s+(#x[0-9a-fA-F]{8}|#b[01]{32}|\(_\s+bv([0-9]+)\s+32\))\)"
        values = {}
        for index, literal, decimal in re.findall(pattern, process.stdout):
            values[int(index)] = (int(literal[2:], 16) if literal.startswith("#x") else
                                  int(literal[2:], 2) if literal.startswith("#b") else int(decimal))
        if set(values) != set(range(arity)):
            return None, model_query
        concrete = [values[i] for i in range(arity)]
        if source_value(key, concrete) == evaluate_sequence(instructions, concrete, output):
            return None, model_query
        return concrete, model_query
    except Exception:
        return None, model_query


def verify_candidate(key, instructions, output, *, timeout_ms: int = 1000,
                     config_hash: str = "", query_path: str | Path | None = None,
                     z3_path: str = "z3", word_bits: int = WORD_BITS) -> dict:
    """Verify a candidate; a JSON-serializable certificate includes the exact query.

    The caller's configuration hash may bind a larger search manifest. With no
    supplied hash, derive one from this verifier's timeout, width, and solver pin.
    Invalid recipes, unknown results, timeouts, and every handled error reject.
    """
    started = time.perf_counter()
    proof = {"schema_version": 1, "status": "error", "accepted": False,
             "key": key, "word_bits": word_bits, "arity": None,
             "instructions": None, "output": output, "source_expression": None,
             "source_spec_hash": None, "isa_spec_hash": ISA_SPEC_HASH,
             "config_hash": config_hash, "solver_version": None,
             "solver_version_output": None, "query": None, "query_sha256": None,
             "returncode": None, "stdout": "", "stderr": "", "reason": None,
             "counterexample": None, "counterexample_query": None}
    try:
        arity = operation_arity(key)
        checked = validate_sequence(instructions, arity, output, word_bits=word_bits)
        _timeout(timeout_ms)
        if not isinstance(config_hash, str):
            raise ValueError("config_hash must be a string")
        if config_hash and not re.fullmatch(r"[0-9a-f]{64}", config_hash):
            raise ValueError("config_hash must be a lowercase SHA256 digest")
        if not config_hash:
            config_hash = _sha256(json.dumps({"schema_version": 1, "word_bits": WORD_BITS,
                                             "timeout_ms": timeout_ms,
                                             "z3_version": PINNED_Z3_VERSION}, sort_keys=True))
        proof.update(arity=arity, instructions=[list(inst) for inst in checked],
                     source_expression=source_expression(key), source_spec_hash=source_spec_hash(key),
                     config_hash=config_hash)
        query = build_query(key, checked, output, timeout_ms=timeout_ms, word_bits=word_bits)
        proof.update(replay_query(query, timeout_ms=timeout_ms, z3_path=z3_path))
        if proof["status"] == "sat":
            concrete, model_query = _counterexample(key, checked, output, query,
                                                     timeout_ms=timeout_ms, z3_path=z3_path)
            proof.update(counterexample=concrete, counterexample_query=model_query)
    except Exception as error:
        proof.update(status="error", accepted=False, reason=str(error))
    proof["elapsed_seconds"] = time.perf_counter() - started
    if query_path is not None:
        try:
            destination = Path(query_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if proof["query"] is not None:
                destination.write_text(proof["query"])
            destination.with_suffix(".json").write_text(json.dumps(proof, indent=2) + "\n")
        except Exception as error:
            proof.update(status="error", accepted=False, reason=f"cannot save verification evidence: {error}")
    return proof
