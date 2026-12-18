"""High-speed routing checks on a KiCad board: routed length per net, P/N skew, and trace impedance from the
board's own stackup.

Impedance uses the IPC-2141 closed forms (microstrip on the outer layers, symmetric stripline inside). They are
within about 10% of a field solver for ordinary geometries, which is why the gate allows 15%. They are a design
check, not a substitute for the fab's impedance calculation on the ordered stackup.
"""

from __future__ import annotations

import fnmatch
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import sexpr as sx

IMPEDANCE_TOL = 0.10  # v184: +-10% as the fabs and the DDR guides state it (was 15%)
# Share of a controlled-impedance net's length that must lie over a copper plane on each reference layer. The
# formulas assume a plane there; tablet i1's DDR "passed" on an 8-layer stackup with no zones on any layer.
PLANE_COVER_MIN = 0.9


@dataclass
class Seg:
    net: str
    layer: str
    width: float
    a: tuple[float, float]
    b: tuple[float, float]
    length: float


@dataclass
class Stack:
    copper: list[str] = field(default_factory=list)  # top to bottom
    planes: dict = field(default_factory=dict)  # copper layer -> shapely geometry of its zone outlines
    cu_t: dict[str, float] = field(default_factory=dict)
    power_layers: set[str] = field(default_factory=set, kw_only=True)  # KiCad power layer roles
    gaps: list[tuple[float, float]] = field(default_factory=list)  # (thickness, epsilon_r) between copper i and i+1


def _net_names(root) -> dict[str, str]:
    names = {}
    for n in sx.children(root, "net"):
        if len(n) > 2:
            names[str(n[1])] = str(n[2])
    return names


def board_nets(root) -> set[str]:
    """Every net name on the board. KiCad 10 boards (version 2026xxxx) have no numbered net table: a net is only
    ``(net "name")`` on the pads and tracks that carry it. Reading the table alone left the RK3588 board's high-speed
    gate with only the nets that already had track, so every unrouted group read "no net matches" (11 Nov)."""
    out = set(_net_names(root).values())
    for n in sx.walk(root, "net"):
        if len(n) == 2 and isinstance(n[1], str) and not str(n[1]).lstrip("-").isdigit():
            out.add(str(n[1]))
    out.discard("")
    return out


def _seg_net(node, names: dict[str, str]) -> str:
    n = sx.child(node, "net")
    if n is None or len(n) < 2:
        return ""
    v = str(n[1])
    return names.get(v, v) if len(n) == 2 else str(n[2])


def load(pcb: str | Path) -> tuple[list[Seg], Stack]:
    root = sx.load(pcb)
    names = _net_names(root)
    segs: list[Seg] = []
    for kind in ("segment", "arc"):
        for t in sx.children(root, kind):
            a, b = sx.child(t, "start"), sx.child(t, "end")
            if a is None or b is None:
                continue
            pa, pb = (sx.num(a, 1), sx.num(a, 2)), (sx.num(b, 1), sx.num(b, 2))
            length = math.dist(pa, pb)
            mid = sx.child(t, "mid")
            if kind == "arc" and mid is not None:
                length = _arc_length(pa, (sx.num(mid, 1), sx.num(mid, 2)), pb)
            segs.append(Seg(_seg_net(t, names), str(sx.value(sx.child(t, "layer"), 1, "")),
                            sx.num(sx.child(t, "width"), 1, 0.0), pa, pb, length))
    st = load_stack(root)
    st.planes = load_planes(root, st.copper)
    return segs, st


def load_zones(root, copper: list[str]) -> list[tuple[str, str, object, str]]:
    """(copper layer, net name, outline polygon, rule) for every zone outline; ``*.Cu``/``F&B.Cu`` expanded.
    rule is "" for a copper zone, else the rule area's copperpour setting ("not_allowed", "allowed")."""
    from shapely.geometry import Polygon

    out = []
    for z in sx.children(root, "zone"):
        ko = sx.child(z, "keepout")
        rule = str(sx.value(sx.child(ko, "copperpour"), 1, "allowed")) if ko is not None else ""
        net = sx.zone_net(z)
        one, many = sx.child(z, "layer"), sx.child(z, "layers")
        names = [str(one[1])] if one is not None else [str(x) for x in (many[1:] if many is not None else [])]
        layers = set()
        for n in names:
            layers |= set(copper) if n == "*.Cu" else ({"F.Cu", "B.Cu"} if n == "F&B.Cu" else {n})
        for poly in sx.children(z, "polygon"):
            pts = sx.child(poly, "pts")
            xy = [(sx.num(q, 1), sx.num(q, 2)) for q in (sx.children(pts, "xy") if pts is not None else [])]
            if len(xy) >= 3:
                g = Polygon(xy).buffer(0)
                out += [(layer, net, g, rule) for layer in sorted(layers)]
    return out


def load_planes(root, copper: list[str]) -> dict:
    """Zone outlines per copper layer (any net; rule areas skipped). Outlines, not fills: DRC refills them."""
    from shapely.ops import unary_union

    by: dict[str, list] = {}
    for layer, net, g, rule in load_zones(root, copper):
        if not rule and net:
            by.setdefault(layer, []).append(g)
    return {k: unary_union(v) for k, v in by.items()}


def reference_layers(st: Stack, layer: str) -> list[str]:
    """The planes the impedance formula assumes: the next copper layer for an outer trace, both neighbours inside.

    v170: an inner layer next to another *signal* layer (In2/In3 of an S-G-S-S-G-S six-layer board) is a dual
    stripline: its return currents run in the nearest plane on each side, past the other signal layer. Asking for a
    zone on the neighbouring signal layer itself could never pass (tau-zero, 24 Nov: `board.high_speed` failed every
    In2/In3 track and the agents concluded the stackup was impossible). When the board has zones, a neighbour without
    one is skipped for the next layer out in that direction.

    For boards with designated power layers, prefer the nearest declared plane on each side.
    A local pour on a signal layer must not change every route's delay. A missing declared plane
    must still fail the coverage check. Preserve zone discovery on sides without a designated plane.
    """
    if layer not in st.copper or len(st.copper) < 2:
        return []
    i = st.copper.index(layer)
    if i == 0:
        return [st.copper[1]]
    if i == len(st.copper) - 1:
        return [st.copper[-2]]
    out = []
    for step in (-1, 1):
        layers = st.copper[i + 1:] if step == 1 else st.copper[:i][::-1]
        designated = next((name for name in layers if name in st.power_layers), None)
        if designated is not None:
            out.append(designated)
        elif not st.planes:
            out.append(layers[0])
        else:
            zoned = next((name for name in layers if name in st.planes), None)
            if zoned is not None:
                out.append(zoned)
    return out or [st.copper[i - 1], st.copper[i + 1]]


def plane_cover(segs: list[Seg], net: str, layer: str, plane) -> float:
    """Share of the net's length on ``layer`` that lies over ``plane`` (sampled every 0.25 mm)."""
    from shapely import prepared
    from shapely.geometry import Point

    if plane is None or plane.is_empty:
        return 0.0
    pp = prepared.prep(plane)
    inside = total = 0
    for s in segs:
        if s.net != net or s.layer != layer:
            continue
        k = max(1, int(s.length / 0.25))
        for j in range(k):
            t = (j + 0.5) / k
            total += 1
            inside += pp.contains(Point(s.a[0] + t * (s.b[0] - s.a[0]), s.a[1] + t * (s.b[1] - s.a[1])))
    return inside / total if total else 1.0


def _arc_length(a, m, b) -> float:
    ax, ay = a
    bx, by = m
    cx, cy = b
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return math.dist(a, b)
    ux = ((ax**2 + ay**2) * (by - cy) + (bx**2 + by**2) * (cy - ay) + (cx**2 + cy**2) * (ay - by)) / d
    uy = ((ax**2 + ay**2) * (cx - bx) + (bx**2 + by**2) * (ax - cx) + (cx**2 + cy**2) * (bx - ax)) / d
    r = math.dist((ux, uy), a)
    t1, t2, t3 = (math.atan2(p[1] - uy, p[0] - ux) for p in (a, m, b))
    sweep = (t3 - t1) % (2 * math.pi)
    if not ((t2 - t1) % (2 * math.pi) <= sweep):
        sweep = 2 * math.pi - sweep
    return r * sweep


def load_stack(root) -> Stack:
    st = Stack()
    st.power_layers = {
        str(layer[1]) for layer in sx.children(sx.child(root, "layers") or [])
        if len(layer) >= 3 and layer[2] == "power" and str(layer[1]).endswith(".Cu")
    }
    setup = sx.child(root, "setup")
    stack = sx.child(setup, "stackup") if setup is not None else None
    if stack is None:
        return st
    pending: list[tuple[float, float]] = []
    for layer in sx.children(stack, "layer"):
        name = str(layer[1])
        typ = str(sx.value(sx.child(layer, "type"), 1, ""))
        th = sx.num(sx.child(layer, "thickness"), 1, 0.0)
        if typ == "copper":
            if st.copper:
                h = sum(p[0] for p in pending)
                er = (sum(p[0] * p[1] for p in pending) / h) if h else 4.1
                st.gaps.append((h, er))
            st.copper.append(name)
            st.cu_t[name] = th or 0.035
            pending = []
        elif typ in ("prepreg", "core"):
            pending.append((th, sx.num(sx.child(layer, "epsilon_r"), 1, 4.1)))
    try:
        st.planes = load_planes(root, st.copper)
    except Exception:  # noqa: BLE001 - impedance still works without zones (every neighbour counts as a plane)
        st.planes = {}
    return st


def _span(st: Stack, a: str, b: str) -> tuple[float, float]:
    """Dielectric thickness and its weighted epsilon_r between copper layers ``a`` and ``b`` (inner copper on the way
    counts as thickness)."""
    i, j = sorted((st.copper.index(a), st.copper.index(b)))
    h = er_h = 0.0
    for k in range(i, j):
        g, e = st.gaps[k]
        h += g
        er_h += g * e
        if k + 1 < j:
            h += st.cu_t.get(st.copper[k + 1], 0.0152)
    return h, (er_h / h if h else 4.1)


def _geometry(st: Stack, layer: str) -> tuple | None:
    """("microstrip", h, t, er) over the nearest plane, or ("stripline", h1, h2, t, er) between the nearest plane on
    each side.

    v183: measured to the real planes (``reference_layers``). Before, an inner layer was a stripline between its two
    copper neighbours, so tau-zero's In2 counted the signal layer In3 (0.17 mm away) as its plane: 76-78 ohm reported
    for a 0.09 mm track that is really ~100 ohm (0.55 mm core to In1, 1.29 mm to In4). Calibrated against a 2-D field
    solve of 12 JLCPCB six-layer stackups: within 3 ohm on most, 6 ohm worst (trace-review/STACKUP.md, 7 Dec)."""
    if layer not in st.copper or not st.gaps or len(st.gaps) != len(st.copper) - 1:
        return None
    t = st.cu_t.get(layer, 0.035)
    refs = [r for r in reference_layers(st, layer) if r in st.copper and r != layer]
    if not refs:
        return None
    i = st.copper.index(layer)
    above = [r for r in refs if st.copper.index(r) < i]
    below = [r for r in refs if st.copper.index(r) > i]
    if above and below:
        h1, e1 = _span(st, layer, above[0])
        h2, e2 = _span(st, layer, below[0])
        if i in (0, len(st.copper) - 1):
            return "microstrip", min(h1, h2), t, e1 if h1 <= h2 else e2
        return "stripline", h1, h2, t, (h1 * e1 + h2 * e2) / (h1 + h2)
    h, er = _span(st, layer, refs[0])
    return "microstrip", h, t, er


def _zsym(b: float, w: float, t: float, er: float) -> float:
    return 60 / math.sqrt(er) * math.log(4 * b / (0.67 * math.pi * (0.8 * w + t)))


def z0(st: Stack, layer: str, w: float) -> float | None:
    g = _geometry(st, layer)
    if g is None or w <= 0:
        return None
    if g[0] == "microstrip":
        _, h, t, er = g
        return 87 / math.sqrt(er + 1.41) * math.log(5.98 * h / (0.8 * w + t))
    _, h1, h2, t, er = g
    a, b = _zsym(2 * h1 + t, w, t, er), _zsym(2 * h2 + t, w, t, er)
    return 2 * a * b / (a + b)


def zdiff(st: Stack, layer: str, w: float, gap: float) -> float | None:
    g = _geometry(st, layer)
    z = z0(st, layer, w)
    if g is None or z is None:
        return None
    if g[0] == "microstrip":
        return 2 * z * (1 - 0.48 * math.exp(-0.96 * gap / g[1]))
    return 2 * z * (1 - 0.347 * math.exp(-2.9 * gap / (2 * min(g[1], g[2]) + g[3])))


def bare(net: str) -> str:
    return net.rsplit("/", 1)[-1]


def match(nets: list[str], patterns: list[str]) -> list[str]:
    out = []
    for n in nets:
        b = bare(n)
        if any(fnmatch.fnmatchcase(b, p.lstrip("/")) or fnmatch.fnmatchcase(n, p) for p in patterns):
            out.append(n)
    return sorted(set(out))


_PAIR = re.compile(r"^(?P<base>.*?)(?:_D(?P<d>[PNM])|_?(?P<pol>[PN])|(?P<sign>[+-])|_(?P<tc>[tc]))$")


def pairs(nets: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """P/N pairs by name (X_P/X_N, XP/XN, X+/X-, X_DP/X_DN or X_DP/X_DM, JEDEC X_t/X_c), and the nets left without a partner."""
    keyed: dict[str, dict[str, str]] = {}
    for n in nets:
        m = _PAIR.match(bare(n))
        if not m:
            keyed.setdefault(bare(n), {})["?"] = n
            continue
        pol = (m.group("pol") or {"M": "N"}.get(m.group("d"), m.group("d"))
               or {"t": "P", "c": "N"}.get(m.group("tc")) or ("P" if m.group("sign") == "+" else "N"))
        keyed.setdefault(m.group("base"), {})[pol] = n
    out, lone = [], []
    for v in keyed.values():
        if "P" in v and "N" in v:
            out.append((v["P"], v["N"]))
        else:
            lone += list(v.values())
    return sorted(out), sorted(lone)


def lengths(segs: list[Seg]) -> dict[str, float]:
    out: dict[str, float] = {}
    for s in segs:
        out[s.net] = out.get(s.net, 0.0) + s.length
    return out


def _main_layer(segs: list[Seg], net: str) -> tuple[str, float] | None:
    by: dict[tuple[str, float], float] = {}
    for s in segs:
        if s.net == net:
            by[(s.layer, round(s.width, 4))] = by.get((s.layer, round(s.width, 4)), 0.0) + s.length
    return max(by, key=by.get) if by else None


def _point_seg(p, a, b) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.dist(p, (ax + t * dx, ay + t * dy))


def pair_gap(segs: list[Seg], p: str, n: str, layer: str) -> float | None:
    """Median edge-to-edge gap between a pair's P and N tracks on one layer (from segment midpoints)."""
    ps = [s for s in segs if s.net == p and s.layer == layer]
    ns = [s for s in segs if s.net == n and s.layer == layer]
    if not ps or not ns:
        return None
    gaps = []
    for s in ps:
        mid = ((s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2)
        d = min(_point_seg(mid, o.a, o.b) for o in ns)
        w = (s.width + min(ns, key=lambda o: _point_seg(mid, o.a, o.b)).width) / 2
        if d - w < 5 * w:  # coupled section, not a far-apart breakout
            gaps.append(d - w)
    if not gaps:
        return None
    gaps.sort()
    return gaps[len(gaps) // 2]


def check_group(group, segs: list[Seg], st: Stack, all_nets: list[str], path_len: dict | None = None,
                branched: set | None = None) -> tuple[list[str], dict]:
    """``path_len``: the source-to-farthest-end length of nets that branch (v184); ``branched``: those nets, whose
    pair skew is checked branch by branch in board.ddr instead of by total copper."""
    probs: list[str] = []
    m: dict = {}
    nets = match(all_nets, group.nets)
    m["nets"] = len(nets)
    if not nets:
        return [f"{group.name}: no net matches {group.nets}"], m
    L = lengths(segs)
    branched = branched or set()
    for n, v in (path_len or {}).items():
        if L.get(n, 0.0) > 0:
            L[n] = v
    unrouted = [bare(n) for n in nets if L.get(n, 0.0) <= 0]
    if unrouted:
        probs.append(f"{group.name}: {len(unrouted)} nets have no routed track: {unrouted[:8]}")
    routed = {n: L[n] for n in nets if L.get(n, 0.0) > 0}
    if group.kind == "length_match" and len(routed) > 1:
        lo, hi = min(routed, key=routed.get), max(routed, key=routed.get)
        spread = routed[hi] - routed[lo]
        m["spread_mm"] = round(spread, 2)
        if spread > group.tolerance_mm:
            probs.append(f"{group.name}: lengths spread {spread:.2f} mm (longest {bare(hi)} {routed[hi]:.2f}, "
                         f"shortest {bare(lo)} {routed[lo]:.2f}); allowed {group.tolerance_mm} mm")
    if group.kind == "diff_pairs":
        prs, lone = pairs(nets)
        m["pairs"] = len(prs)
        if lone:
            probs.append(f"{group.name}: nets without a P/N partner: {[bare(n) for n in lone][:8]}")
        for p, n in prs:
            if p in routed and n in routed and not ({p, n} & branched):
                skew = abs(routed[p] - routed[n])
                if skew > group.tolerance_mm:
                    probs.append(f"{group.name}: {bare(p)}/{bare(n)} skew {skew:.2f} mm (allowed "
                                 f"{group.tolerance_mm} mm)")
            if group.diff_impedance_ohm and p in routed and n in routed:
                ml = _main_layer(segs, p)
                gap = pair_gap(segs, p, n, ml[0]) if ml else None
                zd = zdiff(st, ml[0], ml[1], gap) if ml and gap is not None else None
                if zd is None:
                    probs.append(f"{group.name}: {bare(p)}/{bare(n)} impedance cannot be computed (no stackup, or "
                                 "the pair is not routed side by side)")
                elif abs(zd - group.diff_impedance_ohm) > IMPEDANCE_TOL * group.diff_impedance_ohm:
                    probs.append(f"{group.name}: {bare(p)}/{bare(n)} is about {zd:.0f} ohm differential on {ml[0]} "
                                 f"(width {ml[1]} mm, gap {gap:.3f} mm); target {group.diff_impedance_ohm:g} ohm")
    if group.impedance_ohm or group.diff_impedance_ohm:
        bare_ref = []
        for n in routed:
            ml = _main_layer(segs, n)
            for ref in reference_layers(st, ml[0]) if ml else []:
                c = plane_cover(segs, n, ml[0], st.planes.get(ref))
                if c < PLANE_COVER_MIN:
                    bare_ref.append(f"{bare(n)} on {ml[0]}: {c:.0%} over a plane on {ref}")
        m["plane_misses"] = len(bare_ref)
        if bare_ref:
            probs.append(f"{group.name}: {len({b.split(' on ')[0] for b in bare_ref})} nets miss a reference plane "
                         f"({len(bare_ref)} net/plane pairs; the impedance target assumes a zone on each neighbouring "
                         f"layer under {PLANE_COVER_MIN:.0%} of the length): {bare_ref[:5]}")
    if group.impedance_ohm:
        off = []
        for n in routed:
            ml = _main_layer(segs, n)
            z = z0(st, ml[0], ml[1]) if ml else None
            if z is None:
                off.append(f"{bare(n)} (no stackup)")
            elif abs(z - group.impedance_ohm) > IMPEDANCE_TOL * group.impedance_ohm:
                off.append(f"{bare(n)} {z:.0f} ohm on {ml[0]} at {ml[1]} mm")
        if off:
            probs.append(f"{group.name}: {len(off)} nets miss {group.impedance_ohm:g} ohm: {off[:5]}")
    return probs, m
