"""The simulation scorecard next to the parity result (DESIGN.md s12 rule: visual parity never replaces the
simulations).  A phase passes only when parity passes AND every simulation check passes on the same model.

Collected (whatever exists under the runs folder; a required area with no result is MISSING, which fails):

* structure  ``<runs>/structure/results.json``: S11 static SF + peaks, weld fatigue, the no-bend abuse case
  (SF >= 1.0, decided 10 Nov), first frame mode and stiffness (reported).
* dynamics   ``<runs>/dynamics/summary.json`` (every event and tyre-band corner), ``d10_stability/metrics.json``;
  suspension travel, bump-stop use and frame compliance from the D7 / D8 rows; D1-D12 events with no result are
  MISSING.
* pack       ``<runs>/battery/results.json``: thermal limit margins; D5 needs 45 degC ambient.
* gearbox    ``<runs>/gearbox/results.json``: S12 life at 22.5 Nm (decided 10 Nov: 100,000 km).
* powertrain ``<runs>/../mushak-phase0/powertrain/summary.json`` (D1 / D5 / D6 / D11 / D12 energy runs).
* assembly feasibility: no tool yet -> MISSING.

Stale results (count as FAIL): a result computed on a different frame than the one rendered, a result whose frame
export no longer matches its frame YAML, or a result file older than the model inputs it depends on.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[4]
EVENTS = {f"D{i}" for i in range(1, 13)}
EVENT_NAMES = {"D1": "acceleration", "D2": "braking", "D3": "skidpad", "D4": "autocross", "D5": "endurance",
               "D6": "range", "D7": "speed breakers", "D8": "potholes", "D9": "ride and vibration",
               "D10": "stability (steer pulse)", "D11": "gradeability / park assist", "D12": "top speed"}


@dataclass
class SimRow:
    area: str
    check: str
    status: str  # PASS / FAIL / MISSING / REPORTED
    value: str = ""
    limit: str = ""
    source: str = ""
    stale: str = ""  # non-empty: why this result does not describe the rendered model

    def as_dict(self):
        return asdict(self)

    @property
    def ok(self) -> bool:
        return self.status in ("PASS", "REPORTED") and not self.stale


def _load(p: Path):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return None


def _mtime(p: Path) -> float:
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0.0


def git_time(path: Path) -> float:
    """Last commit time of a tracked file (its checkout mtime says nothing), else its mtime."""
    try:
        out = subprocess.run(["git", "-C", str(REPO), "log", "-1", "--format=%ct", "--", str(path)],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        if out:
            return float(out)
    except Exception:  # noqa: BLE001
        pass
    return _mtime(path)


def _fmt(x, n=2):
    return f"{x:.{n}f}" if isinstance(x, (int, float)) and x is not None else str(x)


# ----------------------------------------------------------------------------------------------- areas
def structure_rows(sdir: Path, rendered: dict, frame_yaml: str | None) -> list[SimRow]:
    r = _load(sdir / "results.json")
    src = str(sdir / "results.json")
    if not r:
        return [SimRow("structure", "S11 structure results", "MISSING", source=src)]
    stale = ""
    if (r.get("frame"), str(r.get("revision"))) != (rendered.get("name"), str(rendered.get("revision"))):
        stale = f"computed on {r.get('frame')} rev {r.get('revision')}, rendered frame is {rendered.get('name')} " \
                f"rev {rendered.get('revision')}"
    elif frame_yaml:
        d = export_vs_yaml(sdir / "export" / "hardpoints.json", Path(frame_yaml))
        if d is not None and d > 1.0:
            stale = f"frame YAML changed since the run (hardpoints differ by up to {d:.0f} mm)"
        elif git_time(Path(frame_yaml)) > _mtime(sdir / "results.json") + 60:
            stale = "frame YAML committed after the structure run"
    s11 = r.get("S11", {})
    cases = r.get("cases", {})
    static = {k: v.get("min_SF_frame") for k, v in cases.items() if not k.startswith("road")}
    worst = min(static.items(), key=lambda kv: kv[1] if kv[1] is not None else 9e9) if static else (None, None)
    fat = r.get("fatigue", {})
    rows = [
        SimRow("structure", "S11 static load cases + road peaks (SF >= 1.5)",
               "PASS" if s11.get("static_and_peaks_pass") else "FAIL",
               f"min static SF {_fmt(worst[1])} ({worst[0]})", ">= 1.5", src, stale),
        SimRow("structure", "S11 weld fatigue (>= 100,000 km at the worst tyre corner)",
               "PASS" if s11.get("fatigue_pass") else "FAIL",
               f"worst weld {fat.get('worst_weld')}: {_fmt(fat.get('min_life_worst_km', 0) / 1e3, 0)}k km worst corner,"
               f" {_fmt(fat.get('min_life_nominal_km', 0) / 1e3, 0)}k km nominal", ">= 100k km", src, stale),
        SimRow("structure", "No permanent bend: 100 mm pothole, 20 km/h, 2-up, bottomed (SF >= 1.0)",
               "PASS" if (s11.get("abuse_bottomed_SF") or 0) >= 1.0 else "FAIL", f"SF {_fmt(s11.get('abuse_bottomed_SF'))}",
               ">= 1.0 (decided 10 Nov)", src, stale),
        SimRow("structure", "First frame mode", "REPORTED", f"{_fmt(s11.get('first_frame_mode_Hz'), 1)} Hz",
               "clear of wheel hop and motor orders (reported)", src, stale),
    ]
    st = r.get("stiffness") or {}
    if st:
        rows.append(SimRow("structure", "Frame stiffness (wobble / weave inputs)", "REPORTED",
                           f"head lateral {_fmt(st.get('head_lateral_N_per_mm'), 0)} N/mm, torsion "
                           f"{_fmt(st.get('head_torsion_roll_kNm_per_deg'))} kNm/deg", "into dynamics", src, stale))
    return rows


def export_vs_yaml(hp_json: Path, frame_yaml: Path) -> float | None:
    """Largest difference (mm) between an export's hardpoints and the same points resolved from the frame YAML."""
    import yaml

    from ..structure import frame as FR

    hp = _load(hp_json)
    if not hp or not frame_yaml.exists():
        return None
    pts, _ = FR._resolve_points(yaml.safe_load(frame_yaml.read_text()))
    pairs = [(hp["swingarm_pivot"]["left"], pts.get("pivot_L")), (hp["shock"]["top_eye"], pts.get("shock_top_R")),
             (hp["shock"]["lower_eye_on_swingarm"], pts.get("sa_shock_R")),
             (hp["steering_axis"]["head_tube_top"], pts.get("ht_top"))]
    d = [np.abs(np.asarray(a, float) - np.asarray(b, float)).max() for a, b in pairs if b is not None]
    return float(max(d)) if d else None


def _replay_frame(run: Path) -> tuple[str | None, str | None]:
    p = run / "replay.h5"
    if not p.exists():
        return None, None
    try:
        import h5py
        import yaml

        with h5py.File(p, "r") as f:
            m = yaml.safe_load(f.attrs["model_yaml"])
        fh = m.get("geometry", {}).get("frame_hardpoints") or {}
        return fh.get("frame_name"), str(fh.get("frame_revision"))
    except Exception:  # noqa: BLE001
        return None, None


def dynamics_rows(ddir: Path, rendered: dict, params_file: Path | None = None, elsewhere=()) -> list[SimRow]:
    """``elsewhere``: events another area reports (the powertrain energy runs) are not MISSING here."""
    s = _load(ddir / "summary.json")
    src = str(ddir / "summary.json")
    if not s:
        return [SimRow("dynamics", "D1-D12 dynamics summary", "MISSING", source=src)]
    # which frame did the runs use (replay attributes)
    frames = {}
    for run in sorted(p for p in ddir.iterdir() if p.is_dir()):
        n, rev = _replay_frame(run)
        if n:
            frames.setdefault((n, rev), []).append(run.name)
    stale = ""
    if frames:
        other = [f"{n} rev {r} ({len(v)} runs)" for (n, r), v in frames.items()
                 if (n, r) != (rendered.get("name"), str(rendered.get("revision")))]
        if other:
            stale = f"run on {', '.join(other)}; rendered frame is {rendered.get('name')} rev {rendered.get('revision')}"
    if not stale and params_file and git_time(params_file) > _mtime(ddir / "summary.json") + 60:
        stale = f"{params_file.name} committed after the dynamics runs"
    by_event: dict[str, list] = {}
    for k, v in s.items():
        if not isinstance(v, dict):
            continue
        ev = k.split("_")[0].upper()
        by_event.setdefault(ev, []).append((k, v))
    rows = []
    for ev in sorted(EVENTS, key=lambda e: int(e[1:])):
        items = by_event.get(ev, [])
        if not items:
            if ev not in elsewhere:
                rows.append(SimRow("dynamics", f"{ev} {EVENT_NAMES[ev]}", "MISSING", "no run", "DESIGN.md s6", src))
            continue
        fails = [k for k, v in items if v.get("pass") is False]
        rows.append(SimRow("dynamics", f"{ev} {EVENT_NAMES[ev]} ({len(items)} runs over the tyre band)", "FAIL" if fails else "PASS",
                           f"{len(items) - len(fails)}/{len(items)} pass" + (f"; fail: {', '.join(fails[:8])}"
                                                                             + (" ..." if len(fails) > 8 else "")
                                                                             if fails else ""),
                           "all corners pass (DESIGN.md s6 / s11 tyres)", src, stale))
    st = _load(ddir / "d10_stability" / "metrics.json")
    if st:
        sm = st.get("summary", {})
        froms = [v for k, v in sm.items() if k.endswith("_stable_from_kmh")]
        ok = bool(froms) and all(v is not None and v <= 30 for v in froms)
        rows.append(SimRow("dynamics", "D10 weave / wobble damping, worst tyre corner (linearised)",
                           "PASS" if ok else "FAIL",
                           f"stable from {max(froms) if froms else '?'} km/h (solo / 2-up, rigid / compliant); min "
                           f"wobble zeta {_fmt(sm.get('solo_compliant_wobble', {}).get('min_zeta'), 3)}; the run's "
                           f"all-speed flag is {sm.get('pass_D10_worst_corner')}",
                           "hands-off stable >= 30 km/h (decided 10 Nov)", str(ddir / "d10_stability/metrics.json"),
                           stale))
    # suspension travel / bump stops / compliance over D7 + D8
    tv = [(k, v) for k, v in s.items() if isinstance(v, dict) and "fork_travel_max_mm" in v]
    if tv:
        fmax = max(tv, key=lambda kv: kv[1]["fork_travel_max_mm"])
        rmax = max(tv, key=lambda kv: kv[1]["rear_wheel_travel_max_mm"])
        smax = max(tv, key=lambda kv: kv[1].get("shock_stroke_max_mm", 0))
        fb = [k for k, v in tv if v.get("front_bumpstop_engaged")]
        rb = [k for k, v in tv if v.get("rear_bumpstop_engaged")]
        tw = max(v.get("frame_twist_max_deg", 0) for _, v in tv)
        rows += [
            SimRow("dynamics", "Suspension travel used (D7 / D8)", "REPORTED",
                   f"fork {fmax[1]['fork_travel_max_mm']:.0f}/{fmax[1]['fork_travel_available_mm']:.0f} mm ({fmax[0]}); "
                   f"rear {rmax[1]['rear_wheel_travel_max_mm']:.0f}/{rmax[1]['rear_wheel_travel_available_mm']:.0f} mm "
                   f"({rmax[0]}); shock {smax[1].get('shock_stroke_max_mm', 0):.0f}/"
                   f"{smax[1].get('shock_stroke_available_mm', 0):.0f} mm", "no bottoming (pass flags)", src, stale),
            SimRow("dynamics", "Bump-stop use (D7 / D8)", "REPORTED",
                   f"front in {len(fb)}/{len(tv)} runs, rear in {len(rb)}/{len(tv)} runs", "reported", src, stale),
            SimRow("dynamics", "Frame compliance in the runs", "REPORTED", f"max twist {tw:.3g} deg", "reported", src,
                   stale),
        ]
    return rows


def pack_rows(bdir: Path, structure_dir: Path) -> list[SimRow]:
    b = _load(bdir / "results.json")
    src = str(bdir / "results.json")
    if not b:
        return [SimRow("pack", "Pack thermal", "MISSING", source=src)]
    stale = ""
    if _mtime(bdir / "results.json") + 60 < _mtime(structure_dir / "export" / "hardpoints.json"):
        stale = "pack results older than the frame export it was packaged into"
    rows = []
    amb = []
    for case, t in (b.get("thermal") or {}).items():
        if not isinstance(t, dict) or "limits" not in t:
            continue
        margins = {k: v.get("margin_k") for k, v in t["limits"].items() if "margin_k" in v}
        envs = [v for v in t["limits"].values() if "ambient_c" in v]
        if envs:
            amb.append(envs[0]["ambient_c"])
        bad = [k for k, m in margins.items() if m is not None and m < 0]
        rows.append(SimRow("pack", f"Pack thermal: {case}", "FAIL" if bad else "PASS",
                           f"cell core peak {t.get('cell_core_peak_est_c')} degC; margins " +
                           ", ".join(f"{k.split(' (')[0]} {m:+.1f} K" for k, m in margins.items()),
                           "all margins >= 0", src, stale))
    if not amb or max(amb) < 45:
        rows.append(SimRow("pack", "D5 endurance thermal at 45 degC ambient", "MISSING",
                           f"pack runs at {max(amb) if amb else '?'} degC ambient", "45 degC (DESIGN.md D5)", src))
    cl = b.get("clearances") or {}
    if cl:
        rows.append(SimRow("pack", "Pack clearances to the frame", "PASS" if cl.get("all_ok") and cl.get("crush_ok",
                                                                                                        True) else "FAIL",
                           f"min {_fmt(cl.get('min_clearance_mm'), 1)} mm", f">= {_fmt(cl.get('required_mm'), 1)} mm",
                           src, stale))
    return rows


def gearbox_rows(gdir: Path) -> list[SimRow]:
    g = _load(gdir / "results.json")
    src = str(gdir / "results.json")
    if not g:
        return [SimRow("gearbox", "S12 gearbox", "MISSING", source=src)]
    life = g.get("life", {})
    rows = []
    if "nominal_22p5_scaled_km" in life:
        v = life["nominal_22p5_scaled_km"]
        rows.append(SimRow("gearbox", "S12 life at 22.5 Nm continuous", "PASS" if v >= 100000 else "FAIL",
                           f"{v / 1e3:.0f}k km", ">= 100k km (decided 10 Nov)", src))
    if "nominal_16Nm_km" in life:
        v = life["nominal_16Nm_km"]
        rows.append(SimRow("gearbox", "S12 life at 16 Nm (nominal)", "PASS" if v >= life.get("target_km", 1e5)
                           else "FAIL", f"{v / 1e3:.0f}k km", ">= 100k km", src))
    rat = (_load(gdir / "ratings.json") or {}).get("ratings", {}).get("rows", [])
    if rat:
        sh = min(r.get("S_H_22p5_static", 9) for r in rat)
        sf = min(r.get("S_F_22p5_static", 9) for r in rat)
        rows.append(SimRow("gearbox", "S12 ISO 6336 static safety at peak (bending / pitting)",
                           "PASS" if sf >= 1.4 and sh >= 1.1 else "FAIL", f"S_F {sf:.2f}, S_H {sh:.2f}",
                           ">= 1.4 / 1.1", str(gdir / "ratings.json")))
    return rows


def powertrain_rows(pdir: Path, params_file: Path | None) -> list[SimRow]:
    s = _load(pdir / "summary.json")
    src = str(pdir / "summary.json")
    if not s:
        return [SimRow("powertrain", "Powertrain energy events", "MISSING", source=src)]
    stale = ""
    if "phase0" in str(pdir):
        stale = "phase-0 run on the rough scooter, not re-run on the phase-1 model"
    if params_file and git_time(params_file) > _mtime(pdir / "summary.json") + 60:
        stale = (stale + "; " if stale else "") + f"{params_file.name} committed after the run"
    rows = []
    for k, v in s.items():
        if not isinstance(v, dict):
            continue
        marks = [m for m in v.get("marks", []) if m.get("pass") is not None]
        txt = "; ".join(f"{m['name']} {m['value']:.3g} {m.get('unit', '')}" for m in marks[:3])
        rows.append(SimRow("powertrain", k, "PASS" if v.get("pass") else "FAIL", txt, "DESIGN.md s6", src, stale))
    return rows


def collect(runs: Path, rendered: dict, frame_yaml: str | None = None) -> list[SimRow]:
    runs = Path(runs)
    params = REPO / "src/rea_hardware/vehicle/data/rough_scooter.yaml"
    pt = runs / "powertrain"
    if not (pt / "summary.json").exists():
        pt = runs.parent / "mushak-phase0" / "powertrain"
    elsewhere = {k.split("_")[0].upper() for k in (_load(pt / "summary.json") or {})}
    rows = structure_rows(runs / "structure", rendered, frame_yaml)
    rows += dynamics_rows(runs / "dynamics", rendered, params, elsewhere)
    rows += pack_rows(runs / "battery", runs / "structure")
    rows += gearbox_rows(runs / "gearbox")
    rows += powertrain_rows(pt, params)
    rows.append(SimRow("assembly", "Assembly feasibility (path, fasteners, collisions)", "MISSING",
                       "no tool yet", "DESIGN.md s8 integration", ""))
    return rows


# which sim numbers sit next to which view (parity.md)
VIEW_SIM = {
    "side-left": ["structure", "Suspension travel", "Bump-stop", "D7", "D8"],
    "side-right": ["structure", "Suspension travel", "D7", "D8"],
    "front-3/4-left": ["D10", "Frame stiffness", "D3"],
    "front-3/4-right": ["D10", "Frame stiffness", "D3"],
    "rear-3/4-left": ["Suspension travel", "Bump-stop", "gearbox", "D8"],
    "rear-3/4-right": ["Suspension travel", "Bump-stop", "D8"],
    "top-down": ["pack", "D1"],
    "rear-section": ["Suspension travel", "No permanent bend"],
    "head-on": ["D10", "Frame stiffness"],
}


def rows_for_view(rows: list[SimRow], view: str) -> list[SimRow]:
    keys = VIEW_SIM.get(view, [])
    return [r for r in rows if any(k == r.area or r.check.startswith(k) for k in keys)][:6]
