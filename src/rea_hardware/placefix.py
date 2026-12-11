"""Placement fixes that open escape room before routing (v183, 11 Dec 2026).

Tau-zero on 10 layers ended at about 24 unconnected items, at the same few places in every run, and no router change
moved them (rip-up, swaps, reserved exits, channel rules all only moved the failures):

* the PMIC (U2, 0.4 mm QFN) had its input caps, output cap and buck inductors on the bottom side right under it, so
  most of its pins could not drop a via (PMU_SCK, GPO, AP_RESET_N, a +5V pin stayed sealed);
* the USB ESD array ED15 had its data pins facing the SoC, so the pair from the USB-C connector had to loop round it
  past its NC pads (USB3 failed in every run).

With the user's permission (11 Dec: passives and ESD arrays may move a few mm or rotate; ICs, connectors and modules
stay), two steps run after fan-out and before routing:

``clear_escape_zones``: a passive on the far side within ``ring`` mm of a fine-pitch IC's pads moves to the nearest
legal spot outside that ring, as close as it can stay to the IC pin it shares a net with.

``orient_esd``: an ESD array turns (in place, or after a small move) so its data pins face the connector pins they
protect.

Every move is checked (courtyards, other nets' copper and holes, the board edge) and logged.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import routing as rt
from .decap import _MOVE, courtyards

PASSIVE = re.compile(r"^(C|R|L|FB|RN|CN)[A-Z]{0,3}\d", re.I)  # C40, CP6, LP1, RS8
ESD = re.compile(r"^(ED|ESD|TVS)\d", re.I)
FINE_PITCH = 0.5


@dataclass
class FixReport:
    moved: list[tuple] = field(default_factory=list)  # (ref, why, (x0, y0), (x1, y1), rot)
    stuck: list[tuple] = field(default_factory=list)  # (ref, why)

    def summary(self) -> str:
        lines = [f"placement fixes: {len(self.moved)} parts moved, {len(self.stuck)} left"]
        for ref, why, a, b, rot in self.moved:
            lines.append(f"  {ref}: {why}: ({a[0]:.2f},{a[1]:.2f}) -> ({b[0]:.2f},{b[1]:.2f}) rot {rot:g}")
        for ref, why in self.stuck:
            lines.append(f"  kept {ref}: {why}")
        return "\n".join(lines)


def _pitch(pads) -> float:
    best = math.inf
    for i, p in enumerate(pads):
        for q in pads[i + 1:]:
            d = math.dist((p.x, p.y), (q.x, q.y))
            if 0.05 < d < best:
                best = d
    return best


class _Placer:
    """Shared spot search: courtyards, copper and holes of everything else, the board edge."""

    def __init__(self, pcb: Path):
        from shapely.geometry import LineString, Point, Polygon

        self.pcb = pcb
        self.bd = rt.load(pcb)
        self.cy = courtyards(pcb)
        R = self.bd.rules
        self.clr = float(R.get("min_clearance", 0.1))
        self.hole_clr = float(R.get("min_hole_clearance", 0.25))
        self.outline = self.bd.outline.buffer(-0.5) if self.bd.outline is not None else None
        self.pads_by: dict[str, list] = {}
        for p in self.bd.pads:
            self.pads_by.setdefault(p.ref, []).append(p)
        self.moves: list[tuple] = []
        self._Polygon, self._Point, self._Line = Polygon, Point, LineString

    def obstacles(self, side: str, skip: set[str]):
        from shapely.strtree import STRtree

        L = "F.Cu" if side == "F" else "B.Cu"
        cyards = [self._Polygon(d["poly"]).buffer(0) for r, d in self.cy.items()
                  if d["side"] == side and r not in skip and len(d["poly"]) >= 3]
        copper, cnet = [], []
        for p in self.bd.pads:
            if p.ref not in skip and (p.on(L) or p.kind == "thru_hole"):
                copper.append(p.geom())
                cnet.append(p.net)
        for t in self.bd.tracks:
            if t.layer == L:
                copper.append(self._Line([t.a, t.b]).buffer(t.w / 2, 4))
                cnet.append(t.net)
        for v in self.bd.vias:
            copper.append(self._Point(v.x, v.y).buffer(max(v.size / 2, v.drill / 2 + self.hole_clr - self.clr), 12))
            cnet.append(None)
        return cyards, STRtree(cyards) if cyards else None, copper, cnet, STRtree(copper) if copper else None

    def spot(self, ref: str, score, forbid=None, radius: float = 4.0, step: float = 0.1,
             rotations=(0.0, 90.0, 180.0, 270.0)):
        """The legal spot (x, y, d_rot, court) with the lowest ``score(pads_at)``; ``pads_at`` maps pad -> (x, y)."""
        from shapely.affinity import rotate, translate

        d = self.cy.get(ref)
        if not d or len(d["poly"]) < 3:
            return None
        ps = self.pads_by[ref]
        ax, ay = d["at"]
        base = translate(self._Polygon(d["poly"]).buffer(0), -ax, -ay)
        cyards, ctree, copper, cnet, ptree = self.obstacles(d["side"], {ref})

        def at(p, x, y, d_rot):
            dx, dy = p.x - ax, p.y - ay
            r = math.radians(d_rot)
            return (x + dx * math.cos(r) + dy * math.sin(r), y - dx * math.sin(r) + dy * math.cos(r))

        n = int(radius / step)
        cands = []
        for d_rot in rotations:
            for i in range(-n, n + 1):
                for j in range(-n, n + 1):
                    if i * i + j * j > n * n:
                        continue
                    x, y = ax + i * step, ay + j * step
                    pos = {id(p): at(p, x, y, d_rot) for p in ps}
                    cands.append((score(pos), x, y, d_rot))
        cands.sort()
        for sc, x, y, d_rot in cands:
            court = translate(rotate(base, -d_rot, origin=(0, 0)), x, y)
            if self.outline is not None and not self.outline.contains(court):
                continue
            if forbid is not None and court.intersects(forbid):
                continue
            if ctree is not None and any(court.intersects(cyards[k]) for k in ctree.query(court)):
                continue
            ok = True
            for p in ps:
                px, py = at(p, x, y, d_rot)
                g = translate(rotate(translate(p.geom(), -p.x, -p.y), -d_rot, origin=(0, 0)), px, py).buffer(self.clr)
                if ptree is not None and any((cnet[k] is None or cnet[k] != p.net) and g.intersects(copper[k])
                                             for k in ptree.query(g)):
                    ok = False
                    break
            if ok:
                return sc, x, y, d_rot, court, at
        return None

    def commit(self, ref: str, x: float, y: float, d_rot: float, at, why: str, rep: FixReport) -> None:
        d = self.cy[ref]
        ax, ay = d["at"]
        for p in self.pads_by[ref]:
            p.x, p.y = at(p, x, y, d_rot)
            p.rot = (p.rot + d_rot) % 360
        rot = (d["rot"] + d_rot) % 360
        from shapely.affinity import rotate, translate

        poly = translate(rotate(translate(self._Polygon(d["poly"]).buffer(0), -ax, -ay), -d_rot, origin=(0, 0)), x, y)
        self.cy[ref] = {**d, "at": [x, y], "rot": rot, "poly": list(poly.exterior.coords)}
        self.moves.append((ref, round(x, 4), round(y, 4), rot))
        rep.moved.append((ref, why, (ax, ay), (x, y), rot))

    def save(self) -> None:
        if not self.moves:
            return
        from .route import kicad_python

        with tempfile.TemporaryDirectory(prefix="rea-fix-") as td:
            sc, js = Path(td) / "m.py", Path(td) / "m.json"
            sc.write_text(_MOVE)
            js.write_text(json.dumps(self.moves))
            r = subprocess.run([kicad_python(), str(sc), str(self.pcb), str(js)], capture_output=True, text=True,
                               timeout=600)
            if r.returncode:
                raise RuntimeError(f"moving parts failed: {r.stderr[-1500:]}")


def clear_escape_zones(pl: _Placer, rep: FixReport, ring: float = 1.0) -> None:
    from shapely.geometry import MultiPoint, box
    from shapely.ops import unary_union

    arr = {a.ref for a in rt.arrays(pl.bd)}
    # never into a ball field: its fan-out and the lanes under it own that space (caps placed there before the
    # high-speed routing cost tau-zero 2 DDR nets, 10 Dec)
    fields = unary_union([box(*a.bbox).buffer(0.5) for a in rt.arrays(pl.bd)]) if arr else None
    for ic, pads in sorted(pl.pads_by.items()):
        if ic in arr or not ic.upper().startswith("U") or len(pads) < 8 or _pitch(pads) > FINE_PITCH + 1e-6:
            continue
        side = "F" if any(p.on("F.Cu") for p in pads) else "B"
        zone = MultiPoint([(p.x, p.y) for p in pads]).convex_hull.buffer(max(p.w for p in pads) / 2 + ring)
        ic_net = {p.net: p for p in pads if p.net}
        for ref, d in sorted(pl.cy.items()):
            if d["side"] == side or not (PASSIVE.match(ref) or ESD.match(ref)) or ref not in pl.pads_by:
                continue
            ps = pl.pads_by[ref]
            if not any(zone.intersects(p.geom()) for p in ps):
                continue
            # stay as near as possible to the IC pin it shares a net with (its loop), else to where it is
            mates = [(p, ic_net[p.net]) for p in ps if p.net in ic_net and not re.search(r"GND", p.net or "")]
            if mates:
                score = lambda pos, m=mates: sum(math.dist(pos[id(p)], (q.x, q.y)) for p, q in m)
            else:
                score = lambda pos, ps=ps: sum(math.dist(pos[id(p)], (p.x, p.y)) for p in ps)
            got = pl.spot(ref, score, forbid=zone.union(fields) if fields is not None else zone, radius=4.0)
            if got is None:
                rep.stuck.append((ref, f"in {ic}'s escape zone, no free spot within 4 mm"))
                continue
            _sc, x, y, d_rot, _court, at = got
            pl.commit(ref, x, y, d_rot, at, f"out of {ic}'s escape zone", rep)


def orient_esd(pl: _Placer, rep: FixReport) -> None:
    conn = {p.net: p for p in pl.bd.pads if p.ref.upper().startswith("J") and p.net}
    for ref in sorted(pl.pads_by):
        if not ESD.match(ref) or ref not in pl.cy:
            continue
        ps = pl.pads_by[ref]
        data = [(p, conn[p.net]) for p in ps if p.net in conn and not re.search(r"GND|VBUS|\+", p.net or "", re.I)]
        if not data:
            continue
        score = lambda pos, m=data: sum(math.dist(pos[id(p)], (q.x, q.y)) for p, q in m)
        now = sum(math.dist((p.x, p.y), (q.x, q.y)) for p, q in data)
        got = pl.spot(ref, score, radius=1.5)
        if got is None or got[0] > now - 0.5:
            continue
        _sc, x, y, d_rot, _court, at = got
        pl.commit(ref, x, y, d_rot, at, f"data pins toward their connector ({now:.1f} -> {got[0]:.1f} mm)", rep)


def run(pcb: str | Path, dry_run: bool = False) -> FixReport:
    pcb = Path(pcb)
    rep = FixReport()
    pl = _Placer(pcb)
    orient_esd(pl, rep)
    clear_escape_zones(pl, rep)
    if not dry_run:
        pl.save()
    return rep
