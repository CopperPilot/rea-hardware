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
MAX_ACTUATOR_MM = 40.0  # longest believable button/plunger/knob along its motion (a tall mouse button is ~30)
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
    decor: trimesh.Trimesh | None = None  # printed detail (legends): rendered, never collision-checked
    decor_color: str = "#f2f2f2"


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
        parts[ep.id] = ScenePart(ep.id, "enclosure", mesh, ep.role, ep.color, bodies=bodies,
                                 decor=_decor(workspace, ep.decor, notes), decor_color=ep.decor_color)
    for pp in spec.purchased:
        mesh, proxy = purchased_box(pp.dims_mm, pp.position_mm), True
        if pp.model:
            f = workspace / pp.model
            if f.exists():
                mesh, proxy = _as_mesh(trimesh.load(f, force="mesh")), False
            else:
                notes.append(f"missing purchased model {pp.model} (part {pp.id}); using its dims_mm box")
        parts[pp.id] = ScenePart(pp.id, "purchased", mesh, "purchased", pp.color, proxy=proxy,
                                 decor=_decor(workspace, pp.decor, notes), decor_color=pp.decor_color)
    return parts, notes


def _decor(workspace: Path, rel: str | None, notes: list[str]) -> trimesh.Trimesh | None:
    if not rel:
        return None
    f = workspace / rel
    if not f.exists():
        notes.append(f"missing decor file {rel}")
        return None
    return _as_mesh(trimesh.load(f, force="mesh"))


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
                snap_ok = set()
                if getattr(step, "held_by", None) == "snap" and set(names) & set(step.held_with):
                    # a snap barb flexes past the part it snaps into: allow up to SNAP_MAX_MM interference
                    _, data = installed.in_collision_single(part.mesh, transform=tf, return_data=True)
                    for c in data:
                        nm = next(iter(c.names - {"__external"}), "")
                        if nm in step.held_with and float(c.depth) <= SNAP_MAX_MM:
                            snap_ok.add(nm)
                for name in names:
                    if name in step.may_touch and s <= 0.3:
                        continue
                    if name in snap_ok:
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


def follow_transform(spec: Spec, part_id: str, fraction: float) -> np.ndarray:
    """World transform of a point that moves with ``part_id`` when articulations open by ``fraction``."""
    for art in spec.articulations:
        if part_id and part_id in art.parts:
            return articulation_transform(art, art.open_deg * fraction)
    return np.eye(4)


def _apply(tf: np.ndarray, pt) -> np.ndarray:
    return (tf @ np.append(np.asarray(pt, float), 1.0))[:3]


class Connectors:
    """Resolves cable ends to world points: board connectors from the KiCad PCB, bought parts from the spec."""

    def __init__(self, workspace: Path, spec: Spec):
        self.workspace, self.spec = workspace, spec
        self._boards: dict[str, tuple] = {}

    def _board(self, part_id: str):
        if part_id not in self._boards:
            bid = "main" if part_id == "pcba" else part_id.split(":", 1)[1]
            projects = kicad.find_projects(self.workspace, self.spec.product.slug, [b.id for b in self.spec.sub_boards])
            if bid not in projects:
                raise kicad.KiCadError(f"no KiCad project for board {bid}")
            board = kicad.load_board(projects[bid].pcb)
            tf = np.eye(4)
            if bid != "main":
                tf = board_transform(next(b for b in self.spec.sub_boards if b.id == bid))
            self._boards[part_id] = (board, tf)
        return self._boards[part_id]

    def resolve(self, end) -> tuple[np.ndarray, dict]:
        """(world point in the closed pose, {pins, pitch_mm, kind}) or raises LookupError with the reason."""
        if end.part == "pcba" or end.part.startswith("pcba:"):
            try:
                board, tf = self._board(end.part)
            except kicad.KiCadError as exc:
                raise LookupError(str(exc)) from exc
            fp = board.by_ref().get(end.connector)
            if fp is None:
                raise LookupError(f"{end.part} has no footprint {end.connector}")
            x0, y0 = (board.outline_bbox or (0, 0, 0, 0))[:2]
            z = board.thickness if fp.layer.startswith("F") else 0.0
            pads = {n: _apply(tf, [px - x0, -(py - y0), z]) for n, (px, py) in fp.pad_xy.items()}
            return _apply(tf, [fp.x - x0, -(fp.y - y0), z]), {"pins": fp.pads, "pitch_mm": 0.0, "kind": fp.lib_id,
                                                               "pads_world": pads}
        pp = next((p for p in self.spec.purchased if p.id == end.part), None)
        if pp is None:
            raise LookupError(f"unknown part {end.part}")
        k = next((c for c in pp.connectors if c.id == end.connector), None)
        if k is None:
            raise LookupError(f"{end.part} has no connector {end.connector}")
        pt, frame = connector_world(pp, k)
        if pt is None:
            raise LookupError(f"{end.part}.{end.connector} at {k.at_mm} is not on the part (neither as a world point nor "
                              f"as an offset from position_mm {pp.position_mm}, box {pp.dims_mm})")
        return pt, {"pins": k.pins, "pitch_mm": k.pitch_mm, "kind": k.kind, "frame": frame}


def connector_world(pp, k, slack: float = 3.0):
    """A bought part's connector point in the world frame. ``at_mm`` is accepted as a world point or as an offset
    from the part's ``position_mm`` (both readings are natural); whichever lies on the part's box wins.
    Returns (point or None, "world" | "local")."""
    lo = np.asarray(pp.position_mm, float)
    hi = lo + np.asarray(pp.dims_mm, float)
    w = np.asarray(k.at_mm, float)

    def on_box(p):
        return bool(np.all(p >= lo - slack) and np.all(p <= hi + slack))

    if on_box(w):
        return w, "world"
    if on_box(lo + w):
        return lo + w, "local"
    return None, ""


def cable_points(conns: Connectors, spec: Spec, cable, fraction: float = 0.0) -> np.ndarray:
    """Polyline of a cable's route (ends + waypoints) with articulations open by ``fraction``."""
    a, _ = conns.resolve(cable.a)
    b, _ = conns.resolve(cable.b)
    pts = [_apply(follow_transform(spec, cable.a.part, fraction), a)]
    pts += [_apply(follow_transform(spec, w.follows, fraction), w.at_mm) for w in cable.route]
    pts.append(_apply(follow_transform(spec, cable.b.part, fraction), b))
    return np.asarray(pts, float)


def polyline_length(pts: np.ndarray) -> float:
    return float(np.sum(np.linalg.norm(np.diff(pts, axis=0), axis=1))) if len(pts) > 1 else 0.0


def resample(pts: np.ndarray, step: float) -> np.ndarray:
    out = [pts[0]]
    for p, q in zip(pts[:-1], pts[1:], strict=True):
        n = max(1, int(math.ceil(np.linalg.norm(q - p) / step)))
        out += [p + (q - p) * k / n for k in range(1, n + 1)]
    return np.asarray(out)


def cable_mesh(pts: np.ndarray, width: float, flat: bool = True, thickness: float = 0.25) -> trimesh.Trimesh | None:
    """A ribbon (flat cable) or a round bundle along a polyline, as one mesh of per-segment pieces (render only)."""
    pieces = []
    y_prev = None
    for p, q in zip(pts[:-1], pts[1:], strict=True):
        d = q - p
        L = float(np.linalg.norm(d))
        if L < 1e-6:
            continue
        if not flat:
            pieces.append(trimesh.creation.cylinder(radius=width / 2, segment=[p, q], sections=12))
            continue
        x = d / L
        # Carry the ribbon's width direction along the route (parallel transport) so it bends, not twists.
        y = None
        if y_prev is not None:
            y = y_prev - (y_prev @ x) * x
            y = y / np.linalg.norm(y) if np.linalg.norm(y) > 1e-3 else None
        if y is None:
            ref = np.array([0.0, 0, 1]) if abs(x[2]) < 0.9 else np.array([0.0, 1, 0])
            y = np.cross(ref, x)
            y /= np.linalg.norm(y)
        y_prev = y
        z = np.cross(x, y)
        box = trimesh.creation.box(extents=[L + 0.01, width, thickness])
        tf = np.eye(4)
        tf[:3, 0], tf[:3, 1], tf[:3, 2], tf[:3, 3] = x, y, z, (p + q) / 2
        box.apply_transform(tf)
        pieces.append(box)
    return trimesh.util.concatenate(pieces) if pieces else None


def hinge_offsets(parts: dict[str, ScenePart], spec: Spec) -> list[tuple[str, str, float]]:
    """(articulation, hinge part, distance from the hinge axis to the part's nearest point) per hinge part."""
    out = []
    for art in spec.articulations:
        ax = np.asarray(art.axis, float)
        ax /= np.linalg.norm(ax)
        piv = np.asarray(art.pivot_mm, float)
        for h in art.hinge_parts:
            if h not in parts:
                continue
            v = parts[h].mesh.vertices - piv
            dist = np.linalg.norm(v - np.outer(v @ ax, ax), axis=1)
            out.append((art.id, h, float(dist.min())))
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


# Offsets in a view plane: the view's u (x right) and v (y down) as world directions.
VIEW_AXES = {"front": ([1, 0, 0], [0, -1, 0]), "rear": ([-1, 0, 0], [0, -1, 0]), "top": ([1, 0, 0], [0, 0, -1]),
             "bottom": ([1, 0, 0], [0, 0, -1]), "left": ([0, -1, 0], [0, 0, -1]), "right": ([0, -1, 0], [0, 0, -1])}


def port_against_board(spec: Spec, feature) -> str | None:
    """A PCB-mounted receptacle's mouth lies parallel to its board: the opening's long side must too.
    Returns a problem description, or None (fine / not checkable)."""
    if feature.kind != "port" or not feature.size_mm or feature.view not in VIEW_AXES or "vertical" in (
            feature.notes or "").lower():
        return None
    boards = [(spec.board, np.array([0.0, 0, 1]))]
    boards += [(sb, board_transform(sb)[:3, :3] @ np.array([0.0, 0, 1])) for sb in spec.sub_boards]
    for bs, normal in boards:
        if any(getattr(pl, "feature", None) == feature.id for pl in bs.placement):
            w, h = (list(feature.size_mm) + [0, 0])[:2]
            if abs(w - h) < 0.25 * max(w, h):
                return None  # round-ish (audio jack): no long side
            u, v = (np.asarray(a, float) for a in VIEW_AXES[feature.view])
            long_axis = u if w >= h else v
            if abs(float(long_axis @ normal)) > 0.7:
                return (f"the opening's long side ({max(w, h)} mm) runs through the PCB's plane, but a receptacle "
                        "soldered to that board has its mouth parallel to it (swap size_mm, or mark notes 'vertical "
                        "mount' if it really is one)")
    return None


def feature_ray(spec: Spec, feature, far: float = 5.0, swap_uv: bool = False) -> tuple[list[float], list[float]]:
    """A point ``far`` mm outside the feature's face and the inward direction (world frame, closed pose).

    Side views (left/right): u runs down the height from the top edge (towards -Y), v runs through the thickness from
    the front face (towards -Z). ``swap_uv`` reads the centre the other way round, to tell an author who wrote
    [depth, height] what went wrong (flip phone i1: a SIM slot at [8.5, 66] read as 66 mm deep, 76 mm from its
    connector).
    """
    ox, oy, oz = (spec.envelope.front_origin_world_mm + [0, 0, 0])[:3]
    W, H, D = spec.envelope.width_mm, spec.envelope.height_mm, spec.envelope.depth_mm
    u, v = feature.center_mm[:2]
    if swap_uv:
        u, v = v, u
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
    return origin, direction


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
    far = 5.0
    origin, direction = feature_ray(spec, feature, far)
    # Five rays: the centre and four points at +/-30% of the feature size. A pinhole that lets one ray
    # through is not an opening.
    origin = np.asarray(origin, float)
    dvec = np.asarray([direction], float)
    sw, sh = ((feature.size_mm or [0, 0]) + [0, 0])[:2]
    du, dv = 0.3 * sw, 0.3 * sh
    ua, va = (np.asarray(a, float) for a in VIEW_AXES[feature.view])
    origins = [origin + ua * a + va * b for a, b in ((0, 0), (du, 0), (-du, 0), (0, dv), (0, -dv))]
    depth_limit = far + (2.5 if feature.kind in ("button", "switch", "port", "display", "sensor", "led") else 1.0)
    for o in origins:
        o = o.reshape(1, 3)
        for m in shells:
            locs, _, _ = m.ray.intersects_location(o, dvec)
            if len(locs) and np.min(np.linalg.norm(locs - o, axis=1)) < depth_limit:
                return True
    return False


# ----------------------------------------------------------------------------- actuators


def component_mesh(workspace: Path, spec: Spec, part: str, ref: str, build: Path) -> trimesh.Trimesh | None:
    """One placed component's 3D model (from KiCad, --component-filter) in the world frame, or None."""
    bid = "main" if part == "pcba" else part.split(":", 1)[1]
    projects = kicad.find_projects(workspace, spec.product.slug, [b.id for b in spec.sub_boards])
    if bid not in projects:
        return None
    pcb = projects[bid].pcb
    out = build / f"comp-{bid}-{ref}-{_file_digest(pcb)}.stl"
    if not out.exists():
        for old in build.glob(f"comp-{bid}-{ref}-*.stl"):
            old.unlink(missing_ok=True)
        try:
            kicad.run_cli("pcb", "export", "stl", "-f", "-o", str(out), *kicad.ORIGIN_3D, "--no-board-body", "--subst-models",
                          "--component-filter", ref, str(pcb))
        except kicad.KiCadError:
            return None
    if not out.exists() or out.stat().st_size < 200:
        return None
    mesh = _as_mesh(trimesh.load(out, force="mesh"))
    if bid != "main":
        mesh.apply_transform(board_transform(next(b for b in spec.sub_boards if b.id == bid)))
    return mesh if len(mesh.faces) else None


def _nearest_body(part: ScenePart, point: np.ndarray) -> trimesh.Trimesh:
    bodies = [b for b in (part.bodies or [part.mesh]) if len(b.faces) >= 4]
    return min(bodies, key=lambda b: float(np.linalg.norm(b.centroid - point))) if bodies else part.mesh


@dataclass
class ActuatorResult:
    id: str
    ok: bool
    problems: list[str]
    metrics: dict
    body_index: int | None = None  # which body of the case part works the target


def symmetry_axis(mesh: trimesh.Trimesh, tol: float = 0.15) -> np.ndarray | None:
    """Unit axis a roughly rotationally symmetric body (wheel, knob, crown) is round about, or None if it is not
    symmetric: two principal moments within ``tol`` of each other, the third one distinct."""
    try:
        comps = np.asarray(mesh.principal_inertia_components, float)
        vecs = np.asarray(mesh.principal_inertia_vectors, float)
    except Exception:  # noqa: BLE001 - open or degenerate mesh: no opinion
        return None
    if comps.shape != (3,) or not np.all(np.isfinite(comps)) or comps.max() <= 0:
        return None
    for i in range(3):
        a, b = [comps[j] for j in range(3) if j != i]
        if abs(a - b) <= tol * max(a, b) and abs(comps[i] - (a + b) / 2) > tol * max(a, b):
            v = vecs[i]
            return v / (np.linalg.norm(v) or 1)
    return None


def check_actuator(workspace: Path, spec: Spec, parts: dict[str, ScenePart], act, build: Path,
                   target_mesh: trimesh.Trimesh | None = None) -> ActuatorResult:
    """Does the case part physically work its electrical part? Push/slide: aligned with the element's axis, a gap
    at rest no bigger than the travel, contact after the travel. Rotate: coaxial with the shaft and reaching it.
    Magnetic/optical: within range, along the sensor's axis."""
    probs: list[str] = []
    m: dict = {}
    feat = next((f for f in spec.fidelity.must_match if f.id == act.feature), None)
    case = parts.get(act.case_part)
    if feat is None or case is None:
        return ActuatorResult(act.id, False, ["feature or case part missing"], m)
    if target_mesh is None:
        if act.target.part.startswith("pcba"):
            target_mesh = component_mesh(workspace, spec, act.target.part, act.target.ref, build)
        elif act.target.part in parts:
            target_mesh = parts[act.target.part].mesh
    if target_mesh is None:
        return ActuatorResult(act.id, False, [f"no 3D model for {act.target.part} {act.target.ref}: cannot check it"], m)
    # The moving body is the case part's body nearest the target (one STL may hold several buttons); it moves
    # inward through the face the feature is on. Feature coordinates are not trusted for position.
    body = _nearest_body(case, target_mesh.centroid)
    bodies = case.bodies or [case.mesh]
    body_index = next((i for i, b in enumerate(bodies) if b is body), None)
    origin = body.centroid
    if feat.view in VIEW_AXES:
        _, inward = feature_ray(spec, feat, 0.0)
        inward = np.asarray(inward, float)
    else:
        inward = np.asarray(act.element_axis, float)
    axis = np.asarray(act.element_axis, float)
    axis = axis / (np.linalg.norm(axis) or 1)
    # Measured, not declared: the control must meet its switch on the switch's plunger/stem/shaft side. Watch i10's
    # crown met its encoder's flat side wall and both side buttons the walls of their switches; desktop i15's boot
    # cap sat beside a top-pushed switch. Each declared an element_axis matching the motion, so the gate passed.
    if act.kind in ("push", "rotate") and act.target.part.startswith("pcba") and act.target.ref:
        toward = _snap(body.centroid - target_mesh.centroid)
        ratio = facing_ratio(target_mesh, toward)
        m["facing_ratio"] = round(ratio, 2)
        m["meets_switch_from"] = toward.astype(int).tolist()
        bore = act.kind == "rotate" and cavity_fraction(target_mesh, -toward) >= MOUTH_MIN_FRACTION
        up = _board_up(spec, act.target.part)
        if not bore and abs(float(toward @ up)) < 0.5:  # pushed from the side: the tip must not be the terminals
            th = tip_height(target_mesh, toward, up)
            m["tip_height_mm"] = round(th, 2)
            if th <= TERMINAL_HEIGHT_MM:
                what = "shaft or bore" if act.kind == "rotate" else "plunger"
                probs.append(f"the {feat.name} meets {act.target.ref} from {toward.astype(int).tolist()} on its "
                             f"solder terminals (the outermost part on that side is {th:.2f} mm high, on the board), "
                             f"not its {what}: rotate {act.target.ref} so its {what} faces the {feat.name}, or use "
                             "a part actuated from that side")
                ratio = 0.0  # reported above; skip the flat-wall message
        if act.kind == "rotate":  # before the bore exception: desktop i17's encoder body read as a bore from +Z
            other = shaft_elsewhere(target_mesh, toward)
            if other is not None:
                probs.append(f"the {feat.name} sits on the {toward.astype(int).tolist()} side of {act.target.ref}, but "
                             f"its shaft points {other.astype(int).tolist()} (measured on its 3D model): put the wheel "
                             "on the shaft, coaxial with it, or use an encoder whose shaft points at the control")
                ratio, bore = 0.0, True  # reported; skip the flat-wall message
        if ratio > ACTUATOR_FACE_MAX and not bore:
            where = ("its 3D model shows no plunger, stem or shaft on any side (a placeholder: use the part's real "
                     "model)" if is_featureless(target_mesh) else "check its datasheet drawing for the actuator side")
            what = "shaft or bore" if act.kind == "rotate" else "plunger"
            probs.append(f"the {feat.name} meets {act.target.ref} from {toward.astype(int).tolist()}, on a flat side "
                         f"of its 3D model (not its {what}): {where}. Rotate/flip {act.target.ref} so its {what} faces "
                         f"the {feat.name}, or use a part actuated from that side (side-actuated switch, side-shaft "
                         "encoder)")
        elif abs(float(axis @ toward)) < 0.9:
            probs.append(f"element_axis {np.round(axis, 2).tolist()} says {act.target.ref} is worked along that axis, "
                         f"but the {feat.name} sits on its {toward.astype(int).tolist()} side: fix the placement or "
                         "the axis so they agree")
    tgt = _manager("target", target_mesh)
    gap_rest = 0.0 if tgt.in_collision_single(body) else float(tgt.min_distance_single(body))
    m["gap_rest_mm"] = round(gap_rest, 3)
    # A control is a short part near its switch: a 250 mm rod from a front button to a rear-wall board "works" in
    # geometry and in no real product. Put the switch near the control (front daughter board or flex) instead.
    reach = float(np.ptp(body.vertices @ inward))
    m["length_along_motion_mm"] = round(reach, 1)
    if act.kind in ("push", "slide", "rotate") and reach > MAX_ACTUATOR_MM:
        probs.append(f"the {feat.name} is a {reach:.0f} mm long part along its motion; a real button/knob is under "
                     f"{MAX_ACTUATOR_MM:.0f} mm - put {act.target.ref or act.target.part} near the control (a small "
                     "board or flex behind that face)")
    if act.kind in ("push", "slide"):
        cos = abs(float(axis @ inward))
        m["alignment"] = round(cos, 3)
        if cos < 0.94:
            probs.append(f"the {feat.name} moves along {np.round(inward, 2).tolist()} but {act.target.ref or act.target.part} "
                         f"is actuated along {np.round(axis, 2).tolist()} (use a part actuated in the button's direction, "
                         "e.g. a side-actuated switch for a side button)")
        travel = max(act.travel_mm, 0.05)
        if gap_rest > travel + 0.05:
            probs.append(f"the {feat.name} sits {gap_rest:.2f} mm from {act.target.ref or act.target.part}; pressed by its "
                         f"{travel} mm travel it never reaches it (add a plunger/stem, or move the switch to the wall)")
        tf = np.eye(4)
        tf[:3, 3] = inward * (travel + 0.05)
        pressed = tgt.in_collision_single(body, transform=tf)
        m["contact_when_pressed"] = bool(pressed)
        if not pressed and gap_rest <= travel + 0.05:
            probs.append(f"pressed by {travel} mm the {feat.name} still does not touch {act.target.ref or act.target.part}")
    elif act.kind == "rotate":
        cos = abs(float(axis @ inward))
        m["alignment"] = round(cos, 3)
        if cos < 0.96:
            probs.append(f"the {feat.name} turns about {np.round(inward, 2).tolist()} but the {act.target.ref or act.target.part} "
                         f"shaft axis is {np.round(axis, 2).tolist()}")
        # The part itself must be round about the axis it turns on: a disc mounted edge-on to its encoder shaft
        # spins free in a sweep and passes everything else (desktop i13's brightness wheel; the judge caught it).
        sym = symmetry_axis(body)
        if sym is not None:
            m["shape_alignment"] = round(abs(float(sym @ inward)), 3)
            if abs(float(sym @ inward)) < 0.9:
                probs.append(f"the {feat.name} is round about {np.round(sym, 2).tolist()}, not about the axis it turns "
                             f"on {np.round(inward, 2).tolist()}: mount the wheel on the shaft, facing along it")
        c = target_mesh.centroid - origin
        off = float(np.linalg.norm(c - (c @ inward) * inward))
        m["coaxial_offset_mm"] = round(off, 2)
        if off > 1.0:
            probs.append(f"the {feat.name} is {off:.1f} mm off the {act.target.ref or act.target.part} shaft axis")
        if gap_rest > 0.3:
            probs.append(f"the {feat.name} stops {gap_rest:.2f} mm short of the {act.target.ref or act.target.part} shaft "
                         "(the crown must sit on the shaft)")
        # It must actually turn: spin it a full turn about its axis against the rest of the case.
        others = [(pid, p.mesh) for pid, p in parts.items() if pid != act.case_part and p.kind == "enclosure"
                  and p.role not in ("strap",)]
        if others:
            mgr = trimesh.collision.CollisionManager()
            for pid, mesh in others:
                mgr.add_object(pid, mesh)
            base_hit, base_d = mgr.in_collision_single(body, return_data=True)
            base = {next(iter(c.names - {"__external"}), ""): float(c.depth) for c in base_d} if base_hit else {}
            for deg in range(30, 360, 30):
                tf = trimesh.transformations.rotation_matrix(math.radians(deg), inward, body.centroid)
                hit, data = mgr.in_collision_single(body, transform=tf, return_data=True)
                bad = [(next(iter(c.names - {"__external"}), ""), float(c.depth)) for c in data
                       if float(c.depth) > base.get(next(iter(c.names - {"__external"}), ""), 0.0) + 0.1] if hit else []
                if bad:
                    probs.append(f"the {feat.name} cannot turn: at {deg} deg it hits {bad[0][0]} "
                                 f"({bad[0][1]:.2f} mm); give it a round bore / clearance all the way round")
                    m["blocked_at_deg"] = deg
                    break
    else:  # magnetic / optical
        d = body.centroid - target_mesh.centroid
        dist = float(np.linalg.norm(d))
        m["distance_mm"] = round(dist, 2)
        if dist > act.range_mm:
            probs.append(f"the {feat.name} is {dist:.1f} mm from {act.target.ref or act.target.part}, beyond its "
                         f"{act.range_mm} mm range")
        if dist > 1e-6 and abs(float(axis @ (d / dist))) < 0.9:
            probs.append(f"{act.target.ref or act.target.part} looks along {np.round(axis, 2).tolist()} but the "
                         f"{feat.name} is off that axis")
    return ActuatorResult(act.id, not probs, probs, m, body_index)


# ----------------------------------------------------------------------------------------- actuator facing side
ACTUATOR_FACE_DEPTH_MM = 0.1  # the outermost slice of the switch towards its button (its tip)
ACTUATOR_FACE_MAX = 0.6  # that slice's outline / the switch's whole outline: a plunger, stem or shaft tip is small


def _outline_area(pts2: np.ndarray) -> float:
    from scipy.spatial import ConvexHull

    try:
        return float(ConvexHull(pts2).volume)
    except Exception:
        return 0.0


def facing_ratio(mesh: trimesh.Trimesh, toward: np.ndarray, depth: float = ACTUATOR_FACE_DEPTH_MM) -> float:
    """How much of a switch's side facing ``toward`` is its outermost tip: the outline of the slice within ``depth``
    of its outer face, over the outline of the whole part (both seen along ``toward``). Calibrated on 72 controls
    plus watch i10 before and after its fix: plungers, stems and shafts (rounded or narrow tips) 0.05-0.48; flat side
    walls 0.67-1.0. A 0.3 mm slice could not tell a wide side-switch bar (0.70) from a stepped wall (0.68-0.71)."""
    d = np.asarray(toward, float)
    d = d / (np.linalg.norm(d) or 1)
    a = np.cross(d, [0.0, 0, 1])
    a = a if np.linalg.norm(a) > 0.1 else np.cross(d, [1.0, 0, 0])
    a /= np.linalg.norm(a)
    b = np.cross(d, a)
    pts, _ = trimesh.sample.sample_surface(mesh, 30000, seed=0)
    e = pts @ d
    sl = pts[e > e.max() - depth]
    whole = _outline_area(np.c_[pts @ a, pts @ b])
    return _outline_area(np.c_[sl @ a, sl @ b]) / whole if whole > 1e-9 else 1.0


TERMINAL_HEIGHT_MM = 0.8  # a tip no higher than this above the part's underside is its solder terminals (pins 0.60, lowest real side plunger 1.10)


def tip_height(mesh: trimesh.Trimesh, toward: np.ndarray, up: np.ndarray,
               depth: float = ACTUATOR_FACE_DEPTH_MM) -> float:
    """How high above the part's underside (along ``up``, the board normal) its outermost tip towards ``toward``
    reaches. Side plungers and shafts sit at mid-body height; solder terminals lie on the board (watch i11: the
    crown met its encoder's three pins, a 0.03 facing ratio that read as a shaft)."""
    d = np.asarray(toward, float)
    u = np.asarray(up, float)
    pts, _ = trimesh.sample.sample_surface(mesh, 30000, seed=0)
    e = pts @ d
    tip = pts[e > e.max() - depth]
    h = pts @ u
    return float((tip @ u).max() - h.min()) if len(tip) else 0.0


SHAFT_MIN_MM = 3.0  # a protrusion this long, and twice what faces the control, is the part's shaft


def proud_depth(mesh: trimesh.Trimesh, toward: np.ndarray, frac: float = 0.5) -> float:
    """How far the part sticks out towards ``toward`` before its cross-section reaches ``frac`` of the whole part:
    a shaft or threaded bushing is several mm, a boss or terminal a fraction of one."""
    d = np.asarray(toward, float)
    a = np.cross(d, [0.0, 0, 1])
    a = a if np.linalg.norm(a) > 0.1 else np.cross(d, [1.0, 0, 0])
    a /= np.linalg.norm(a)
    b = np.cross(d, a)
    pts, _ = trimesh.sample.sample_surface(mesh, 40000, seed=0)
    e = pts @ d
    full = _outline_area(np.c_[pts @ a, pts @ b])
    for t in np.arange(0.2, float(np.ptp(e)) + 0.2, 0.2):
        sl = pts[(e > e.max() - t) & (e <= e.max() - t + 0.4)]
        if len(sl) > 3 and _outline_area(np.c_[sl @ a, sl @ b]) >= frac * full:
            return float(t)
    return float(np.ptp(e))


def shaft_elsewhere(mesh: trimesh.Trimesh, toward: np.ndarray) -> np.ndarray | None:
    """The side a part's long shaft points to, when that is not ``toward`` (desktop i17: the brightness wheel faced
    +Z while its right-angle encoder's 18 mm shaft pointed -Y), else None."""
    here = proud_depth(mesh, toward)
    best = max(_AXES6, key=lambda ax: proud_depth(mesh, ax))
    far = proud_depth(mesh, best)
    if float(best @ np.asarray(toward, float)) < 0.9 and far >= SHAFT_MIN_MM and far >= 2 * here:
        return best
    return None


def is_featureless(mesh: trimesh.Trimesh) -> bool:
    """No side of the model has anything standing out (a box placeholder). Which small feature is the plunger cannot
    be told from the mesh alone: terminal tabs are small too, so only this case is reported."""
    return all(facing_ratio(mesh, ax) > ACTUATOR_FACE_MAX for ax in _AXES6)


def _board_up(spec, part: str) -> np.ndarray:
    """World normal of the board a PCBA part sits on (main board +Z)."""
    if part.startswith("pcba:"):
        bid = part.split(":", 1)[1]
        sb = next((b for b in spec.sub_boards if b.id == bid), None)
        if sb is not None:
            n = board_transform(sb)[:3, :3] @ np.array([0.0, 0, 1])
            return n / np.linalg.norm(n)
    return np.array([0.0, 0, 1])


def _snap(v: np.ndarray) -> np.ndarray:
    out = np.zeros(3)
    i = int(np.argmax(np.abs(v)))
    out[i] = 1.0 if v[i] >= 0 else -1.0
    return out


# ----------------------------------------------------------------------------------------------- mating direction
_AXES6 = [np.array(v, float) for v in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))]
MOUTH_DEPTH_MM = 1.5  # a ray that travels this far past the connector's outer face entered a cavity (a mouth)
MOUTH_MIN_FRACTION = 0.15  # share of rays that must enter for the side to count as the mouth


def cavity_fraction(mesh: trimesh.Trimesh, travel: np.ndarray, n: int = 21) -> float:
    """Share of a grid of parallel rays, fired along ``travel`` at the connector's facing side, that go more than
    MOUTH_DEPTH_MM past its outer face: high on the side its mouth/slot/socket opens to, ~0 on solid sides."""
    t = np.asarray(travel, float)
    t = t / (np.linalg.norm(t) or 1)
    a = np.cross(t, [0.0, 0, 1])
    a = a if np.linalg.norm(a) > 0.1 else np.cross(t, [1.0, 0, 0])
    a /= np.linalg.norm(a)
    b = np.cross(t, a)
    v = mesh.vertices - mesh.centroid
    ea, eb, et = v @ a, v @ b, v @ t
    start = mesh.centroid + t * (et.min() - 3.0)
    grid = [start + a * s + b * u for s in np.linspace(ea.min() * 0.9, ea.max() * 0.9, n)
            for u in np.linspace(eb.min() * 0.9, eb.max() * 0.9, n)]
    pts = np.array(grid)
    loc, ri, _ = mesh.ray.intersects_location(pts, np.tile(t, (len(pts), 1)), multiple_hits=False)
    if len(ri) == 0:
        return 0.0
    depth = np.linalg.norm(loc - pts[ri], axis=1) - 3.0
    return float(np.mean(depth > MOUTH_DEPTH_MM))


def mouth_direction(mesh: trimesh.Trimesh, into_board: np.ndarray | None = None) -> tuple[np.ndarray | None, dict]:
    """The world direction a connector's mouth faces (outward, where a plug/card/cable comes from), from its 3D
    model, or None when no side shows a cavity (a simplified or wrong model).

    ``into_board`` is the direction from the part into its own board. A receptacle never opens into its board, so
    that side is never the mouth. RK3588 i1 (10 Nov): the LCSC models of the HDMI, RJ45 and both USB-A parts have
    no bottom face, rays entered them from below, and all four read as "mouth faces into the PCB"."""
    scores = {tuple(int(x) for x in ax): cavity_fraction(mesh, ax) for ax in _AXES6}
    allowed = scores
    if into_board is not None:
        ib = np.asarray(into_board, float)
        # the mouth faces -ax (rays travelling +ax entered it): drop the axis whose mouth would face into the board
        allowed = {k: v for k, v in scores.items() if float(-np.array(k, float) @ ib) < 0.9} or scores
    best = max(allowed, key=allowed.get)
    if scores[best] < MOUTH_MIN_FRACTION:
        return None, scores
    return -np.array(best, float), scores  # rays travelling +X entered it: the mouth faces -X


def hole_world(spec: Spec, board, hole) -> tuple[np.ndarray, np.ndarray]:
    """A mounting hole's centre on the board's top face and the board normal, in the world frame."""
    tf = np.eye(4) if board is spec.board else board_transform(board)
    t = float(spec.fab.thickness_mm or 1.6)
    p = tf @ np.array([hole.x_mm, -hole.y_mm, t, 1.0])
    n = tf[:3, :3] @ np.array([0.0, 0, 1])
    return p[:3], n / np.linalg.norm(n)


def board_components_mesh(workspace: Path, spec: Spec, part: str, build: Path) -> trimesh.Trimesh | None:
    """Every component on one board (no board body), in the world frame; cached on the PCB hash."""
    bid = "main" if part == "pcba" else part.split(":", 1)[1]
    projects = kicad.find_projects(workspace, spec.product.slug, [b.id for b in spec.sub_boards])
    if bid not in projects:
        return None
    pcb = projects[bid].pcb
    out = build / f"comps-{bid}-{_file_digest(pcb)}.stl"
    if not out.exists():
        for old in build.glob(f"comps-{bid}-*.stl"):
            old.unlink(missing_ok=True)
        try:
            kicad.run_cli("pcb", "export", "stl", "-f", "-o", str(out), *kicad.ORIGIN_3D, "--no-board-body", "--subst-models", str(pcb))
        except kicad.KiCadError:
            return None
    if not out.exists() or out.stat().st_size < 200:
        return None
    mesh = _as_mesh(trimesh.load(out, force="mesh"))
    if bid != "main":
        mesh.apply_transform(board_transform(next(b for b in spec.sub_boards if b.id == bid)))
    return mesh


def mouth_confident(scores: dict) -> bool:
    """A probe reading is trusted only when one side clearly stands out (thin FFC bodies often do not)."""
    v = sorted(scores.values(), reverse=True)
    return bool(v) and v[0] >= 0.5 and (len(v) < 2 or v[0] - v[1] >= 0.25)


# ----------------------------------------------------------------------------------------------- wrist band
WRIST_GAP_MM = 0.5  # sensor window to skin
BAND_STANDOFF_MM = 8.0  # a closed band comes within this of the wrist all the way round


def band_wrist(spec: Spec, parts: dict[str, ScenePart]) -> tuple[np.ndarray, np.ndarray, float, np.ndarray] | None:
    """(centre, axis, radius, sensor normal) of a wrist model for ``spec.band``: a cylinder of the band's modelled
    circumference under the sensor window, along the band's width (its direction of least spread)."""
    b = spec.band
    band = parts.get(b.band_part) if b else None
    if band is None:
        return None
    v = band.mesh.vertices - band.mesh.vertices.mean(axis=0)
    axis = np.linalg.svd(v, full_matrices=False)[2][2]  # least spread: across the band's width
    axis /= np.linalg.norm(axis)
    r = b.wrist_mm / (2 * math.pi)
    feat = next((f for f in spec.fidelity.must_match if f.id == b.sensor_feature), None)
    if feat is not None and feat.view in VIEW_AXES:
        origin, inward = feature_ray(spec, feat, 0.0)
        n = -np.asarray(inward, float)  # the window looks out of the product: towards the wrist
        point = np.asarray(origin, float)
    else:  # no sensor to anchor on: centre the wrist in the band's loop
        centre = band.mesh.vertices.mean(axis=0)
        n = np.cross(axis, [1.0, 0, 0] if abs(axis[0]) < 0.9 else [0.0, 1, 0])
        return centre, axis, r, n / np.linalg.norm(n)
    n = n - (n @ axis) * axis
    n /= np.linalg.norm(n) or 1
    centre = point + n * (r + WRIST_GAP_MM)
    return centre, axis, r, n


def check_band(spec: Spec, parts: dict[str, ScenePart], metrics: dict | None = None) -> list[tuple[str, str]]:
    """[(problem, where)] for ``spec.band`` on the scene meshes: one closed loop; round a wrist of the modelled size
    it neither cuts in (> 0.8 mm) nor stands off (> BAND_STANDOFF_MM in any of 36 directions); the sensor window
    faces into the loop."""
    metrics = {} if metrics is None else metrics
    b = spec.band
    band = parts.get(b.band_part) if b else None
    if band is None:
        return [(f"band part {b.band_part if b else '?'} has no mesh", "band")]
    out = []
    body = max(band.mesh.split(only_watertight=False), key=lambda mm: len(mm.faces))
    genus = (2 - body.euler_number) / 2 if body.is_watertight else None
    metrics["band_genus"] = genus
    if genus is None or genus < 1:
        out.append((f"the band {b.band_part} is not one closed loop (genus {genus}); model it closed round a "
                    f"{b.wrist_mm:.0f} mm wrist, its free end hooked onto the frame", b.band_part))
    fit = band_wrist(spec, parts)
    if fit is None:
        return out
    centre, axis, r, n_s = fit
    width = float(np.ptp((body.vertices - centre) @ axis))
    wrist = trimesh.creation.cylinder(radius=r, height=max(width, 10.0) * 1.2, sections=96)
    wrist.apply_transform(trimesh.geometry.align_vectors([0, 0, 1], axis))
    wrist.apply_translation(centre)
    worn = [p for p in [b.band_part, b.holder, *b.module_parts] if p and p in parts and parts[p].mesh is not None]
    mgr = trimesh.collision.CollisionManager()
    mgr.add_object("wrist", wrist)
    for pid in worn:
        hit, data = mgr.in_collision_single(parts[pid].mesh, return_data=True)
        depth = max((float(c.depth) for c in data), default=0.0) if hit else 0.0
        if depth > 0.8:
            out.append((f"{pid} cuts {depth:.1f} mm into a {b.wrist_mm:.0f} mm wrist", pid))
    meshes = trimesh.util.concatenate([parts[p].mesh for p in worn])
    w = np.cross(axis, n_s)
    gaps = []
    for a in np.linspace(0, 2 * np.pi, 36, endpoint=False):
        d = math.cos(a) * n_s + math.sin(a) * w
        loc, _, _ = meshes.ray.intersects_location([centre], [d], multiple_hits=False)
        gaps.append(float(np.linalg.norm(loc[0] - centre)) - r if len(loc) else float("inf"))
    worst = max(gaps)
    metrics["band_standoff_mm"] = None if worst == float("inf") else round(worst, 1)
    if worst > BAND_STANDOFF_MM:
        miss = sum(1 for g in gaps if g > BAND_STANDOFF_MM)
        out.append((f"round a {b.wrist_mm:.0f} mm wrist the band leaves {miss} of 36 directions open or more than "
                    f"{BAND_STANDOFF_MM:.0f} mm off the skin; it must wrap all the way round and close", b.band_part))
    if b.sensor_feature:
        skin = centre - n_s * (r + WRIST_GAP_MM)
        if float(n_s @ (body.centroid - skin)) < 0:
            out.append((f"the sensor window {b.sensor_feature} faces away from the wrist (out of the band's loop)",
                        b.sensor_feature))
    return out


# ----------------------------------------------------------------------------------------------- retention
SNAP_MIN_MM, SNAP_MAX_MM = 0.05, 0.6  # a barb must catch, yet flex past when pushed in
PRESS_MIN_MM, PRESS_MAX_MM = 0.02, 0.10
BOND_LEDGE_MM = 1.0  # adhesive needs this much ledge all round
CONTACT_MM = 0.25


def _depth_out(mesh: trimesh.Trimesh, d: np.ndarray, others: list[tuple[str, trimesh.Trimesh]], reach: float,
               step: float = 0.2) -> dict[str, float]:
    """Deepest contact with each of ``others`` while ``mesh`` is pulled back out along -d up to ``reach`` mm."""
    if not others:
        return {}
    mgr = trimesh.collision.CollisionManager()
    for name, m in others:
        mgr.add_object(name, m)
    worst: dict[str, float] = {}
    s = step
    while s <= reach + 1e-9:
        tf = np.eye(4)
        tf[:3, 3] = -d * s
        hit, data = mgr.in_collision_single(mesh, transform=tf, return_data=True)
        if hit:
            for c in data:
                nm = next(iter(c.names - {"__external"}), "")
                worst[nm] = max(worst.get(nm, 0.0), float(c.depth))
        s += step
    return worst


def check_retention(spec: Spec, parts: dict[str, ScenePart], metrics: dict | None = None) -> list[tuple[str, str]]:
    """[(problem, part)] for what holds each assembled part in place (owner: a button slid into a hole after the
    case closed was held by nothing). Checked on the meshes, per the step's `held_by`."""
    metrics = {} if metrics is None else metrics
    out: list[tuple[str, str]] = []
    order = [s for s in spec.assembly if s.part in parts]
    purchased = {p.id for p in spec.purchased}
    for i, step in enumerate(order):
        part = parts[step.part]
        how = step.held_by
        d = np.asarray(step.direction, float)
        d = d / (np.linalg.norm(d) or 1)
        earlier = [(s.part, parts[s.part].mesh) for s in order[:i]]
        later = [(s.part, parts[s.part].mesh) for s in order[i + 1:]]
        reach = max(min(step.travel_mm, 15.0), 3.0)
        if how is None:
            out.append((f"{step.part}: say what holds it in place (`held_by`: captured, snap, clip, screw, adhesive, "
                        "press_fit, solder...)", step.part))
            continue
        metrics[step.part] = {"held_by": how}
        if how == "base":
            if i:
                out.append((f"{step.part}: only the first part can be the base; what holds this one?", step.part))
            continue
        if how in ("solder", "strap_lock"):
            continue
        if how in ("clip", "screw", "adhesive"):
            bought = [h for h in step.held_with if h in purchased]
            if how != "adhesive" and not bought:
                out.append((f"{step.part}: held by a {how}, but no bought {how} is listed in held_with (add it to "
                            "`purchased` with its part number/URL, and an assembly step)", step.part))
                continue
        if how == "captured" or how in ("clip", "screw"):
            blockers = later if how == "captured" else [(n, m) for n, m in later if n in step.held_with]
            hit = _depth_out(part.mesh, d, blockers, reach)
            metrics[step.part]["blocked_by"] = sorted(hit)
            if not hit:
                what = "a part installed after it" if how == "captured" else f"its {how} ({', '.join(step.held_with)})"
                out.append((f"{step.part}: nothing stops it coming back out along {np.round(-d, 2).tolist()}; "
                            f"declared {how}, but {what} does not block its way out", step.part))
        elif how == "snap":
            targets = [(n, m) for n, m in earlier if n in step.held_with] or earlier
            hit = _depth_out(part.mesh, d, targets, 3.0, step=0.1)
            depth = max(hit.values(), default=0.0)
            metrics[step.part]["snap_engagement_mm"] = round(depth, 2)
            if depth < SNAP_MIN_MM:
                out.append((f"{step.part}: declared snap, but no barb catches when it is pulled back out: it falls "
                            f"out (add a barb/lip that overlaps the wall behind the hole by {SNAP_MIN_MM}-"
                            f"{SNAP_MAX_MM} mm on flexible fingers)", step.part))
            elif depth > SNAP_MAX_MM:
                out.append((f"{step.part}: its snap barb overlaps {depth:.2f} mm: too much to push in (max "
                            f"{SNAP_MAX_MM} mm)", step.part))
        elif how == "press_fit":
            targets = [(n, m) for n, m in earlier if n in step.held_with]
            mgr = trimesh.collision.CollisionManager()
            for n, m in targets:
                mgr.add_object(n, m)
            hit, data = mgr.in_collision_single(part.mesh, return_data=True) if targets else (False, [])
            depth = max((float(c.depth) for c in data), default=0.0) if hit else 0.0
            metrics[step.part]["interference_mm"] = round(depth, 3)
            if not (PRESS_MIN_MM <= depth <= PRESS_MAX_MM):
                out.append((f"{step.part}: press fit needs {PRESS_MIN_MM}-{PRESS_MAX_MM} mm interference with "
                            f"{', '.join(step.held_with) or '?'} when seated; it has {depth:.3f} mm", step.part))
        elif how == "adhesive":
            # bonded to what held_with names (a display glued to the cover glass that comes later), else to any
            # neighbour; a purchased PSA in held_with is the tape itself, not a surface
            named = [(n, mm) for n, mm in earlier + later if n in step.held_with]
            pool = named or earlier + later
            seat = trimesh.util.concatenate([mm for _, mm in pool]) if pool else None
            if seat is None:
                out.append((f"{step.part}: adhesive, but there is nothing to bond to", step.part))
                continue
            pts, _ = trimesh.sample.sample_surface(part.mesh, 3000, seed=1)
            _, dist, _ = trimesh.proximity.closest_point(seat, pts)
            area = float(part.mesh.area) * float(np.mean(dist < CONTACT_MM))
            e = sorted(part.mesh.extents)[-2:]
            need = 2 * (e[0] + e[1]) * BOND_LEDGE_MM
            metrics[step.part]["bond_area_mm2"] = round(area, 1)
            if area < need:
                out.append((f"{step.part}: bonded with adhesive, but only {area:.0f} mm2 of it touches what it is "
                            f"glued to (needs a {BOND_LEDGE_MM:.0f} mm ledge all round, about {need:.0f} mm2)",
                            step.part))
    return out


# ----------------------------------------------------------------------------------------------- key dimensions
EDGE_INSET_MM = 1.5


def measure_key_dims(spec: Spec, parts: dict[str, ScenePart]) -> dict[str, float]:
    """Proportions of the assembled product (straps and other off-body parts left out), in the product's view:
    overall width/height/depth, front bezel (case showing round the front window), and the body's thickness just
    inside its outline (edge) and at its centre."""
    front = np.asarray(spec.view.front, float)
    up = np.asarray(spec.view.up, float)
    right = np.cross(up, front)
    body = [p for p in parts.values() if p.role not in ("strap",) and p.kind != "pcba" and p.mesh is not None
            and getattr(p, "proxy", False) is False]
    if not body:
        return {}
    mesh = trimesh.util.concatenate([p.mesh for p in body])
    v = mesh.vertices
    out = {"overall_width": float(np.ptp(v @ right)), "overall_height": float(np.ptp(v @ up)),
           "overall_depth": float(np.ptp(v @ front))}
    windows = [p for p in body if p.role == "window" and float(np.ptp(p.mesh.vertices @ front)) < 4.0]
    if windows:
        w = max(windows, key=lambda p: float(np.ptp(p.mesh.vertices @ right) * np.ptp(p.mesh.vertices @ up)))
        wv = w.mesh.vertices
        out["bezel"] = float(min(np.ptp(v @ right) - np.ptp(wv @ right), np.ptp(v @ up) - np.ptp(wv @ up)) / 2)
    cu, cv = float((v @ right).mean()), float((v @ up).mean())
    hu, hv = float(np.ptp(v @ right)) / 2, float(np.ptp(v @ up)) / 2
    top = float((v @ front).max()) + 5

    def depth_at(u: float, w_: float) -> float | None:
        o = right * u + up * w_ + front * top
        loc, _, _ = mesh.ray.intersects_location([o], [-front], multiple_hits=True)
        if len(loc) < 2:
            return None
        z = loc @ front
        return float(z.max() - z.min())

    edges = [depth_at(cu + s * (hu - EDGE_INSET_MM), cv) for s in (-1, 1)]
    edges += [depth_at(cu, cv + s * (hv - EDGE_INSET_MM)) for s in (-1, 1)]
    edges = [e for e in edges if e is not None]
    if edges:
        out["edge_thickness"] = float(np.median(edges))
    centre = depth_at(cu, cv)
    if centre is not None:
        out["center_thickness"] = centre
    # Plan-view corner radius of the largest shell at its mid-depth (one piece, so an open laptop lid does not count):
    # a ray from each bounding-box corner along the 45 deg diagonal meets a rounded corner of radius r after
    # r(sqrt2 - 1). Tablet i1 was specified with 14 mm corners and built at 5.2 mm.
    shells = [p.mesh for p in body if p.role == "shell"]
    radii = []
    if shells:
        sh = max(shells, key=lambda m: float(np.ptp(m.vertices @ right) * np.ptp(m.vertices @ up)))
        sv_ = sh.vertices
        # Several depths, smallest per corner: laptop i12's deck is cut away at its back corners near the top (hinge).
        depths = np.linspace(float((sv_ @ front).min()), float((sv_ @ front).max()), 7)[1:-1]
        for su in (-1, 1):
            for sv in (-1, 1):
                bu = float((sv_ @ right).max() if su > 0 else (sv_ @ right).min())
                bv = float((sv_ @ up).max() if sv > 0 else (sv_ @ up).min())
                d = -(right * su + up * sv) / math.sqrt(2)
                hits = []
                for z in depths:
                    corner = right * bu + up * bv + front * z
                    loc, _, _ = sh.ray.intersects_location([corner - d * 5.0], [d])
                    if len(loc):
                        hits.append(float(np.min(np.linalg.norm(loc - corner, axis=1))) / (math.sqrt(2) - 1))
                if hits:
                    radii.append(min(hits))
    if radii:
        out["corner_radius"] = float(np.median(radii))
    return out


def opening_extent(parts: dict[str, ScenePart], spec: Spec, feature, step: float = 0.25) -> dict | None:
    """The open run through the shell along the feature's two face axes, walked out from its centre until a ray hits
    shell material: {size: [u, v], offset: [u, v]} in mm, or None if not testable (no centre, or the centre is
    covered: `opening_blocked` reports that). Tablet i1's 10 x 10 mm rear camera window was cut as a 39.5 x 9 mm slot."""
    if (getattr(feature, "pose", "closed") == "open" or feature.center_mm is None or not feature.size_mm
            or feature.view not in ("front", "rear")):
        return None
    shells = [p.mesh for p in parts.values() if p.kind == "enclosure" and p.role in ("shell", "door", "strap", "other")]
    if not shells:
        return None
    far = 5.0
    origin, direction = feature_ray(spec, feature, far)
    origin = np.asarray(origin, float)
    dvec = np.asarray(direction, float)
    ua, va = (np.asarray(a, float) for a in VIEW_AXES[feature.view])
    mesh = trimesh.util.concatenate(shells)
    depth_limit = far + (2.5 if feature.kind in ("button", "switch", "port", "display", "sensor", "led") else 1.0)
    sizes = (list(feature.size_mm) + [0, 0])[:2]
    runs = []
    for axis, size in ((ua, sizes[0]), (va, sizes[1])):
        reach = size / 2 + 20.0
        ts = np.arange(0.0, reach, step)
        pair = []
        for sgn in (1, -1):
            origins = np.array([origin + axis * sgn * t for t in ts])
            locs, idx, _ = mesh.ray.intersects_location(origins, np.tile(dvec, (len(origins), 1)), multiple_hits=False)
            blocked = np.zeros(len(origins), bool)
            for p_, i in zip(locs, idx, strict=True):
                if float(np.linalg.norm(p_ - origins[i])) < depth_limit:
                    blocked[i] = True
            if blocked[0]:
                return None
            first = int(np.argmax(blocked)) if blocked.any() else len(ts)
            pair.append(float(ts[first - 1] if first > 0 else 0.0) + step / 2)
        runs.append(pair)
    return {"size": [round(a + b, 2) for a, b in runs], "offset": [round((a - b) / 2, 2) for a, b in runs]}


PLUG_PATH_MM = 12.0  # a plug entering the mouth must clear the case along this far


def plug_path(conn: trimesh.Trimesh, mouth: np.ndarray, case: list[trimesh.Trimesh], inset: float = 0.15,
              n: tuple[int, int] = (9, 4)) -> dict:
    """Fire a grid of rays from a connector's mouth face outward along its mouth direction; any that hit the case
    within PLUG_PATH_MM are where the plug would hit the wall. Returns {blocked, total, offset}: offset is the
    mean position of the blocked rays from the mouth centre (which side the opening needs to move away from).
    Laptop i11: the headphone jack's opening was cut for a model 7.9 mm off its footprint."""
    d = np.asarray(mouth, float)
    d /= np.linalg.norm(d)
    a = np.cross(d, [0.0, 0, 1])
    a = a if np.linalg.norm(a) > 0.1 else np.cross(d, [1.0, 0, 0])
    a /= np.linalg.norm(a)
    b = np.cross(d, a)
    v = conn.vertices
    e = v @ d
    face = v[e > e.max() - 1.0]
    ua, ub = face @ a, face @ b
    if np.ptp(ua) < 2 * inset or np.ptp(ub) < 2 * inset or not case:
        return {"blocked": 0, "total": 0, "offset": [0.0, 0.0, 0.0]}
    ga = np.linspace(ua.min() + inset, ua.max() - inset, n[0])
    gb = np.linspace(ub.min() + inset, ub.max() - inset, n[1])
    start = e.max() - 0.2
    origins = np.array([a * x + b * y + d * start for x in ga for y in gb])
    mesh = trimesh.util.concatenate(case)
    locs, idx, _ = mesh.ray.intersects_location(origins, np.tile(d, (len(origins), 1)), multiple_hits=False)
    hit = np.zeros(len(origins), bool)
    for p_, i in zip(locs, idx, strict=True):
        if float((p_ - origins[i]) @ d) < PLUG_PATH_MM:
            hit[i] = True
    centre = origins.mean(axis=0)
    off = (origins[hit].mean(axis=0) - centre) if hit.any() else np.zeros(3)
    return {"blocked": int(hit.sum()), "total": len(origins), "offset": [round(float(x), 2) for x in off]}


BATTERY_RE = r"batter|li-?po|li-?ion|\bcell\b"


def battery_fill(spec: Spec, parts: dict[str, ScenePart]) -> dict | None:
    """How much of the free space at the battery's height the battery fills, seen along its thinnest axis.
    Cavity = the case shells spanning that band (2 mm walls off); occupied = every other part in the band (projected
    boxes). Returns {fill, cavity_mm2, battery_mm2, free_mm2, largest_free_mm: [w, h]} or None without a battery.
    Laptop i11 filled 41% (a free 106 x 52 mm area beside the pack); a reference laptop's battery fills most of it."""
    import re

    from shapely.geometry import Point, box
    from shapely.ops import unary_union
    from shapely.prepared import prep

    bats = [pp.id for pp in spec.purchased if re.search(BATTERY_RE, f"{pp.id} {pp.description}", re.I) and pp.id in parts]
    if not bats:
        return None
    bb = np.array([parts[b].mesh.bounds for b in bats])
    n = int(np.argmin(np.ptp(np.r_[bb[:, 0], bb[:, 1]], axis=0)))
    lo, hi = bb[:, 0, n].min(), bb[:, 1, n].max()
    ax = [i for i in range(3) if i != n]

    def rect(m, shrink=0.0):
        a, b = m.bounds
        return box(a[ax[0]] + shrink, a[ax[1]] + shrink, b[ax[0]] - shrink, b[ax[1]] - shrink)

    def inband(m):
        return m.bounds[1][n] > lo + 0.3 and m.bounds[0][n] < hi - 0.3

    shells = [p for p in parts.values() if p.kind == "enclosure" and p.role == "shell" and inband(p.mesh)]
    cav = unary_union([rect(p.mesh, 2.0) for p in shells])
    occ = [rect(m) for pid, p in parts.items() if pid not in bats and not (p.kind == "enclosure" and p.role == "shell")
           for m in (p.bodies or [p.mesh]) if inband(m)]
    batt = unary_union([rect(parts[b].mesh) for b in bats])
    used = unary_union(occ).intersection(cav) if occ else cav.difference(cav)
    free = cav.difference(used).difference(batt)
    fill = batt.area / max(batt.area + free.area, 1e-9)
    # largest free rectangle on a 2 mm grid (where more cells would go)
    xs = np.arange(cav.bounds[0], cav.bounds[2], 2.0)
    ys = np.arange(cav.bounds[1], cav.bounds[3], 2.0)
    pf = prep(free.buffer(-0.5)) if not free.is_empty else None
    best = (0, 0, 0)
    if pf is not None and len(xs) and len(ys):
        h = np.zeros(len(xs), int)
        for y in ys:
            row = np.array([pf.contains(Point(x + 1, y + 1)) for x in xs])
            h = np.where(row, h + 1, 0)
            st: list[int] = []
            for i in range(len(xs) + 1):
                cur = h[i] if i < len(xs) else 0
                while st and h[st[-1]] > cur:
                    top = st.pop()
                    w = i - (st[-1] + 1 if st else 0)
                    if h[top] * w > best[0]:
                        best = (h[top] * w, w, h[top])
                st.append(i)
    return {"fill": round(fill, 2), "cavity_mm2": round(cav.area), "battery_mm2": round(batt.area),
            "free_mm2": round(free.area), "largest_free_mm": [int(best[1]) * 2, int(best[2]) * 2], "band_mm": [round(lo, 1), round(hi, 1)]}


def differs_from_reference(model: Path, reference: Path | None, tol_mm: float = 0.3) -> str | None:
    """None if ``model`` is the reference mesh (any of the 24 axis-aligned rotations, any offset, decimated or
    not); else what differs. Extents first (cheap), then the 95th-percentile distance of the model's surface to the
    reference's."""
    import itertools

    if reference is None or not reference.exists():
        return "the reference model is not installed (run `rea-hw ref cm5 <project>`)"
    if not model.is_file():
        return f"{model} does not exist"
    m, ref = trimesh.load(model, force="mesh"), trimesh.load(reference, force="mesh")
    if np.max(np.abs(np.sort(m.extents) - np.sort(ref.extents))) > 0.15:
        return (f"{np.round(m.extents, 2).tolist()} mm, the real module is {np.round(ref.extents, 2).tolist()} mm")
    # Fixed seed and alignment on the mesh's own vertices: aligning on the samples' minimum shifted a decimated
    # copy of the real CM5 by tenths of a mm and failed it at random (laptop i12: 0.12 mm measured, 0.44 reported).
    pts, _ = trimesh.sample.sample_surface(m, 1500, seed=0)
    pq = trimesh.proximity.ProximityQuery(ref)
    best = math.inf
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            rot = np.zeros((3, 3))
            for i, (j, sg) in enumerate(zip(perm, signs, strict=True)):
                rot[i, j] = sg
            if np.linalg.det(rot) < 0:
                continue
            v = m.vertices @ rot.T
            ext = v.max(0) - v.min(0)
            if np.max(np.abs(ext - ref.extents)) > 0.3:
                continue
            q = pts @ rot.T - v.min(0) + ref.bounds[0]
            d = np.abs(pq.signed_distance(q[:600]))
            best = min(best, float(np.percentile(d, 95)))
    if best > tol_mm:
        return f"its surface is up to {best:.2f} mm (95th percentile) from the real module's"
    return None


SKIN_ROLES = ("shell", "door", "window")  # enclosure parts that form the product's outer skin
CONTAIN_DEPTH_MM = 0.05  # protrusion through the skin worth reporting
CONTAIN_AREA_MM2 = 0.5  # ... over at least this much of one slice
CONTAIN_SEAM_MM = 0.4  # skin slices this far above/below join across a parting-line gap
CONTAIN_CLOSE_MM = 10.0  # side-wall openings narrower than twice this (ports, keys) count as skin


def containment_exempt(spec) -> set[str]:
    """Parts meant to show through or stand out of the skin: keys, straps, windows, actuator parts, lenses, parts
    that are a feature or are marked `exposed: true`."""
    out = {ep.id for ep in spec.enclosure.parts if ep.role in ("button", "strap", "window")}
    for a in getattr(spec, "actuators", []) or []:
        out.add(a.case_part)
        if not a.target.part.startswith("pcba"):
            out.add(a.target.part)
    feats = {f.id for f in spec.fidelity.must_match}
    for pp in spec.purchased:
        if getattr(pp, "lens", None) is not None or getattr(pp, "exposed", False) or pp.id in feats \
                or getattr(pp, "feature", None):
            out.add(pp.id)
    return out


def _slice_xy(mesh: trimesh.Trimesh, zs: list[float]) -> list:
    """World-XY shapely polygons of the mesh at each height (empty where the plane misses it)."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    try:
        paths = mesh.section_multiplane(plane_origin=[0, 0, 0], plane_normal=[0, 0, 1], heights=list(zs))
    except Exception:  # noqa: BLE001 - a degenerate slice is no geometry
        paths = [None] * len(zs)
    out = []
    for p in paths:
        polys = list(p.polygons_full) if p is not None else []
        out.append(unary_union(polys) if polys else Polygon())
    return out


def containment(spec, parts: dict[str, ScenePart], exempt: set[str] | None = None,
                allowed: dict[str, list[trimesh.Trimesh]] | None = None) -> list[dict]:
    """Internal parts (bought parts, PCBAs, case parts that are not skin) that cross the outer skin formed by the
    shells, doors and windows. Each internal part is sliced across its height; at each slice the skin outline is the
    filled outside of the skin sections (side openings narrower than 2 x CONTAIN_CLOSE_MM closed). Returns one
    record per offending part: {part, depth_mm, area_mm2, at_mm}. `allowed` maps a part to sub-meshes that may stand
    out (a board's connectors behind their ports). Pocket-companion i1: a 66 x 74 mm PSA sheet with no
    model (its dims box) stuck 2.7 mm out through the case's rounded corners; every collision gate let it pass because
    it may touch the shells."""
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union

    skin = [p.mesh for p in parts.values() if p.kind == "enclosure" and p.role in SKIN_ROLES and len(p.mesh.faces)]
    if not skin:
        return []
    skin_lo = min(m.bounds[0][2] for m in skin)
    skin_hi = max(m.bounds[1][2] for m in skin)
    exempt = containment_exempt(spec) if exempt is None else exempt
    cache: dict[float, object] = {}

    def outline(z: float):
        key = round(z, 3)
        if key not in cache:
            zs = [z - CONTAIN_SEAM_MM, z, z + CONTAIN_SEAM_MM]
            secs = [g for m in skin for g in _slice_xy(m, zs) if not g.is_empty]
            filled = []
            for g in secs:
                for poly in getattr(g, "geoms", [g]):
                    filled.append(Polygon(poly.exterior))
            u = unary_union(filled) if filled else Polygon()
            if not u.is_empty:
                # Dilate, fill the cavity, erode: bridges side-wall openings (a thin wall's gap does not survive a
                # plain closing) and keeps the convex, rounded outside exact.
                u = u.buffer(CONTAIN_CLOSE_MM, quad_segs=32)
                u = unary_union([Polygon(poly.exterior) for poly in getattr(u, "geoms", [u])])
                u = u.buffer(-CONTAIN_CLOSE_MM, quad_segs=32)
            cache[key] = u
        return cache[key]

    found = []
    for pid, p in parts.items():
        if pid in exempt or p.kind == "enclosure" and p.role in SKIN_ROLES or len(p.mesh.faces) == 0:
            continue
        if p.kind == "enclosure" and p.role in ("button", "strap"):
            continue
        lo, hi = float(p.mesh.bounds[0][2]), float(p.mesh.bounds[1][2])
        t = hi - lo
        e = min(0.05, t / 4)
        n = int(min(9, max(1 if t < 0.2 else 2, math.ceil(t / 2) + 1)))
        zs = [0.5 * (lo + hi)] if n == 1 else list(np.linspace(lo + e, hi - e, n))
        worst = None
        let = [_slice_xy(m, zs) for m in (allowed or {}).get(pid, [])]
        for i, (z, sec) in enumerate(zip(zs, _slice_xy(p.mesh, zs))):
            for k in let:
                if not k[i].is_empty:
                    sec = sec.difference(k[i].buffer(0.3))
            if sec.is_empty:
                continue
            out = outline(z)
            if out.is_empty:
                if skin_lo <= z <= skin_hi:
                    continue  # inside the skin's height but no section here (a seam gap): inconclusive
                outside, depth = sec, (skin_lo - z if z < skin_lo else z - skin_hi)
            else:
                outside = sec.difference(out)
                if outside.area < CONTAIN_AREA_MM2:
                    continue
                pts = [c for g in getattr(outside, "geoms", [outside]) if hasattr(g, "exterior")
                       for c in g.exterior.coords]
                depth = max((out.distance(Point(c)) for c in pts), default=0.0)
            if depth < CONTAIN_DEPTH_MM or outside.area < CONTAIN_AREA_MM2:
                continue
            if worst is None or depth > worst["depth_mm"]:
                biggest = max(getattr(outside, "geoms", [outside]), key=lambda g: g.area)
                c = biggest.representative_point()
                worst = {"part": pid, "depth_mm": round(float(depth), 2), "area_mm2": round(float(outside.area), 1),
                         "at_mm": [round(c.x, 1), round(c.y, 1), round(float(z), 1)]}
        if worst:
            found.append(worst)
    return found
