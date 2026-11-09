"""Footprint facts without opening KiCad: courtyard size, pad count, and real 3D height (from the 3D model,
via one kicad-cli STL export of a throwaway board holding all requested footprints)."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import trimesh

from . import kicad
from . import sexpr as sx

FP_ROOTS = ["/usr/share/kicad/footprints", "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints"]
PITCH = 60.0


def find_footprint(lib_id: str, extra_dirs: list[Path] | None = None) -> Path | None:
    lib, _, name = lib_id.partition(":")
    for root in [*(extra_dirs or []), *map(Path, FP_ROOTS)]:
        p = Path(root) / f"{lib}.pretty" / f"{name}.kicad_mod"
        if p.exists():
            return p
    return None


def _courtyard(node) -> tuple[float, float] | None:
    xs, ys = [], []
    for kind in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"):
        for g in sx.children(node, kind):
            if sx.value(sx.child(g, "layer"), 1) not in ("F.CrtYd", "B.CrtYd"):
                continue
            for key in ("start", "end", "mid", "center"):
                n = sx.child(g, key)
                if n:
                    xs.append(sx.num(n, 1))
                    ys.append(sx.num(n, 2))
            pts = sx.child(g, "pts")
            if pts:
                for xy in sx.children(pts, "xy"):
                    xs.append(sx.num(xy, 1))
                    ys.append(sx.num(xy, 2))
    if not xs:
        return None
    return round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3)


def info(lib_ids: list[str], heights: bool = True) -> list[dict]:
    out = []
    texts = []
    for i, lid in enumerate(lib_ids):
        p = find_footprint(lid)
        if p is None:
            out.append({"footprint": lid, "found": False})
            continue
        text = p.read_text()
        node = sx.parse(text)
        cy = _courtyard(node)
        out.append({"footprint": lid, "found": True, "pads": sum(1 for _ in sx.children(node, "pad")),
                    "courtyard_mm": cy, "has_3d_model": sx.child(node, "model") is not None,
                    "smd": "smd" in " ".join(str(a) for a in (sx.child(node, "attr") or [])[1:])})
        t = re.sub(r'^\(footprint "[^"]+"', f'(footprint "{lid}"', text, count=1)
        t = re.sub(r'\n\s*\((version|generator|generator_version) [^\n]*\)', "", t)
        t = re.sub(r'(\(layer "F.Cu"\))', rf'\1 (at {i * PITCH:.1f} 0)', t, count=1)
        texts.append((len(out) - 1, i, t))
    if heights and texts:
        with tempfile.TemporaryDirectory() as td:
            pcb = Path(td) / "probe.kicad_pcb"
            pcb.write_text('(kicad_pcb (version 20260206) (generator "rea-hardware") (general (thickness 1.6))'
                           ' (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)'
                           ' (31 "F.CrtYd" user "F.Courtyard") (29 "B.CrtYd" user "B.Courtyard") (35 "F.Fab" user)'
                           ' (33 "B.Fab" user) (5 "F.SilkS" user "F.Silkscreen") (7 "B.SilkS" user "B.Silkscreen")'
                           ' (1 "F.Mask" user) (3 "B.Mask" user) (13 "F.Paste" user) (15 "B.Paste" user))'
                           ' (net 0 "")\n' + "\n".join(t for _, _, t in texts) + "\n)\n")
            stl = Path(td) / "probe.stl"
            proj = kicad.Project(Path(td), pcb.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_sch"), pcb)
            try:
                kicad.export_3d(proj, stl, "stl", ["--no-board-body"])
                mesh = trimesh.load(stl, force="mesh")
                parts = list(mesh.split(only_watertight=False)) if len(mesh.faces) else []
                for idx, i, _ in texts:
                    lo, hi = (i - 0.5) * PITCH, (i + 0.5) * PITCH
                    mine = [p for p in parts if lo <= p.centroid[0] < hi]
                    if mine:
                        b = trimesh.util.concatenate(mine).bounds
                        out[idx]["height_above_board_mm"] = round(float(b[1][2]) - 1.6, 3)
                        out[idx]["below_board_mm"] = round(max(0.0, -float(b[0][2])), 3)
                        out[idx]["model_bbox_xy_mm"] = [round(float(b[1][0] - b[0][0]), 3), round(float(b[1][1] - b[0][1]), 3)]
            except kicad.KiCadError as exc:
                for idx, _, _ in texts:
                    out[idx]["height_error"] = str(exc)[:200]
    return out
