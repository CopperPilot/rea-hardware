"""D7 sensitivity to the rider's passive trunk stiffness and damping (multibody rider lean / hunch DOFs).

    python -m rea_hardware.vehicle.events.trunk_band [--out DIR]

Band from open literature (lean = roll about the hip, hunch = pitch; upper body 36.8 kg, CoM ~0.30 m above the hip,
I about the hip ~4.8 kg m^2):
- Sharp, Evangelou & Limebeer 2004 (Multibody Syst. Dyn. 12:251) rider upper-body roll: k 380 N m/rad, c 34 N m s/rad,
  chosen to match Nishimi et al. 1985 forced-vibration tests on a mock motorcycle.
- Cossalter, Doria, Fabris & Maso 2006 (ISMA) identification, as quoted second-hand: roll 380 relaxed / 760 tense
  N m/rad, 34 N m s/rad.
- Desai, Papaioannou & Happee 2024 (Multibody Syst. Dyn., open access) seated-occupant model fitted to fore-aft /
  lateral / vertical vibration: lumbar pitch 100 (high back, erect) to 371 N m/rad (low back, erect), 12-100 N m s/rad;
  roll 166-280 N m/rad, 3-47 N m s/rad.
- van Drunen et al. 2015 (Exp. Brain Res. 233:735; numbers as quoted in Desai 2024): seated trunk, sagittal, intrinsic
  100-150 N m/rad, 8-40 N m s/rad, plus reflex feedback.
- Kim, Kim & Yoon 2005 (Int. J. Ind. Ergon. 35:817; via the COMSOL model documentation): torso-pelvis 328 N m/rad.
- Ueki, Takayama & Yabe 2024 (Yamaha Motor Technical Review 60 / SAE 2024-32-0005): software-default spine joints,
  in series ~1145 N m/rad, 72 N m s/rad (defaults, not measured): used as the braced upper bound.
Values are fits / identifications, none a direct passive measurement; a rider holding the bars and bracing on the
floorboard is stiffer than a free-sitting occupant (no number found).  Bounds used here [ESTIMATE]:
  hunch_k 200 / 350 / 1200 N m/rad, hunch_c 20 / 90 / 200 N m s/rad; lean_k 200 / 400 / 800, lean_c 15 / 35 / 75;
plus the model default (multibody.RIDER_DOF_DEFAULTS: hunch 350 / 90 = literature nominal; lean 800 / 75 = tense end)
and the unsourced phase-1 values (lean 1200 / 60, hunch 1500 / 80).
"""

from __future__ import annotations

import argparse
import itertools
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..dynamics.multibody import RIDER_DOF_DEFAULTS, RIDER_DOF_PHASE1
from . import d7_speed_breaker
from .common import DEFAULT_OUT, write_metrics

HUNCH_K = (200.0, 350.0, 1200.0)
HUNCH_C = (20.0, 90.0, 200.0)
LEAN = {"low": (200.0, 15.0), "nominal": (400.0, 35.0), "high": (800.0, 75.0)}
KEYS = ("pass", "front_wheel_lift_s", "rear_wheel_lift_s", "fork_travel_max_mm", "rear_wheel_travel_max_mm",
        "shock_stroke_max_mm", "seat_az_wk_peak_g", "helmet_az_peak_g", "rider_hunch_range_deg")


def run(out: Path = DEFAULT_OUT, speeds=(30.0,), pillions=(False, True), workers=16):
    out = Path(out) / "d7_trunk_band"
    cases = {"model_default": dict(RIDER_DOF_DEFAULTS), "phase1_values": dict(RIDER_DOF_PHASE1)}
    for hk, hc in itertools.product(HUNCH_K, HUNCH_C):
        cases[f"hk{hk:.0f}_hc{hc:.0f}"] = dict(RIDER_DOF_DEFAULTS, lean_k=LEAN["nominal"][0], lean_c=LEAN["nominal"][1],
                                              hunch_k=hk, hunch_c=hc)
    for tag, (lk, lc) in LEAN.items():  # lean sensitivity at the nominal hunch
        cases[f"lean_{tag}"] = dict(RIDER_DOF_DEFAULTS, lean_k=lk, lean_c=lc, hunch_k=350.0, hunch_c=90.0)
    res = {}
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {}
        for s in speeds:
            for pil in pillions:
                for name, prm in cases.items():
                    key = f"{s:.0f}kmh{'_2up' if pil else ''}_{name}"
                    futs[key] = (prm, ex.submit(d7_speed_breaker, s, out, pillion=pil, rider_dof=prm,
                                                tag=f"_{name}"))
        for key, (prm, f) in futs.items():
            m = f.result()
            res[key] = {"rider_dof": prm, **{k: m[k] for k in KEYS}, "checks": m["checks"]}
    summ = {}
    for s in speeds:
        for pil in pillions:
            pre = f"{s:.0f}kmh{'_2up' if pil else ''}_"
            band = {k: v for k, v in res.items() if k.startswith(pre) and k not in (pre + "model_default", pre + "phase1_values")}
            lifts = [v["front_wheel_lift_s"] for v in band.values()]
            summ[pre.rstrip("_")] = {"front_lift_min_s": min(lifts), "front_lift_max_s": max(lifts),
                                     "front_lift_model_default_s": res[pre + "model_default"]["front_wheel_lift_s"],
                                     "front_lift_phase1_values_s": res[pre + "phase1_values"]["front_wheel_lift_s"],
                                     "lift_pass_all": all(v <= 0.050 for v in lifts),
                                     "lift_pass_any": any(v <= 0.050 for v in lifts)}
    write_metrics(out / "metrics.json", {"cases": res, "summary": summ, "source": __doc__})
    return res, summ


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    a = ap.parse_args()
    res, summ = run(Path(a.out))
    for k, v in res.items():
        print(k, round(v["front_wheel_lift_s"], 3), v["pass"])
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
