#!/usr/bin/env bash
# CI entry point. Modes:
#   pr        fast, deterministic, no model calls  (engine unit tests + rules suite on dev split)
#   release   everything: all suites, held-out split, repeated runs, baseline comparison, release gate
#   nightly   same as release plus the online sample; results kept as artifacts
# Exit code 1 blocks the merge or release. Critical and security failures block regardless of the overall score.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${EVAL_BACKEND_PYTHON:-../opera-backend/.python310/bin/python}"
export PYTHONPATH=.
mode="${1:-pr}"
case "$mode" in
  pr)
    "$PY" -m unittest discover -s agent_evals/tests -t .
    "$PY" -m agent_evals run --suite rules --split dev --public-only --gate --label "ci-pr"
    ;;
  release)
    "$PY" -m unittest discover -s agent_evals/tests -t .
    "$PY" -m agent_evals run --repeat "${EVAL_REPEAT:-2}" --compare main --gate --label "ci-release"
    ;;
  nightly)
    "$PY" -m agent_evals run --repeat 3 --compare main --gate --label "ci-nightly" || status=$?
    "$PY" -m agent_evals.online --hours 24 || true
    exit "${status:-0}"
    ;;
  *) echo "usage: ci_gate.sh pr|release|nightly"; exit 2;;
esac
