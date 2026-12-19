"""Length tuning: add serpentines to the short nets of DDR byte lanes and to the short leg of P/N pairs.

The RK3588 board (12 Nov) passed DRC with every DDR net routed, but its byte lanes spread 11-16 mm against 1.5 mm and
its DQS pairs were up to 60 ps apart; six agent turns of hand-drawn serpentines did not move the 136 findings. This
module does the mechanical part and leaves the judgement to the agent.

v2 (pipeline v145) follows the first CopperPilot trial of the skill (12 Nov), which found that FreeRouting's
staircase chains hid almost every straight run, that lengthening one DQS leg without its partner made skew worse, and
that members were tuned to a reference level the pair never reached.

1. **Straighten** (default): chains of a net's segments on one layer, joined only to each other (no via or pad at the
   joints), outside BGA fields, become one straight segment when the straight one is clear of other copper. This
   shortens the net and leaves runs long enough for serpentines.
2. **Targets** come from the same code the gates use (``gates.ddr``: roles, byte lanes, DQS/CK references, delay in ps
   from the stackup; ``hispeed`` for the other declared pairs and length groups).
3. **Lanes, reference first:** each lane's DQS (or a channel's CK) pair is placed first, both legs to the same level;
   if one leg cannot reach it, the other is held back so the pair's skew never grows. Members are then brought to the
   level the pair really reached. Members already longer than that are reported as outliers to shorten or re-route.
4. **Placement:** one-sided serpentine bumps on the net's own straight runs, outside BGA fields, inside the board,
   clear of other nets' copper by the board clearance plus a margin; pitch at least 4 track widths. A bump adds exactly
   twice its height. A net that does not fit gets a reason: ``inside_bga``, ``short_runs`` or ``blocked`` (with the
   nearest blocking net).
5. **Checks:** KiCad DRC runs on the result and any net in a new DRC violation is put back; a declared length group in
   mm that passed before and fails after is put back too. ``tune_board`` returns per-net and per-lane numbers.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import tempfile
import uuid
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from shapely.affinity import rotate as shp_rotate
from shapely.affinity import translate as shp_translate
from shapely.geometry import LineString, MultiPoint, Point, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from . import hispeed
from . import sexpr as sx
from .gates import ddr

MARGIN = 0.05  # mm of clearance on top of the board rule, so KiCad's DRC agrees with this check
BGA_KEEPOUT = 0.8  # mm round an area-array footprint's balls where no serpentine goes
END_GAP = 0.3  # mm left straight at each end of a tuned run
AMPLITUDES = (2.0, 1.6, 1.3, 1.0, 0.8, 0.6, 0.45, 0.3, 0.2)  # mm, tried largest first
MIN_ADD = 0.05  # mm: below this a net is left alone


@dataclass
class Edit:
    """Replace the segments ``uuids`` of ``net`` by the polyline ``points`` (new segments get ``new_uuids``)."""

    net: str
    uuids: list
    layer: str
    width: float
    points: list
    added_mm: float = 0.0
    kind: str = "serpentine"  # serpentine | straighten
    new_uuids: list = field(default_factory=list)

    def __post_init__(self):
        if not self.new_uuids:
            self.new_uuids = [str(uuid.uuid4()) for _ in range(max(len(self.points) - 1, 0))]


@dataclass
class NetResult:
    net: str
    why: str = ""
    need_mm: float = 0.0
    added_mm: float = 0.0
    straightened_mm: float = 0.0
    status: str = "pending"  # tuned | partial | no_room | rolled_back | outlier | held
    reason: str = ""  # inside_bga | short_runs | blocked
    note: str = ""


# ------------------------------------------------------------------------------------------------ board model


@dataclass
class Board:
    text: str
    segs: list = field(default_factory=list)  # dicts: uuid, net, layer, width, a, b
    vias: list = field(default_factory=list)  # (net, x, y, r)
    pads: list = field(default_factory=list)  # (net, x, y, shapely polygon, layers)
    keepouts: list = field(default_factory=list)  # shapely polygons (BGA fields)
    outline: object = None
    clearance: float = 0.1
    copper: list = field(default_factory=list)

    keep_layers: list = field(default_factory=list)  # v184: the copper layers each keepout's balls sit on

    @property
    def keep(self):
        return unary_union(self.keepouts) if self.keepouts else None

    def keep_on(self, layer: str):
        """v184: the BGA fields on ``layer``. Balls are copper only on their own outer layer; on the inner layers a
        field holds just its fan-out vias, which the obstacle check already keeps clear of. tau-zero (16 Dec): the
        all-layer hull (+0.8 mm) covered the whole 2 mm gap between SoC and DRAM and the DRAM's empty centre cross,
        and 25 of 53 DDR nets found no room for a single bump."""
        if not self.keep_layers:
            return self.keep
        polys = [k for k, lys in zip(self.keepouts, self.keep_layers, strict=False) if not lys or layer in lys]
        return unary_union(polys) if polys else None


def _seg_dicts(root, names) -> list[dict]:
    out = []
    for s in sx.children(root, "segment"):
        a, b_ = sx.child(s, "start"), sx.child(s, "end")
        u = sx.child(s, "uuid")
        out.append({"uuid": str(u[1]) if u is not None else "", "net": hispeed._seg_net(s, names),
                    "layer": str(sx.value(sx.child(s, "layer"), 1, "")), "width": sx.num(sx.child(s, "width"), 1, 0.1),
                    "a": (sx.num(a, 1), sx.num(a, 2)), "b": (sx.num(b_, 1), sx.num(b_, 2))})
    return out


def board_from_text(text: str, clearance: float) -> Board:
    root = sx.parse(text)
    names = hispeed._net_names(root)
    st = hispeed.load_stack(root)
    bd = Board(text=text, clearance=clearance, copper=list(st.copper) or ["F.Cu", "B.Cu"])
    bd.segs = _seg_dicts(root, names)
    for v in sx.children(root, "via"):
        at = sx.child(v, "at")
        bd.vias.append((hispeed._seg_net(v, names), sx.num(at, 1), sx.num(at, 2), sx.num(sx.child(v, "size"), 1, 0.4) / 2))
    xs, ys = [], []
    for item in list(sx.children(root, "gr_line")) + list(sx.children(root, "gr_rect")) + list(sx.children(root, "gr_arc")):
        if str(sx.value(sx.child(item, "layer"), 1, "")) != "Edge.Cuts":
            continue
        for k in ("start", "end", "mid"):
            c = sx.child(item, k)
            if c is not None:
                xs.append(sx.num(c, 1))
                ys.append(sx.num(c, 2))
    if xs:
        bd.outline = box(min(xs), min(ys), max(xs), max(ys)).buffer(-0.5)
    for fp in sx.children(root, "footprint"):
        at = sx.child(fp, "at")
        x, y, rot = sx.num(at, 1), sx.num(at, 2), sx.num(at, 3, 0.0)
        t = math.radians(rot)
        pts = []
        pad_layers: set[str] = set()
        for pad in sx.children(fp, "pad"):
            pat = sx.child(pad, "at")
            if pat is None:
                continue
            px, py = sx.num(pat, 1), sx.num(pat, 2)
            xy = (x + px * math.cos(t) + py * math.sin(t), y - px * math.sin(t) + py * math.cos(t))
            size = sx.child(pad, "size")
            ly = sx.child(pad, "layers")
            lys = {str(q) for q in (ly[1:] if ly is not None else [])}
            if "*.Cu" in lys:
                lys = set(bd.copper)
            w_, h_ = sx.num(size, 1, 0.3), sx.num(size, 2, 0.3)
            shape = str(pad[3]) if len(pad) > 3 else "circle"
            if shape in ("rect", "roundrect", "trapezoid", "custom"):
                # KiCad stores the pad's absolute angle in (at x y angle); y points down, angles turn clockwise
                ang = sx.num(pat, 3, rot)
                geom = shp_rotate(box(-w_ / 2, -h_ / 2, w_ / 2, h_ / 2), -ang, origin=(0, 0))
                geom = shp_translate(geom, xy[0], xy[1])
            else:
                geom = Point(xy).buffer(max(w_, h_) / 2)
            bd.pads.append((hispeed._seg_net(pad, names), xy[0], xy[1], geom, lys))
            pts.append(xy)
            pad_layers |= {q for q in lys if q in bd.copper}
        if len(pts) >= 36:
            xs_, ys_ = Counter(round(p[0], 2) for p in pts), Counter(round(p[1], 2) for p in pts)
            if len(xs_) >= 6 and len(ys_) >= 6 and len(pts) >= 0.35 * len(xs_) * len(ys_):
                bd.keepouts.append(MultiPoint(pts).convex_hull.buffer(BGA_KEEPOUT))
                bd.keep_layers.append(pad_layers)
    return bd


def load_board(pcb: Path, clearance: float) -> Board:
    return board_from_text(Path(pcb).read_text(), clearance)


def _obstacles(bd: Board, layer: str, skip_net: str, extra: list) -> tuple[STRtree | None, list, list]:
    geoms, nets = [], []

    def add(g, n):
        geoms.append(g)
        nets.append(n)

    for s in bd.segs:
        if s["layer"] == layer and s["net"] != skip_net:
            add(LineString([s["a"], s["b"]]).buffer(s["width"] / 2), s["net"])
    for net, x, y, r in bd.vias:
        if net != skip_net:
            add(Point(x, y).buffer(r), net)
    for net, _x, _y, geom, lys in bd.pads:
        if layer in lys and net != skip_net:
            add(geom, net)
    for e in extra:
        if e.layer == layer and e.net != skip_net:
            add(LineString(e.points).buffer(e.width / 2), e.net)
    return (STRtree(geoms) if geoms else None), geoms, nets


def _clear(tree, geoms, body) -> bool:
    return tree is None or not any(geoms[i].intersects(body) for i in tree.query(body))


# ------------------------------------------------------------------------------------------------ straightening


def _chains(bd: Board, net: str) -> list[list[dict]]:
    """Maximal chains of the net's segments on one layer whose inner joints touch only each other."""
    segs = [s for s in bd.segs if s["net"] == net]
    key = lambda p: (round(p[0], 3), round(p[1], 3))  # noqa: E731
    anchors = {key((x, y)) for n, x, y, _r in bd.vias if n == net}
    anchors |= {key((x, y)) for n, x, y, _r, _l in bd.pads if n == net}
    ends: dict[tuple, list] = defaultdict(list)
    for s in segs:
        ends[(s["layer"], key(s["a"]))].append(s)
        ends[(s["layer"], key(s["b"]))].append(s)

    def joint(layer, p) -> bool:
        return len(ends[(layer, key(p))]) == 2 and key(p) not in anchors

    seen, out = set(), []
    for s in segs:
        if s["uuid"] in seen:
            continue
        chain = [s]
        seen.add(s["uuid"])
        for forward in (True, False):  # grow both ways from s
            cur = chain[-1] if forward else chain[0]
            tip = None
            if len(chain) == 1:
                tip = s["b"] if forward else s["a"]
            else:
                nb = chain[-2] if forward else chain[1]
                tip = cur["a"] if key(cur["b"]) in (key(nb["a"]), key(nb["b"])) else cur["b"]
            while joint(cur["layer"], tip):
                nxt = next((o for o in ends[(cur["layer"], key(tip))] if o is not cur and o["uuid"] not in seen), None)
                if nxt is None:
                    break
                seen.add(nxt["uuid"])
                if forward:
                    chain.append(nxt)
                else:
                    chain.insert(0, nxt)
                tip = nxt["b"] if key(nxt["a"]) == key(tip) else nxt["a"]
                cur = nxt
        if len(chain) > 1:
            out.append(chain)
    return out


def _chain_ends(chain: list[dict]) -> tuple:
    if len(chain) == 1:
        return chain[0]["a"], chain[0]["b"]
    first, second = chain[0], chain[1]
    k = lambda p: (round(p[0], 3), round(p[1], 3))  # noqa: E731
    start = first["a"] if k(first["b"]) in (k(second["a"]), k(second["b"])) else first["b"]
    last, prev = chain[-1], chain[-2]
    end = last["b"] if k(last["a"]) in (k(prev["a"]), k(prev["b"])) else last["a"]
    return start, end


def straighten(bd: Board, net: str, done: list[Edit]) -> list[Edit]:
    """Chords for the net's staircase chains outside BGA fields where the straight segment is clear."""
    keep = bd.keep
    edits = []
    trees: dict[str, tuple] = {}
    for chain in _chains(bd, net):
        layer, w = chain[0]["layer"], chain[0]["width"]
        # drop the segments that touch a BGA field first, so a chain crossing the channel between two packages
        # straightens across the whole channel instead of being cut in half (trial 2, 12 Nov)
        sub, piece = [], []
        for seg in chain:
            inside = keep is not None and keep.intersects(LineString([seg["a"], seg["b"]]).buffer(w / 2))
            if inside:
                if piece:
                    sub.append(piece)
                piece = []
            else:
                piece.append(seg)
        if piece:
            sub.append(piece)
        while sub:
            c = sub.pop()
            if len(c) < 2:
                continue
            a, b = _chain_ends(c)
            old = sum(math.dist(s["a"], s["b"]) for s in c)
            chord = LineString([a, b])
            if chord.length < 1e-6 or old - chord.length < 0.02:
                continue
            body = chord.buffer(w / 2 + bd.clearance + MARGIN)
            if layer not in trees:
                trees[layer] = _obstacles(bd, layer, net, done + edits)
            tree, geoms, _ = trees[layer]
            ok = (keep is None or not keep.intersects(chord.buffer(w / 2))) and _clear(tree, geoms, body)
            if ok and (bd.outline is None or bd.outline.contains(chord)):
                edits.append(Edit(net, [s["uuid"] for s in c], layer, w, [a, b], -(old - chord.length), "straighten"))
                trees.pop(layer, None)
            elif len(c) >= 3:
                mid = len(c) // 2
                sub += [c[:mid + 1], c[mid + 1:]] if len(c) > 3 else [c[:2]]  # pieces never share a segment
    return edits


# ------------------------------------------------------------------------------------------------ serpentines


def serpentine(a, b, n: int, amp: float, pitch: float, side: int, gap: float = END_GAP) -> list:
    """Points of a segment a->b with ``n`` one-sided U bumps of height ``amp`` (adds exactly 2*n*amp)."""
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L = math.hypot(dx, dy)
    ux, uy = dx / L, dy / L
    nx, ny = -uy * side, ux * side
    span = n * 2 * pitch - pitch
    s0 = gap + (L - 2 * gap - span) / 2
    pts = [a]
    for i in range(n):
        s = s0 + i * 2 * pitch
        p0 = (ax + ux * s, ay + uy * s)
        p1 = (p0[0] + nx * amp, p0[1] + ny * amp)
        p2 = (p1[0] + ux * pitch, p1[1] + uy * pitch)
        p3 = (p0[0] + ux * pitch, p0[1] + uy * pitch)
        pts += [p0, p1, p2, p3]
    pts.append(b)
    return [(round(x, 4), round(y, 4)) for x, y in pts]


def _pitch(bd: Board, w: float) -> float:
    return max(4 * w, w + 2 * (bd.clearance + MARGIN))


def _runs(bd: Board, net: str) -> list[tuple]:
    """(segment, run start, run end) for the net's segments, clipped to the part outside the BGA fields."""
    runs = []
    for s in (s for s in bd.segs if s["net"] == net):
        keep = bd.keep_on(s["layer"])
        a, b = s["a"], s["b"]
        if keep is not None:
            free = LineString([a, b]).difference(keep.buffer(s["width"] / 2 + bd.clearance + MARGIN))
            parts = [free] if free.geom_type == "LineString" else list(getattr(free, "geoms", []))
            parts = [g for g in parts if g.geom_type == "LineString" and g.length > 0]
            if not parts:
                continue
            g = max(parts, key=lambda g: g.length)
            a, b = tuple(g.coords[0]), tuple(g.coords[-1])
            if math.dist(a, s["a"]) > math.dist(b, s["a"]):
                a, b = b, a
        runs.append((s, a, b))
    runs.sort(key=lambda r: -math.dist(r[1], r[2]))
    return runs


def place(bd: Board, net: str, need: float, placed: list[Edit]) -> tuple[list[Edit], float]:
    """Serpentines adding up to ``need`` mm on ``net``, longest free runs first. Returns (edits, mm added)."""
    left = need
    out: list[Edit] = []
    trees: dict[str, tuple] = {}
    taken = {u for e in placed for u in e.uuids}  # a segment another edit already replaces
    for s, ra, rb in _runs(bd, net):
        if left <= MIN_ADD:
            break
        if s["uuid"] in taken:
            continue
        keep = bd.keep_on(s["layer"])
        w = s["width"]
        L = math.dist(ra, rb)
        pitch = _pitch(bd, w)
        room = L - 2 * END_GAP
        if room < 2 * pitch:
            continue
        if s["layer"] not in trees:
            trees[s["layer"]] = _obstacles(bd, s["layer"], net, placed + out)
        tree, geoms, _ = trees[s["layer"]]
        best = None
        for amp in AMPLITUDES:
            n = min(int((room + pitch) // (2 * pitch)), max(1, math.ceil(left / (2 * amp))))
            a_exact = min(amp, left / (2 * n))
            if a_exact < w / 2:  # below half a track width a bump is not worth placing (and DRC-noisy)
                continue
            for side in (1, -1):
                core = serpentine(ra, rb, n, a_exact, pitch, side)
                new = LineString(core).difference(LineString([ra, rb]).buffer(w / 4))
                if new.is_empty:
                    continue
                if bd.outline is not None and not bd.outline.contains(new):
                    continue
                if keep is not None and keep.intersects(new.buffer(w / 2)):
                    continue
                if not _clear(tree, geoms, new.buffer(w / 2 + bd.clearance + MARGIN)):
                    continue
                pts = ([s["a"]] if ra != s["a"] else []) + core + ([s["b"]] if rb != s["b"] else [])
                best = (pts, 2 * n * a_exact)
                break
            if best:
                break
        if best is None:
            continue
        pts, added = best
        out.append(Edit(net, [s["uuid"]], s["layer"], w, pts, round(added, 4)))
        trees.pop(s["layer"], None)
        left -= added
    return out, sum(e.added_mm for e in out)


def _obstacles_skip(bd: Board, layer: str, skip: set, extra: list):
    geoms = []
    for s in bd.segs:
        if s["layer"] == layer and s["net"] not in skip:
            geoms.append(LineString([s["a"], s["b"]]).buffer(s["width"] / 2))
    for net, x, y, r in bd.vias:
        if net not in skip:
            geoms.append(Point(x, y).buffer(r))
    for net, _x, _y, geom, lys in bd.pads:
        if layer in lys and net not in skip:
            geoms.append(geom)
    for e in extra:
        if e.layer == layer and e.net not in skip:
            geoms.append(LineString(e.points).buffer(e.width / 2))
    return (STRtree(geoms) if geoms else None), geoms


def place_pair(bd: Board, p: str, n: str, need: float, placed: list[Edit], skew: float = 0.0
               ) -> tuple[list[Edit], float]:
    """v184: serpentines on both halves of a differential pair at once, the inner half's bumps nested inside the
    outer half's at the pair gap, so the pair stays coupled and each half gains the same length. tau-zero: every DQS
    pair was "blocked" for one-sided bumps, each half boxed in by its own partner. Works on parallel P/N segments at
    the pair pitch; returns (edits, mm added to each half)."""
    out: list[Edit] = []
    left = need
    sp = [s for s in bd.segs if s["net"] == p]
    sn = [s for s in bd.segs if s["net"] == n]
    cands = []
    for a in sp:
        for b in sn:
            if a["layer"] != b["layer"]:
                continue
            ax, ay = a["a"]
            dx, dy = a["b"][0] - ax, a["b"][1] - ay
            La = math.hypot(dx, dy)
            bx, by = b["b"][0] - b["a"][0], b["b"][1] - b["a"][1]
            Lb = math.hypot(bx, by)
            if La < 1.0 or Lb < 1.0:
                continue
            ux, uy = dx / La, dy / La
            if abs(abs(ux * bx + uy * by) / Lb - 1) > 1e-3:
                continue
            off = (b["a"][0] - ax) * -uy + (b["a"][1] - ay) * ux  # b's line, along a's left normal
            if not (a["width"] / 2 + b["width"] / 2 < abs(off) < a["width"] + 0.4):
                continue
            t = sorted([(b["a"][0] - ax) * ux + (b["a"][1] - ay) * uy, (b["b"][0] - ax) * ux + (b["b"][1] - ay) * uy])
            t0, t1 = max(0.0, t[0]), min(La, t[1])
            if t1 - t0 >= 1.0:
                cands.append((t1 - t0, a, b, ux, uy, off, t0, t1))
    cands.sort(key=lambda c: -c[0])
    for _L, a, b, ux, uy, off, t0, t1 in cands:
        if left <= MIN_ADD:
            break
        w = a["width"]
        keep = bd.keep_on(a["layer"])
        tree, geoms = _obstacles_skip(bd, a["layer"], {p, n}, placed + out)
        d = abs(off)
        pitch = _pitch(bd, w) + 2 * d  # the outer bump spans the inner one plus the pair pitch each side
        room = (t1 - t0) - 2 * END_GAP
        if room < 2 * pitch:
            continue
        pa0 = (a["a"][0] + ux * t0, a["a"][1] + uy * t0)
        pa1 = (a["a"][0] + ux * t1, a["a"][1] + uy * t1)
        pb0 = (pa0[0] - uy * off, pa0[1] + ux * off)
        pb1 = (pa1[0] - uy * off, pa1[1] + ux * off)
        nside = 1 if off > 0 else -1  # n lies on the left of p (seen along a) when off > 0
        best = None
        for amp in AMPLITUDES:
            nb = min(int((room + pitch) // (2 * pitch)), max(1, math.ceil(left / (2 * amp))))
            a_exact = min(amp, left / (2 * nb))
            if a_exact < w:
                continue
            for side in (1, -1):
                # side +1 bumps to a's left. The half on the bump side is the outer one: its bumps are wider by the
                # pair pitch each side and as tall, so both halves gain exactly 2*amp per bump and stay at the gap.
                # v185: a skew goes on the outer half as taller bumps (the shorter half must be the outer one)
                n_outer = side == nside
                if skew and (skew > 0) == n_outer:
                    continue
                extra = abs(skew) / (2 * nb)
                if n_outer:
                    core_n = _outer(pb0, pb1, nb, a_exact + extra, pitch, side, d)
                    core_p = serpentine(pa0, pa1, nb, a_exact, pitch, side)
                else:
                    core_p = _outer(pa0, pa1, nb, a_exact + extra, pitch, side, d)
                    core_n = serpentine(pb0, pb1, nb, a_exact, pitch, side)
                lp, ln = LineString(core_p), LineString(core_n)
                if bd.outline is not None and not (bd.outline.contains(lp) and bd.outline.contains(ln)):
                    continue
                if keep is not None and (keep.intersects(lp.buffer(w / 2)) or keep.intersects(ln.buffer(w / 2))):
                    continue
                body = unary_union([lp.buffer(w / 2 + bd.clearance + MARGIN), ln.buffer(w / 2 + bd.clearance + MARGIN)])
                if not _clear(tree, geoms, body):
                    continue
                if lp.distance(ln) < bd.clearance - 1e-6:
                    continue
                best = (core_p, core_n, 2 * nb * a_exact)
                break
            if best:
                break
        if best is None:
            continue
        core_p, core_n, added = best
        skew = 0.0  # applied once
        for seg, core, net in ((a, core_p, p), (b, core_n, n)):
            if math.dist(seg["a"], core[0]) > math.dist(seg["a"], core[-1]):
                core = list(reversed(core))
            out.append(Edit(net, [seg["uuid"]], seg["layer"], seg["width"], [seg["a"]] + core + [seg["b"]],
                            round(added, 4), kind="pair"))
        left -= added
    return out, need - left


def _outer(a, b, n: int, amp: float, pitch: float, side: int, off: float) -> list:
    """The outer half of a pair serpentine: bumps as tall as its partner's, each starting ``off`` earlier and ending
    ``off`` later, so the partner's bump sits inside it at the pair pitch (adds exactly 2*amp per bump)."""
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L = math.hypot(dx, dy)
    ux, uy = dx / L, dy / L
    nx, ny = -uy * side, ux * side
    span = n * 2 * pitch - pitch
    s0 = END_GAP + (L - 2 * END_GAP - span) / 2
    pts = [a]
    for i in range(n):
        s = s0 + i * 2 * pitch - off
        p0 = (ax + ux * s, ay + uy * s)
        p1 = (p0[0] + nx * amp, p0[1] + ny * amp)
        p2 = (p1[0] + ux * (pitch + 2 * off), p1[1] + uy * (pitch + 2 * off))
        p3 = (p0[0] + ux * (pitch + 2 * off), p0[1] + uy * (pitch + 2 * off))
        pts += [p0, p1, p2, p3]
    pts.append(b)
    return [(round(x, 4), round(y, 4)) for x, y in pts]


def why_no_room(bd: Board, net: str) -> tuple[str, str]:
    """(reason, detail) for a net that took less than it needed."""
    segs = [s for s in bd.segs if s["net"] == net]
    total = sum(math.dist(s["a"], s["b"]) for s in segs) or 1e-9
    inside = sum(LineString([s["a"], s["b"]]).intersection(k).length for s in segs
                 if (k := bd.keep_on(s["layer"])) is not None)
    runs = _runs(bd, net)
    longest = max((math.dist(r[1], r[2]) for r in runs), default=0.0)
    w = segs[0]["width"] if segs else 0.1
    need_run = 2 * _pitch(bd, w) + 2 * END_GAP
    if inside / total > 0.8:
        return "inside_bga", f"{inside / total:.0%} of its {total:.1f} mm is inside BGA fields"
    if longest < need_run:
        return "short_runs", (f"longest straight run outside the BGA fields is {longest:.2f} mm; a serpentine needs "
                              f"{need_run:.2f} mm (pitch {_pitch(bd, w):.2f} mm)")
    s, ra, rb = runs[0]
    tree, geoms, nets = _obstacles(bd, s["layer"], net, [])
    probe = LineString([ra, rb]).buffer(w / 2 + bd.clearance + MARGIN + 2 * w)
    near = sorted({hispeed.bare(nets[i]) for i in (tree.query(probe) if tree is not None else []) if geoms[i].intersects(probe)})
    return "blocked", (f"its longest free run ({longest:.1f} mm on {s['layer']}) has copper close on both sides"
                       + (f": {', '.join(near[:4])}" if near else ""))


# ------------------------------------------------------------------------------------------------ board edits


def _segment_block(text: str, seg_uuid: str) -> tuple[int, int] | None:
    i = text.find(f'(uuid "{seg_uuid}")')
    if i < 0:
        return None
    start = text.rfind("(segment", 0, i)
    depth, j = 0, start
    while j < len(text):
        c = text[j]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return start, j + 1
        elif c == '"':
            j = text.index('"', j + 1)
        j += 1
    return None


def _segments_sexpr(e: Edit, indent: str) -> str:
    out = []
    for (a, b), u in zip(zip(e.points, e.points[1:], strict=False), e.new_uuids, strict=False):
        if math.dist(a, b) < 1e-6:
            continue
        out.append(f'(segment\n{indent}\t(start {a[0]:g} {a[1]:g})\n{indent}\t(end {b[0]:g} {b[1]:g})\n'
                   f'{indent}\t(width {e.width:g})\n{indent}\t(layer "{e.layer}")\n{indent}\t(net "{e.net}")\n'
                   f'{indent}\t(uuid "{u}")\n{indent})')
    return f"\n{indent}".join(out)


def apply(text: str, edits: list[Edit]) -> str:
    """Apply edits in order (a serpentine on a straightened chord finds the chord's segment by its uuid)."""
    for e in edits:
        spans = [s for s in (_segment_block(text, u) for u in e.uuids) if s]
        if not spans:
            continue
        first = min(spans)
        line_start = text.rfind("\n", 0, first[0]) + 1
        indent = text[line_start:first[0]]
        new = _segments_sexpr(e, indent)
        for st, en in sorted(spans, reverse=True):
            if (st, en) == first:
                text = text[:st] + new + text[en:]
            else:
                # drop the block and the line it sat on
                ls = text.rfind("\n", 0, st)
                text = text[:ls] + text[en:]
    return text


# ------------------------------------------------------------------------------------------------ targets


@dataclass
class Lane:
    label: str
    unit: str
    tol: float
    pn_tol: float
    p: str
    n: str
    members: list  # net names
    kind: str = "dqs"  # dqs | ck
    chan: str = ""  # channel key shared by a channel's CK lane and its DQS lanes
    dqs_ck: float | None = None  # allowed DQS vs CK difference (same unit)
    lane_spread: float | None = None  # asymmetric DQ-to-DQS profile, in the same unit


def measure_all(pcb: Path, groups, ddr_rules: str | None = None) -> dict:
    """Current values: {"ddr": {net: (value, unit_per_mm)}, "unit": ps|mm, "lanes": [...], "mm": {net: mm}}."""
    b = ddr.load(pcb)
    out = {"ddr": {}, "unit": None, "lanes": [], "mm": hispeed.lengths(b.segs), "dn": {}, "nets": b.nets}
    dn, R = (ddr.ddr_nets(b, groups)[0], None)
    if dn and b.st.gaps:
        R = ddr.rules_for(b, ddr_rules)[1]
    out["dn"] = dn
    if not dn or R is None:
        return out
    unit_ps = R["unit"] == "ps"
    out["unit"] = R["unit"]
    for n in dn:
        m = ddr.measure(b, n)
        if m is not None and not math.isnan(m.ps):
            out["ddr"][n] = (m.ps if unit_ps else m.mm, (m.ps_mm if unit_ps else 1.0) or 1.0)
    dqs = ddr._pairs_of(dn, None, "dqs")
    for lane in sorted({(d.chan, d.byte) for d in dn.values() if d.role in ("dq", "dm")}, key=ddr._lane_key):
        pn = dqs.get(lane, {})
        if "P" in pn and "N" in pn:
            members = sorted(n for n, d in dn.items() if (d.chan, d.byte) == lane and d.role in ("dq", "dm"))
            out["lanes"].append(Lane(f"DQS {ddr._lane(*lane)}", R["unit"], R["dq_dqs"], R["dqs_pn"], pn["P"], pn["N"],
                                     members, "dqs", "/".join(x for x in lane[0] if x), R["dqs_ck"], R.get("lane_spread")))
    for (chan, _b), pn in sorted(ddr._pairs_of(dn, None, "ck").items(), key=lambda kv: ddr._lane_key(kv[0])):
        if "P" in pn and "N" in pn:
            members = sorted(n for n, d in dn.items() if d.role in ("ca", "cs", "cke") and d.chan == chan)
            out["lanes"].append(Lane(f"CK {'/'.join(x for x in chan if x) or '-'}", R["unit"], R["ca_ck"], R["ck_pn"], pn["P"], pn["N"],
                                     members, "ck", "/".join(x for x in chan if x), R["dqs_ck"]))
    out["lanes"].sort(key=lambda ln: (ln.kind != "ck", ln.label))  # CK first: DQS lanes are kept within reach of it
    return out


def _group_fails(groups, mm: dict, nets: list) -> set[str]:
    """Names of declared mm length-match groups (and pair groups) that fail on lengths ``mm``."""
    bad = set()
    for g in groups:
        ns = [n for n in hispeed.match(nets, g.nets) if mm.get(n, 0) > 0]
        if len(ns) < 2:
            continue
        if g.kind == "length_match" and max(mm[n] for n in ns) - min(mm[n] for n in ns) > g.tolerance_mm:
            bad.add(g.name)
        if g.kind == "diff_pairs":
            for p, n in hispeed.pairs(ns)[0]:
                if abs(mm[p] - mm[n]) > g.tolerance_mm:
                    bad.add(g.name)
    return bad


# ------------------------------------------------------------------------------------------------ the step


def _drc_nets(pcb: Path, pro: Path, out: Path) -> tuple[int, Counter]:
    """(error count, Counter of (violation type, net) for error violations)."""
    from . import kicad

    data = kicad.drc(kicad.Project(pcb.parent, pro, pcb.with_suffix(".kicad_sch"), pcb), out, parity=False,
                     refill=True)
    errs = [v for v in data.get("violations", []) if v.get("severity") == "error"]
    keys: Counter = Counter()
    for v in errs:
        for it in v.get("items", []):
            m = re.search(r"\[([^\]]+)\]", it.get("description", ""))
            if m:
                keys[(v.get("type"), m.group(1))] += 1
    return len(errs), keys


def _bare_eq(a: str, b: str) -> bool:
    return hispeed.bare(a) == hispeed.bare(b)


def _wanted(name: str, pats: list[str] | None) -> bool:
    if not pats:
        return True
    b = hispeed.bare(name)
    return any(_bare_eq(name, p) or re.fullmatch(p.replace("*", ".*"), b, re.I) for p in pats)


def clearance_of(pro: Path, override: float | None = None) -> float:
    if override:
        return override
    proj = json.loads(pro.read_text()) if pro.exists() else {}
    from .netclasses import Rules

    clr = max(Rules.of(proj).min_clearance, 0.09)
    for c in (proj.get("net_settings", {}) or {}).get("classes", []):
        if c.get("name") == "Default" and c.get("clearance"):
            clr = max(clr, float(c["clearance"]))
    return clr


def lane_target(vp: float, vn: float, core: list[float], tol: float, lane_spread: float | None = None) -> float:
    """Level the reference pair of a lane is tuned to; members are then lengthened up to it where they have room.

    By default the reference sits ``tol / 2`` below the longest member (``lane_spread`` below it for a spread rule).
    v259: with a +-tol rule it is never lifted past the shortest member's window (members get lengthened only where
    they have room; tau-zero's byte 0, members over 37 ps and no room, went from -8..+29 ps to -26..+11 ps with DM0
    out, and fits at -20..+17 ps under the cap), and never left below the longest member's window. When both cannot
    be kept with a 10% margin (members spread over 1.8 tol: tau-zero's CA, -13..+72 ps against +-44) it is centred
    on the spread. It never goes below the pair's own level (a reference is only lengthened)."""
    member_window = lane_spread if lane_spread is not None else tol / 2
    target = max(vp, vn, max(core, default=0.0) - member_window)
    if lane_spread is None and core:
        margin = 0.1 * tol
        lo = max(core) - tol + margin
        cap = min(core) + tol - margin
        target = max(vp, vn, max(lo, min(target, cap)) if lo <= cap else (max(core) + min(core)) / 2)
    return target


def tune_board(pcb: str | Path, pro: str | Path, groups, dry_run: bool = False, nets: list[str] | None = None,
               report_dir: str | Path | None = None, verify: bool = True, lanes: list[str] | None = None,
               straighten_first: bool = True, clearance: float | None = None, ddr_rules: str | None = None) -> dict:
    """Tune ``pcb`` (in place unless ``dry_run``). Returns a JSON-able report."""
    pcb, pro = Path(pcb).resolve(), Path(pro).resolve()
    clr = clearance_of(pro, clearance)
    text0 = pcb.read_text()
    report: dict = {"board": str(pcb), "dry_run": dry_run, "clearance_mm": clr, "lanes": {}, "pairs": {},
                    "groups": {}, "nets": [], "outliers": [], "drc": {}, "straightened": 0}
    results: dict[str, NetResult] = {}

    def res(n: str) -> NetResult:
        return results.setdefault(n, NetResult(n))

    with tempfile.TemporaryDirectory(prefix="rea-tune-") as td:
        work = Path(td) / pcb.name
        work.write_text(text0)
        before = measure_all(work, groups, ddr_rules)
        mm0 = dict(before["mm"])
        fails0 = _group_fails(groups, mm0, before["nets"])
        report["groups_failing_before"] = sorted(fails0)

        # which nets are in play
        def lane_selected(ln) -> bool:
            if nets and not any(_wanted(n, nets) for n in [ln.p, ln.n, *ln.members]):
                return False
            if not lanes:
                return True
            lane_nets_ = {ln.p, ln.n, *ln.members}
            for x in lanes:
                if x.lower() in ln.label.lower():
                    return True
                # a spec group name (DDR_CH0_BYTE_A1) selects the lane its nets belong to
                for g in groups:
                    if x.lower() in g.name.lower() and set(hispeed.match(before["nets"], g.nets)) & lane_nets_:
                        return True
            return False

        lane_list = [ln for ln in before["lanes"] if lane_selected(ln)]
        lane_nets = {n for ln in lane_list for n in [ln.p, ln.n, *ln.members]}
        pair_jobs, group_jobs = [], []
        for g in groups:
            if lanes and not any(x.lower() in g.name.lower() for x in lanes):
                continue
            ns = [n for n in hispeed.match(before["nets"], g.nets) if n not in before["dn"] and mm0.get(n, 0) > 0]
            if g.kind == "diff_pairs":
                pair_jobs += [(g, p, n) for p, n in hispeed.pairs(ns)[0]]
            elif g.kind == "length_match" and len(ns) > 1:
                group_jobs.append((g, ns))
        play = lane_nets | {x for _, p, n in pair_jobs for x in (p, n)} | {x for _, ns in group_jobs for x in ns}
        play = {n for n in play if _wanted(n, nets)}

        # 1. straighten
        edits: list[Edit] = []
        bd = board_from_text(text0, clr)
        if straighten_first:
            for n in sorted(play):
                got = straighten(bd, n, edits)
                if got:
                    edits += got
                    res(n).straightened_mm = round(-sum(e.added_mm for e in got), 3)
            report["straightened"] = sum(1 for e in edits if e.kind == "straighten")
            if edits:
                work.write_text(apply(text0, edits))
        cur = measure_all(work, groups, ddr_rules) if edits else before
        bd = board_from_text(work.read_text(), clr)

        def val(n):
            return cur["ddr"].get(n, (None, 1.0))

        placed: list[Edit] = []

        def add(n: str, mm: float, why: str) -> float:
            r = res(n)
            r.why, r.need_mm = why, round(r.need_mm + mm, 3)
            got, done = place(bd, n, mm, edits + placed)
            placed.extend(got)
            r.added_mm = round(r.added_mm + done, 3)
            return done

        # 2. lanes: reference pair first, then members to the level the pair reached. CK channels go first, so each
        # DQS lane can be kept within the DQS-vs-CK window of its channel's clock (trial 2, 12 Nov).
        ck_level: dict[str, float] = {}

        def detour(n: str) -> float | None:
            """Routed length over the straight-line distance between the net's two farthest pads."""
            pts = [(x, y) for pn_, x, y, _g, _l in bd.pads if pn_ == n]
            if len(pts) < 2:
                return None
            far = max(math.dist(p_, q_) for i, p_ in enumerate(pts) for q_ in pts[i + 1:])
            return cur["mm"].get(n, 0.0) / far if far > 0.5 else None

        for ln in lane_list:
            (vp, kp), (vn, kn) = val(ln.p), val(ln.n)
            ms = {m: val(m) for m in ln.members if val(m)[0] is not None}
            if vp is None or vn is None:
                continue
            vals0 = sorted(v for v, _ in ms.values())
            median = vals0[len(vals0) // 2] if vals0 else 0.0
            # an extreme detour (> 1.6x its straight line and well above the lane) must not drag the lane up
            core = {m: v for m, (v, _) in ms.items() if not ((detour(m) or 1.0) > 1.6 and v > median + 2 * ln.tol)}
            target = lane_target(vp, vn, list(core.values()), ln.tol, ln.lane_spread)
            ck = ck_level.get(ln.chan) if ln.kind == "dqs" else None
            if ck is not None and ln.dqs_ck:
                window = 0.0 if ln.lane_spread is not None else (
                    max(ln.dqs_ck - 4.0, ln.dqs_ck * 0.8) if ln.unit == "ps" else ln.dqs_ck * 0.8)
                target = min(target, max(ck + window, max(vp, vn)))
            want_p, want_n = target - vp, target - vn
            # v184: the length both halves need goes in as one coupled pair serpentine first
            common = min(want_p / kp, want_n / kn) if _wanted(ln.p, nets) and _wanted(ln.n, nets) else 0.0
            if common > MIN_ADD:
                got_pair, done_pair = place_pair(bd, ln.p, ln.n, common, edits + placed)
                if got_pair:
                    placed.extend(got_pair)
                    for hn in (ln.p, ln.n):
                        r_ = res(hn)
                        r_.added_mm = round(r_.added_mm + done_pair, 3)
                        r_.need_mm = round(r_.need_mm + done_pair, 3)
                        r_.why = f"{ln.label} pair serpentine to {target:.1f} {ln.unit}"
                    vp, vn = vp + done_pair * kp, vn + done_pair * kn
                    want_p, want_n = target - vp, target - vn
            got_p = add(ln.p, want_p / kp, f"{ln.label} P to {target:.1f} {ln.unit}") * kp if _wanted(ln.p, nets) and want_p / kp > MIN_ADD else 0.0
            got_n = add(ln.n, want_n / kn, f"{ln.label} N to {target:.1f} {ln.unit}") * kn if _wanted(ln.n, nets) and want_n / kn > MIN_ADD else 0.0
            lp, lnv = vp + got_p, vn + got_n
            if abs(lp - lnv) > ln.pn_tol and _wanted(ln.p, nets) and _wanted(ln.n, nets):
                # v185: the skew as one pair serpentine, the short half outside with taller bumps
                sk = (lnv - lp) / kp  # mm the P half is short (+) or long (-)
                got_s, done_s = place_pair(bd, ln.p, ln.n, max(2 * MIN_ADD, 0.2), edits + placed, skew=sk)
                if got_s:
                    placed.extend(got_s)
                    lp, lnv = lp + (done_s + max(sk, 0)) * kp, lnv + (done_s + max(-sk, 0)) * kn
            if abs(lp - lnv) > ln.pn_tol and max(lp, lnv) > max(vp, vn):
                # one leg could not keep up: hold the higher one back to its partner (exactly), never below where it
                # started; the pair's skew must not grow and ends as small as the copper allows
                hi, hi_k, hi_v0 = (ln.p, kp, vp) if lp > lnv else (ln.n, kn, vn)
                level = max(hi_v0, min(lp, lnv))
                placed[:] = [e for e in placed if e.net != hi or e.kind == "pair"]
                r = res(hi)
                r.added_mm, r.need_mm = 0.0, 0.0
                redo = (level - hi_v0) / hi_k
                got = add(hi, redo, f"{ln.label} held to its partner") * hi_k if redo > MIN_ADD else 0.0
                r.status = "held"
                r.note = "held back to its partner's level so the pair's skew does not grow"
                if hi == ln.p:
                    lp = vp + got
                else:
                    lnv = vn + got
            mid = (lp + lnv) / 2
            if ln.kind == "ck":
                ck_level[ln.chan] = mid
            outl, planned = [], {}
            short_ref = mid < target - ln.tol
            if ln.lane_spread is not None:
                upper = mid + ln.lane_spread
                trigger = goal = max(mid - ln.tol, max(mid, max((v for v, _ in ms.values()), default=mid)) - ln.lane_spread)
            else:
                upper, trigger, goal = mid + ln.tol, mid - ln.tol * 0.5, mid
            for m, (v, k) in ms.items():
                planned[m] = v
                if v > upper:
                    if nets and not _wanted(m, nets):
                        continue
                    outl.append(m)
                    rr = res(m)
                    rr.status, rr.why = "outlier", f"{ln.label} member"
                    ratio = detour(m)
                    if short_ref and ratio is not None and ratio <= 1.25:
                        rr.note = (f"{v - mid:.1f} {ln.unit} longer than its reference, but it is already close to its "
                                   f"straight line ({ratio:.2f}x): the reference pair could not reach "
                                   f"{target:.1f} {ln.unit}; give the pair room rather than re-routing this net")
                    else:
                        rr.note = (f"{v - mid:.1f} {ln.unit} longer than its reference after tuning"
                                   + (f" and {ratio:.1f}x its straight line" if ratio else "")
                                   + ": shorten or re-route it; adding copper elsewhere cannot fix it")
                elif v < trigger and _wanted(m, nets):
                    got_m = add(m, (goal - v) / k, f"{ln.label} member to {goal:.1f} {ln.unit}")
                    planned[m] = v + got_m * k
            report["outliers"] += [hispeed.bare(o) for o in outl]
            vals = [v for v, _ in ms.values()]
            pv = list(planned.values())
            report["lanes"][ln.label] = {"unit": ln.unit, "pn_before": round(abs(vp - vn), 2),
                                         "pn_after_planned": round(abs(lp - lnv), 2), "target": round(target, 2),
                                         "ref_reached": round(mid, 2),
                                         "member_spread_before": round(max(vals) - min(vals), 2) if vals else 0.0,
                                         "member_spread_planned": round(max(pv) - min(pv), 2) if pv else 0.0,
                                         "outliers": [hispeed.bare(o) for o in outl]}

        # 3. other pairs and length groups (mm)
        mm = cur["mm"]
        for g, p, n in pair_jobs:
            d = mm[p] - mm[n]
            if abs(d) > g.tolerance_mm * 0.5:
                short = n if d > 0 else p
                if _wanted(short, nets):
                    add(short, abs(d), f"{g.name} P/N skew")
                report["pairs"][f"{hispeed.bare(p)}/{hispeed.bare(n)}"] = round(d, 3)
        for g, ns in group_jobs:
            top = max(mm[n] for n in ns)
            for n in ns:
                if mm[n] < top - g.tolerance_mm / 2 and _wanted(n, nets):
                    add(n, top - mm[n] - g.tolerance_mm / 4, f"{g.name} length match")
            report["groups"][g.name] = round(top - min(mm[n] for n in ns), 3)

        # status and reasons
        for n, r in results.items():
            if r.status in ("outlier",):
                continue
            if r.need_mm <= MIN_ADD:
                r.status = r.status if r.status == "held" else ("straightened" if r.straightened_mm else "ok")
                continue
            if r.status != "held":
                r.status = "tuned" if r.added_mm >= r.need_mm - MIN_ADD else ("partial" if r.added_mm > 0 else "no_room")
            if r.status in ("partial", "no_room"):
                if r.status == "partial":
                    took = sum(math.dist(rr[1], rr[2]) for rr in _runs(bd, n))
                    r.reason = "runs_full"
                    r.note = (f"its straight runs outside the BGA fields ({took:.1f} mm in all) took {r.added_mm:.2f} mm "
                              f"of serpentine; the other {r.need_mm - r.added_mm:.2f} mm needs more straight run")
                else:
                    r.reason, r.note = why_no_room(bd, n)

        # 4. a declared mm group that passed before must not fail after
        def lengths_after(eds):
            t = apply(text0, eds)
            p2 = Path(td) / "probe.kicad_pcb"
            p2.write_text(t)
            return hispeed.lengths(hispeed.load(p2)[0])

        mm_after = lengths_after(edits + placed)
        broke = _group_fails(groups, mm_after, before["nets"]) - fails0
        if broke:
            broken_nets = {n for g in groups if g.name in broke for n in hispeed.match(before["nets"], g.nets)}
            for e in placed + edits:
                if e.net in broken_nets:
                    r = res(e.net)
                    r.status, r.added_mm, r.straightened_mm = "rolled_back", 0.0, 0.0
                    r.note = f"would break {', '.join(sorted(broke))} (length match in mm), so it was put back"
            placed = [e for e in placed if e.net not in broken_nets]
            edits = [e for e in edits if e.net not in broken_nets]  # straightening can break a group too (trial 2)
        report["groups_broken_and_undone"] = sorted(broke)

        all_edits = edits + placed
        if not dry_run and all_edits:
            cp_pcb, cp_pro = Path(td) / ("v_" + pcb.name), Path(td) / ("v_" + pro.name)
            cp_pcb.write_text(text0)
            if pro.exists():
                shutil.copy2(pro, cp_pro)
            new_text = apply(text0, all_edits)
            if verify:
                e0, k0 = _drc_nets(cp_pcb, cp_pro, Path(td) / "drc0.json")
                e1 = e0
                for rnd in range(4):
                    cp_pcb.write_text(new_text)
                    e1, k1 = _drc_nets(cp_pcb, cp_pro, Path(td) / f"drc{rnd + 1}.json")
                    worse = {net for (t, net), c in k1.items() if c > k0.get((t, net), 0)}
                    bad = {e.net for e in all_edits if any(_bare_eq(e.net, w) for w in worse)}
                    # v184: a pair's halves go back together (tau-zero CK: N rolled back, P kept, skew 7 -> 18 ps)
                    partner = {}
                    for ln_ in lane_list:
                        partner[ln_.p], partner[ln_.n] = ln_.n, ln_.p
                    bad |= {partner[n_] for n_ in bad if n_ in partner}
                    if not bad:
                        break
                    for net in bad:
                        r = res(net)
                        r.status, r.added_mm, r.straightened_mm = "rolled_back", 0.0, 0.0
                        r.note = "its change showed up in a new DRC violation; put back as it was"
                    all_edits = [e for e in all_edits if e.net not in bad]
                    new_text = apply(text0, all_edits)
                report["drc"] = {"errors_before": e0, "errors_after": e1 if all_edits else e0}
            if all_edits:
                backup_dir = Path(report_dir) if report_dir else pcb.parent
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(pcb, backup_dir / f"{pcb.stem}.pre-tune.kicad_pcb")
                pcb.write_text(new_text)
            after = measure_all(pcb, groups, ddr_rules)
            report["groups_failing_after"] = sorted(_group_fails(groups, after["mm"], after["nets"]))
            for ln in after["lanes"]:
                if ln.label in report["lanes"]:
                    vp, vn = after["ddr"].get(ln.p, (0, 1))[0], after["ddr"].get(ln.n, (0, 1))[0]
                    vals = [after["ddr"][m][0] for m in ln.members if m in after["ddr"]]
                    report["lanes"][ln.label].update(pn_after=round(abs(vp - vn), 2), member_spread_after=round(
                        max(vals) - min(vals), 2) if vals else 0.0)
    report["nets"] = [asdict(r) for r in sorted(results.values(), key=lambda r: r.net)]
    report["counts"] = dict(Counter(r.status for r in results.values()))
    report["reasons"] = dict(Counter(r.reason for r in results.values() if r.reason))
    return report


def summary_text(rep: dict, limit: int = 80) -> str:
    c = rep.get("counts", {})
    lines = [f"length tuning {'(dry run) ' if rep.get('dry_run') else ''}of {Path(rep['board']).name} "
             f"(clearance {rep.get('clearance_mm')} mm): " + (", ".join(f"{k} {v}" for k, v in sorted(c.items()))
                                                              or "nothing to tune")]
    if rep.get("straightened"):
        lines.append(f"straightened {rep['straightened']} staircase chains")
    if rep.get("reasons"):
        lines.append("why nets did not fit: " + ", ".join(f"{k} {v}" for k, v in sorted(rep["reasons"].items())))
    if rep.get("drc"):
        lines.append(f"DRC errors {rep['drc'].get('errors_before')} -> {rep['drc'].get('errors_after')}")
    if rep.get("groups_broken_and_undone"):
        lines.append(f"put back to keep mm length groups passing: {', '.join(rep['groups_broken_and_undone'])}")
    for name, ln in (rep.get("lanes") or {}).items():
        after = "planned" if rep.get("dry_run") else "after"
        s = (f"{name}: P/N skew {ln['pn_before']} -> {ln.get('pn_after', ln['pn_after_planned'])} {ln['unit']}, "
             f"member spread {ln['member_spread_before']} -> "
             f"{ln.get('member_spread_after', ln.get('member_spread_planned'))} {ln['unit']} ({after})")
        if ln.get("outliers"):
            s += f"; outliers (too long, shorten or re-route): {', '.join(ln['outliers'])}"
        lines.append(s)
    rest = [r for r in rep.get("nets", []) if r["status"] in ("partial", "no_room", "rolled_back", "held")]
    for r in rest[:limit]:
        lines.append(f"  {hispeed.bare(r['net'])}: {r['status']} (needs {r['need_mm']} mm, added {r['added_mm']} mm)"
                     f"{' [' + r['reason'] + ']' if r['reason'] else ''} {r['note']}")
    if len(rest) > limit:
        lines.append(f"  ... and {len(rest) - limit} more in the JSON report")
    lines.append(f"{len(rep.get('nets', []))} nets considered")
    return "\n".join(lines)
