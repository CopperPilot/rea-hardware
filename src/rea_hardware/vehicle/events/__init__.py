"""Dynamic events (DESIGN.md section 6): each run -> HDF5 replay + metrics.json with pass / fail.

    python -m rea_hardware.vehicle.events [d1 d3 d7 ...] [--out DIR] [--params rough_scooter]

Implemented: D1 (acceleration), D3 (skidpad) and D7 (speed breakers, 1-up and 2-up).  Every event takes a
variant: tyre-band ``corner`` (nominal / soft_low / stiff_high, dynamics/tyre.py), ``surface`` (dry 0.8 / wet 0.45)
and ``pillion`` (2-up).  The rider leans his upper body into turns (``LEAN_IN``) on the multibody rider DOF.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .. import model as vmodel
from ..dynamics.multibody import IX, NQ, Inputs, Vehicle
from ..dynamics.road import Hump, Iso8608Patch, Pothole, Road
from ..dynamics.tyre import SURFACE_MU, band_overrides
from ..rider import Path as RPath
from ..rider import Rider, arc, line
from .common import DEFAULT_OUT, first_time, iso2631_wk, longest_run, simulate, write_metrics, write_replay

KMH = 1 / 3.6
LEAN_IN = 0.25  # rider trunk lean-in as a fraction of the bike's lean (a commuter leaning slightly into turns)
# Pillion: a second 50th-percentile adult male, 75 kg, because DESIGN.md section 3 specifies a 75 kg pillion (GVW
# ~280 kg) for braking, potholes and endurance, and S11 / D7 2-up loads are sized on it; a smaller (5th-percentile
# female, ~50 kg) pillion would understate the frame and suspension loads the 2-up runs exist to check.
# Seated on the rear seat (H-point 320 mm behind the rider's), rigid on the chassis (no lean DOF), feet on the
# pillion pegs (frame peg_tip, rough_frame.yaml).
PILLION = {"mass": 75.0, "com": [0.235, 0.0, 1.06], "inertia": [[6.0, 0, 0], [0, 6.5, 0], [0, 0, 2.0]],
           "hip": [0.20, 0.0, 0.845], "pegs": [0.36, 0.235, 0.30]}
# 2-up rear pressure 36 psi vs 30 psi solo (DESIGN.md 11): 145 vs 125 kN/m, the structure's assumption
# (structure/vehicle_p1.yaml tyres.rear.k_2up: bias-ply rate ~15 % carcass + 85 % proportional to pressure)
REAR_KZ_2UP = 145000.0 / 125000.0


def two_up_overrides(raw: dict) -> dict:
    """2-up rear shock preload: the rider turns the preload cam up for a pillion (suspension.rear.shock)."""
    sh = raw.get("suspension", {}).get("rear", {}).get("shock")
    if not sh or not sh.get("preload_2up_extra"):
        return {}
    out = {"preload": sh["preload"] + sh["preload_2up_extra"]}
    if sh.get("rate_2up_extra"):  # progressive spring: more preload also raises the tangent rate at s = 0
        out["rate"] = sh["rate"] + sh["rate_2up_extra"]
    return {"suspension": {"rear": {"shock": out}}}


def _deg(x):
    return float(np.degrees(x))


def load_variant(params="rough_scooter", corner="nominal", surface="dry", pillion=False, rigid_frame=False,
                 rider_dof=None):
    """Model for one variant + a JSON-able description of it (stored in the replay).
    ``rigid_frame`` locks the frame-compliance hinges; ``rider_dof`` overrides the passive trunk parameters
    (multibody.RIDER_DOF_DEFAULTS keys)."""
    base = vmodel.load(params)
    ov = band_overrides(base.raw, corner, surface, rear_kz_factor=REAR_KZ_2UP if pillion else 1.0)
    if pillion:
        ov.update(two_up_overrides(base.raw))
        ov["bodies"] = {"pillion": {k: PILLION[k] for k in ("mass", "com", "inertia")}}
    if rigid_frame:
        ov["frame_compliance"] = {"enabled": False}
    if rider_dof:
        ov["rider_dof"] = dict(rider_dof)
    m = vmodel.load(params, ov)
    mu = m.raw["tyres"]["front"]["mux"]
    tyres = {k: m.raw["tyres"]["front"][k] for k in ("kz", "Ky", "Kg", "sigma_a", "fr", "Kx")}
    tyres["kz_rear"] = m.raw["tyres"]["rear"]["kz"]
    fc_on = bool((m.raw.get("frame_compliance") or {}).get("enabled", False))
    var = {"corner": corner, "surface": surface, "pillion": bool(pillion), "mu": mu,
           "mu_surface": SURFACE_MU[surface], "pillion_body": PILLION if pillion else None,
           "tyre": tyres, "frame": "compliant" if fc_on else "rigid", "rider_dof": rider_dof,
           "label": f"{'2-up' if pillion else 'solo'}, {surface} mu {mu:.2f}, tyre {corner.replace('_', '/')}"
                    + (", rigid frame" if rigid_frame else "")}
    return m, var


def variant_suffix(corner="nominal", surface="dry", pillion=False, rigid_frame=False):
    s = "_2up" if pillion else ""
    if corner != "nominal" or surface != "dry":
        s += f"_{corner}_{surface}"
    if rigid_frame:
        s += "_rigidframe"
    return s


def _rider(m, path, v_ref, **kw):
    r = Rider(m, path, v_ref=v_ref, **kw)
    r.lean_in = LEAN_IN
    return r


# ---------------------------------------------------------------------------------------------- D1
def d1_acceleration(out: Path = DEFAULT_OUT, params="rough_scooter", distance=75.0, t_max=20.0,
                    corner="nominal", surface="dry", pillion=False):
    """D1: standing start, full throttle, 75 m.  Pass: 0-40 km/h <= 4.7 s; no wheelie; slip <= 10 %."""
    m, var = load_variant(params, corner, surface, pillion)
    veh = Vehicle(m)
    x0 = veh.static_equilibrium(0.0)
    path = RPath(line((-5.0, 0.0), (distance + 60.0, 0.0)))
    rider = _rider(m, path, 0.0, throttle_only=True)
    xs = x0[IX["x"]]

    def stop(t, x, r):
        return "finished" if x[IX["x"]] - xs >= distance else None

    rec, x, status, wall = simulate(veh, rider, x0, t_max, stop=stop)
    t, ch = rec.arrays()
    d = ch["x"] - xs
    t40 = first_time(t, ch["speed"] >= 40 * KMH)
    t75 = first_time(t, d >= distance)
    moving = ch["speed"] > 3.0
    kmax = float(np.max(np.abs(ch["rear_kappa"][moving]))) if moving.any() else 0.0
    lift = longest_run(t, ch["front_Fz"] <= 0.0)
    metrics = {
        "event": "D1 acceleration", "status": status, "wall_s": wall,
        "t_0_40kmh_s": t40, "t_75m_s": t75, "v_at_75m_kmh": float(ch["speed"][-1] / KMH),
        "peak_rear_slip": kmax, "front_lift_s": lift, "min_front_Fz_N": float(ch["front_Fz"].min()),
        "peak_rear_Fx_N": float(ch["rear_Fx"].max()), "peak_accel_g": float(ch["ax_cg"].max() / m.g),
        "max_abs_roll_deg": _deg(np.abs(ch["roll"]).max()),
        "pass_marks": {"t_0_40kmh_s": "<= 4.7", "peak_rear_slip": "<= 0.10", "front_lift_s": "== 0"},
    }
    checks = {
        "t_0_40": t40 is not None and t40 <= 4.7,
        "slip": kmax <= 0.10,
        "no_wheelie": lift == 0.0,
        "finished": status == "finished",
    }
    metrics["checks"] = checks
    metrics["pass"] = all(checks.values())
    metrics["variant"] = var
    scene = {"kind": "straight", "length": distance, "start_x": float(xs), "finish_x": float(xs + distance),
             "path": path.pts[::40].tolist(), "surface": surface}
    d_out = Path(out) / ("d1_acceleration" + variant_suffix(corner, surface, pillion))
    write_replay(d_out / "replay.h5", rec, "D1", scene, m, var)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


# ---------------------------------------------------------------------------------------------- D3
def skidpad_path(R=9.125, entry=15.0, exit_len=40.0):
    """FS-Rules 2024 D4.1.2 skidpad: inner circles 15.25 m dia, centres 18.25 m apart -> driving line radius
    9.125 m.  Enter at the crossing heading +x, two laps clockwise round the right circle (centre (0, -R)),
    two laps anticlockwise round the left circle (centre (0, +R)), exit along +x."""
    pts = [line((-entry, 0.0), (0.0, 0.0))]
    pts.append(arc((0.0, -R), R, math.pi / 2, math.pi / 2 - 4 * math.pi)[1:])
    pts.append(arc((0.0, R), R, -math.pi / 2, -math.pi / 2 + 4 * math.pi)[1:])
    pts.append(line((0.0, 0.0), (exit_len, 0.0))[1:])
    return np.vstack(pts)


def skidpad_cones(R_in=7.625, R_out=10.625, c=9.125):
    cones = []
    for cy in (-c, c):
        for a in np.linspace(0, 2 * math.pi, 16, endpoint=False):
            cones.append([R_in * math.cos(a), cy + R_in * math.sin(a)])
        for a in np.linspace(0, 2 * math.pi, 13, endpoint=False) + math.pi / 13:
            p = [R_out * math.cos(a), cy + R_out * math.sin(a)]
            if abs(p[1]) > 2.5:  # leave the crossing open
                cones.append(p)
    return cones


def configure(rider, cfg: dict | None):
    """Apply dotted overrides, e.g. {"roll.omega": 7, "spd.kp": 500, "pp.lookahead_time": 1.5}."""
    cfg = dict(cfg or {})
    if "follower" in cfg:
        from ..rider import PreviewFollower, PurePursuit

        rider.follower = cfg.pop("follower")
        rider.pp = PreviewFollower(rider.path) if rider.follower == "preview" else PurePursuit(rider.path)
    for k, v in cfg.items():
        obj = rider
        *head, last = k.split(".")
        for h in head:
            obj = getattr(obj, h)
        setattr(obj, last, v)
    return rider


def d3_skidpad(out: Path = DEFAULT_OUT, params="rough_scooter", a_lat_g=None, R=9.125, rider_cfg=None,
               corner="nominal", surface="dry", pillion=False):
    """D3: figure eight, both directions.  Pass: completes, stays in the 3 m lane, lean <= 40 deg.
    Speed: 0.65 g on the driving line in the dry (every dry band corner at the same speed, so the corners are
    comparable); in the wet the rider slows to 0.65 x the wet peak friction (~0.29 g)."""
    m, var = load_variant(params, corner, surface, pillion)
    veh = Vehicle(m)
    if a_lat_g is None:
        a_lat_g = 0.65 if surface == "dry" else 0.65 * SURFACE_MU[surface]
    v = math.sqrt(a_lat_g * m.g * R)
    entry = 15.0
    pts = skidpad_path(R, entry=entry)
    path = RPath(pts)
    x0 = veh.static_equilibrium(v)
    x0[IX["x"]] = -entry
    rider = configure(_rider(m, path, v), rider_cfg)
    lap = 2 * math.pi * R
    marks = [entry + lap, entry + 2 * lap, entry + 3 * lap, entry + 4 * lap]
    lat_err = []

    def stop(t, x, r):
        lat_err.append((t, r.path.lateral_error(np.array([x[IX["x"]], x[IX["y"]]])), r.progress))
        return "finished" if r.progress >= entry + 4 * lap + 10.0 else None

    t_max = (entry + 4 * lap + 15) / v + 5
    rec, x, status, wall = simulate(veh, rider, x0, t_max, stop=stop)
    t, ch = rec.arrays()
    le = np.array(lat_err)
    tl, el, sl = le[:, 0], le[:, 1], le[:, 2]

    def t_at(s):
        i = np.flatnonzero(sl >= s)
        return float(tl[i[0]]) if len(i) else None

    tm = [t_at(s) for s in marks]
    lap_r = tm[1] - tm[0] if None not in tm[:2] else None
    lap_l = tm[3] - tm[2] if None not in tm[2:] else None

    def window(a, b):
        if a is None or b is None:
            return np.zeros(len(t), bool)
        return (t >= a) & (t <= b)

    wr, wl = window(tm[0], tm[1]), window(tm[2], tm[3])
    ewr = (tl >= (tm[0] or 0)) & (tl <= (tm[1] or -1))
    ewl = (tl >= (tm[2] or 0)) & (tl <= (tm[3] or -1))
    lean_r = _deg(np.mean(np.abs(ch["roll"][wr]))) if wr.any() else None
    lean_l = _deg(np.mean(np.abs(ch["roll"][wl]))) if wl.any() else None
    lean_max = _deg(np.max(np.abs(ch["roll"])))
    dev = float(np.max(np.abs(el[ewr | ewl]))) if (ewr | ewl).any() else None
    a_y = float(np.mean(np.abs(ch["speed"][wr | wl] * ch["yaw_rate"][wr | wl]))) if (wr | wl).any() else None
    metrics = {
        "event": "D3 skidpad", "status": status, "wall_s": wall, "speed_kmh": v / KMH,
        "lap_time_right_s": lap_r, "lap_time_left_s": lap_l,
        "lap_time_mean_s": (lap_r + lap_l) / 2 if lap_r and lap_l else None,
        "lean_timed_right_deg": lean_r, "lean_timed_left_deg": lean_l, "lean_max_deg": lean_max,
        "lean_kinematic_deg": _deg(math.atan(a_y / m.g)) if a_y else None, "lateral_accel_g": a_y / m.g if a_y else None,
        "max_path_deviation_timed_m": dev, "max_path_deviation_all_m": float(np.max(np.abs(el))),
        "steer_torque_rms_Nm": float(np.sqrt(np.mean(ch["in_steer_torque"] ** 2))),
        "pass_marks": {"lean_max_deg": "<= 40", "max_path_deviation_timed_m": "<= 1.5 (3 m lane)",
                       "laps": "both directions completed"},
    }
    checks = {"completed": status == "finished" and lap_r is not None and lap_l is not None,
              "lean": lean_max <= 40.0, "in_lane": dev is not None and dev <= 1.5}
    metrics["checks"] = checks
    metrics["pass"] = all(checks.values())
    metrics["note"] = ("Lean-angle limit only; hard-part (footboard, stand) contact at lean is gate S3 and needs the "
                       f"CAD.  Speed chosen for {a_lat_g:.2f} g on the driving line, not optimised.")
    metrics["variant"] = var
    scene = {"kind": "skidpad", "path": pts[::20].tolist(), "cones": skidpad_cones(), "R": R, "surface": surface,
             "timing_marks_s": tm}
    d_out = Path(out) / ("d3_skidpad" + variant_suffix(corner, surface, pillion))
    write_replay(d_out / "replay.h5", rec, "D3", scene, m, var)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


# ---------------------------------------------------------------------------------------------- D7
def d7_speed_breaker(speed_kmh=30.0, out: Path = DEFAULT_OUT, params="rough_scooter", hump_x=12.0, height=0.10,
                     chord=3.7, corner="nominal", surface="dry", pillion=False, run_out=10.0, feature="hump",
                     rigid_frame=False, rider_dof=None, tag=""):
    """D7: IRC:99-1988 hump (circular, radius ~17 m, chord 3.7 m, height 100 mm) at constant speed, 1-up or 2-up.
    Pass: no bottom-out (hard stop) on fork or shock; no wheel lift longer than 50 ms.
    ``feature="pothole"`` runs the D8 pothole instead (100 mm deep x 500 mm, DESIGN.md section 6) through the
    same machinery and pass marks."""
    m, var = load_variant(params, corner, surface, pillion, rigid_frame, rider_dof)
    if feature == "pothole":
        chord, height = 0.5, 0.10
        hump = Pothole(hump_x, width=chord, depth=height)
    else:
        hump = Hump(hump_x, chord=chord, height=height)
    road = Road([hump])
    veh = Vehicle(m, road=road)
    v = speed_kmh * KMH
    x0 = veh.static_equilibrium(v)
    path = RPath(line((-5.0, 0.0), (hump_x + chord + 40.0, 0.0)))
    rider = _rider(m, path, v)
    x_end = hump_x + chord + run_out

    def stop(t, x, r):
        return "finished" if x[IX["x"]] >= x_end else None

    rec, x, status, wall = simulate(veh, rider, x0, x_end / v + 5.0, stop=stop, record_every=1)
    t, ch = rec.arrays()
    sus = m.susp
    ff, rr = sus["front"], sus["rear"]
    rshock = rr.get("shock") or {"stroke": rr["travel"], "bumpstop_gap": rr["bumpstop_gap"]}
    fs = 1.0 / (t[1] - t[0])
    az = ch["seat_az"]
    azw = iso2631_wk(az, fs)
    lift_f = longest_run(t, ch["front_Fz"] <= 0.0)
    lift_r = longest_run(t, ch["rear_Fz"] <= 0.0)
    metrics = {
        "event": (f"D8 pothole {speed_kmh:.0f} km/h" if feature == "pothole" else
                  f"D7 speed breaker {speed_kmh:.0f} km/h"), "status": status, "wall_s": wall,
        "speed_kmh": speed_kmh,
        "hump": ({"standard": "DESIGN.md D8 pothole", "depth_m": height, "width_m": chord} if feature == "pothole"
                 else {"standard": "IRC:99-1988", "height_m": height, "chord_m": chord, "radius_m": hump.radius}),
        "fork_travel_max_mm": 1000 * float(ch["fork_travel"].max()),
        "fork_travel_min_mm": 1000 * float(ch["fork_travel"].min()),
        "fork_travel_static_mm": 1000 * float(ch["fork_travel"][0]),
        "fork_travel_available_mm": 1000 * ff["travel"],
        "rear_wheel_travel_max_mm": 1000 * float(ch["rear_travel"].max()),
        "rear_wheel_travel_min_mm": 1000 * float(ch["rear_travel"].min()),
        "rear_wheel_travel_static_mm": 1000 * float(ch["rear_travel"][0]),
        "rear_wheel_travel_available_mm": 1000 * rr["travel"],
        "shock_stroke_max_mm": 1000 * float(ch["shock_travel"].max()),
        "shock_stroke_static_mm": 1000 * float(ch["shock_travel"][0]),
        "shock_stroke_available_mm": 1000 * rshock["stroke"],
        "front_bumpstop_engaged": bool(ch["fork_travel"].max() > ff["travel"] - ff["bumpstop_gap"]),
        "rear_bumpstop_engaged": bool(ch["shock_travel"].max() > rshock["stroke"] - rshock["bumpstop_gap"]),
        "frame_twist_max_deg": _deg(np.abs(ch["frame_twist"]).max()),
        "frame_bend_max_deg": _deg(np.abs(ch["frame_bend"]).max()),
        "front_wheel_lift_s": lift_f, "rear_wheel_lift_s": lift_r,
        "peak_front_Fz_N": float(ch["front_Fz"].max()), "peak_rear_Fz_N": float(ch["rear_Fz"].max()),
        "static_front_Fz_N": float(ch["front_Fz"][0]), "static_rear_Fz_N": float(ch["rear_Fz"][0]),
        "seat_az_peak_g": float(np.abs(az).max() / m.g),
        "seat_az_wk_peak_g": float(np.abs(azw).max() / m.g),
        "seat_az_wk_rms_ms2": float(np.sqrt(np.mean(azw**2))),
        "seat_vdv_ms175": float(np.sum(azw**4 / fs) ** 0.25),
        "helmet_az_peak_g": float(np.abs(ch["helmet_az"]).max() / m.g),
        "rider_hunch_range_deg": [_deg(ch["rider_hunch"].min()), _deg(ch["rider_hunch"].max())],
        "pass_marks": {"bottom_out": "none (hard stop not reached)", "wheel_lift_s": "<= 0.050",
                       "seat": "ISO 2631 Wk peak reported"},
    }
    checks = {
        "no_fork_bottom_out": ch["fork_travel"].max() < ff["travel"],
        "no_shock_bottom_out": ch["shock_travel"].max() < rshock["stroke"],
        "wheel_lift_ok": max(lift_f, lift_r) <= 0.050,
        "finished": status == "finished",
    }
    metrics["checks"] = {k: bool(v) for k, v in checks.items()}
    metrics["pass"] = all(checks.values())
    if speed_kmh > 30:  # DESIGN.md 11: above 30 km/h only no bottoming and no loss of control
        metrics["pass_40kmh_rule"] = bool(checks["no_fork_bottom_out"] and checks["no_shock_bottom_out"]
                                          and checks["finished"])
        metrics["pass"] = metrics["pass_40kmh_rule"]
    metrics["variant"] = var
    xs = np.linspace(hump_x - 1, hump_x + chord + 1, 200)
    scene = {"kind": "hump", "path": path.pts[::40].tolist(),
             "hump": {"x0": hump_x, "chord": chord, "height": height},
             "profile": [xs.tolist(), road.height(xs).tolist()], "surface": surface}
    name, ev = f"d7_speed_breaker_{speed_kmh:.0f}kmh", "D7"
    if feature == "pothole":
        scene.update(kind="pothole", hump=None, potholes=[{"x0": hump_x, "width": chord, "depth": height}])
        name, ev = f"d8_pothole_{speed_kmh:.0f}kmh", "D8"
    d_out = Path(out) / (name + variant_suffix(corner, surface, pillion, rigid_frame) + tag)
    write_replay(d_out / "replay.h5", rec, ev, scene, m, var)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


# ---------------------------------------------------------------------------------------------- D10 (time domain)
class _Pulsed:
    """Rider + a steer-torque pulse (a kick at the bars: pothole edge, gust, hand slip)."""

    def __init__(self, rider, t0, width, torque):
        self.rider, self.t0, self.width, self.torque = rider, t0, width, torque
        self.path = rider.path

    @property
    def log(self):
        return self.rider.log

    @property
    def progress(self):
        return self.rider.progress

    def __call__(self, t, x, dt):
        inp = self.rider(t, x, dt)
        on = self.t0 <= t < self.t0 + self.width
        inp.steer_torque += self.torque if on else 0.0
        self.rider.log["pulse_torque"] = self.torque if on else 0.0
        return inp


def decay(t, y, t_start, band=(3.0, 25.0)):
    """Frequency [Hz] and damping ratio from the band-passed free decay of y after t_start: least-squares fit of
    log(amplitude) over the successive positive peaks above 2 % of the first (two peaks = one log decrement)."""
    from scipy import signal

    fs = 1.0 / (t[1] - t[0])
    b, a = signal.butter(2, [band[0] / (fs / 2), band[1] / (fs / 2)], "bandpass")
    yf = signal.filtfilt(b, a, y)
    w = t >= t_start
    tw, yw = t[w], yf[w]
    pk, _ = signal.find_peaks(yw)
    pk = [k for k in pk if yw[k] > 0]
    if len(pk) < 2:
        return None, None, yf
    amp = yw[pk]
    keep = [0]
    for k in range(1, len(pk)):
        if amp[k] < 0.02 * amp[0] or amp[k] > amp[keep[-1]] * 1.05:  # noise floor / a different (growing) motion
            break
        keep.append(k)
    if len(keep) < 2:
        return None, None, yf
    tp, ap = tw[pk][keep], amp[keep]
    f = 1.0 / float(np.mean(np.diff(tp)))
    slope = np.polyfit(tp, np.log(ap), 1)[0]  # amplitude ~ exp(-zeta w_n t), w_n ~ 2 pi f / sqrt(1 - zeta^2)
    delta = -slope / f
    zeta = delta / math.sqrt(4 * math.pi**2 + delta**2)
    return f, zeta, yf


def d10_steer_pulse(speed_kmh=60.0, out: Path = DEFAULT_OUT, params="rough_scooter", corner="nominal",
                    surface="dry", pillion=False, rigid_frame=False, torque=25.0, width=0.05, t_pulse=1.0,
                    t_end=4.0):
    """D10 in the time domain: straight running at constant speed, a steer-torque pulse at the bars (``torque`` N m
    for ``width`` s) on top of the rider's own steering; the rider keeps the line and the speed.  Wobble frequency
    and damping from the free decay of the steer angle (log decrement, 3-25 Hz band), compared with the linearized
    wobble mode (events/stability.py).  Pass: the oscillation decays (damping > 0) and the rider stays up."""
    from ..dynamics import linear
    from .stability import classify

    m, var = load_variant(params, corner, surface, pillion, rigid_frame)
    veh = Vehicle(m)
    v = speed_kmh * KMH
    x0 = veh.static_equilibrium(v)
    A, keep, _ = linear.reduced_A(veh, v, x0)
    weave_l, wobble_l, _ = classify(A, keep)
    path = RPath(line((-5.0, 0.0), (v * t_end + 60.0, 0.0)))
    rider = _Pulsed(_rider(m, path, v), t_pulse, width, torque)
    rec, x, status, wall = simulate(veh, rider, x0, t_end, record_every=1)
    t, ch = rec.arrays()
    # free decay of the steer angle in a band around the linearized wobble frequency (the weave / rider-lean response
    # at ~2 Hz is filtered out)
    fw = wobble_l["f_Hz"] if wobble_l else 8.0
    f, zeta, steer_f = decay(t, ch["steer"], t_pulse + width + 0.02, band=(0.6 * fw, min(1.6 * fw, 40.0)))
    after = t >= t_pulse
    pk = np.abs(steer_f[after]).max()
    late = t >= t_end - 1.0
    settles = bool(np.abs(steer_f[late]).max() < 0.05 * pk)
    metrics = {
        "event": f"D10 steer-torque pulse {speed_kmh:.0f} km/h ({'rigid' if rigid_frame else 'compliant'} frame)",
        "status": status, "wall_s": wall, "speed_kmh": speed_kmh,
        "pulse": {"torque_Nm": torque, "width_s": width, "t0_s": t_pulse},
        "wobble_time_domain": {"f_Hz": f, "zeta": zeta, "band_Hz": [0.6 * fw, min(1.6 * fw, 40.0)],
                               "residual_last_1s_fraction": float(np.abs(steer_f[late]).max() / pk) if pk > 0 else 0.0},
        "wobble_linear": wobble_l and {"f_Hz": wobble_l["f_Hz"], "zeta": wobble_l["zeta"]},
        "weave_linear": weave_l and {"f_Hz": weave_l["f_Hz"], "zeta": weave_l["zeta"]},
        "steer_peak_deg": _deg(np.abs(ch["steer"][after]).max()),
        "roll_peak_deg": _deg(np.abs(ch["roll"][after]).max()),
        "frame_twist_peak_deg": _deg(np.abs(ch["frame_twist"][after]).max()),
        "frame_bend_peak_deg": _deg(np.abs(ch["frame_bend"][after]).max()),
        "frame_twist_moment_peak_Nm": float(np.abs(ch["frame_twist_moment"][after]).max()),
        "lateral_offset_max_m": float(np.abs(ch["y"]).max()),
        "pass_marks": {"wobble_zeta": "> 0 (decays; or, too damped to show two peaks, < 5 % left in the last 1 s)",
                       "status": "completed (no fall)"},
    }
    checks = {"decays": (zeta is not None and zeta > 0.0) or (zeta is None and settles),
              "completed": status == "completed"}
    metrics["checks"] = checks
    metrics["pass"] = all(checks.values())
    metrics["variant"] = var
    scene = {"kind": "straight", "length": v * t_end, "start_x": float(x0[IX["x"]]),
             "finish_x": float(x0[IX["x"]] + v * t_end), "path": path.pts[::40].tolist(),
             "surface": surface, "pulse_t": t_pulse}
    name = f"d10_steer_pulse_{speed_kmh:.0f}kmh" + variant_suffix(corner, surface, pillion, rigid_frame)
    d_out = Path(out) / name
    write_replay(d_out / "replay.h5", rec, "D10", scene, m, var)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


# ---------------------------------------------------------------------------------------------- D2 (braking)
def _brake_run(m, v0, mode: str, surface: str, t_b: float = 0.5, t_max: float = 10.0):
    veh = Vehicle(m)
    x0 = veh.static_equilibrium(v0)
    path = RPath(line((-5.0, 0.0), (120.0, 0.0)))
    rider = _rider(m, path, v0)
    xb = [None]

    def step_rider(t, x, dt):
        inp = rider(t, x, dt)
        if t >= t_b:
            if xb[0] is None:
                xb[0] = float(x[IX["x"]])
            v = max(float(x[NQ + IX["x"]]), 0.0)
            ramp = min(1.0, (t - t_b) / 0.20) * min(1.0, v / 1.5)
            mu = 0.80 if surface == "dry" else 0.45
            scale = mu / 0.80
            if mode == "cbs":
                bf = ramp * 195.0 * scale
                br = ramp * 75.0 * scale
                tm = -ramp * 4.0 * scale if v > 2.5 else 0.0
            else:
                bf = 0.0
                br = ramp * 165.0 * scale
                tm = 0.0
            feet = float(np.clip((3.0 - v) / 1.5, 0.0, 1.0))
            inp = Inputs(steer_torque=inp.steer_torque * min(1.0, v / 3.0), motor_torque=tm,
                         brake_front=bf, brake_rear=br, feet=feet, lean_cmd=0.0)
            rider.log.update({"T_motor": tm, "brake_f": bf, "brake_r": br, "v_ref": 0.0, "feet": feet})
        return inp

    step_rider.log = rider.log
    step_rider.path = rider.path
    rec, x, status, wall = simulate(veh, step_rider, x0, t_max,
                                    stop=lambda t, x, r: "finished" if t > t_b and x[NQ + IX["x"]] <= 0.3 else None)
    t, ch = rec.arrays()
    x_start = xb[0] if xb[0] is not None else float(x0[IX["x"]])
    dist = float(ch["x"][-1] - x_start)
    moving = (t >= t_b) & (ch["speed"] > 2.0)
    kf = float(np.max(np.abs(ch["front_kappa"][moving]))) if moving.any() else 0.0
    kr = float(np.max(np.abs(ch["rear_kappa"][moving]))) if moving.any() else 0.0
    lift_r = longest_run(t, ch["rear_Fz"] <= 0.0)
    mfdd = float(v0**2 / (2.0 * max(dist, 1e-3)))
    return rec, status, wall, x_start, dist, mfdd, kf, kr, lift_r, float(ch["rear_Fz"].min()), _deg(np.abs(ch["roll"]).max())


def d2_braking(out: Path = DEFAULT_OUT, params="rough_scooter", speed_kmh=60.0, corner="nominal",
               surface="dry", pillion=False):
    """D2: 60-0 km/h braking within ECE R78 / AIS-146 stopping distance, with and without CBS; no lock-up with CBS."""
    m, var = load_variant(params, corner, surface, pillion)
    v0 = speed_kmh * KMH
    rec_cbs, st_cbs, w1, xb, d_cbs, mfdd_cbs, kf_cbs, kr_cbs, lift_r, min_rfz, roll_cbs = _brake_run(m, v0, "cbs", surface)
    _, st_nc, w2, _, d_nc, mfdd_nc, kf_nc, kr_nc, _, _, roll_nc = _brake_run(m, v0, "rear_only", surface)
    # ECE R78 / AIS-146 Category L3 stopping distance from 60 km/h:
    # dry CBS <= 33.3 m (0.1 v + v^2 / 132), dry single-control <= 54.0 m (0.1 v + v^2 / 75);
    # wet CBS <= 51.0 m (MFDD >= 3.0 m/s^2), wet single-control <= 75.0 m.
    lim_cbs = 33.3 if surface == "dry" else 51.0
    lim_nc = 54.0 if surface == "dry" else 75.0
    checks = {
        "cbs_distance_ok": st_cbs == "finished" and d_cbs <= lim_cbs,
        "without_cbs_distance_ok": st_nc == "finished" and d_nc <= lim_nc,
        "no_lockup_cbs": max(kf_cbs, kr_cbs) <= 0.20,
        "no_rear_lift": lift_r == 0.0,
        "stable": st_cbs == "finished" and st_nc == "finished" and max(roll_cbs, roll_nc) <= 5.0,
    }
    metrics = {
        "event": "D2 braking 60-0 km/h", "status": st_cbs, "wall_s": w1 + w2, "speed_kmh": speed_kmh,
        "stopping_distance_cbs_m": d_cbs, "stopping_distance_without_cbs_m": d_nc,
        "limit_cbs_m": lim_cbs, "limit_without_cbs_m": lim_nc,
        "mfdd_cbs_ms2": mfdd_cbs, "mfdd_without_cbs_ms2": mfdd_nc,
        "peak_front_slip_cbs": kf_cbs, "peak_rear_slip_cbs": kr_cbs,
        "peak_rear_slip_without_cbs": kr_nc,
        "rear_wheel_lift_s": lift_r, "min_rear_Fz_N": min_rfz,
        "max_abs_roll_deg": max(roll_cbs, roll_nc),
        "pass_marks": {"stopping_distance_cbs_m": f"<= {lim_cbs}", "stopping_distance_without_cbs_m": f"<= {lim_nc}",
                       "peak_slip_cbs": "<= 0.20 (no lock-up)", "rear_wheel_lift_s": "== 0"},
        "checks": {k: bool(v) for k, v in checks.items()},
        "pass": all(checks.values()),
        "variant": var,
    }
    path = RPath(line((-5.0, 0.0), (120.0, 0.0)))
    scene = {"kind": "straight", "length": d_cbs, "start_x": float(xb), "finish_x": float(xb + d_cbs),
             "path": path.pts[::40].tolist(), "surface": surface}
    d_out = Path(out) / ("d2_braking" + variant_suffix(corner, surface, pillion))
    write_replay(d_out / "replay.h5", rec_cbs, "D2", scene, m, var)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


# ---------------------------------------------------------------------------------------------- D4 (autocross)
def autocross_path(ds=0.25):
    """FS-Rules D6.1 ~900 m autocross course: straights <= 60 m, constant-radius turns (R=16-18 m), S-bends."""
    pts = [line((-15.0, 0.0), (0.0, 0.0), ds=ds)]
    x, y, a = 0.0, 0.0, 0.0
    segs = [
        ("L", 55.0), ("A", 18.0, math.pi / 2), ("L", 50.0), ("A", 16.0, -math.pi / 2),
        ("L", 45.0), ("A", 16.0, -math.pi / 2), ("L", 55.0), ("A", 18.0, math.pi / 2),
        ("L", 60.0), ("A", 16.0, math.pi), ("L", 55.0), ("A", 18.0, -math.pi / 2),
        ("L", 45.0), ("A", 18.0, math.pi / 2), ("L", 55.0), ("A", 16.0, math.pi / 2),
        ("L", 60.0), ("A", 18.0, -math.pi / 2), ("L", 50.0), ("A", 16.0, math.pi / 2), ("L", 60.0),
    ]
    for s in segs:
        if s[0] == "L":
            L = s[1]
            x1, y1 = x + L * math.cos(a), y + L * math.sin(a)
            pts.append(line((x, y), (x1, y1), ds=ds)[1:])
            x, y = x1, y1
        else:
            R, da = s[1], s[2]
            sgn = 1.0 if da > 0 else -1.0
            cx, cy = x - sgn * R * math.sin(a), y + sgn * R * math.cos(a)
            a0 = a - sgn * math.pi / 2
            a1 = a0 + da
            pts.append(arc((cx, cy), R, a0, a1, ds=ds)[1:])
            a = a + da
            x, y = cx + R * math.cos(a1), cy + R * math.sin(a1)
    return np.vstack(pts)


def d4_autocross(out: Path = DEFAULT_OUT, params="rough_scooter", corner="nominal", surface="dry", pillion=False):
    """D4: ~900 m FS D6.1 autocross course, 3 m track width.  Pass: completes without leaving the 3 m track (<= 1.5 m),
    lean <= 40 deg, lap time reported."""
    m, var = load_variant(params, corner, surface, pillion)
    veh = Vehicle(m)
    pts = autocross_path(ds=0.25)
    path = RPath(pts)
    R_min = 16.0
    a_lat_g = 0.50 if surface == "dry" else 0.28
    v = math.sqrt(a_lat_g * m.g * R_min)
    x0 = veh.static_equilibrium(v)
    x0[IX["x"]] = -15.0
    rider = _rider(m, path, v)
    finish_s = float(path.s[-1]) - 20.0
    lat_err = []
    step_k = [0]

    def stop(t, x, r):
        step_k[0] += 1
        if step_k[0] % 20 == 1 or r.progress >= finish_s:
            lat_err.append((t, r.progress, r.path.lateral_error(np.array([x[IX["x"]], x[IX["y"]]]))))
        return "finished" if r.progress >= finish_s else None

    rec, x, status, wall = simulate(veh, rider, x0, (finish_s + 20.0) / v + 10.0, dt=1e-3, record_every=10, stop=stop)
    t, ch = rec.arrays()
    le = np.array(lat_err)
    timed = (le[:, 1] >= 15.0) & (le[:, 1] <= finish_s)
    t0_idx = np.flatnonzero(le[:, 1] >= 15.0)
    t1_idx = np.flatnonzero(le[:, 1] >= finish_s)
    lap_s = float(le[t1_idx[0], 0] - le[t0_idx[0], 0]) if len(t0_idx) and len(t1_idx) else None
    dev = float(np.max(np.abs(le[timed, 2]))) if timed.any() else None
    lean_max = _deg(np.max(np.abs(ch["roll"])))
    checks = {
        "completed": status == "finished" and lap_s is not None,
        "in_track": dev is not None and dev <= 1.5,
        "lean": lean_max <= 40.0,
    }
    metrics = {
        "event": "D4 autocross", "status": status, "wall_s": wall,
        "course_length_m": round(finish_s - 15.0, 1), "speed_kmh": v / KMH,
        "lap_time_s": lap_s, "max_path_deviation_m": dev, "lean_max_deg": lean_max,
        "steer_torque_rms_Nm": float(np.sqrt(np.mean(ch["in_steer_torque"] ** 2))),
        "pass_marks": {"max_path_deviation_m": "<= 1.5 (3 m track)", "lean_max_deg": "<= 40", "lap": "completed"},
        "checks": {k: bool(v) for k, v in checks.items()},
        "pass": all(checks.values()),
        "variant": var,
    }
    scene = {"kind": "autocross", "path": pts[::8].tolist(), "surface": surface,
             "course_length_m": round(finish_s - 15.0, 1)}
    d_out = Path(out) / ("d4_autocross" + variant_suffix(corner, surface, pillion))
    write_replay(d_out / "replay.h5", rec, "D4", scene, m, var)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


# ---------------------------------------------------------------------------------------------- D9 (ride & vibration)
def _comfort_band(rms: float) -> str:
    if rms < 0.315:
        return "not uncomfortable (< 0.315 m/s^2)"
    if rms < 0.63:
        return "a little uncomfortable (0.315-0.63 m/s^2)"
    if rms < 1.0:
        return "fairly uncomfortable (0.5-1.0 m/s^2)"
    if rms < 1.6:
        return "uncomfortable (0.8-1.6 m/s^2)"
    if rms < 2.5:
        return "very uncomfortable (1.25-2.5 m/s^2)"
    return "extremely uncomfortable (> 2.0 m/s^2)"


def d9_ride(road_class: str = "B", speed_kmh: float = 40.0, out: Path = DEFAULT_OUT, params="rough_scooter",
            corner="nominal", surface="dry", pillion=False, length: float = 80.0):
    """D9: ISO 8608 class B and C roads at 40 km/h: ISO 2631 Wk-weighted RMS reported against comfort bands;
    no resonance with motor orders."""
    m, var = load_variant(params, corner, surface, pillion)
    patch = Iso8608Patch(x0=5.0, length=length, cls=road_class, seed=0)
    road = Road([patch])
    veh = Vehicle(m, road=road)
    v = speed_kmh * KMH
    x0 = veh.static_equilibrium(v)
    path = RPath(line((-5.0, 0.0), (length + 30.0, 0.0)))
    rider = _rider(m, path, v)
    rec, x, status, wall = simulate(veh, rider, x0, (length + 15.0) / v + 2.0, record_every=1,
                                    stop=lambda t, x, r: "finished" if x[IX["x"]] >= length + 8.0 else None)
    t, ch = rec.arrays()
    fs = 1.0 / (t[1] - t[0])
    in_patch = (ch["x"] >= 10.0) & (ch["x"] <= length)
    az = ch["seat_az"][in_patch]
    azw = iso2631_wk(ch["seat_az"], fs)[in_patch]
    rms_wk = float(np.sqrt(np.mean(azw**2)))
    vdv = float(np.sum(azw**4 / fs) ** 0.25)
    f_1x = (v / m.raw["wheels"]["rear"]["radius"]) * m.raw["motor"]["gear_ratio"] / (2 * math.pi)
    freqs = np.fft.rfftfreq(len(az), d=1.0 / fs)
    psd = np.abs(np.fft.rfft(az - az.mean())) ** 2
    band_1x = (freqs >= 0.85 * f_1x) & (freqs <= 1.15 * f_1x)
    share_1x = float(psd[band_1x].sum() / max(psd.sum(), 1e-12))
    sus = m.susp
    ff, rr = sus["front"], sus["rear"]
    rshock = rr.get("shock") or {"stroke": rr["travel"]}
    lim_rms = 2.0 if road_class == "B" else 3.15
    checks = {
        "completed": status == "finished",
        "within_class_band": rms_wk <= lim_rms,
        "no_motor_order_resonance": share_1x < 0.02,
        "no_bottom_out": bool(ch["fork_travel"].max() < ff["travel"] and ch["shock_travel"].max() < rshock["stroke"]),
    }
    metrics = {
        "event": f"D9 ride and vibration (ISO 8608 class {road_class}, {speed_kmh:.0f} km/h)",
        "status": status, "wall_s": wall, "road_class": road_class, "speed_kmh": speed_kmh,
        "seat_az_wk_rms_ms2": rms_wk, "seat_vdv_ms175": vdv,
        "iso2631_comfort_band": _comfort_band(rms_wk),
        "motor_1x_Hz": f_1x, "motor_1x_psd_fraction": share_1x,
        "fork_travel_peak_mm": 1000 * float(ch["fork_travel"].max()),
        "shock_stroke_peak_mm": 1000 * float(ch["shock_travel"].max()),
        "pass_marks": {"seat_az_wk_rms_ms2": f"<= {lim_rms} (ISO 2631 comfort band reported)",
                       "motor_1x_psd_fraction": "< 0.02 (no resonance with motor orders)",
                       "bottom_out": "none"},
        "checks": {k: bool(v) for k, v in checks.items()},
        "pass": all(checks.values()),
        "variant": var,
    }
    xs = np.linspace(5.0, 5.0 + length, 400)
    scene = {"kind": "straight", "length": length, "start_x": 5.0, "finish_x": 5.0 + length,
             "path": path.pts[::40].tolist(), "profile": [xs.tolist(), road.height(xs).tolist()], "surface": surface}
    name = f"d9_ride_class{road_class}_{speed_kmh:.0f}kmh" + variant_suffix(corner, surface, pillion)
    d_out = Path(out) / name
    write_replay(d_out / "replay.h5", rec, "D9", scene, m, var)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


EVENTS = {"d1": d1_acceleration, "d2": d2_braking, "d3": d3_skidpad, "d4": d4_autocross}
BAND_RUNS = (("nominal", "dry"), ("soft_low", "dry"), ("stiff_high", "dry"), ("nominal", "wet"))


def run_all(names=("d1", "d2", "d3", "d4", "d7", "d8", "d9", "d10"), out=DEFAULT_OUT, params="rough_scooter",
            d7_speeds=(10, 20, 30, 40), d8_speeds=(20, 30, 40), d10_speeds=(60, 70), band=False, two_up=True,
            workers=12):
    """Run events (and with ``band`` every tyre-band corner of each; ``two_up`` adds 2-up D7 / D8 runs).
    D10 runs the steer-torque pulse with the compliant and the rigid frame at each speed."""
    from concurrent.futures import ProcessPoolExecutor

    variants = BAND_RUNS if band else (("nominal", "dry"),)
    jobs = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for n in names:
            for corner, surface in variants:
                tag = variant_suffix(corner, surface)
                if n in ("d7", "d8"):
                    for s in (d7_speeds if n == "d7" else d8_speeds):
                        for pil in ((False, True) if two_up else (False,)):
                            k = f"{n}_{s:g}{variant_suffix(corner, surface, pil)}"
                            jobs.append((k, ex.submit(d7_speed_breaker, float(s), out, params, corner=corner,
                                                      surface=surface, pillion=pil,
                                                      feature="hump" if n == "d7" else "pothole")))
                elif n == "d9":
                    for cls in ("B", "C"):
                        k = f"d9_{cls}{tag}"
                        jobs.append((k, ex.submit(d9_ride, cls, 40.0, out, params, corner=corner, surface=surface)))
                elif n == "d10":
                    for s in d10_speeds:
                        for rigid in (False, True):
                            k = f"d10_{s:g}{variant_suffix(corner, surface, False, rigid)}"
                            jobs.append((k, ex.submit(d10_steer_pulse, float(s), out, params, corner=corner,
                                                      surface=surface, rigid_frame=rigid)))
                else:
                    jobs.append((n + tag, ex.submit(EVENTS[n], out, params, corner=corner, surface=surface)))
        results = {k: f.result() for k, f in jobs}
    summary = {k: {"pass": v["pass"], **{kk: vv for kk, vv in v.items() if kk not in ("pass_marks", "checks")}}
               for k, v in results.items()}
    write_metrics(Path(out) / "summary.json", summary)
    return results
