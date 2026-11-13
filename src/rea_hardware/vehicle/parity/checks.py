"""Measured parity checks: our vehicle's facts (model_geom.gather, or a stub dict) against the reference.

Every check states its target, its tolerance and where both come from.  Source keys:

* ``spec``      public-source-spec.md (Ather's published Konarc S figures; DESIGN.md section 3 baseline)
* ``S1``        DESIGN.md section 6, S1 Dimensions pass marks (wheelbase / seat +-10 mm, clearance >= 160 mm)
* ``parity``    DESIGN.md section 11, "10 Nov, reference parity" (vertical shock above the axle, EL frame, pack)
* ``images``    the reference images (walk-around frame numbers, the owner's EL side render)
* ``rea``       a tolerance chosen here (the reason is given in the check)

A check is PASS, FAIL or SKIP (cannot be measured yet; never a failure).  The member checks read the welded
frame's centre-lines, so they work for any frame definition, not just member names.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from .model_geom import angle_from_vertical_deg

SPEC = "public-source-spec.md (Ather official)"
S1 = "DESIGN.md s6 S1"
PARITY = "DESIGN.md s11 reference parity (10 Nov)"
IMAGES = "reference images"


@dataclass
class Check:
    id: str
    item: str  # what a DESIGN.md section 12 row would name to excuse it
    title: str
    status: str  # PASS / FAIL / SKIP
    value: object = None
    target: object = None
    tolerance: str = ""
    unit: str = ""
    source: str = ""  # where the target comes from
    tolerance_source: str = ""
    detail: str = ""
    views: list = field(default_factory=list)  # reference views where the item is visible

    def as_dict(self):
        d = asdict(self)
        if isinstance(d["value"], float):
            d["value"] = round(d["value"], 4)
        return d


def _c(id, item, title, ok, value, target, tol, unit, source, tsource, detail="", views=(), skip=False):
    status = "SKIP" if skip else ("PASS" if ok else "FAIL")
    return Check(id, item, title, status, value, target, tol, unit, source, tsource, detail, list(views))


# ----------------------------------------------------------------------------------------- member geometry
def _sample(members, step=0.01):
    """(points (N, 3), member index (N,)) along every member polyline."""
    P, idx = [], []
    for k, m in enumerate(members):
        pts = np.asarray(m["pts"], float)
        for a, b in zip(pts[:-1], pts[1:], strict=True):
            n = max(2, int(np.linalg.norm(b - a) / step) + 1)
            t = np.linspace(0, 1, n)[:, None]
            P.append(a + t * (b - a))
            idx.append(np.full(n, k))
    if not P:
        return np.zeros((0, 3)), np.zeros(0, int)
    return np.vstack(P), np.concatenate(idx)


def _seg_dist(p, a, b):
    p, a, b = (np.asarray(x, float) for x in (p, a, b))
    ab = b - a
    t = np.clip(((p - a) @ ab) / max(ab @ ab, 1e-12), 0, 1)
    return float(np.linalg.norm(p - (a + t * ab)))


def _ends(m):
    pts = np.asarray(m["pts"], float)
    return pts[0], pts[-1]


def el_arrangement(facts: dict, members: list | None = None) -> dict:
    """Find the EL-layout members in a frame (see DESIGN.md s11): down tube(s), floor rails, seat hoop, rear riser,
    tail subframe, floor-bay webs.  Returns indices and measures for the checks and for drawing."""
    members = facts.get("members", []) if members is None else members
    out = {"down_tubes": [], "rails": {}, "hoops": [], "risers": [], "webs": [], "tail_pts": np.zeros((0, 3)),
           "tail_od": []}
    if not members:
        return out
    floor = float(facts.get("floor_z", 0.35))
    ht = [np.asarray(p, float) for p in facts["head_tube"]]
    pivot_x = float(facts.get("pivot", [0.40, 0, 0.25])[0])
    pack = facts.get("pack")
    px0, px1 = (pack["bbox"][0][0], pack["bbox"][1][0]) if pack else (pivot_x + 0.1, ht[0][0] - 0.15)
    ptop = pack["top_face_z"] if pack else floor
    head_ids = set()
    for k, m in enumerate(members):
        a, b = _ends(m)
        da, db = _seg_dist(a, *ht), _seg_dist(b, *ht)
        if min(da, db) < 0.06 and m.get("base") != "head_tube" and m["name"] != "head_tube":
            head_ids.add(k)
            low = b if da < db else a
            zmin = float(np.asarray(m["pts"])[:, 2].min())
            if min(low[2], zmin) <= floor + 0.05:
                out["down_tubes"].append(k)
    # floor rails: low, mostly longitudinal segments, per side
    for side, sg in (("L", 1), ("R", -1)):
        xs, ys, ods, ids = [], [], [], set()
        for k, m in enumerate(members):
            if k in head_ids:
                continue
            pts = np.asarray(m["pts"], float)
            for a, b in zip(pts[:-1], pts[1:], strict=True):
                d = b - a
                if max(a[2], b[2]) > floor + 0.03 or abs(d[0]) < 2 * max(abs(d[1]), abs(d[2]), 1e-9):
                    continue
                if sg * a[1] < 0.03 or sg * b[1] < 0.03:
                    continue
                xs += [a[0], b[0]]
                ys += [abs(a[1]), abs(b[1])]
                ods.append(m["od_mm"])
                ids.add(k)
        if xs:
            out["rails"][side] = {"x": [min(xs), max(xs)], "span": max(xs) - min(xs),
                                  "inner_y": min(ys) - 0.5e-3 * max(ods), "members": sorted(ids),
                                  "od_mm": max(ods)}
    # tail subframe: frame behind the swingarm pivot, above 0.5 m
    P, ids_ = _sample(members)
    tail = (P[:, 0] <= pivot_x) & (P[:, 2] >= 0.50)
    out["tail_pts"] = P[tail]
    out["tail_od"] = [members[i]["od_mm"] for i in ids_[tail]]
    # seat hoop over the battery: a cross member high above the pack, legs down to the floor
    for k, m in enumerate(members):
        pts = np.asarray(m["pts"], float)
        if np.ptp(pts[:, 1]) < 0.15 or pts[:, 1].min() > 0 or pts[:, 1].max() < 0:
            continue
        hi = pts[pts[:, 2] >= ptop + 0.10]
        if not len(hi) or not ((hi[:, 0] >= px0 - 0.10) & (hi[:, 0] <= px1)).any():
            continue
        legs = 0
        for e in (pts[0], pts[-1]):
            if e[2] <= floor + 0.05:
                legs += 1
                continue
            for j, n in enumerate(members):
                if j == k:
                    continue
                a, b = _ends(n)
                near, far = (a, b) if np.linalg.norm(a - e) < np.linalg.norm(b - e) else (b, a)
                if np.linalg.norm(near - e) < 0.05 and min(far[2], np.asarray(n["pts"])[:, 2].min()) <= floor + 0.05:
                    legs += 1
                    break
        if legs >= 2:
            out["hoops"].append(k)
    # rear riser: from the floor at the back of the bay, up and rearward into the tail subframe
    for k, m in enumerate(members):
        a, b = _ends(m)
        lo_, hi_ = (a, b) if a[2] < b[2] else (b, a)
        if lo_[2] <= floor + 0.08 and hi_[2] >= 0.55 and hi_[0] < lo_[0] - 0.05 and lo_[0] <= px0 + 0.10:
            if len(out["tail_pts"]) and np.linalg.norm(out["tail_pts"] - hi_, axis=1).min() < 0.06:
                out["risers"].append(k)
    # floor-bay webs: inclined members inside the bay between the floor rails and the floorboard
    for k, m in enumerate(members):
        if k in head_ids:
            continue
        a, b = _ends(m)
        d = b - a
        inside = all(px0 - 0.05 <= e[0] <= px1 + 0.05 and e[2] <= floor + 0.05 for e in (a, b))
        if inside and abs(d[2]) >= 0.06 and abs(d[0]) >= 0.06:
            out["webs"].append(k)
    return out


# ----------------------------------------------------------------------------------------- shock helpers
def _motion_ratio(pivot, top, lower, axle, travel=0.1) -> float | None:
    from ..model.hardpoints import ShockGeometry

    try:
        return float(ShockGeometry(pivot, top, lower, axle).summary(travel)["mean_motion_ratio"])
    except Exception:  # noqa: BLE001
        return None


def _shock_checks(facts, tag, sh, members) -> list[Check]:
    out = []
    axle = np.asarray(facts["wheels"]["rear"]["centre"], float)
    top, low = np.asarray(sh["top"], float), np.asarray(sh["lower"], float)
    views = ["chassis_side_render", "wa08", "wa09", "wa03"]
    ang = angle_from_vertical_deg(top, low)
    out.append(_c(f"rear_shock_angle_{tag}", "Rear shock layout", f"Rear shock angle from vertical ({tag})",
                  ang <= 20.0, ang, 0.0, "<= 20 deg", "deg", f"{PARITY}; {IMAGES} wa08/wa09, side render",
                  "parity brief: within 20 deg of vertical",
                  f"eyes top {np.round(top * 1e3).tolist()} / lower {np.round(low * 1e3).tolist()} mm "
                  f"({sh.get('source', '')})", views))
    dx = float(low[0] - axle[0])
    out.append(_c(f"rear_shock_lower_eye_{tag}", "Rear shock layout", f"Shock lower eye over the rear axle ({tag})",
                  abs(dx) <= 0.060, dx * 1e3, 0.0, "+-60 mm of the axle x", "mm", f"{PARITY} (lower eye just behind "
                  "the axle on the swingarm end)", "parity brief: +-60 mm", f"lower eye x {low[0] * 1e3:.0f} mm, "
                  f"axle x {axle[0] * 1e3:.0f} mm", views))
    arr = el_arrangement(facts, members)
    tp = arr["tail_pts"]
    if len(tp):
        d = np.linalg.norm(tp - top, axis=1)
        i = int(np.argmin(d))
        dist = float(d[i] - 0.5e-3 * arr["tail_od"][i])
        ok = dist <= 0.060
        det = f"top eye {np.round(top * 1e3).tolist()} mm; nearest tail-subframe tube surface {dist * 1e3:.0f} mm"
    else:
        dist, ok, det = None, False, "no tail subframe (frame members behind the pivot above 500 mm) found"
    out.append(_c(f"rear_shock_top_on_tail_{tag}", "Rear shock layout", f"Shock top eye on the tail subframe ({tag})",
                  ok, None if dist is None else dist * 1e3, 0.0, "<= 60 mm from a tail-subframe tube", "mm",
                  f"{PARITY} (top eye on the tail subframe mount box); {IMAGES} wa09 'Tail mount box'",
                  "rea: 60 mm = half the ~120 mm mount box seen in wa09", det, views))
    mr = _motion_ratio(facts["pivot"], top, low, axle, facts["travel"]["rear"])
    out.append(_c(f"rear_motion_ratio_{tag}", "Rear shock layout", f"Rear motion ratio ({tag})",
                  mr is not None and abs(mr - 1.0) <= 0.15, mr, 1.0, "+-0.15", "-", f"{PARITY} (motion ratio about "
                  "1.0, ~100 mm stroke for 100 mm travel)", "rea: +-0.15 ('about 1.0')", "", views))
    gc = facts.get("gear_case")
    if gc:
        side = float(np.sign(top[1]))
        # Owner, 10 Nov night (DESIGN.md s11, from real photos): one shock on the RIGHT, gear case + motor on the LEFT.
        out.append(_c(f"rear_shock_side_{tag}", "Rear shock layout", f"Shock opposite the gear case ({tag})",
                      side == -gc["side_y"], "left" if side > 0 else "right", "right" if gc["side_y"] > 0 else "left",
                      "opposite side", "-", "DESIGN.md s11 owner decision 10 Nov night (shock right, gear case left; "
                      "real photos)", "exact", f"gear case from {gc['source']}", views))
    return out


# ----------------------------------------------------------------------------------------- all checks
def run_checks(facts: dict) -> list[Check]:
    C: list[Check] = []
    W = facts["wheels"]
    # wheelbase
    for tag, wb in facts["wheelbase"].items():
        C.append(_c(f"wheelbase_{tag}", "Wheelbase", f"Wheelbase ({tag})", abs(wb * 1e3 - 1352) <= 10, wb * 1e3, 1352,
                    "+-10 mm", "mm", SPEC, S1, views=["chassis_side_render", "wa12"]))
    # seat height (kerb static if available)
    sh = facts["seat_height"]
    key = "kerb" if "kerb" in sh else "reference"
    v = sh[key] * 1e3
    C.append(_c("seat_height", "Seat height", f"Seat height at the rider sitting point ({key})", abs(v - 770) <= 10, v,
                770, "+-10 mm", "mm", SPEC, S1, "; ".join(f"{k} {x * 1e3:.0f}" for k, x in sh.items()) + " mm",
                ["finished_3q"]))
    # ground clearance (kerb + rider per S1)
    gc = facts.get("ground_clearance")
    if gc:
        key = "rider" if "rider" in gc else "reference"
        v = gc[key] * 1e3
        C.append(_c("ground_clearance", "Ground clearance", f"Ground clearance ({'kerb + rider' if key == 'rider' else key})",
                    v >= 160, v, 160, ">= 160 mm", "mm", SPEC, S1, f"lowest: {gc.get(key + '_at', '?')}; " + "; ".join(
                        f"{k} {x * 1e3:.0f} mm" for k, x in gc.items() if not k.endswith("_at")),
                    ["chassis_side_render", "chassis_internal"]))
    else:
        C.append(_c("ground_clearance", "Ground clearance", "Ground clearance", False, None, 160, ">= 160 mm", "mm", SPEC,
                    S1, "no frame mesh / pack to measure", skip=True))
    # wheels
    for which, rim, tyre_sec, asp in (("front", 14, 90, 0.90), ("rear", 12, 100, 0.90)):
        w = W[which]
        r_nom = (rim * 25.4 / 2 + asp * tyre_sec) * 1e-3
        rim_ok = all(x is None or abs(x - rim) < 0.05 for x in (w.get("rim_in"), w.get("tyre_bead_in")))
        r_ok = abs(w["radius"] / r_nom - 1) <= 0.02
        C.append(_c(f"wheel_{which}", "Wheels", f"{which.title()} wheel {rim}\" with {tyre_sec}/90-{rim}",
                    rim_ok and r_ok, {"rim_in": w.get("rim_in"), "tyre_bead_in": w.get("tyre_bead_in"),
                                      "radius_mm": round(w["radius"] * 1e3, 1)},
                    {"rim_in": rim, "radius_mm": round(r_nom * 1e3, 1)}, "rim exact; radius +-2 %", "-", SPEC,
                    "rea: +-2 % covers the ETRTO new-tyre diameter tolerance", w.get("tyre", ""),
                    ["chassis_side_render", "wa07" if which == "front" else "wa09"]))
    # travel
    tr = facts["travel"]
    C.append(_c("travel_front", "Suspension travel", "Front travel", abs(tr["front"] * 1e3 - 90) <= 5, tr["front"] * 1e3,
                90, "+-5 mm", "mm", SPEC, "rea: +-5 mm (catalogue fork stroke resolution)",
                f"catalogue fork {tr.get('front_catalogue', 0) * 1e3:.0f} mm" if tr.get("front_catalogue") else ""))
    rs = tr.get("rear_from_stroke")
    val = (rs if rs is not None else tr["rear"]) * 1e3
    C.append(_c("travel_rear", "Suspension travel", "Rear wheel travel at full shock stroke", abs(val - 100) <= 5, val, 100,
                "+-5 mm", "mm", SPEC, "rea: +-5 mm", f"declared {tr['rear'] * 1e3:.0f} mm; geometric travel at the "
                "shock's metal-to-metal stroke" if rs is not None else "declared travel (no shock geometry)"))
    # rear shock layout: released frame export and the dynamics model, each on its own frame's members
    if facts.get("shock_frame"):
        C += _shock_checks(facts, "frame", facts["shock_frame"], facts.get("members", []))
    if facts.get("shock_dynamics"):
        C += _shock_checks(facts, "dynamics", facts["shock_dynamics"],
                           facts.get("dynamics_members", facts.get("members", [])))
    if facts.get("shock_frame") and facts.get("shock_dynamics"):
        a, b = facts["shock_frame"], facts["shock_dynamics"]
        d = max(np.abs(np.asarray(a["top"]) - b["top"]).max(), np.abs(np.asarray(a["lower"]) - b["lower"]).max()) * 1e3
        C.append(_c("shock_eyes_agree", "Model consistency", "Frame export and dynamics use the same shock eyes",
                    d <= 5, d, 0, "<= 5 mm", "mm", "DESIGN.md s4 (hardpoints from one source)", "rea: 5 mm",
                    f"released frame {facts['frame'].get('name')} rev {facts['frame'].get('revision')} vs dynamics "
                    f"{facts['dynamics_frame'].get('file')}"))
    df, fr = facts.get("dynamics_frame", {}), facts.get("frame", {})
    if df.get("name") and fr.get("name"):
        same = (df["name"], str(df["revision"])) == (fr["name"], str(fr["revision"]))
        C.append(_c("dynamics_on_released_frame", "Model consistency", "Dynamics model uses the released frame", same,
                    f"{df['name']} rev {df['revision']}", f"{fr['name']} rev {fr['revision']}", "same frame", "-",
                    "DESIGN.md s4 (one VehicleModel)", "exact"))
    # motor
    mo = facts.get("motor")
    if mo:
        x, z = float(mo["centre"][0]), float(mo["centre"][2])
        ax = np.asarray(W["rear"]["centre"], float)
        dx_mm = (x - float(ax[0])) * 1e3
        dz_mm = (z - float(ax[2])) * 1e3
        # Measured from the calibrated official side render (chassis_side_render.png, camera in references.yaml):
        # the round black motor cover boss is centred at (1571.0, 899.5) px vs rear wheel ellipse centre (1638.4, 935.5) px
        # (scale 0.978 px/mm -> dx = 69 mm ahead of axle, dz = 37 mm above axle; orange drum lever marks the axle).
        ok = (abs(dx_mm - 69.0) <= 25.0 and abs(dz_mm - 37.0) <= 25.0 and mo.get("body", "swingarm") == "swingarm")
        C.append(_c("motor_ahead_of_rear_wheel", "Motor position",
                    "Motor near the rear axle on the swingarm (calibrated side render)", ok,
                    {"dx_mm": round(dx_mm, 1), "dz_mm": round(dz_mm, 1), "x_mm": round(x * 1e3, 1), "z_mm": round(z * 1e3, 1)},
                    {"dx_mm": 69.0, "dz_mm": 37.0}, "+-25 mm in x and z from the rear axle offset", "mm",
                    f"{SPEC} 3.1 (swingarm-mounted); {IMAGES} chassis_side_render.png (calibrated wheel-outline camera: "
                    "motor cover boss (1571, 900) px vs rear axle (1638, 936) px -> 69 mm ahead, 37 mm above axle; owner 12 Nov)",
                    "rea: +-25 mm covers perspective depth between wheel plane and left swingarm cover",
                    f"motor centre from {mo['source']}", ["chassis_side_render", "wa10"]))
    # pack
    pk = facts.get("pack")
    arr = el_arrangement(facts)
    if pk:
        lo, hi = np.asarray(pk["bbox"][0]), np.asarray(pk["bbox"][1])
        flat = pk["height_main"] / max(pk["length"], 1e-6)
        floor = facts.get("floor_z")
        C.append(_c("pack_flat_low", "Battery pack", "Pack low and flat (height / length)", flat <= 0.40 and
                    pk["bottom_z"] <= 0.30, round(flat, 3), "<= 0.40, bottom <= 300 mm", "-", "-",
                    f"{PARITY}; {IMAGES} wa04/wa05 'battery down low', side render slab",
                    "rea: 0.40 (the reference slab is ~0.25)", f"main height {pk['height_main'] * 1e3:.0f} mm, length "
                    f"{pk['length'] * 1e3:.0f} mm, bottom {pk['bottom_z'] * 1e3:.0f} mm ({pk['source']})",
                    ["wa04", "wa05", "chassis_side_render"]))
        if floor is not None:
            d = (pk["top_face_z"] - floor) * 1e3
            C.append(_c("pack_top_at_floor", "Battery pack", "Pack top face at floor level", abs(d) <= 30, d, 0,
                        "+-30 mm", "mm", PARITY, "rea: 30 mm (floor panel + isolators)",
                        f"top face {pk['top_face_z'] * 1e3:.0f} mm, floor {floor * 1e3:.0f} mm",
                        ["wa04", "wa05", "wa19"]))
        rails = arr["rails"]
        if len(rails) == 2:
            inner = min(r["inner_y"] for r in rails.values())
            ymax = max(abs(lo[1]), abs(hi[1]))
            rx0 = max(r["x"][0] for r in rails.values())
            rx1 = min(r["x"][1] for r in rails.values())
            cover = max(0.0, min(hi[0], rx1) - max(lo[0], rx0)) / max(hi[0] - lo[0], 1e-6)
            C.append(_c("pack_between_rails", "Battery pack", "Pack between the floor rails", ymax <= inner + 0.005 and
                        cover >= 0.8, {"pack_half_width_mm": round(ymax * 1e3), "rail_inner_mm": round(inner * 1e3),
                                       "length_between_rails": round(cover, 2)},
                        "half width <= rail inner face + 5 mm; >= 80 % of its length between the rails", "", "-",
                        PARITY, "rea", "", ["wa04", "wa11", "wa20"]))
        else:
            C.append(_c("pack_between_rails", "Battery pack", "Pack between the floor rails", False, None, "two rails",
                        "", "-", PARITY, "rea", "floor rails not found"))
    # EL frame arrangement (released frame)
    if facts.get("members"):
        mem = facts["members"]
        names = lambda ids: [mem[i]["name"] for i in ids]  # noqa: E731
        dts = arr["down_tubes"]
        rail_od = max([r["od_mm"] for r in arr["rails"].values()] or [0])
        big = len(dts) == 1 and mem[dts[0]]["od_mm"] >= rail_od
        C.append(_c("el_down_tube", "Frame layout (EL)", "One large down tube from the headstock to the floor", big,
                    len(dts), 1, "exactly one; OD >= floor rail OD", "members", PARITY, "exact (layout)",
                    f"head-to-floor members: {names(dts)} (OD {[mem[i]['od_mm'] for i in dts]} mm)",
                    ["chassis_side_render", "wa05", "platform_exploded"]))
        C.append(_c("el_floor_rails", "Frame layout (EL)", "Two low floor rails", len(arr["rails"]) == 2 and all(
            r["span"] >= 0.40 for r in arr["rails"].values()), {k: round(r["span"] * 1e3) for k, r in arr["rails"].items()},
            ">= 400 mm each side", "", "mm", PARITY, "rea: 400 mm (the reference rails run the pack length)",
            "; ".join(f"{k}: {names(r['members'])}" for k, r in arr["rails"].items()), ["chassis_side_render", "wa05"]))
        C.append(_c("el_open_floor", "Frame layout (EL)", "Open floor bay (no truss webs between rails and floor)",
                    not arr["webs"], len(arr["webs"]), 0, "none", "members", f"{PARITY} (EL, not a truss); {IMAGES} side "
                    "render", "exact (layout)", f"webs: {names(arr['webs'])}", ["chassis_side_render", "wa05"]))
        C.append(_c("el_seat_hoop", "Frame layout (EL)", "Seat-frame hoop over the battery", bool(arr["hoops"]),
                    names(arr["hoops"]), ">= 1", "", "-", f"{PARITY}; {IMAGES} wa18 'Seat-frame hoop'", "exact (layout)",
                    "", ["wa18", "wa19"]))
        C.append(_c("el_rear_riser", "Frame layout (EL)", "Rear riser from the floor to the tail subframe",
                    bool(arr["risers"]), names(arr["risers"]), ">= 1", "", "-", f"{PARITY}; {IMAGES} side render",
                    "exact (layout)", "", ["chassis_side_render", "wa13"]))
    else:
        C.append(_c("el_frame", "Frame layout (EL)", "EL frame arrangement", False, None, None, "", "", PARITY, "",
                    "no frame members", skip=True))
    # boot
    C.append(_c("boot_volume", "Boot", "Boot volume", False, facts.get("boot_l"), 31, "+-2 L", "L", SPEC,
                "rea: +-2 L (Quick Start Guide says 30 L)", "SKIP until the body CAD exists", ["boot_space"],
                skip=facts.get("boot_l") is None))
    return C


def summary(checks: list[Check]) -> dict:
    n = {s: sum(c.status == s for c in checks) for s in ("PASS", "FAIL", "SKIP")}
    return n


def fmt_value(v) -> str:
    if isinstance(v, float):
        return f"{v:.1f}" if abs(v) >= 1 or v == 0 else f"{v:.3f}"
    if isinstance(v, dict):
        return ", ".join(f"{k} {fmt_value(x)}" for k, x in v.items())
    if isinstance(v, list):
        return ", ".join(map(str, v)) if v else "none"
    return "" if v is None else str(v)

