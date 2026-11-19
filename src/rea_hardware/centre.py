"""Keep each board in the middle of its drawing sheet.

KiCad draws a board on a sheet (A4 is 297 x 210 mm, centre (148.5, 105)). A board whose outline starts at (0, 0) hangs
off the sheet's top-left corner in the PCB editor, in every plot and in every web preview. rea-hardware places the
outline so the board's centre is the sheet's centre from the start (`scaffold.board_origin`), and `board.contract`
checks it on every round. Spec coordinates stay relative to the outline's top-left corner, which is also the board's
grid and auxiliary origin, so nothing an agent reads from the spec changes.

`centre_board` moves a whole board onto the sheet centre: every footprint, track, via, zone, drawing and text by the
same offset (with KiCad's own pcbnew, so nothing inside a footprint is moved twice), and sets the grid and auxiliary
origins to the outline's new top-left. A routed board stays routed and its DRC result is unchanged."""

from __future__ import annotations

import subprocess
from pathlib import Path

from . import kicad

TOLERANCE_MM = 2.0  # how far the board's centre may be from the sheet's centre

_PCBNEW = r"""
import sys, pcbnew
pcb, dx, dy, ox, oy = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]), float(sys.argv[5])
b = pcbnew.LoadBoard(pcb)
d = pcbnew.VECTOR2I(pcbnew.FromMM(dx), pcbnew.FromMM(dy))
items = list(b.GetFootprints()) + list(b.GetDrawings()) + list(b.GetTracks()) + list(b.Zones())
for it in items:
    it.Move(d)
ds = b.GetDesignSettings()
o = pcbnew.VECTOR2I(pcbnew.FromMM(ox), pcbnew.FromMM(oy))
ds.SetAuxOrigin(o)
ds.SetGridOrigin(o)
b.Save(pcb)
print(len(items))
"""


def offset(board: kicad.Board) -> tuple[float, float] | None:
    """How far to move the board (dx, dy) so its centre lands on the sheet's centre, on a 0.1 mm grid; None when it
    has no outline."""
    c = board.centre
    if c is None:
        return None
    sx, sy = board.sheet_centre
    return (round(sx - c[0], 1), round(sy - c[1], 1))


def origin_off_mm(board: kicad.Board) -> float:
    """How far the auxiliary origin is from the outline's top-left corner. 3D exports are made from that origin, so
    anything but 0 shifts every mesh the gates and renders build."""
    if not board.outline_bbox:
        return 0.0
    x0, y0 = board.outline_bbox[:2]
    return ((board.aux_origin[0] - x0) ** 2 + (board.aux_origin[1] - y0) ** 2) ** 0.5


def off_centre_mm(board: kicad.Board) -> float | None:
    c = board.centre
    if c is None:
        return None
    sx, sy = board.sheet_centre
    return ((c[0] - sx) ** 2 + (c[1] - sy) ** 2) ** 0.5


def centre_board(pcb: str | Path, python: str | None = None) -> dict:
    """Move the board in `pcb` onto the middle of its sheet. Returns what was done; a board already within
    TOLERANCE_MM of the centre is left alone."""
    pcb = Path(pcb)
    board = kicad.load_board(pcb)
    away = off_centre_mm(board)
    if away is None:
        return {"pcb": str(pcb), "moved": False, "reason": "no Edge.Cuts outline"}
    if away <= TOLERANCE_MM and origin_off_mm(board) <= 0.01:
        return {"pcb": str(pcb), "moved": False, "off_centre_mm": round(away, 2)}
    dx, dy = offset(board) if away > TOLERANCE_MM else (0.0, 0.0)  # only the origin to put back
    x0, y0 = board.outline_bbox[:2]
    if python is None:
        from .route import kicad_python

        python = kicad_python()
    r = subprocess.run([python, "-c", _PCBNEW, str(pcb), str(dx), str(dy), str(round(x0 + dx, 4)), str(round(y0 + dy, 4))],
                       capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"moving {pcb.name} failed: {(r.stderr or r.stdout)[-600:]}")
    after = off_centre_mm(kicad.load_board(pcb))
    return {"pcb": str(pcb), "moved": bool(dx or dy), "origin_set": True, "by_mm": [dx, dy], "items": int((r.stdout or "0").strip().splitlines()[-1]),
            "off_centre_mm": round(after or 0.0, 2)}


def centre_workspace(ws: str | Path, python: str | None = None) -> list[dict]:
    """Every board of a workspace (hardware/*.kicad_pcb and hardware/<id>/*.kicad_pcb)."""
    hw = Path(ws) / "hardware"
    pcbs = sorted(p for p in hw.rglob("*.kicad_pcb") if "-backups" not in str(p) and "/fp-info-cache" not in str(p))
    return [centre_board(p, python) for p in pcbs]
