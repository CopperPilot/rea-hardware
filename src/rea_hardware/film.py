"""The cinema build film's direction, motion plan and checks (v121; owner review of the published films, 8 Nov).

Until v120:
- the explode stacked every part along the table normal, ranked by its place in the assembly list. That suits the
  laptop (top deck listed first); retro, tablet and watch list their rear shell first, so it flew up through the
  battery, the board and the front;
- the studio's table normal was ``spec.view.front``, which laid the desktop on its back (screen to the sky) and stood
  the keyboard and mouse on their edges;
- nothing looked at the film once it was rendered.

Now:
- every part backs out opposite its own assembly direction, far enough to clear the parts fitted before it (``plan``);
- the rest pose is a first guess (``frame``) that the film critic (a CopperPilot agent that looks at the frames)
  changes in ``rea/film.yaml`` when a human would not understand the product from it;
- the renderer logs every frame's part offsets and camera (``build/rea/film-log.json``), and ``check`` replays the log
  against the meshes: parts passing through each other, the camera inside a part, the product cut off by the frame,
  the product's face turned away in the opening and closing shots, and the z-fight probe measured at render time.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

FILM_YAML = Path("rea") / "film.yaml"
FILM_LOG = Path("build") / "rea" / "film-log.json"
FILM_CHECK = Path("build") / "rea" / "film-check.json"
FILM_REVIEW = Path("rea") / "film_review.json"
SYSTEM_FILM_LOG = Path("build") / "rea" / "system-film-log.json"

FLAT_RATIO = 0.35  # thickness / smaller plan size below which a product is a slab lying on one face
GAPS = (0.11, 0.08, 0.06, 0.045)  # explode gap as a fraction of the product's size, largest that keeps the stack short
MAX_SPREAD = 1.25  # the farthest layer travels at most this many product sizes
CROP_TOL = 0.03  # NDC overshoot that counts as cut off by the frame
CROP_MAX_S = 0.3  # seconds of cut-off frames in one shot before it fails
FACE_MIN_DOT = 0.2  # the product's face must turn at least this much toward the camera in the hero shots
ZFIGHT_MAX_PX = 500  # unstable pixels in the worst z-fight probe view. Tablet i2's striped glass: 1612. Below it:
# hairlines that alias as the camera moves (laptop i12's keycap gaps ~85, desktop i18's case seam ~270)


def _unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-12 else v


# --------------------------------------------------------------------------------------------------- direction
def load_direction(workspace: Path) -> dict:
    """``rea/film.yaml``: what the film critic changed. Keys (all optional):
    table_up [x,y,z]   world direction that points at the studio ceiling (the product rests on the opposite face)
    facing [x,y,z]     world direction toward the viewer for the opening shot
    hero_elevation     degrees above the table for the opening and closing shots
    explode_elevation  degrees above the table while the parts hover
    explode_scale      multiplies the gap between hovering parts
    explode_out        {part id: [x,y,z]} direction a part backs out along, instead of its assembly direction
    """
    import yaml

    f = Path(workspace) / FILM_YAML
    try:
        data = yaml.safe_load(f.read_text()) or {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def direction_digest(workspace: Path) -> str:
    f = Path(workspace) / FILM_YAML
    return hashlib.sha256(f.read_bytes()).hexdigest() if f.exists() else ""


def _bounds(meshes) -> tuple[np.ndarray, np.ndarray]:
    lo = np.min([m.bounds[0] for m in meshes], axis=0)
    hi = np.max([m.bounds[1] for m in meshes], axis=0)
    return lo, hi


def is_slab(ext) -> tuple[bool, int]:
    ext = np.asarray(ext, float)
    k = int(np.argmin(ext))
    plan = sorted(float(v) for i, v in enumerate(ext) if i != k)
    return bool(plan) and float(ext[k]) < FLAT_RATIO * plan[0], k


def frame(spec, parts: dict, direction: dict | None = None) -> tuple[np.ndarray, np.ndarray, str]:
    """(table_up, facing, why): how the product rests in the studio. A first guess, not a rule: the film critic looks
    at the frames and overrides it in rea/film.yaml.
    - a slab (much thinner than wide: tablet, handheld, watch, keyboard) or a hinged base (laptop) lies on one face,
      its thin axis up, showing the face the user looks at (spec.view.front) or the side that is up in use
      (spec.view.up);
    - anything else stands as it is used: spec.view.up up, spec.view.front toward the viewer."""
    direction = direction or {}
    up_v, front_v = _unit(spec.view.up), _unit(spec.view.front)
    moving = {p for a in spec.articulations for p in a.parts}
    body = [p.mesh for k, p in parts.items() if getattr(p, "role", "") != "strap" and k not in moving]
    body = body or [p.mesh for p in parts.values()]
    lo, hi = _bounds(body)
    if direction.get("table_up") is not None:
        table_up, why = _unit(direction["table_up"]), "rea/film.yaml"
    else:
        slab, k = is_slab(hi - lo)
        if slab or spec.articulations:
            axis = np.eye(3)[k]
            if abs(axis @ front_v) > 0.7:
                table_up, why = axis * np.sign(axis @ front_v), "a slab lying on its back, face up"
            elif abs(axis @ up_v) > 0.7:
                table_up, why = axis * np.sign(axis @ up_v), "a slab lying flat, its top up"
            else:
                table_up, why = axis, "a slab lying flat"
        else:
            table_up, why = up_v, "standing as it is used (spec.view.up)"
    f = _unit(direction["facing"]) if direction.get("facing") is not None else front_v
    f = f - (f @ table_up) * table_up
    if np.linalg.norm(f) < 0.3:  # the face is up: the viewer stands at its bottom edge
        f = -up_v - (-up_v @ table_up) * table_up
    if np.linalg.norm(f) < 0.3:
        f = np.cross(table_up, [1.0, 0, 0]) if abs(table_up[0]) < 0.9 else np.cross(table_up, [0, 1.0, 0])
    return _unit(table_up), _unit(f), why


# ----------------------------------------------------------------------------------------------------- explode
@dataclass
class Layer:
    pids: list[str]
    out: np.ndarray  # unit vector the layer backs out along (closed pose, world frame)
    group: str = "base"  # base | lid (parts that move with an articulation)
    order: int = 0  # assembly index of its first part
    anchor: bool = False  # the part everything else is fitted into: it stays put
    dist: float = 0.0  # how far it backs out at full explode


@dataclass
class Plan:
    layers: list[Layer]
    lift: np.ndarray  # added to every part at full explode, so nothing sinks below the table
    gap: float
    table_up: np.ndarray
    covers: list[int] = field(default_factory=list)  # layers lifted away so the cables can be seen
    side: np.ndarray | None = None  # the side the product opens to (open_side): the cable beat looks in from it
    # rotation of each hinged part in the filmed pose: offsets are applied before it (VTK's Position before
    # UserMatrix), so a world-frame lift is turned back into the part's closed frame
    rot: dict[str, np.ndarray] = field(default_factory=dict)

    def moving(self) -> list[int]:
        return sorted((i for i, ly in enumerate(self.layers) if not ly.anchor), key=lambda i: self.layers[i].order)


def _corners(mesh) -> np.ndarray:
    lo, hi = mesh.bounds
    return np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])], float)


def _basis(out: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    a = np.array([1.0, 0, 0]) if abs(out[0]) < 0.9 else np.array([0, 1.0, 0])
    u = _unit(np.cross(out, a))
    return u, np.cross(out, u)


def _from_inside(layer: np.ndarray, anchor_meshes: list, out: np.ndarray) -> bool:
    """Backing out along ``out`` would run the layer into a wall of the anchor: it was fitted from inside into the
    opposite wall (tablet i2's side buttons). A ray from the layer's middle along ``out`` decides; one that leaves
    through the anchor's open side (desktop i18's rear board, out of the case's open front) is not held (v123: the
    v121 rule, by position alone, left that board deep in the case behind the display, film critic P1)."""
    origin = np.asarray(layer, float).mean(axis=0)
    for m in anchor_meshes:
        try:
            locs, _, _ = m.ray.intersects_location([origin], [np.asarray(out, float)])
        except Exception:  # noqa: BLE001 - no ray engine: treat the way out as open
            return False
        if len(locs) and np.any((np.asarray(locs) - origin) @ out > 1e-3):
            return True
    return False


def plan(spec, parts: dict, table_up, direction: dict | None = None, stem=None) -> Plan:
    """Each part backs out opposite the direction it went in (``spec.assembly[].direction``), far enough to clear
    every part fitted before it that it would otherwise pass through (overlapping footprints across its path).
    Parts are layered: consecutive steps of one kind backing out the same way move together (battery cells,
    speakers, button caps). The anchor (the first part of the product, and of a hinged lid) stays put. Because a
    layer clears every earlier layer at full explode and is clear of it (or seated) at rest, and both move linearly
    with the same fraction, no two layers cross on the way."""
    direction = direction or {}
    table_up = _unit(table_up)
    override = {k: _unit(v) for k, v in (direction.get("explode_out") or {}).items()}
    stem = stem or (lambda pid, kind: pid)
    moving = {p for a in spec.articulations for p in a.parts}
    steps = [s for s in spec.assembly if s.part in parts]
    layers: list[Layer] = []
    for group in ("base", "lid"):
        gsteps = [s for s in steps if (s.part in moving) == (group == "lid")]
        if not gsteps:
            continue
        first = gsteps[0]
        layers.append(Layer([first.part], np.zeros(3), group, steps.index(first), anchor=True))
        prev_key = None
        for s in gsteps[1:]:
            d = np.asarray(s.direction, float)
            out = override.get(s.part, -_unit(d) if np.linalg.norm(d) > 1e-9 else table_up)
            key = (tuple(np.round(out, 3)), stem(s.part, getattr(parts[s.part], "kind", "")))
            if key == prev_key:
                layers[-1].pids.append(s.part)
            else:
                layers.append(Layer([s.part], out, group, steps.index(s)))
            prev_key = key
    placed = {p for ly in layers for p in ly.pids}
    rest = [p for p in parts if p not in placed]
    if rest:
        base_anchor = next((ly for ly in layers if ly.anchor and ly.group == "base"), None)
        if base_anchor is None:
            layers.insert(0, Layer(rest, np.zeros(3), "base", -1, anchor=True))
        else:
            base_anchor.pids += [p for p in rest if p not in moving]
            lid_anchor = next((ly for ly in layers if ly.anchor and ly.group == "lid"), None)
            if lid_anchor is not None:
                lid_anchor.pids += [p for p in rest if p in moving]
    corners = [np.vstack([_corners(parts[p].mesh) for p in ly.pids]) for ly in layers]
    lo, hi = _bounds([p.mesh for p in parts.values()])
    size = float(np.max(hi - lo))
    scale = float(direction.get("explode_scale", 1.0) or 1.0)

    def solve(gap: float) -> list[float]:
        dist = [0.0] * len(layers)
        for i, ly in enumerate(layers):
            if ly.anchor:
                continue
            u, v = _basis(ly.out)
            c = corners[i]
            a_lo, a_hi = float(np.min(c @ ly.out)), float(np.max(c @ ly.out))
            fu, fv = (float(np.min(c @ u)), float(np.max(c @ u))), (float(np.min(c @ v)), float(np.max(c @ v)))
            need = 0.0
            for j in range(i):
                pj = layers[j]
                if pj.group != ly.group:
                    continue
                if pj.anchor and _from_inside(c, [parts[q].mesh for q in pj.pids], ly.out):
                    # fitted from inside the anchor into its wall (tablet i2's side buttons, desktop i18's rear
                    # board): it comes off its hole into the empty case, not out through the far wall
                    need = max(need, 0.5 * gap)
                    continue
                cj = corners[j] + pj.out * dist[j]
                gu = (float(np.min(cj @ u)), float(np.max(cj @ u)))
                gv = (float(np.min(cj @ v)), float(np.max(cj @ v)))
                overlap = min(fu[1], gu[1]) - max(fu[0], gu[0]) > 0.5 and min(fv[1], gv[1]) - max(fv[0], gv[0]) > 0.5
                if not overlap:
                    continue
                if float(np.min(corners[j] @ ly.out)) >= a_hi - 1e-6 and not pj.anchor:
                    continue  # seated wholly beyond this layer (fitted from the far side): never in its way out
                need = max(need, float(np.max(cj @ ly.out)) + gap - a_lo)
            dist[i] = max(need, 0.0)
        return dist

    gap = GAPS[-1] * size * scale
    dist = solve(gap)
    for g in GAPS:
        trial = solve(g * size * scale)
        if max(trial, default=0.0) <= MAX_SPREAD * size * scale:
            gap, dist = g * size * scale, trial
            break
    for ly, d in zip(layers, dist, strict=True):
        ly.dist = d
    # keep the stack above the table: lift the whole product by however far a base part would sink below it
    seated_min = min(float(np.min(c @ table_up)) for c, ly in zip(corners, layers, strict=True) if ly.group == "base")
    exploded_min = min(float(np.min((c + ly.out * ly.dist) @ table_up))
                       for c, ly in zip(corners, layers, strict=True) if ly.group == "base")
    lift = table_up * max(0.0, seated_min - exploded_min)
    p = Plan(layers, lift, gap, table_up)
    p.covers = _covers(p, parts, corners)
    return p


def open_side(p: Plan) -> np.ndarray:
    """The side the product opens to: the direction most base layers back out along, never down into the table
    (a laptop's deck opens up; a desktop standing on its feet opens out of its front)."""
    votes: dict[tuple, int] = {}
    for ly in p.layers:
        if ly.group == "base" and not ly.anchor and float(ly.out @ p.table_up) >= -0.1:
            k = tuple(np.round(ly.out, 3))
            votes[k] = votes.get(k, 0) + len(ly.pids)
    return _unit(max(votes, key=votes.get)) if votes else p.table_up


def _covers(p: Plan, parts: dict, corners: list[np.ndarray]) -> list[int]:
    """Layers lifted away for the cable beat: base layers wholly beyond the boards' middle on the side the product
    opens to (the deck over a laptop's boards, the front of a handheld lying face-up, the display and bezel of a
    desktop standing up; never a back shell the boards sit in) that back out that way, so the cables between the
    boards and the parts can be seen."""
    side = open_side(p)
    p.side = side
    boards = [i for i, ly in enumerate(p.layers) if ly.group == "base"
              and any(getattr(parts[q], "kind", "") == "pcba" for q in ly.pids)]
    if not boards:
        return []
    level = float(np.mean([np.mean(corners[i] @ side) for i in boards]))
    # the boards went into the anchor from the far side (a laptop's deck lies upside down while its boards go in
    # from below): the anchor itself is over them
    anchor_over = float(np.mean([p.layers[i].out @ side for i in boards])) < -0.5
    out = []
    for i, ly in enumerate(p.layers):
        if ly.group != "base" or i in boards:
            continue
        if ly.anchor:
            if anchor_over:
                out.append(i)
            continue
        # watch i13's battery backs out downward: held out while the board settled, they passed through each other
        if float(np.min(corners[i] @ side)) > level - 1e-6 and (ly.anchor or float(ly.out @ side) > 0.5):
            out.append(i)
    # A part fitted later over a held one, the same way, is held too: desktop i18's mouse button (its flange caught
    # under the top shell) was held while the shell settled, then came back down through it (film critic P0, v128).
    for i in sorted(out, key=lambda k: p.layers[k].order):
        ci = corners[i]
        for j, ly in enumerate(p.layers):
            if j in out or j in boards or ly.group != "base" or ly.order < p.layers[i].order:
                continue
            if float(ly.out @ side) <= 0.5:
                continue
            u, v = _basis(side)
            cj = corners[j]
            if (min(float(np.max(ci @ u)), float(np.max(cj @ u)))
                    - max(float(np.min(ci @ u)), float(np.min(cj @ u))) > 0.5
                    and min(float(np.max(ci @ v)), float(np.max(cj @ v)))
                    - max(float(np.min(ci @ v)), float(np.min(cj @ v))) > 0.5):
                out.append(j)
    return sorted(set(out))


def offsets(p: Plan, e, lift_e: float | None = None) -> dict[str, np.ndarray]:
    """Part id -> offset at explode fraction ``e`` (one number for every layer, or a list per layer); the lift
    follows the largest fraction unless given."""
    es = list(e) if isinstance(e, list | tuple) else [float(e)] * len(p.layers)
    le = max(es, default=0.0) if lift_e is None else lift_e
    out = {}
    for ly, ei in zip(p.layers, es, strict=True):
        for pid in ly.pids:
            lift = p.rot[pid].T @ p.lift if pid in p.rot else p.lift
            out[pid] = ly.out * ly.dist * ei + lift * le
    return out


def settle(p: Plan, t: float, smooth, order: list[int] | None = None) -> list[float]:
    """Per-layer explode fraction while the product goes back together: layers settle in assembly order (the first
    fitted is home first), each over 45 % of the shot."""
    order = p.moving() if order is None else order
    es = [0.0 if ly.anchor else 1.0 for ly in p.layers]
    n = max(len(order), 1)
    for rank, i in enumerate(order):
        start = 0.55 * rank / n
        es[i] = 1.0 - smooth((t - start) / 0.45)
    return es


# ------------------------------------------------------------------------------------------------------ camera
def angles(v, up, front) -> tuple[float, float]:
    """(azimuth, elevation) in degrees of direction ``v`` in the studio frame (azimuth 0 = the viewer's side)."""
    up, front = _unit(up), _unit(front)
    right = np.cross(up, front)
    v = _unit(v)
    return (math.degrees(math.atan2(float(v @ right), float(v @ front))),
            math.degrees(math.asin(max(-1.0, min(1.0, float(v @ up))))))


def view_from(v, up, front, high: float = 52.0, lift: float = 20.0, turn: float = 12.0) -> tuple[float, float]:
    """A camera looking in along -v: from above when v points up, else from v's side, a little higher and turned."""
    az, el = angles(v, up, front)
    if el > 45:
        return turn, high
    return az + turn, min(el + lift, high)


def fit(points: np.ndarray, up, front, az: float, el: float, lens: float, aspect: float,
        pad: float = 1.1) -> tuple[np.ndarray, float]:
    """(look-at point, distance) of a camera at (az, el) in the studio frame that just holds ``points``."""
    up, front = _unit(up), _unit(front)
    right = np.cross(up, front)
    pts = np.asarray(points, float)
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    c = (lo + hi) / 2
    a_, e_ = math.radians(az), math.radians(el)
    off = _unit(math.sin(a_) * math.cos(e_) * right + math.sin(e_) * up + math.cos(a_) * math.cos(e_) * front)
    r = _unit(np.cross(-off, up))
    u = np.cross(r, -off)
    tv = math.tan(math.radians(lens / 2))
    th = tv * aspect
    v = pts - c
    z = v @ off
    d = float(np.max(np.maximum(z + np.abs(v @ r) / th, z + np.abs(v @ u) / tv)))
    return c, max(d, 1.0) * pad


def project(points: np.ndarray, cam: dict, aspect: float) -> np.ndarray:
    """Normalised device coordinates (x, y in -1..1 inside the frame, z = depth in front of the camera)."""
    pos, foc, up = (np.asarray(cam[k], float) for k in ("pos", "focal", "up"))
    fwd = _unit(foc - pos)
    right = _unit(np.cross(fwd, up))
    upv = np.cross(right, fwd)
    v = np.asarray(points, float) - pos
    z = v @ fwd
    tv = math.tan(math.radians(cam["angle"] / 2))
    zz = np.maximum(z, 1e-6)
    return np.column_stack([(v @ right) / zz / (tv * aspect), (v @ upv) / zz / tv, z])


# --------------------------------------------------------------------------------------------------- checks
def _pose_tfs(spec, fraction: float) -> dict[str, np.ndarray]:
    from . import mech

    tfs = {}
    for art in spec.articulations:
        tf = mech.articulation_transform(art, art.open_deg * fraction)
        for pid in art.parts:
            tfs[pid] = tf
    return tfs


def _tf(pose: np.ndarray | None, off) -> np.ndarray:
    t = np.eye(4)
    t[:3, 3] = np.asarray(off, float)
    return (pose if pose is not None else np.eye(4)) @ t


def _sample_vertices(mesh, n: int = 400) -> np.ndarray:
    try:
        v = np.asarray(mesh.convex_hull.vertices, float)
    except Exception:  # noqa: BLE001 - degenerate meshes: their box corners
        v = _corners(mesh)
    if len(v) > n:
        v = v[np.linspace(0, len(v) - 1, n).astype(int)]
    return v


def _primary_faces(spec, facing=None) -> list[np.ndarray]:
    """Outward normals of the faces a viewer must see to recognise the product: its displays, else its keys and
    buttons on the front or top (closed pose, world frame). A use-pose feature (``pose: open``: a laptop's display)
    is placed from the photo of the product in use, not on the closed model: it faces the viewer's side of the film."""
    from . import mech

    feats = [f for f in spec.fidelity.must_match if f.center_mm is not None and f.view in ("front", "top", "rear")]
    for kinds in (("display",), ("button", "switch")):
        normals = []
        for f in (f for f in feats if f.kind in kinds):
            if getattr(f, "pose", "closed") == "open":
                if facing is not None:
                    normals.append(_unit(facing))
                continue
            try:
                _, d = mech.feature_ray(spec, f)
            except Exception:  # noqa: BLE001
                continue
            normals.append(-_unit(d))
        if normals:
            return normals
    return []


def check(workspace: Path, write: bool = True) -> dict:
    """Replay the film log against the product's meshes. Errors: two parts passing through each other (that do not
    touch when seated), the camera inside a part, a shot that cuts the product off for more than CROP_MAX_S, the
    product's face turned away from the camera in the opening and closing shots, and z-fighting found by the probe."""
    from trimesh.collision import CollisionManager

    from . import mech
    from .spec import load_spec

    workspace = Path(workspace)
    log_p = workspace / FILM_LOG
    if not log_p.exists():
        return {"errors": [], "warnings": [], "skipped": "no film log"}
    log = json.loads(log_p.read_text())
    digest = hashlib.sha256(log_p.read_bytes()).hexdigest()
    cache = workspace / FILM_CHECK
    if cache.exists():
        try:
            prev = json.loads(cache.read_text())
            if prev.get("log_digest") == digest:
                return prev
        except ValueError:
            pass
    spec = load_spec(workspace)
    parts, _ = mech.load_scene(workspace, spec, workspace / "build" / "rea", require_pcba=False)
    pose = _pose_tfs(spec, float(log.get("pose", 1.0)))
    aspect = float(log["size"][0]) / float(log["size"][1])
    fps = float(log.get("fps", 30))
    errors: list[str] = []
    warnings: list[str] = []

    mgr = CollisionManager()
    for pid, p in parts.items():
        mgr.add_object(pid, p.mesh, transform=pose.get(pid, np.eye(4)))
    _, seated = mgr.in_collision_internal(return_names=True)
    exempt = {frozenset(pr) for pr in seated}
    for step in spec.assembly:
        for other in step.may_touch:
            exempt.add(frozenset((step.part, other)))
    hulls = {}
    for pid, p in parts.items():
        try:
            hulls[pid] = p.mesh.convex_hull
        except Exception:  # noqa: BLE001
            hulls[pid] = None
    verts = {pid: _sample_vertices(p.mesh) for pid, p in parts.items()}

    hits: dict[frozenset, tuple[float, str]] = {}
    inside: dict[str, tuple[float, str]] = {}
    crop: dict[str, list[float]] = {}
    face_dots: list[float] = []
    faces = _primary_faces(spec, log.get("facing"))
    last_state = None
    for k, fr in enumerate(log["frames"]):
        phase = fr.get("phase", "")
        vis = [pid for pid in fr.get("visible", []) if pid in parts]
        if not vis or phase in log.get("skip_phases", []):
            continue
        t_s = k / fps
        offs = fr.get("off", {})
        tfs = {pid: _tf(pose.get(pid), offs.get(pid, (0, 0, 0))) for pid in vis}
        cam = fr["cam"]
        # camera inside a part
        cpos = np.asarray(cam["pos"], float)
        for pid in vis:
            h = hulls.get(pid)
            if h is None or pid in inside:
                continue
            local = np.linalg.inv(tfs[pid]) @ np.append(cpos, 1.0)
            if bool(h.contains([local[:3]])[0]):
                inside[pid] = (t_s, phase)
        # framing (solid parts only: a part fading out may leave the frame)
        pts = [verts[pid] @ tfs[pid][:3, :3].T + tfs[pid][:3, 3] for pid in vis if fr.get("opacity", {}).get(pid, 1) > 0.5]
        if pts:
            ndc = project(np.vstack(pts), cam, aspect)
            over = float(np.max(np.abs(ndc[:, :2]))) - 1.0
            if over > CROP_TOL or float(np.min(ndc[:, 2])) <= 0:
                crop.setdefault(phase, []).append(t_s)
        if phase in ("hero", "finale") and faces:
            lo = np.min(np.vstack(pts), axis=0) if pts else np.zeros(3)
            hi = np.max(np.vstack(pts), axis=0) if pts else np.zeros(3)
            to_cam = _unit(cpos - (lo + hi) / 2)
            face_dots.append(max(float(n @ to_cam) for n in faces))
        # collisions: every other frame while parts move
        state = json.dumps({p: offs.get(p) for p in vis}, sort_keys=True)
        if state == last_state or k % 2:
            continue
        last_state = state
        for pid in parts:
            mgr.set_transform(pid, tfs.get(pid, _tf(pose.get(pid), (0, 0, 0))))
        _, names = mgr.in_collision_internal(return_names=True)
        for pr in names:
            key = frozenset(pr)
            if key in exempt or not set(pr) <= set(vis) or key in hits:
                continue
            if any(fr.get("opacity", {}).get(p, 1) < 0.5 for p in pr):
                continue
            hits[key] = (t_s, phase)
    for key, (t_s, phase) in sorted(hits.items(), key=lambda kv: kv[1][0]):
        a, b = sorted(key)
        errors.append(f"{a} and {b} pass through each other at {t_s:.1f} s ({phase})")
    for pid, (t_s, phase) in inside.items():
        errors.append(f"the camera is inside {pid} at {t_s:.1f} s ({phase})")
    for phase, ts in crop.items():
        secs = len(ts) / fps
        msg = f"the product is cut off by the frame for {secs:.1f} s in the {phase} shot (from {min(ts):.1f} s)"
        (errors if secs > CROP_MAX_S else warnings).append(msg)
    if face_dots:
        mean = float(np.mean(face_dots))
        if mean < FACE_MIN_DOT:
            errors.append(f"the product's face (display or keys) is turned away from the camera in the opening and "
                          f"closing shots (mean facing {mean:.2f}, need {FACE_MIN_DOT})")
    for probe in log.get("zfight", []):
        if probe.get("px", 0) > ZFIGHT_MAX_PX:
            errors.append(f"z-fighting: {probe['px']} pixels flicker in the {probe.get('view')} probe "
                          "(coplanar faces of different parts)")
    out = {"log_digest": digest, "errors": errors, "warnings": warnings,
           "metrics": {"frames": len(log["frames"]), "collisions": len(hits), "camera_inside": len(inside),
                       "cropped_s": round(sum(len(v) for v in crop.values()) / fps, 2),
                       "face_dot": round(float(np.mean(face_dots)), 2) if face_dots else None,
                       "zfight_px": max((p.get("px", 0) for p in log.get("zfight", [])), default=0)}}
    if write:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(out, indent=1))
    return out


def check_system(workspace: Path) -> dict:
    """The system segment: the camera never inside a module."""
    log_p = Path(workspace) / SYSTEM_FILM_LOG
    if not log_p.exists():
        return {"errors": [], "warnings": [], "skipped": "no system film log"}
    log = json.loads(log_p.read_text())
    fps = float(log.get("fps", 30))
    boxes = {k: (np.asarray(v[0], float), np.asarray(v[1], float)) for k, v in log["boxes"].items()}
    errors = []
    seen = set()
    for k, fr in enumerate(log["frames"]):
        p = np.asarray(fr["cam"]["pos"], float)
        for mid in fr.get("visible", []):
            if mid in seen or mid not in boxes:
                continue
            off = np.asarray(fr.get("off", {}).get(mid, (0, 0, 0)), float)
            lo, hi = boxes[mid]
            if np.all(p >= lo + off) and np.all(p <= hi + off):
                seen.add(mid)
                errors.append(f"the camera is inside module {mid} at {k / fps:.1f} s ({fr.get('phase', '')})")
    return {"errors": errors, "warnings": []}


# --------------------------------------------------------------------------------------------- critic material
def critic_sheets(workspace: Path, out_dir: Path, video: Path | None = None) -> list[Path]:
    """Contact sheets for the film critic: one frame a second (16 to a sheet, each stamped with its time and shot),
    then 8 frames across each moving shot (explode, settle, close-up) to see the motion."""
    import imageio.v3 as iio
    from PIL import Image, ImageDraw, ImageFont

    workspace = Path(workspace)
    video = video or workspace / "docs" / "build-video.mp4"
    out_dir.mkdir(parents=True, exist_ok=True)
    log_p = workspace / FILM_LOG
    log = json.loads(log_p.read_text()) if log_p.exists() else {"frames": [], "fps": 30}
    fps = float(iio.immeta(video).get("fps", 30) or 30)
    phases = [fr.get("phase", "") for fr in log.get("frames", [])]
    frames = list(iio.imiter(video))
    n = len(frames)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 18)
    except OSError:
        font = ImageFont.load_default()

    def tile(i: int) -> Image.Image:
        im = Image.fromarray(frames[i]).resize((480, 270))
        d = ImageDraw.Draw(im)
        label = f"{i / fps:.1f}s {phases[i] if i < len(phases) else ''}"
        d.rectangle([0, 0, 9 * len(label) + 12, 24], fill=(0, 0, 0))
        d.text((6, 3), label, fill=(255, 220, 0), font=font)
        return im

    def sheet(idx: list[int], cols: int, name: str) -> Path:
        rows = max(1, math.ceil(len(idx) / cols))
        im = Image.new("RGB", (480 * cols, 270 * rows), (0, 0, 0))
        for k, i in enumerate(idx):
            im.paste(tile(i), ((k % cols) * 480, (k // cols) * 270))
        p = out_dir / name
        im.save(p, quality=88)
        return p

    out = []
    per_s = list(range(0, n, max(int(fps), 1)))
    for s in range(0, len(per_s), 16):
        out.append(sheet(per_s[s:s + 16], 4, f"film-sheet-{s // 16 + 1}.jpg"))
    for ph in ("explode", "settle", "close_up"):
        idx = [i for i, p in enumerate(phases[:n]) if p == ph]
        if len(idx) >= 4:
            pick = [idx[int(round(j * (len(idx) - 1) / 7))] for j in range(8)]
            out.append(sheet(pick, 4, f"film-motion-{ph}.jpg"))
    return out
