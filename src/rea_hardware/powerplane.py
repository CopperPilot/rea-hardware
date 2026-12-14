"""Split power plane: every power rail gets the plane area nearest its own pads and vias (v183, 14 Dec 2026).

Tau-zero 10L's In5 split (a bench patch: a Voronoi of the SoC's core-rail balls only) gave +0V9_VDD_CPU 5.7 mm2 and
+0V9_VDD_SYS 7.2 mm2 after the fill, and +3V3_VCC_IO, +1V8, +5V, VDD18_LPDDR nothing; ~600 mm of their power tracks
then ran on the signal layers round the SoC and the PMIC, and the agent's ``why-open`` named them as the fixed copper
in the way of 6 of 17 open nets. Good practice feeds SoC rails from plane areas, not tracks.

``split``: a Voronoi partition of the plane layer over every rail's pads and vias, merged per rail and clipped to the
board. Outside a ball field each rail gets a large area round its loads (regulator outputs, decoupling); inside one,
each power ball's via sits in its own rail's cell. Areas are written as zones; the smaller an area the higher its
priority, so an island inside another rail's area keeps its copper (no polygon holes needed).
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

from . import routing as rt

POWER = re.compile(r"(^|/)(\+|VDD|VCC|VBUS|VSYS)", re.I)

_ZONES = r"""
import json, sys, pcbnew
path, spec, layer, clr = sys.argv[1], json.load(open(sys.argv[2])), sys.argv[3], float(sys.argv[4])
b = pcbnew.LoadBoard(path)
L = b.GetLayerID(layer)
for z in list(b.Zones()):
    if z.GetLayer() == L and not z.GetIsRuleArea():
        b.Remove(z)
names = {str(k): v for k, v in b.GetNetsByName().items()}
for net, prio, polys in spec:
    n = names.get(net)
    if n is None:
        continue
    for poly in polys:
        z = pcbnew.ZONE(b)
        z.SetLayer(L); z.SetNet(n); z.SetAssignedPriority(prio)
        z.SetLocalClearance(pcbnew.FromMM(clr)); z.SetMinThickness(pcbnew.FromMM(0.15))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
        # keep islands: at fill time no plane-tap via exists yet, and "always" deleted every area without one, so
        # the taps found no plane under 151 power pads (tau-zero, 14 Dec)
        z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_NEVER)
        ol = z.Outline(); ol.NewOutline()
        for x, y in poly:
            ol.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
        b.Add(z)
b.Save(path)
"""


def rails(bd: rt.Board, min_loads: int = 3) -> list[str]:
    cnt: dict[str, int] = {}
    for p in bd.pads:
        if p.net and POWER.search(p.net) and not re.search(r"GND", p.net, re.I):
            cnt[p.net] = cnt.get(p.net, 0) + 1
    return sorted(n for n, c in cnt.items() if c >= min_loads)


def plan(bd: rt.Board, layer: str, nets: list[str] | None = None, edge: float = 0.5) -> dict:
    """{net: shapely geometry} on ``layer`` (no file change)."""
    from shapely.geometry import MultiPoint, Point
    from shapely.ops import unary_union, voronoi_diagram
    from shapely.strtree import STRtree

    nets = nets or rails(bd)
    seeds: dict[tuple, str] = {}
    for p in bd.pads:
        if p.net in nets:
            seeds.setdefault((round(p.x, 3), round(p.y, 3)), p.net)
    for v in bd.vias:
        if v.net in nets and layer in bd.span(v):
            seeds[(round(v.x, 3), round(v.y, 3))] = v.net  # the via is what reaches the plane
    if not seeds:
        return {}
    pts = [Point(*k) for k in seeds]
    board = bd.outline.buffer(-edge) if bd.outline is not None else MultiPoint(pts).envelope.buffer(2)
    cells = voronoi_diagram(MultiPoint(pts), envelope=board.envelope.buffer(5))
    tree = STRtree(pts)
    keys = list(seeds)
    by: dict[str, list] = {}
    for c in cells.geoms:
        hit = [k for k in tree.query(c) if c.contains(pts[k])]
        if hit:
            by.setdefault(seeds[keys[hit[0]]], []).append(c)
    return {n: unary_union(cs).intersection(board) for n, cs in by.items()}


def split(pcb: str | Path, layer: str, nets: list[str] | None = None, clearance: float = 0.2,
          dry_run: bool = False) -> dict:
    """Replace the copper zones on ``layer`` with one area per power rail (see the module docstring). Returns
    {net: area mm2}."""
    from shapely.geometry import Polygon

    from .route import kicad_python

    pcb = Path(pcb)
    bd = rt.load(pcb)
    areas = plan(bd, layer, nets)
    out = {n: round(g.area, 1) for n, g in areas.items()}
    if dry_run or not areas:
        return out
    parts = []
    for n, g in areas.items():
        for q in getattr(g, "geoms", [g]):
            if isinstance(q, Polygon) and q.area > 0.2:
                parts.append((q.area, n, [list(c) for c in list(q.simplify(0.02).exterior.coords)[:-1]]))
    # smaller areas first get the higher priority: an island inside another rail's outline keeps its copper
    parts.sort()
    spec = [[n, max(1, 100 - i // 10), [poly]] for i, (_a, n, poly) in enumerate(parts)]
    with tempfile.TemporaryDirectory(prefix="rea-split-") as td:
        sj, sc = Path(td) / "s.json", Path(td) / "z.py"
        sj.write_text(json.dumps(spec))
        sc.write_text(_ZONES)
        r = subprocess.run([kicad_python(), str(sc), str(pcb), str(sj), layer, str(clearance)], capture_output=True,
                           text=True, timeout=600)
        if r.returncode:
            raise RuntimeError(f"writing the split plane failed: {r.stderr[-1500:]}")
    return out
