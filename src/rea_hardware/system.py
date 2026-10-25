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
                    for i in m.interfaces) or "- (none)"
    rails = "\n".join(f"- {r.name}: {r.voltage_v} V up to {r.max_current_a} A from {r.from_module}"
                      for r in sys_.power.rails if m.id in r.to_modules or r.from_module == m.id) or "- (none)"
    return (f"Build the **{m.name}** module of a {sys_.product.name}. It is one of several modules built separately and "
            f"assembled together (the others: {others}).\n\n{m.brief}\n\n"
            f"Module envelope: {m.envelope_mm[0]} x {m.envelope_mm[1]} x {m.envelope_mm[2]} mm.\n"
            f"Power: {m.power_from or 'see rails'}; rails:\n{rails}\n"
            f"Interfaces this module must provide (connector positions on the outside of this module):\n{itf}\n\n"
            f"The user's original request for the whole product: \"{user_prompt.strip()}\"")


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


def module_mesh(workspace: Path, m: Module) -> trimesh.Trimesh | None:
    """The module's assembled solid geometry in system coordinates (for inter-module collision checks)."""
    if m.kind == "purchased":
        box = trimesh.creation.box(extents=m.envelope_mm)
        box.apply_translation(np.asarray(m.envelope_mm, float) / 2)
        box.apply_transform(module_transform(m))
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
    mesh = trimesh.util.concatenate(meshes)
    mesh.apply_transform(module_transform(m))
    return mesh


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
