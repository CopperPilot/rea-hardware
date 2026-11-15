"""D10 stability: weave and wobble frequency and damping vs speed, rigid vs compliant frame, solo and 2-up, at the
tyre-band stability corners (dynamics/tyre.py: all 2^3 corners of cornering stiffness, camber stiffness and
relaxation length; the other tyre parameters at nominal).

    python -m rea_hardware.vehicle.events.stability [--out DIR] [--workers N]

Linearization about upright straight running (dynamics/linear.py).  Mode identification, per speed:
- wobble: the oscillatory mode between 3 and 25 Hz with the largest steer share of its angular motion (steer /
  (steer + roll + rider lean + rider hunch + pitch + frame twist + frame bend)), excluding the frame's own hinge mode
  (twist + bend share above steer);
- weave: the oscillatory mode below 6 Hz with the largest roll share (roll / sum of the same angles).
The rider is modelled two ways: "passive" (the upper-body lean / hunch DOFs with the passive trunk spring-damper,
as in the events) and "rigid" (upper body locked to the seat, the classic Sharp 1971 / 2004 assumption), because
with a passive rider the weave merges with the rider-lean mode near 2.5 Hz.
Pass mark (DESIGN.md D10, safety-critical, judged at the worst corner): weave and wobble damping ratio > 0 from
5 km/h to 77 km/h (top speed + 10 %).  This module reports 10-80 km/h.
"""

from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .. import model as vmodel
from ..dynamics import linear
from ..dynamics.multibody import IX, NQ, Vehicle
from ..dynamics.tyre import corner_overrides, stability_corners
from .common import DEFAULT_OUT, write_metrics

KMH = 1 / 3.6
ANG = ("steer", "roll", "lean", "hunch", "pitch", "twist", "bend")
SPEEDS_KMH = tuple(range(10, 81, 5))


def classify(A, keep):
    """(weave, wobble) as dicts {f_Hz, zeta, real, imag, shares} (None if not found)."""
    lam, vec = np.linalg.eig(A)
    pos = {n: keep.index(IX[n]) for n in ANG if IX[n] in keep}
    rows = []
    for k, z in enumerate(lam):
        if z.imag <= 1e-6 or abs(z) > 400:
            continue
        e = vec[:, k]
        mag = {n: abs(e[j]) for n, j in pos.items()}
        tot = sum(mag.values()) or 1.0
        sh = {n: v / tot for n, v in mag.items()}
        f = z.imag / (2 * math.pi)
        rows.append({"f_Hz": f, "zeta": -z.real / abs(z), "real": z.real, "imag": z.imag,
                     "shares": {n: round(v, 3) for n, v in sh.items()}})
    wob = [r for r in rows if _is_wobble(r)]
    wea = [r for r in rows if _is_weave(r)]
    wobble = max(wob, key=lambda r: r["shares"].get("steer", 0)) if wob else None
    weave = max(wea, key=_weave_score) if wea else None
    return weave, wobble, rows


def _lat(r):
    sh = r["shares"]
    return sum(sh.get(n, 0) for n in ("roll", "steer", "lean", "twist", "bend"))


def _is_wobble(r):
    sh = r["shares"]
    return 3.0 <= r["f_Hz"] <= 25.0 and sh.get("steer", 0) > sh.get("twist", 0) + sh.get("bend", 0) \
        and sh.get("steer", 0) > 0.3


def _weave_score(r):
    sh = r["shares"]
    return sh.get("roll", 0) + sh.get("steer", 0) - sh.get("lean", 0)


def _is_weave(r):
    return 0.1 <= r["f_Hz"] <= 6.0 and _lat(r) > 0.6 and r["shares"].get("roll", 0) > 0.1


def track(rows_by_speed: list, mode: str) -> list:
    """Follow one mode through speed by continuity of its eigenvalue, starting at the top speed (where weave and
    wobble are well separated) and stepping down: at each speed take the lateral mode nearest to the previous
    eigenvalue (scaled by its size) among the candidates of that kind."""
    ok = _is_wobble if mode == "wobble" else _is_weave
    out = [None] * len(rows_by_speed)
    prev = None
    for i in range(len(rows_by_speed) - 1, -1, -1):
        cand = [r for r in rows_by_speed[i] if ok(r)]
        if not cand:
            continue
        if prev is None:
            pick = max(cand, key=(lambda r: r["shares"].get("steer", 0)) if mode == "wobble" else _weave_score)
        else:
            pick = min(cand, key=lambda r: abs(complex(r["real"], r["imag"]) - prev) / max(abs(prev), 1.0))
        out[i] = pick
        prev = complex(pick["real"], pick["imag"])
    return out


def min_lateral(rows):
    """Least-damped oscillatory lateral mode below 25 Hz (excluding the frame's own hinge mode)."""
    lat = [r for r in rows if r["f_Hz"] <= 25.0 and _lat(r) > 0.5 and
           r["shares"].get("twist", 0) + r["shares"].get("bend", 0) < 0.5]
    return min(lat, key=lambda r: r["zeta"]) if lat else None


def _model(params, pillion, signs):
    from . import PILLION, REAR_KZ_2UP, two_up_overrides

    base = vmodel.load(params)
    ov = corner_overrides(base.raw, signs or {}, "dry", rear_kz_factor=REAR_KZ_2UP if pillion else 1.0)
    if pillion:
        ov.update(two_up_overrides(base.raw))
        ov["bodies"] = {"pillion": {k: PILLION[k] for k in ("mass", "com", "inertia")}}
    return vmodel.load(params, ov)


def _equilibria(params, pillion, speeds):
    m = _model(params, pillion, {})
    veh = Vehicle(m)
    return {s: veh.static_equilibrium(s * KMH)[:NQ].tolist() for s in speeds}


def _case(params, pillion, corner, signs, frame, rider, speeds, eq):
    m = _model(params, pillion, signs)
    locked = ("lean", "hunch") if rider == "rigid" else ()
    veh = Vehicle(m, locked=locked, frame_compliance=(frame == "compliant"))
    allrows = []
    for s in speeds:
        x0 = veh.rolling_state(s * KMH, np.asarray(eq[s]))
        A, keep, _ = linear.reduced_A(veh, s * KMH, x0)
        allrows.append(classify(A, keep)[2])
    wv, wb = track(allrows, "weave"), track(allrows, "wobble")
    out = [{"speed_kmh": s, "weave": wv[i], "wobble": wb[i], "least_damped_lateral": min_lateral(allrows[i])}
           for i, s in enumerate(speeds)]
    return {"pillion": pillion, "corner": corner, "signs": signs, "frame": frame, "rider": rider, "rows": out}


def run(out: Path = DEFAULT_OUT, params="rough_scooter", speeds=SPEEDS_KMH, workers=20, corners=True):
    out = Path(out) / "d10_stability"
    out.mkdir(parents=True, exist_ok=True)
    cs = {"nominal": {}}
    if corners:
        cs.update(stability_corners())
    with ProcessPoolExecutor(max_workers=workers) as ex:
        eqs = {p: ex.submit(_equilibria, params, p, speeds) for p in (False, True)}
        eqs = {p: f.result() for p, f in eqs.items()}
        futs = []
        for p in (False, True):
            for cname, signs in cs.items():
                for frame in ("rigid", "compliant"):
                    for rider in ("passive", "rigid"):
                        if cname != "nominal" and rider == "rigid":
                            continue  # the band corners are run with the event rider (passive) only
                        futs.append(ex.submit(_case, params, p, cname, signs, frame, rider, speeds, eqs[p]))
        cases = [f.result() for f in futs]
    res = {"speeds_kmh": list(speeds), "cases": cases, "summary": summarize(cases)}
    write_metrics(out / "metrics.json", res)
    (out / "table.md").write_text(table_md(res))
    plot(res, out / "weave_wobble.png")
    return res


HANDS_OFF_FROM_KMH = 30.0  # DESIGN.md s11 (phase 1 review): hands-off stability from 30 km/h up; below 30 km/h the
#                            rider model must hold a straight line and a slalom (events.low_speed)


def _worst(cases, mode, min_kmh=0.0, **sel):
    best = None
    for c in cases:
        if any(c[k] != v for k, v in sel.items()):
            continue
        for r in c["rows"]:
            if r["speed_kmh"] < min_kmh:
                continue
            m = r[mode]
            if m is None:
                continue
            if best is None or m["zeta"] < best[0]:
                best = (m["zeta"], c["corner"], r["speed_kmh"], m["f_Hz"])
    return best


def summarize(cases):
    s = {}
    for p in (False, True):
        for frame in ("rigid", "compliant"):
            for mode in ("weave", "wobble"):
                w = _worst(cases, mode, pillion=p, frame=frame, rider="passive")
                if w:
                    s[f"{'2up' if p else 'solo'}_{frame}_{mode}"] = {
                        "min_zeta": w[0], "worst_corner": w[1], "at_kmh": w[2], "f_Hz": w[3]}
                w = _worst(cases, mode, HANDS_OFF_FROM_KMH, pillion=p, frame=frame, rider="passive")
                if w:
                    s[f"{'2up' if p else 'solo'}_{frame}_{mode}_from30"] = {
                        "min_zeta": w[0], "worst_corner": w[1], "at_kmh": w[2], "f_Hz": w[3]}
    s["hands_off_from_kmh"] = HANDS_OFF_FROM_KMH
    s["pass_D10_worst_corner"] = all(v["min_zeta"] > 0 for k, v in s.items()
                                     if isinstance(v, dict) and "compliant" in k and k.endswith("_from30"))
    s["pass_D10_worst_corner_all_speeds_10_80"] = all(v["min_zeta"] > 0 for k, v in s.items()
                                                      if isinstance(v, dict) and "compliant" in k
                                                      and not k.endswith("_from30"))
    # lowest speed from which weave, wobble and every lateral mode stay positively damped at every corner
    for p in (False, True):
        for frame in ("rigid", "compliant"):
            band = [c for c in cases if c["pillion"] == p and c["frame"] == frame and c["rider"] == "passive"]
            speeds = [r["speed_kmh"] for r in band[0]["rows"]]
            ok = [all(all((r[m] is None or r[m]["zeta"] > 0) for m in ("weave", "wobble", "least_damped_lateral"))
                      for r in (c["rows"][i] for c in band)) for i in range(len(speeds))]
            lo = None
            for i in range(len(speeds) - 1, -1, -1):
                if not ok[i]:
                    break
                lo = speeds[i]
            s[f"{'2up' if p else 'solo'}_{frame}_stable_from_kmh"] = lo
    return s


def table_md(res) -> str:
    L = ["# D10 weave / wobble (linearized, upright straight running)", "",
         "f in Hz, zeta = damping ratio (fraction of critical). Nominal tyres; 'band min' = lowest zeta over the 8 "
         "stability corners (Ky 11-15.5 /rad, Kg 0.9-1.3 /rad, relaxation 54-96 mm). Passive rider unless noted.", ""]
    cases = res["cases"]

    def get(p, corner, frame, rider):
        for c in cases:
            if (c["pillion"], c["corner"], c["frame"], c["rider"]) == (p, corner, frame, rider):
                return c
        return None

    for p in (False, True):
        L.append(f"## {'2-up' if p else 'solo'}")
        L.append("")
        L.append("| km/h | weave rigid f / zeta | weave compl. f / zeta | weave band min (compl.) | wobble rigid f / zeta |"
                 " wobble compl. f / zeta | wobble band min (compl.) | weave rigid-rider compl. f / zeta |"
                 " least-damped lateral compl. f / zeta |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        cr, cc, rr = get(p, "nominal", "rigid", "passive"), get(p, "nominal", "compliant", "passive"), \
            get(p, "nominal", "compliant", "rigid")
        band = [c for c in cases if c["pillion"] == p and c["frame"] == "compliant" and c["rider"] == "passive"]
        for i, s in enumerate(res["speeds_kmh"]):
            def fz(c, mode, i=i):
                m = c["rows"][i][mode] if c else None
                return f"{m['f_Hz']:.2f} / {m['zeta']:.3f}" if m else "-"

            def bmin(mode, i=i, band=band):
                vals = [(c["rows"][i][mode]["zeta"], c["corner"]) for c in band if c["rows"][i][mode]]
                if not vals:
                    return "-"
                z, cn = min(vals)
                return f"{z:.3f} ({cn})"

            L.append(f"| {s} | {fz(cr, 'weave')} | {fz(cc, 'weave')} | {bmin('weave')} | {fz(cr, 'wobble')} | "
                     f"{fz(cc, 'wobble')} | {bmin('wobble')} | {fz(rr, 'weave')} | {fz(cc, 'least_damped_lateral')} |")
        L.append("")
    L.append("## Worst corner (passive rider)")
    L.append("")
    for k, v in res["summary"].items():
        if k.endswith("stable_from_kmh"):
            L.append(f"- {k}: {v} km/h" if v is not None else f"- {k}: not stable at 80 km/h")
        if isinstance(v, dict):
            L.append(f"- {k}: min zeta {v['min_zeta']:.3f} at {v['at_kmh']} km/h, {v['f_Hz']:.2f} Hz, corner "
                     f"{v['worst_corner']}")
    L.append(f"- D10 hands-off (compliant frame, worst corner, {HANDS_OFF_FROM_KMH:.0f}-80 km/h, DESIGN.md s11): "
             f"{'PASS' if res['summary']['pass_D10_worst_corner'] else 'FAIL'}; all of 10-80 km/h: "
             f"{'positive' if res['summary'].get('pass_D10_worst_corner_all_speeds_10_80') else 'not all positive'}"
             " (below 30 km/h the rider-model straight line + slalom decide: events.low_speed)")
    return "\n".join(L) + "\n"


def plot(res, path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cases = res["cases"]
    sp = np.array(res["speeds_kmh"])
    fig, ax = plt.subplots(2, 2, figsize=(13, 8), sharex=True)
    col = {"rigid": "#5d6d7e", "compliant": "#c0392b"}
    for j, p in enumerate((False, True)):
        for mode, ls in (("weave", "-"), ("wobble", "--")):
            for frame in ("rigid", "compliant"):
                band = [c for c in cases if c["pillion"] == p and c["frame"] == frame and c["rider"] == "passive"]
                nom = [c for c in band if c["corner"] == "nominal"][0]
                f = np.array([r[mode]["f_Hz"] if r[mode] else np.nan for r in nom["rows"]])
                z = np.array([r[mode]["zeta"] if r[mode] else np.nan for r in nom["rows"]])
                Z = np.array([[r[mode]["zeta"] if r[mode] else np.nan for r in c["rows"]] for c in band])
                F = np.array([[r[mode]["f_Hz"] if r[mode] else np.nan for r in c["rows"]] for c in band])
                lab = f"{mode} {frame}"
                ax[0, j].plot(sp, f, ls, color=col[frame], label=lab, lw=1.8)
                ax[0, j].fill_between(sp, np.nanmin(F, 0), np.nanmax(F, 0), color=col[frame], alpha=0.12, lw=0)
                ax[1, j].plot(sp, z, ls, color=col[frame], label=lab, lw=1.8)
                ax[1, j].fill_between(sp, np.nanmin(Z, 0), np.nanmax(Z, 0), color=col[frame], alpha=0.12, lw=0)
        for frame in ("rigid", "compliant"):
            band = [c for c in cases if c["pillion"] == p and c["frame"] == frame and c["rider"] == "passive"]
            Z = np.array([[r["least_damped_lateral"]["zeta"] if r.get("least_damped_lateral") else np.nan
                           for r in c["rows"]] for c in band])
            ax[1, j].plot(sp, np.nanmin(Z, 0), ":", color=col[frame], lw=1.6,
                          label=f"least-damped lateral mode, worst corner, {frame}")
        ax[1, j].legend(fontsize=7)
        ax[0, j].set_title(f"{'2-up' if p else 'solo'}: frequency (shaded: tyre band)")
        ax[1, j].set_title(f"{'2-up' if p else 'solo'}: damping ratio (shaded: tyre band)")
        ax[1, j].axhline(0.0, color="k", lw=0.8)
        ax[1, j].set_xlabel("speed [km/h]")
        ax[0, j].set_ylabel("f [Hz]")
        ax[1, j].set_ylabel("zeta [-]")
        for a in ax[:, j]:
            a.grid(alpha=0.3)
        ax[0, j].legend(fontsize=8)
    fig.suptitle("D10 weave (solid, tracked from 80 km/h down) and wobble (dashed): rigid vs compliant frame, passive "
                 "rider\ndotted: least-damped lateral mode at the worst tyre corner (the weave track is ambiguous where it "
                 "crosses the rider-lean mode)")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--params", default="rough_scooter")
    ap.add_argument("--workers", type=int, default=20)
    a = ap.parse_args()
    res = run(Path(a.out), a.params, workers=a.workers)
    print(json.dumps(res["summary"], indent=1))


if __name__ == "__main__":
    main()
