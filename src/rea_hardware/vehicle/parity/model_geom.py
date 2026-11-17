"""Facts about OUR vehicle for the parity checks and sheets, read from the vehicle's own sources (never typed here).

Sources (``Sources``; every fact records where it came from):

* **dynamics** - ``model.load()`` (``data/rough_scooter.yaml`` + the frame YAML it names in ``geometry.frame``):
  axles, wheelbase, pivot, shock eyes, seat H-point, travel, shock stroke; static equilibrium for sag.
* **frame export** - the released structure export (``<runs>/structure/export``): ``hardpoints.json``, the frame
  mesh, and ``results.json`` (frame name + revision).  Member centre-lines and sections come from the frame YAML in
  ``structure/`` with that name and revision (the file the export was built from).
* **parts** - the bought-parts catalogue (``data/parts/catalogue.yaml``): rims, tyres, fork travel, seat.
* **pack** - ``<runs>/battery/assembly_vehicle.stl`` (the pack in vehicle axes, mm) when present.
* **motor / gear case** - ``<runs>/gearbox/{assembly_vehicle,motor_envelope_vehicle}.stl`` when present.

Facts are a plain dict (metres, vehicle axes) so the checks can run on a stub.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

from ..paths import RUNS as _RUNS_LATEST, RUNS_P1, first_existing, relocate

# Phase 1b (rev-6 EL frame) by default; a subsystem not re-run in 1b (gearbox) falls back to phase 1.
RUNS = Path(os.environ.get("REA_VEHICLE_RUNS", str(_RUNS_LATEST)))
STRUCTURE_DIR = Path(__file__).resolve().parent.parent / "structure"
MM = 1e-3


@dataclass
class Sources:
    runs: Path = RUNS
    params: str = "rough_scooter"
    structure: Path | None = None  # released structure run (export/ + results.json); default <runs>/structure
    battery: Path | None = None
    gearbox: Path | None = None
    notes: list = field(default_factory=list)

    def __post_init__(self):
        self.runs = Path(self.runs)
        self.structure = Path(self.structure or first_existing(self.runs / "structure", RUNS_P1 / "structure"))
        self.battery = Path(self.battery or first_existing(self.runs / "battery", RUNS_P1 / "battery"))
        self.gearbox = Path(self.gearbox or first_existing(self.runs / "gearbox", RUNS_P1 / "gearbox"))

    @property
    def export(self) -> Path:
        return self.structure / "export"


# --------------------------------------------------------------------------------------------- frame members
def find_frame_yaml(name: str, revision) -> Path | None:
    """The frame YAML in structure/ with this name and revision (what the export was built from)."""
    for p in sorted(STRUCTURE_DIR.glob("*.yaml")):
        try:
            d = yaml.safe_load(p.read_text())
        except Exception:  # noqa: BLE001
            continue
        if isinstance(d, dict) and d.get("name") == name and str(d.get("revision")) == str(revision):
            return p
    return None


def frame_members(spec_path: Path) -> tuple[list[dict], dict]:
    """Welded-frame members as polylines (m) with their section OD (mm), plus the resolved points (m)."""
    from ..structure import frame as FR

    spec = yaml.safe_load(Path(spec_path).read_text())
    pts, _ = FR._resolve_points(spec)
    secs = spec["sections"]
    out = []
    for mem in spec["members"]:
        if not mem.get("frame"):
            continue
        sec = secs[mem["section"]]
        od = float(sec.get("od", sec.get("d", min(sec.get("b", 30.0), sec.get("h", 30.0)))))
        for s in (("L", "R") if mem.get("side") == "both" else ("",)):
            chain = []
            for p in mem["path"]:
                if isinstance(p, list):
                    xyz = np.asarray(p, float) * (np.array([1, -1, 1]) if s == "R" else 1)
                else:
                    key = f"{p}_{s}" if s and f"{p}_{s}" in pts else p
                    xyz = pts[key]
                chain.append((np.asarray(xyz, float) * MM).tolist())
            out.append({"name": mem["name"] + (f"_{s}" if s else ""), "base": mem["name"], "od_mm": od,
                        "shape": sec.get("shape"), "pts": chain})
    return out, {k: (np.asarray(v) * MM).tolist() for k, v in pts.items()}


def _stl_vertices(path: Path) -> np.ndarray | None:
    if not Path(path).exists():
        return None
    import trimesh

    m = trimesh.load(str(path), force="mesh")
    v = np.asarray(m.vertices, float)
    if np.abs(v).max() > 20.0:  # millimetres
        v = v * MM
    edges = v[m.edges_unique]
    lens = np.linalg.norm(edges[:, 1] - edges[:, 0], axis=1)
    long_e = edges[lens > 0.02]
    if len(long_e):
        pts = [v]
        for a, b in long_e:
            n = int(np.ceil(np.linalg.norm(b - a) / 0.015))
            t = np.linspace(0, 1, n + 1)[1:-1, None]
            pts.append(a + t * (b - a))
        v = np.vstack(pts)
    return v


def _pack_facts(v: np.ndarray, src: str) -> dict:
    lo, hi = v.min(0), v.max(0)
    # top face: median over x-slices of the slice's highest point (a tower over a small part of the length, e.g.
    # an HV bay, is not the top face)
    edges = np.linspace(lo[0], hi[0], 25)
    tops = [v[(v[:, 0] >= a) & (v[:, 0] < b), 2].max() for a, b in zip(edges[:-1], edges[1:], strict=True)
            if ((v[:, 0] >= a) & (v[:, 0] < b)).any()]
    return {"bbox": [lo.tolist(), hi.tolist()], "top_face_z": float(np.median(tops)), "bottom_z": float(lo[2]),
            "length": float(hi[0] - lo[0]), "height_main": float(np.median(tops) - lo[2]), "source": src}


# --------------------------------------------------------------------------------------------- static pose
def static_pose(model) -> dict:
    """Chassis pose at static equilibrium: returns a function mapping chassis reference points to the world."""
    from ..dynamics.multibody import IB, NQ, Vehicle

    veh = Vehicle(model)
    x = veh.static_equilibrium(0.0)
    q = x[:NQ]
    r, R = veh.kinematics(q, np.zeros(NQ))[:2]
    ic = IB["chassis"]
    rc, Rc, cref = r[ic], R[ic], veh.com_ref[ic]

    def to_world(p):
        p = np.atleast_2d(np.asarray(p, float))
        return (Rc @ (p - cref).T).T + rc

    return {"to_world": to_world, "q": q}


# --------------------------------------------------------------------------------------------- facts
def gather(src: Sources | None = None, with_static: bool = True) -> dict:
    """All facts the parity checks need, from the vehicle's own exports (see module docstring)."""
    from .. import model as VM
    from ..parts import catalogue as C

    src = src or Sources()
    notes = src.notes
    m = VM.load(src.params)
    hp = {k: np.asarray(v, float) for k, v in m.hardpoints.items()}
    raw = m.raw
    geo = raw["geometry"]
    wf, wr = raw["wheels"]["front"], raw["wheels"]["rear"]
    facts: dict = {"sources": {}, "notes": notes}
    S = facts["sources"]
    S["dynamics"] = f"model.load({src.params!r}) with geometry.frame = {geo.get('frame')}"
    fh = geo.get("frame_hardpoints") or {}
    facts["dynamics_frame"] = {"name": fh.get("frame_name"), "revision": fh.get("frame_revision"),
                               "file": geo.get("frame")}
    if fh.get("source"):
        try:
            facts["dynamics_members"], _ = frame_members(relocate(fh["source"]))
        except Exception as e:  # noqa: BLE001
            notes.append(f"dynamics frame members unreadable ({e})")

    # ---- wheels (dynamics radii + catalogue rims / tyres)
    cat = C.catalogue()

    def rim_in(key):
        d = cat.get(key, {}).get("dims", {})
        bs = d.get("bead_seat_diameter")
        return None if bs is None else round(float(bs) / 25.4, 2)

    def tyre_name(key):
        e = cat.get(key, {})
        return e.get("name", "")

    facts["wheels"] = {
        "front": {"centre": hp["front_axle"].tolist(), "radius": float(wf["radius"]), "rim_in": rim_in("front_wheel"),
                  "tyre_bead_in": rim_in("front_tyre"), "tyre": tyre_name("front_tyre")},
        "rear": {"centre": hp["rear_axle"].tolist(), "radius": float(wr["radius"]), "rim_in": rim_in("rear_wheel"),
                 "tyre_bead_in": rim_in("rear_tyre"), "tyre": tyre_name("rear_tyre")},
    }
    for which, key in (("front", "front_tyre"), ("rear", "rear_tyre")):
        d = cat.get(key, {}).get("dims", {})
        if "od" in d:
            facts["wheels"][which]["tyre_od_catalogue_mm"] = float(d["od"])
        if "section_width" in d:
            facts["wheels"][which]["section_width_mm"] = float(d["section_width"])
    S["wheels"] = "dynamics wheels.*.radius + data/parts/catalogue.yaml (front/rear_wheel, front/rear_tyre)"

    facts["wheelbase"] = {"dynamics": float(hp["front_axle"][0] - hp["rear_axle"][0])}
    facts["pivot"] = hp["pivot"].tolist()
    facts["rotor"] = hp["rotor"].tolist()
    facts["head_tube"] = [hp.get("head_tube_bottom", hp["steer_point"]).tolist(),
                          hp.get("head_tube_top", hp["head_top"]).tolist()]

    # ---- suspension travel
    sus = raw["suspension"]
    facts["travel"] = {"front": float(sus["front"]["travel"]), "rear": float(sus["rear"]["travel"])}
    fork = cat.get("front_fork", {}).get("dims", {})
    if "travel" in fork:
        facts["travel"]["front_catalogue"] = float(fork["travel"]) * MM
    sh = sus["rear"].get("shock") or {}
    if "top_eye" in sh:
        from ..model.hardpoints import ShockGeometry

        g = ShockGeometry(hp["pivot"], np.asarray(sh["top_eye"]), np.asarray(sh["lower_eye"]), hp["rear_axle"])
        stroke = float(sh.get("stroke", 0.0))
        summ = g.summary(facts["travel"]["rear"])
        travel_at_stroke = None
        if stroke > 0:
            from scipy.optimize import brentq

            try:
                th = brentq(lambda t: g.compression(t)[0] - stroke, 0.0, 0.8)
                travel_at_stroke = g.wheel_travel(th)
            except ValueError:
                travel_at_stroke = None
        facts["travel"]["rear_from_stroke"] = travel_at_stroke
        facts["shock_dynamics"] = {"top": list(map(float, sh["top_eye"])), "lower": list(map(float, sh["lower_eye"])),
                                   "stroke": stroke, "eye_to_eye": float(sh.get("eye_to_eye", g.L0)),
                                   "mean_motion_ratio": summ["mean_motion_ratio"], "source": S["dynamics"]}

    # ---- seat
    seat_ref = None
    try:
        hpt = C.point("seat", "h_point_rider") * MM
        seat_t = hp["seat"] - np.array([0, 0, 0.075]) - hpt  # vehicle_geom.catalogue_mounts placement
        seat_ref = seat_t + hpt
        S["seat"] = "catalogue seat h_point_rider placed 75 mm under the dynamics seat H-point (render/vehicle_geom)"
    except Exception:  # noqa: BLE001
        seat_ref = hp["seat"] - np.array([0, 0, 0.075])
        S["seat"] = "dynamics seat H-point - 75 mm (no catalogue seat)"
    facts["seat_point_ref"] = seat_ref.tolist()

    # ---- frame export (released)
    exp = src.export
    fx = {}
    if (exp / "hardpoints.json").exists():
        fx = json.loads((exp / "hardpoints.json").read_text())
        S["frame_hardpoints"] = str(exp / "hardpoints.json")
    res = src.structure / "results.json"
    frame_name = frame_rev = None
    if res.exists():
        r = json.loads(res.read_text())
        frame_name, frame_rev = r.get("frame"), r.get("revision")
    facts["frame"] = {"name": frame_name, "revision": frame_rev, "export": str(exp),
                      "mesh": next((str(exp / f"frame.{e}") for e in ("stl", "glb") if (exp / f"frame.{e}").exists()),
                                   None)}
    if fx:
        st = fx["steering_axis"]
        trail = float(st["trail_mm"]) * MM
        facts["wheelbase"]["frame"] = float(st["ground_point"][0]) * MM - trail
        facts["shock_frame"] = {"top": (np.asarray(fx["shock"]["top_eye"]) * MM).tolist(),
                                "lower": (np.asarray(fx["shock"]["lower_eye_on_swingarm"]) * MM).tolist(),
                                "source": S["frame_hardpoints"]}
        fm = fx.get("footboard_mounts") or {}
        if fm:
            facts["floor_z"] = float(np.mean([v[2] for v in fm.values()])) * MM
            S["floor_z"] = "frame hardpoints footboard_mounts (floorboard support plane)"
        facts["frame_pivot"] = (np.asarray(fx["swingarm_pivot"]["left"]) * MM).tolist()
    yml = find_frame_yaml(frame_name, frame_rev) if frame_name else None
    if yml:
        facts["members"], facts["frame_points"] = frame_members(yml)
        facts["frame"]["yaml"] = str(yml)
    else:
        facts["members"] = []
        notes.append(f"no frame YAML in structure/ for {frame_name} rev {frame_rev}: member checks cannot run")

    # ---- pack
    pv_ = _stl_vertices(src.battery / "assembly_vehicle.stl")
    if pv_ is not None:
        facts["pack"] = _pack_facts(pv_, str(src.battery / "assembly_vehicle.stl"))
    elif facts["frame"].get("yaml"):
        notes.append("no battery export: pack facts from the frame YAML masses.pack box")
        spec = yaml.safe_load(Path(facts["frame"]["yaml"]).read_text())
        pk = (spec.get("masses") or {}).get("pack")
        if pk and "box" in pk:
            c, s = np.asarray(pk["at"], float) * MM, np.asarray(pk["box"], float) * MM
            corners = np.array([c + s / 2 * (2 * np.array(ix) - 1) for ix in np.ndindex(2, 2, 2)])
            facts["pack"] = _pack_facts(corners, "frame YAML masses.pack box")

    # ---- motor / gear case
    mv = _stl_vertices(src.gearbox / "motor_envelope_vehicle.stl")
    gv = _stl_vertices(src.gearbox / "assembly_vehicle.stl")
    if mv is not None:
        mc0 = (mv.min(0) + mv.max(0)) / 2
        fp = facts.get("frame_points") or {}
        if "sa_motor" in fp:
            sm = np.asarray(fp["sa_motor"], float)
            mv = mv + np.array([sm[0] - mc0[0], 0.0, sm[2] - mc0[2]])
        facts["motor"] = {"centre": ((mv.min(0) + mv.max(0)) / 2).tolist(), "bbox": [mv.min(0).tolist(),
                                                                                     mv.max(0).tolist()],
                          "source": str(src.gearbox / "motor_envelope_vehicle.stl"), "body": "swingarm"}
    else:
        facts["motor"] = {"centre": hp["rotor"].tolist(), "source": "dynamics geometry.rotor_axis", "body": "swingarm"}
    if gv is not None:
        facts["gear_case"] = {"bbox": [gv.min(0).tolist(), gv.max(0).tolist()],
                              "side_y": float(np.sign(np.median(gv[:, 1]))), "source": str(src.gearbox /
                                                                                            "assembly_vehicle.stl")}
    facts["boot_l"] = None  # no body CAD yet

    # ---- static poses: kerb (no rider) and kerb + rider
    if with_static:
        try:
            kerb = VM.load(src.params, overrides={"bodies": {"rider": {"mass": 0.0}}})
            pk = static_pose(kerb)
            pr = static_pose(m)
            facts["seat_height"] = {"reference": float(seat_ref[2]), "kerb": float(pk["to_world"](seat_ref)[0, 2]),
                                    "rider": float(pr["to_world"](seat_ref)[0, 2])}
            low = _lowest_sprung(facts, src)
            if low is not None:
                pts, names = low
                gc = {}
                for tag, pose in (("reference", None), ("kerb", pk), ("rider", pr)):
                    w = pts if pose is None else pose["to_world"](pts)
                    i = int(np.argmin(w[:, 2]))
                    gc[tag] = float(w[i, 2])
                    gc[f"{tag}_at"] = names[i]
                facts["ground_clearance"] = gc
        except Exception as e:  # noqa: BLE001
            notes.append(f"static equilibrium failed ({type(e).__name__}: {e}); reference configuration used")
    if "seat_height" not in facts:
        facts["seat_height"] = {"reference": float(seat_ref[2])}
    if "ground_clearance" not in facts:
        low = _lowest_sprung(facts, src)
        if low is not None:
            pts, names = low
            i = int(np.argmin(pts[:, 2]))
            facts["ground_clearance"] = {"reference": float(pts[i, 2]), "reference_at": names[i]}
    return facts


def _lowest_sprung(facts, src) -> tuple[np.ndarray, list] | None:
    """Points of the sprung structure between the axles (frame mesh, pack): (N, 3) and a name per point."""
    wb = facts["wheelbase"]["dynamics"]
    chunks, names = [], []
    mesh = facts["frame"].get("mesh")
    if mesh:
        v = _stl_vertices(Path(mesh)) if mesh.endswith(".stl") else None
        if v is not None:
            chunks.append(v)
            names += ["frame"] * len(v)
    pk = src.battery / "assembly_vehicle.stl"
    v = _stl_vertices(pk)
    if v is not None:
        chunks.append(v)
        names += ["battery pack"] * len(v)
    if not chunks:
        return None
    P = np.vstack(chunks)
    keep = (P[:, 0] > 0.0) & (P[:, 0] < wb)
    return P[keep], [n for n, k in zip(names, keep, strict=True) if k]


def angle_from_vertical_deg(top, lower) -> float:
    """Side-view (x-z) angle of the shock line from vertical."""
    d = np.asarray(top, float) - np.asarray(lower, float)
    return float(math.degrees(math.atan2(abs(d[0]), d[2])))
