"""Run from repository root. Review models before updating hashes."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

root = Path(__file__).parent
parser = argparse.ArgumentParser()
parser.add_argument("--check", action="store_true", help="verify pins without solving")
args = parser.parse_args()
paths = [Path(f"ape_zevm/{name}.py") for name in ("config", "provider")]
proofs = sorted((root / "proofs").glob("*.smt2"))
if [p.stem for p in proofs] != ["options", "pending", "restore", "rpc"]:
    raise SystemExit("unexpected proof inventory")
pins = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths + proofs}
if pins != json.loads((root / "model_pins.json").read_text()):
    raise SystemExit("model or implementation drift")
if not args.check:
    for proof in proofs:
        run = subprocess.run(
            ["z3", str(proof)], capture_output=True, text=True, timeout=15, check=True
        )
        if run.stderr or run.stdout.split() != ["sat", "unsat"]:
            raise SystemExit(f"{proof}: {run.stdout} {run.stderr}")
        print(proof.name, "sat / unsat")
