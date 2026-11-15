"""Symbolic kinematics of the two-wheeler and code generation.

The model is a tree of rigid bodies derived with ``sympy.physics.mechanics``:

    N (ground) -> C chassis (x, y, z, yaw, roll, pitch; Euler sequence Z-X-Y, z up, x forward, y left)
       C -> F  front frame (steering head): two lumped frame compliances (phase 1, Sharp 1971 / Cossalter 2006
               style), ``twist`` about an axis in the plane of symmetry at angle tw_b above the x axis through
               (tw_x, tw_z), then ``bend`` about an axis tilted bd_b back from vertical through (bd_x, bd_z).
               Both are zero at the reference; locked (or infinitely stiff) they reproduce the rigid frame.
       F -> S  steered front assembly (rotation ``steer`` about the steer axis, tilted back by the rake)
       S -> L  fork lower / sliders (translation ``fork`` along the steer axis, positive = compression)
       L -> FW front wheel (relative spin ``spin_f`` about the axle)
       C -> W  swingarm with motor + gearbox (rotation ``swing`` about the pivot's y axis, positive = wheel up)
       W -> RW rear wheel (relative spin ``spin_r``)
       W -> RT motor rotor (spin ``G * spin_r``: the gearbox is a kinematic coupling, not a DOF)
       C -> H  rider upper body (head, trunk above the pelvis, arms) on a 2-DOF hip joint at the seat H-point:
               ``lean`` about the chassis x axis (+ = to the right, like roll), then ``hunch`` about the body's own
               y axis (+ = forward / nose-down, like pitch).  Pelvis and legs stay on the chassis.

Generalized speeds are u = dq/dt.  For every body we generate the CoM position, the body rotation matrix, the
partial velocities (Kane's v_r and w_r, i.e. the Jacobians Jv in N and Jw in body axes) and the velocity-dependent
accelerations (Jv_dot u, Jw_dot u).  ``multibody.py`` assembles Kane's equations
    sum_b  Jv_b^T (F_b - m a_b) + Jw_b^T (T_b - I alpha_b - w x I w) = 0
numerically from these, so the generated code only has to carry kinematics (fast to derive, cse-compressed).

Run ``python -m rea_hardware.vehicle.dynamics.codegen`` to regenerate ``_kin_gen.py``.
"""

from __future__ import annotations

import time
from pathlib import Path

import sympy as sm
import sympy.physics.mechanics as me
from sympy.printing.pycode import PythonCodePrinter

Q_NAMES = ["x", "y", "z", "yaw", "roll", "pitch", "steer", "fork", "swing", "spin_f", "spin_r", "lean", "hunch",
           "twist", "bend"]
# Bodies carried by the parameter model (model/__init__.py builds masses for these, rider merged into chassis) ...
BODY_NAMES = ["chassis", "steer", "forklow", "fwheel", "swingarm", "rwheel", "rotor"]
# ... and every body the kinematics generates: the rider's upper body is split off the chassis by multibody.py
ALL_BODIES = BODY_NAMES + ["rider"]
# Kinematic parameter vector (all lengths in chassis axes at the reference configuration q = 0).
P_NAMES = [
    "rake",  # steer-axis tilt from vertical [rad]
    "ax", "az",  # a point A on the steer axis
    "fa_x", "fa_z",  # front axle relative to A
    "sc_x", "sc_y", "sc_z",  # steered-assembly CoM relative to A
    "lc_x", "lc_y", "lc_z",  # fork-lower CoM relative to A
    "px", "pz",  # swingarm pivot
    "ra_x", "ra_z",  # rear axle relative to pivot
    "wc_x", "wc_y", "wc_z",  # swingarm CoM relative to pivot
    "ro_x", "ro_z",  # motor rotor axis relative to pivot
    "gear",  # rotor speed / wheel speed
    "cc_x", "cc_y", "cc_z",  # chassis CoM relative to the chassis origin
    "tw_x", "tw_z", "tw_b",  # frame twist axis: a point (y = 0) and its angle above the chassis x axis [rad]
    "bd_x", "bd_z", "bd_b",  # frame bend axis: a point (y = 0) and its tilt back from the chassis z axis [rad]
]
# Rider upper-body parameters, appended to P_NAMES by multibody.py (the parameter model does not know them)
P_RIDER = [
    "hx", "hz",  # hip joint (seat H-point) in chassis coordinates
    "ub_x", "ub_z",  # upper-body CoM relative to the hip in the rider frame at lean = hunch = 0
]
NQ = len(Q_NAMES)
NB = len(ALL_BODIES)
BLOCK = 3 + 9 + 3 * NQ + 3 + 3 * NQ + 3  # r, R, Jv, av, Jw, aw


def derive():
    t = me.dynamicsymbols._t
    q = me.dynamicsymbols(" ".join(Q_NAMES))
    qd = [qi.diff(t) for qi in q]
    PN = P_NAMES + P_RIDER
    p = dict(zip(PN, sm.symbols(" ".join(PN)), strict=True))
    x, y, z, yaw, roll, pitch, steer, fork, swing, spin_f, spin_r, lean, hunch, twist, bend = q

    N = me.ReferenceFrame("N")
    C = me.ReferenceFrame("C")
    C.orient_body_fixed(N, (yaw, roll, pitch), "ZXY")
    F1 = me.ReferenceFrame("F1")
    F1.orient_axis(C, sm.cos(p["tw_b"]) * C.x + sm.sin(p["tw_b"]) * C.z, twist)
    F = me.ReferenceFrame("F")
    F.orient_axis(F1, -sm.sin(p["bd_b"]) * F1.x + sm.cos(p["bd_b"]) * F1.z, bend)
    es = -sm.sin(p["rake"]) * F.x + sm.cos(p["rake"]) * F.z  # steer axis (in the front frame), pointing up
    S = me.ReferenceFrame("S")
    S.orient_axis(F, es, steer)
    FW = me.ReferenceFrame("FW")
    FW.orient_axis(S, S.y, spin_f)
    W = me.ReferenceFrame("W")
    W.orient_axis(C, C.y, swing)
    RW = me.ReferenceFrame("RW")
    RW.orient_axis(W, W.y, spin_r)
    RT = me.ReferenceFrame("RT")
    RT.orient_axis(W, W.y, p["gear"] * spin_r)
    H = me.ReferenceFrame("H")
    H.orient_body_fixed(C, (lean, hunch, 0), "XYZ")

    O = me.Point("O")  # noqa: E741
    Co = me.Point("Co")
    Co.set_pos(O, x * N.x + y * N.y + z * N.z)
    Tw = Co.locatenew("Tw", p["tw_x"] * C.x + p["tw_z"] * C.z)
    Bd = Tw.locatenew("Bd", (p["bd_x"] - p["tw_x"]) * F1.x + (p["bd_z"] - p["tw_z"]) * F1.z)
    A = Bd.locatenew("A", (p["ax"] - p["bd_x"]) * F.x + (p["az"] - p["bd_z"]) * F.z)
    es_S = -sm.sin(p["rake"]) * S.x + sm.cos(p["rake"]) * S.z  # same axis, expressed in S
    coms = {
        "chassis": Co.locatenew("cc", p["cc_x"] * C.x + p["cc_y"] * C.y + p["cc_z"] * C.z),
        "steer": A.locatenew("sc", p["sc_x"] * S.x + p["sc_y"] * S.y + p["sc_z"] * S.z),
        "forklow": A.locatenew("lc", p["lc_x"] * S.x + p["lc_y"] * S.y + p["lc_z"] * S.z + fork * es_S),
        "fwheel": A.locatenew("fa", p["fa_x"] * S.x + p["fa_z"] * S.z + fork * es_S),
    }
    P = Co.locatenew("P", p["px"] * C.x + p["pz"] * C.z)
    coms["swingarm"] = P.locatenew("wc", p["wc_x"] * W.x + p["wc_y"] * W.y + p["wc_z"] * W.z)
    coms["rwheel"] = P.locatenew("ra", p["ra_x"] * W.x + p["ra_z"] * W.z)
    coms["rotor"] = P.locatenew("ro", p["ro_x"] * W.x + p["ro_z"] * W.z)
    hip = Co.locatenew("hip", p["hx"] * C.x + p["hz"] * C.z)
    coms["rider"] = hip.locatenew("ub", p["ub_x"] * H.x + p["ub_z"] * H.z)
    frames = {"chassis": C, "steer": S, "forklow": S, "fwheel": FW, "swingarm": W, "rwheel": RW, "rotor": RT,
              "rider": H}

    # plain symbols for codegen
    qs = sm.symbols(f"q0:{NQ}")
    us = sm.symbols(f"u0:{NQ}")
    sub_d = dict(zip(qd, us, strict=True))
    sub_q = dict(zip(q, qs, strict=True))

    def plain(e):
        return e.subs(sub_d).subs(sub_q)

    qv = sm.Matrix(qs)
    uv = sm.Matrix(us)
    out = []
    for b in ALL_BODIES:
        fr = frames[b]
        r = plain(coms[b].pos_from(O).to_matrix(N))
        R = plain(N.dcm(fr))  # columns: body axes in N
        Jv = r.jacobian(qv)
        av = (Jv * uv).jacobian(qv) * uv
        w = plain(fr.ang_vel_in(N).to_matrix(fr))
        Jw = w.jacobian(uv)
        aw = w.jacobian(qv) * uv
        for blk in (r, R, Jv, av, Jw, aw):
            out.extend(list(blk))
    assert len(out) == NB * BLOCK
    return out, qs, us, [p[n] for n in PN]


def generate(path: Path | None = None) -> Path:
    t0 = time.time()
    exprs, qs, us, ps = derive()
    reps, red = sm.cse(exprs, optimizations="basic")
    printer = PythonCodePrinter({"fully_qualified_modules": False, })
    lines = [
        '"""Generated by rea_hardware.vehicle.dynamics.codegen -- do not edit."""',
        "# ruff: noqa",
        "from math import sin, cos, sqrt",
        "import numpy as np",
        "",
        f"NQ = {NQ}",
        f"NB = {NB}",
        f"BLOCK = {BLOCK}",
        "",
        "def kin(q, u, p):",
        "    " + ", ".join(str(s) for s in qs) + ", = q",
        "    " + ", ".join(str(s) for s in us) + ", = u",
        "    " + ", ".join(str(s) for s in ps) + ", = p",
    ]
    for sym, e in reps:
        lines.append(f"    {sym} = {printer.doprint(e)}")
    lines.append("    return np.array([")
    for e in red:
        lines.append(f"        {printer.doprint(e)},")
    lines.append("    ])")
    path = path or Path(__file__).with_name("_kin_gen.py")
    path.write_text("\n".join(lines) + "\n")
    print(f"generated {path} ({len(reps)} cse terms, {len(red)} outputs) in {time.time() - t0:.1f} s")
    return path


if __name__ == "__main__":
    generate()
