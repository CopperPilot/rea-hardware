"""Tyres, alloy wheels, brake disc, caliper and drum-brake shoes.

Wheel-family frame: origin at the wheel centre (axle axis / rim mid-plane intersection), y along the axle
(+y = vehicle left), x forward, z up. Everything here is rotationally laid out about +y.
"""

from __future__ import annotations

import math

import numpy as np

from . import occ
from .model import PartModel

Y = (0.0, 1.0, 0.0)


def _on_wheel(r: float, theta_deg: float, y: float = 0.0) -> np.ndarray:
    """Point at radius r, angle theta (0 = forward +x, positive towards +z), axial y."""
    t = math.radians(theta_deg)
    return np.array([r * math.cos(t), y, r * math.sin(t)])


def _rot_y(deg: float) -> np.ndarray:
    """Rotation about +y taking +x towards +z by deg (wheel angle convention used above)."""
    return occ.rot((0, -1, 0), deg)


# ============================================================================================== tyre


def tyre_profile(d: dict) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Outer and inner cross-section contours (radius, axial), left bead heel -> crown -> right bead heel.

    Motorcycle bias tyre: round crown of radius `crown_radius` meeting the sidewalls at the maximum section width,
    sidewalls curving in to the bead seat at the rim's flange spacing. The inner contour is the outer one
    offset inward by a thickness that blends from `t_crown` (tread + plies) to `t_side` to `t_bead`."""
    R_bead = d["bead_seat_diameter"] / 2
    R_out = d["od"] / 2
    W = d["section_width"]
    rc = d["crown_radius"]
    bw = d["bead_width"]  # spacing of the bead heels = rim width between flanges
    r_c = R_out - rc  # crown-arc centre radius
    phi_max = math.acos(min(1.0, (W / 2) / rc)) if W / 2 < rc else 0.0
    # crown arc from the shoulder (angle at max width) over the top
    arc = []
    for phi in np.linspace(math.pi / 2, phi_max, 10):
        arc.append((r_c + rc * math.sin(phi), rc * math.cos(phi)))  # (r, a) with a >= 0
    arc = arc[::-1]  # shoulder first ... crown last
    a_w = rc * math.cos(phi_max)
    r_w = r_c + rc * math.sin(phi_max)
    # bead: the heel sits on the bead seat against the rim flange's inner face (a = bw/2) up to the flange top,
    # then the sidewall rolls out over the flange (clearing its thickness) and bulges to the max-width point
    fh, ft = d["rim_flange"]
    r0, a0 = R_bead + fh + 4.0, bw / 2 + ft + 1.0
    side = []
    for s in np.linspace(0, 1, 6)[:-1]:
        side.append((r0 + (r_w - r0) * s, a0 + (a_w - a0) * math.sin(s * math.pi / 2) ** 1.2))
    half = [(R_bead + fh, bw / 2)] + side + arc  # a >= 0 side, flange top -> crown
    curve = [(r, -a) for r, a in half] + [(r, a) for r, a in half[::-1][1:]]
    # inner contour: offset along the inward normal with blended thickness
    P = np.array(curve)
    n = len(P)
    tang = np.gradient(P, axis=0)
    norm = np.stack([-tang[:, 1], tang[:, 0]], axis=1)
    norm /= np.linalg.norm(norm, axis=1)[:, None]
    if norm[n // 2, 0] > 0:  # at the crown the inward normal must point to smaller radius
        norm = -norm
    rel = (P[:, 0] - R_bead) / (R_out - R_bead)  # 0 at bead, 1 at crown
    t = np.where(rel > 0.62, d["t_side"] + (d["t_crown"] - d["t_side"]) * np.clip((rel - 0.62) / 0.25, 0, 1),
                 d["t_side"] + (d["t_bead"] - d["t_side"]) * np.clip((0.35 - rel) / 0.35, 0, 1))
    inner = P + norm * t[:, None]
    inner[0] = (R_bead + fh, -bw / 2 + d["t_bead"])
    inner[-1] = (R_bead + fh, bw / 2 - d["t_bead"])
    # bead heel radius matching the rim's 1 x 2 mm heel chamfer
    outer = ([(R_bead, -bw / 2 + 2.0), (R_bead + 1.0, -bw / 2)] + [tuple(p) for p in curve]
             + [(R_bead + 1.0, bw / 2), (R_bead, bw / 2 - 2.0)])
    inner_l = [(R_bead, -bw / 2 + d["t_bead"])] + [tuple(p) for p in inner] + [(R_bead, bw / 2 - d["t_bead"])]
    return outer, inner_l


def _tread_tools(d: dict) -> list:
    """Groove cutter slabs for a simple directional scooter tread: staggered angled shoulder slashes from each
    side plus short centre slashes. Each slab is radial-deep; it is intersected with the tread band later."""
    R = d["od"] / 2
    pitches = int(d["tread"]["pitches"])
    gw = d["tread"]["groove_width"]
    tools = []
    rc = d["crown_radius"]
    for i in range(pitches):
        th = 360.0 * i / pitches
        for side, phase in ((1, 0.0), (-1, 0.5)):
            thp = th + phase * 360.0 / pitches
            # shoulder slash: from axial a0 to a1 along the crown, angled to the circumferential direction
            a0, a1 = d["tread"]["shoulder_from"], d["tread"]["shoulder_to"]
            L = a1 - a0
            ang = math.radians(d["tread"]["angle_deg"])
            tools.append(_slab(R, rc, thp, side * (a0 + a1) / 2, L / math.cos(ang), gw, side * ang))
            # centre slash
            c0, c1 = d["tread"]["centre_from"], d["tread"]["centre_to"]
            tools.append(_slab(R, rc, thp + 0.5 * 360.0 / pitches * 0.5, side * (c0 + c1) / 2,
                               (c1 - c0) / math.cos(ang), gw * 0.8, -side * ang))
    return tools


def _slab(R: float, rc: float, theta_deg: float, a_mid: float, length: float, width: float, ang: float):
    """Box (length x width x 60 radial) centred on the crown surface at axial a_mid, wheel angle theta, whose long
    axis is tilted by `ang` from the axial direction towards the rolling direction; it is also rolled to follow
    the crown's local slope so the groove depth stays roughly constant."""
    # local frame at the crown point: e_a axial (+y), e_t tangential, e_r radial
    slope = math.asin(max(-0.95, min(0.95, a_mid / rc)))
    r_here = (R - rc) + rc * math.cos(slope)
    box = occ.box_c((length, width, 60.0), (0, 0, 0))  # long axis local x, width local y, radial local z
    # orient: local x -> mostly axial, tilted by ang towards tangential
    Rz = occ.rot((0, 0, 1), math.degrees(ang))
    Rslope = occ.rot((0, 1, 0), -math.degrees(slope))  # follow crown curvature across the tread
    M_local = Rslope @ Rz
    # map local (x: axial, y: tangential, z: radial) into wheel frame at angle theta
    t = math.radians(theta_deg)
    e_r = np.array([math.cos(t), 0.0, math.sin(t)])
    e_t = np.array([-math.sin(t), 0.0, math.cos(t)])
    e_a = np.array([0.0, 1.0, 0.0])
    B = np.stack([e_a, e_t, e_r], axis=1)
    centre = e_r * r_here + e_a * a_mid
    return occ.transform(box, B @ M_local, centre)


def build_tyre(key: str, d: dict) -> PartModel:
    outer, inner = tyre_profile(d)
    segs = [("line", outer[:3]), ("spline", outer[2:-2]), ("line", outer[-3:]), ("line", [outer[-1], inner[-1]]),
            ("line", inner[:-3:-1]), ("spline", inner[-2:0:-1]), ("line", inner[1::-1]), ("line", [inner[0], outer[0]])]
    carcass = occ.revolve_profile(segs, axis=Y)
    # tread band: region between the outer contour and the contour `depth` below it, over the crown
    depth = d["tread"]["depth"]
    P = np.array(outer)
    rel = (P[:, 0] - d["bead_seat_diameter"] / 2) / (d["od"] / 2 - d["bead_seat_diameter"] / 2)
    band = P[rel > 0.70]
    R_c = d["od"] / 2 - d["crown_radius"]
    under = [(R_c + (math.hypot(r - R_c, a) - depth) * (r - R_c) / math.hypot(r - R_c, a),
              (math.hypot(r - R_c, a) - depth) * a / math.hypot(r - R_c, a)) for r, a in band]
    over = [(R_c + (math.hypot(r - R_c, a) + 8) * (r - R_c) / math.hypot(r - R_c, a),
             (math.hypot(r - R_c, a) + 8) * a / math.hypot(r - R_c, a)) for r, a in band]
    band_solid = occ.revolve_profile([("spline", over), ("line", [over[-1], under[-1]]),
                                      ("spline", under[::-1]), ("line", [under[0], over[0]])], axis=Y)
    # one small intersection per groove (a single common() against the whole compound can fail silently),
    # then one multi-tool cut; the removed volume is checked so a failed boolean cannot pass unnoticed
    grooves = [g for g in (occ.common(band_solid, t) for t in _tread_tools(d)) if occ.volume(g) > 1.0]
    tyre = occ.cut_many(carcass, grooves)
    removed = occ.volume(carcass) - occ.volume(tyre)
    expect = sum(occ.volume(g) for g in grooves)
    # the groove tools stand 8 mm proud of the tread, so roughly 30-80 % of their volume lies inside the tyre
    if not 0.25 * expect < removed < expect:
        raise RuntimeError(f"{key}: tread cut removed {removed:.0f} mm^3, expected ~{expect:.0f}")
    m = PartModel(key)
    m.add("tyre", tyre, "tyre_rubber")
    m.features["groove_probe"] = _groove_probe(d)
    return m


def _groove_probe(d: dict) -> list[float]:
    """A point 1 mm under the crown at the middle of the first left shoulder groove (should be empty)."""
    tr = d["tread"]
    a = (tr["shoulder_from"] + tr["shoulder_to"]) / 2
    rc = d["crown_radius"]
    slope = math.asin(a / rc)
    r = d["od"] / 2 - rc + rc * math.cos(slope) - 1.5
    return [r, a, 0.0]  # (radius, axial, wheel angle deg)


# ============================================================================================== alloy wheel


def _rim_profile(d: dict) -> list[tuple[float, float]]:
    """Closed (r, a) polygon of an MT-type drop-centre motorcycle rim (wheel mid-plane at a = 0)."""
    Rb = d["bead_seat_diameter"] / 2
    w = d["rim_width_in"] * 25.4  # between flanges (ETRTO rim width)
    t = d["rim_wall"]
    fh = d["flange_height"]
    seat = d["bead_seat_width"]
    wd = d["well_depth"]
    ww = d["well_width"]
    off = d.get("rim_offset", 0.0)
    h = w / 2
    outer = [  # tyre side, left flange -> right flange
        (Rb + fh, -h - t), (Rb + fh, -h), (Rb + 1.0, -h), (Rb, -h + 2), (Rb, -h + seat), (Rb + 1.2, -h + seat + 1.5),
        (Rb + 0.5, -h + seat + 4), (Rb - wd, -ww / 2), (Rb - wd, ww / 2), (Rb + 0.5, h - seat - 4),
        (Rb + 1.2, h - seat - 1.5), (Rb, h - seat), (Rb, h - 2), (Rb + 1.0, h), (Rb + fh, h), (Rb + fh, h + t),
    ]
    inner = [  # spoke side, right -> left
        (Rb + fh - 3, h + t + 1.0), (Rb - t, h + t), (Rb - t, h - seat - 3), (Rb - wd - t, ww / 2 + 2),
        (Rb - wd - t, -ww / 2 - 2), (Rb - t, -h + seat + 3), (Rb - t, -h - t), (Rb + fh - 3, -h - t - 1.0),
    ]
    pts = outer + inner
    return [(r, a + off) for r, a in pts]


def _spoke(d: dict, theta: float, r0: float, r1: float):
    """One spoke as a lofted tapered bar in the wheel plane from hub radius r0 to rim radius r1, with optional
    split (Y) towards the rim; returns a list of solids."""
    st = d["spokes"]
    w0, w1, t0, t1 = st["width_hub"], st["width_rim"], st["thick_hub"], st["thick_rim"]
    y_hub, y_rim = st.get("y_hub", 0.0), d.get("rim_offset", 0.0)
    solids = []
    arms = [(0.0, 1.0)] if st["style"] == "straight" else [(-st["split_deg"] / 2, 1.0), (st["split_deg"] / 2, 1.0)]

    def section(r: float, ang: float, w: float, t: float, y: float):
        c = _on_wheel(r, theta + ang, y)
        e_t = np.array([-math.sin(math.radians(theta + ang)), 0, math.cos(math.radians(theta + ang))])
        e_a = np.array([0, 1.0, 0])
        return [c + e_t * w / 2 + e_a * t / 2, c - e_t * w / 2 + e_a * t / 2, c - e_t * w / 2 - e_a * t / 2,
                c + e_t * w / 2 - e_a * t / 2]

    if st["style"] == "straight":
        solids.append(occ.loft([section(r0, 0, w0, t0, y_hub), section((r0 + r1) / 2, 0, (w0 + w1) / 2,
                                (t0 + t1) / 2, (y_hub + y_rim) / 2), section(r1, 0, w1, t1, y_rim)]))
    else:
        rs = r0 + (r1 - r0) * st["split_at"]
        solids.append(occ.loft([section(r0, 0, w0, t0, y_hub), section(rs + 4, 0, w0 * 0.85, t0 * 0.9,
                                (y_hub + y_rim) / 2)]))
        for ang, _ in arms:
            solids.append(occ.loft([section(rs, 0, w1 * 0.9, t0 * 0.9, (y_hub + y_rim) / 2),
                                    section(r1, ang, w1, t1, y_rim)]))
    return solids


def build_wheel(key: str, d: dict) -> PartModel:
    m = PartModel(key)
    rim = occ.revolve_profile([("line", _rim_profile(d) + [_rim_profile(d)[0]])], axis=Y)
    hub = d["hub"]
    hy0, hy1 = hub["y_min"], hub["y_max"]
    hub_solid = occ.cyl(hub["od"] / 2, hy1 - hy0, (0, hy0, 0), Y)
    parts = [rim, hub_solid]
    r_rim_in = d["bead_seat_diameter"] / 2 - d["well_depth"] - d["rim_wall"] + 1.0
    n = int(d["spokes"]["count"])
    for i in range(n):
        parts += _spoke(d, 90.0 + 360.0 * i / n, hub["od"] / 2 - 2, r_rim_in)
    cuts = []
    # disc mount bosses (front) / integral drum (rear)
    if "disc_mount" in d:
        dm = d["disc_mount"]
        y_face = dm["face_y"]
        sgn = 1.0 if y_face > 0 else -1.0
        boss_len = abs(y_face) - abs(hy1 if sgn > 0 else hy0) + 2
        for i in range(dm["bolts"]):
            c = _on_wheel(dm["pcd"] / 2, 90.0 + 360.0 * i / dm["bolts"])
            base = c + np.array([0, y_face - sgn * (boss_len + 6), 0])
            parts.append(occ.cyl(dm["boss_d"] / 2, boss_len + 6, base, (0, sgn, 0)))
            cuts.append(occ.cyl(dm["hole_d"] / 2, 60, c + np.array([0, y_face - sgn * 40, 0]), (0, sgn, 0)))
        # web from hub to bosses
        parts.append(occ.tube(dm["pcd"] / 2 + dm["boss_d"] / 2 - 2, hub["bearings"]["od"] / 2 + 3, 6,
                              (0, y_face - sgn * 6, 0) if sgn > 0 else (0, y_face, 0), Y))
    if "drum" in d:
        dr = d["drum"]
        sgn = 1.0 if dr["open_side"] == "left" else -1.0
        y_back = dr["back_y"]  # inner face of the drum back wall
        wall = dr["wall"]
        y_lip = y_back + sgn * dr["depth"]
        # drum shell (ring + back wall), plus cooling/stiffening ribs on the outside
        a0 = min(y_back - sgn * dr["back_wall"], y_lip)
        shell = occ.cyl(dr["id"] / 2 + wall, abs(y_lip - (y_back - sgn * dr["back_wall"])), (0, a0, 0), Y)
        parts.append(shell)
        cuts.append(occ.cyl(dr["id"] / 2, dr["depth"] + 0.01, (0, min(y_back, y_lip), 0), Y))
        for i in range(dr["ribs"]):
            th = 360.0 * i / dr["ribs"]
            c = _on_wheel(dr["id"] / 2 + wall + 2.5, th, (y_back + y_lip) / 2)
            R = _rot_y(th)
            parts.append(occ.transform(occ.box_c((6.0, 3.0, dr["depth"] * 0.8)), R @ occ.rot((1, 0, 0), 90), c))
    body = occ.fuse_many(parts)
    # bores
    if "bearings" in hub:
        b = hub["bearings"]
        cuts.append(occ.cyl(hub["axle_d"] / 2 + 1.0, 400, (0, -200, 0), Y))  # axle / spacer clearance, full width
        cuts.append(occ.cyl(b["od"] / 2, b["width"], (0, hy0 - 0.01, 0), Y))
        cuts.append(occ.cyl(b["od"] / 2, b["width"], (0, hy1 - b["width"] + 0.01, 0), Y))
        cuts.append(occ.cyl(b["od"] / 2 - 2.5, hy1 - hy0, (0, hy0, 0), Y))  # hub cavity between bearings
    if "spline" in hub:
        s = hub["spline"]
        cuts.append(occ.cyl(s["minor_d"] / 2, hy1 - hy0 + 2, (0, hy0 - 1, 0), Y))
        for i in range(s["teeth"]):
            th = 360.0 * i / s["teeth"]
            c = _on_wheel((s["minor_d"] + s["major_d"]) / 4, th, (hy0 + hy1) / 2)
            tooth = occ.box_c(((s["major_d"] - s["minor_d"]) / 2 + 0.6, math.pi * s["major_d"] / s["teeth"] / 2,
                               hy1 - hy0 + 2))
            cuts.append(occ.transform(tooth, _rot_y(th) @ occ.rot((1, 0, 0), 90), c))
    # valve hole through the well
    v = d.get("valve_hole_d", 0)
    if v:
        Rw = d["bead_seat_diameter"] / 2 - d["well_depth"]
        cuts.append(occ.cyl(v / 2, 20, _on_wheel(Rw - 12, -90.0 + 180.0 / n, d.get("rim_offset", 0.0)),
                            _on_wheel(1, -90.0 + 180.0 / n)))
    body = occ.cut_many(body, cuts)
    # split: machined rim lip (cosmetic second body would double-count mass; colour is per body, so the whole
    # casting is one painted body and the machined faces are left to the renderer)
    m.add("wheel", body, d.get("material", "a356_t6_painted_black"))
    if "drum" in d:
        dr = d["drum"]
        sgn = 1.0 if dr["open_side"] == "left" else -1.0
        y_lip = dr["back_y"] + sgn * dr["depth"]
        liner = occ.tube(dr["id"] / 2 + dr["liner"], dr["id"] / 2, dr["depth"],
                         (0, min(dr["back_y"], y_lip), 0), Y)
        m.add("drum_liner", liner, "cast_iron_liner")
        m.bodies[0].shape = occ.cut(m.bodies[0].shape, occ.cyl(dr["id"] / 2 + dr["liner"], dr["depth"],
                                                               (0, min(dr["back_y"], y_lip), 0), Y))
    return m


# ============================================================================================== brake disc


def build_disc(key: str, d: dict) -> PartModel:
    m = PartModel(key)
    y0 = d["face_y"]  # mounting face plane (wheel frame), disc extends away from the hub
    sgn = 1.0 if y0 > 0 else -1.0
    t = d["thickness"]
    base = (0, y0 if sgn > 0 else y0 - t, 0)
    ring = occ.tube(d["od"] / 2, d["ring_id"] / 2, t, base, Y)
    carrier = occ.tube(d["ring_id"] / 2 + 2, d["bore"] / 2, t, base, Y)
    # carrier windows between bolts
    cuts = []
    nb = d["bolts"]
    for i in range(nb):
        c = _on_wheel(d["pcd"] / 2, 90 + 360.0 * i / nb, base[1] - 1)
        cuts.append(occ.cyl(d["bolt_hole_d"] / 2, t + 2, c, Y))
        nw = d.get("windows_per_gap", 1)
        for j in range(nw):  # carrier lightening windows between the bolts, inside the pad track
            wc = _on_wheel((d["ring_id"] / 2 + d["pcd"] / 2) / 2, 90 + 360.0 * (i + (j + 1) / (nw + 1)) / nb,
                           base[1] - 1)
            cuts.append(occ.cyl(d["window_d"] / 2, t + 2, wc, Y))
    # drilled friction ring: three rows on a spiral
    holes = d["drill"]
    for i in range(holes["count"]):
        for j, (rr, dth) in enumerate(holes["rows"]):
            th = 360.0 * i / holes["count"] + dth
            c = _on_wheel(rr, th, base[1] - 1)
            cuts.append(occ.cyl(holes["d"] / 2, t + 2, c, Y))
            _ = j
    disc = occ.cut_many(occ.fuse(ring, carrier), cuts)
    if d.get("wave"):
        # petal edge: scallops cut into the outer rim
        sc = []
        for i in range(d["wave"]["count"]):
            c = _on_wheel(d["od"] / 2 + d["wave"]["r"] - d["wave"]["depth"], 360.0 * (i + 0.5) / d["wave"]["count"],
                          base[1] - 1)
            sc.append(occ.cyl(d["wave"]["r"], t + 2, c, Y))
        disc = occ.cut_many(disc, sc)
    m.add("disc", disc, "stainless_disc")
    return m


# ============================================================================================== caliper


def build_caliper(key: str, d: dict) -> PartModel:
    """Caliper on a bracket bolted to the fork slider's axial lugs (pistons on the outboard side; for an
    opposed-piston caliper `pistons_per_side` sets the visible row).

    Built in the wheel frame: centred at wheel angle `theta_deg`, straddling the disc plane `disc_y`. The bracket
    bolt points are given in the catalogue (and must coincide with the fork's caliper-mount bosses)."""
    m = PartModel(key)
    th = d["theta_deg"]
    rp = d["pad_radius"]  # pad centre radius
    dy = d["disc_y"]
    sgn = 1.0 if dy > 0 else -1.0  # piston side is outboard (away from the wheel)
    R = _rot_y(th + 90.0)  # box local x -> tangential, local z -> radial (symmetric boxes, sign irrelevant)
    c = _on_wheel(rp, th, dy)

    def loc(x, y, z):  # local: x tangential, y axial (outboard positive), z radial
        e_r = _on_wheel(1, th)
        e_t = np.array([-math.sin(math.radians(th)), 0, math.cos(math.radians(th))])
        return c + e_t * x + np.array([0, sgn * y, 0]) + e_r * z

    L, H = d["body_length"], d["body_height"]
    gap = d["disc_thickness"] / 2 + d["pad_thickness"] + 1.0
    # outboard piston housing
    ph = occ.transform(occ.box_c((L, d["outboard_width"], H)), R @ occ.rot((1, 0, 0), 0),
                       loc(0, gap + d["outboard_width"] / 2, 0))
    pistons = []
    n = d.get("pistons_per_side", d["pistons"])  # opposed-piston calipers: one row per side
    for i in range(n):
        x = (i - (n - 1) / 2) * (d["piston_d"] + 6)
        pistons.append(occ.cyl(d["piston_d"] / 2 + 4, d["outboard_width"] + 4, loc(x, gap, 0), (0, sgn, 0)))
    # bridge over the disc edge
    br = occ.transform(occ.box_c((L * 0.8, 2 * gap + 2 * d["inboard_width"], 14.0)), R,
                       loc(0, 0, H / 2 + d["bridge_clear"] - 2))  # overlaps the housing top, clears the disc OD
    # inboard (fist) finger
    fi = occ.transform(occ.box_c((L * 0.8, d["inboard_width"], H * 0.8)), R,
                       loc(0, -(gap + d["inboard_width"] / 2), H * 0.05))
    body = occ.fuse_many([ph, br, fi, *pistons])
    # bleed nipple + banjo boss on top
    body = occ.fuse(body, occ.cyl(7, 12, loc(-L / 4, gap + d["outboard_width"] / 2, H / 2 - 2), _on_wheel(1, th)))
    m.add("caliper_body", body, "adc12_cast_black")
    # pads
    for s in (1, -1):
        pad = occ.transform(occ.box_c((d.get("pad_length", L * 0.75), d["pad_thickness"],
                                       d.get("pad_height", H * 0.55))), R,
                            loc(0, s * (d["disc_thickness"] / 2 + d["pad_thickness"] / 2 + 0.3), -2))
        m.add("pad_out" if s > 0 else "pad_in", pad, "brake_lining")
    # bracket: plate between the two fork-lug bolts (its outboard face is the bolt contact face, y = yb) and the
    # two slide pins, which run inboard (-y) through the caliper body to the fist side
    bolts = [np.asarray(p, float) for p in d["mount_bolts"]]  # wheel frame, on the contact face
    bt = d["bracket_thickness"]
    yb = bolts[0][1]
    pin_a, pin_b = loc(-(L / 2 + 5), 0, 22.0), loc(L / 2 + 5, 0, 22.0)  # slide pins clear of the disc OD
    xz = [(p[0], p[2]) for p in (bolts[0], bolts[1], pin_a, pin_b)]
    cx, cz = np.mean(xz, axis=0)
    xz.sort(key=lambda q: math.atan2(q[1] - cz, q[0] - cx))
    plate = _xz_prism(xz, yb - bt, bt)
    lugs = [occ.cyl(d["bolt_d"] / 2 + 6, bt, (p[0], yb - bt, p[2]), Y) for p in bolts]
    lugs += [occ.cyl(8, bt, (p[0], yb - bt, p[2]), Y) for p in (pin_a, pin_b)]
    y_fist = dy - sgn * (gap + d["inboard_width"])
    pins = [occ.cyl(4.0, yb - bt - y_fist, (p[0], y_fist, p[2]), Y) for p in (pin_a, pin_b)]
    bracket = occ.fuse_many([plate, *lugs, *pins])
    bracket = occ.cut_many(bracket, [occ.cyl(d["bolt_d"] / 2 + 0.25, bt + 2, (p[0], yb - bt - 1, p[2]), Y) for p in bolts])
    m.add("caliper_bracket", bracket, "adc12_cast_silver")
    return m


# ============================================================================================== drive hub + drum


def build_drum_hub(key: str, d: dict) -> PartModel:
    """Our rear drive hub (CNC 6061 + shrunk-in iron liner), in the wheel frame (y left = gear-case side).

    One part carries: a flange bolted to the bought wheel's disc bosses (PCD / bolts / spigot from the wheel's
    published disc pattern), the 130 mm brake drum opening towards the gear case, and a sleeve through the
    wheel's hub bore with the internal involute spline that takes the gearbox output shaft (known by
    construction: the same drawing defines both)."""
    m = PartModel(key)
    fl, dr, sl, sp = d["flange"], d["drum"], d["sleeve"], d["spline"]
    y_f0, y_f1 = fl["face_y"], fl["face_y"] + fl["thickness"]
    y_b1 = y_f1 + dr["back_wall"]  # drum back wall inner face (braking side)
    y_lip = y_b1 + dr["depth"]
    r_out = dr["id"] / 2 + dr["liner"] + dr["wall"]
    parts = [occ.cyl(fl["od"] / 2, fl["thickness"], (0, y_f0, 0), Y),
             occ.cyl(r_out, y_lip - y_f1, (0, y_f1, 0), Y),
             occ.cyl(sl["od"] / 2, y_f0 - sl["y_min"] + 0.01, (0, sl["y_min"], 0), Y)]
    for i in range(dr.get("ribs", 0)):
        th = 360.0 * i / dr["ribs"]
        c = _on_wheel(r_out + 2.0, th, (y_b1 + y_lip) / 2)
        parts.append(occ.transform(occ.box_c((5.0, 3.0, dr["depth"] * 0.8)), _rot_y(th) @ occ.rot((1, 0, 0), 90), c))
    body = occ.fuse_many(parts)
    cuts = [occ.cyl(dr["id"] / 2 + dr["liner"], dr["depth"] + 0.01, (0, y_b1, 0), Y),  # liner seat
            occ.cyl(sl["shaft_clear_d"] / 2, y_lip - sp["y_max"] + 1, (0, sp["y_max"], 0), Y),  # shaft / seal side
            occ.cyl(sp["minor_d"] / 2, sp["y_max"] - sl["y_min"] + 2, (0, sl["y_min"] - 1, 0), Y)]
    L = sp["y_max"] - sl["y_min"]
    for i in range(sp["teeth"]):  # tooth spaces of the hub spline (minor_d .. major_d)
        th = 360.0 * i / sp["teeth"]
        c = _on_wheel((sp["minor_d"] + sp["major_d"]) / 4, th, (sl["y_min"] + sp["y_max"]) / 2)
        gap = occ.box_c(((sp["major_d"] - sp["minor_d"]) / 2 + 0.4, math.pi * sp["major_d"] / sp["teeth"] / 2, L + 2))
        cuts.append(occ.transform(gap, _rot_y(th) @ occ.rot((1, 0, 0), 90), c))
    for i in range(fl["bolts"]):  # clearance holes on the wheel's disc PCD
        c = _on_wheel(fl["pcd"] / 2, 90.0 + 360.0 * i / fl["bolts"], y_f0 - 1)
        cuts.append(occ.cyl(fl["hole_d"] / 2, fl["thickness"] + 2, c, Y))
    # spigot recess: the wheel's hub spigot pilots the flange
    cuts.append(occ.tube(fl["spigot_d"] / 2, sl["od"] / 2, fl["spigot_depth"], (0, y_f0 - 0.01, 0), Y))
    m.add("drive_hub", occ.cut_many(body, cuts), d.get("material", "al6061_t6_machined"))
    m.add("drum_liner", occ.tube(dr["id"] / 2 + dr["liner"], dr["id"] / 2, dr["depth"], (0, y_b1, 0), Y),
          "cast_iron_liner")
    m.features.update(drum_y=[y_b1, y_lip], drum_mid_y=(y_b1 + y_lip) / 2, spline_y=[sl["y_min"], sp["y_max"]])
    return m


# ============================================================================================== drum shoes


def build_drum_shoes(key: str, d: dict) -> PartModel:
    """Leading/trailing shoe pair for the integral rear drum, in the wheel frame (shoe width centred on
    `centre_y`), anchor pin at the bottom and cam at the top."""
    m = PartModel(key)
    R = d["drum_id"] / 2
    w = d["lining_width"]
    tl = d["lining_thickness"]
    yc = d["centre_y"]
    gap_deg = d["gap_deg"]
    for name, a0, a1 in (("shoe_front", -90 + gap_deg / 2, 90 - gap_deg / 2),
                         ("shoe_rear", 90 + gap_deg / 2, 270 - gap_deg / 2)):
        lining = occ.cut(occ.cyl(R - 0.3, w, (0, yc - w / 2, 0), Y), occ.cyl(R - 0.3 - tl, w, (0, yc - w / 2, 0), Y))
        web = occ.cut(occ.cyl(R - 0.3 - tl, w, (0, yc - w / 2, 0), Y),
                      occ.cyl(R - 0.3 - tl - d["shoe_rim"], w, (0, yc - w / 2, 0), Y))
        rib = occ.cut(occ.cyl(R - 0.3 - tl, d["web_t"], (0, yc - d["web_t"] / 2, 0), Y),
                      occ.cyl(R - 0.3 - tl - d["web_depth"], d["web_t"], (0, yc - d["web_t"] / 2, 0), Y))
        sector = _sector(R + 5, a0, a1, yc - w, 2 * w)
        m.add(name + "_lining", occ.common(lining, sector), "brake_lining")
        m.add(name, occ.common(occ.fuse(web, rib), sector), "adc12_cast_silver")
    return m


def _xz_prism(xz: list[tuple[float, float]], y0: float, h: float):
    """Prism of an (x, z) polygon from y0 to y0 + h."""
    return occ.loft([[(x, y0, z) for x, z in xz], [(x, y0 + h, z) for x, z in xz]], ruled=True)


def _sector(r: float, a0: float, a1: float, y0: float, h: float):
    pts = [(0.0, 0.0)] + [(r * 1.2 * math.cos(math.radians(a)), r * 1.2 * math.sin(math.radians(a)))
                          for a in np.linspace(a0, a1, 24)]
    frame = occ.ax2((0, y0, 0), (0, 1, 0), (1, 0, 0))  # local u -> +x, local v -> z cross x ... = -z? see below
    s = occ.prism(pts, h, frame)
    # occ.ax2 with z=+y and x=+x gives local v = z x x = (0,1,0)x(1,0,0) = (0,0,-1): mirror v to keep angles CCW in x-z
    return occ.transform(s, np.diag([1.0, 1.0, -1.0]) @ np.eye(3), (0, 0, 0)) if False else _mirror_z(s)


def _mirror_z(s):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

    t = gp_Trsf()
    t.SetMirror(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)))
    return BRepBuilderAPI_Transform(s, t, True).Shape()
