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


CLUSTER = 4.0  # mm: a rail's pads and vias closer than this share one plane area
BLOB = 1.6  # mm round each member


def plan(bd: rt.Board, layer: str, nets: list[str] | None = None, edge: float = 0.5,
         fill: str | None = None) -> dict:
    """{net: shapely geometry} on ``layer`` (no file change). Each rail's pads and vias are clustered (single
    linkage, CLUSTER mm); each cluster gets one solid area (BLOB mm round its members, gaps closed). Where areas of two
    rails overlap the smaller area keeps it; ``fill`` (default: the rail with the most pads) takes the rest of the
    board. v183 (14 Dec): a Voronoi partition left hundreds of one-pad islands, so 177 power items stayed open."""
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from shapely.strtree import STRtree

    nets = nets or rails(bd)
    board = bd.outline.buffer(-edge) if bd.outline is not None else None
    pts_of: dict[str, list] = {}
    for p in bd.pads:
        if p.net in nets:
            pts_of.setdefault(p.net, []).append((p.x, p.y))
    for v in bd.vias:
        if v.net in nets and layer in bd.span(v):
            pts_of.setdefault(v.net, []).append((v.x, v.y))
    if not pts_of:
        return {}
    # the board's general rail fills what is left (3V3 if there is one), else the rail with the most pads
    fill = fill or next((n for n in pts_of if n.split("/")[-1] in ("+3V3", "+3.3V", "3V3")),
                        max(pts_of, key=lambda n: len(pts_of[n])))
    blobs = []  # (area, net, geometry)
    for n, pts in pts_of.items():
        if n == fill:
            continue
        geo = [Point(x, y) for x, y in pts]
        tree = STRtree(geo)
        parent = list(range(len(geo)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i, g in enumerate(geo):
            for j in tree.query(g.buffer(CLUSTER)):
                j = int(j)
                if j != i and g.distance(geo[j]) <= CLUSTER:
                    parent[find(i)] = find(j)
        groups: dict[int, list] = {}
        for i in range(len(geo)):
            groups.setdefault(find(i), []).append(geo[i])
        for members in groups.values():
            blob = unary_union([m.buffer(BLOB) for m in members]).buffer(1.0).buffer(-1.0)
            if board is not None:
                blob = blob.intersection(board)
            if not blob.is_empty:
                blobs.append((blob.area, n, blob))
    blobs.sort(key=lambda t: t[0])
    taken = None
    out: dict[str, list] = {}
    for _a, n, g in blobs:  # smallest first keeps its area
        mine = g if taken is None else g.difference(taken)
        if mine.is_empty:
            continue
        out.setdefault(n, []).append(mine)
        taken = g if taken is None else taken.union(g)
    res = {n: unary_union(v) for n, v in out.items()}
    if board is not None:
        res[fill] = board.difference(taken) if taken is not None else board
    return res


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
