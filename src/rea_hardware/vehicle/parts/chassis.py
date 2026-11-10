"""Fork, head bearings, shock, handlebar group, mirrors, seat and stands.

Frames follow catalogue.yaml: steering parts in the steer frame (z along the steer axis, x forward), the shock
from its lower eye (z to the upper eye), the seat from its hinge axis, the stands from their pivot axis.
"""

from __future__ import annotations

import math

import numpy as np

from . import occ
from .model import PartModel

Y = (0.0, 1.0, 0.0)
Z = (0.0, 0.0, 1.0)


# ============================================================================================== fork


def build_fork(key: str, d: dict) -> PartModel:
    m = PartModel(key)
    half = d["c2c"] / 2
    xs = d["bridge_offset"]
    L = d["axle_to_bridge"]
    tb = d["bridge_thickness"]
    ax = np.array([xs + d["axle_lug_offset"], 0.0, -L])
    so = d["slider_od"] / 2
    s_top = ax[2] + d["slider_len"] - 20  # slider top (z), topped out
    # bottom bridge (forged): plan outline around the two stanchion clamps and the stem boss, extruded down the
    # axis, with a lightening pocket from underneath and split pinch clamps
    rc = d["stanchion_d"] / 2 + 8
    loop = ([(xs + rc * math.cos(math.radians(a)), half + rc * math.sin(math.radians(a)))
             for a in np.linspace(-60, 120, 10)]
            + [(-24.0, 30.0), (-28.0, 0.0), (-24.0, -30.0)]
            + [(xs + rc * math.cos(math.radians(a)), -half + rc * math.sin(math.radians(a)))
               for a in np.linspace(-120, 60, 10)])
    bridge = occ.prism(loop, tb, occ.ax2((0, 0, -tb), Z, (1, 0, 0)))
    cuts = [occ.cyl(d["stanchion_d"] / 2, tb + 2, (xs, s * half, -tb - 1), Z) for s in (1, -1)]
    pocket_y = half - rc - 4
    cuts += [occ.box((-20, 20, -tb - 1), (xs + 16, pocket_y, -6)), occ.box((-20, -pocket_y, -tb - 1), (xs + 16, -20, -6)),
             occ.box((-20, -14, -tb - 1), (-10, 14, -6))]
    cuts += [occ.box((xs + rc - 14, s * half - 1.5, -tb - 1), (xs + rc + 2, s * half + 1.5, 1)) for s in (1, -1)]
    bridge = occ.cut_many(bridge, cuts)
    stem = occ.tube(d["stem_od"] / 2, d["stem_od"] / 2 - d["stem_wall"], d["stem_len"] + tb / 2, (0, 0, -tb / 2), Z)
    cone_seat = occ.cyl(d["lower_cone_od"] / 2, 6, (0, 0, -0.01), Z)
    bridge_stem = occ.fuse_many([bridge, stem, cone_seat])
    m.add("bridge_stem", bridge_stem, "steel_painted_black")
    # stanchions: from the bridge top down into the sliders (overlap 120 mm inside the slider)
    st_bot = s_top - 120
    for s, nm in ((1, "left"), (-1, "right")):
        st = occ.tube(d["stanchion_d"] / 2, d["stanchion_d"] / 2 - d["stanchion_wall"], 0 - st_bot,
                      (xs, s * half, st_bot), Z)
        m.add(f"stanchion_{nm}", st, "steel_chrome")
        # slider: tube + closed bottom + axle lug (+ caliper lugs on the left)
        slider = occ.cyl(so, s_top - (ax[2] - 18), (xs, s * half, ax[2] - 18), Z)
        slider = occ.fuse(slider, occ.sphere(so, (xs, s * half, ax[2] - 18)))
        lug = occ.cyl(14, d["axle_lug_width"], (ax[0], s * half - d["axle_lug_width"] / 2, ax[2]), Y)
        bridge_lug = occ.box((xs, s * half - d["axle_lug_width"] / 2, ax[2] - 14),
                             (ax[0], s * half + d["axle_lug_width"] / 2, ax[2] + 14))
        parts = [slider, lug, bridge_lug]
        if s > 0:
            for p in map(np.asarray, d["caliper_lugs"]):  # axial-mount lugs behind the left slider
                parts.append(occ.cyl(10, 14, p, Y))
                parts.append(occ.box((p[0], p[1], p[2] - 7), (xs, p[1] + 14, p[2] + 7)))
        sl = occ.fuse_many(parts)
        sl_cuts = [occ.cyl(d["stanchion_d"] / 2 + 0.2, 130, (xs, s * half, s_top - 120), Z),
                   occ.cyl(d["axle_d"] / 2 + 0.2, 80, (ax[0], s * half - 40, ax[2]), Y)]
        if s > 0:
            sl_cuts += [occ.cyl(3.4, 15, (p[0], p[1] - 0.5, p[2]), Y) for p in map(np.asarray, d["caliper_lugs"])]
        # internal bore so the slider is a casting, not a bar
        sl_cuts.append(occ.cyl(d["stanchion_d"] / 2 + 0.2, s_top - 120 - (ax[2] + 20), (xs, s * half, ax[2] + 20), Z))
        sl = occ.cut_many(sl, sl_cuts)
        m.add(f"slider_{nm}", sl, "adc12_cast_silver")
        seal = occ.tube(so + 1.5, d["stanchion_d"] / 2, 12, (xs, s * half, s_top), Z)
        m.add(f"dust_seal_{nm}", seal, "rubber_black")
        # spring + damper rod + oil lumped inside the stanchion (hidden): equivalent steel tube + oil column
        oil_h = d["fork_oil_cc_per_leg"] * 1000 / (math.pi * (d["stanchion_d"] / 2 - d["stanchion_wall"]) ** 2)
        ri = d["stanchion_d"] / 2 - d["stanchion_wall"]
        m.add(f"oil_{nm}", occ.cyl(ri - 0.05, oil_h, (xs, s * half, st_bot + 0.05), Z), "fork_oil")
        sp_len = 0 - st_bot - oil_h - 30
        m.add(f"spring_{nm}", occ.tube(ri - 0.6, ri - 2.6, sp_len, (xs, s * half, st_bot + oil_h + 10), Z),
              "steel_spring_red")
    # axle with spacers
    lug_in = half - d["axle_lug_width"] / 2
    axle = occ.cyl(d["axle_d"] / 2, 2 * half + d["axle_lug_width"] + 16, (ax[0], -half - d["axle_lug_width"] / 2 - 8,
                                                                           ax[2]), Y)
    axle = occ.fuse(axle, occ.cyl(11, 7, (ax[0], half + d["axle_lug_width"] / 2, ax[2]), Y))  # head
    m.add("axle", axle, "steel_zinc")
    hub_half = d.get("hub_half_width", 55.0)
    for s in (1, -1):
        y0 = s * hub_half
        m.add(f"spacer_{'left' if s > 0 else 'right'}", occ.tube(9.5, d["axle_d"] / 2 + 0.1, lug_in - hub_half,
                                                                   (ax[0], y0 if s > 0 else -lug_in, ax[2]), Y),
              "steel_zinc")
    m.features.update(axle=ax.tolist(), lug_inner_y=[-lug_in, lug_in], slider_top_z=s_top)
    return m


# ============================================================================================== head bearing


def build_head_bearing(key: str, d: dict) -> PartModel:
    """Angular-contact cup-and-cone race with caged balls; origin at the ball-centre plane, axis z."""
    m = PartModel(key)
    rb = d["ball_d"] / 2
    dp = (d["bore"] + d["od"]) / 2  # pitch diameter
    h = d["height"]
    c = math.radians(d["contact_deg"])
    # cup (outer, above the balls for the lower bearing; we model the generic pair symmetric about z=0)
    cup = occ.revolve_profile([("line", [(d["od"] / 2, -1.0), (d["od"] / 2, h / 2), (dp / 2 + rb * 0.4, h / 2),
                                         (dp / 2 + rb * 0.4, rb * math.sin(c) + 0.6),
                                         (dp / 2 + rb * math.cos(c) - 0.1, 0.4), (d["od"] / 2, -1.0)])], axis=Z)
    cone = occ.revolve_profile([("line", [(d["bore"] / 2, -h / 2), (dp / 2 - rb * 0.4, -h / 2),
                                          (dp / 2 - rb * 0.4, -rb * math.sin(c) - 0.6),
                                          (dp / 2 - rb * math.cos(c) + 0.1, -0.4), (d["bore"] / 2 + 1.0, 1.5),
                                          (d["bore"] / 2, 1.5), (d["bore"] / 2, -h / 2)])], axis=Z)
    m.add("cup", cup, "bearing_steel")
    m.add("cone", cone, "bearing_steel")
    balls = [occ.sphere(rb, (dp / 2 * math.cos(2 * math.pi * i / d["n_balls"]),
                             dp / 2 * math.sin(2 * math.pi * i / d["n_balls"]), 0)) for i in range(d["n_balls"])]
    m.add("balls", occ.compound(balls), "bearing_steel")
    cage = occ.cut_many(occ.tube(dp / 2 + rb * 0.25, dp / 2 - rb * 0.25, rb * 1.2, (0, 0, -rb * 0.6), Z),
                        [occ.sphere(rb + 0.2, (dp / 2 * math.cos(2 * math.pi * i / d["n_balls"]),
                                               dp / 2 * math.sin(2 * math.pi * i / d["n_balls"]), 0))
                         for i in range(d["n_balls"])])
    m.add("cage", cage, "steel_zinc")
    return m


# ============================================================================================== shock


def helix_spring(r_mean: float, wire_d: float, length: float, turns: float, z0: float = 0.0):
    """Coil spring as a swept circle along a helix, with closed (flat) end turns."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
    from OCP.gp import gp_Circ

    n = int(turns * 36)
    pts = []
    active = length - 2 * wire_d
    for i in range(n + 1):
        u = i / n
        th = 2 * math.pi * turns * u
        # closed ends: first/last 0.75 turn at ~zero pitch
        e = 0.75 / turns
        if u < e:
            z = wire_d / 2 + (u / e) * wire_d * 0.5
        elif u > 1 - e:
            z = length - wire_d / 2 - ((1 - u) / e) * wire_d * 0.5
        else:
            z = wire_d + (u - e) / (1 - 2 * e) * (active - 0.0)
        pts.append((r_mean * math.cos(th), r_mean * math.sin(th), z0 + min(max(z, wire_d / 2), length - wire_d / 2)))
    spine = BRepBuilderAPI_MakeWire(occ._bspline_edge(pts)).Wire()
    p0, p1 = np.array(pts[0]), np.array(pts[1])
    t = (p1 - p0) / np.linalg.norm(p1 - p0)
    circ = gp_Circ(occ.ax2(p0, t), wire_d / 2)
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

    prof = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circ).Edge()).Wire()
    ps = BRepOffsetAPI_MakePipeShell(spine)
    ps.SetMode(occ.gp_Dir(0, 0, 1))  # binormal mode keeps the section upright along the helix
    ps.Add(prof)
    ps.Build()
    ps.MakeSolid()
    return ps.Shape()


def build_shock(key: str, d: dict) -> PartModel:
    """Coil-over single-tube shock, body down (lower eye on the swingarm end), optional piggyback reservoir.

    Part frame: origin at the lower eye centre, z to the upper eye (eye_to_eye, fully extended), eye axes along y.
    The spring sits between a threaded preload collar on the body (lower seat) and the top cap; its installed
    length at full extension is spring_free_len - preload_set_mm (the vendor's recommended set-up)."""
    m = PartModel(key)
    L = d["eye_to_eye"]
    eo, ei, ew = d["eye_od"] / 2, d["eye_id"] / 2, d["eye_width"]
    rb = d.get("bush_od", d["eye_id"] + 3.0) / 2  # eye bore = bush (sleeve) OD
    top_seat_z = L - d.get("top_cap_len", 32.0)
    sp_len = d["spring_free_len"] - d.get("preload_set_mm", 0.0)
    z0 = top_seat_z - sp_len  # lower spring seat (preload collar top face)
    body_top = 15 + d["body_len"]
    if not 15 + 10 < z0 < body_top - 6:
        raise ValueError(f"{key}: lower spring seat z {z0:.1f} is off the damper body (15..{body_top})")
    # damper body with the lower eye
    body = occ.fuse_many([occ.cyl(d["body_od"] / 2, d["body_len"], (0, 0, 15), Z),
                          occ.cyl(eo, ew, (0, -ew / 2, 0), Y),
                          occ.box((-eo * 0.7, -ew / 2, 0), (eo * 0.7, ew / 2, 20))])
    r_in = d["body_od"] / 2 - d.get("body_wall", 1.8)
    body = occ.cut_many(body, [occ.cyl(rb, ew + 2, (0, -ew / 2 - 1, 0), Y),
                               occ.cyl(r_in, d["body_len"] - 8, (0, 0, 22), Z)])
    m.add("damper_body", body, "steel_painted_black")
    m.add("damper_oil", occ.cut(occ.cyl(r_in - 0.05, (d["body_len"] - 10) * 0.85, (0, 0, 22.05), Z),
                                occ.cyl(d["rod_d"] / 2 + 0.05, d["body_len"], (0, 0, 22), Z)), "fork_oil")
    res = d.get("reservoir")
    if res:  # piggyback gas reservoir beside the body, joined to the body head by a bridge block
        xr = d["body_od"] / 2 + res["od"] / 2 + res.get("gap", 2.0)
        z_r0 = res.get("z0", 22.0)
        shell = occ.fuse(occ.cyl(res["od"] / 2, res["len"], (xr, 0, z_r0), Z),
                         occ.box((d["body_od"] / 2 - 3, -9, z_r0), (xr, 9, z_r0 + 22)))
        shell = occ.cut(shell, occ.cyl(res["od"] / 2 - 2.0, res["len"] - 6, (xr, 0, z_r0 + 3), Z))
        m.add("reservoir", shell, "aluminium_anodised_gold")
    # rod + top cap + upper eye
    rod_bot = body_top - 5
    rod = occ.cyl(d["rod_d"] / 2, top_seat_z - rod_bot, (0, 0, rod_bot), Z)
    m.add("rod", rod, "steel_chrome")
    top = occ.fuse_many([occ.cyl(d["spring_mean_d"] / 2 + d["spring_wire_d"] / 2 + 2, 10, (0, 0, top_seat_z), Z),
                         occ.cyl(14, 22, (0, 0, top_seat_z + 8), Z),
                         occ.cyl(eo, ew, (0, -ew / 2, L), Y),
                         occ.box((-eo * 0.7, -ew / 2, L - 20), (eo * 0.7, ew / 2, L))])
    top = occ.cut(top, occ.cyl(rb, ew + 2, (0, -ew / 2 - 1, L), Y))
    m.add("top_mount", top, "steel_painted_black")
    # threaded preload collar (lower spring seat) on the body
    r_seat = d["spring_mean_d"] / 2 + d["spring_wire_d"] / 2 + 2
    m.add("preload_collar", occ.tube(r_seat, d["body_od"] / 2 + 0.2, 8, (0, 0, z0 - 8), Z),
          "aluminium_anodised_gold")
    # eye bushes / sleeves
    for z, nm in ((0.0, "lower"), (L, "upper")):
        m.add(f"bush_{nm}", occ.tube(rb, ei, ew, (0, -ew / 2, z), (0, 1, 0)), "rubber_black")
    m.add("spring", helix_spring(d["spring_mean_d"] / 2, d["spring_wire_d"], sp_len, d["spring_turns"], z0),
          "steel_spring_red")
    m.add("bump_stop", occ.tube(d["rod_d"] / 2 + 6, d["rod_d"] / 2, 18, (0, 0, top_seat_z - 18), Z), "rubber_black")
    m.features.update(spring_installed_len=sp_len, spring_seat_lower_z=z0, spring_seat_upper_z=top_seat_z,
                      rod_exposed=top_seat_z - body_top)
    return m


# ============================================================================================== handlebar group


def _bar_path(d: dict, side: int) -> list[np.ndarray]:
    w = d["width"] / 2
    return [np.array(p, float) for p in (
        (0, 0, 0), (-8, side * 45, 18), (-25, side * 80, d["rise"] * 0.85), (-d["sweep"], side * 115, d["rise"]),
        (-d["sweep"], side * w, d["rise"]))]


def build_handlebar(key: str, d: dict) -> PartModel:
    m = PartModel(key)
    ro, ri = d["bar_od"] / 2, d["bar_od"] / 2 - d["bar_wall"]
    bar = None
    for s in (1, -1):
        p = occ.pipe(_bar_path(d, s), ro, ri)
        bar = p if bar is None else occ.fuse(bar, p)
    post = occ.tube(d["post_od"] / 2, 15.2, d["post_len"] + 10, (0, 0, -d["post_len"]), Z)
    clamp = occ.box((-34, -9, -d["post_len"]), (-16, 9, -d["post_len"] + 40))
    # instrument-panel bracket: 3 mm plate with a front upstand (the "I.P." of SP1B008816)
    ip_mount = occ.fuse(occ.box((8, -95, 6), (40, 95, 9)), occ.box((37, -95, 6), (40, 95, 70)))
    body = occ.fuse_many([bar, post, clamp, ip_mount])
    body = occ.cut_many(body, [occ.cyl(15.2, d["post_len"] + 2, (0, 0, -d["post_len"] - 1), Z),
                               occ.box((-36, -1.5, -d["post_len"] - 1), (-14, 1.5, -d["post_len"] + 41)),
                               occ.cyl(5.2, 30, (-25, -15, -d["post_len"] + 20), Y)])
    m.add("bar", body, "steel_painted_black")
    w = d["width"] / 2
    for s, nm in ((1, "grip_left"), (-1, "grip_right")):
        y0 = s * (w - d["grip_len"]) if s > 0 else -w
        g = occ.tube(d["grip_od"] / 2, ro, d["grip_len"], (-d["sweep"], y0, d["rise"]), Y)
        g = occ.fuse(g, occ.cyl(d["grip_od"] / 2 + 1.5, 6, (-d["sweep"], s * w - (6 if s > 0 else 0), d["rise"]), Y))
        if s < 0:  # throttle flange
            g = occ.fuse(g, occ.tube(d["grip_od"] / 2 + 6, ro, 8, (-d["sweep"], -(w - d["grip_len"]) - 8, d["rise"]), Y))
        m.add(nm, g, "grip_rubber")
    return m


def build_switch_housing(key: str, d: dict) -> PartModel:
    """Two-piece clamshell on the bar; part frame origin on the bar axis at the housing centre, y along the bar."""
    m = PartModel(key)
    lx, ly, lz = d["size"]
    shell = occ.fillet_all(occ.box_c((lx, ly, lz), (-4, 0, -2)), 6.0)
    inner = occ.box_c((lx - 6, ly - 6, lz - 6), (-4, 0, -2))
    shell = occ.cut_many(shell, [inner, occ.cyl(d["bar_d"] / 2 + 0.3, ly + 2, (0, -ly / 2 - 1, 0), Y)])
    bar_sleeve = occ.cut(occ.cyl(d["bar_d"] / 2 + 3, ly, (0, -ly / 2, 0), Y), occ.cyl(d["bar_d"] / 2 + 0.3, ly + 2,
                                                                                    (0, -ly / 2 - 1, 0), Y))
    m.add("housing", occ.fuse(shell, bar_sleeve), "abs_black")
    # switch mechanisms, contacts, PCB and wire stubs lumped as one hidden block (no internals visible)
    guts = occ.cut(occ.box_c((lx - 14, ly - 12, lz - 14), (-8, 0, -4)), occ.cyl(d["bar_d"] / 2 + 3.5, ly, (0, -ly / 2, 0), Y))
    m.add("internals", guts, "switch_internals")
    # harness tail (lumped copper + PVC) leaving the housing bottom towards the VCU connector
    m.add("harness_tail", occ.pipe([(-10, 0, -lz / 2 + 2), (-10, 0, -lz / 2 - 60), (-40, 0, -lz / 2 - 250)], 4.0),
          "harness_cable")
    # rocker / push buttons on the rider-facing (rear, -x) face
    btns = []
    for i in range(d["buttons"]):
        z = lz / 2 - 10 - i * (lz - 14) / max(1, d["buttons"] - 1) - 2
        btns.append(occ.fillet_all(occ.box_c((6, 18, 8), (-4 - lx / 2 - 2, 0, z)), 1.5))
    m.add("buttons", occ.compound(btns), "rubber_black")
    return m


def build_master_cylinder(key: str, d: dict) -> PartModel:
    """Axial master cylinder on the bar. Part frame: origin on the bar axis at the clamp centre, bar along y;
    `s` is the outboard sign (-1 right bar). The cylinder lies ahead of (+x) and parallel to the bar, running
    inboard from the lever pivot; reservoir on top; lever ahead of the grip; mirror boss on the clamp top."""
    m = PartModel(key)
    s = -1.0 if d.get("side", "right") == "right" else 1.0
    bd = d["bar_d"] / 2
    xb = bd + 3 + d["body_d"] / 2  # cylinder axis ahead of the bar
    clamp = occ.cyl(bd + 5, 26, (0, -13, 0), Y)
    clamp_cap = occ.box((-bd - 9, -13, -bd - 2), (-bd + 3, 13, bd + 2))
    web = occ.box((0, -13, -12), (xb, 13, 12))
    body = occ.cyl(d["body_d"] / 2, d["body_len"], (xb, s * 12, 0), (0, -s, 0))
    rx, ry, rz = d["reservoir"]
    res = occ.fillet_all(occ.box_c((rx * 0.75, ry, rz), (xb - 2, -s * (d["body_len"] - 16 - ry / 2), d["body_d"] / 2 + rz / 2 - 4)), 3.0)
    boss = occ.cyl(8, 16, (10, 0, 12), Z)
    pivot_boss = occ.cyl(9, 22, (xb + 6, s * 6, -11), Z)
    body = occ.fuse_many([clamp, clamp_cap, web, body, res, boss, pivot_boss])
    body = occ.cut_many(body, [occ.cyl(5.2, 20, (10, 0, 14), Z),  # M10 mirror thread (shown at 10.4 mm)
                               occ.cyl(bd + 0.2, 60, (0, -30, 0), Y),  # bar bore through everything
                               occ.box((-bd - 4, -14, -1), (-bd + 4, 14, 1))])  # clamp split line
    m.add("body", body, "adc12_cast_black")
    m.add("cap", occ.box_c((rx * 0.78, ry + 2, 3), (xb - 2, -s * (d["body_len"] - 16 - ry / 2),
                                                   d["body_d"] / 2 + rz - 2.5)), "abs_black")
    m.add("lever", _lever(d["lever_len"], s, 22.0, 11.0, x0=xb + 8), "aluminium_lever")
    m.add("banjo_bolt", occ.fuse(occ.cyl(5, 26, (xb, -s * (d["body_len"] - 22), 0), (0, 0, -1)),
                                 occ.cyl(8, 8, (xb, -s * (d["body_len"] - 22), -26), Z)), "steel_zinc")
    m.add("brake_switch", occ.box_c((14, 18, 10), (xb, s * 4, -d["body_d"] / 2 - 5)), "abs_black")
    m.add("piston_fluid", occ.cyl(d["bore"] / 2, d["body_len"] - 14, (xb, s * 10, 0), (0, -s, 0)), "steel_zinc")
    m.features["mirror_boss"] = [10.0, 0.0, 28.0]
    return m


def _lever(length: float, s: float, w0: float = 18.0, t0: float = 9.0, x0: float = 30.0):
    """Curved lever blade ahead of the bar running outboard (s = -1 right, +1 left) from its pivot at y = 16 s."""
    pts = []
    for i in range(9):
        u = i / 8
        pts.append((x0 + 12 * math.sin(u * math.pi * 0.9) - 6 * u, s * (14 + u * length), -2 - 10 * u))
    secs = []
    for i, p in enumerate(pts):
        w = w0 - 0.4 * w0 * i / 8
        t = t0 - 0.25 * t0 * i / 8
        x, y, z = p
        secs.append([(x - w / 2, y, z - t / 2), (x + w / 2, y, z - t / 2), (x + w / 2, y, z + t / 2),
                     (x - w / 2, y, z + t / 2)])
    blade = occ.loft(secs)
    pivot = occ.cyl(9, 16, (x0, s * 14, -10), Z)
    return occ.fuse(blade, pivot)


def build_cbs_lever(key: str, d: dict) -> PartModel:
    """Cable lever perch (rear brake + CBS) with parking-brake lock tab; frame as build_master_cylinder."""
    m = PartModel(key)
    s = 1.0 if d.get("side", "left") == "left" else -1.0
    bd = d["bar_d"] / 2
    clamp = occ.cyl(bd + 5, 24, (0, -12, 0), Y)
    clamp_cap = occ.box((-bd - 9, -12, -bd - 2), (-bd + 3, 12, bd + 2))
    perch = occ.box((0, -14, -16), (46, 14, 12))
    boss = occ.cyl(8, 16, (10, 0, 12), Z)
    lock = occ.box((20, -34 if s > 0 else 14, -18), (46, -14 if s > 0 else 34, -10))  # inboard of the perch
    body = occ.cut_many(occ.fuse_many([clamp, clamp_cap, perch, boss, lock]),
                        [occ.cyl(5.2, 20, (10, 0, 14), Z), occ.cyl(bd + 0.2, 60, (0, -30, 0), Y),
                         occ.box((-bd - 4, -13, -1), (-bd + 4, 13, 1))])
    m.add("perch", body, "adc12_cast_black")  # incl. the parking-brake lock tab
    m.add("lever", _lever(d["lever_len"], s, 24.0, 12.0, x0=52.0), "aluminium_lever")
    m.add("brake_switch", occ.box_c((14, 18, 12), (24, -s * 4, -20)), "abs_black")
    m.add("cable_adjuster", occ.cyl(4, 26, (30, -s * 14, -6), (0, -s, 0)), "steel_zinc")
    return m


def build_mirror(key: str, d: dict) -> PartModel:
    """Origin at the base of the M10 thread, z up; the stem leans outboard and back to the oval head."""
    m = PartModel(key)
    s = 1.0 if d["side"] == "left" else -1.0
    lean = math.radians(d["stem_lean_deg"])
    L = d["stem_len"]
    p0 = np.array([0, 0, 0.0])
    p1 = np.array([0, 0, 28.0])
    p2 = p1 + np.array([-0.30 * L * math.cos(lean), s * 0.55 * L * math.sin(lean) + s * 30, 0.70 * L])
    p3 = p2 + np.array([-0.15 * L, s * 0.30 * L, 0.18 * L])
    thread = occ.cyl(d["thread_d"] / 2, 16, (0, 0, -16), Z)
    nut = occ.fillet_all(occ.prism([(9.2 * math.cos(math.radians(60 * i + 30)), 9.2 * math.sin(math.radians(60 * i + 30)))
                                    for i in range(6)], 8, occ.ax2((0, 0, 2), Z)), 0.8)
    stem = occ.pipe([p0, p1, p2, p3], d["stem_d"] / 2)  # solid rod, as on Activa-class mirrors
    m.add("stem", occ.fuse_many([thread, nut, stem]), "steel_chrome")
    hx, hy, hz = d["head"]
    c = p3 + np.array([-hz * 0.3, s * hx * 0.35, hy * 0.2])
    shell = occ.ellipsoid(hz / 2, hx / 2, hy / 2, (0, 0, 0))
    shell = occ.cut_many(shell, [occ.ellipsoid(hz / 2 - 2.2, hx / 2 - 2.2, hy / 2 - 2.2),
                                 occ.box((-hz, -hx, -hy), (-hz * 0.18, hx, hy))])  # hollow, open to the rear
    # tilt the head slightly and place it
    R = occ.rot(Z, -s * 8) @ occ.rot((1, 0, 0), s * 6)
    m.add("head", occ.transform(shell, R, c), "abs_black")
    glass = occ.cut(occ.ellipsoid(hz / 2 - 0.5, hx / 2 - 5, hy / 2 - 5), occ.box((-hz, -hx, -hy), (-hz * 0.18 - 2.5, hx, hy)))
    glass = occ.cut(glass, occ.box((-hz * 0.18, -hx, -hy), (hz, hx, hy)))
    m.add("glass", occ.transform(glass, R, c), "mirror_glass")
    return m


# ============================================================================================== seat


def build_seat(key: str, d: dict) -> PartModel:
    """Origin at the hinge axis (front); the seat runs rearward (-x). Cushion = side-profile prism (x, z)
    intersected with the plan-outline prism (x, y), then filleted; PP pan under it."""
    m = PartModel(key)
    L = d["length"]
    hr, hp = d["height_rider"], d["height_pillion"]
    side = [(10, 0), (10, 30), (-30, 62), (-110, hr - 8), (-250, hr), (-380, hr + 2), (-450, hp - 10),
            (-470, hp), (-620, hp + 2), (-L + 30, hp - 12), (-L, hp - 40), (-L, 0)]
    plan = [(10, d["width_nose"] / 2 * 0.6), (-60, d["width_nose"] / 2), (-250, d["width_rider"] / 2),
            (-420, d["width_rider"] / 2 - 4), (-560, d["width_pillion"] / 2), (-L + 40, d["width_pillion"] / 2 - 10),
            (-L, d["width_pillion"] / 2 - 50)]
    plan_full = plan + [(x, -y) for x, y in plan[::-1]]
    pan_z = d["pan_t"] + 3
    # cushion: smooth loft through rounded cross-sections whose width / height follow the plan / side tables
    sx, sz = np.array([p[0] for p in side[1:-1]]), np.array([p[1] for p in side[1:-1]])
    px, py = np.array([p[0] for p in plan]), np.array([p[1] for p in plan])
    secs = []
    for x in np.linspace(4, -L + 4, 26):
        h = float(np.interp(-x, -sx, sz)) - pan_z
        w = 2 * float(np.interp(-x, -px, py))
        secs.append(_seat_section(x, w, h, pan_z))
    cushion = occ.loft(secs)
    m.add("cushion", cushion, "seat_foam_vinyl")
    pan = occ.common(occ.prism(plan_full, d["pan_t"] + 3, occ.ax2((0, 0, 0), Z, (1, 0, 0))),
                     occ.prism(side, 400, occ.ax2((0, 200, 0), (0, -1, 0), (1, 0, 0))))
    pan = occ.fuse_many([pan] + [occ.box((-90 - 40 * i, -120, -18), (-86 - 40 * i, 120, 0)) for i in range(0)]
                        + [occ.box((-620, -110, -14), (-90, -106, 0)), occ.box((-620, 106, -14), (-90, 110, 0))])
    m.add("pan", pan, "pp_black")
    hs = d["hinge_spacing"] / 2
    hinge = occ.fuse_many([occ.box((-40, -hs - 10, -6), (0, hs + 10, 0)), occ.cyl(6, 2 * hs + 20, (0, -hs - 10, -6), Y)])
    m.add("hinge", hinge, "steel_painted_black")
    striker = occ.pipe([(-L + 50, -12, 0), (-L + 50, -12, -16), (-L + 50, 12, -16), (-L + 50, 12, 0)], 3.0)
    m.add("latch_striker", striker, "steel_zinc")
    return m


def _seat_section(x: float, w: float, h: float, z0: float, n_arc: int = 9) -> list[tuple[float, float, float]]:
    """Closed y-z section at station x: vertical flanks, rounded top corners (radius ~ min(w/3, h/1.6)), with the
    top slightly crowned; same point count at every station so the loft stays smooth."""
    r = max(2.0, min(w / 3, h / 1.6))
    pts = [(x, -w / 2 + 6, z0), (x, w / 2 - 6, z0)]
    for a in np.linspace(0, 90, n_arc):  # right flank -> top, on the +y side
        t = math.radians(a)
        pts.append((x, w / 2 - r + r * math.cos(t), z0 + h - r + r * math.sin(t)))
    for a in np.linspace(90, 180, n_arc):
        t = math.radians(a)
        pts.append((x, -w / 2 + r + r * math.cos(t), z0 + h - r + r * math.sin(t)))
    return pts


# ============================================================================================== stands


def build_side_stand(key: str, d: dict) -> PartModel:
    """Deployed pose: pivot at the origin (axis y), leg pointing `deploy_deg` from forward (x) towards -z,
    splayed outboard (+y) by 12 deg as on the scooter's left side."""
    m = PartModel(key)
    a = math.radians(d["deploy_deg"])
    L = d["length"]
    u = np.array([math.cos(a), 0, -math.sin(a)])
    foot = u * L
    knee = u * (L * 0.55) + np.array([0, 8.0, 0])
    leg = occ.pipe([u * 12, knee, foot - u * 6], d["tube_od"] / 2, d["tube_od"] / 2 - d["tube_wall"])
    boss = occ.tube(d["boss_od"] / 2, d["pivot_d"] / 2 + 0.25, d["boss_w"], (0, -d["boss_w"] / 2, 0), Y)
    fx, fy, fz = d["foot"]
    pad = occ.fillet_all(occ.box_c((fx, fy, fz), foot + np.array([0, 0, -fz / 2 + 1])), 1.5)
    hook = occ.cyl(3.5, 20, (12, -6, -30), Y)
    tab = occ.box((-6, -18, 6), (6, -14, 22))
    m.add("stand", occ.fuse_many([leg, boss, pad, hook, tab]), "steel_painted_black")
    m.features["foot"] = (foot + np.array([0, 0, -fz])).tolist()
    return m


def build_centre_stand(key: str, d: dict) -> PartModel:
    """Deployed pose (legs vertical-ish): pivot axis y through the origin, feet on the ground below."""
    m = PartModel(key)
    ro, ri = d["tube_od"] / 2, d["tube_od"] / 2 - d["tube_wall"]
    ps, fw, L = d["pivot_spacing"] / 2, d["foot_width"] / 2, d["leg_len"]
    fx, fy, fz = d["foot_pad"]
    parts = []
    for s in (1, -1):
        parts.append(occ.pipe([(0, s * ps, 0), (-8, s * (ps + 4), -L * 0.45), (-20, s * (fw - 10), -(L - fz - ro))],
                              ro, ri))
        parts.append(occ.tube(ro + 3, d["pivot_d"] / 2 + 0.25, 20, (0, s * ps - 10, 0), Y))
        parts.append(occ.fillet_all(occ.box_c((fx, fy, fz), (-20, s * (fw - 10), -(L - fz / 2))), 1.0))
    parts.append(occ.pipe([(-12, -(ps + 2), -L * 0.6), (-12, ps + 2, -L * 0.6)], ro * 0.9, ri * 0.9))
    parts.append(occ.pipe([(-16, fw - 30, -L * 0.8), (40, fw + 20, -L * 0.6)], ro * 0.8))  # lift pedal arm
    parts.append(occ.box((30, fw + 10, -L * 0.6 - 4), (60, fw + 40, -L * 0.6 + 2)))
    m.add("stand", occ.fuse_many(parts), "steel_painted_black")
    m.add("pivot_pin", occ.cyl(d["pivot_d"] / 2, 2 * ps + 26, (0, -ps - 13, 0), Y), "steel_zinc")
    m.add("feet_rubber", occ.compound([occ.box_c((fx * 0.8, fy * 0.8, 2), (-20, s * (fw - 10), -L + 1))
                                       for s in (1, -1)]), "rubber_black")
    return m
