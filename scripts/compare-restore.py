"""Compare every pruning boundary in a byte-sized snapshot history."""

import json
import sys
from types import SimpleNamespace

from ape_zevm.provider import ZevmProvider

rows = sys.stdin.readlines()
if len(rows) != 257:
    raise SystemExit("missing Lean output")
for cut, row in enumerate(rows):
    state = SimpleNamespace(
        make_request=lambda *_: True,
        _snapshot_times={k: (None, k) for k in range(256)},
        _transaction_trace_cache={},
    )
    ZevmProvider.restore(state, hex(cut))
    if list(state._snapshot_times) != json.loads(row):
        raise SystemExit(f"pruning disagreement at {cut}")
print(f"{len(rows)} matching Lean histories")
