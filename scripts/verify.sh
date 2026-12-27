set -euo pipefail
python3 scripts/check-safety-audit.py
runner=verify/smt/run_smt_suite.py
python3 "$runner" --check
python3 "$runner"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp -R verify ape_zevm "$tmp/"
sed 's/"provider.py": "/&0/' verify/smt/model_pins.json > "$tmp/verify/smt/model_pins.json"
if (cd "$tmp" && python3 "$runner" --check); then
  echo "mutated pin accepted" >&2
  exit 1
fi
(cd verify/lean && lake build)
(cd verify/lean && lake env lean --run Oracle.lean) | python3 scripts/compare-restore.py
(cd verify/lean && lake env lean --run OptionsOracle.lean) | python3 scripts/compare-options.py
