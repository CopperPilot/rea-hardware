"""Mechanical scene, collision and assembly checks in the shared world frame (see spec.py)."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import trimesh

from .. import kicad
from ..spec import Spec

SEAT_TOUCH_DEPTH_MM = 0.10  # allowed interpenetration for parts declared to rest on each other
SWEEP_STEP_MM = 0.5


@dataclass
class ScenePart:
    id: str
    kind: str  # pcba | enclosure | purchased
    mesh: trimesh.Trimesh
    role: str = "other"
    color: str = "#888888"
    proxy: bool = False
    bodies: list[trimesh.Trimesh] = field(default_factory=list)


def _file_digest(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def pcba_mesh(workspace: Path, build: Path, fmt: str = "stl", project: kicad.Project | None = None,
              tag: str = "main") -> tuple[Path, bool]:
    """Export a populated board from KiCad (cached on the PCB's content hash)."""
    proj = project or kicad.find_project(workspace)
    digest = _file_digest(proj.pcb)
    prefix = "pcba" if tag == "main" else f"pcba_{tag}"
    out = build / f"{prefix}-{digest}.{fmt}"
    if out.exists():
        return out, False
    for old in build.glob(f"{prefix}-*.{fmt}"):
        old.unlink(missing_ok=True)
    kicad.export_3d(proj, out, fmt)
    return out, True


def board_transform(sub) -> np.ndarray:
    """4x4 world transform for a sub-board (rotate XYZ Euler degrees, then translate)."""
    rx, ry, rz = (np.radians(a) for a in (list(sub.world_rotation_deg) + [0, 0, 0])[:3])
    m = trimesh.transformations.euler_matrix(rx, ry, rz, "sxyz")
    m[:3, 3] = np.asarray((list(sub.world_position_mm) + [0, 0, 0])[:3], float)
    return m


def _as_mesh(obj) -> trimesh.Trimesh:
    if isinstance(obj, trimesh.Scene):
        return obj.to_mesh() if hasattr(obj, "to_mesh") else obj.dump(concatenate=True)
    return obj


def _proxy_board(spec: Spec) -> trimesh.Trimesh:
    w, h, t = spec.board.width_mm, spec.board.height_mm, spec.fab.thickness_mm
    box = trimesh.creation.box(extents=[w, h, t])
    box.apply_translation([w / 2, -h / 2, t / 2])
    return box


def purchased_box(dims: list[float], position: list[float]) -> trimesh.Trimesh:
    box = trimesh.creation.box(extents=dims)
    box.apply_translation(np.asarray(position, float) + np.asarray(dims, float) / 2)
    return box


def load_scene(workspace: Path, spec: Spec, build: Path, require_pcba: bool = False) -> tuple[dict[str, ScenePart], list[str]]:
    notes: list[str] = []
    parts: dict[str, ScenePart] = {}
    try:
        path, fresh = pcba_mesh(workspace, build)
        mesh = _as_mesh(trimesh.load(path, force="mesh"))
        parts["pcba"] = ScenePart("pcba", "pcba", mesh, "pcba", "#1f6f43")
        notes.append(f"PCBA from KiCad export {path.name}{' (fresh)' if fresh else ' (cached)'}")
    except (kicad.KiCadError, OSError) as exc:
        if require_pcba:
            raise
        parts["pcba"] = ScenePart("pcba", "pcba", _proxy_board(spec), "pcba", "#1f6f43", proxy=True)
        notes.append(f"PCBA proxy (bare board slab): {exc}")
    if spec.sub_boards:
        projects = kicad.find_projects(workspace, spec.product.slug, [b.id for b in spec.sub_boards])
        for sb in spec.sub_boards:
            pid = f"pcba:{sb.id}"
            try:
                if sb.id not in projects:
                    raise kicad.KiCadError(f"no KiCad project for {sb.id}")
                path, _ = pcba_mesh(workspace, build, project=projects[sb.id], tag=sb.id)
                mesh = _as_mesh(trimesh.load(path, force="mesh"))
                proxy = False
            except (kicad.KiCadError, OSError) as exc:
                if require_pcba:
                    raise
                t = spec.fab.thickness_mm
                mesh = trimesh.creation.box(extents=[sb.width_mm, sb.height_mm, t])
                mesh.apply_translation([sb.width_mm / 2, -sb.height_mm / 2, t / 2])
                proxy = True
                notes.append(f"{pid} proxy (bare board slab): {exc}")
            mesh.apply_transform(board_transform(sb))
            parts[pid] = ScenePart(pid, "pcba", mesh, "pcba", "#1f6f43", proxy=proxy)
    for ep in spec.enclosure.parts:
        f = workspace / ep.file
        if not f.exists():
            notes.append(f"missing enclosure file {ep.file}")
            continue
        mesh = _as_mesh(trimesh.load(f, force="mesh"))
        bodies = list(mesh.split(only_watertight=False)) if len(mesh.faces) < 400_000 else [mesh]
        parts[ep.id] = ScenePart(ep.id, "enclosure", mesh, ep.role, ep.color, bodies=bodies)
    for pp in spec.purchased:
        parts[pp.id] = ScenePart(pp.id, "purchased", purchased_box(pp.dims_mm, pp.position_mm), "purchased", "#20242a")
    return parts, notes


def _manager(name: str, mesh: trimesh.Trimesh) -> trimesh.collision.CollisionManager:
    m = trimesh.collision.CollisionManager()
    m.add_object(name, mesh)
    return m


def nearest_footprint(workspace: Path, point: np.ndarray) -> str:
    try:
        board = kicad.load_board(kicad.find_project(workspace).pcb)
    except Exception:  # noqa: BLE001
        return ""
    if not board.footprints:
        return ""
    x0, y0 = (board.outline_bbox or (0, 0, 0, 0))[:2]
    best = min(board.footprints, key=lambda f: math.hypot(f.x - x0 - point[0], -(f.y - y0) - point[1]))
    return best.ref


@dataclass
class PairResult:
    a: str
    b: str
    allowed_touch: bool
    colliding: bool
    depth: float
    distance: float
    point: list[float] | None


def seated_pairs(parts: dict[str, ScenePart], spec: Spec) -> list[PairResult]:
    touch: set[frozenset] = set()
    for step in spec.assembly:
        for other in step.may_touch:
            touch.add(frozenset((step.part, other)))
    managers = {pid: _manager(pid, p.mesh) for pid, p in parts.items()}
    ids = list(parts)
    out = []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            hit, contacts = managers[a].in_collision_other(managers[b], return_data=True)
            depth, point = 0.0, None
            if hit and contacts:
                deepest = max(contacts, key=lambda c: c.depth)
                depth, point = float(deepest.depth), [float(v) for v in deepest.point]
            dist = 0.0 if hit else float(managers[a].min_distance_other(managers[b]))
            out.append(PairResult(a, b, frozenset((a, b)) in touch, bool(hit), depth, dist, point))
    return out


def body_overlaps(part: ScenePart, floor: float) -> list[tuple[int, int, float]]:
    """Pairs of separate bodies inside one part file (e.g. a buttons STL) closer than ``floor``."""
    bodies = [b for b in part.bodies if len(b.faces) >= 4]
    if len(bodies) < 2 or len(bodies) > 60:
        return []
    mgrs = [_manager(str(i), b) for i, b in enumerate(bodies)]
    bad = []
    for i in range(len(bodies)):
        for j in range(i + 1, len(bodies)):
            if bodies[i].bounds is not None:
                gap = np.maximum(bodies[i].bounds[0] - bodies[j].bounds[1], bodies[j].bounds[0] - bodies[i].bounds[1])
                if np.any(gap > floor + 1e-6):
                    continue
            hit = mgrs[i].in_collision_other(mgrs[j])
            d = 0.0 if hit else float(mgrs[i].min_distance_other(mgrs[j]))
            if d < floor:
                bad.append((i, j, d))
    return bad


@dataclass
class SweepHit:
    part: str
    obstacle: str
    offset_mm: float


def sweep_assembly(parts: dict[str, ScenePart], spec: Spec, step_mm: float = SWEEP_STEP_MM) -> list[SweepHit]:
    """Move each part along its insertion path into an assembly of the parts installed before it."""
    hits: list[SweepHit] = []
    installed = trimesh.collision.CollisionManager()
    have_any = False
    for step in spec.assembly:
        part = parts.get(step.part)
        if part is None:
            continue
        d = np.asarray(step.direction, float)
        d = d / np.linalg.norm(d)
        if have_any and step.travel_mm > 0:
            n = max(2, int(math.ceil(step.travel_mm / step_mm)))
            first_hit: dict[str, float] = {}
            for k in range(n, 0, -1):
                s = step.travel_mm * k / n
                tf = np.eye(4)
                tf[:3, 3] = -d * s
                hit, names = installed.in_collision_single(part.mesh, transform=tf, return_names=True)
                if not hit:
                    continue
                for name in names:
                    if name in step.may_touch and s <= 0.3:
                        continue
                    first_hit.setdefault(name, s)
            for name, s in first_hit.items():
                hits.append(SweepHit(step.part, name, round(s, 2)))
        installed.add_object(step.part, part.mesh)
        have_any = True
    return hits


def articulation_transform(art, deg: float) -> np.ndarray:
    """Rotation of an articulated group about its hinge axis by ``deg`` (0 = closed, art.open_deg = use pose)."""
    return trimesh.transformations.rotation_matrix(math.radians(deg), np.asarray(art.axis, float),
                                                   np.asarray(art.pivot_mm, float))


def posed(parts: dict[str, ScenePart], spec: Spec, fraction: float = 1.0) -> dict[str, ScenePart]:
    """The scene with every articulation opened by ``fraction`` of its open angle (1.0 = use pose)."""
    out = dict(parts)
    for art in spec.articulations:
        tf = articulation_transform(art, art.open_deg * fraction)
        for pid in art.parts:
            if pid in out:
                p = out[pid]
                m = p.mesh.copy()
                m.apply_transform(tf)
                out[pid] = ScenePart(p.id, p.kind, m, p.role, p.color, p.proxy)
    return out


@dataclass
class SwingHit:
    articulation: str
    part: str
    obstacle: str
    angle_deg: float
    depth_mm: float


def sweep_articulations(parts: dict[str, ScenePart], spec: Spec, steps: int = 24) -> list[SwingHit]:
    """Swing each hinged group from closed to its open angle; report anything it runs into on the way.
    Contacts that already exist closed (hinge barrels, a lid resting on bumpers) may persist but not deepen."""
    hits: list[SwingHit] = []
    for art in spec.articulations:
        moving = [pid for pid in art.parts if pid in parts]
        static = trimesh.collision.CollisionManager()
        n_static = 0
        for pid, p in parts.items():
            if pid not in art.parts:
                static.add_object(pid, p.mesh)
                n_static += 1
        if not moving or not n_static:
            continue
        base: dict[tuple[str, str], float] = {}
        for pid in moving:
            hit, data = static.in_collision_single(parts[pid].mesh, return_data=True)
            for c in data if hit else []:
                key = (pid, next(iter(c.names - {"__external"}), ""))
                base[key] = max(base.get(key, 0.0), float(c.depth))
        seen: set[tuple[str, str]] = set()
        for k in range(1, steps + 1):
            ang = art.open_deg * k / steps
            tf = articulation_transform(art, ang)
            for pid in moving:
                hit, data = static.in_collision_single(parts[pid].mesh, transform=tf, return_data=True)
                for c in data if hit else []:
                    other = next(iter(c.names - {"__external"}), "")
                    key = (pid, other)
                    if key in seen or float(c.depth) <= base.get(key, -1.0) + SEAT_TOUCH_DEPTH_MM:
                        continue
                    seen.add(key)
                    hits.append(SwingHit(art.id, pid, other, round(ang, 1), round(float(c.depth), 2)))
    return hits


def self_test(mesh: trimesh.Trimesh) -> str | None:
    """Prove the collision engine can fail on this geometry: an overlapping copy must collide and a
    copy moved clear by 0.5 mm must measure ~0.5 mm. Returns an error string or None."""
    a = _manager("a", mesh)
    tf = np.eye(4)
    tf[0, 3] = 0.2
    if not a.in_collision_single(mesh, transform=tf):
        return "self-test: an overlapping copy was not detected as a collision"
    ext = float(mesh.extents[0])
    tf[0, 3] = ext + 0.5
    d = a.min_distance_single(mesh, transform=tf)
    if not (0.3 <= d <= 0.7):
        return f"self-test: expected ~0.5 mm separation, measured {d:.3f} mm"
    return None


def opening_blocked(parts: dict[str, ScenePart], spec: Spec, feature) -> bool | None:
    """Ray test: is the feature's center covered by a shell part? None if not testable."""
    if getattr(feature, "pose", "closed") == "open":
        return None  # only exposed in the use pose; judged on the open-pose renders
    if feature.center_mm is None or feature.view not in ("front", "rear", "top", "bottom", "left", "right"):
        return None
    # Anything solid that is not the feature itself can block it (a strap lug over a port counts).
    shells = [p.mesh for p in parts.values() if p.kind == "enclosure" and p.role in ("shell", "door", "strap", "other")]
    if not shells:
        return None
    ox, oy, oz = (spec.envelope.front_origin_world_mm + [0, 0, 0])[:3]
    W, H, D = spec.envelope.width_mm, spec.envelope.height_mm, spec.envelope.depth_mm
    u, v = feature.center_mm[:2]
    # Rays start just outside the body face: things far away (the far side of a wrist strap) do not count,
    # but anything sitting on the face (a strap lug over a port) does.
    far = 5.0
    if feature.view == "front":
        origin, direction = [ox + u, oy - v, oz + far], [0, 0, -1]
    elif feature.view == "rear":
        origin, direction = [ox + W - u, oy - v, oz - D - far], [0, 0, 1]
    elif feature.view == "top":
        origin, direction = [ox + u, oy + far, oz - v], [0, -1, 0]
    elif feature.view == "bottom":
        origin, direction = [ox + u, oy - H - far, oz - v], [0, 1, 0]
    elif feature.view == "left":
        origin, direction = [ox - far, oy - u, oz - v], [1, 0, 0]
    else:
        origin, direction = [ox + W + far, oy - u, oz - v], [-1, 0, 0]
    # Five rays: the centre and four points at +/-30% of the feature size. A pinhole that lets one ray
    # through is not an opening.
    origin = np.asarray(origin, float)
    dvec = np.asarray([direction], float)
    sw, sh = ((feature.size_mm or [0, 0]) + [0, 0])[:2]
    du, dv = 0.3 * sw, 0.3 * sh
    # Offsets in the view plane: u maps to the first in-plane world axis, v to the second.
    axes = {"front": ([1, 0, 0], [0, -1, 0]), "rear": ([-1, 0, 0], [0, -1, 0]), "top": ([1, 0, 0], [0, 0, -1]),
            "bottom": ([1, 0, 0], [0, 0, -1]), "left": ([0, -1, 0], [0, 0, -1]), "right": ([0, -1, 0], [0, 0, -1])}
    ua, va = (np.asarray(a, float) for a in axes[feature.view])
    origins = [origin + ua * a + va * b for a, b in ((0, 0), (du, 0), (-du, 0), (0, dv), (0, -dv))]
    depth_limit = far + (2.5 if feature.kind in ("button", "switch", "port", "display", "sensor", "led") else 1.0)
    for o in origins:
        o = o.reshape(1, 3)
        for m in shells:
            locs, _, _ = m.ray.intersects_location(o, dvec)
            if len(locs) and np.min(np.linalg.norm(locs - o, axis=1)) < depth_limit:
                return True
    return False
