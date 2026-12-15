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
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import routing as rt
from .decap import _MOVE, courtyards

PASSIVE = re.compile(r"^(C|R|L|FB|RN|CN)[A-Z]{0,3}\d", re.I)  # C40, CP6, LP1, RS8
ESD = re.compile(r"^(ED|ESD|TVS)\d", re.I)
FUSE = re.compile(r"^(F|XS|Y|X)\d", re.I)  # fuses and crystals are passives too


def pushable(ref: str) -> bool:
    """Parts the user lets placement move a few mm (11 Dec: passives and ESD arrays; fuses are passives), plus the
    refs in REA_MOVABLE (14 Dec, Aditya: the Wi-Fi module U60 may move 1.5-3 mm)."""
    extra = {r.strip() for r in os.environ.get("REA_MOVABLE", "").split(",") if r.strip()}
    return bool(PASSIVE.match(ref) or ESD.match(ref) or FUSE.match(ref) or ref in extra)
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
        copper, cnet, cref = [], [], []
        for p in self.bd.pads:
            if p.ref not in skip and (p.on(L) or p.kind == "thru_hole"):
                copper.append(p.geom())
                cnet.append(p.net)
                cref.append(p.ref)
        for t in self.bd.tracks:
            if t.layer == L:
                copper.append(self._Line([t.a, t.b]).buffer(t.w / 2, 4))
                cnet.append(t.net)
                cref.append(None)
        for v in self.bd.vias:
            copper.append(self._Point(v.x, v.y).buffer(max(v.size / 2, v.drill / 2 + self.hole_clr - self.clr), 12))
            cnet.append(None)
            cref.append(None)
        self.last_cref = cref
        # other parts' plated holes: a courtyard may not cover one (KiCad: pth_inside_courtyard; the U60 push on
        # tau-zero, 14 Dec)
        self.last_holes = [p.geom() for p in self.bd.pads if p.ref not in skip and p.kind == "thru_hole"]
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
        holes = self.last_holes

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
            if any(court.intersects(h) for h in holes):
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


IC_GAP = 2.5  # mm a fine-pitch IC's pins keep from a BGA's fan-out (``clear_ics_from_fields``)
IC_REACH = 4.0  # mm an IC group may slide
IC_ALONE_REACH = float(os.environ.get("REA_IC_ALONE_REACH", "1.5"))  # mm an IC may slide without its passives


def ic_group(pl: _Placer, ic: str) -> list[str]:
    """The IC and its own passives: within 6 mm, sharing a non-GND net with it, and nearer to it than to any BGA."""
    from shapely.geometry import MultiPoint, box

    pads = pl.pads_by[ic]
    hull = MultiPoint([(p.x, p.y) for p in pads]).convex_hull
    c = hull.centroid
    nets = {p.net for p in pads if p.net and not re.search(r"GND", p.net)}
    fields = [box(*a.bbox) for a in rt.arrays(pl.bd)]
    out = [ic]
    for ref, ps in sorted(pl.pads_by.items()):
        if ref == ic or ref not in pl.cy or not PASSIVE.match(ref):
            continue
        if not any(p.net in nets for p in ps):
            continue
        q = min(ps, key=lambda p: math.dist((p.x, p.y), (c.x, c.y)))
        if math.dist((q.x, q.y), (c.x, c.y)) > 6.0:
            continue
        from shapely.geometry import Point

        pt = Point(q.x, q.y)
        if fields and min(f.distance(pt) for f in fields) < hull.distance(pt):
            continue
        out.append(ref)
    return out


def clear_ics_from_fields(pl: _Placer, rep: FixReport, gap: float = IC_GAP, reach: float = IC_REACH,
                          only: list[str] | None = None) -> None:
    """v183 (14 Dec, Aditya: the PMIC may move with its own passives): a fine-pitch IC whose pins come within ``gap``
    of a BGA's fan-out slides, with its passives as one rigid group, the least distance that opens the gap. Tau-zero:
    the PMIC U2 sat 0.95 mm from U1's fan-out vias with its buck parts underneath; 9 of 17 open nets were round it."""
    from shapely.affinity import translate
    from shapely.geometry import MultiPoint, Point, box
    from shapely.ops import unary_union

    arrs = rt.arrays(pl.bd)
    if not arrs:
        return
    fields = [box(*a.bbox).buffer(0.2) for a in arrs]
    fan = [Point(v.x, v.y).buffer(v.size / 2) for v in pl.bd.vias
           if any(f.buffer(1.2).contains(Point(v.x, v.y)) for f in fields)]
    keep_out = unary_union(fields + fan)
    arr_refs = {a.ref for a in arrs}
    for ic, pads in sorted(pl.pads_by.items()):
        if ic in arr_refs or not ic.upper().startswith("U") or len(pads) < 8 or _pitch(pads) > FINE_PITCH + 1e-6:
            continue
        if only and ic not in only:
            continue
        hull = MultiPoint([(p.x, p.y) for p in pads]).convex_hull.buffer(max(p.w for p in pads) / 2)
        now = hull.distance(keep_out)
        if now >= gap:
            continue
        full = ic_group(pl, ic)
        for group, reach_g, gap_g in ((full, reach, gap), ([ic], IC_ALONE_REACH, None)):
            if _slide(pl, rep, ic, group, hull, keep_out, now, reach_g, gap_g if gap_g is not None else gap):
                break
            if gap_g is None:  # alone: the best gap it can reach, if any is better than now
                for g2 in (gap * 0.75, gap * 0.5, now + 0.5):
                    if g2 > now + 0.3 and _slide(pl, rep, ic, group, hull, keep_out, now, reach_g, g2):
                        break
                else:
                    rep.stuck.append((ic, f"{now:.2f} mm from a BGA fan-out; neither its {len(full)}-part group "
                                          f"(within {reach} mm) nor the IC alone (within {IC_ALONE_REACH} mm) can "
                                          "slide legally"))
                break


def _slide(pl, rep, ic, group, hull, keep_out, now, reach, gap) -> bool:
    """Slide ``group`` rigidly the least distance (0.25 mm steps, within ``reach``) that puts ``hull`` ``gap`` from
    ``keep_out``; passives, ESD parts, fuses and crystals in the way make way. True if moved."""
    from shapely.affinity import translate

    if True:
        sides = {pl.cy[r]["side"] for r in group if r in pl.cy}
        obs, orefs, oholes = {}, {}, {}
        for sd in sides:
            obs[sd] = pl.obstacles(sd, set(group))
            orefs[sd] = pl.last_cref
            oholes[sd] = pl.last_holes
        # the courtyard list's refs, in the same order ``obstacles`` builds it
        crefs = {sd: [r for r, d in pl.cy.items() if d["side"] == sd and r not in set(group) and len(d["poly"]) >= 3]
                 for sd in sides}
        n = int(reach / 0.25)
        cands = sorted(((i * 0.25) ** 2 + (j * 0.25) ** 2, i * 0.25, j * 0.25)
                       for i in range(-n, n + 1) for j in range(-n, n + 1) if (i or j) and i * i + j * j <= n * n)
        for _d2, dx, dy in cands:
            if translate(hull, dx, dy).distance(keep_out) < gap:
                continue
            ok = True
            push: set[str] = set()
            for r in group:
                d = pl.cy.get(r)
                if not d or len(d["poly"]) < 3:
                    continue
                court = translate(pl._Polygon(d["poly"]).buffer(0), dx, dy)
                if pl.outline is not None and not pl.outline.contains(court):
                    ok = False
                    break
                if court.intersects(keep_out):
                    ok = False
                    break
                if any(court.intersects(h) for h in oholes[d["side"]]):
                    ok = False
                    break
                cyards, ctree, copper, cnet, ptree = obs[d["side"]]
                hits = [crefs[d["side"]][k] for k in (ctree.query(court) if ctree is not None else [])
                        if court.intersects(cyards[k])]
                if any(not (pushable(h) and h not in group) for h in hits):
                    ok = False
                    break
                push |= set(hits)
                cr = orefs[d["side"]]
                for q in pl.pads_by[r]:
                    g = translate(q.geom(), dx, dy).buffer(pl.clr)
                    if ptree is not None and any((cnet[k] is None or cnet[k] != q.net) and cr[k] not in push
                                                 and g.intersects(copper[k]) for k in ptree.query(g)):
                        hit_refs = {cr[k] for k in ptree.query(g) if g.intersects(copper[k])
                                    and (cnet[k] is None or cnet[k] != q.net)}
                        if all(h and pushable(h) and h not in group for h in hit_refs):
                            push |= hit_refs  # a passive's pad: it makes way too
                            continue
                        ok = False
                        break
                if not ok:
                    break
            if not ok:
                continue
            snap = (dict(pl.cy), {id(q): (q.x, q.y, q.rot) for qs in pl.pads_by.values() for q in qs},
                    len(pl.moves), len(rep.moved))
            for r in group:
                if r in pl.cy:
                    pl.commit(r, pl.cy[r]["at"][0] + dx, pl.cy[r]["at"][1] + dy, 0.0,
                              lambda p, x, y, _r, dx=dx, dy=dy: (p.x + dx, p.y + dy),
                              f"{ic} group ({len(group)} parts) {now:.2f} -> {gap:.2f}+ mm from the BGA fan-out", rep)
            # passives in the new spot make way (the user allows passives to move): each to its nearest legal spot
            pushed_ok = True
            for h in sorted(push):
                hp = pl.pads_by[h]
                got = pl.spot(h, lambda pos, hp=hp: sum(math.dist(pos[id(q)], (q.x, q.y)) for q in hp),
                              forbid=keep_out, radius=4.0, rotations=(0.0,) if len(hp) > 8 else (0.0, 90.0, 180.0, 270.0),
                              step=0.1 if len(hp) <= 8 else 0.25)
                if got is None:
                    pushed_ok = False
                    break
                _sc, x, y, d_rot, _court, at = got
                pl.commit(h, x, y, d_rot, at, f"made way for the {ic} group", rep)
            if not pushed_ok:
                pl.cy.clear()
                pl.cy.update(snap[0])
                for qs in pl.pads_by.values():
                    for q in qs:
                        q.x, q.y, q.rot = snap[1][id(q)]
                del pl.moves[snap[2]:]
                del rep.moved[snap[3]:]
                continue
            return True
        return False


def run(pcb: str | Path, dry_run: bool = False) -> FixReport:
    pcb = Path(pcb)
    rep = FixReport()
    pl = _Placer(pcb)
    if os.environ.get("REA_PLACE_IC_GROUPS", "0") != "0":  # opt-in: tau-zero U2 0.9 mm slide 26-29 vs 21
        clear_ics_from_fields(pl, rep)
    orient_esd(pl, rep)
    clear_escape_zones(pl, rep)
    if not dry_run:
        pl.save()
    return rep


def move_part(pcb: str | Path, ref: str, toward: tuple[float, float], radius: float = 2.0, rotate: bool = True,
              dry_run: bool = False) -> dict:
    """v183 (15 Dec): the agent moves one part on a routed board. The legal spot (courtyards, copper, holes, the
    board edge, every pad still able to get a track out) within ``radius`` mm whose pads lie nearest ``toward`` wins;
    the part's tracks that ended on its old pads go, and so does whatever of its signal nets then touches no pad, so
    ``join`` can route them again. On tau-zero three open nets were "walled in by pads" (CP12 under the PMIC) and the
    agent had no way to move one named passive: ``place-fix`` only runs its own heuristics."""
    from shapely.geometry import Point

    from . import hsroute

    pcb = Path(pcb)
    pl = _Placer(pcb)
    if ref not in pl.cy or ref not in pl.pads_by:
        raise ValueError(f"{ref}: no such part with a courtyard on the board")
    ps = pl.pads_by[ref]
    old = [(p.geom().buffer(0.02), p.net) for p in ps]
    ax, ay = pl.cy[ref]["at"]
    tx, ty = toward

    def score(pos):
        cx = sum(x for x, _ in pos.values()) / len(pos)
        cy = sum(y for _, y in pos.values()) / len(pos)
        return math.hypot(cx - tx, cy - ty)

    rots = (0.0, 90.0, 180.0, 270.0) if rotate else (0.0,)
    hit = pl.spot(ref, score, radius=radius, rotations=rots, entry=list(ps),
                  accept=lambda x, y, d_rot, at: math.hypot(x - ax, y - ay) > 0.05 or d_rot != 0.0)
    if hit is None:
        return {"moved": False, "why": f"no legal spot for {ref} within {radius} mm (courtyards, copper, holes, exits)"}
    _sc, x, y, d_rot, _court, at = hit
    rep = FixReport()
    pl.commit(ref, x, y, d_rot, at, "agent move", rep)
    nets = sorted({p.net for p in ps if p.net})
    out = {"moved": True, "ref": ref, "from": [round(ax, 3), round(ay, 3)], "to": [round(x, 3), round(y, 3)],
           "rotated": d_rot, "nets": nets}
    if dry_run:
        return out
    pl.save()
    # the copper that ended on the old pads, then each signal net's pieces left touching no pad
    bd = rt.load(pcb)
    gone = set()
    for t in bd.tracks:
        if t.net in nets and t.uuid and any(g.intersects(Point(*e)) and n == t.net for g, n in old for e in (t.a, t.b)):
            gone.add(t.uuid)
    bd.tracks = [t for t in bd.tracks if t.uuid not in gone]
    zones = rt.filled_zones(pcb)
    sig = [n for n in nets if not re.search(r"GND", n, re.I) and not re.search(r"(^|/)(\+|VDD|VCC|VBUS|VSYS)", n)]
    for n in sig:
        for g in hsroute.islands(bd, n, zones, every=True):
            if not g["pads"]:
                gone |= {o.uuid for o in g["tracks"] + g["vias"] if getattr(o, "uuid", "")}
    if gone:
        rt.remove_items(pcb, gone)
    out["copper_removed"] = len(gone)
    out["next"] = f"rea-hw join <pcb> --nets '{','.join(nets)}' --may-move 'auto'"
    return out
