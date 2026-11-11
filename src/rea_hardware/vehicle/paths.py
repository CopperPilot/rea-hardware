"""Run-output locations shared by the vehicle modules.

Phase 1b (rev-6 EL frame, flat pack, vertical shock) writes to ``mushak-phase1b``; subsystems that did not change
with the frame (gearbox concept, bought-part CAD) are read from phase 1. Override with ``MUSHAK_RUNS``.
"""

from __future__ import annotations

import os
from pathlib import Path

RUNS_ROOT = Path("/media/NG/rea-hardware/runs")
RUNS = Path(os.environ.get("MUSHAK_RUNS", str(RUNS_ROOT / "mushak-phase1b")))
RUNS_P1 = RUNS_ROOT / "mushak-phase1"  # phase 1 (rev-4 truss): gearbox, parts, and the "before" columns


def first_existing(*paths: Path) -> Path | None:
    for p in paths:
        if p and Path(p).exists():
            return Path(p)
    return None
