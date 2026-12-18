"""board.via_structure: every via is one the declared build can make (v184).

tau-zero (16 Dec 2026): the router was free to pick any blind/buried span where a through via did not fit. The board
came back with eight drill spans (through; F.Cu to In1, In2 and In3; In6, In7 and In8 to B.Cu; buried In3-In6),
three of them controlled-depth mechanical blind holes through two or three dielectrics. Every gate passed; the first
human reviewer's first point was "minimise the number of via types, keep the stack-up simple".

The rule: the spec names the build (``fab.hdi``: none, 1+N+1, 2+N+2, 3+N+3; ``fab.buried_core``), and every via
must be one of its spans:

* through, F.Cu to B.Cu, with the fab's aspect ratio (thickness : drill);
* laser microvia: between two adjacent copper layers inside the outer N on its side, drill and capture pad within the
  fab's laser limits, dielectric no thicker than the laser can drill (aspect <= 1:1);
* skip / stacked microvia inside the outer N (JLCPCB builds L1-L3 as stacked microvias): each dielectric it crosses
  must be laser-drillable;
* buried core via (buried_core only): from layer N+1 to layer L-N, mechanically drilled.

Anything else (a mechanical blind hole, an arbitrary buried span) is an error: it is another lamination and drill
cycle, the cost and yield risk the reviewer meant. The metric ``via_types`` counts distinct (span, drill, pad).
"""

from __future__ import annotations

from collections import Counter, defaultdict

from .. import hispeed
from .. import sexpr as sx
from . import Context, GateResult, Skip, gate
from .electrical import per_board


def _vias(root) -> list[dict]:
    names = hispeed._net_names(root)
    out = []
    for v in sx.children(root, "via"):
        lay = sx.child(v, "layers")
        layers = [str(x) for x in lay[1:]] if lay is not None else ["F.Cu", "B.Cu"]
        at = sx.child(v, "at")
        kind = "micro" if "micro" in [str(x) for x in v[1:3]] else ("blind" if "blind" in [str(x) for x in v[1:3]]
                                                                     else "through")
        out.append(dict(top=layers[0], bot=layers[-1], drill=round(sx.num(sx.child(v, "drill"), 1, 0.0), 3),
                        pad=round(sx.num(sx.child(v, "size"), 1, 0.0), 3), kind=kind,
                        at=(round(sx.num(at, 1, 0.0), 3), round(sx.num(at, 2, 0.0), 3)),
                        net=hispeed._seg_net(v, names)))
    return out


def allowed_spans(copper: list[str], hdi: str, buried_core: bool) -> dict[tuple[str, str], str]:
    """(top, bottom) -> what builds it, for the declared build."""
    n = len(copper)
    spans = {(copper[0], copper[-1]): "through"}
    order = 0 if hdi == "none" else int(hdi.split("+")[0])
    order = min(order, max(0, (n - 2) // 2))
    for side in (copper, list(reversed(copper))):
        for i in range(order):
            for j in range(i + 1, order + 1):
                a, b = side[i], side[j]
                key = tuple(sorted((a, b), key=copper.index))
                spans[key] = "laser" if j == i + 1 else "stacked laser"
    if buried_core and order and n - 2 * order >= 2:
        spans[(copper[order], copper[n - 1 - order])] = "buried core"
    return spans


@gate("board.via_structure", "electrical",
      "Every via is a span the declared build makes (fab.hdi): no stray blind/buried spans, laser and drill limits")
def via_structure_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _check(ctx, r, proj))


def _check(ctx: Context, res, proj) -> None:
    if not proj.pcb.exists():
        raise Skip("no PCB")
    root = sx.parse(proj.pcb.read_text())
    st = hispeed.load_stack(root)
    if len(st.copper) < 2:
        raise Skip("no copper stackup in the board file")
    vias = _vias(root)
    if not vias:
        raise Skip("no vias")
    spec = ctx.spec()
    check_vias(res, st, vias, getattr(spec.fab, "hdi", "none"), bool(getattr(spec.fab, "buried_core", False)),
               ctx.fab())


def check_vias(res, st, vias: list[dict], hdi: str, core: bool, fab: dict) -> None:
    hdi_caps = fab.get("hdi", {}) or {}
    pcb_caps = fab.get("pcb", {}) or {}
    if hdi != "none" and hdi_caps and int(hdi.split("+")[0]) > hdi_caps.get("max_order", 0):
        res.error(f"fab.hdi is {hdi}; {fab.get('id')} builds at most {hdi_caps.get('max_order')} orders")
    spans = allowed_spans(st.copper, hdi, core)
    thick = sum(g for g, _ in st.gaps) + sum(st.cu_t.values())
    by_span: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for v in vias:
        by_span[(v["top"], v["bot"])].append(v)
    types = Counter((v["top"], v["bot"], v["drill"], v["pad"]) for v in vias)
    res.metrics.update(vias=len(vias), via_spans=len(by_span), via_types=len(types), hdi=hdi,
                       spans={f"{a}-{b}": len(vs) for (a, b), vs in sorted(by_span.items(),
                                                                          key=lambda kv: -len(kv[1]))})
    lmin, lmax = (hdi_caps.get("laser_drill_mm") or [0.075, 0.125])
    pad_over = hdi_caps.get("laser_pad_over_drill_mm", 0.15)
    diel_max = hdi_caps.get("laser_max_dielectric_mm", 0.127)
    aspect = pcb_caps.get("max_via_aspect_ratio", 16)
    for (a, b), vs in sorted(by_span.items(), key=lambda kv: -len(kv[1])):
        what = spans.get((a, b))
        ex = vs[0]
        where = f"{ex['net']} at ({ex['at'][0]}, {ex['at'][1]})"
        if what is None:
            i, j = st.copper.index(a), st.copper.index(b)
            depth = "buried" if 0 < i and j < len(st.copper) - 1 else "blind"
            res.error(f"{len(vs)} {depth} vias {a}-{b}: not a span of the declared build ({hdi}"
                      f"{', buried core' if core else ''}; allowed: {', '.join(f'{x}-{y}' for x, y in spans)}). "
                      "Each extra span is another lamination/drill cycle: cost, lead time and yield", where,
                      "re-route these nets with the declared spans (through vias, or microvias in the outer layers),"
                      " or change fab.hdi in the spec deliberately and say why")
            continue
        if what == "through":
            bad = [v for v in vs if v["drill"] and thick / v["drill"] > aspect]
            if bad:
                res.error(f"{len(bad)} through vias have aspect ratio {thick / bad[0]['drill']:.1f}:1 "
                          f"(board {thick:.2f} mm, drill {bad[0]['drill']} mm); {fab.get('id')} drills <= {aspect}:1",
                          f"{bad[0]['net']} at {bad[0]['at']}")
            continue
        if what in ("laser", "stacked laser"):
            i, j = sorted((st.copper.index(a), st.copper.index(b)))
            thick_gaps = [st.gaps[k][0] for k in range(i, j)]
            if max(thick_gaps) > diel_max + 1e-6:
                res.error(f"{len(vs)} microvias {a}-{b} cross {max(thick_gaps):.3f} mm of dielectric; a laser drills "
                          f"<= {diel_max} mm per layer pair", where,
                          "use a thinner prepreg between the outer layers in the stackup")
            drills = sorted({v["drill"] for v in vs})
            if drills[0] < lmin - 1e-6 or drills[-1] > lmax + 1e-6:
                res.error(f"microvias {a}-{b} have drills {drills}; laser vias are {lmin}-{lmax} mm", where)
            thin = [v for v in vs if v["pad"] + 1e-6 < v["drill"] + pad_over]
            if thin:
                res.error(f"{len(thin)} microvias {a}-{b} have pads under drill + {pad_over} mm "
                          f"({thin[0]['pad']} on {thin[0]['drill']})", f"{thin[0]['net']} at {thin[0]['at']}")
            shallow = [v for v in vs if v["drill"] + 1e-6 < max(thick_gaps)]
            if shallow:
                res.error(f"{len(shallow)} microvias {a}-{b}: drill {shallow[0]['drill']} mm is smaller than the "
                          f"{max(thick_gaps):.3f} mm dielectric (laser aspect ratio must be <= 1:1)", where)
            continue
        if what == "buried core":
            bmin, bmax = hdi_caps.get("buried_drill_mm") or [0.15, 0.55]
            odd = [v for v in vs if not bmin - 1e-6 <= v["drill"] <= bmax + 1e-6]
            if odd:
                res.error(f"{len(odd)} buried vias {a}-{b} have drill {odd[0]['drill']} mm; buried vias are "
                          f"{bmin}-{bmax} mm", f"{odd[0]['net']} at {odd[0]['at']}")
    sizes = Counter((v["drill"], v["pad"]) for v in vias if (v["top"], v["bot"]) == (st.copper[0], st.copper[-1]))
    if len(sizes) > 2:
        res.warn(f"{len(sizes)} through-via sizes ({', '.join(f'{d}/{p} x{n}' for (d, p), n in sizes.most_common())}):"
                 " use one signal via and at most one power via")


COURTYARD_OVERHANG_MM = 0.05  # a pad may touch its courtyard line, not cross it


def _local_courtyard_box(fp) -> tuple[float, float, float, float] | None:
    """The footprint's courtyard bounding box in its own frame (None when it has no courtyard)."""
    xs: list[float] = []
    ys: list[float] = []
    for kind in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"):
        for g in sx.children(fp, kind):
            if str(sx.value(sx.child(g, "layer"), 1, "")) not in ("F.CrtYd", "B.CrtYd"):
                continue
            if kind == "fp_circle":
                c, e = sx.child(g, "center"), sx.child(g, "end")
                r = ((sx.num(c, 1) - sx.num(e, 1)) ** 2 + (sx.num(c, 2) - sx.num(e, 2)) ** 2) ** 0.5
                xs += [sx.num(c, 1) - r, sx.num(c, 1) + r]
                ys += [sx.num(c, 2) - r, sx.num(c, 2) + r]
                continue
            for key in ("start", "mid", "end"):
                n = sx.child(g, key)
                if n is not None:
                    xs.append(sx.num(n, 1))
                    ys.append(sx.num(n, 2))
            pts = sx.child(g, "pts")
            if pts is not None:
                for p in sx.children(pts, "xy"):
                    xs.append(sx.num(p, 1))
                    ys.append(sx.num(p, 2))
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def pads_outside_courtyard(root) -> list[tuple[str, float]]:
    """(ref, worst overhang mm) for every footprint with a copper pad beyond its courtyard. Placement spacing,
    keep-outs and the courtyard DRC all trust the courtyard, so a pad outside it can end up touching a neighbour."""
    import math

    out = []
    for fp in sx.children(root, "footprint"):
        box = _local_courtyard_box(fp)
        if box is None:
            continue
        fat = sx.child(fp, "at")
        fang = sx.num(fat, 3, 0.0) if fat is not None else 0.0
        ref = next((str(sx.value(p, 2, "")) for p in sx.children(fp, "property")
                    if str(sx.value(p, 1, "")) == "Reference"), "?")
        worst = 0.0
        for pd in sx.children(fp, "pad"):
            at, size = sx.child(pd, "at"), sx.child(pd, "size")
            if at is None or size is None or str(sx.value(pd, 2, "")) == "np_thru_hole":
                continue
            # pad angles in the file include the footprint's rotation
            a = math.radians(sx.num(at, 3, 0.0) - fang)
            hw, hh = sx.num(size, 1) / 2, sx.num(size, 2) / 2
            cx, cy = sx.num(at, 1), sx.num(at, 2)
            for dx, dy in ((hw, hh), (hw, -hh), (-hw, hh), (-hw, -hh)):
                x = cx + dx * math.cos(a) + dy * math.sin(a)
                y = cy - dx * math.sin(a) + dy * math.cos(a)
                worst = max(worst, box[0] - x, x - box[2], box[1] - y, y - box[3])
        if worst > COURTYARD_OVERHANG_MM:
            out.append((ref, round(worst, 3)))
    return sorted(out, key=lambda r: -r[1])


@gate("board.courtyards", "electrical", "Every footprint's courtyard encloses all of its pads")
def courtyards_gate(ctx: Context, res: GateResult) -> None:
    """tau-zero (16 Dec 2026): the AP6256 module's castellated pads sat 0.6 mm outside its courtyard, the USB-C
    receptacles' and a SOT-23-6's too. Courtyard DRC passed while a pad was 0.2 mm from the next part's pad, and
    every placement move had to be checked pad by pad."""
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _courtyards(r, proj))


def _courtyards(res, proj) -> None:
    if not proj.pcb.exists():
        raise Skip("no PCB")
    bad = pads_outside_courtyard(sx.parse(proj.pcb.read_text()))
    res.metrics["pads_outside_courtyard"] = len(bad)
    if bad:
        # a warning for now: LCSC-converted footprints draw the courtyard round the body only (36 on tau-zero)
        res.warn(f"{len(bad)} footprints have pads outside their courtyard: "
                  + ", ".join(f"{r} by {d} mm" for r, d in bad[:12]), bad[0][0],
                  "redraw the courtyard round body and pads (+0.25 mm, IPC-7351) in the library footprint, update "
                  "it on the board, and re-check spacing to its neighbours")


@gate("board.smd_spacing", "electrical", "Review populated SMD spacing against JLCPCB recommendations")
def smd_spacing_gate(ctx: Context, res: GateResult) -> None:
    if ctx.fab().get("id") != "jlcpcb":
        raise Skip("spacing table is specific to JLCPCB")
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _spacing(r, proj))


def _spacing(res, proj, *, sizes=None, classes=None):
    from ..smd_spacing import screen

    if not proj.pcb.exists():
        raise Skip("no PCB")
    report = screen(proj.pcb, sizes=sizes, classes=classes)
    res.metrics["smd_spacing"] = report
    pairs = report["pairs"]
    if pairs:
        res.warn(f"{len(pairs)} pairs below JLCPCB recommended spacing among {report['checked']} packages",
                 ", ".join("/".join(p["refs"]) for p in pairs[:10]),
                 "Check body and land envelopes. Move components or obtain assembly review before release.")
    if report["unclassified"]:
        res.warn(f"Spacing unverified for {len(report['unclassified'])} unclassified SMD footprints",
                 ", ".join(report["unclassified"][:10]))
