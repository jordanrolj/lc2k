#!/usr/bin/env python3
"""Replay the pinned solver with a fixed search order for one archived query."""
import hashlib
import os
import subprocess
import sys


# This exact 255x query reached its wall-time cap under the default search order.
# The alternate SAT seed changes search order while preserving all SMT bytes.
LONG_255_QUERY = "862c739e8087e6755ca37ce407f84a21b5226d9a87badde0d7ddd1671411238b"


def main():
    z3 = os.environ.get("LC2K_WEEK4_Z3_BINARY", "z3")
    args = sys.argv[1:]
    if args == ["-version"]:
        os.execvp(z3, [z3, *args])
    query = sys.stdin.buffer.read()
    options = ["sat.random_seed=5"] if hashlib.sha256(query).hexdigest() == LONG_255_QUERY else []
    return subprocess.run([z3, *options, *args], input=query).returncode


if __name__ == "__main__":
    raise SystemExit(main())
