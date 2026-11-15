"""D10 below the hands-off range (DESIGN.md s11, phase 1 review): under 30 km/h the rider model must hold a straight
line and ride a slalom with normal steer effort.

    python -m rea_hardware.vehicle.events.low_speed [--out DIR] [--band]

- Straight line at 10 and 20 km/h: 4 s of straight running, a small steer-torque kick at the bars (5 N m for 0.1 s,
  a hand slip / road crown change) at t = 1 s; the rider (the same Rider the events use) keeps the line.
- Slalom: cones on the centre line every 18 m, the rider weaves round them on a sinusoidal line of 1.2 m amplitude
  (cones passed 1.2 m away), 15, 20 and 25 km/h.

Pass marks (the limits are ASSUMPTIONS for the owner to confirm):
- completes without falling;
- stays on path: straight-line lateral deviation <= 0.5 m; slalom: no cone strike, i.e. the rear-contact reference
  passes every cone by >= 0.35 m (half the vehicle width ~0.2 m + cone base radius ~0.15 m, ASSUMED). The slalom
  path deviation is reported, not judged: the preview path follower lags a 0.3 g weave by ~1 m on the phase-1 model
  too (rider-model limitation, not the vehicle);
- normal steer effort: peak rider steer torque |T| <= 20 N m and rms <= 8 N m. Steer torques measured on
  motorcycles in ordinary manoeuvres are of the order of a few N m up to ~15-20 N m (Cossalter 2006, "Motorcycle
  Dynamics", steering-torque chapter); 20 N m peak is used as the upper bound of normal effort.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np

from ..dynamics.multibody import IX, Vehicle
from ..rider import Path as RPath
from ..rider import line
from . import KMH, _deg, _Pulsed, _rider, load_variant, variant_suffix
from .common import DEFAULT_OUT, simulate, write_metrics, write_replay

T_PEAK_MAX = 20.0
T_RMS_MAX = 8.0
STRAIGHT_DEV_MAX = 0.5
CONE_CLEAR_MIN = 0.35


def _effort(ch, mask=None):
    T = ch["in_steer_torque"] if mask is None else ch["in_steer_torque"][mask]
    return float(np.abs(T).max()), float(np.sqrt(np.mean(T ** 2)))


def straight(speed_kmh=10.0, out: Path = DEFAULT_OUT, params="rough_scooter", corner="nominal", surface="dry",
             pillion=False, t_end=5.0, kick=5.0, width=0.1, t_kick=1.0):
    m, var = load_variant(params, corner, surface, pillion)
    veh = Vehicle(m)
    v = speed_kmh * KMH
    x0 = veh.static_equilibrium(v)
    path = RPath(line((-5.0, 0.0), (v * t_end + 40.0, 0.0)))
    rider = _Pulsed(_rider(m, path, v), t_kick, width, kick)
    rec, x, status, wall = simulate(veh, rider, x0, t_end, record_every=2)
    t, ch = rec.arrays()
    dev = float(np.abs(ch["y"]).max())
    tp, tr = _effort(ch)
    metrics = {
        "event": f"D10 low-speed straight line {speed_kmh:.0f} km/h (rider model)", "status": status, "wall_s": wall,
        "speed_kmh": speed_kmh, "kick": {"torque_Nm": kick, "width_s": width, "t0_s": t_kick},
        "lateral_deviation_max_m": dev, "roll_max_deg": _deg(np.abs(ch["roll"]).max()),
        "steer_max_deg": _deg(np.abs(ch["steer"]).max()), "steer_torque_peak_Nm": tp, "steer_torque_rms_Nm": tr,
        "speed_min_kmh": float(ch["speed"].min() / KMH),
        "pass_marks": {"lateral_deviation_max_m": f"<= {STRAIGHT_DEV_MAX}", "steer_torque_peak_Nm": f"<= {T_PEAK_MAX}",
                       "steer_torque_rms_Nm": f"<= {T_RMS_MAX}", "status": "completed (no fall)"},
    }
    checks = {"completed": status == "completed", "on_path": dev <= STRAIGHT_DEV_MAX,
              "effort_peak": tp <= T_PEAK_MAX, "effort_rms": tr <= T_RMS_MAX}
    metrics["checks"] = checks
    metrics["pass"] = all(checks.values())
    metrics["variant"] = var
    scene = {"kind": "straight", "length": v * t_end, "start_x": float(x0[IX["x"]]),
             "finish_x": float(x0[IX["x"]] + v * t_end), "path": path.pts[::40].tolist(), "surface": surface,
             "pulse_t": t_kick}
    d_out = Path(out) / (f"d10_low_straight_{speed_kmh:.0f}kmh" + variant_suffix(corner, surface, pillion))
    write_replay(d_out / "replay.h5", rec, "D10", scene, m, var)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


def slalom_path(pitch=18.0, amp=1.2, n_cones=6, entry=15.0, exit_len=30.0, ds=0.05):
    """Cones at x = k pitch (k = 1..n) on y = 0; the line passes each cone at +-amp (cosine, smooth entry)."""
    x_end = (n_cones + 1) * pitch
    xs = np.arange(-entry, x_end + exit_len, ds)
    y = np.zeros_like(xs)
    w = (xs >= pitch / 2) & (xs <= x_end - pitch / 2)
    y[w] = -amp * np.sin(math.pi * (xs[w] - pitch / 2) / pitch) * 1.0
    # ramp the first / last half wave in with a raised cosine (no curvature step)
    ramp = np.clip((xs - pitch / 2) / pitch, 0, 1) * np.clip((x_end - pitch / 2 - xs) / pitch, 0, 1)
    y = y * (0.5 - 0.5 * np.cos(math.pi * ramp))
    cones = [(k * pitch, 0.0) for k in range(1, n_cones + 1)]
    return np.column_stack([xs, y]), cones


def slalom(speed_kmh=20.0, out: Path = DEFAULT_OUT, params="rough_scooter", corner="nominal", surface="dry",
           pillion=False, pitch=18.0, amp=1.2, n_cones=6):
    m, var = load_variant(params, corner, surface, pillion)
    veh = Vehicle(m)
    v = speed_kmh * KMH
    pts, cones = slalom_path(pitch, amp, n_cones)
    path = RPath(pts)
    x0 = veh.static_equilibrium(v)
    x0[IX["x"]] = float(pts[0, 0])
    rider = _rider(m, path, v)
    lat = []
    x_end = (n_cones + 1) * pitch + 10.0

    def stop(t, x, r):
        lat.append((t, r.path.lateral_error(np.array([x[IX["x"]], x[IX["y"]]]))))
        return "finished" if x[IX["x"]] >= x_end else None

    rec, x, status, wall = simulate(veh, rider, x0, (x_end - pts[0, 0]) / v + 5.0, stop=stop, record_every=2)
    t, ch = rec.arrays()
    le = np.array(lat)
    dev = float(np.abs(le[:, 1]).max())
    # clearance to every cone (rider passes the cone at the path's peak)
    cx = np.array([c[0] for c in cones])
    clear = []
    for c in cx:
        i = int(np.argmin(np.abs(ch["x"] - c)))
        clear.append(float(abs(ch["y"][i])))
    tp, tr = _effort(ch)
    metrics = {
        "event": f"D10 low-speed slalom {speed_kmh:.0f} km/h (cones every {pitch:.0f} m, +-{amp} m line)",
        "status": status, "wall_s": wall, "speed_kmh": speed_kmh,
        "path_deviation_max_m": dev, "cone_clearance_min_m": float(min(clear)),
        "roll_max_deg": _deg(np.abs(ch["roll"]).max()), "steer_max_deg": _deg(np.abs(ch["steer"]).max()),
        "steer_torque_peak_Nm": tp, "steer_torque_rms_Nm": tr,
        "lateral_accel_peak_g": float(np.abs(ch["ay_cg"]).max() / m.g),
        "pass_marks": {"cone_clearance_min_m": f">= {CONE_CLEAR_MIN}", "steer_torque_peak_Nm": f"<= {T_PEAK_MAX}",
                       "steer_torque_rms_Nm": f"<= {T_RMS_MAX}", "status": "finished"},
    }
    checks = {"completed": status == "finished", "no_cone_strike": min(clear) >= CONE_CLEAR_MIN,
              "effort_peak": tp <= T_PEAK_MAX, "effort_rms": tr <= T_RMS_MAX}
    metrics["checks"] = checks
    metrics["pass"] = all(checks.values())
    metrics["variant"] = var
    scene = {"kind": "slalom", "path": pts[::20].tolist(), "cones": cones, "surface": surface,
             "start_x": float(pts[0, 0]), "finish_x": float(x_end)}
    d_out = Path(out) / (f"d10_slalom_{speed_kmh:.0f}kmh" + variant_suffix(corner, surface, pillion))
    write_replay(d_out / "replay.h5", rec, "D10", scene, m, var)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


def run(out: Path = DEFAULT_OUT, band=True, workers=12):
    from concurrent.futures import ProcessPoolExecutor

    from . import BAND_RUNS

    variants = BAND_RUNS if band else (("nominal", "dry"),)
    jobs = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for corner, surface in variants:
            for pil in (False, True):
                tag = variant_suffix(corner, surface, pil)
                for s in (10.0, 20.0):
                    jobs.append((f"straight_{s:.0f}{tag}", ex.submit(straight, s, out, corner=corner,
                                                                     surface=surface, pillion=pil)))
                for s in (15.0, 20.0, 25.0):
                    jobs.append((f"slalom_{s:.0f}{tag}", ex.submit(slalom, s, out, corner=corner, surface=surface,
                                                                   pillion=pil)))
        res = {k: f.result() for k, f in jobs}
    summ = {k: {kk: v[kk] for kk in v if kk not in ("variant", "pass_marks")} for k, v in res.items()}
    summ["pass_all"] = all(v["pass"] for v in res.values())
    write_metrics(Path(out) / "d10_low_speed_summary.json", summ)
    return summ


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--no-band", action="store_true")
    a = ap.parse_args()
    s = run(Path(a.out), band=not a.no_band)
    print(json.dumps({k: (v["pass"] if isinstance(v, dict) else v) for k, v in s.items()}, indent=1))


if __name__ == "__main__":
    main()
