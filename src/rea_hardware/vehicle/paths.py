"""Run-output locations shared by the vehicle modules.

Phase 1b (rev-6 EL frame, flat pack, vertical shock) writes to ``mushak-phase1b``; subsystems that did not change
with the frame (gearbox concept, bought-part CAD) are read from phase 1.

Nothing here is tied to one machine. Set these to run the vehicle code anywhere:

- ``REA_RUNS_ROOT``: the folder that holds ``mushak-phase0``, ``mushak-phase1`` and ``mushak-phase1b``
  (default: the build server's disk, ``/media/NG/rea-hardware/runs``).
- ``MUSHAK_RUNS``: the current phase's folder, if it is not ``$REA_RUNS_ROOT/mushak-phase1b``.
- ``REA_VEHICLE_REFERENCES``: the reference photos (parity/references.yaml ``root``).
- ``REA_ASSETS`` (render/assets.py), ``REA_CCX`` (structure/ccx.py), ``REA_PARTS_EXPORT`` (render/vehicle_geom.py).

Result files record absolute paths to other results (a stiffness export, the frame a simulation used). Those were
written on the build server; `relocate` maps them into the current ``REA_RUNS_ROOT``.
"""

from __future__ import annotations

import os
from pathlib import Path

LEGACY_ROOT = Path("/media/NG/rea-hardware/runs")  # where every recorded path points
RUNS_ROOT = Path(os.environ.get("REA_RUNS_ROOT") or LEGACY_ROOT).expanduser()
RUNS = Path(os.environ.get("MUSHAK_RUNS") or RUNS_ROOT / "mushak-phase1b").expanduser()
RUNS_P0 = RUNS_ROOT / "mushak-phase0"
RUNS_P1 = RUNS_ROOT / "mushak-phase1"  # phase 1 (rev-4 truss): gearbox, parts, and the "before" columns


def relocate(path: str | Path) -> Path:
    """A path recorded in a result file on the build server -> the same file under this machine's runs folder."""
    p = Path(path).expanduser()
    if RUNS_ROOT != LEGACY_ROOT:
        try:
            rel = p.relative_to(LEGACY_ROOT)
        except ValueError:
            return p
        # the current phase may have been moved on its own (MUSHAK_RUNS)
        if rel.parts and rel.parts[0] == "mushak-phase1b":
            return RUNS.joinpath(*rel.parts[1:])
        return RUNS_ROOT / rel
    return p


def font(name: str) -> str:
    """A DejaVu font file for the overlays and sheets: the system's if it is installed (Debian/Ubuntu
    `fonts-dejavu-core`), otherwise the copy matplotlib ships, so a machine without system fonts still renders."""
    system = Path("/usr/share/fonts/truetype/dejavu") / name
    if system.exists():
        return str(system)
    try:
        import matplotlib

        bundled = Path(matplotlib.get_data_path()) / "fonts" / "ttf" / name
        if bundled.exists():
            return str(bundled)
    except ImportError:
        pass
    return str(system)


def first_existing(*paths: Path) -> Path | None:
    for p in paths:
        if p and Path(p).exists():
            return Path(p)
    return None
