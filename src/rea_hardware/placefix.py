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
EXIT_REACH = 1.2  # mm: each data pin of a moved ESD array needs its own way out this far (``_Placer._exits``)
TRIAL_REACH = 6.0  # mm round the ESD array: the pads its pair trial routes between
MAX_PAIR_TRIALS = 40  # spots per ESD array where its pairs are test-routed (about 10 s each on tau-zero)
MAX_EXIT_CHECKS = 400  # legal spots whose exits are checked, best first, before giving up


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
        self.min_w = float(R.get("min_track_width", 0.1))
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
             rotations=(0.0, 90.0, 180.0, 270.0), entry=None, accept=None):
        """The legal spot (x, y, d_rot, court) with the lowest ``score(pads_at)``; ``pads_at`` maps pad -> (x, y).

        ``entry``: pads a track must still be able to get out of (``_exits``); ``accept(x, y, d_rot, at)``: a last
        check on a spot that passed every other (orient_esd routes the data pairs there)."""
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
        checked = 0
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
            if ok and entry:
                checked += 1
                if checked > MAX_EXIT_CHECKS:
                    break
                own = [(translate(rotate(translate(q.geom(), -q.x, -q.y), -d_rot, origin=(0, 0)), *at(q, x, y, d_rot)),
                        q.net) for q in ps]
                ok = self._exits(entry, [at(p, x, y, d_rot) for p in entry], own, copper, cnet, ptree)
            if ok and accept is not None:
                ok = accept(x, y, d_rot, at)
            if ok:
                return sc, x, y, d_rot, court, at
        return None

    def _exits(self, pads, pxys, own, copper, cnet, ptree) -> bool:
        """Every pad in ``pads`` (now at ``pxys``) has a way out for a necked track (minimum width and clearance) to
        EXIT_REACH mm away, each its own: a pad's path blocks the pads after it. 14 Dec: ED15 turned to face J1 sat
        0.17 mm from the antenna's GND pad and its DP pin was boxed in on four sides (USB3 failed in every run); in
        its own spot all four data pins shared one 0.35 mm channel beside ED11."""
        import numpy as np
        from scipy import ndimage
        from shapely.geometry import box

        res = 0.04
        xs = [q[0] for q in pxys]
        ys = [q[1] for q in pxys]
        x0, y0 = min(xs) - EXIT_REACH, min(ys) - EXIT_REACH
        W = int((max(xs) - min(xs) + 2 * EXIT_REACH) / res) + 1
        H = int((max(ys) - min(ys) + 2 * EXIT_REACH) / res) + 1
        win = box(x0, y0, x0 + W * res, y0 + H * res)
        infl = self.min_w / 2 + self.clr
        gx, gy = np.meshgrid(x0 + (np.arange(W) + 0.5) * res, y0 + (np.arange(H) + 0.5) * res)
        from shapely import contains_xy

        def raster(geoms):
            m = np.zeros((H, W), dtype=bool)
            for g in geoms:
                bx = g.bounds
                i0, i1 = max(0, int((bx[0] - x0) / res)), min(W, int((bx[2] - x0) / res) + 2)
                j0, j1 = max(0, int((bx[1] - y0) / res)), min(H, int((bx[3] - y0) / res) + 2)
                if i0 < i1 and j0 < j1:
                    m[j0:j1, i0:i1] |= contains_xy(g, gx[j0:j1, i0:i1], gy[j0:j1, i0:i1])
            return m

        others = [copper[k] for k in (ptree.query(win) if ptree is not None else [])] if ptree is not None else []
        nets = [cnet[k] for k in (ptree.query(win) if ptree is not None else [])]
        own_pad = {}
        for g, n in own:
            own_pad.setdefault(n, []).append(g)
        blocked_by: dict = {}
        for p in pads:
            if p.net in blocked_by:
                continue
            geoms = [o.buffer(infl, 4) for o, n in zip(others, nets) if n != p.net]
            geoms += [g.buffer(infl, 4) for n, gs in own_pad.items() if n != p.net for g in gs]
            blocked_by[p.net] = raster(geoms)
        border = np.zeros((H, W), dtype=bool)
        border[0, :] = border[-1, :] = border[:, 0] = border[:, -1] = True
        taken = np.zeros((H, W), dtype=bool)
        k = max(1, int(round((self.min_w + self.clr) / res)))
        for p, (px, py) in zip(pads, pxys):
            free = ~(blocked_by[p.net] | taken)
            seed = raster([g for g, n in own if n == p.net and g.distance(self._Point(px, py)) < 1e-6])
            lab, _ = ndimage.label(free | seed)
            ids = set(np.unique(lab[seed & (lab > 0)])) - {0}
            if not ids:
                return False
            comp = np.isin(lab, list(ids))
            if not (comp & border).any():
                return False
            # the path this pad takes (shortest to the border) is its own: grow it by a track and a gap
            dist = ndimage.distance_transform_cdt(~seed, metric="chessboard")
            dist = np.where(comp, dist, 10**9)
            j, i = np.unravel_index(np.argmin(np.where(border, dist, 10**9)), dist.shape)
            path = np.zeros((H, W), dtype=bool)
            # walk back down the distance field from the border cell to the pad
            while dist[j, i] > 0:
                path[j, i] = True
                best = None
                for dj in (-1, 0, 1):
                    for di in (-1, 0, 1):
                        jj, ii = j + dj, i + di
                        if 0 <= jj < H and 0 <= ii < W and comp[jj, ii] and dist[jj, ii] < dist[j, i]:
                            if best is None or dist[jj, ii] < dist[best]:
                                best = (jj, ii)
                if best is None:
                    break
                j, i = best
            taken |= ndimage.binary_dilation(path, iterations=k)
        return True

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


def _pair_trial(pl: _Placer, ref: str, pairs: list[tuple[str, str]]):
    """``accept`` for ``spot``: the part's differential pairs route (hs-route's pair router, every signal layer, on
    the board as it is) with the part at the spot. 14 Dec, tau-zero ED15: in its own spot, and turned to face J1,
    USB3's DP or DM pin could not be reached; one of 20 legal spots nearby (turned 180 degrees, 0.1 mm over) routes
    both USB pairs."""
    from . import hsroute as hr

    sig = [L for L in pl.bd.copper if L not in rt.plane_layers(pl.bd)]
    tries = {"n": 0}

    def accept(x, y, d_rot, at) -> bool:
        if tries["n"] >= MAX_PAIR_TRIALS:
            return False
        tries["n"] += 1
        ps = pl.pads_by[ref]
        old = [(p.x, p.y, p.rot) for p in ps]
        for p in ps:
            p.x, p.y = at(p, x, y, d_rot)
            p.rot = (p.rot + d_rot) % 360
        tracks, vias, pads = list(pl.bd.tracks), list(pl.bd.vias), pl.bd.pads
        # the corner only: the pairs' pads within TRIAL_REACH of the part (the connector-to-ESD hop and the ESD's
        # pins); routing on to the SoC each time made placement take 12 min on tau-zero
        pnets = {n for pr in pairs for n in pr}
        near = lambda q: math.dist(q, (x, y)) <= TRIAL_REACH  # noqa: E731
        pl.bd.pads = [p for p in pads if p.net not in pnets or near((p.x, p.y))]
        pl.bd.tracks = [t for t in tracks if t.net not in pnets or (near(t.a) and near(t.b))]
        pl.bd.vias = [v for v in vias if v.net not in pnets or near((v.x, v.y))]
        try:
            router = hr.Router(pl.bd, hr.Settings())
            for pr in pairs:
                res, _why = hr._route_job(router, pl.bd, list(pr), sig, [], None)
                if not res:
                    return False
                for r in res:
                    hr._add_to_board(pl.bd, r)
            return True
        finally:
            pl.bd.tracks, pl.bd.vias, pl.bd.pads = tracks, vias, pads
            for p, (px, py, pr_) in zip(ps, old, strict=True):
                p.x, p.y, p.rot = px, py, pr_
    return accept


def orient_esd(pl: _Placer, rep: FixReport) -> None:
    from . import hispeed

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
        pairs, _lone = hispeed.pairs(sorted({p.net for p, _ in data}))
        accept = _pair_trial(pl, ref, pairs) if pairs else None
        here_ok = True
        if accept is not None:
            here_ok = accept(*pl.cy[ref]["at"], 0.0, lambda p, x, y, r: (p.x, p.y))
        got = pl.spot(ref, score, radius=1.5, entry=[p for p, _ in data], accept=accept)
        if got is None:
            if not here_ok:
                rep.stuck.append((ref, "its pairs do not route here, nor at any legal spot within 1.5 mm"))
            continue
        _sc, x, y, d_rot, _court, at = got
        if math.dist((x, y), pl.cy[ref]["at"]) < 1e-6 and d_rot == 0:
            continue
        if here_ok and got[0] > now - 0.5:
            continue
        why = (f"its pairs route only after the move ({now:.1f} -> {got[0]:.1f} mm)" if not here_ok
               else f"data pins toward their connector ({now:.1f} -> {got[0]:.1f} mm)")
        pl.commit(ref, x, y, d_rot, at, why, rep)


def run(pcb: str | Path, dry_run: bool = False) -> FixReport:
    pcb = Path(pcb)
    rep = FixReport()
    pl = _Placer(pcb)
    orient_esd(pl, rep)
    clear_escape_zones(pl, rep)
    if not dry_run:
        pl.save()
    return rep
