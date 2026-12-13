#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3 scripts/doctor.py --setup-only
bash scripts/build.sh "$@"
python3 scripts/doctor.py
python3 scripts/test.py --suite full
LC2K_WEEK4_Z3_BINARY="${LC2K_Z3:-${Z3:-z3}}" LC2K_Z3="$PWD/scripts/week4_z3.py" \
    python3 -m synth.cli verify --recipes recipes/generated
LC2K_SYNTH_TEST_RANDOM_CASES=1000 python3 -m unittest discover -s tests/synthesis -v
week4_run="$(mktemp -d build/week4-reproduction.XXXXXX)"
python3 scripts/verify_week4.py --output "$week4_run/gates"
python3 scripts/bench_week4.py --output "$week4_run/benchmark"
cp "$week4_run/gates/negative/checks.json" "$week4_run/benchmark/checks.json"
plot_python="${LC2K_PLOT_PYTHON:-python3}"
"$plot_python" scripts/plot.py --results "$week4_run/benchmark" --output "$week4_run/report"
python3 scripts/week4_demo.py --results "$week4_run/benchmark" --output "$week4_run/report"
cp -R "$week4_run/benchmark/proofs" "$week4_run/report/proofs"
printf 'Week 4 reproduction evidence in %s\n' "$week4_run"
