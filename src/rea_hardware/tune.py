"""Length tuning: add serpentines to the short nets of DDR byte lanes and to the short leg of P/N pairs.

The RK3588 board (12 Nov) passed DRC with every DDR net routed, but its byte lanes spread 11-16 mm against 1.5 mm and
its DQS pairs were up to 60 ps apart; six agent turns of hand-drawn serpentines did not move the 136 findings. This
module does the mechanical part and leaves the judgement to the agent:

1. **Targets** come from the same code the gates use (``gates.ddr``: roles, byte lanes, the DQS/CK references, delay
   in ps from the stackup; ``hispeed`` for the other declared pairs and length groups), so "tuned" means what the
   gate means. In each lane the DQS pair is the reference; when a DQ is already longer than it, the whole lane is
   raised to that DQ instead (a track cannot be shortened by adding copper).
2. **Placement:** for each net, one-sided serpentine bumps on its own straight segments (longest first), outside
   BGA fields, inside the board, clear of other nets' copper by the board clearance plus a margin, with bump pitch
   of at least 4 track widths (3 W between parallel runs). A bump adds exactly 2 x amplitude, so the added length
   is exact. Nets that do not fit are reported, not forced.
3. **Verification:** KiCad DRC runs on the result; a net whose serpentine shows up in a new DRC violation is put
   back as it was, and the targets are measured again. ``tune_board`` returns per-net numbers (JSON).

``rea-hw tune <board>.kicad_pcb`` edits the board in place (``--dry-run`` only reports). A copy of the board before
tuning is kept next to the report.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import tempfile
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from shapely.geometry import LineString, MultiPoint, Point, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from . import hispeed
from . import sexpr as sx
from .gates import ddr

MARGIN = 0.05  # mm of clearance on top of the board rule, so KiCad's DRC agrees with this check
BGA_KEEPOUT = 0.8  # mm round an area-array footprint's balls where no serpentine goes
END_GAP = 0.3  # mm left straight at each end of a tuned segment
AMPLITUDES = (2.0, 1.6, 1.3, 1.0, 0.8, 0.6, 0.45, 0.3, 0.2)  # mm, tried largest first
MIN_ADD = 0.05  # mm: below this a net is left alone


@dataclass
class Need:
    net: str
    add_mm: float
    why: str
    layer: str = ""


@dataclass
class Placed:
    net: str
    uuid: str
    layer: str
    width: float
    points: list
    added_mm: float


@dataclass
class NetResult:
    net: str
    why: str
    need_mm: float
    added_mm: float = 0.0
    status: str = "pending"  # tuned | partial | no_room | rolled_back | skipped
    note: str = ""


# ------------------------------------------------------------------------------------------------ targets


def _rules_and_nets(b: ddr.BoardDDR, groups):
    dn, _ = ddr.ddr_nets(b, groups)
    if not dn or not b.st.gaps:
        return dn, None
    _, key = ddr.rules_key(b)
    return dn, ddr.RULES[key]


def plan(pcb: str | Path, groups) -> tuple[list[Need], dict]:
    """What each net needs added (mm) to meet its matching rule. Second value: summary numbers per lane/pair."""
    b = ddr.load(pcb)
    needs: dict[str, Need] = {}
    summary: dict = {"lanes": {}, "pairs": {}, "groups": {}}

    def want(net: str, add: float, why: str, layer: str = "") -> None:
        if add > MIN_ADD and (net not in needs or needs[net].add_mm < add):
            needs[net] = Need(net, round(add, 3), why, layer)

    dn, R = _rules_and_nets(b, groups)
    ddr_handled: set[str] = set(dn)
    if dn and R:
        meas = {n: ddr.measure(b, n) for n in dn}
        unit_ps = R["unit"] == "ps"

        def val(n):
            m = meas.get(n)
            return None if m is None else (m.ps if unit_ps else m.mm)

        def to_mm(n, v):
            m = meas[n]
            return v / m.ps_mm if unit_ps and m.ps_mm else v

        def pair(kind):
            return ddr._pairs_of(dn, meas, kind)

        def raise_group(ref_pair: dict, members: list[str], tol: float, label: str, key) -> None:
            if "P" not in ref_pair or "N" not in ref_pair:
                return
            vp, vn = val(ref_pair["P"]), val(ref_pair["N"])
            vs = [v for v in (val(n) for n in members) if v is not None and not math.isnan(v)]
            if vp is None or vn is None or math.isnan(vp) or math.isnan(vn):
                return
            # the reference (pair) ends at T; members are brought to T too (centre of the window)
            target = max(vp, vn, (max(vs) - tol / 2) if vs else 0.0)
            want(ref_pair["P"], to_mm(ref_pair["P"], target - vp), f"{label} P to {target:.1f}")
            want(ref_pair["N"], to_mm(ref_pair["N"], target - vn), f"{label} N to {target:.1f}")
            for n in members:
                v = val(n)
                if v is not None and not math.isnan(v) and v < target - tol / 4:
                    want(n, to_mm(n, target - v), f"{label} member to {target:.1f}")
            summary["lanes"][label] = {"target": round(target, 2), "unit": R["unit"], "ref_p": round(vp, 2),
                                       "ref_n": round(vn, 2), "members": len(members),
                                       "spread_before": round(max(vs) - min(vs), 2) if vs else 0.0}

        dqs = pair("dqs")
        for lane in sorted({(d.chan, d.byte) for d in dn.values() if d.role in ("dq", "dm")}, key=ddr._lane_key):
            members = [n for n, d in dn.items() if (d.chan, d.byte) == lane and d.role in ("dq", "dm")]
            if lane in dqs:
                raise_group(dqs[lane], members, R["dq_dqs"], f"DQS {ddr._lane(*lane)}", lane)
        ck = pair("ck")
        for (chan, _b), pn in sorted(ck.items(), key=lambda kv: ddr._lane_key(kv[0])):
            members = [n for n, d in dn.items() if d.role in ("ca", "cs", "cke") and d.chan == chan]
            raise_group(pn, members, R["ca_ck"], f"CK {ddr._lane(chan, None)}", chan)

    # the other declared high-speed groups (USB, HDMI, MIPI, RGMII...): lengths in mm
    segs = b.segs
    L = hispeed.lengths(segs)
    for g in groups:
        nets = [n for n in hispeed.match(b.nets, g.nets) if n not in ddr_handled and L.get(n, 0) > 0]
        if not nets:
            continue
        if g.kind == "diff_pairs":
            prs, _ = hispeed.pairs(nets)
            for p, n in prs:
                d = L[p] - L[n]
                if abs(d) > g.tolerance_mm * 0.5:
                    short = n if d > 0 else p
                    want(short, abs(d), f"{g.name} P/N skew")
                    summary["pairs"][f"{hispeed.bare(p)}/{hispeed.bare(n)}"] = round(d, 3)
        elif g.kind == "length_match" and len(nets) > 1:
            top = max(L[n] for n in nets)
            for n in nets:
                if L[n] < top - g.tolerance_mm / 2:
                    want(n, top - L[n] - g.tolerance_mm / 4, f"{g.name} length match")
            summary["groups"][g.name] = round(top - min(L[n] for n in nets), 3)
    return sorted(needs.values(), key=lambda x: -x.add_mm), summary


# ------------------------------------------------------------------------------------------------ geometry


@dataclass
class Board:
    text: str
    segs: list = field(default_factory=list)  # dicts: uuid, net, layer, width, a, b
    vias: list = field(default_factory=list)  # (net, x, y, r)
    pads: list = field(default_factory=list)  # (net, x, y, r, layers)
    keepouts: list = field(default_factory=list)  # shapely polygons (BGA fields)
    outline: object = None
    clearance: float = 0.1
    copper: list = field(default_factory=list)


def _seg_dicts(root, names) -> list[dict]:
    out = []
    for s in sx.children(root, "segment"):
        a, b_ = sx.child(s, "start"), sx.child(s, "end")
        u = sx.child(s, "uuid")
        out.append({"uuid": str(u[1]) if u is not None else "", "net": hispeed._seg_net(s, names),
                    "layer": str(sx.value(sx.child(s, "layer"), 1, "")), "width": sx.num(sx.child(s, "width"), 1, 0.1),
                    "a": (sx.num(a, 1), sx.num(a, 2)), "b": (sx.num(b_, 1), sx.num(b_, 2))})
    return out


def load_board(pcb: Path, clearance: float) -> Board:
    text = Path(pcb).read_text()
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
            r = max(sx.num(size, 1, 0.3), sx.num(size, 2, 0.3)) / 2
            bd.pads.append((hispeed._seg_net(pad, names), xy[0], xy[1], r, lys))
            pts.append(xy)
        if len(pts) >= 36:
            xs_, ys_ = Counter(round(p[0], 2) for p in pts), Counter(round(p[1], 2) for p in pts)
            if len(xs_) >= 6 and len(ys_) >= 6 and len(pts) >= 0.35 * len(xs_) * len(ys_):
                bd.keepouts.append(MultiPoint(pts).convex_hull.buffer(BGA_KEEPOUT))
    return bd


def _obstacles(bd: Board, layer: str, skip_net: str, extra: list) -> tuple[STRtree | None, list]:
    geoms = []
    for s in bd.segs:
        if s["layer"] == layer and s["net"] != skip_net:
            geoms.append(LineString([s["a"], s["b"]]).buffer(s["width"] / 2))
    for net, x, y, r in bd.vias:
        if net != skip_net:
            geoms.append(Point(x, y).buffer(r))
    for net, x, y, r, lys in bd.pads:
        if layer in lys and net != skip_net:
            geoms.append(Point(x, y).buffer(r))
    for p in extra:
        if p.layer == layer and p.net != skip_net:
            geoms.append(LineString(p.points).buffer(p.width / 2))
    return (STRtree(geoms) if geoms else None), geoms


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


def place(bd: Board, need: Need, placed: list[Placed]) -> tuple[list[Placed], float]:
    """Serpentines for one net, on its own segments, longest first. Returns (placements, mm added)."""
    left = need.add_mm
    out: list[Placed] = []
    own = sorted((s for s in bd.segs if s["net"] == need.net), key=lambda s: -math.dist(s["a"], s["b"]))
    trees: dict[str, tuple] = {}
    keep = unary_union(bd.keepouts) if bd.keepouts else None
    runs = []
    for s in own:
        a, b = s["a"], s["b"]
        if keep is not None:
            # only the part of a segment outside the BGA fields can carry bumps (a segment leaving a BGA often
            # has its first half inside the ball field)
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
    for s, ra, rb in runs:
        if left <= MIN_ADD:
            break
        w = s["width"]
        L = math.dist(ra, rb)
        pitch = max(4 * w, w + 2 * (bd.clearance + MARGIN))
        room = L - 2 * END_GAP
        if room < 2 * pitch:
            continue
        if s["layer"] not in trees:
            trees[s["layer"]] = _obstacles(bd, s["layer"], need.net, placed + out)
        tree, geoms = trees[s["layer"]]
        best = None
        for amp in AMPLITUDES:
            n_fit = int((room + pitch) // (2 * pitch))
            n = min(n_fit, max(1, math.ceil(left / (2 * amp))))
            if n < 1:
                continue
            a_exact = min(amp, left / (2 * n))
            if a_exact < 2 * w:
                a_exact = min(amp, 2 * w)
            for side in (1, -1):
                core = serpentine(ra, rb, n, a_exact, pitch, side)
                pts = ([s["a"]] if ra != s["a"] else []) + core + ([s["b"]] if rb != s["b"] else [])
                # only the new copper is checked: the straight parts are where the track already was
                new = LineString(core).difference(LineString([ra, rb]).buffer(w / 4))
                if new.is_empty:
                    continue
                body = new.buffer(w / 2 + bd.clearance + MARGIN)
                if bd.outline is not None and not bd.outline.contains(new):
                    continue
                if keep is not None and keep.intersects(new.buffer(w / 2)):
                    continue
                if tree is not None and any(geoms[i].intersects(body) for i in tree.query(body)):
                    continue
                best = (pts, 2 * n * a_exact)
                break
            if best:
                break
        if best is None:
            continue
        pts, added = best
        p = Placed(need.net, s["uuid"], s["layer"], w, pts, round(added, 4))
        out.append(p)
        trees.pop(s["layer"], None)  # the next segment on this layer must see this serpentine
        left -= added
    return out, need.add_mm - max(left, 0.0)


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


def _segments_sexpr(p: Placed, indent: str) -> str:
    out = []
    for a, b in zip(p.points, p.points[1:], strict=False):
        if math.dist(a, b) < 1e-6:
            continue
        out.append(f'(segment\n{indent}\t(start {a[0]:g} {a[1]:g})\n{indent}\t(end {b[0]:g} {b[1]:g})\n'
                   f'{indent}\t(width {p.width:g})\n{indent}\t(layer "{p.layer}")\n{indent}\t(net "{p.net}")\n'
                   f'{indent}\t(uuid "{uuid.uuid4()}")\n{indent})')
    return f"\n{indent}".join(out)


def apply(text: str, placed: list[Placed]) -> str:
    for p in placed:
        span = _segment_block(text, p.uuid)
        if span is None:
            continue
        line_start = text.rfind("\n", 0, span[0]) + 1
        indent = text[line_start:span[0]]
        text = text[:span[0]] + _segments_sexpr(p, indent) + text[span[1]:]
    return text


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


def tune_board(pcb: str | Path, pro: str | Path, groups, dry_run: bool = False, nets: list[str] | None = None,
               report_dir: str | Path | None = None, verify: bool = True) -> dict:
    """Tune ``pcb`` (in place unless ``dry_run``). Returns a JSON-able report."""
    pcb, pro = Path(pcb).resolve(), Path(pro).resolve()
    proj = json.loads(pro.read_text()) if pro.exists() else {}
    from .netclasses import Rules

    clearance = max(Rules.of(proj).min_clearance, 0.09)
    for c in (proj.get("net_settings", {}) or {}).get("classes", []):
        if c.get("name") == "Default" and c.get("clearance"):
            clearance = max(clearance, float(c["clearance"]))
    needs, before = plan(pcb, groups)
    if nets:
        needs = [n for n in needs if any(_bare_eq(n.net, x) or re.fullmatch(x.replace("*", ".*"), hispeed.bare(n.net))
                                         for x in nets)]
    bd = load_board(pcb, clearance)
    results = {n.net: NetResult(n.net, n.why, n.add_mm) for n in needs}
    placed: list[Placed] = []
    for n in needs:
        got, added = place(bd, n, placed)
        placed += got
        r = results[n.net]
        r.added_mm = round(added, 3)
        r.status = "tuned" if added >= n.add_mm - MIN_ADD else ("partial" if got else "no_room")
        if r.status != "tuned":
            r.note = ("no straight run long enough outside the BGA fields with room beside it"
                      if not got else f"{n.add_mm - added:.2f} mm still missing: no more room on this net")
    report = {"board": str(pcb), "dry_run": dry_run, "clearance_mm": clearance, "before": before,
              "nets": [], "drc": {}, "after": None}
    if not dry_run and placed:
        with tempfile.TemporaryDirectory(prefix="rea-tune-") as td:
            cp_pcb, cp_pro = Path(td) / pcb.name, Path(td) / pro.name
            cp_pcb.write_text(bd.text)
            if pro.exists():
                shutil.copy2(pro, cp_pro)
            new_text = apply(bd.text, placed)
            if verify:
                e0, k0 = _drc_nets(cp_pcb, cp_pro, Path(td) / "drc0.json")
                e1 = e0
                for _round in range(4):
                    cp_pcb.write_text(new_text)
                    e1, k1 = _drc_nets(cp_pcb, cp_pro, Path(td) / f"drc{_round + 1}.json")
                    worse = {net for (t, net), c in k1.items() if c > k0.get((t, net), 0)}
                    bad = {p.net for p in placed if any(_bare_eq(p.net, w) for w in worse)}
                    if not bad:
                        break
                    for net in bad:
                        results[net].status, results[net].added_mm = "rolled_back", 0.0
                        results[net].note = "its serpentine showed up in a new DRC violation; put back as it was"
                    placed = [p for p in placed if p.net not in bad]
                    new_text = apply(bd.text, placed)
                report["drc"] = {"errors_before": e0, "errors_after": e1 if placed else e0}
            if placed:
                backup_dir = Path(report_dir) if report_dir else pcb.parent
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(pcb, backup_dir / f"{pcb.stem}.pre-tune.kicad_pcb")
                pcb.write_text(new_text)
        _, after = plan(pcb, groups)
        report["after"] = after
    report["nets"] = [asdict(r) for r in results.values()]
    report["counts"] = dict(Counter(r.status for r in results.values()))
    return report


def summary_text(rep: dict) -> str:
    c = rep.get("counts", {})
    lines = [f"length tuning {'(dry run) ' if rep.get('dry_run') else ''}of {Path(rep['board']).name}: "
             + ", ".join(f"{k} {v}" for k, v in sorted(c.items())) or "nothing to tune"]
    if rep.get("drc"):
        lines.append(f"DRC errors {rep['drc'].get('errors_before')} -> {rep['drc'].get('errors_after')}")
    for name, lane in (rep.get("before", {}).get("lanes") or {}).items():
        after = ((rep.get("after") or {}).get("lanes") or {}).get(name, {})
        lines.append(f"{name}: spread {lane['spread_before']} {lane['unit']}"
                     + (f" -> {after.get('spread_before')}" if after else "") + f", target {lane['target']}")
    for r in rep.get("nets", []):
        if r["status"] != "tuned":
            lines.append(f"  {hispeed.bare(r['net'])}: {r['status']} (needs {r['need_mm']} mm, added "
                         f"{r['added_mm']} mm) {r['note']}")
    return "\n".join(lines)
