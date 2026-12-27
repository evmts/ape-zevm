"""Compare every Lean option row with the corresponding provider configurations."""

import json
import sys
from itertools import product

from pydantic import ValidationError

from ape_zevm.config import ZevmConfig

remaining = set(product((False, True), repeat=5))
checked = 0
for line in sys.stdin:
    row = json.loads(line)
    if not isinstance(row, list) or len(row) != 6 or not all(isinstance(v, bool) for v in row):
        raise SystemExit(f"invalid Lean option row: {row!r}")
    flags = tuple(row[:-1])
    if flags not in remaining:
        raise SystemExit(f"duplicate Lean option row: {flags}")
    remaining.remove(flags)
    storage, cache, era, directory, override = flags
    for engine in ("flat_lsm", "legacy_disk") if storage else (None,):
        config = dict(
            storage_engine=engine,
            cache_mb=16 if cache else None,
            era1_dir="era" if era else None,
            datadir="data" if directory else None,
            debug_shadow_rpc="http://localhost:8545",
            extra_args=["--debug-shadow-rpc=http://localhost"] if override else [],
        )
        try:
            ZevmConfig.model_validate(config)
        except ValidationError:
            accepted = False
        else:
            accepted = True
        if accepted != row[-1]:
            raise SystemExit(f"option disagreement: {config}, Lean={row[-1]}, Python={accepted}")
        checked += 1
if remaining:
    raise SystemExit(f"missing {len(remaining)} Lean option rows")
print(f"{checked} matching provider configurations")
