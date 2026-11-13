"""Phase-1 mass budget: every part of the kerb scooter with mass, range, CoM and inertia, rolled up per subsystem and
per dynamics body, compared with the S 161-class kerb target (~129 kg, S2 pass mark <= 132 kg) and with what the
dynamics model assumes (data/rough_scooter.yaml, read only).

Sources, best first:
  frame          structure beam model of the phase-1b frame (run_phase1.P1_YAML = frame_p1_rev6.yaml: tube
                 elements + lug plates) + crotch gussets
                 (structure.fab.gusset_plates) + weld metal at the gussets, scaled to the as-built fab mass in
                 runs/mushak-phase1/structure/results.json (18.96 kg);
  bought parts   data/parts/mass_properties.yaml (CAD of the catalogue parts) placed by their catalogue interfaces
                 (render.vehicle_geom.catalogue_mounts, the same placement the renderer uses);
  battery pack   runs/mushak-phase1/battery/results.json  ["mass_properties"] (pack fork), else items.yaml fallback;
  gearbox        runs/mushak-phase1/gearbox/results.json  ["mass_properties"] (gearbox fork), else fallback;
  the rest       mass/items.yaml: estimates with a range and a source each.

Axes: mm in vehicle coordinates (x forward from the rear contact patch, y left, z up, ground z = 0) = the
dynamics reference frame (origin on the ground under the rear axle). Inertias in kg m^2 about the CoM.

    python -m rea_hardware.vehicle.mass [--out DIR] [--no-video]
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
VEH = HERE.parent
from ..paths import RUNS, RUNS_P1
DEFAULT_OUT = RUNS / "mass"
PROPOSAL_YAML = VEH / "data" / "mass_budget_p1.yaml"
TARGET_KG = 129.0  # DESIGN.md section 3: kerb weight about 129 kg (S 161-class reference)
S2_MAX_KG = 132.0  # DESIGN.md S2 pass mark
BODIES = ("chassis", "steer", "forklow", "fwheel", "swingarm", "rwheel")

# Reference points (mm) shared with the frame and the renderer.
FRONT_AXLE = np.array([1352.0, 0.0, 259.0])  # frame_p1.yaml geometry (wheelbase, front tyre radius)
REAR_AXLE = np.array([0.0, 0.0, 242.0])
SEAT_HPOINT = np.array([450.0, 0.0, 862.0])  # rough_scooter.yaml seat_point (used by the renderer)
RAKE_DEG = 26.0


@dataclass
class Item:
    name: str
    subsystem: str
    body: str
    kg: float
    lo: float
    hi: float
    com: np.ndarray  # mm
    inertia: np.ndarray = field(default_factory=lambda: np.zeros((3, 3)))  # kg m^2 about own CoM
    basis: str = "estimate"
    source: str = ""

    def row(self) -> dict:
        return {"name": self.name, "subsystem": self.subsystem, "body": self.body, "kg": round(self.kg, 3),
                "range_kg": [round(self.lo, 3), round(self.hi, 3)], "com_mm": np.round(self.com, 1).tolist(),
                "basis": self.basis, "source": self.source}


def box_inertia(m: float, box_mm) -> np.ndarray:
    a, b, c = (np.asarray(box_mm, float) * 1e-3)
    return m / 12.0 * np.diag([b * b + c * c, a * a + c * c, a * a + b * b])


def rod_inertia(m: float, p0, p1) -> np.ndarray:
    """Slender rod between p0 and p1 (mm) about its centre."""
    d = (np.asarray(p1, float) - np.asarray(p0, float)) * 1e-3
    L2 = float(d @ d)
    if L2 == 0:
        return np.zeros((3, 3))
    t = d / math.sqrt(L2)
    return m * L2 / 12.0 * (np.eye(3) - np.outer(t, t))


def combine(items) -> tuple[float, np.ndarray, np.ndarray]:
    """(mass kg, CoM mm, inertia about the CoM kg m^2)."""
    items = list(items)
    m = sum(i.kg for i in items)
    if m <= 0:
        return 0.0, np.zeros(3), np.zeros((3, 3))
    c = sum(i.kg * i.com for i in items) / m
    J = np.zeros((3, 3))
    for i in items:
        d = (i.com - c) * 1e-3
        J += i.inertia + i.kg * (float(d @ d) * np.eye(3) - np.outer(d, d))
    return m, c, J


# ------------------------------------------------------------------------------------------------ frame
def frame_items(as_built_kg: float | None = None) -> list[Item]:
    """Frame tubes / lugs (beam model), gusset plates and weld metal, scaled to the as-built mass."""
    from ..structure import fab as FB
    from ..structure import frame as FR
    from ..structure import run_phase1 as R1

    spec = R1.load(R1.P1_YAML)
    veh = FR.build_vehicle(spec, occupants=())
    m = veh.model
    res = RUNS / "structure" / "results.json"
    fab = json.loads(res.read_text())["fab_mass"] if res.exists() else None
    if as_built_kg is None:
        as_built_kg = fab["total_kg"] if fab else 18.96
    weld_kg = fab["weld_metal_kg"] if fab else 0.44
    plates = FB.gusset_plates(veh)
    plate_kg = sum(p["mass_kg"] for p in plates)
    elems = []
    for e in veh.frame_elements:
        el = m.elements[e]
        a, b = m.nodes[el.i] * 1e3, m.nodes[el.j] * 1e3
        elems.append((el.mat.rho * el.sec.A * np.linalg.norm(b - a) * 1e-3, a, b))
    tube_kg = sum(x[0] for x in elems)
    scale = (as_built_kg - plate_kg - weld_kg) / tube_kg
    tubes = []
    for mk, a, b in elems:
        mk *= scale
        tubes.append(Item("t", "frame", "chassis", mk, mk, mk, 0.5 * (a + b), rod_inertia(mk, a, b)))
    mt, ct, Jt = combine(tubes)
    gus = []
    wl = sum(p["weld_mm"] for p in plates)
    for p in plates:
        P = np.asarray(p["outline_mm"], float)
        gus.append(Item("g", "frame", "chassis", p["mass_kg"], 0, 0, P.mean(0)))
        gus.append(Item("w", "frame", "chassis", weld_kg * p["weld_mm"] / wl, 0, 0, P.mean(0)))
    mg, cg, Jg = combine(gus)
    src = (f"structure beam model of {R1.P1_YAML.name} rev {spec.get('revision')}: tubes + lugs scaled x{scale:.3f} "
           f"so tubes + gussets ({plate_kg:.2f} kg) + weld ({weld_kg:.2f} kg) = as-built {as_built_kg:.2f} kg "
           f"({res} fab_mass)")
    return [Item("frame tubes + lug plates (STKM 13A / SS400)", "frame", "chassis", mt, mt * 0.98, mt * 1.03, ct,
                 Jt, "cad", src),
            Item("gusset plates + weld metal", "frame", "chassis", mg, mg * 0.9, mg * 1.25, cg, Jg, "cad", src)]


# ------------------------------------------------------------------------------------------------ bought parts
CAT_SUBSYSTEM = {
    "front_tyre": "wheels + tyres", "rear_tyre": "wheels + tyres", "front_wheel": "wheels + tyres",
    "rear_wheel": "wheels + tyres", "rear_drive_hub": "wheels + tyres", "front_disc": "wheels + tyres",
    "front_caliper": "brakes", "rear_brake_shoes": "brakes", "front_master_cylinder": "brakes",
    "cbs_lever": "brakes", "front_fork": "steering + suspension", "steering_bearing_upper": "steering + suspension",
    "steering_bearing_lower": "steering + suspension", "rear_shock": "steering + suspension",
    "handlebar": "controls", "switch_left": "controls", "switch_right": "controls", "mirror_left": "controls",
    "mirror_right": "controls", "seat": "seat", "side_stand": "stands", "centre_stand": "stands",
}
FORK_LOWER_BODIES = ("slider", "dust_seal", "axle", "spacer", "oil")  # oil sits in the sliders


def _hardpoints_json() -> dict | None:
    p = RUNS / "structure" / "export" / "hardpoints.json"
    return json.loads(p.read_text()) if p.exists() else None


def catalogue_items() -> list[Item]:
    from ..parts import catalogue as C
    from ..render.vehicle_geom import catalogue_mounts

    mp = C.mass_properties()
    cat = C.catalogue()
    hp = {"front_axle": FRONT_AXLE * 1e-3, "rear_axle": REAR_AXLE * 1e-3, "seat": SEAT_HPOINT * 1e-3}
    mounts, _ = catalogue_mounts(hp, RAKE_DEG)
    out = []
    for key, rec in mp.items():
        c = cat[key]
        lo, hi = c["mass"].get("range", [c["mass"]["kg"] * 0.85, c["mass"]["kg"] * 1.15])
        # the CAD matches the catalogue mass within tol; scale the catalogue range to the CAD nominal
        f_lo, f_hi = lo / c["mass"]["kg"], hi / c["mass"]["kg"]
        src = f"CAD of catalogue part '{key}' ({c['name']}); mass basis {c['mass']['basis']}"
        J0 = np.asarray(rec["inertia_kgm2"], float)
        com0 = np.asarray(rec["com_mm"], float)
        sub = CAT_SUBSYSTEM.get(key, "other bought parts")
        if key in mounts:
            R, t, body = mounts[key]
            com = R @ com0 + np.asarray(t) * 1e3
            J = R @ J0 @ R.T
            if key == "front_fork":
                # split the fork into the steered sprung part and the fork lowers (forklow body)
                lower = {k: v for k, v in rec["bodies"].items() if any(s in k for s in FORK_LOWER_BODIES)}
                m_low = sum(v["mass_kg"] for v in lower.values())
                m_tot = rec["mass_kg"]
                # lowers: sliders + axle around the axle-to-slider-top span; CoM ~ 110 mm up the fork from the axle
                es = np.array([-math.sin(math.radians(RAKE_DEG)), 0, math.cos(math.radians(RAKE_DEG))])
                c_low = FRONT_AXLE + 110.0 * es
                c_up = (m_tot * com - m_low * c_low) / (m_tot - m_low)
                out.append(Item(f"{key} (stanchions, bridge, stem, springs)", sub, "steer", m_tot - m_low,
                                (m_tot - m_low) * f_lo, (m_tot - m_low) * f_hi, c_up, J * (m_tot - m_low) / m_tot,
                                "cad", src))
                out.append(Item(f"{key} lowers (sliders, seals, oil, axle)", sub, "forklow", m_low, m_low * f_lo,
                                m_low * f_hi, c_low, rod_inertia(m_low, c_low - 150 * es, c_low + 150 * es), "cad",
                                src))
                continue
            out.append(Item(key, sub, body, rec["mass_kg"], rec["mass_kg"] * f_lo, rec["mass_kg"] * f_hi, com, J,
                            "cad", src))
        elif key.startswith("steering_bearing"):
            fh = _hardpoints_json()
            bc = np.asarray(fh["steering_axis"]["bearing_centres"], float) if fh else np.array(
                [[1099.6, 0, 696.6], [1029.5, 0, 840.4]])
            com = bc[1] if key.endswith("upper") else bc[0]
            out.append(Item(key, sub, "chassis", rec["mass_kg"], rec["mass_kg"] * f_lo, rec["mass_kg"] * f_hi, com,
                            J0, "cad", src + "; at the head-tube bearing centre (hardpoints.json)"))
        elif key == "rear_shock":
            fh = _hardpoints_json()
            top = np.asarray(fh["shock"]["top_eye"], float) if fh else np.array([150.0, -115, 600])
            low = np.asarray(fh["shock"]["lower_eye_on_swingarm"], float) if fh else np.array([60.0, -115, 300])
            h = rec["mass_kg"] / 2
            for body, p in (("chassis", top), ("swingarm", low)):
                out.append(Item(f"rear_shock ({'upper half' if body == 'chassis' else 'lower half'})", sub, body, h,
                                h * f_lo, h * f_hi, p + 0.3 * ((low if body == "chassis" else top) - p),
                                rod_inertia(h, top, low) / 2, "cad", src + "; mass split 50/50 between the eyes"))
    return out


# ------------------------------------------------------------------------------------------------ subsystems
def _subsystem_result(name: str) -> dict | None:
    # phase 1b result first; the gearbox concept did not change with the frame (phase 1)
    p = RUNS / name / "results.json"
    if not p.exists():
        p = RUNS_P1 / name / "results.json"
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text())
        if name == "battery":
            from ..battery import slab as SL

            lay = d.get("layout", {})
            z_lid1 = lay.get("envelope", {}).get("z", {}).get("z_lid1", lay.get("z", {}).get("z_lid1"))
            if z_lid1 != SL.P["lid_top_z"]:
                return None
        return d.get("mass_properties")
    except Exception:  # noqa: BLE001
        return None


def subsystem_items(fallback: dict) -> tuple[list[Item], dict]:
    out, used = [], {}
    for key, folder, sub, body in (("battery_pack", "battery", "battery pack", "chassis"),
                                   ("gearbox", "gearbox", "gearbox", "swingarm")):
        mp = _subsystem_result(folder)
        if mp and mp.get("mass_kg"):
            lo, hi = mp.get("mass_range_kg", [mp["mass_kg"] * 0.9, mp["mass_kg"] * 1.1])
            J = np.asarray(mp.get("inertia_kgm2", np.zeros((3, 3))), float)
            out.append(Item(f"{sub} ({folder}/results.json)", sub, body, float(mp["mass_kg"]), float(lo), float(hi),
                            np.asarray(mp["com_mm"], float), J, "cad",
                            f"{folder}/results.json mass_properties" + (
                                f"; moved y {drum_dy():+.1f} mm with the drum plane" if body == "swingarm" else "")))
            if body == "swingarm":
                out[-1].com = out[-1].com + [0.0, drum_dy(), 0.0]
            used[key] = {"source": f"{folder}/results.json", "mass_kg": mp["mass_kg"],
                         "items": mp.get("items", []), "extra": {k: mp[k] for k in mp if k.endswith("_mm")
                                                                and k != "com_mm"}}
        else:
            f = fallback[key]
            out.append(_from_yaml(f | {"name": f"{sub} (FALLBACK estimate: no {folder}/results.json)"}))
            used[key] = {"source": "FALLBACK items.yaml", "mass_kg": f["kg"]}
    return out, used


def _from_yaml(d: dict) -> Item:
    com = np.asarray(d["at"], float)
    J = box_inertia(d["kg"], d["box"]) if "box" in d else np.zeros((3, 3))
    lo, hi = d.get("range", [d["kg"], d["kg"]])
    return Item(d["name"], d["subsystem"], d["body"], float(d["kg"]), float(lo), float(hi), com, J,
                d.get("basis", "estimate"), " ".join(str(d.get("source", "")).split()))


def estimate_items(doc: dict) -> list[Item]:
    return [_from_yaml(d) for d in doc["items"]]


def drum_dy() -> float:
    """Gear-case / motor y shift for the chosen rear-wheel drum plane (structure.frame.drum_shift of the frame)."""
    from ..structure import frame as FR
    from ..structure import run_phase1 as R1

    return FR.drum_shift(FR.load_spec(R1.P1_YAML))


def motor_position_override(items: list[Item], gearbox_mp: dict | None) -> None:
    """If the gearbox result proposes a motor axis, move the motor estimate there (with the frame's sa_motor x/z and drum plane y)."""
    if not gearbox_mp or "motor_axis_mm" not in gearbox_mp:
        return
    ax = np.asarray(gearbox_mp["motor_axis_mm"], float) + [0.0, drum_dy(), 0.0]
    try:
        from ..structure import frame as FR
        from ..structure import run_phase1 as R1

        pts, _ = FR._resolve_points(FR.load_spec(R1.P1_YAML))
        if "sa_motor" in pts:
            ax[0], ax[2] = float(pts["sa_motor"][0]), float(pts["sa_motor"][2])
    except Exception:  # noqa: BLE001
        pass
    for it in items:
        if it.subsystem == "motor":
            it.com = np.asarray(ax, float).copy()
            it.source += (f"; moved to the frame/gearbox motor axis x={ax[0]:.0f}, y={ax[1]:.0f}, z={ax[2]:.0f} "
                          f"mm (gear case follows the drum plane, y {drum_dy():+.1f})")


# ------------------------------------------------------------------------------------------------ budget
def collect(include_frame: bool = True) -> tuple[list[Item], dict]:
    doc = yaml.safe_load((HERE / "items.yaml").read_text())
    items: list[Item] = []
    if include_frame:
        items += frame_items()
    items += catalogue_items()
    sub, used = subsystem_items(doc["fallback"])
    items += sub
    est = estimate_items(doc)
    gbr = _subsystem_result("gearbox")
    motor_position_override(est, gbr)
    items += est
    return items, used


def rough_dynamics() -> dict:
    """Body masses / CoMs / inertias that data/rough_scooter.yaml assumes (read only)."""
    raw = yaml.safe_load((VEH / "data" / "rough_scooter.yaml").read_text())
    b, w = raw["bodies"], raw["wheels"]
    out = {}
    for k in ("chassis", "steer", "forklow", "swingarm"):
        out[k] = {"mass": b[k]["mass"], "com_mm": (np.asarray(b[k]["com"], float) * 1e3).tolist(),
                  "inertia": np.asarray(b[k]["inertia"], float).tolist()}
    for k, wk in (("fwheel", "front"), ("rwheel", "rear")):
        out[k] = {"mass": w[wk]["mass"], "Iyy": w[wk]["Iyy"], "Ixx": w[wk]["Ixx"],
                  "com_mm": [0.0 if wk == "rear" else FRONT_AXLE[0], 0.0,
                             w[wk]["radius"] * 1e3]}
    out["rider"] = {"mass": b["rider"]["mass"], "com_mm": (np.asarray(b["rider"]["com"], float) * 1e3).tolist(),
                    "inertia": np.asarray(b["rider"]["inertia"], float).tolist()}
    from ..model import load

    hp = load("rough_scooter").hardpoints  # pivot now comes from the frame named in geometry.frame
    out["swingarm_pivot_mm"] = _r(np.asarray(hp["pivot"]) * 1e3, 1)
    out["rotor_axis_mm"] = _r(np.asarray(hp["rotor"]) * 1e3, 1)
    out["frame_file"] = raw["geometry"].get("frame", "phase-0 values")
    return out


def _r(a, n=4):
    return np.round(np.asarray(a, float), n).tolist()


def budget(items: list[Item]) -> dict:
    tot_m, tot_c, tot_J = combine(items)
    lo, hi = sum(i.lo for i in items), sum(i.hi for i in items)
    # independent-error band: each item uniform on [lo, hi] -> sigma = (hi - lo) / sqrt(12)
    sig = math.sqrt(sum(((i.hi - i.lo) / math.sqrt(12)) ** 2 for i in items))
    subs = {}
    for i in items:
        subs.setdefault(i.subsystem, []).append(i)
    sub_rows = []
    for s, its in subs.items():
        m, c, _ = combine(its)
        sub_rows.append({"subsystem": s, "kg": round(m, 3), "range_kg": [round(sum(i.lo for i in its), 3),
                                                                         round(sum(i.hi for i in its), 3)],
                         "com_mm": _r(c, 1), "share": round(m / tot_m, 4),
                         "basis": sorted({i.basis for i in its})})
    sub_rows.sort(key=lambda r: -r["kg"])
    bodies = {}
    for b in BODIES:
        its = [i for i in items if i.body == b]
        m, c, J = combine(its)
        bodies[b] = {"mass": round(m, 3), "com_mm": _r(c, 1), "inertia_kgm2": _r(J, 4),
                     "range_kg": [round(sum(i.lo for i in its), 3), round(sum(i.hi for i in its), 3)]}
    for b, wc in (("fwheel", FRONT_AXLE), ("rwheel", REAR_AXLE)):
        its = [i for i in items if i.body == b]
        m, c, J = combine(its)
        # spin inertia about the axle (y through the axle centre) and diametral about the CoM
        d = (c - wc) * 1e-3
        bodies[b]["Iyy_axle"] = round(float(J[1, 1] + m * (d[0] ** 2 + d[2] ** 2)), 4)
        bodies[b]["Ixx"] = round(float(J[0, 0]), 4)
    L = FRONT_AXLE[0] - REAR_AXLE[0]
    front = tot_m * tot_c[0] / L
    return {"kerb_kg": round(tot_m, 2), "range_kg": [round(lo, 2), round(hi, 2)], "sigma_kg": round(sig, 2),
            "com_mm": _r(tot_c, 1), "inertia_kgm2": _r(tot_J, 3), "front_kg": round(front, 2),
            "rear_kg": round(tot_m - front, 2), "front_fraction": round(front / tot_m, 4),
            "subsystems": sub_rows, "bodies": bodies}


def with_rider(items: list[Item], rider: dict) -> dict:
    r = Item("rider", "rider", "chassis", rider["mass"], rider["mass"], rider["mass"], np.asarray(rider["com_mm"]),
             np.asarray(rider["inertia"], float))
    m, c, J = combine(items + [r])
    L = FRONT_AXLE[0]
    return {"mass_kg": round(m, 2), "com_mm": _r(c, 1), "front_fraction": round(c[0] / L, 4),
            "inertia_kgm2": _r(J, 3)}


def compare(bud: dict, rough: dict) -> list[dict]:
    rows = []
    for b in ("chassis", "steer", "forklow", "swingarm"):
        ours, theirs = bud["bodies"][b], rough[b]
        rows.append({"body": b, "budget_kg": ours["mass"], "dynamics_kg": theirs["mass"],
                     "delta_kg": round(ours["mass"] - theirs["mass"], 2), "budget_com_mm": ours["com_mm"],
                     "dynamics_com_mm": _r(theirs["com_mm"], 1),
                     "budget_inertia_diag": _r(np.diag(ours["inertia_kgm2"]), 3),
                     "dynamics_inertia_diag": _r(np.diag(theirs["inertia"]), 3)})
    for b in ("fwheel", "rwheel"):
        ours, theirs = bud["bodies"][b], rough[b]
        rows.append({"body": b, "budget_kg": ours["mass"], "dynamics_kg": theirs["mass"],
                     "delta_kg": round(ours["mass"] - theirs["mass"], 2), "budget_com_mm": ours["com_mm"],
                     "dynamics_com_mm": _r(theirs["com_mm"], 1),
                     "budget_inertia_diag": [ours["Ixx"], ours["Iyy_axle"], ours["Ixx"]],
                     "dynamics_inertia_diag": [theirs["Ixx"], theirs["Iyy"], theirs["Ixx"]]})
    return rows


def rough_kerb_com(rough: dict) -> tuple[float, np.ndarray]:
    ms, cs = [], []
    for b in ("chassis", "steer", "forklow", "swingarm", "fwheel", "rwheel"):
        ms.append(rough[b]["mass"])
        cs.append(np.asarray(rough[b]["com_mm"], float))
    m = sum(ms)
    return m, sum(mi * ci for mi, ci in zip(ms, cs, strict=True)) / m


LEVERS = [
    # (subsystem, lever, saving range kg, cost / consequence)  -- quantified against the budget at run time
    ("battery pack", "enclosure + tray: 5052 sheet 1.5 mm instead of 2-3 mm, structural pack lid as the floorboard "
     "(deletes a body panel), potted holder instead of separate frames", (1.5, 4.0),
     "IP67 + crush tests must still pass; floorboard integration couples body and pack design"),
    ("body panels", "thin-wall PP (2.0-2.3 mm) with ribs instead of 2.5-3 mm ABS; floorboard = pack lid",
     (2.0, 5.0), "tooling cost; panel stiffness / rattles"),
    ("frame", "members with SF > 3 and lives > 1e6 km down one gauge (1.6 -> 1.2 mm) after the S11 re-run; "
     "drop gussets where the joint SCF allows", (1.0, 2.5), "re-run S11 statics + weld fatigue; frame shop gauge"),
    ("gearbox", "4 mm ribbed walls instead of 6 mm, lighter web-pocketed wheels, pressure-die-cast case at volume "
     "(owner accepted 9.4 kg for the prototype)", (1.5, 3.0), "re-check case stiffness / bearing seats; die tooling"),
    ("motor", "higher-speed motor (lighter for the same power) or a QS138 without the V3 internal gear housing",
     (1.0, 2.5), "motor option A is decided; this is a QS question, not a redesign"),
    ("wheels + tyres", "lighter 12-in rear (non-integral drum) is not possible with the Jupiter hub; front wheel "
     "is already light", (0.0, 0.5), "small"),
    ("controller + charger", "drop the onboard charger (offboard 450 W only) or share one enclosure heat sink",
     (1.0, 2.5), "owner decided 450 W onboard (DESIGN.md 11): owner question only"),
    ("harness", "CAN-only body network, shortest HV runs (controller next to the pack)", (0.5, 1.2),
     "harness phase"),
    ("chassis hardware", "aluminium grab rail / pillion pegs on the frame peg stubs", (0.3, 0.8), "cost"),
]


def run(out: Path = DEFAULT_OUT, video: bool = True, log=print) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    items, used = collect()
    bud = budget(items)
    rough = rough_dynamics()
    rider = with_rider(items, rough["rider"])
    rk_m, rk_c = rough_kerb_com(rough)
    over = bud["kerb_kg"] - TARGET_KG
    from ..structure import frame as FR
    from ..structure import run_phase1 as R1

    frev = FR.load_spec(R1.P1_YAML).get("revision", 7)
    res = {
        "title": f"mushak-e-scooter phase-1b mass budget (kerb, no rider), rev-{frev} EL frame",
        "frame_revision": frev,
        "units": "kg, mm (vehicle axes: x fwd from the rear contact patch, y left, z up, ground z = 0), kg m^2",
        "target_kg": TARGET_KG, "s2_max_kg": S2_MAX_KG, "over_target_kg": round(over, 2),
        "subsystem_sources": used,
        "budget": bud,
        "kerb_plus_rider": rider,
        "dynamics_assumes": {"kerb_kg": round(rk_m, 2), "kerb_com_mm": _r(rk_c, 1), "bodies": rough},
        "comparison": compare(bud, rough),
        "levers": [{"subsystem": s, "lever": t, "saving_kg": list(r), "consequence": c} for s, t, r, c in LEVERS],
        "items": [i.row() for i in items],
        "notes": [
            "Frame coordinates are the structure's (frame_p1_rev6.yaml, rev 6 EL layout); the dynamics pivot is "
            f"{rough['swingarm_pivot_mm']} mm (from {rough['frame_file']}); the swingarm CoM is in vehicle coordinates.",
            "Rev 6 inputs: frame from the phase-1b structure run (fab mass as built), the flat-slab pack from the "
            "phase-1b battery run, the gearbox concept from phase 1 moved in y with the rear-wheel drum plane "
            f"({drum_dy():+.1f} mm for the catalogue rear_drive_hub), bought parts from the catalogue CAD (Ohlins "
            "HO 227 shock, Grom rear wheel + drive hub, PCX front wheel).",
            "Frame / dynamics reference heights: both put the axles at the tyre radius (the reference is the "
            "topped-out / unloaded pose); a kerb-sag CoM is ~10-20 mm lower.",
            "Ranges: 'range_kg' is the arithmetic min/max sum (every item at its bound); 'sigma_kg' is the 1-sigma "
            "band if each item is independent and uniform on its range.",
        ],
    }
    res = json.loads(json.dumps(res, default=float))
    (out / "mass_budget.json").write_text(json.dumps(res, indent=1))
    (out / "mass_budget.yaml").write_text(yaml.safe_dump(json.loads(json.dumps(res)), sort_keys=False, width=120))
    md = markdown(res)
    (out / "mass_budget.md").write_text(md)
    prop = proposal(res)
    PROPOSAL_YAML.write_text(prop)
    (out / "mass_budget_p1_dynamics_proposal.yaml").write_text(prop)
    log(md)
    if video:
        from .render import render_budget_video

        render_budget_video(items, res, out / "mass_budget.mp4", out / "stills", log=log)
    return res


# ------------------------------------------------------------------------------------------------ outputs
def markdown(res: dict) -> str:
    b = res["budget"]
    L = [f"# {res['title']}", "",
         f"Kerb mass **{b['kerb_kg']:.1f} kg** (min-max {b['range_kg'][0]:.1f}-{b['range_kg'][1]:.1f} kg, "
         f"1-sigma +-{b['sigma_kg']:.1f} kg) vs target {res['target_kg']:.0f} kg (S2 pass <= {res['s2_max_kg']:.0f} "
         f"kg): **{res['over_target_kg']:+.1f} kg**.",
         f"CoM (kerb) x {b['com_mm'][0]:.0f}, y {b['com_mm'][1]:.0f}, z {b['com_mm'][2]:.0f} mm; front/rear "
         f"{b['front_kg']:.1f}/{b['rear_kg']:.1f} kg ({100 * b['front_fraction']:.1f} % front).",
         f"Kerb + 75 kg rider: {res['kerb_plus_rider']['mass_kg']:.1f} kg, CoM x "
         f"{res['kerb_plus_rider']['com_mm'][0]:.0f} z {res['kerb_plus_rider']['com_mm'][2]:.0f} mm "
         f"({100 * res['kerb_plus_rider']['front_fraction']:.1f} % front).",
         f"Dynamics model (rough_scooter.yaml) assumes kerb {res['dynamics_assumes']['kerb_kg']:.1f} kg, CoM x "
         f"{res['dynamics_assumes']['kerb_com_mm'][0]:.0f} z {res['dynamics_assumes']['kerb_com_mm'][2]:.0f} mm.",
         "", "Subsystem sources: " + "; ".join(f"{k}: {v['source']}" for k, v in res["subsystem_sources"].items()),
         "", "## By subsystem", "", "| Subsystem | kg | range kg | share | CoM x / y / z mm | basis |",
         "|---|---:|---:|---:|---|---|"]
    for r in b["subsystems"]:
        c = r["com_mm"]
        L.append(f"| {r['subsystem']} | {r['kg']:.2f} | {r['range_kg'][0]:.1f}-{r['range_kg'][1]:.1f} | "
                 f"{100 * r['share']:.1f} % | {c[0]:.0f} / {c[1]:.0f} / {c[2]:.0f} | {', '.join(r['basis'])} |")
    L.append(f"| **total** | **{b['kerb_kg']:.2f}** | {b['range_kg'][0]:.1f}-{b['range_kg'][1]:.1f} | 100 % | "
             f"{b['com_mm'][0]:.0f} / {b['com_mm'][1]:.0f} / {b['com_mm'][2]:.0f} | |")
    L += ["", "## Dynamics bodies: budget vs rough_scooter.yaml", "",
          "| Body | budget kg | dynamics kg | delta | budget CoM mm | dynamics CoM mm | budget Ixx/Iyy/Izz | "
          "dynamics Ixx/Iyy/Izz |", "|---|---:|---:|---:|---|---|---|---|"]
    for r in res["comparison"]:
        f = lambda a: " / ".join(f"{x:.0f}" for x in a)  # noqa: E731
        g = lambda a: " / ".join(f"{x:.3f}" for x in a)  # noqa: E731
        L.append(f"| {r['body']} | {r['budget_kg']:.2f} | {r['dynamics_kg']:.2f} | {r['delta_kg']:+.2f} | "
                 f"{f(r['budget_com_mm'])} | {f(r['dynamics_com_mm'])} | {g(r['budget_inertia_diag'])} | "
                 f"{g(r['dynamics_inertia_diag'])} |")
    L += ["", "Wheel rows: Iyy is the spin inertia about the axle; Ixx diametral about the wheel CoM.",
          "", "## Biggest levers (if over target)", "", "| Subsystem | now kg | lever | saving kg | consequence |",
          "|---|---:|---|---:|---|"]
    now = {r["subsystem"]: r["kg"] for r in b["subsystems"]}
    for lv in sorted(res["levers"], key=lambda x: -x["saving_kg"][1]):
        L.append(f"| {lv['subsystem']} | {now.get(lv['subsystem'], 0):.1f} | {lv['lever']} | "
                 f"{lv['saving_kg'][0]:.1f}-{lv['saving_kg'][1]:.1f} | {lv['consequence']} |")
    L += ["", "## Items", "", "| Item | subsystem | body | kg | range | CoM mm | basis | source |",
          "|---|---|---|---:|---|---|---|---|"]
    for i in res["items"]:
        c = i["com_mm"]
        L.append(f"| {i['name']} | {i['subsystem']} | {i['body']} | {i['kg']:.3f} | {i['range_kg'][0]:.2f}-"
                 f"{i['range_kg'][1]:.2f} | {c[0]:.0f}, {c[1]:.0f}, {c[2]:.0f} | {i['basis']} | "
                 f"{i['source'][:220]} |")
    L += ["", "## Notes", ""] + [f"- {n}" for n in res["notes"]]
    return "\n".join(L) + "\n"


def proposal(res: dict) -> str:
    """Body masses / CoMs / inertias in the rough_scooter.yaml schema, for the dynamics to pick up later
    (model.load('rough_scooter', overrides=yaml['dynamics_overrides']))."""
    b = res["budget"]["bodies"]
    m = lambda x: [round(v * 1e-3, 4) for v in x]  # noqa: E731
    ov = {"bodies": {k: {"mass": round(b[k]["mass"], 2), "com": m(b[k]["com_mm"]),
                         "inertia": [[round(v, 4) for v in row] for row in b[k]["inertia_kgm2"]]}
                     for k in ("chassis", "steer", "forklow", "swingarm")},
          "wheels": {"front": {"mass": round(b["fwheel"]["mass"], 2), "Iyy": b["fwheel"]["Iyy_axle"],
                               "Ixx": b["fwheel"]["Ixx"]},
                     "rear": {"mass": round(b["rwheel"]["mass"], 2), "Iyy": b["rwheel"]["Iyy_axle"],
                              "Ixx": b["rwheel"]["Ixx"]}}}
    head = (
        "# Phase-1b mass budget (python -m rea_hardware.vehicle.mass). GENERATED, do not hand-edit.\n"
        "# Read by the dynamics: rough_scooter.yaml names this file in `mass_budget`, and model.load applies\n"
        "# `dynamics_overrides` (bodies + wheels) before any caller overrides.\n"
        "# Units as rough_scooter.yaml: m, kg, kg m^2 about each body's CoM in chassis axes (x fwd, y left, z up;\n"
        "# origin on the ground under the rear axle). The chassis body here EXCLUDES the rider (rough_scooter keeps\n"
        "# the rider as its own body). Swingarm CoM is in vehicle coordinates (pivot from the frame YAML).\n"
        f"# Kerb {res['budget']['kerb_kg']} kg (range {res['budget']['range_kg']}), CoM {res['budget']['com_mm']} mm.\n")
    doc = {"source": str(DEFAULT_OUT / "mass_budget.json"), "frame_revision": res.get("frame_revision"), "kerb_kg": res["budget"]["kerb_kg"],
           "kerb_range_kg": res["budget"]["range_kg"], "kerb_com_m": m(res["budget"]["com_mm"]),
           "subsystem_sources": {k: v["source"] for k, v in res["subsystem_sources"].items()},
           "dynamics_overrides": ov}
    doc = json.loads(json.dumps(doc, default=float))
    return head + yaml.safe_dump(doc, sort_keys=False, width=120)
