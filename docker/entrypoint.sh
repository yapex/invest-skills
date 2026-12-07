#!/usr/bin/env bash
set -euo pipefail

CORE_PYTHON="${CORE_PYTHON:-/opt/venvs/core/bin/python}"
PIPELINE_PYTHON="${PIPELINE_PYTHON:-/opt/venvs/pipeline/bin/python}"

mkdir -p \
  "${IR_MATERIALS:-/data/ir-materials}" \
  "${INVEST_DB_ROOT:-/data/invest-db}" \
  "${DATA_PIPELINE_CACHE_DIR:-/data/cache}" \
  "${INVEST_TMP:-/app/work/tmp}" \
  "${HOME:-/data/cache/home}" \
  "${MPLCONFIGDIR:-/data/cache/matplotlib}" \
  "${XDG_CACHE_HOME:-/data/cache/xdg}" \
  "${UV_CACHE_DIR:-/data/cache/uv}" \
  /app/work 2>/dev/null || true

if [ ! -w "${HOME:-/tmp}" ]; then
  export HOME=/tmp
fi

if [ -n "${LOCAL_PROXY:-}" ]; then
  if [[ "$LOCAL_PROXY" =~ ^([a-zA-Z0-9+.-]+://)?([^/@]+@)?(127\.0\.0\.1|localhost)(:[0-9]+)?(/.*)?$ ]]; then
    export LOCAL_PROXY="${BASH_REMATCH[1]}${BASH_REMATCH[2]}host.docker.internal${BASH_REMATCH[4]}${BASH_REMATCH[5]}"
    echo "[invest-docker] LOCAL_PROXY loopback rewritten -> host.docker.internal" >&2
  fi
fi

print_help() {
  cat <<'EOF'
invest-skills Docker Runtime CLI

Usage:
  invest-docker <command> [args...]

Data Pipeline (V2 Filings-First):
  doctor                                Check Python, providers, invest-shared & westock
  prepare <symbol> [opts]               Fetch IR materials + build/reuse bundle.json
  build <symbol> [opts]                 Build/reuse bundle.json + manifest.json
  fetch|snapshot|filings|transcript|verify-quote|research-diff [opts]
  pipeline <subcommand> [opts]          Direct passthrough to data_pipeline.py

Validation & Calculators (Python 3.10 + Whitelist Libs):
  validate <teardown|risk-scan|3r> <bundle.json> [opts]
  teardown-calc <bundle.json> [opts]    Run earnings-teardown calc_verify.py
  risk-calc <bundle.json> [opts]        Run risk-scan calculators/run_bundle.py
  3r-calc <bundle.json> [opts]          Run 3r-framework run_3r_check.py
  g3 [opts]                             Run 3r-framework g3_valuation.py
  render-charts <charts.json> [opts]    Render PNG charts with CJK font support

Report Acceptance:
  lint <teardown|risk-scan|3r> --md <report.md> [opts]
  accept --md <report.md> --out <ACCEPT.md> [opts]

Verification & Escape Hatch:
  test                                  Run check_env, check_paths, sample checks & all pytest suites
  core <python-args...>                 Run Python inside isolated core venv
  shell | bash | sh                     Open shell inside container
EOF
}

resolve_skill() {
  case "$1" in
    teardown|earnings-teardown) echo "earnings-teardown" ;;
    risk-scan) echo "risk-scan" ;;
    3r|3r-framework) echo "3r-framework" ;;
    *)
      echo "Unknown skill '$1'. Expected one of: teardown, risk-scan, 3r" >&2
      return 2
      ;;
  esac
}

cmd="${1:-help}"
if [ $# -gt 0 ]; then
  shift
fi

case "$cmd" in
  -h|--help|help|"")
    print_help
    exit 0
    ;;
  doctor|prepare|build|fetch|snapshot|filings|transcript|verify-quote|research-diff)
    exec "$PIPELINE_PYTHON" /app/skills/data-pipeline/scripts/data_pipeline.py "$cmd" "$@"
    ;;
  pipeline)
    exec "$PIPELINE_PYTHON" /app/skills/data-pipeline/scripts/data_pipeline.py "$@"
    ;;
  validate)
    if [ $# -eq 0 ] || [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
      echo "Usage: invest-docker validate <teardown|risk-scan|3r> <bundle.json> [args...]" >&2
      [ $# -gt 0 ] && exit 0 || exit 2
    fi
    skill="$(resolve_skill "$1")"
    shift
    exec "$CORE_PYTHON" "/app/skills/${skill}/scripts/validate_market.py" "$@"
    ;;
  teardown-calc)
    exec "$CORE_PYTHON" /app/skills/earnings-teardown/scripts/calc_verify.py "$@"
    ;;
  risk-calc)
    exec "$CORE_PYTHON" /app/skills/risk-scan/calculators/run_bundle.py "$@"
    ;;
  3r-calc)
    exec "$CORE_PYTHON" /app/skills/3r-framework/scripts/run_3r_check.py "$@"
    ;;
  g3)
    exec "$CORE_PYTHON" /app/skills/3r-framework/scripts/g3_valuation.py "$@"
    ;;
  render-charts)
    exec "$CORE_PYTHON" /app/skills/3r-framework/templates/charts/render_charts.py "$@"
    ;;
  lint)
    if [ $# -eq 0 ] || [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
      echo "Usage: invest-docker lint <teardown|risk-scan|3r> --md <report.md> [args...]" >&2
      [ $# -gt 0 ] && exit 0 || exit 2
    fi
    skill="$(resolve_skill "$1")"
    shift
    exec "$CORE_PYTHON" "/app/skills/${skill}/scripts/lint_report.py" "$@"
    ;;
  accept)
    exec "$CORE_PYTHON" /app/skills/earnings-teardown/scripts/accept_report.py "$@"
    ;;
  core)
    exec "$CORE_PYTHON" "$@"
    ;;
  test)
    set -e
    "$CORE_PYTHON" /app/skills/invest-shared/scripts/check_env.py
    for s in earnings-teardown risk-scan 3r-framework data-pipeline; do
      echo "=== check_paths: $s ==="
      "$CORE_PYTHON" "/app/skills/$s/scripts/check_paths.py" --all-docs | tail -1
    done
    for s in earnings-teardown risk-scan 3r-framework; do
      echo "=== validate_bundle: $s ==="
      "$CORE_PYTHON" /app/skills/invest-shared/scripts/validate_bundle.py \
        "/app/skills/$s/examples/sample-bundle.json" \
        --requirements "/app/skills/$s/data-requirements.md"
    done
    "$CORE_PYTHON" -m pytest \
      -o "cache_dir=${DATA_PIPELINE_CACHE_DIR:-/data/cache}/pytest-core" \
      /app/skills/invest-shared \
      /app/skills/earnings-teardown \
      /app/skills/risk-scan \
      /app/skills/3r-framework \
      -q
    (
      cd /app/skills/data-pipeline
      "$PIPELINE_PYTHON" -m pytest \
        -o "cache_dir=${DATA_PIPELINE_CACHE_DIR:-/data/cache}/pytest-pipeline" \
        tests/ -q
    )
    ;;
  shell|bash)
    exec /bin/bash "$@"
    ;;
  sh)
    exec /bin/sh "$@"
    ;;
  *)
    exec "$cmd" "$@"
    ;;
esac
