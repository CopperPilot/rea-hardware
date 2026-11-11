"""Rear shock parameters (parametric coil-over: eye-to-eye, stroke, spring rate, preload) for the rev-6 EL frame.

DESIGN.md section 11 (reference parity): one near-vertical aftermarket scooter shock (on the RIGHT side, owner 10 Nov
night; gear case and motor on the left), motion
ratio ~1.0, ~100 mm of stroke for 100 mm of wheel travel, with a published eye-to-eye length, stroke and spring
rate and adjustable preload.

Source order:
1. ``data/parts/catalogue.yaml`` key ``rear_shock`` when it describes such a shock (stroke >= 80 mm). That entry is
   owned by the parts work; this module only reads it. Since 205899e it is the Öhlins STX 36 HO 227 (343.5 mm
   eye-to-eye, 99.5 mm stroke, progressive 60360-05 spring 18-27.5 N/mm, 200 mm free, preload 0-22 mm).
2. Otherwise ``ESTIMATE`` (340 mm / 100 mm, linear 16 N/mm), kept for a catalogue without such an entry.

Spring model: progressive, F(x) = k0 x + c x^2 over the spring compression x = preload + shock compression, with c
set so the rate rises linearly from k0 (unloaded) to k1 at full preload + full stroke (Öhlins quotes the
progression only as "18-27.5"; the shape of the curve between is an ASSUMPTION). In the dynamics' shock coordinate
s (compression from the extended length) this is F = F_pre + k_pre s + c s^2 with F_pre = F(x_pre) and
k_pre = k0 + 2 c x_pre.

Spring (owner, 10 Nov night): the stiffer 60360-08 (31-35 N/mm, preload 0-17 mm, catalogue alt_spring) is the
baseline; settings ASSUMED solo 3 mm, 2-up 17 mm. Coil-bind clearance must be confirmed with Öhlins. The
60360-05 (18-27.5 N/mm) path remains for BASELINE_SPRING = None (solo 10 mm, 2-up 22 mm).
Damping (ESTIMATE): the phase-0 wheel damping moved to the shock (MR ~1); Öhlins publishes no curve.
"""

from __future__ import annotations

from functools import cache

ESTIMATE = {
    "name": "aftermarket scooter coil-over, 340 mm eye-to-eye, 100 mm stroke (ESTIMATE)",
    "eye_to_eye_mm": 340.0,
    "stroke_mm": 100.0,
    "spring_rate_n_per_mm": 16.0,
    "spring_rate_range_n_per_mm": [16.0, 16.0],
    "preload_range_mm": [0.0, 40.0],
    "preload_solo_mm": 26.0,
    "preload_2up_mm": 46.0,
    "c_bump_ns_per_m": 900.0,      # [ESTIMATE] phase-0 wheel values / MR^2 (MR ~1)
    "c_rebound_ns_per_m": 2200.0,
    "v_knee_m_s": 0.30,
    "knee_ratio": 0.40,
    "bumpstop_gap_mm": 12.0,       # [ESTIMATE] elastomer in the last 12 mm of stroke
    "bumpstop_k": [2.5e5, 3.0e7],  # [ESTIMATE] phase-0 wheel values (MR ~1)
    "topout_k": 2.0e6,
    "hardstop_k": 5.0e6,
    "body_od_mm": 45.0, "spring_od_mm": 62.0, "eye_width_mm": 24.0, "reservoir_side_clearance_mm": 0.0,
    "mass_kg": 1.6,
    "basis": "estimate",
    "source": "owner brief 10 Nov 2026 (340 / 100 mm estimate until the datasheet shock lands)",
}
MIN_STROKE_FOR_VERTICAL_MM = 80.0
PRELOAD_SOLO_MM = 10.0   # ASSUMED setting (catalogue shock)
PRELOAD_2UP_MM = 22.0    # ASSUMED setting: end of the Öhlins range
# Owner decision (10 Nov night): HO 227 with the stiffer 60360-08 spring (31-35 N/mm, preload 0-17 mm) as the
# baseline. Settings ASSUMED: solo 3 mm (Öhlins set-up value), 2-up 17 mm (end of the range).
BASELINE_SPRING = "60360-08"
PRELOAD_SOLO_08_MM = 3.0
PRELOAD_2UP_08_MM = 17.0


@cache
def rear_shock() -> dict:
    """Rear shock parameters (mm, N, N/mm, N s/m) and their basis."""
    out = dict(ESTIMATE)
    try:
        from ..parts import catalogue as C

        rec = C.catalogue().get("rear_shock")
    except Exception:  # noqa: BLE001  (parts package absent or the catalogue being edited)
        rec = None
    if rec:
        d = rec.get("dims", {})
        if float(d.get("stroke", 0.0)) >= MIN_STROKE_FOR_VERTICAL_MM:
            k0 = float(d.get("spring_rate_n_per_mm", out["spring_rate_n_per_mm"]))
            out.update(name=rec.get("name", out["name"]), eye_to_eye_mm=float(d["eye_to_eye"]),
                       stroke_mm=float(d["stroke"]), basis=rec.get("confidence", "catalogue"),
                       source=f"catalogue.yaml rear_shock ({rec.get('oem_pn', rec.get('name'))})",
                       spring_rate_n_per_mm=k0,
                       spring_rate_range_n_per_mm=[float(v) for v in d.get("spring_rate_range_n_per_mm", [k0, k0])],
                       preload_range_mm=[float(v) for v in d.get("preload_range_mm", [0.0, 22.0])],
                       preload_solo_mm=PRELOAD_SOLO_MM, preload_2up_mm=PRELOAD_2UP_MM,
                       body_od_mm=float(d.get("body_od", out["body_od_mm"])),
                       spring_od_mm=float(d.get("spring_mean_d", 56.0)) + float(d.get("spring_wire_d", 7.0)),
                       eye_width_mm=float(d.get("eye_width", out["eye_width_mm"])),
                       reservoir_side_clearance_mm=35.0 if d.get("reservoir") else 0.0,
                       spring_free_len_mm=float(d.get("spring_free_len", 0.0)) or None)
            if rec.get("mass", {}).get("kg"):
                out["mass_kg"] = float(rec["mass"]["kg"])
            out["spring_part"] = d.get("spring_part")
            alt = d.get("alt_spring") or {}
            if BASELINE_SPRING and alt.get("part") == BASELINE_SPRING:  # owner decision (10 Nov night)
                lo, hi = (float(v) for v in alt["rate_n_per_mm"])
                out.update(spring_part=alt["part"], spring_rate_n_per_mm=lo, spring_rate_range_n_per_mm=[lo, hi],
                           preload_range_mm=[float(v) for v in alt.get("preload_range_mm", [0.0, 17.0])],
                           preload_solo_mm=PRELOAD_SOLO_08_MM, preload_2up_mm=PRELOAD_2UP_08_MM,
                           spring_free_len_mm=float(alt.get("free_len", 200.0)),
                           source=out["source"] + f" with the {alt['part']} spring ({lo:.0f}-{hi:.0f} N/mm, owner "
                                                  "choice); coil-bind clearance over 99.5 mm stroke + preload must be "
                                                  "confirmed with Öhlins",
                           open_question="60360-08 coil-bind / fit on the HO 227 body: confirm with Öhlins")
        else:
            out["catalogue_entry_not_used"] = (f"catalogue rear_shock '{rec.get('name')}' has a {d.get('stroke')} mm "
                                               f"stroke (< {MIN_STROKE_FOR_VERTICAL_MM:.0f} mm)")
    k0, k1 = out["spring_rate_range_n_per_mm"]
    xmax = out["preload_range_mm"][1] + out["stroke_mm"]
    out["spring_c_n_per_mm2"] = 0.5 * (k1 - k0) / xmax if xmax > 0 else 0.0
    out["preload_solo_n"] = spring_force(out["preload_solo_mm"], out)
    out["preload_2up_n"] = spring_force(out["preload_2up_mm"], out)
    return out


def spring_force(x_mm: float, s: dict | None = None) -> float:
    """Spring force (N) at a spring compression x (mm) from free length."""
    s = s or rear_shock()
    return s["spring_rate_n_per_mm"] * x_mm + s["spring_c_n_per_mm2"] * x_mm * x_mm


def _coord(pre_mm: float, s: dict) -> tuple[float, float, float]:
    """(force at s = 0 [N], tangent rate there [N/m], quadratic coefficient [N/m^2]) in the shock coordinate."""
    c = s["spring_c_n_per_mm2"]
    return spring_force(pre_mm, s), (s["spring_rate_n_per_mm"] + 2 * c * pre_mm) * 1e3, c * 1e6


def dynamics_shock(sh: dict | None = None) -> dict:
    """``suspension.rear.shock`` block for the dynamics parameter set (SI units); ``preload_2up_extra`` is the extra
    force at s = 0 for the 2-up preload setting, and ``rate_2up_extra`` the extra tangent rate."""
    s = sh or rear_shock()
    f1, k1, c = _coord(s["preload_solo_mm"], s)
    f2, k2, _ = _coord(s["preload_2up_mm"], s)
    return {"eye_to_eye": s["eye_to_eye_mm"] * 1e-3, "stroke": s["stroke_mm"] * 1e-3,
            "rate": k1, "rate2": c, "preload": f1, "preload_2up_extra": f2 - f1, "rate_2up_extra": k2 - k1,
            "c_bump": s["c_bump_ns_per_m"], "c_rebound": s["c_rebound_ns_per_m"], "v_knee": s["v_knee_m_s"],
            "knee_ratio": s["knee_ratio"], "bumpstop_gap": s["bumpstop_gap_mm"] * 1e-3,
            "bumpstop_k": list(s["bumpstop_k"]), "topout_k": s["topout_k"], "hardstop_k": s["hardstop_k"],
            "preload_solo_mm": s["preload_solo_mm"], "preload_2up_mm": s["preload_2up_mm"],
            "basis": s["basis"], "source": s["source"]}


def quarter_car_rear(mr: float, sh: dict | None = None) -> dict:
    """The structure's rear quarter-car block (values at the wheel) for a mean motion ratio ``mr``."""
    s = sh or rear_shock()
    f1, k1, c = _coord(s["preload_solo_mm"], s)
    f2, k2, _ = _coord(s["preload_2up_mm"], s)
    return {"rate": k1 * mr * mr, "rate2": c * mr ** 3, "preload": f1 * mr,
            "c_bump": s["c_bump_ns_per_m"] * mr * mr, "c_rebound": s["c_rebound_ns_per_m"] * mr * mr,
            "v_knee": s["v_knee_m_s"] / mr, "knee_ratio": s["knee_ratio"],
            "bumpstop_gap": s["bumpstop_gap_mm"] * 1e-3 / mr,
            "bumpstop_k": [s["bumpstop_k"][0] * mr * mr, s["bumpstop_k"][1] * mr ** 3],
            "preload_2up_extra": (f2 - f1) * mr, "rate_2up_extra": (k2 - k1) * mr * mr}


def static_sag_mm(load_n: float, pre_mm: float, mr: float = 1.0, sh: dict | None = None) -> float:
    """Static shock-coordinate sag (mm) for a sprung load at the wheel (N), preload setting (mm), mean MR."""
    from scipy.optimize import brentq

    s = sh or rear_shock()
    F = load_n / mr
    if spring_force(pre_mm, s) >= F:
        return 0.0
    return float(brentq(lambda x: spring_force(pre_mm + x, s) - F, 0.0, 400.0))


def rate_for_sag(load_n: float, sag_mm: float, pre_mm: float, mr: float = 1.0) -> float:
    """Linear spring rate (N/mm) that gives ``sag_mm`` under ``load_n`` at preload ``pre_mm``."""
    return load_n / mr / (pre_mm + sag_mm)
