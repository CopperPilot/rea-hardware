"""Frame manufacturing definition (DESIGN.md S6 / S15): members, bends, fish-mouth end cuts, gusset and lug plates,
weld map, jig datums and cut list, as YAML + a markdown fab sheet for a local frame shop.

Conventions
- Coordinates are vehicle axes in mm (x forward from the rear contact patch, y left, z up, ground z = 0).
- Bend tables are YBC (feed Y = straight before the bend, between tangent points; rotation B = turn of the bend
  plane about the tube axis from the previous bend, right-handed about the feed direction; bend C = bend angle),
  centre-line radius CLR >= 2 x OD (S15).
- Fish-mouth (cope) ends: hole-saw diameter = chord OD, notch angle = angle between brace and chord axes, phase =
  rotation of the notch from the tube's reference mark (the mark is the line on the tube surface facing global +z,
  or +x for a vertical tube). Every node is concentric (axes meet at the node); the cut-length deduction is the
  distance from the node to the nearest point of the coped end (long point to long point lengths).
- Weld throats: tube-to-tube all-round fillet a = max(2.0, 1.1 t_brace) (rounded up to 0.5 mm); gusset plates
  double fillet a = max(2.0, 0.7 t_plate); lugs full penetration (single bevel, tube as backing) + 3 mm cap fillet.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import yaml

from . import frame as FR
from . import joints as JT

GRADE_TUBE = "IS 3074 ERW (CEW) equivalent to JIS G 3445 STKM 13A: fy >= 215 MPa, fu >= 370 MPa"
GRADE_PLATE = "IS 2062 E250 / JIS G 3101 SS400: fy >= 245 MPa (t <= 16), fu >= 400 MPa"
RHO = 7850e-9  # kg/mm^3
STOCK_MM = 6000.0
KERF_MM = 3.0
GRIP_MM = 150.0  # bent tubes: extra stock for the bender clamp, trimmed after bending


def _unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def _perp_basis(t):
    ref = np.array([0.0, 0.0, 1.0]) if abs(t[2]) < 0.95 else np.array([1.0, 0.0, 0.0])
    e1 = _unit(ref - (ref @ t) * t)
    e2 = np.cross(t, e1)
    return e1, e2


def cope_profile(t, r, c, R, n=72):
    """Brace end on a chord through the same node. t: unit brace axis pointing away from the chord, r: brace outer
    radius, c: unit chord axis, R: chord outer radius. Returns (phi_deg from the reference mark, s(phi) mm along the
    brace axis from the node to the cut, intersection-curve points)."""
    e1, e2 = _perp_basis(t)
    tp = t - (t @ c) * c
    a = tp @ tp
    phis = np.linspace(0, 2 * np.pi, n, endpoint=False)
    s_out, pts = [], []
    for ph in phis:
        u = math.cos(ph) * e1 + math.sin(ph) * e2
        up = u - (u @ c) * c
        b = 2 * r * (tp @ up)
        cc = r * r * (up @ up) - R * R
        disc = max(b * b - 4 * a * cc, 0.0)
        s = (-b + math.sqrt(disc)) / (2 * a) if a > 1e-9 else 0.0
        s_out.append(s)
        pts.append(s * t + r * u)
    return np.degrees(phis), np.array(s_out), np.array(pts)


def _notch_phase(t, c):
    """Angle (deg) from the reference mark to the chord axis projected on the brace cross-section."""
    e1, e2 = _perp_basis(t)
    cp = c - (c @ t) * t
    if np.linalg.norm(cp) < 1e-9:
        return 0.0
    return float(np.degrees(np.arctan2(cp @ e2, cp @ e1)) % 180.0)


def _round_up(x, step=0.5):
    return math.ceil(x / step - 1e-9) * step


def bend_table(vertices: list, bends: list):
    """YBC table and developed length from the member vertices (mm) and its bends (frame.expand_bends)."""
    X = [np.asarray(x, float) for _, x in vertices]
    bmap = {b["index"]: b for b in bends}
    rows, prev_n = [], None
    straight = 0.0
    cur = X[0]
    developed = 0.0
    for k in range(1, len(X)):
        if k in bmap:
            b = bmap[k]
            p0 = np.asarray(b["start_mm"])
            straight += np.linalg.norm(p0 - cur)
            d_in = _unit(X[k] - X[k - 1])
            n = np.asarray(b["plane_normal"])
            if prev_n is None:
                rot = 0.0
            else:
                # signed rotation about the feed axis from the previous plane normal to this one
                a_ = prev_n - (prev_n @ d_in) * d_in
                b_ = n - (n @ d_in) * d_in
                rot = float(np.degrees(np.arctan2(np.cross(a_, b_) @ d_in, a_ @ b_)))
            rows.append({"bend": len(rows) + 1, "Y_feed_mm": round(straight, 1), "B_rotate_deg": round(rot, 1),
                         "C_angle_deg": round(b["angle_deg"], 1), "CLR_mm": b["clr_mm"],
                         "arc_mm": round(b["clr_mm"] * math.radians(b["angle_deg"]), 1),
                         "vip_mm": [round(v, 1) for v in b["vip_mm"]]})
            developed += straight + b["clr_mm"] * math.radians(b["angle_deg"])
            straight = 0.0
            cur = np.asarray(b["end_mm"])
            prev_n = n
        else:
            straight += np.linalg.norm(X[k] - cur)
            cur = X[k]
    developed += straight
    return rows, round(straight, 1), developed


def _member_axis_at(veh, mem, node):
    m = veh.model
    for e in veh.member_elems[mem]:
        el = m.elements[e]
        if node in (el.i, el.j):
            a, b = (el.i, el.j) if el.i == node else (el.j, el.i)
            return _unit(m.nodes[b] - m.nodes[a]) , e
    return None, None


def gusset_plates(veh: FR.Vehicle):
    """Crotch gusset plates: for each gusset entry, one plate per (chord, brace) pair with 20-160 deg between the
    axes, in the plane of the two axes. Outline: crotch corner (offset lines meet), point on each tube's offset line
    at the leg length from the node, chamfered free edge."""
    m = veh.model
    joints = {j.node: j for j in JT.frame_joints(veh)}
    plates = []
    for g in veh.spec.get("gussets", []) or []:
        names = [f"{g['node']}_L", f"{g['node']}_R"] if g.get("mirror") else [g["node"]]
        legs = np.atleast_1d(g.get("leg", 70.0)).astype(float)
        t_pl = float(g.get("t", 3.0))
        for nm in names:
            nd = veh.nid.get(nm)
            if nd is None or nd not in joints:
                continue
            j = joints[nd]
            N = m.nodes[nd] * 1e3
            for br in j.braces:
                if veh.member_meta[br.member]["base"] not in g["between"]:
                    continue
                if veh.member_meta[br.chord]["base"] not in g["between"]:
                    continue
                tb, _ = _member_axis_at(veh, br.member, nd)
                # chord direction making the smaller angle with the brace (the crotch side)
                best = None
                for ce, _ in br.chord_elems:
                    el = m.elements[ce]
                    a, b = (el.i, el.j) if el.i == nd else (el.j, el.i)
                    cdir = _unit(m.nodes[b] - m.nodes[a])
                    ang = math.degrees(math.acos(np.clip(cdir @ tb, -1, 1)))
                    if best is None or ang < best[1]:
                        best = (cdir, ang)
                cdir, ang = best
                if not 20.0 <= ang <= 160.0:
                    continue
                rb = m.elements[br.elem].sec.outer_radius * 1e3
                rc = m.elements[br.chord_elems[0][0]].sec.outer_radius * 1e3
                nrm = _unit(np.cross(cdir, tb))
                # in-plane unit normals pointing into the crotch
                nc = _unit(np.cross(nrm, cdir))
                nc = nc if nc @ tb > 0 else -nc
                nb = _unit(np.cross(nrm, tb))
                nb = nb if nb @ cdir > 0 else -nb
                # corner: N + rc nc + x cdir = N + rb nb + y tb  (2 unknowns in plane)
                A = np.column_stack([cdir, -tb])
                rhs = rb * nb - rc * nc
                xy, *_ = np.linalg.lstsq(A, rhs, rcond=None)
                corner = N + rc * nc + xy[0] * cdir
                Lc, Lb = legs[0], legs[-1]
                pc = N + rc * nc + Lc * cdir
                pb = N + rb * nb + Lb * tb
                if (pc - corner) @ cdir <= 5 or (pb - corner) @ tb <= 5:
                    continue
                # chamfered free edge: cut 25 % off each leg end towards the corner, joined by a straight edge
                pc2 = pc + 0.15 * (pb - pc)
                pb2 = pb + 0.15 * (pc - pb)
                outline = [corner, pc, pc2, pb2, pb]
                # 2D coordinates in the plate plane (origin at the corner, u along the chord)
                u = cdir
                v = np.cross(nrm, u)
                pts2 = [((p - corner) @ u, (p - corner) @ v) for p in outline]
                area = 0.5 * abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts2, pts2[1:] + pts2[:1],
                                                                                     strict=True)))
                weld_len = 2 * (np.linalg.norm(pc - corner) + np.linalg.norm(pb - corner))  # both faces
                plates.append({"id": f"G-{nm}-{br.member}", "node": nm, "chord": br.chord, "brace": br.member,
                               "t_mm": t_pl, "angle_deg": round(ang, 1), "outline_mm": [p.round(2).tolist()
                                                                                      for p in outline],
                               "outline_2d_mm": [[round(x, 2), round(y, 2)] for x, y in pts2],
                               "normal": nrm.round(4).tolist(), "area_mm2": round(area, 0),
                               "mass_kg": round(area * t_pl * RHO, 3), "weld_mm": round(weld_len, 0),
                               "weld_throat_mm": max(2.0, _round_up(0.7 * t_pl)), "material": GRADE_PLATE})
    return plates


def write_dxf(path: Path, plates: list):
    """Minimal DXF R12: one closed POLYLINE per plate, laid out in a row (mm)."""
    out = ["0", "SECTION", "2", "ENTITIES"]
    xoff = 0.0
    for p in plates:
        pts = np.array(p["outline_2d_mm"])
        pts = pts - pts.min(0)
        out += ["0", "POLYLINE", "8", p["id"], "66", "1", "70", "1"]
        for x, y in pts:
            out += ["0", "VERTEX", "8", p["id"], "10", f"{x + xoff:.3f}", "20", f"{y:.3f}"]
        out += ["0", "SEQEND"]
        out += ["0", "TEXT", "8", "LABELS", "10", f"{xoff:.1f}", "20", "-8", "40", "4", "1", p["id"]]
        xoff += pts[:, 0].max() + 15
    out += ["0", "ENDSEC", "0", "EOF"]
    path.write_text("\n".join(out) + "\n")


def nest(lengths: list[tuple[str, float]], stock=STOCK_MM, kerf=KERF_MM):
    """First-fit decreasing into stock bars. Returns list of bars [(id, length), ...]."""
    bars: list[list] = []
    for pid, L in sorted(lengths, key=lambda t: -t[1]):
        for b in bars:
            used = sum(x[1] + kerf for x in b)
            if used + L <= stock:
                b.append((pid, L))
                break
        else:
            bars.append([(pid, L)])
    return bars


def build(veh: FR.Vehicle, life_welds: dict | None = None) -> dict:
    """Manufacturing definition for the welded frame of ``veh`` (bare frame or full model)."""
    m = veh.model
    joints = JT.frame_joints(veh)
    by_node = {j.node: j for j in joints}
    life_welds = life_welds or {}
    members, welds = [], []
    # ---- members
    for mem, meta in veh.member_meta.items():
        if not meta["frame"]:
            continue
        sec = m.elements[veh.member_elems[mem][0]].sec
        eids = veh.member_elems[mem]
        n0, n1 = m.elements[eids[0]].i, m.elements[eids[-1]].j
        is_plate = sec.kind == "rect_solid"
        row = {"id": mem, "base": meta["base"], "side": meta.get("side", ""), "why": meta.get("why", "")}
        if is_plate:
            b, h = sec.dims
            L = sum(np.linalg.norm(m.nodes[m.elements[e].j] - m.nodes[m.elements[e].i]) for e in eids) * 1e3
            row.update({"kind": "plate", "section": f"plate {h * 1e3:.0f} x {b * 1e3:.0f}", "grade": GRADE_PLATE,
                        "length_mm": round(L, 1),
                        "make": f"laser-cut {h * 1e3:.0f} mm plate {b * 1e3:.0f} wide x {L + 25:.0f} long (25 mm "
                                "past the hole centre), hole for the bolt at the free end, R = b/2 end",
                        "mass_kg": round(b * h * 1e6 * (L + 25) * RHO, 3)})
            members.append(row)
            continue
        if sec.kind == "circ_solid":  # round bar brace: square-cut, saddle-ground ends welded on
            d = sec.dims[0] * 1e3
            L = sum(np.linalg.norm(m.nodes[m.elements[e].j] - m.nodes[m.elements[e].i]) for e in eids) * 1e3
            row.update({"kind": "bar", "section": f"bar {d:.0f}", "grade": GRADE_PLATE.replace("plate", "bar"),
                        "length_mm": round(L, 1),
                        "make": f"bright round bar dia {d:.0f} x {L:.0f} (node to node), ends saddle-ground to the "
                                "tube OD, fillet-welded all round",
                        "mass_kg": round(math.pi * d * d / 4 * L * RHO, 3)})
            members.append(row)
            continue
        od, t = sec.dims[0] * 1e3, sec.dims[1] * 1e3
        rows_b, last_straight, developed = bend_table(meta["vertices"], meta.get("bends", []))
        ends = []
        for end_name, nd in (("A", n0), ("B", n1)):
            j = by_node.get(nd)
            info = {"end": end_name, "node_mm": (m.nodes[nd] * 1e3).round(1).tolist(), "cut": "square",
                    "deduct_mm": 0.0}
            if j is not None and j.chord != mem:
                csec = m.elements[veh.member_elems[j.chord][0]].sec
                tb, _ = _member_axis_at(veh, mem, nd)
                cdir, _ = _member_axis_at(veh, j.chord, nd)
                if csec.kind == "circ_tube" and tb is not None:
                    R = csec.dims[0] * 1e3 / 2
                    phis, s, pts = cope_profile(tb, od / 2, cdir, R)
                    theta = math.degrees(math.acos(min(1.0, abs(float(tb @ cdir)))))
                    info.update({"cut": "fish-mouth", "onto": j.chord, "holesaw_mm": round(2 * R, 1),
                                 "notch_angle_deg": round(theta, 1), "phase_deg": round(_notch_phase(tb, cdir), 1),
                                 "deduct_mm": round(float(s.min()), 1), "long_short_mm": round(float(s.max() - s.min()), 1),
                                 "template_s_mm_every_15deg": [round(float(v), 1) for v in s[::6]],
                                 "joint": j.jid})
                else:
                    info.update({"cut": "square, onto plate", "onto": j.chord, "joint": j.jid})
            elif j is not None:
                info.update({"cut": "square (through member at this node)", "joint": j.jid})
            ends.append(info)
        cut = developed - ends[0]["deduct_mm"] - ends[1]["deduct_mm"]
        stock_len = cut + (GRIP_MM if rows_b else 0.0)
        # brace attachment marks along this tube (nodes on its path where others attach)
        marks = []
        pos = 0.0
        prev = m.nodes[n0]
        node_seq = [n0] + [m.elements[e].j for e in eids]
        for nd in node_seq[1:]:
            pos += np.linalg.norm(m.nodes[nd] - prev) * 1e3
            prev = m.nodes[nd]
            if nd in by_node and nd not in (n0, n1):
                marks.append({"joint": by_node[nd].jid, "at_mm_from_A": round(pos - ends[0]["deduct_mm"], 1)})
        row.update({"kind": "tube", "section": f"CHS {od:.1f} x {t:.1f}", "od_mm": od, "t_mm": t,
                    "grade": GRADE_TUBE, "developed_mm": round(developed, 1), "cut_length_mm": round(cut, 1),
                    "stock_length_mm": round(stock_len, 1), "bends": rows_b, "last_straight_mm": last_straight,
                    "ends": ends, "marks": marks, "mass_kg": round(math.pi * (od - t) * t * cut * RHO, 3),
                    "vent_holes": "2 x dia 6 (one near each end, on the neutral axis, >= 1 OD from any weld toe) "
                                  "for e-coat drain / vent"})
        members.append(row)
    # ---- weld map
    for j in joints:
        for br in j.braces:
            if br.kind == "free":
                continue
            bsec = m.elements[br.elem].sec
            csec = m.elements[br.chord_elems[0][0]].sec
            lf = life_welds.get(br.weld_id, {})
            if br.kind in ("tube", "mitre", "gusset"):
                tb, _ = _member_axis_at(veh, br.member, br.joint)
                cdir, _ = _member_axis_at(veh, br.chord, br.joint)
                _, _, pts = cope_profile(tb, bsec.dims[0] * 1e3 / 2, cdir, csec.dims[0] * 1e3 / 2)
                length = float(np.sum(np.linalg.norm(np.diff(np.vstack([pts, pts[:1]]), axis=0), axis=1)))
                typ = "fillet all round (fish-mouth brace onto chord)"
                throat = max(2.0, _round_up(1.1 * bsec.dims[1] * 1e3))
                if br.kind == "gusset":
                    typ += " + crotch gusset plates (see plates)"
            elif bsec.kind == "circ_solid":
                d = bsec.dims[0]
                length = math.pi * d * 1e3
                typ = "fillet all round: round-bar brace end saddle-ground onto the tube"
                throat = max(4.0, _round_up(0.35 * d * 1e3))
            else:
                b, h = bsec.dims
                length = 2 * (b + h) * 1e3
                typ = "full penetration, single bevel (tube as backing) + cap fillet a3: lug plate onto tube"
                throat = h * 1e3
            welds.append({"weld": br.weld_id, "joint": j.jid, "node_mm": j.xyz_mm, "brace": br.member,
                          "chord": br.chord, "type": typ, "throat_mm": throat, "length_mm": round(length, 0),
                          "angle_deg": round(br.theta_deg, 1), "assessment": br.kind,
                          "FAT": br.fat, "fat_method": {"tube": "hot-spot (Efthymiou SCFs)", "mitre": "hot-spot",
                                                        "gusset": "nominal at gusset toe", "plate": "nominal"}
                          .get(br.kind, ""),
                          "scf_chord_saddle_ax": round(br.scf["chord"]["ax_saddle"], 2) if br.scf else None,
                          "life_km_nominal": lf.get("life_nominal_km"), "life_km_worst": lf.get("life_worst_km"),
                          "worst_corner": lf.get("worst_combo")})
    plates = gusset_plates(veh)
    # ---- cut list
    by_size: dict[str, list] = {}
    for r in members:
        if r["kind"] == "tube":
            by_size.setdefault(r["section"], []).append((r["id"], r["stock_length_mm"]))
    cutlist = []
    for size, lst in sorted(by_size.items()):
        bars = nest(lst)
        cutlist.append({"section": size, "grade": GRADE_TUBE, "pieces": len(lst),
                        "total_mm": round(sum(x[1] for x in lst), 0), "stock_bars_6m": len(bars),
                        "bars": [[{"id": i, "mm": round(L, 1)} for i, L in b] for b in bars]})
    jig = jig_definition(veh)
    tube_mass = sum(r["mass_kg"] for r in members if r["kind"] == "tube")
    plate_mass = sum(r["mass_kg"] for r in members if r["kind"] in ("plate", "bar")) + sum(p["mass_kg"] for p in plates)
    weld_mass = sum(w["length_mm"] * 0.5 * w["throat_mm"] ** 2 * 2 * RHO for w in welds)  # ~ 2 x a^2 / 2 per mm
    return {"members": members, "welds": welds, "plates": plates, "cut_list": cutlist, "jig": jig,
            "mass": {"tubes_kg": round(tube_mass, 2), "plates_kg": round(plate_mass, 2),
                     "weld_metal_kg": round(weld_mass, 2), "total_kg": round(tube_mass + plate_mass + weld_mass, 2)},
            "materials": {"tube": GRADE_TUBE, "plate": GRADE_PLATE,
                          "finish": "e-coat (cathodic epoxy) + polyester powder coat 60-80 um, satin black; mask "
                                    "head-tube bearing seats, pivot-lug bores and weld nuts",
                          "welding": "MIG (GMAW), ER70S-6 wire 0.8 mm, Ar/CO2 82/18; tubes <= 2.3 mm: short-arc; "
                                     "lugs: spray / pulsed"}}


def jig_definition(veh: FR.Vehicle) -> dict:
    p = {k: (v * 1e3).round(1).tolist() for k, v in veh.points.items()}
    g = veh.spec["geometry"]
    ax = veh.derived["axis"]
    fs = veh.spec.get("fab") or {}
    datums = {
        "A": "jig table top = ground plane z = 0 (frame built upright, vehicle axes)",
        "B": "jig centre rail = vehicle centre plane y = 0",
        "C": f"swingarm-pivot axis: through {p['pivot_L']} and {p['pivot_R']} (pin through both pivot lugs)",
        "D": f"steering axis: rake {g['rake_deg']} deg, through ground point {veh.derived['steer_axis_ground_mm']}"
             f" direction {np.round(ax, 4).tolist()}; head tube from s = {g['head_tube_s'][0]} to "
             f"{g['head_tube_s'][1]} mm along it",
    }
    if fs.get("jig_fixtures"):  # frame-specific fixtures (rev 6+): named points in the frame YAML's `fab` block
        fix = [{"name": f["name"], "type": f["type"], "locates": f["locates"],
                "at_mm": [p[k] for k in f["points"]], "tol_mm": f["tol_mm"]} for f in fs["jig_fixtures"]]
        pm = veh.spec["masses"]["pack"].get("mounts", [])
        if pm:
            fix.append({"name": "pack-mount pins", "type": f"{len(pm)} x M8 locating pins in the pack-bracket weld nuts",
                        "locates": "pack brackets on the floor rails", "at_mm": pm, "tol_mm": 0.5})
        return {"datums": datums, "fixtures": fix, "sequence": list(fs.get("sequence", [])),
                "inspection": "100 % visual (ISO 5817 level C), MT on the head-tube, down-tube base, pivot and "
                              "mount-box nodes; head-tube bore, pivot-bore and shock-pin alignment after welding"}
    return {
        "datums": {
            "A": "jig table top = ground plane z = 0 (frame built upright, vehicle axes)",
            "B": "jig centre rail = vehicle centre plane y = 0",
            "C": f"swingarm-pivot axis: through {p['pivot_L']} and {p['pivot_R']} (pin through both pivot lugs)",
            "D": f"steering axis: rake {g['rake_deg']} deg, through ground point {veh.derived['steer_axis_ground_mm']}"
                 f" direction {np.round(ax, 4).tolist()}; head tube from s = {g['head_tube_s'][0]} to "
                 f"{g['head_tube_s'][1]} mm along it",
        },
        "fixtures": [
            {"name": "head-tube cones", "type": "2 x 60 deg cones on a rake-adjustable post, clamp the head-tube "
             "faces", "locates": "head_tube", "at_mm": [p["ht_bot"], p["ht_top"]], "tol_mm": 0.3},
            {"name": "pivot pin", "type": "ground pin dia = pivot bolt (M12: dia 12 h7) through both lug bores",
             "locates": "pivot_lug_L/R, pv nodes", "at_mm": [p["pivot_L"], p["pivot_R"]], "tol_mm": 0.2},
            {"name": "shock-top pin", "type": "pin dia 10 h7 through the shock lug", "locates": "shock_lug",
             "at_mm": [p["shock_top_R"]], "tol_mm": 0.3},
            {"name": "floor V-blocks", "type": "V-blocks + toggle clamps under the lower and upper chords",
             "locates": "lower/upper chords",
             "at_mm": [p[k] for k in ("fl_L", "fl_R", "l2_L", "l2_R", "fu_L", "fu_R", "u3_L", "u3_R")],
             "tol_mm": 0.5},
            {"name": "pack-mount pins", "type": "4 x M8 locating pins in the pack-cross weld nuts",
             "locates": "pack crosses", "at_mm": [[820, 100, 190], [820, -100, 190], [560, 100, 203.1],
                                                  [560, -100, 203.1]], "tol_mm": 0.5},
            {"name": "seat / shock-top node blocks", "type": "V-blocks at the rear rail nodes",
             "locates": "rear rails", "at_mm": [p[k] for k in ("ht_L", "ht_R", "st_L", "st_R")], "tol_mm": 0.5},
        ],
        "sequence": [
            "1. Place head tube on the cones (datum D) and the pivot pin (datum C); place lower / upper chords in the "
            "floor V-blocks; fit down tubes and struts (fish-mouths) - tack only.",
            "2. Fit floor diagonals, crosses, rear chords, seat posts, shock struts, rear rails - tack only. Check "
            "datum C to D: pivot axis perpendicular to the centre plane within 0.3 mm over the lug span; head-tube "
            "axis in the centre plane within 0.5 mm.",
            "3. Weld out alternating left / right, short runs (<= 50 mm), node by node from the centre outwards: "
            "head tube, pivot nodes, then floor, then rear. Let each node cool below 100 C before the opposite side.",
            "4. Fit and weld crotch gussets (both faces) and lugs; grind gusset free-edge ends smooth (toe radius).",
            "5. Release, re-check datums C/D on the surface table; cold-set if out; drill vent holes; wash; e-coat; "
            "powder coat; chase threads, face the head tube and ream the pivot bores after coating.",
        ],
        "inspection": "100 % visual (ISO 5817 level C), MT on the head-tube, pivot and shock-top nodes; "
                      "head-tube bore and pivot-bore alignment after welding",
    }


def markdown(fab: dict, title: str, summary_lines: list[str] | None = None) -> str:
    L = [f"# {title}: frame fab sheet", ""]
    if summary_lines:
        L += summary_lines + [""]
    mt = fab["materials"]
    L += ["## Material and process", "", f"- Tube: {mt['tube']}", f"- Plate: {mt['plate']}",
          f"- Welding: {mt['welding']}", f"- Finish: {mt['finish']}",
          f"- Mass: tubes {fab['mass']['tubes_kg']} kg, plates {fab['mass']['plates_kg']} kg, weld metal "
          f"{fab['mass']['weld_metal_kg']} kg, total {fab['mass']['total_kg']} kg", "",
          "Coordinates: vehicle axes, mm (x forward from the rear contact patch, y left, z up, ground z = 0).", ""]
    L += ["## Members", "", "| Id | Section | Cut length (mm) | Stock (mm) | End A | End B | Bends |", "|---|---|---|---|---|---|---|"]

    def endtxt(e):
        if e["cut"] == "fish-mouth":
            return (f"fish-mouth on {e['onto']} (saw {e['holesaw_mm']:.1f}, {e['notch_angle_deg']:.0f} deg, phase "
                    f"{e['phase_deg']:.0f} deg)")
        return e["cut"]

    for r in fab["members"]:
        if r["kind"] == "tube":
            L.append(f"| {r['id']} | {r['section']} | {r['cut_length_mm']:.0f} | {r['stock_length_mm']:.0f} | "
                     f"{endtxt(r['ends'][0])} | {endtxt(r['ends'][1])} | {len(r['bends'])} |")
        else:
            L.append(f"| {r['id']} | {r['section']} | {r['length_mm']:.0f} (node to hole) | - | weld root | bolt "
                     f"hole | - |")
    L += ["", "## Bend tables (YBC, CLR >= 2 x OD)", ""]
    for r in fab["members"]:
        if r["kind"] == "tube" and r["bends"]:
            L += [f"**{r['id']}** ({r['section']}, developed {r['developed_mm']:.0f} mm, cut stock "
                  f"{r['stock_length_mm']:.0f} mm incl. {GRIP_MM:.0f} mm grip, trim after bending):", "",
                  "| Bend | Y feed (mm) | B rotate (deg) | C angle (deg) | CLR (mm) | Arc (mm) |", "|---|---|---|---|---|---|"]
            for b in r["bends"]:
                L.append(f"| {b['bend']} | {b['Y_feed_mm']:.1f} | {b['B_rotate_deg']:.1f} | {b['C_angle_deg']:.1f} | "
                         f"{b['CLR_mm']:.0f} | {b['arc_mm']:.1f} |")
            L += [f"| end | {r['last_straight_mm']:.1f} | | | | |", ""]
    L += ["## Fish-mouth (cope) ends", "",
          "Notch on a tube notcher or hole saw at the stated angle; phase is measured from the tube's reference mark "
          "(surface line facing +z, or +x for a vertical tube) to the notch centre-line. Deduction = node to the "
          "nearest point of the cut. Wrap templates (cut depth every 15 deg) are in frame_fab.yaml.", "",
          "| Member | End | Onto | Hole saw (mm) | Angle (deg) | Phase (deg) | Deduction (mm) | Long-short (mm) |",
          "|---|---|---|---|---|---|---|---|"]
    for r in fab["members"]:
        if r["kind"] != "tube":
            continue
        for e in r["ends"]:
            if e["cut"] == "fish-mouth":
                L.append(f"| {r['id']} | {e['end']} | {e['onto']} | {e['holesaw_mm']:.1f} | {e['notch_angle_deg']:.1f} | "
                         f"{e['phase_deg']:.1f} | {e['deduct_mm']:.1f} | {e['long_short_mm']:.1f} |")
    L += ["", "## Plates (laser cut; DXF: frame_plates.dxf)", "",
          "| Id | t (mm) | Joins | Area (mm2) | Mass (kg) | Weld (mm, both faces) | Throat (mm) |", "|---|---|---|---|---|---|---|"]
    for p in fab["plates"]:
        L.append(f"| {p['id']} | {p['t_mm']:.0f} | {p['brace']} / {p['chord']} | {p['area_mm2']:.0f} | "
                 f"{p['mass_kg']:.3f} | {p['weld_mm']:.0f} | {p['weld_throat_mm']:.1f} |")
    for r in fab["members"]:
        if r["kind"] in ("plate", "bar"):
            L.append(f"| {r['id']} | {r['section'].split()[1]} | lug: {r['make']} | | {r['mass_kg']:.3f} | | full pen. |")
    L += ["", "## Weld map", "",
          "FAT: IIW 2016 class used in the fatigue check (hot-spot for tube-to-tube, nominal at the gusset toe or lug "
          "root). Lives on the agreed mission (km), nominal tyre stiffness / worst corner of the +-25 % band.", "",
          "| Weld | Joint | Brace -> chord | Type | Throat (mm) | Length (mm) | FAT | Life nominal | Life worst |",
          "|---|---|---|---|---|---|---|---|---|"]

    def km(x):
        return "-" if x is None else (">1e7" if x > 1e7 else f"{x:,.0f}")

    for w in fab["welds"]:
        L.append(f"| {w['weld']} | {w['joint']} | {w['brace']} -> {w['chord']} | {w['type']} | {w['throat_mm']:.1f} | "
                 f"{w['length_mm']:.0f} | {w['FAT']:.0f} | {km(w['life_km_nominal'])} | {km(w['life_km_worst'])} |")
    j = fab["jig"]
    L += ["", "## Jig", "", "Datums:", ""] + [f"- **{k}**: {v}" for k, v in j["datums"].items()] + ["", "Fixtures:", ""]
    for f in j["fixtures"]:
        L.append(f"- **{f['name']}** ({f['type']}), locates {f['locates']}, tolerance +-{f['tol_mm']} mm, at "
                 + "; ".join(str(x) for x in f["at_mm"]))
    L += ["", "Sequence:", ""] + [f"{s}" for s in j["sequence"]] + ["", f"Inspection: {j['inspection']}", ""]
    L += ["## Cut list (6 m stock, 3 mm kerf; bent tubes include the bender grip)", "",
          "| Section | Pieces | Total (mm) | 6 m bars |", "|---|---|---|---|"]
    for c in fab["cut_list"]:
        L.append(f"| {c['section']} | {c['pieces']} | {c['total_mm']:.0f} | {c['stock_bars_6m']} |")
    L.append("")
    return "\n".join(L)


def write(fab: dict, out_dir: Path, title: str, summary_lines=None):
    out_dir.mkdir(parents=True, exist_ok=True)

    def clean(o):
        if isinstance(o, dict):
            return {k: clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [clean(v) for v in o]
        if isinstance(o, (np.floating, np.integer)):
            return o.item()
        if isinstance(o, np.ndarray):
            return o.tolist()
        return o

    (out_dir / "frame_fab.yaml").write_text(yaml.safe_dump(clean(fab), sort_keys=False, width=120))
    (out_dir / "frame_fab.md").write_text(markdown(fab, title, summary_lines))
    write_dxf(out_dir / "frame_plates.dxf", fab["plates"])
