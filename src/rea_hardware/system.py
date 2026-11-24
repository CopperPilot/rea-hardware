"""Systems of modules: a product made of separately built units (computer + keyboard + mouse + power brick).

The top-level scope writes ``rea/system.yaml``. Every ``build`` module becomes its own rea workspace under
``modules/<id>/`` and runs the full pipeline (scope -> electrical || mechanical -> integration -> package ->
judge) in parallel with the others. The system level then checks the modules against each other (power tree,
interfaces, collisions and insertion paths between modules), renders the system assembly, concatenates the
module films into one chaptered build video, and writes the system README.

Module frames: each module is designed in its own world frame (rea's usual frame). ``world_position_mm`` /
``world_rotation_deg`` place that frame in the system scene.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Literal

import numpy as np
import trimesh
import yaml
from pydantic import Field, ValidationError

from .spec import _M, Decision, Fidelity, Product, Requirement

SYSTEM_PATH = Path("rea/system.yaml")


class Interface(_M):
    name: str  # e.g. "keyboard USB"
    to: str  # other module id, or "external"
    connector: str  # e.g. "USB-C receptacle on the computer rear panel <-> USB-C plug cable"
    carries: str = ""  # signals / power
    # Feature id the module's own spec must give this port (fidelity.must_match, kind port); system cables plug
    # into it, e.g. "P_KBD". Chosen here, before the module scopes run.
    port: str = ""


class Rail(_M):
    name: str  # e.g. "5V"
    voltage_v: float
    max_current_a: float
    from_module: str  # module id or "external"
    to_modules: list[str] = Field(default_factory=list)


class Power(_M):
    source: str  # e.g. "external certified 45 W USB-C PD adapter"
    rails: list[Rail] = Field(default_factory=list)


class Module(_M):
    id: str
    name: str
    kind: Literal["build", "purchased"] = "build"
    brief: str  # everything this module's build needs to know (function, key parts, look, interfaces)
    images: list[str] = Field(default_factory=list)  # subset of inputs/ most relevant to this module
    envelope_mm: list[float]  # [w, h, d] of the module
    world_position_mm: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    world_rotation_deg: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    power_from: str = ""  # module id providing power, "external", or "self" (battery)
    interfaces: list[Interface] = Field(default_factory=list)
    mpn: str = ""  # purchased modules
    url: str = ""
    color: str = "#2b2d31"


class CableEnd(_M):
    module: str
    feature: str = ""  # id of the port feature in that module's spec (fidelity.must_match), for built modules
    at_mm: list[float] | None = None  # bought modules: plug point in the module's own box frame


class SystemCable(_M):
    """A cable between modules (USB-C to the keyboard, the PSU brick's lead). Routed along the desk."""
    id: str
    a: CableEnd
    b: CableEnd
    kind: str = "USB-C cable"
    length_mm: float
    mpn: str = ""
    url: str = ""


class SystemStep(_M):
    module: str
    direction: list[float] = Field(default_factory=lambda: [0.0, 0.0, -1.0])
    travel_mm: float = 60.0
    note: str = ""


class SystemSpec(_M):
    schema_version: Literal["rea-hardware/system/v1"] = "rea-hardware/system/v1"
    product: Product
    inputs: dict = Field(default_factory=dict)
    fidelity: Fidelity
    requirements: list[Requirement] = Field(default_factory=list)
    power: Power
    modules: list[Module]
    assembly: list[SystemStep] = Field(default_factory=list)
    decisions: list[Decision] = Field(default_factory=list)
    # "desk": Z up, the desk is z=0, the user sits at -Y. Each module is oriented by its own spec.view (up -> +Z,
    # front -> -Y), turned by world_rotation_deg[2] about Z, and set down on the desk with its footprint centred at
    # world_position_mm[0:2] (world_position_mm[2] lifts it). "legacy": raw world_position/rotation (old runs).
    frame: Literal["legacy", "desk"] = "legacy"
    cables: list[SystemCable] = Field(default_factory=list)

    def by_id(self) -> dict[str, Module]:
        return {m.id: m for m in self.modules}


def load_system(workspace: str | Path) -> SystemSpec:
    return SystemSpec.model_validate(yaml.safe_load((Path(workspace) / SYSTEM_PATH).read_text()))


def system_problems(sys_: SystemSpec) -> list[str]:
    p: list[str] = []
    ids = [m.id for m in sys_.modules]
    if len(ids) != len(set(ids)):
        p.append("module ids must be unique")
    if len(sys_.modules) < 2:
        p.append("a system needs at least two modules; otherwise write rea/spec.yaml")
    known = set(ids) | {"external", "self"}
    for m in sys_.modules:
        if m.kind == "build" and len(m.brief) < 80:
            p.append(f"module {m.id}: brief is too short to build from")
        if m.kind == "build" and m.power_from not in known:
            p.append(f"module {m.id}: power_from '{m.power_from}' is not a module id, 'external' or 'self'")
        if m.kind == "purchased" and not (m.mpn or m.url):
            p.append(f"purchased module {m.id} needs an mpn or url")
        if len(m.envelope_mm) != 3:
            p.append(f"module {m.id}: envelope_mm must be [w, h, d]")
        for itf in m.interfaces:
            if itf.to not in known:
                p.append(f"module {m.id}: interface '{itf.name}' goes to unknown module '{itf.to}'")
    for r in sys_.power.rails:
        if r.from_module not in known:
            p.append(f"rail {r.name}: from_module '{r.from_module}' unknown")
        for t in r.to_modules:
            if t not in known:
                p.append(f"rail {r.name}: to_modules entry '{t}' unknown")
    powered = {t for r in sys_.power.rails for t in r.to_modules}
    for m in sys_.modules:
        if m.kind == "build" and m.power_from not in ("self",) and m.id not in powered and m.power_from != "external":
            p.append(f"module {m.id} is not fed by any power rail (power tree incomplete)")
    if not sys_.power.source.strip():
        p.append("power.source is empty: say where energy comes from (battery, USB-C PD adapter, ...)")
    mains = any(w in sys_.power.source.lower() for w in ("mains", "230 v", "120 v", "110 v", "ac-dc", "flyback"))
    if mains and "adapter" not in sys_.power.source.lower() and "brick" not in sys_.power.source.lower():
        p.append("mains conversion must be an external certified adapter (no mains circuitry is designed by rea)")
    for c in sys_.cables:
        for end in (c.a, c.b):
            if end.module not in ids:
                p.append(f"cable {c.id}: unknown module '{end.module}'")
            elif sys_.by_id()[end.module].kind == "build" and not end.feature:
                p.append(f"cable {c.id}: end on built module {end.module} needs the port's feature id")
            elif sys_.by_id()[end.module].kind == "build" and end.feature not in {
                    i.port for i in sys_.by_id()[end.module].interfaces}:
                p.append(f"cable {c.id}: port '{end.feature}' is not an interfaces[].port of module {end.module}")
            elif sys_.by_id()[end.module].kind == "purchased" and end.at_mm is None:
                p.append(f"cable {c.id}: end on bought module {end.module} needs at_mm")
    cabled = {frozenset((c.a.module, c.b.module)) for c in sys_.cables}
    for m in sys_.modules:
        for itf in m.interfaces:
            wireless = any(w in (itf.connector + itf.carries).lower() for w in ("wireless", "bluetooth", "ble", "2.4 ghz"))
            if itf.to in ids and not wireless and frozenset((m.id, itf.to)) not in cabled and sys_.frame == "desk":
                p.append(f"interface '{itf.name}' ({m.id} -> {itf.to}) has no cable in `cables`")
    if sys_.frame == "desk":
        for r in sys_.power.rails:
            for t in r.to_modules:
                if r.from_module in ids and t != r.from_module and frozenset((r.from_module, t)) not in cabled:
                    p.append(f"power rail {r.name} ({r.from_module} -> {t}) has no cable in `cables`")
    steps = [s.module for s in sys_.assembly]
    for m in sys_.modules:
        if m.id not in steps:
            p.append(f"module {m.id} never appears in the system assembly order")
    return p


def validate_system(workspace: str | Path) -> tuple[SystemSpec | None, list[str]]:
    path = Path(workspace) / SYSTEM_PATH
    if not path.exists():
        return None, [f"{SYSTEM_PATH} not found"]
    try:
        s = load_system(workspace)
    except yaml.YAMLError as exc:
        return None, [f"YAML error: {exc}"]
    except ValidationError as exc:
        return None, [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()]
    return s, system_problems(s)


def module_prompt(sys_: SystemSpec, m: Module, user_prompt: str) -> str:
    others = ", ".join(f"{o.name} ({o.id})" for o in sys_.modules if o.id != m.id)
    itf = "\n".join(f"- {i.name}: to {i.to} via {i.connector}" + (f" ({i.carries})" if i.carries else "")
                    + (f"; declare it in fidelity.must_match as a port feature with id `{i.port}` (the system cable "
                       "plugs into it)" if i.port else "")
                    for i in m.interfaces) or "- (none)"
    rails = "\n".join(f"- {r.name}: {r.voltage_v} V up to {r.max_current_a} A from {r.from_module}"
                      for r in sys_.power.rails if m.id in r.to_modules or r.from_module == m.id) or "- (none)"
    return (f"Build the **{m.name}** module of a {sys_.product.name}. It is one of several modules built separately and "
            f"assembled together (the others: {others}).\n\n{m.brief}\n\n"
            f"Module envelope: {m.envelope_mm[0]} x {m.envelope_mm[1]} x {m.envelope_mm[2]} mm.\n"
            f"Power: {m.power_from or 'see rails'}; rails:\n{rails}\n"
            f"Interfaces this module must provide (connector positions on the outside of this module):\n{itf}\n\n"
            + ("This module sits on a desk with the others: set `view` in your spec to how it rests (a desk device "
               "lying face-up uses up [0,0,1], front [0,-1,0]; an upright one keeps the default).\n\n"
               if sys_.frame == "desk" else "")
            + f"The user's original request for the whole product: \"{user_prompt.strip()}\"")


def init_modules(workspace: Path, sys_: SystemSpec, user_prompt: str) -> list[tuple[Module, Path]]:
    from .scaffold import IMAGE_SUFFIXES, init_workspace

    out = []
    inputs = workspace / "inputs"
    for m in sys_.modules:
        if m.kind != "build":
            continue
        mws = workspace / "modules" / m.id
        imgs = [inputs / Path(i).name for i in m.images if (inputs / Path(i).name).exists()]
        if not imgs:
            imgs = [p for p in sorted(inputs.iterdir()) if p.suffix.lower() in IMAGE_SUFFIXES]
        if not (mws / "rea").exists():
            init_workspace(mws, imgs, module_prompt(sys_, m, user_prompt), force=True)
            src_deny = workspace / "rea" / "brand_denylist.txt"
            if src_deny.exists():
                shutil.copy(src_deny, mws / "rea" / "brand_denylist.txt")
        out.append((m, mws))
    return out


def module_transform(m: Module) -> np.ndarray:
    rx, ry, rz = (np.radians(a) for a in (list(m.world_rotation_deg) + [0, 0, 0])[:3])
    t = trimesh.transformations.euler_matrix(rx, ry, rz, "sxyz")
    t[:3, 3] = np.asarray((list(m.world_position_mm) + [0, 0, 0])[:3], float)
    return t


def module_local_mesh(workspace: Path, m: Module) -> trimesh.Trimesh | None:
    """The module's assembled solid geometry in its own frame."""
    if m.kind == "purchased":
        box = trimesh.creation.box(extents=m.envelope_mm)
        box.apply_translation(np.asarray(m.envelope_mm, float) / 2)
        return box
    from . import mech
    from .spec import load_spec

    mws = workspace / "modules" / m.id
    try:
        spec = load_spec(mws)
        parts, _ = mech.load_scene(mws, spec, mws / "build" / "rea", require_pcba=False)
    except Exception:  # noqa: BLE001
        return None
    meshes = [p.mesh for p in parts.values() if p.kind == "enclosure" or p.kind == "purchased"]
    if not meshes:
        meshes = [p.mesh for p in parts.values()]
    return trimesh.util.concatenate(meshes) if meshes else None


def _view_rotation(up, front) -> np.ndarray:
    """Rotation taking a module's view (up, front) to the desk frame (up -> +Z, front -> -Y)."""
    u = np.asarray(up, float)
    u /= np.linalg.norm(u)
    f = np.asarray(front, float)
    f /= np.linalg.norm(f)
    src = np.column_stack([np.cross(u, f), u, f])  # right, up, front in module coords
    dst = np.column_stack([np.cross([0.0, 0, 1], [0.0, -1, 0]), [0.0, 0, 1], [0.0, -1, 0]])
    r = np.eye(4)
    r[:3, :3] = dst @ src.T
    return r


def placement(workspace: Path, sys_: SystemSpec, m: Module, _cache: dict | None = None) -> np.ndarray:
    """4x4 transform from a module's own frame to the system frame."""
    if sys_.frame != "desk":
        return module_transform(m)
    key = (str(workspace), m.id)
    if _cache is not None and key in _cache:
        return _cache[key]
    rot = np.eye(4)
    if m.kind == "build":
        from .spec import load_spec

        try:
            v = load_spec(workspace / "modules" / m.id).view
            rot = _view_rotation(v.up, v.front)
        except Exception:  # noqa: BLE001
            pass
    yaw = trimesh.transformations.rotation_matrix(np.radians((list(m.world_rotation_deg) + [0, 0, 0])[2]), [0, 0, 1])
    tf = yaw @ rot
    mesh = module_local_mesh(workspace, m)
    if mesh is None:
        lo, hi = np.zeros(3), np.asarray(m.envelope_mm, float)
        corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    else:
        corners = mesh.vertices
    pts = trimesh.transform_points(np.asarray(corners, float), tf)
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    x, y, z = (list(m.world_position_mm) + [0, 0, 0])[:3]
    t = np.eye(4)
    t[:3, 3] = [x - (lo[0] + hi[0]) / 2, y - (lo[1] + hi[1]) / 2, z - lo[2]]
    out = t @ tf
    if _cache is not None:
        _cache[key] = out
    return out


def module_mesh(workspace: Path, m: Module, sys_: SystemSpec | None = None) -> trimesh.Trimesh | None:
    """The module's assembled solid geometry in system coordinates (for inter-module collision checks)."""
    mesh = module_local_mesh(workspace, m)
    if mesh is None:
        return None
    mesh = mesh.copy()
    mesh.apply_transform(placement(workspace, sys_, m) if sys_ is not None else module_transform(m))
    return mesh


def cable_end(workspace: Path, sys_: SystemSpec, end: CableEnd, cache: dict | None = None):
    """(point, outward normal) of a cable end in the system frame, or raises LookupError."""
    m = sys_.by_id().get(end.module)
    if m is None:
        raise LookupError(f"unknown module {end.module}")
    tf = placement(workspace, sys_, m, cache)
    if m.kind == "purchased":
        if end.at_mm is None:
            raise LookupError(f"{end.module}: at_mm missing")
        local = np.asarray(end.at_mm, float)
        normal = local - np.asarray(m.envelope_mm, float) / 2
    else:
        from . import mech
        from .spec import load_spec

        spec = load_spec(workspace / "modules" / m.id)
        f = next((f for f in spec.fidelity.must_match if f.id == end.feature), None)
        if f is None or f.center_mm is None:
            raise LookupError(f"{end.module}: no port feature '{end.feature}' with center_mm in its spec")
        origin, direction = mech.feature_ray(spec, f, 0.0)
        local, normal = np.asarray(origin, float), -np.asarray(direction, float)
    pt = trimesh.transform_points([local], tf)[0]
    n = tf[:3, :3] @ normal
    return pt, n / (np.linalg.norm(n) or 1)


def _seg_hits_box(p, q, lo, hi) -> bool:
    """Does the 2D segment p-q cross the axis-aligned rectangle lo-hi (slab test)?"""
    t0, t1 = 0.0, 1.0
    d = q - p
    for i in range(2):
        if abs(d[i]) < 1e-9:
            if p[i] < lo[i] or p[i] > hi[i]:
                return False
            continue
        a, b = (lo[i] - p[i]) / d[i], (hi[i] - p[i]) / d[i]
        t0, t1 = max(t0, min(a, b)), min(t1, max(a, b))
        if t0 > t1:
            return False
    return True


def cable_route(a, na, b, nb, desk_z: float = 3.0, obstacles: list | None = None, margin: float = 15.0) -> np.ndarray:
    """Out of each plug along its port's normal, down to the desk, and across it - around the footprint of any
    module in the way (``obstacles``: [(lo_xy, hi_xy)], each the footprint of a module)."""
    a, b, na, nb = (np.asarray(v, float) for v in (a, b, na, nb))
    a1, b1 = a + na * 18, b + nb * 18
    a2, b2 = np.array([a1[0], a1[1], desk_z]), np.array([b1[0], b1[1], desk_z])
    mid: list[np.ndarray] = []
    for ob in obstacles or []:
        lo, hi = ob[0], ob[1]
        m_ = ob[2] if len(ob) > 2 else margin  # modules the cable plugs into get no margin (its plug is right there)
        lo, hi = np.asarray(lo, float) - m_, np.asarray(hi, float) + m_
        inside = [lo[0] <= pt[0] <= hi[0] and lo[1] <= pt[1] <= hi[1] for pt in (a2, b2)]
        if any(inside) or not _seg_hits_box(a2[:2], b2[:2], lo, hi):
            continue
        corners = [np.array([x, y]) for x in (lo[0], hi[0]) for y in (lo[1], hi[1])]
        best = None
        for c1 in corners:  # one corner, or two adjacent corners, whichever clears the box and is shortest
            for c2 in [None] + corners:
                if c2 is not None and (c2 == c1).all():
                    continue
                path = [a2[:2], c1] + ([c2] if c2 is not None else []) + [b2[:2]]
                segs = list(zip(path[:-1], path[1:], strict=True))
                shrink_lo, shrink_hi = lo + 1, hi - 1
                if any(_seg_hits_box(p, q, shrink_lo, shrink_hi) for p, q in segs):
                    continue
                L = sum(np.linalg.norm(q - p) for p, q in segs)
                if best is None or L < best[0]:
                    best = (L, path[1:-1])
        if best:
            mid = [np.array([x, y, desk_z]) for x, y in best[1]]
            break
    return np.array([a, a1, a2, *mid, b2, b1, b])


def module_results(workspace: Path, sys_: SystemSpec) -> dict[str, dict]:
    res = {}
    for m in sys_.modules:
        if m.kind != "build":
            res[m.id] = {"kind": "purchased", "verdict": "n/a"}
            continue
        mws = workspace / "modules" / m.id
        g = mws / "build" / "rea" / "gates.json"
        fid = mws / "rea" / "fidelity.json"
        r = {"kind": "build", "workspace": str(mws.relative_to(workspace))}
        if g.exists():
            d = json.loads(g.read_text())
            r.update(verdict=d["verdict"], counts=d["counts"])
            r["skipped"] = [x.get("id") for x in d.get("results", []) if x.get("status") == "SKIP"]
        else:
            r.update(verdict="MISSING")
        if fid.exists():
            r["fidelity"] = json.loads(fid.read_text()).get("overall_score")
        res[m.id] = r
    return res


def concat_videos(paths: list[Path], out: Path) -> Path | None:
    import imageio.v2 as imageio
    import imageio.v3 as iio
    from PIL import Image

    paths = [p for p in paths if p.exists()]
    if not paths:
        return None
    meta = iio.immeta(paths[0])
    fps = float(meta.get("fps", 30) or 30)
    w = h = None
    writer = imageio.get_writer(out, fps=fps, codec="libx264", quality=8, macro_block_size=8)
    try:
        for p in paths:
            for frame in iio.imiter(p):
                if w is None:
                    h, w = frame.shape[:2]
                if frame.shape[:2] != (h, w):
                    frame = np.asarray(Image.fromarray(frame).resize((w, h)))
                writer.append_data(frame)
    finally:
        writer.close()
    return out


def footprints(workspace: Path, sys_: SystemSpec, cache: dict | None = None) -> dict[str, tuple]:
    """Desk footprint (lo_xy, hi_xy) of every module in the system frame."""
    out = {}
    for m in sys_.modules:
        mesh = module_local_mesh(workspace, m)
        if mesh is None:
            continue
        pts = trimesh.transform_points(mesh.vertices, placement(workspace, sys_, m, cache))
        out[m.id] = (pts.min(axis=0)[:2], pts.max(axis=0)[:2])
    return out


def route_for(workspace: Path, sys_: SystemSpec, cable: SystemCable, cache: dict | None = None) -> np.ndarray:
    a, na = cable_end(workspace, sys_, cable.a, cache)
    b, nb = cable_end(workspace, sys_, cable.b, cache)
    fp = footprints(workspace, sys_, cache)
    obstacles = [v for k, v in fp.items() if k not in (cable.a.module, cable.b.module)]
    # The cable's own end modules are obstacles too, with no margin: the plug's desk point sits just outside them.
    obstacles += [(v[0], v[1], 0.0) for k, v in fp.items() if k in (cable.a.module, cable.b.module)]
    return cable_route(a, na, b, nb, obstacles=obstacles)
