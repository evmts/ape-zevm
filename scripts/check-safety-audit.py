"""Reject additions, deletions and edits without a matching review."""

import hashlib
import re
from pathlib import Path

actual = {
    str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in Path("ape_zevm").rglob("*.py")
}
rows = re.findall(
    r"^- `([^\x60]+)` \[(?:FV|FUZZ|TEST|ARG)\] ([0-9a-f]{64}) .+$",
    Path("SAFETY.md").read_text(),
    re.M,
)
if not actual or len(rows) != len(actual) or dict(rows) != actual:
    raise SystemExit("SAFETY.md drift: review changed modules and evidence")
print(f"{len(rows)} audited modules, zero drift")
