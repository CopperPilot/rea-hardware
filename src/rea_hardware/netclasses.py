"""Net classes for the autorouter: one class per declared high-speed group, sized from the stackup and the BGA pitch.

FreeRouting routes each net with its KiCad net class's track, clearance and via. The RK3588 board (11 Nov) had two
classes, Default 0.15 mm / via 0.6/0.3 and Power 0.5 mm, on a 0.65 mm-pitch SoC and LPDDR4X: neither track nor via
fits between the balls, so no DDR net could escape and the agents wrote their own routers for 10 hours instead.

``plan()`` works out, for every high-speed group of a board:
- the track width that meets the group's impedance on the board's own stackup (``hispeed.z0`` / ``zdiff``, the
  formulas the ``board.high_speed`` gate checks against), on the inner layer that needs the narrowest track;
- clamped to what escapes the finest BGA on the board (a track between two balls with clearance both sides);
- a via that fits between four balls (dog-bone), used for every class whose via does not.
When the impedance width does not fit the escape, the class gets the escape width and the plan says so: that is a
stackup decision (thinner dielectric) or neck-down routing, not something the router can fix.

``apply()`` writes the classes and exact-name patterns into the ``.kicad_pro`` (KiCad's DSN export carries them).
"""

from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import hispeed
from . import sexpr as sx

PREFIX = "HS_"  # classes this module owns (re-planned on every run; others are left alone)
MIN_ANNULAR = 0.075  # mm: the via ring we ask for (JLCPCB's floor is 0.05 on 6+ layers)
STEP = 0.005  # mm: widths and gaps are rounded to this


@dataclass
class Rules:
    min_track: float = 0.09
    min_clearance: float = 0.09
    min_via: float = 0.25
    min_drill: float = 0.15
    min_annular: float = 0.05

    @classmethod
    def of(cls, pro: dict) -> Rules:
        r = (pro.get("board", {}).get("design_settings", {}) or {}).get("rules", {}) or {}
        return cls(min_track=r.get("min_track_width", 0.09) or 0.09, min_clearance=r.get("min_clearance", 0.09) or 0.09,
                   min_via=r.get("min_via_diameter", 0.25) or 0.25, min_drill=r.get("min_through_hole_diameter", 0.15)
                   or 0.15, min_annular=r.get("min_via_annular_width", 0.05) or 0.05)


@dataclass
class NetClass:
    name: str
    group: str
    nets: list[str]
    track: float
    clearance: float
    via: float
    drill: float
    layer: str = ""
    target_ohm: float | None = None
    achieved_ohm: float | None = None
    dp_gap: float | None = None
    note: str = ""


@dataclass
class Plan:
    pitch: float | None
    ball: float | None
    escape_track: float | None
    via: float | None
    drill: float | None
    classes: list[NetClass] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _floor(x: float) -> float:
    return math.floor(x / STEP + 1e-9) * STEP


def _round(x: float) -> float:
    return round(round(x / STEP) * STEP, 4)


@dataclass
class Grid:
    ref: str
    pitch: float
    ball: float
    nets: set[str]


def grids(root) -> list[Grid]:
    """Every area-array footprint (BGA/LGA, >= 36 pads on a grid) with its pitch, ball size and nets."""
    out = []
    for fp in sx.children(root, "footprint"):
        pads = list(sx.children(fp, "pad"))
        if len(pads) < 36:
            continue
        pts = sorted({(round(sx.num(sx.child(p, "at"), 1), 3), round(sx.num(sx.child(p, "at"), 2), 3)) for p in pads})
        xs, ys = Counter(x for x, _ in pts), Counter(y for _, y in pts)
        # an area array: balls fill most of the grid (a QFN's edge pads fill under a quarter of theirs)
        if len(xs) < 6 or len(ys) < 6 or len(pts) < 0.35 * len(xs) * len(ys):
            continue
        ux = sorted(xs)
        steps = Counter(round(b - a, 3) for a, b in zip(ux, ux[1:], strict=False) if b - a > 0.05)
        if not steps:
            continue
        sizes = Counter(round(min(sx.num(sx.child(p, "size"), 1), sx.num(sx.child(p, "size"), 2)), 3) for p in pads)
        ref = next((str(q[2]) for q in sx.children(fp, "property") if len(q) > 2 and str(q[1]) == "Reference"), "?")
        nets = {str(n[1]) for p in pads if (n := sx.child(p, "net")) is not None and len(n) >= 2}
        out.append(Grid(ref, steps.most_common(1)[0][0], sizes.most_common(1)[0][0], nets))
    return out


def finest_grid(root) -> tuple[float, float] | None:
    """(pitch, ball size) of the finest-pitch area-array footprint, else None."""
    g = min(grids(root), key=lambda g: g.pitch, default=None)
    return (g.pitch, g.ball) if g else None


def escape_width(pitch: float, ball: float, clr: float) -> float:
    """The widest track that passes between two balls with ``clr`` either side."""
    return _floor(pitch - ball - 2 * clr)


def solve_width(st, layer: str, target: float, lo: float, hi: float = 1.0) -> float | None:
    """Track width for ``target`` ohm on ``layer`` (z0 falls as width grows), or None if outside [lo, hi]."""
    zl, zh = hispeed.z0(st, layer, lo), hispeed.z0(st, layer, hi)
    if zl is None or zh is None or not (zh <= target <= zl):
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        if hispeed.z0(st, layer, mid) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def solve_gap(st, layer: str, w: float, target: float, lo: float, hi: float = 1.0) -> float | None:
    """Pair gap for ``target`` ohm differential at width ``w`` (zdiff rises with the gap)."""
    zl, zh = hispeed.zdiff(st, layer, w, lo), hispeed.zdiff(st, layer, w, hi)
    if zl is None or zh is None or not (zl <= target <= zh):
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        if hispeed.zdiff(st, layer, w, mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


PAIR_GAP_MARGIN = 0.02  # mm above the clearance rule for a pair's own gap
CLASS_TOL = 0.05  # a class is on target within 5% (the gates allow 10%: margin for etch and Dk)


def _inner(st) -> list[str]:
    """Inner layers a track can run on. v184: layers the layer table types "power" (planes) are not routing layers;
    tau-zero's DDR classes were solved on In1 (a GND plane) and HDMI's on In4, so no signal layer met them."""
    planes = getattr(st, "plane_layers", set())
    inner = [c for c in st.copper[1:-1] if c not in planes]
    return inner or st.copper[1:-1] or list(st.copper)


def _plane_layers(root) -> set[str]:
    lay = sx.child(root, "layers")
    if lay is None:
        return set()
    return {str(e[1]) for e in lay[1:] if isinstance(e, list) and len(e) > 2 and str(e[2]) == "power"}


def plan(pcb: str | Path, groups: list, rules: Rules) -> Plan:
    root = sx.load(pcb)
    st = hispeed.load_stack(root)
    st.plane_layers = _plane_layers(root)
    nets = sorted(hispeed.board_nets(root))
    gs = grids(root)
    clr = rules.min_clearance
    fine = min(gs, key=lambda g: g.pitch, default=None)
    pitch, ball = (fine.pitch, fine.ball) if fine else (None, None)
    via = drill = None
    if fine:
        via = _floor(2 * (pitch * math.sqrt(2) / 2 - ball / 2 - clr))
        drill = max(rules.min_drill, _round(via - 2 * max(rules.min_annular, MIN_ANNULAR)))
        if via < max(rules.min_via, drill + 2 * rules.min_annular):
            via = drill = None
    # the Default class escapes the finest BGA a track can pass in (a 0.5 mm eMMC escapes its outer rows on top)
    passable = [g for g in gs if escape_width(g.pitch, g.ball, clr) >= rules.min_track]
    tight = min(passable, key=lambda g: g.pitch, default=None)
    escape = escape_width(tight.pitch, tight.ball, clr) if tight else None
    out = Plan(tight.pitch if tight else pitch, tight.ball if tight else ball, escape, via, drill)
    for g in gs:
        if escape_width(g.pitch, g.ball, clr) < rules.min_track:
            out.notes.append(f"{g.ref} ({g.pitch} mm pitch): no {rules.min_track} mm track passes between its balls; "
                             "escape the outer rows on the surface and the inner ones with via-in-pad")
    if fine and via is None:
        out.notes.append(f"no through via fits between {fine.ref}'s {pitch} mm-pitch balls; it needs via-in-pad (HDI)")
    taken: set[str] = set()
    for g in groups:
        members = [n for n in hispeed.match(nets, g.nets) if n not in taken]
        if not members:
            continue
        taken.update(members)
        touched = [g_ for g_ in gs if g_.nets & set(members)]
        widths = [escape_width(g_.pitch, g_.ball, clr) for g_ in touched]
        widths = [w_ for w_ in widths if w_ >= rules.min_track]
        hi_w = min(widths) if widths else 1.0
        pitch = min((g_.pitch for g_ in touched), default=None)
        vias = dict(via=via or rules.min_via, drill=drill or rules.min_drill)
        if g.kind == "diff_pairs" and g.diff_impedance_ohm:
            nc = _pair_class(g, members, st, rules, hi_w, pitch, vias)
        else:
            nc = _single_class(g, members, st, rules, hi_w, pitch, vias)
        if nc.note:
            out.notes.append(f"{g.name}: {nc.note}")
        out.classes.append(nc)
    return out


def _single_class(g, members, st, rules: Rules, hi_w: float, pitch, vias: dict) -> NetClass:
    nc = NetClass(name=PREFIX + g.name, group=g.name, nets=members, track=max(rules.min_track, min(0.1, hi_w)),
                  clearance=rules.min_clearance, **vias)
    target = g.impedance_ohm
    if not target:
        return nc
    nc.target_ohm = target
    sols = [(s, L) for L in _inner(st) if (s := solve_width(st, L, target, rules.min_track, 1.5))]
    if not sols:
        # v184: the narrowest legal track may already be on target within tolerance (tau-zero: 0.09 mm is 49.6
        # ohm against 50, and the old code called 50 "out of reach" and left the class at 0.1 mm = 47 ohm)
        L = _inner(st)[0]
        z = hispeed.z0(st, L, rules.min_track)
        nc.layer = L
        if z is not None and abs(z - target) <= CLASS_TOL * target:
            nc.track = rules.min_track
        else:
            nc.note = f"{target:g} ohm is out of reach on this stackup at widths {rules.min_track}-1.5 mm"
    else:
        s, nc.layer = min(sols)
        w = _round(s)
        if w > hi_w:
            nc.note = (f"{target:g} ohm needs {w} mm on {nc.layer}; only {hi_w} mm escapes the {pitch} mm BGA (about "
                       f"{hispeed.z0(st, nc.layer, hi_w):.0f} ohm): neck down in the BGA field, or use a thinner "
                       "dielectric")
            w = hi_w
        nc.track = max(rules.min_track, w)
    nc.achieved_ohm = round(hispeed.z0(st, nc.layer, nc.track) or 0, 1) or None
    return nc


def _pair_class(g, members, st, rules: Rules, hi_w: float, pitch, vias: dict) -> NetClass:
    """Width and gap for a differential target: the closest match whose width escapes the BGA (then the tightest
    gap, which routes densest)."""
    target = g.diff_impedance_ohm
    nc = NetClass(name=PREFIX + g.name, group=g.name, nets=members, track=rules.min_track,
                  clearance=rules.min_clearance, target_ohm=target, **vias)
    best = None
    for L in _inner(st):
        w = rules.min_track
        while w <= max(hi_w, rules.min_track) + 1e-9:
            # v184: a pair gap at exactly the clearance rule fails DRC at the router's diagonal bends (tau-zero USB:
            # 0.077-0.087 mm against 0.09, every USB pair rolled back)
            gap = rules.min_clearance + PAIR_GAP_MARGIN
            while gap <= 0.4 + 1e-9:
                zd = hispeed.zdiff(st, L, w, gap)
                if zd is not None:
                    # v184: any width/gap within CLASS_TOL of the target is as good; among those the tightest gap
                    # (coupled pairs; tau-zero's 100 ohm came back at 0.4 mm gap, effectively uncoupled)
                    err = abs(zd - target)
                    key = (0.0 if err <= CLASS_TOL * target else err, gap, -w)
                    if best is None or key < best[0]:
                        best = (key, L, round(w, 4), round(gap, 4), zd)
                gap += STEP
            w += STEP
    if best is None:
        nc.note = f"{target:g} ohm differential cannot be computed on this stackup"
        return nc
    _, nc.layer, nc.track, nc.dp_gap, zd = best
    nc.achieved_ohm = round(zd, 1)
    if abs(zd - target) > hispeed.IMPEDANCE_TOL * target:
        nc.note = (f"{target:g} ohm differential is out of reach with tracks that escape the {pitch} mm BGA (best "
                   f"{zd:.0f} ohm at {nc.track}/{nc.dp_gap} mm on {nc.layer}): neck down in the BGA field, or use a "
                   "thinner dielectric")
    return nc


def apply(pro_path: str | Path, p: Plan) -> dict:
    """Write the plan into the .kicad_pro: replace earlier HS_* classes and their patterns, and shrink any class via
    that cannot fit between the finest BGA's balls. Returns what changed."""
    pro_path = Path(pro_path)
    d = json.loads(pro_path.read_text())
    ns = d.setdefault("net_settings", {})
    classes = [c for c in ns.get("classes", []) if not str(c.get("name", "")).startswith(PREFIX)]
    shrunk = []
    for c in classes:
        if p.via and (c.get("via_diameter") or 0) > p.via:
            shrunk.append(c.get("name"))
            c["via_diameter"], c["via_drill"] = p.via, p.drill
        if c.get("name") == "Default" and p.pitch and p.escape_track:
            # signal nets escape the BGA too: one track between two balls, with its clearance both sides
            w = min(c.get("track_width") or p.escape_track, p.escape_track)
            room = _floor((p.pitch - p.ball - w) / 2)
            if (c.get("track_width") or 0) > w or (c.get("clearance") or 0) > room:
                shrunk.append("Default track/clearance")
            c["track_width"], c["clearance"] = w, round(min(c.get("clearance") or room, room), 4)
    template = next((c for c in classes if c.get("name") == "Default"), {})
    for nc in p.classes:
        c = dict(template)
        c.update(name=nc.name, track_width=nc.track, clearance=nc.clearance, via_diameter=nc.via, via_drill=nc.drill,
                 diff_pair_width=nc.track, diff_pair_gap=nc.dp_gap or nc.clearance, priority=10)
        classes.append(c)
    ns["classes"] = classes
    pats = [x for x in ns.get("netclass_patterns") or [] if not str(x.get("netclass", "")).startswith(PREFIX)]
    for nc in p.classes:
        pats += [{"netclass": nc.name, "pattern": n} for n in nc.nets]
    ns["netclass_patterns"] = pats
    pro_path.write_text(json.dumps(d, indent=2) + "\n")
    return {"classes": [nc.name for nc in p.classes], "nets": sum(len(nc.nets) for nc in p.classes),
            "via_shrunk": shrunk}
