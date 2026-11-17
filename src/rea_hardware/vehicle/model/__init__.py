"""Vehicle parameters -> one VehicleModel (numbers the dynamics, rider, events and renderer share)."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

from ..dynamics.codegen import BODY_NAMES, P_NAMES
from ..paths import relocate

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@dataclass
class VehicleModel:
    name: str
    raw: dict  # the parameter file as loaded (with derived values filled in)
    p: np.ndarray  # kinematic parameter vector (codegen.P_NAMES order)
    mass: np.ndarray  # per body (codegen.BODY_NAMES order); rider merged into chassis
    inertia: np.ndarray  # (NB, 3, 3) about CoM, body axes
    com_ref: np.ndarray  # (NB, 3) CoM in chassis coordinates at the reference configuration
    hardpoints: dict = field(default_factory=dict)  # named reference points for drawing / reporting
    g: float = 9.81

    @property
    def total_mass(self) -> float:
        return float(self.mass.sum())

    def tyre(self, which: str) -> dict:
        return self.raw["tyres"][which]

    def wheel(self, which: str) -> dict:
        return self.raw["wheels"][which]

    @property
    def susp(self) -> dict:
        return self.raw["suspension"]


def _merge(m1, c1, I1, m2, c2, I2):
    m = m1 + m2
    if m == 0:
        return 0.0, np.zeros(3), np.zeros((3, 3))
    c = (m1 * c1 + m2 * c2) / m
    def shift(mi, ci, Ii):
        d = ci - c
        return Ii + mi * (np.dot(d, d) * np.eye(3) - np.outer(d, d))
    return m, c, shift(m1, c1, I1) + shift(m2, c2, I2)


def _apply_frame(raw: dict) -> dict | None:
    """Take the steering axis, wheelbase, swingarm pivot and shock eyes from the frame definition named in
    ``geometry.frame`` (model/hardpoints.py).  Values written here replace any in the parameter file; the
    replaced values are kept under ``geometry.superseded`` for the record."""
    geo = raw["geometry"]
    ref = geo.get("frame")
    if not ref:
        return None
    from .hardpoints import frame_geometry

    fg = frame_geometry(ref)
    wb = fg["wheelbase_frame"]
    trail = float(fg["steer_ground"][0] - wb)  # the axis meets the ground `trail` ahead of the front contact
    old = {k: geo.get(k) for k in ("wheelbase", "rake_deg", "trail", "swingarm_pivot") if k in geo}
    geo.update(wheelbase=wb, rake_deg=math.degrees(fg["rake"]), trail=trail,
               swingarm_pivot=[float(fg["pivot"][0]), float(fg["pivot"][2])])
    geo["superseded"] = old
    rear = raw.get("suspension", {}).get("rear")
    if rear is not None and "shock" in rear:
        rear["shock"]["top_eye"] = fg["shock_top"].tolist()
        rear["shock"]["lower_eye"] = fg["shock_lower"].tolist()
    return {k: (v.tolist() if isinstance(v, np.ndarray) else v) for k, v in fg.items()}


def _apply_shock(raw: dict) -> None:
    """``suspension.rear.shock: {from: model.shock}`` -> the parametric shock (model/shock.py: catalogue rear_shock or
    its estimate). Keys written explicitly next to ``from`` win; the eyes still come from the frame."""
    sh = raw.get("suspension", {}).get("rear", {}).get("shock")
    if not sh or sh.get("from") != "model.shock":
        return
    from .shock import dynamics_shock

    base = dynamics_shock()
    explicit = {k: v for k, v in sh.items() if k != "from"}
    sh.clear()
    sh.update(base)
    sh.update(explicit)
    sh["from"] = "model.shock"


def build(raw: dict) -> VehicleModel:
    raw = copy.deepcopy(raw)
    _apply_shock(raw)
    frame = _apply_frame(raw)
    geo = raw["geometry"]
    wf, wr = raw["wheels"]["front"], raw["wheels"]["rear"]
    Rf, Rr = wf["radius"], wr["radius"]
    eps = math.radians(geo["rake_deg"])
    wb = geo["wheelbase"]
    trail = geo["trail"]
    offset = Rf * math.sin(eps) - trail * math.cos(eps)
    geo["fork_offset"] = offset
    es = np.array([-math.sin(eps), 0.0, math.cos(eps)])
    eo = np.array([math.cos(eps), 0.0, math.sin(eps)])
    front_axle = np.array([wb, 0.0, Rf])
    rear_axle = np.array([0.0, 0.0, Rr])
    A = front_axle - offset * eo
    pivot = np.array([geo["swingarm_pivot"][0], 0.0, geo["swingarm_pivot"][1]])
    rotor = np.array([geo["rotor_axis"][0], 0.0, geo["rotor_axis"][1]])
    b = raw["bodies"]

    def body(name):
        d = b.get(name, {})
        return float(d.get("mass", 0.0)), np.array(d.get("com", [0, 0, 0]), float), np.array(
            d.get("inertia", np.zeros((3, 3))), float)

    mc, cc, Ic = body("chassis")
    if "rider" in b:
        mc, cc, Ic = _merge(mc, cc, Ic, *body("rider"))
    ms, cs, Is = body("steer")
    ml, cl, Il = body("forklow")
    mw, cw, Iw = body("swingarm")
    rot = b.get("rotor", {})
    Irot = np.diag([0.0, float(rot.get("Iyy", 0.0)), 0.0])
    gear = float(raw.get("motor", {}).get("gear_ratio", 1.0))

    def wheel_I(w):
        return np.diag([w["Ixx"], w["Iyy"], w["Ixx"]])

    pv = {
        "rake": eps, "ax": A[0], "az": A[2], "fa_x": (front_axle - A)[0], "fa_z": (front_axle - A)[2],
        "sc_x": (cs - A)[0], "sc_y": (cs - A)[1], "sc_z": (cs - A)[2],
        "lc_x": (cl - A)[0], "lc_y": (cl - A)[1], "lc_z": (cl - A)[2],
        "px": pivot[0], "pz": pivot[2], "ra_x": (rear_axle - pivot)[0], "ra_z": (rear_axle - pivot)[2],
        "wc_x": (cw - pivot)[0], "wc_y": (cw - pivot)[1], "wc_z": (cw - pivot)[2],
        "ro_x": (rotor - pivot)[0], "ro_z": (rotor - pivot)[2], "gear": gear,
        "cc_x": cc[0], "cc_y": cc[1], "cc_z": cc[2],
    }
    fc = raw.get("frame_compliance") or {}
    sf = fc.get("stiffness_from")
    sf = relocate(sf) if sf else None  # recorded as a path on the build server
    if sf and Path(sf).exists() and not fc.get("hinges"):  # the structure export of the frame (kept in sync)
        import json

        exp = json.loads(Path(sf).read_text())
        fc["stiffness"] = {k: float(exp[k]) for k in (fc.get("stiffness") or exp) if k in exp
                           and isinstance(exp[k], (int, float))}
        fc["stiffness_source"] = str(sf)
    if fc.get("stiffness") and frame and not fc.get("hinges"):
        from ..dynamics.compliance import fit, predict

        head = 0.5 * (np.asarray(frame["head_tube_bottom"]) + np.asarray(frame["head_tube_top"]))
        fc["hinges"] = fit(fc["stiffness"], head, pivot)
        fc["check"] = {"fem": {k: float(v) for k, v in fc["stiffness"].items()},
                       "lumped": {k: float(v) for k, v in
                                  predict(fc["hinges"], head, pivot, np.asarray(frame["steer_dir"])).items()}}
    hinge = fc.get("hinges") or {}
    pv.update(tw_x=hinge.get("twist_x", A[0]), tw_z=hinge.get("twist_z", 0.0), tw_b=hinge.get("twist_axis_angle", 0.0),
              bd_x=hinge.get("bend_x", A[0]), bd_z=hinge.get("bend_z", A[2]), bd_b=hinge.get("bend_axis_tilt", 0.0))
    p = np.array([pv[n] for n in P_NAMES], float)
    bodies = {
        "chassis": (mc, cc, Ic), "steer": (ms, cs, Is), "forklow": (ml, cl, Il),
        "fwheel": (wf["mass"], front_axle, wheel_I(wf)), "swingarm": (mw, cw, Iw),
        "rwheel": (wr["mass"], rear_axle, wheel_I(wr)), "rotor": (0.0, rotor, Irot),
    }
    mass = np.array([bodies[n][0] for n in BODY_NAMES], float)
    com = np.array([bodies[n][1] for n in BODY_NAMES], float)
    inertia = np.array([bodies[n][2] for n in BODY_NAMES], float)
    if "rear" in raw.get("suspension", {}):
        raw["suspension"]["rear"]["arm"] = float(abs(rear_axle[0] - pivot[0]))
    hp = {
        "front_axle": front_axle, "rear_axle": rear_axle, "steer_point": A, "steer_dir": es, "pivot": pivot,
        "rotor": rotor, "head_top": A + geo.get("steer_axis_top", 0.7) * es,
        "seat": np.array(geo.get("seat_point", [0.5 * wb, 0, 0.8]), float),
        "rider_com": np.array(b.get("rider", {}).get("com", cc), float),
        "chassis_com_no_rider": np.array(b["chassis"]["com"], float),
    }
    if frame:
        hp["head_tube_bottom"] = np.array(frame["head_tube_bottom"])
        hp["head_tube_top"] = np.array(frame["head_tube_top"])
        raw["geometry"]["frame_hardpoints"] = frame
    sh = raw.get("suspension", {}).get("rear", {}).get("shock")
    if sh and "top_eye" in sh:
        hp["shock_top"] = np.array(sh["top_eye"], float)
        hp["shock_lower"] = np.array(sh["lower_eye"], float)
    return VehicleModel(name=raw.get("name", "vehicle"), raw=raw, p=p, mass=mass, inertia=inertia,
                        com_ref=com, hardpoints=hp, g=float(raw.get("gravity", 9.81)))


def load(path_or_name: str | Path = "rough_scooter", overrides: dict | None = None) -> VehicleModel:
    path = Path(path_or_name)
    if not path.exists():
        path = DATA_DIR / f"{path_or_name}.yaml"
    raw = yaml.safe_load(path.read_text())
    mb = raw.get("mass_budget")
    if mb:  # mass budget (mass/budget.py, generated): bodies + wheels, applied before caller overrides
        mp = Path(mb)
        if not mp.is_absolute():
            mp = (path.parent / mp) if (path.parent / mp).exists() else DATA_DIR / mp
        doc = yaml.safe_load(mp.read_text())
        _deep_update(raw, copy.deepcopy(doc["dynamics_overrides"]))
        raw["mass_budget_info"] = {"file": str(mp), "kerb_kg": doc.get("kerb_kg"),
                                   "frame_revision": doc.get("frame_revision"), "kerb_com_m": doc.get("kerb_com_m")}
    if overrides:
        _deep_update(raw, overrides)
    return build(raw)


def _deep_update(d, u):
    for k, v in u.items():
        if isinstance(v, dict) and isinstance(d.get(k), dict):
            _deep_update(d[k], v)
        else:
            d[k] = v
