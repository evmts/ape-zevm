"""Compare dense and out-of-order sparse histories against Lean."""

import json
import sys
from types import SimpleNamespace

from ape_zevm.provider import ZevmProvider

sparse = [2**64, 9, 0, 2**64 - 1, 4]
cuts = [0, 1, 4, 5, 9, 10, 2**64 - 1, 2**64, 2**64 + 1]
cases = [(range(256), cut) for cut in range(257)] + [(sparse, cut) for cut in cuts]
rows = sys.stdin.readlines()
if len(rows) != len(cases):
    raise SystemExit("missing Lean output")
for (ids, cut), row in zip(cases, rows, strict=True):
    state = SimpleNamespace(
        make_request=lambda *_: True,
        _snapshot_times={k: (None, k) for k in ids},
        _transaction_trace_cache={},
    )
    ZevmProvider.restore(state, hex(cut))
    if list(state._snapshot_times) != json.loads(row):
        raise SystemExit(f"pruning disagreement at {cut} for {ids}")
print(f"{len(rows)} matching Lean histories")
