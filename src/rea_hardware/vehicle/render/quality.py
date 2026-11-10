"""Visual quality gate: machine checks on sampled frames + a checklist the film critic grades.

Machine checks (per sampled frame, aggregated):
  Q1 vehicle_present     - wheels, seat and handlebar project inside the 3D viewport
  Q2 dummy_present       - rider head and pelvis project inside the viewport (skipped in the onboard view)
  Q3 no_interpenetration - no tyre deeper into the road than its physical deflection + 15 mm; chassis parts above
                           the road; dummy pelvis not through the seat; feet not through the floorboard
  Q4 camera_frames       - vehicle centre inside the middle 80 % of the viewport and the vehicle 12-85 % of its height
  Q5 telemetry_readable  - panel >= 560 px wide, tick labels >= 13 px, at most 5 plots (>= 150 px each)
Critic items (graded by looking at the stills, not computable): realism of materials / lighting vs the structure
stills, motion reads correctly (wheels spin, suspension moves, rider leans), overlays explain the result, no visual
glitches (flicker, popping, z-fighting).
"""

from __future__ import annotations

import json

import numpy as np

CRITIC_ITEMS = [
    "C1 looks like an engineering tool (BikeSim/Adams class), polish comparable to the structure stills",
    "C2 real vehicle and crash-test dummy, correct proportions, PBR materials and shadows read clearly",
    "C3 motion reads: wheels spin with visible tread / rotor holes, fork slides, shock and spring compress, "
    "swingarm pivots, steering turns, rider leans / nods",
    "C4 overlays explain the result (force arrows, friction circles, bars, captions) without clutter",
    "C5 no glitches: flicker, popping, z-fighting, camera jumps, labels off screen",
]


def capsules(J):
    """Dummy body as capsules (name, p0, p1, radius), slightly inside the drawn shells."""
    out = [("pelvis", J["MIDH"] - 0.02 * J["up_c"], J["MIDH"] + 0.10 * J["up_c"], 0.095),
           ("chest", J["XYPH"], J["CERV"] - 0.03 * J["up_r"], 0.11),
           ("head", J["NECK_TOP"] + 0.05 * J["up_r"], J["NECK_TOP"] + 0.17 * J["up_r"], 0.085)]
    for s in ("L", "R"):
        out += [(f"thigh_{s}", J[f"HIP_{s}"], J[f"KNEE_{s}"], 0.06), (f"shank_{s}", J[f"KNEE_{s}"], J[f"ANK_{s}"], 0.042),
                (f"upper_arm_{s}", J[f"SH_{s}"], J[f"EL_{s}"], 0.038), (f"forearm_{s}", J[f"EL_{s}"], J[f"WR_{s}"], 0.03)]
    return out


def _seg_dist(p0, p1, q0, q1, n=12):
    """Approximate min distance between two segments (dense sampling; segments are short)."""
    a = p0 + np.linspace(0, 1, n)[:, None] * (p1 - p0)
    b = q0 + np.linspace(0, 1, n)[:, None] * (q1 - q0)
    return float(np.sqrt(((a[:, None, :] - b[None, :, :]) ** 2).sum(-1)).min())


def dummy_overlaps(Jr, Jp, tol=0.01):
    """Rider vs pillion capsule overlaps (the pillion's hands on the rider's waist are intended contact)."""
    bad = []
    for n1, a0, a1, r1 in capsules(Jr):
        for n2, b0, b1, r2 in capsules(Jp):
            if n2.startswith("forearm") and n1 in ("pelvis", "chest"):
                continue
            d = _seg_dist(a0, a1, b0, b1)
            if d < r1 + r2 - tol:
                bad.append(f"rider {n1} / pillion {n2} overlap {1000 * (r1 + r2 - d):.0f} mm")
    return bad


def vehicle_overlaps(R, i, J, who, tol=0.02):
    """Vehicle surface points (chassis + steered parts) inside a dummy capsule by more than ``tol``.  Seat cushion
    under the pelvis / thighs (foam compresses) and the bars / levers in the hands are expected contact."""
    from scipy.spatial import cKDTree

    rp = R.rp
    key = ("vpts", i)
    if getattr(R, "_vpts_key", None) != key:
        pts, tags = [], []
        for p in R.geom.parts:
            if p.body not in ("chassis", "steer") or p.group == "panel" or p.mesh is None:
                continue
            M = rp.matrix(p.body, i)
            P = np.asarray(p.mesh.points)[:: max(1, p.mesh.n_points // 4000)]
            pts.append(P @ M[:3, :3].T + M[:3, 3])
            tags += [p.role] * len(P)
        R._vpts = (cKDTree(np.vstack(pts)), np.array(tags))
        R._vpts_key = key
    tree, tags = R._vpts
    bad = []
    for n, p0, p1, r in capsules(J):
        allowed = {"seat"} if n.startswith(("pelvis", "thigh")) else set()
        if n.startswith(("forearm", "upper_arm")):
            allowed |= {"handlebar", "front_master_cylinder", "cbs_lever", "switch_left", "switch_right", "grip"}
        hits = set()
        for s in np.linspace(0, 1, 10):
            c = p0 + s * (p1 - p0)
            for k in tree.query_ball_point(c, r - tol):
                if tags[k] not in allowed:
                    hits.add(tags[k])
        if hits:
            bad.append(f"{who} {n} inside {sorted(hits)}")
    return bad


def _in_view(px, W, H, margin=0.0):
    return px is not None and margin * W <= px[0] <= (1 - margin) * W and margin * H <= px[1] <= (1 - margin) * H


def check_frame(R, tt, i, shot):
    rp = R.rp
    W, H = R.W3, R.H
    g = R.geom
    Mc = rp.matrix("chassis", i)
    Ms = rp.matrix("steer", i)
    pts = {
        "front_axle": rp.matrix("fwheel", i)[:3, 3] + rp.matrix("fwheel", i)[:3, :3] @ rp.hp["front_axle"],
        "rear_axle": rp.matrix("rwheel", i)[:3, 3] + rp.matrix("rwheel", i)[:3, :3] @ rp.hp["rear_axle"],
        "seat": Mc[:3, :3] @ rp.hp["seat"] + Mc[:3, 3],
        "grip": Ms[:3, :3] @ g.points["grip_L"] + Ms[:3, 3],
    }
    px = {k: R.project(v) for k, v in pts.items()}
    onboard = shot.kind == "onboard"
    vis = [_in_view(p, W, H) for p in px.values()]
    q1 = onboard or all(vis)
    J = R.main.get("joints", {}).get("rider")
    q2 = True
    pen = []
    if J:
        Jw, Ms_ = J
        head = Ms_["head"][:3, 3] + Ms_["head"][:3, 2] * 0.12
        pelvis = Jw["MIDH"]
        q2 = onboard or (_in_view(R.project(head), W, H) and _in_view(R.project(pelvis), W, H))
        # pelvis (H-point) above the seat cushion; ankles above the floorboard
        seat_top_w = (Mc[:3, :3] @ np.array([rp.hp["seat"][0], 0, g.points["seat_top"]]) + Mc[:3, 3])[2]
        if pelvis[2] < seat_top_w + 0.03:
            pen.append(f"pelvis through seat by {1000 * (seat_top_w + 0.03 - pelvis[2]):.0f} mm")
        for s in ("L", "R"):  # ankle height above the floorboard, in chassis coordinates
            a_c = Mc[:3, :3].T @ (Jw[f"ANK_{s}"] - Mc[:3, 3])
            if a_c[2] < g.points["floor_z"] + 0.03:
                pen.append(f"ankle {s} below floor")
    # dummies vs each other and vs the vehicle
    jall = R.main.get("joints", {})
    if "rider" in jall and "pillion" in jall:
        pen += dummy_overlaps(jall["rider"][0], jall["pillion"][0])
    for who, (Jw_, _) in jall.items():
        pen += vehicle_overlaps(R, i, Jw_, who)
    # tyres vs road: lowest point of the round-crown tyre at its camber; allowed = physical deflection + 15 mm
    for w in ("front", "rear"):
        Mw = rp.matrix("fwheel" if w == "front" else "rwheel", i)
        c = pts[f"{w}_axle"]
        Rw = rp.model["wheels"][w]["radius"]
        rho = rp.model["wheels"][w]["crown_radius"]
        a = Mw[:3, 1]
        nz = np.array([0.0, 0.0, 1.0])
        dn = nz - (nz @ a) * a
        low = c - (Rw - rho) * dn / max(np.linalg.norm(dn), 1e-9) - rho * nz
        road = float(R.scene.height(np.array([low[0]]))[0])
        depth = road - low[2]
        allowed = max(rp.ch[f"{w}_pen"][i], 0.0) + 0.015
        if depth > allowed:
            pen.append(f"{w} tyre {1000 * depth:.0f} mm into the road (allowed {1000 * allowed:.0f})")
    # chassis underside (pack bottom, floor, stand) above the road
    for p in ([0.65, 0.17, 0.237], [0.65, -0.17, 0.237], [0.45, 0.0, 0.237], [0.85, 0.0, 0.237]):
        pw = Mc[:3, :3] @ np.array(p) + Mc[:3, 3]
        if pw[2] < float(R.scene.height(np.array([pw[0]]))[0]) - 0.002:
            pen.append(f"chassis point {p} below the road")
    q3 = not pen
    # framing
    cx = [p for p in px.values() if p is not None]
    if cx and not onboard:
        xs, ys = np.array([p[0] for p in cx]), np.array([p[1] for p in cx])
        ctr = (xs.mean() / W, ys.mean() / H)
        size = (max(ys.max(), (R.project(pts["seat"] + [0, 0, 0.9]) or (0, ys.min()))[1]) - ys.min()) / H
        top = R.project(pts["seat"] + np.array([0, 0, 0.9]))
        hgt = (max(ys.max(), top[1] if top else ys.max()) - min(ys.min(), top[1] if top else ys.min())) / H
        q4 = 0.1 <= ctr[0] <= 0.9 and 0.1 <= ctr[1] <= 0.9 and 0.12 <= max(hgt, size) <= 0.85
    else:
        q4, hgt, ctr = True, None, None
    return {"t": float(tt), "shot": shot.kind, "Q1": bool(q1), "Q2": bool(q2), "Q3": bool(q3), "Q4": bool(q4),
            "penetrations": pen, "vehicle_height_frac": hgt, "centre": ctr}


def summarise(R, rows, cfg, mp4, stills):
    tel = cfg.telemetry
    n_plots = len(tel.plots)
    panel_ok = R.WP >= 560 and tel.font_px >= 13 and n_plots <= 5 and (R.H * 0.7 / max(n_plots, 1)) >= 150
    rep = {"video": str(mp4), "frames_checked": len(rows), "stills": stills, "sources": R.geom.sources}
    for q, name in (("Q1", "vehicle_present"), ("Q2", "dummy_present"), ("Q3", "no_interpenetration"),
                    ("Q4", "camera_frames_action")):
        bad = [r for r in rows if not r[q]]
        rep[f"{q}_{name}"] = {"pass": not bad, "failed_frames": [(r["t"], r["shot"], r["penetrations"]) if q == "Q3"
                                                                 else (r["t"], r["shot"]) for r in bad][:8]}
    rep["Q5_telemetry_readable"] = {"pass": bool(panel_ok), "panel_px": [R.WP, R.H], "font_px": tel.font_px,
                                    "plots": n_plots}
    rep["machine_pass"] = all(v["pass"] for k, v in rep.items() if k.startswith("Q"))
    rep["critic_checklist"] = {c: None for c in CRITIC_ITEMS}
    p = mp4.with_suffix(".quality.json")
    p.write_text(json.dumps(rep, indent=2, default=str))
    md = [f"# Render quality: {mp4.name}", "", f"Machine checks ({len(rows)} sampled frames):", ""]
    for k, v in rep.items():
        if k.startswith("Q"):
            md.append(f"- [{'x' if v['pass'] else ' '}] {k}" + ("" if v["pass"] else f": {v.get('failed_frames')}"))
    md += ["", "Critic (grade from the stills and the video):", ""] + [f"- [ ] {c}" for c in CRITIC_ITEMS]
    md += ["", "Stills:", ""] + [f"- {s}" for s in stills]
    mp4.with_suffix(".quality.md").write_text("\n".join(md) + "\n")
    return rep
