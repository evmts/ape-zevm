set -eu
for metric in audit-drift model-drift; do
  case "$metric" in
    audit-drift) set -- scripts/check-safety-audit.py ;;
    model-drift) set -- verify/smt/run_smt_suite.py --check ;;
  esac
  if python3 "$@"; then value=0; else value=1; fi
  echo "$metric $value" >> "$UPHILL_METRICS"
done
