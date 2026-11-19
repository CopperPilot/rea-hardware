"""Stills, reference comparisons and the 3D build video, driven by the same spec.assembly the tests use.

The board comes from KiCad's own GLB export (real models and colours); enclosure parts from the
generated STLs; purchased parts from their datasheet boxes. Requires the ``video`` extra.
"""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

import numpy as np
import trimesh

from . import film, kicad, mech
from .spec import Spec, load_spec

W, H = 1280, 720
BG = "#f4f1ea"



def fab_house(spec) -> str:
    """The fab house's short name for captions ("JLCPCB", "Lion Circuits"), from the board's fab profile. The film
    said "Made for JLCPCB" on the camera built for Lion Circuits (camera i1, 10 Nov)."""
    from .gates import load_fab_profile
    try:
        prof = load_fab_profile(spec.fab.profile) or {}
    except Exception:  # noqa: BLE001 - a caption must not stop the film
        prof = {}
    return str(prof.get("name") or spec.fab.profile or "the fab").split(" (")[0]

def _pv():
    import pyvista as pv

    pv.OFF_SCREEN = True
    if not os.environ.get("DISPLAY") and os.name == "posix" and not os.environ.get("REA_HW_NO_XVFB"):
        try:
            pv.start_xvfb()
        except Exception:  # noqa: BLE001
            pass
    return pv


def _hex(c: str) -> tuple[float, float, float]:
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))


def pcba_color_meshes(workspace: Path, build: Path, project=None, tag: str = "main",
                      world: np.ndarray | None = None) -> list[tuple[trimesh.Trimesh, tuple]]:
    """KiCad GLB -> world frame, merged by colour (few draw calls, real colours)."""
    path, _ = mech.pcba_mesh(workspace, build, fmt="glb", project=project, tag=tag)
    scene = trimesh.load(path)
    groups: dict[tuple, list[trimesh.Trimesh]] = {}
    for node in scene.graph.nodes_geometry:
        tf, gname = scene.graph[node]
        g = scene.geometry[gname]
        if not isinstance(g, trimesh.Trimesh) or len(g.faces) == 0:
            continue
        color = (0.5, 0.5, 0.5)
        vis = g.visual
        try:
            mat = getattr(vis, "material", None)
            bc = getattr(mat, "baseColorFactor", None)
            if bc is not None:
                color = tuple(np.asarray(bc[:3], float) / (255.0 if np.max(bc[:3]) > 1 else 1.0))
            elif hasattr(vis, "vertex_colors") and len(vis.vertex_colors):
                color = tuple(np.asarray(vis.vertex_colors[0][:3]) / 255.0)
        except Exception:  # noqa: BLE001
            pass
        key = tuple(round(c, 2) for c in color)
        m = g.copy()
        m.visual = trimesh.visual.ColorVisuals(m)
        m.apply_transform(tf)
        groups.setdefault(key, []).append(m)
    out = []
    to_world = np.array([[1000, 0, 0, 0], [0, 0, -1000, 0], [0, 1000, 0, 0], [0, 0, 0, 1]], float)
    for color, meshes in groups.items():
        merged = trimesh.util.concatenate(meshes)
        merged.apply_transform(to_world)
        if world is not None:
            merged.apply_transform(world)
        out.append((merged, color))
    return out


GROUPS = (
    ("ICs and modules", ("U", "IC", "M", "MOD", "Q")),
    ("connectors, switches and batteries", ("J", "P", "CN", "SW", "S", "K", "BT", "X", "Y")),
    ("passives and the rest", ()),
)


def _glb_meshes(path: Path, world: np.ndarray | None) -> list[tuple[trimesh.Trimesh, tuple]]:
    scene = trimesh.load(path)
    if isinstance(scene, trimesh.Trimesh):
        scene = trimesh.Scene(scene)
    groups: dict[tuple, list[trimesh.Trimesh]] = {}
    for node in scene.graph.nodes_geometry:
        tf, gname = scene.graph[node]
        g = scene.geometry[gname]
        if not isinstance(g, trimesh.Trimesh) or len(g.faces) == 0:
            continue
        color = (0.5, 0.5, 0.5)
        try:
            bc = getattr(getattr(g.visual, "material", None), "baseColorFactor", None)
            if bc is not None:
                color = tuple(np.asarray(bc[:3], float) / (255.0 if np.max(bc[:3]) > 1 else 1.0))
        except Exception:  # noqa: BLE001
            pass
        m = g.copy()
        m.visual = trimesh.visual.ColorVisuals(m)
        m.apply_transform(tf)
        groups.setdefault(tuple(round(c, 2) for c in color), []).append(m)
    to_world = np.array([[1000, 0, 0, 0], [0, 0, -1000, 0], [0, 1000, 0, 0], [0, 0, 0, 1]], float)
    out = []
    for color, meshes in groups.items():
        merged = trimesh.util.concatenate(meshes)
        merged.apply_transform(to_world)
        if world is not None:
            merged.apply_transform(world)
        out.append((merged, color))
    return out


def board_build_stages(project, build: Path, tag: str, world: np.ndarray | None) -> list[tuple[str, list]]:
    """Bare board, then component groups, each exported by kicad-cli (cached on the PCB hash)."""
    board = kicad.load_board(project.pcb)
    fps = [f for f in board.footprints if f.ref and not f.ref.startswith("#") and f.models]
    sides = [sd for sd in ("top", "bottom") if any(f.side == sd for f in fps)]
    # Each group is split by board side: top parts land on the top face, bottom parts on the bottom face
    # (owner feedback: bottom parts used to fly in from the top, through the board).
    buckets: dict[tuple[str, str], list[str]] = {(name, sd): [] for sd in sides for name, _ in GROUPS}
    for f in fps:
        head = "".join(c for c in f.ref if c.isalpha()).upper()
        for name, prefixes in GROUPS:
            if not prefixes or head in prefixes:
                buckets[(name, f.side)].append(f.ref)
                break
    digest = mech._file_digest(project.pcb)
    stages = []
    bare = build / f"stage-{tag}-{digest}-bare.glb"
    if not bare.exists():
        kicad.run_cli("pcb", "export", "glb", "-f", "-o", str(bare), *kicad.ORIGIN_3D, "--board-only", str(project.pcb))
    if bare.exists():
        stages.append((f"bare {board.size[0]:.0f} x {board.size[1]:.0f} mm, {len(board.copper_layers)}-layer PCB",
                       _glb_meshes(bare, world), "top"))
    for sd in sides:
        for i, (name, _) in enumerate(GROUPS):
            group = buckets[(name, sd)]
            if not group:
                continue
            out = build / f"stage-{tag}-{digest}-{sd}-g{i}.glb"
            if not out.exists():
                kicad.run_cli("pcb", "export", "glb", "-f", "-o", str(out), *kicad.ORIGIN_3D, "--no-board-body", "--subst-models",
                              "--component-filter", ",".join(group), str(project.pcb))
            if out.exists():
                where = "" if sides == ["top"] else f"{sd} side: "
                stages.append((f"{where}{name} ({len(group)})", _glb_meshes(out, world), sd))
    return stages


def board_normal(world: np.ndarray | None) -> np.ndarray:
    """The board's top-face normal in the world frame."""
    n = (np.eye(3) if world is None else np.asarray(world)[:3, :3]) @ np.array([0.0, 0, 1])
    return n / np.linalg.norm(n)


def placement_offset(world: np.ndarray | None, side: str, lift: float) -> np.ndarray:
    """Where a component group starts before it lands: ``lift`` mm off its own face, along the board normal
    (outward from the top face for top parts, from the bottom face for bottom parts), never through the board."""
    return board_normal(world) * (lift if side == "top" else -lift)


def _pull_forward(actor) -> None:
    """Draw a see-through part (a cover glass, a window, a translucent band) a hair in front of whatever shares its
    plane. Tablet i2's cover glass sat exactly on the panel and the touch sensor (z = 5.5 mm), the depth test flipped
    between them from frame to frame and the screen striped (v121; 1612 unstable pixels before, 0 after)."""
    import vtk

    vtk.vtkMapper.SetResolveCoincidentTopologyToPolygonOffset()
    actor.GetMapper().SetRelativeCoincidentTopologyPolygonOffsetParameters(-4, -40)


class Stage:
    """A pyvista plotter with every part added once; parts are moved by updating actor positions."""

    def __init__(self, workspace: Path, spec: Spec, build: Path, size=(W, H)):
        pv = _pv()
        self.pv = pv
        self.spec = spec
        self.workspace = Path(workspace)
        self.plotter = pv.Plotter(off_screen=True, window_size=list(size))
        self.plotter.set_background(BG)
        self.plotter.enable_anti_aliasing("ssaa")
        self.actors: dict[str, list] = {}
        parts, self.notes = mech.load_scene(workspace, spec, build, require_pcba=False)
        try:
            pcba = pcba_color_meshes(workspace, build)
        except (kicad.KiCadError, OSError):
            pcba = [(parts["pcba"].mesh, (0.12, 0.43, 0.26))]
        self.actors["pcba"] = [self._add(m, c) for m, c in pcba]
        if spec.sub_boards:
            projects = kicad.find_projects(workspace, spec.product.slug, [b.id for b in spec.sub_boards])
            for sb in spec.sub_boards:
                pid = f"pcba:{sb.id}"
                try:
                    if sb.id not in projects:
                        raise kicad.KiCadError("no project")
                    meshes = pcba_color_meshes(workspace, build, projects[sb.id], sb.id, mech.board_transform(sb))
                except (kicad.KiCadError, OSError):
                    meshes = [(parts[pid].mesh, (0.12, 0.43, 0.26))] if pid in parts else []
                self.actors[pid] = [self._add(m, c) for m, c in meshes]
        for pid, p in parts.items():
            if pid == "pcba" or pid.startswith("pcba:"):
                continue
            color = _hex(p.color) if p.color.startswith("#") else (0.3, 0.3, 0.32)
            # Straps are drawn translucent so the body (and a wearable's sensor face) stays visible.
            worn_band = self.spec.band is not None and pid == self.spec.band.band_part
            opacity = 0.55 if p.role == "window" else (0.35 if p.role == "strap" and not worn_band else 1.0)
            self.actors[pid] = [self._add(p.mesh, color, opacity)]
            if p.decor is not None:  # legends etc. move and pose with their part
                legend = self._add(p.decor, _hex(p.decor_color))
                _pull_forward(legend)  # printed on the key top, in its plane (laptop i12's legends flickered)
                self.actors[pid].append(legend)
        self.parts = parts
        self.conns = mech.Connectors(workspace, spec)
        self.cable_actors: dict[str, list] = {}
        self.cable_shown: set[str] = set()
        up = np.asarray(spec.view.up, float)
        fr = np.asarray(spec.view.front, float)
        self.up, self.front = up / np.linalg.norm(up), fr / np.linalg.norm(fr)
        self.right = np.cross(self.up, self.front)
        self._fit(parts)
        self.plotter.add_light(pv.Light(position=(1, 1, 2), light_type="camera light", intensity=0.35))
        self.G = np.eye(4)  # whole-product transform (the "line" video turns the base over on its table)
        self.table_actor = None

    def _fit(self, parts) -> None:
        lo = np.min([p.mesh.bounds[0] for p in parts.values()], axis=0)
        hi = np.max([p.mesh.bounds[1] for p in parts.values()], axis=0)
        self.center = (lo + hi) / 2
        self.radius = float(np.linalg.norm(hi - lo)) / 2

    def pose(self, fraction: float, refit: bool = True) -> None:
        """Open every articulation by ``fraction`` of its open angle (0 = closed as modelled, 1 = use pose)."""
        for art in self.spec.articulations:
            tf = mech.articulation_transform(art, art.open_deg * fraction)
            for pid in art.parts:
                for a in self.actors.get(pid, []):
                    a._rea_base = tf
                    a.user_matrix = self.G @ tf
        if refit and self.spec.articulations:
            self._fit(mech.posed(self.parts, self.spec, fraction))

    def cable(self, cable_id: str, fraction: float = 0.0, drawn: float = 1.0) -> np.ndarray | None:
        """(Re)draw one cable for an articulation pose; ``drawn`` < 1 shows only the first part (draw-on)."""
        c = next(c for c in self.spec.cables if c.id == cable_id)
        if cable_id in self.cable_actors:
            for a in self.cable_actors.pop(cable_id):
                self.plotter.remove_actor(a)
        if c.kind == "direct":
            return None
        try:
            pts = mech.resample(mech.cable_points(self.conns, self.spec, c, fraction), 1.0)
        except LookupError:
            return None
        if drawn < 1.0:
            pts = pts[: max(2, int(len(pts) * drawn))]
        pieces = cable_meshes(pts, c)
        if not pieces:
            return None
        self.cable_actors[cable_id] = [self._add(m, _hex(col), opacity=op) for m, col, op in pieces]
        for a in self.cable_actors[cable_id]:
            a.user_matrix = self.G
        self.cable_shown.add(cable_id)
        return pts

    def xray(self, on: bool, opacity: float = 0.15, keep: tuple = ()) -> None:
        """See-through shells and bought parts (except ``keep``), so a cable being fitted stays visible."""
        for pid, p in self.parts.items():
            if p.kind not in ("enclosure", "purchased") or pid in keep:
                continue
            for a in self.actors.get(pid, []):
                prop = a.GetProperty()
                if on:
                    a._rea_opacity = prop.GetOpacity()
                    prop.SetOpacity(opacity)
                elif hasattr(a, "_rea_opacity"):
                    prop.SetOpacity(a._rea_opacity)

    def cables(self, fraction: float = 0.0) -> None:
        for cid in list(self.cable_shown):
            self.cable(cid, fraction)

    def look_at(self, point, normal, distance: float, tilt: float = 0.35) -> None:
        """Camera ``distance`` mm out along ``normal`` from ``point``, looking back at it."""
        n = np.asarray(normal, float)
        n /= np.linalg.norm(n)
        up = self.up if abs(float(n @ self.up)) < 0.9 else -self.front
        # A slight tilt from straight-on so the opening reads as a hole, not a flat patch.
        tilt = (tilt * up + 0.25 * np.cross(up, n))
        pos = np.asarray(point, float) + distance * (n + tilt) / np.linalg.norm(n + tilt)
        self.plotter.camera_position = [tuple(pos), tuple(point), tuple(up)]
        self.plotter.camera.view_angle = 30

    def _eye(self, c, d: float, azimuth_deg: float, elevation_deg: float):
        az, el = math.radians(azimuth_deg), math.radians(elevation_deg)
        # Azimuth 0 = looking at the front (spec.view.front side) with spec.view.up up.
        off = math.sin(az) * math.cos(el) * self.right + math.sin(el) * self.up + math.cos(az) * math.cos(el) * self.front
        self.plotter.camera_position = [tuple(c + d * off), tuple(c), tuple(self.up)]
        self.plotter.camera.view_angle = 30

    def _add(self, mesh: trimesh.Trimesh, color, opacity: float = 1.0):
        pm = self.pv.wrap(mesh).compute_normals(feature_angle=35, split_vertices=True, auto_orient_normals=False)
        actor = self.plotter.add_mesh(pm, color=color, smooth_shading=True, specular=0.25, specular_power=20,
                                      opacity=opacity, show_scalar_bar=False)
        if opacity < 1.0:
            _pull_forward(actor)
        return actor

    def place(self, pid: str, offset=(0.0, 0.0, 0.0), visible: bool = True) -> None:
        # VTK applies Position before UserMatrix, so a product-frame offset is turned with the product by G already
        # (v89 rotated it again: after the turnover, parts rose from below through the keyboard).
        for a in self.actors.get(pid, []):
            a.SetPosition(*offset)
            a.SetVisibility(visible)

    def set_global(self, G: np.ndarray) -> None:
        """Move the whole product (every part, pose and cable) by ``G``; the table and camera stay put."""
        self.G = np.asarray(G, float)
        for acts in list(self.actors.values()) + list(self.cable_actors.values()):
            for a in acts:
                a.user_matrix = self.G @ getattr(a, "_rea_base", np.eye(4))

    def table(self, top: float, center, size: float) -> None:
        """A matte table under the product, its top at height ``top`` along ``self.up``."""
        if self.table_actor is not None:
            self.plotter.remove_actor(self.table_actor)
        slab = trimesh.creation.box(extents=[size, size, 4.0])
        z = np.array([0.0, 0, 1])
        R = trimesh.geometry.align_vectors(z, self.up)
        slab.apply_transform(R)
        c = np.asarray(center, float)
        c = c - (c @ self.up) * self.up + (top - 2.0) * self.up
        slab.apply_translation(c)
        self.table_actor = self.plotter.add_mesh(self.pv.wrap(slab), color=(0.55, 0.52, 0.48), specular=0.05,
                                                 show_scalar_bar=False)

    def highlight(self, pid: str, on: bool, color=(0.93, 0.48, 0.12)) -> None:
        """Tint the part being placed so the eye finds it without a close-up."""
        for a in self.actors.get(pid, []):
            prop = a.GetProperty()
            if on:
                if not hasattr(a, "_rea_color"):
                    a._rea_color = prop.GetColor()
                prop.SetColor(*color)
            elif hasattr(a, "_rea_color"):
                prop.SetColor(*a._rea_color)

    def camera(self, azimuth_deg: float, elevation_deg: float, distance_scale: float = 2.6, look=None) -> None:
        c = self.center if look is None else np.asarray(look)
        # distance_scale 1.0 frames the whole assembly's bounding sphere in the 30 degree view.
        self._eye(c, self.radius / math.tan(math.radians(15)) * distance_scale, azimuth_deg, elevation_deg)

    def frame(self, lo, hi, azimuth_deg: float, elevation_deg: float, margin: float = 1.15) -> None:
        lo, hi = np.asarray(lo, float), np.asarray(hi, float)
        c = (lo + hi) / 2
        r = max(float(np.linalg.norm(hi - lo)) / 2, 5.0)
        self._eye(c, r / math.tan(math.radians(15)) * margin, azimuth_deg, elevation_deg)

    def add_meshes(self, meshes: list, visible: bool = False) -> list:
        acts = [self._add(m, c) for m, c in meshes]
        for a in acts:
            a.SetVisibility(visible)
        return acts

    def snap(self, path: Path | None = None):
        self.plotter.render()
        img = self.plotter.screenshot(None, return_img=True)
        if path:
            from PIL import Image

            Image.fromarray(img).save(path)
        return img

    def close(self) -> None:
        self.plotter.close()


def stills(workspace: Path, out_dir: Path | None = None) -> list[Path]:
    workspace = Path(workspace)
    spec = load_spec(workspace)
    build = workspace / "build" / "rea"
    out_dir = out_dir or workspace / "docs"
    out_dir.mkdir(parents=True, exist_ok=True)
    dark = video_style(workspace) == "cinema"
    if dark:
        # Owner: the stills match the film (dark studio, same lens and light) and the inside view shows the inside.
        paths = _cinema_stills(workspace, spec, build, out_dir)
    else:
        paths = _plain_stills(workspace, spec, build, out_dir)
    act = actuator_stills(workspace, spec, out_dir, dark=dark)
    if act:
        paths.append(act)
    ports = port_stills(workspace, spec, out_dir, dark=dark)
    if ports:
        paths.append(ports)
    paths += comparisons(workspace, spec, out_dir)
    return paths


STILL_LENS = 24.0  # degrees


def _fit_eye(st, lo, hi, az: float, el: float, lens: float, pad: float = 1.08) -> None:
    """Camera at (az, el) that just fits the box lo..hi in the frame (a sphere fit leaves a flat laptop small)."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    c = (lo + hi) / 2
    a_, e_ = math.radians(az), math.radians(el)
    off = math.sin(a_) * math.cos(e_) * st.right + math.sin(e_) * st.up + math.cos(a_) * math.cos(e_) * st.front
    off /= np.linalg.norm(off)
    r = np.cross(-off, st.up)
    r = r / (np.linalg.norm(r) or 1)
    u = np.cross(r, -off)
    w, h = st.plotter.window_size
    tv = math.tan(math.radians(lens / 2))
    th = tv * w / h
    d = 0.0
    for corner in np.array(np.meshgrid(*zip(lo, hi, strict=True))).T.reshape(-1, 3):
        v = corner - c
        z = float(v @ off)
        d = max(d, z + abs(float(v @ r)) / th, z + abs(float(v @ u)) / tv)
    st._eye(c, d * pad, az, el)
    st.plotter.camera.view_angle = lens


def _visible_bounds(st) -> tuple[np.ndarray, np.ndarray]:
    b = st.plotter.renderer.ComputeVisiblePropBounds()
    return np.array(b[0::2], float), np.array(b[1::2], float)


FLAT_FACE_EL = 62.0  # degrees above (front) or below (rear) the table for a flat product's face stills
FLAT_RATIO = 0.35  # thickness / smaller plan size below which a hinge-less product is a slab lying on its back


def flat_on_table(spec: Spec, lo, hi, table_up) -> bool:
    """A hinge-less product much thinner than it is wide (tablet, phone, watch) lies face-up on the studio table."""
    if spec.articulations:
        return False
    ext = np.asarray(hi, float) - np.asarray(lo, float)
    up = np.abs(_unit(table_up))
    depth = float(ext @ up)
    plan = sorted(float(v) for v, u in zip(ext, up, strict=True) if u < 0.5)
    return bool(plan) and depth < FLAT_RATIO * plan[0]


def _under_light(st, table_up):
    """The studio is lit from above: a soft light from below for an underside view."""
    light = st.pv.Light(position=tuple(-table_up + 0.3 * st.front), focal_point=(0, 0, 0), intensity=0.55,
                        color="#ffffff", light_type="scene light")
    light.positional = False
    st.plotter.add_light(light)
    return light


def _cinema_stills(workspace: Path, spec: Spec, build: Path, out_dir: Path) -> list[Path]:
    st = Stage(workspace, spec, build, size=(1500, 1000))
    paths: list[Path] = []
    try:
        table_up = _cinema_frame(st, spec)
        _cinema_setup(st)
        lo, hi = _bounds_of(st.parts)
        st.pose(1.0, refit=False)

        def shot(name, az, el, box=None, pad=1.08):
            _fit_eye(st, *(box or _visible_bounds(st)), az, el, STILL_LENS, pad)
            p = out_dir / f"render-{name}.png"
            st.snap(p)
            paths.append(p)

        straps = [pid for pid, p in st.parts.items() if p.role == "strap"]
        views = [("front", 0, 16), ("rear", 180, 16), ("iso", 34, 22)]
        if flat_on_table(spec, lo, hi, table_up):
            # Tablet i2 (v120): a slab lying screen-up showed its bottom and top edges as "front" and "rear", and
            # its back (camera ring, flash, microphone) in no still at all. Look down at the face and up at the back.
            views = [("front", 0, FLAT_FACE_EL), ("rear", 180, -FLAT_FACE_EL), ("iso", 34, 22)]
        sides = {f.view for f in spec.fidelity.must_match if f.kind in ("port", "button", "switch")}
        views += [(v, az, 8) for v, az in (("left", -90), ("right", 90)) if v in sides]
        for name, az, el in views:
            for pid in straps:
                st.place(pid, visible=(name != "rear"))
            under = _under_light(st, table_up) if el < 0 else None
            shot(name, az, el)
            if under is not None:
                st.plotter.renderer.RemoveLight(under)
        for pid in straps:
            st.place(pid, visible=True)

        P = _film_plan(st, spec, table_up)
        base = [ly.pids for ly in sorted((ly for ly in P.layers if ly.group == "base"), key=lambda ly: ly.order)]
        if spec.cables and base:
            # Inside: the open product with the layer everything is fitted into (the top deck with its keyboard)
            # lifted away, every cable drawn; from below, the bottom cover lifted away.
            for cid in [c.id for c in spec.cables]:
                _studio_cable(st, cid, 1.0)
            top_hide, under_hide = _inside_hides(st, base, table_up)
            for name, hide, el in (("inside", top_hide, 55), ("inside-under", under_hide, -50)):
                for pid in hide:
                    st.place(pid, visible=False)
                under = None
                if el < 0:  # the studio is lit from above: a soft light from below for the underside
                    under = st.pv.Light(position=tuple(-table_up + 0.3 * st.front), focal_point=(0, 0, 0),
                                        intensity=0.55, color="#ffffff", light_type="scene light")
                    under.positional = False
                    st.plotter.add_light(under)
                shot(name, 18, el)
                if under is not None:
                    st.plotter.renderer.RemoveLight(under)
                for pid in hide:
                    st.place(pid, visible=True)
            for cid in list(st.cable_actors):
                for a in st.cable_actors.pop(cid):
                    st.plotter.remove_actor(a)
            st.cable_shown.clear()
        # Exploded: the film's hovering layers, lid open
        _apply_offsets(st, film.offsets(P, 1.0))
        shot("exploded", 36, 16)
        _apply_offsets(st, film.offsets(P, 0.0, 0.0))
    finally:
        st.close()
    return paths


def _plain_stills(workspace: Path, spec: Spec, build: Path, out_dir: Path) -> list[Path]:
    st = Stage(workspace, spec, build, size=(1200, 1200))
    paths = []
    straps = [pid for pid, p in st.parts.items() if p.role == "strap"]
    st.pose(1.0)  # hinged products are shown in their use pose (lid open)
    views = [("front", 0, 0), ("rear", 180, 0), ("iso", 35, 25)]
    sides = {f.view for f in spec.fidelity.must_match if f.kind in ("port", "button", "switch")}
    views += [(v, az, 8) for v, az in (("left", -90), ("right", 90)) if v in sides]
    for name, az, el in views:
        # The rear view shows the product's back face (sensor windows, screws): a wrist strap loop would sit in
        # front of it from a distant camera although on a wrist the back faces the wrist inside the loop.
        for pid in straps:
            st.place(pid, visible=(name != "rear"))
        st.camera(az, el, 1.0)
        p = out_dir / f"render-{name}.png"
        st.snap(p)
        paths.append(p)
    for pid in straps:
        st.place(pid, visible=True)
    # Inside: shells hidden, boards, bought parts and every cable visible (in the use pose).
    if spec.cables:
        shells = [pid for pid, p in st.parts.items() if p.kind == "enclosure"]
        for pid in shells:
            st.place(pid, visible=False)
        for c in spec.cables:
            st.cable(c.id, 1.0)
        # From above and from below: boards often sit under a big bought part (a laptop keyboard module).
        for name, el in (("inside", 55), ("inside-under", -55)):
            st.camera(25, el, 1.0)
            p = out_dir / f"render-{name}.png"
            st.snap(p)
            paths.append(p)
        for pid in shells:
            st.place(pid, visible=True)
        for cid in list(st.cable_actors):
            for a in st.cable_actors.pop(cid):
                st.plotter.remove_actor(a)
        st.cable_shown.clear()
    st.pose(0.0)
    # Exploded view along each part's insertion direction.
    for i, step in enumerate(spec.assembly):
        d = np.asarray(step.direction, float)
        d = d / (np.linalg.norm(d) or 1)
        st.place(step.part, tuple(-d * (12 + 6 * i)))
    st.camera(35, 25, 1.7)
    p = out_dir / "render-exploded.png"
    st.snap(p)
    paths.append(p)
    st.close()
    return paths


def _actuator_views(st, workspace: Path, spec: Spec):
    """[(actuator, case part id, moving body mesh, target mesh, inward direction)] for the close-ups."""
    out = []
    build = workspace / "build" / "rea"
    for a in spec.actuators:
        case = st.parts.get(a.case_part)
        feat = next((f for f in spec.fidelity.must_match if f.id == a.feature), None)
        if case is None or feat is None:
            continue
        tgt = (mech.component_mesh(workspace, spec, a.target.part, a.target.ref, build)
               if a.target.part.startswith("pcba") else (st.parts[a.target.part].mesh if a.target.part in st.parts else None))
        if tgt is None:
            continue
        body = mech._nearest_body(case, tgt.centroid)
        inward = (np.asarray(mech.feature_ray(spec, feat, 0.0)[1], float) if feat.view in mech.VIEW_AXES
                  else np.asarray(a.element_axis, float))
        out.append((a, body, tgt, inward))
    return out


def _actuator_camera(st, body, tgt, inward, kind: str = "push") -> None:
    """Close-up from the component side of the board (where the switch is soldered), across the motion. Windows and
    magnets are viewed from the case side, along the line from the sensor to the window."""
    lo = np.minimum(body.bounds[0], tgt.bounds[0]) - 2
    hi = np.maximum(body.bounds[1], tgt.bounds[1]) + 2
    c = (lo + hi) / 2
    board_n = np.array([0.0, 0, 1]) if tgt.centroid[2] >= 0.8 else np.array([0.0, 0, -1])
    if kind in ("optical", "magnetic"):
        along = body.centroid - tgt.centroid
        along = along / (np.linalg.norm(along) or 1)
        side = np.cross(along, board_n if abs(float(along @ board_n)) < 0.9 else np.array([1.0, 0, 0]))
        d = along + 0.5 * (side / (np.linalg.norm(side) or 1))
        d /= np.linalg.norm(d)
        dist = max(float(np.linalg.norm(hi - lo)) / 2, 5.0) / math.tan(math.radians(15)) * 1.05
        up = st.up if abs(float(d @ st.up)) < 0.9 else -st.front
        st.plotter.camera_position = [tuple(c + d * dist), tuple(c), tuple(up)]
        st.plotter.camera.view_angle = 30
        return
    side = np.cross(inward, board_n)
    if np.linalg.norm(side) < 0.3:
        # pressed along the board normal (keys, top-actuated buttons): looking down the axis the cap hides the
        # switch, so look from ~55 degrees off the axis, from the user's side (legends read upright)
        side = st.front - float(st.front @ board_n) * board_n
        side = side if np.linalg.norm(side) > 1e-6 else np.cross(board_n, [1.0, 0, 0])
        d = 0.7 * board_n + 1.0 * (side / np.linalg.norm(side))
    else:
        d = -0.7 * inward + 1.0 * board_n + 0.45 * (side / (np.linalg.norm(side) or 1))
    d /= np.linalg.norm(d)
    dist = max(float(np.linalg.norm(hi - lo)) / 2, 5.0) / math.tan(math.radians(15)) * 1.05
    up = st.up if abs(float(d @ st.up)) < 0.9 else -st.front
    st.plotter.camera_position = [tuple(c + d * dist), tuple(c), tuple(up)]
    st.plotter.camera.view_angle = 30


MAX_ACTUATOR_TILES = 9


def _sample_actuators(views: list, n: int = MAX_ACTUATOR_TILES) -> list:
    """At most ``n`` views: every non-push actuator (crowns, dials, sliders) first, then push buttons spread evenly,
    so a 58-key keyboard yields a readable sheet instead of a 20-row one (the gate still checks every actuator)."""
    if len(views) <= n:
        return views
    special = [v for v in views if v[0].kind != "push"][:n]
    push = [v for v in views if v[0].kind == "push"]
    k = n - len(special)
    picked = [push[round(i * (len(push) - 1) / max(k - 1, 1))] for i in range(k)] if k > 0 and push else []
    keep = {id(v) for v in special + picked}
    return [v for v in views if id(v) in keep]


def _sheet(tiles: list, name: str, out_dir: Path, dark: bool) -> Path:
    from PIL import Image

    cols = min(3, len(tiles))
    rows = (len(tiles) + cols - 1) // cols
    canvas = Image.new("RGB", (700 * cols, 700 * rows), "#050506" if dark else "white")
    for i, t in enumerate(tiles):
        canvas.paste(t, ((i % cols) * 700, (i // cols) * 700))
    path = out_dir / f"render-{name}.png"
    canvas.save(path)
    return path


def _tile_label(img, text: str, dark: bool) -> None:
    from PIL import ImageDraw

    if dark:
        ImageDraw.Draw(img).text((16, 14), text, font=_font(CINE_FONT, 18), fill=(200, 200, 206))
    else:
        ImageDraw.Draw(img).text((10, 10), text, fill="black")


def port_stills(workspace: Path, spec: Spec, out_dir: Path, dark: bool = False) -> Path | None:
    """One view per port, looking in through its case opening (the case drawn half see-through): a connector that
    faces the wrong way shows its back shell instead of its mouth (laptop i7, desktop i13 mouse)."""
    from PIL import Image

    from . import mech

    feats = [f for f in spec.fidelity.must_match if f.kind in ("port", "slot", "card", "card_slot")
             and f.view in mech.VIEW_AXES and f.implement != "none"][:MAX_ACTUATOR_TILES]
    if not feats:
        return None
    st = Stage(workspace, spec, workspace / "build" / "rea", size=(700, 700))
    tiles = []
    try:
        if dark:
            _cinema_frame(st, spec)
            _cinema_setup(st)
        st.xray(True, 0.25)
        for f in feats:
            origin, inward = mech.feature_ray(spec, f, 0.0)
            o, d = np.asarray(origin, float), np.asarray(inward, float)
            up = st.up if abs(float(d @ st.up)) < 0.9 else -st.front
            st.plotter.camera_position = [tuple(o - d * 45), tuple(o + d * 6), tuple(up)]
            st.plotter.camera.view_angle = 30
            img = Image.fromarray(st.snap())
            _tile_label(img, f"{f.id}: looking in through the opening", dark)
            tiles.append(img)
        st.xray(False)
    finally:
        st.close()
    return _sheet(tiles, "ports", out_dir, dark)


def actuator_stills(workspace: Path, spec: Spec, out_dir: Path, dark: bool = False) -> Path | None:
    """One cutaway close-up per actuator (shells hidden): the case part and the switch/encoder it works."""
    from PIL import Image

    if not spec.actuators:
        return None
    st = Stage(workspace, spec, workspace / "build" / "rea", size=(700, 700))
    tiles = []
    try:
        if dark:
            _cinema_frame(st, spec)
            _cinema_setup(st)
        views = _sample_actuators(_actuator_views(st, workspace, spec))
        for a, body, tgt, inward in views:
            for pid, p in st.parts.items():
                hide = (p.kind == "enclosure" or (p.kind == "purchased" and pid != a.target.part)) and pid != a.case_part
                st.place(pid, visible=not hide)
            _actuator_camera(st, body, tgt, inward, a.kind)
            # half see-through case part, so the switch or encoder it works shows behind a knob or keycap
            st.xray(True, 0.5, keep=tuple(pid for pid in st.parts if pid != a.case_part))
            img = Image.fromarray(st.snap())
            st.xray(False, keep=tuple(pid for pid in st.parts if pid != a.case_part))
            _tile_label(img, f"{a.id}: {a.kind} -> {a.target.ref or a.target.part}", dark)
            tiles.append(img)
    finally:
        st.close()
    if not tiles:
        return None
    return _sheet(tiles, "actuators", out_dir, dark)


def comparisons(workspace: Path, spec: Spec, out_dir: Path) -> list[Path]:
    from PIL import Image, ImageDraw

    imgs = [workspace / p for p in spec.inputs.get("images", []) if (workspace / p).exists()]
    if not imgs:
        imgs = sorted((workspace / "inputs").glob("*.[pj][np]g"))
    out = []
    for name in ("front", "rear", "iso"):
        render = out_dir / f"render-{name}.png"
        if not render.exists() or not imgs:
            continue
        # `inputs.views` names the photo for each side; tablet i1 compared its rear with the teardown photo.
        named = (spec.inputs.get("views") or {}).get(name)
        pick = workspace / named if named and (workspace / named).exists() else (
            imgs[0] if name != "rear" or len(imgs) < 2 else imgs[1])
        ref = Image.open(pick).convert("RGB")
        r = Image.open(render).convert("RGB")
        h = 700
        ref = ref.resize((int(ref.width * h / ref.height), h))
        r = r.resize((int(r.width * h / r.height), h))
        canvas = Image.new("RGB", (ref.width + r.width + 30, h + 50), "white")
        canvas.paste(ref, (10, 40))
        canvas.paste(r, (ref.width + 20, 40))
        dr = ImageDraw.Draw(canvas)
        dr.text((12, 12), "input photo", fill="black")
        dr.text((ref.width + 22, 12), f"rea-hardware build ({name})", fill="black")
        p = out_dir / f"compare-{name}.png"
        canvas.save(p)
        out.append(p)
    return out


def _ease(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


def _board_list(workspace: Path, spec: Spec) -> list[tuple[str, object, np.ndarray | None, str]]:
    """[(part id, project, world transform, label)] for every board with a KiCad project."""
    ids = [b.id for b in spec.sub_boards]
    projects = kicad.find_projects(workspace, spec.product.slug, ids)
    out = []
    if "main" in projects:
        out.append(("pcba", projects["main"], None, "main board"))
    for sb in spec.sub_boards:
        if sb.id in projects:
            out.append((f"pcba:{sb.id}", projects[sb.id], mech.board_transform(sb), sb.name or sb.id))
    return out


SKIN_COLOR = "#d7a98c"


def _wrap_band(st, spec, part, writer, fps: int, title) -> bool:
    """The band chapter of a wrist band: a wrist appears under the puck and the band wraps round it from the frame
    (both ways) until it closes, as it is worn (owner reference video). False if no wrist fit is possible."""
    fit = mech.band_wrist(spec, st.parts)
    if fit is None:
        return False
    centre, axis, r, n_s = fit
    mesh = part.mesh
    width = float(np.ptp((mesh.vertices - centre) @ axis))
    wrist = trimesh.creation.cylinder(radius=r - 0.2, height=max(width, 10.0) * 3.0, sections=96)
    wrist.apply_transform(trimesh.geometry.align_vectors([0, 0, 1], axis))
    wrist.apply_translation(centre)
    st.wrist_actor = st._add(wrist, _hex(SKIN_COLOR), opacity=0.35)
    w = np.cross(axis, n_s)
    v = mesh.triangles_center - centre
    ang = np.abs(np.arctan2(v @ w, v @ -n_s))  # 0 under the puck, pi on the far side of the wrist
    lo, hi = wrist.bounds
    lo, hi = np.minimum(lo, mesh.bounds[0]), np.maximum(hi, mesh.bounds[1])
    title(f"band - wraps round a {spec.band.wrist_mm:.0f} mm wrist and hooks itself back onto the frame")
    for a in st.actors.get(part.id, []):
        a.SetVisibility(False)
    tmp = None
    n = int(1.8 * fps)
    for k in range(n + 1):
        t = _ease(k / max(n, 1))
        mask = ang <= np.pi * t + 1e-6
        if tmp is not None:
            st.plotter.remove_actor(tmp)
            tmp = None
        if mask.any():
            sub = mesh.submesh([np.nonzero(mask)[0]], append=True)
            tmp = st._add(sub, _hex(part.color))
        st.frame(lo, hi, 35.0, 20.0, margin=1.4)
        writer.append_data(st.snap())
    if tmp is not None:
        st.plotter.remove_actor(tmp)
    st.place(part.id, (0.0, 0.0, 0.0), True)
    return True


def _board_camera(st, lo, hi, face: np.ndarray, sweep: float) -> None:
    """Look at a board from the face being populated, ~35 deg off its normal, slowly swinging round."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    c = (lo + hi) / 2
    r = max(float(np.linalg.norm(hi - lo)) / 2, 5.0)
    u = np.cross(face, [0.0, 0, 1]) if abs(face[2]) < 0.9 else np.cross(face, [1.0, 0, 0])
    u /= np.linalg.norm(u)
    v = np.cross(face, u)
    a = math.radians(20 + 25 * sweep)
    d = face * math.cos(math.radians(35)) + math.sin(math.radians(35)) * (math.cos(a) * v + math.sin(a) * u)
    d /= np.linalg.norm(d)
    up = st.up if abs(float(d @ st.up)) < 0.9 else -st.front
    st.plotter.camera_position = [tuple(c + d * r / math.tan(math.radians(15)) * 1.15), tuple(c), tuple(up)]
    st.plotter.camera.view_angle = 30


def video_style(workspace: Path) -> str:
    """`classic` unless the workspace asks for another (rea/video.yaml, written from the example's video_style)."""
    f = Path(workspace) / "rea" / "video.yaml"
    try:
        import yaml

        return str((yaml.safe_load(f.read_text()) or {}).get("style", "classic"))
    except OSError:
        return "classic"


def build_video(workspace: Path, out: Path | None = None, fps: int = 30, move_s: float = 1.6, hold_s: float = 0.4,
                orbit_s: float = 6.0, size=(W, H), style: str | None = None) -> Path:
    """Chaptered build film:
    1. one chapter per PCB: bare board, then component groups populating (camera on that board);
    2. assembly in spec order, the camera framing the moving part and its seat (small parts fill the frame);
    3. an orbit of the finished product."""
    import imageio.v2 as imageio

    workspace = Path(workspace)
    spec = load_spec(workspace)
    build = workspace / "build" / "rea"
    out = out or workspace / "docs" / "build-video.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    st = Stage(workspace, spec, build, size=size)
    writer = imageio.get_writer(out, fps=fps, codec="libx264", quality=8, macro_block_size=8)
    title_actor = None

    def title(text: str) -> None:
        nonlocal title_actor
        if title_actor is not None:
            st.plotter.remove_actor(title_actor)
        title_actor = st.plotter.add_text(text, position="upper_left", font_size=14, color="#202020")

    def frames(n: int):
        for _ in range(max(n, 1)):
            writer.append_data(st.snap())

    all_parts = list(st.actors)
    try:
        if (style or video_style(workspace)) == "cinema":
            _cinema_video(st, spec, workspace, build, writer, fps, size)
            return out
        # ---- 1. PCB chapters
        for pid in all_parts:
            st.place(pid, visible=False)
        for pid, project, world, label in _board_list(workspace, spec):
            try:
                stages = board_build_stages(project, build, pid.replace(":", "_"), world)
            except Exception:  # noqa: BLE001 - a board that cannot be staged is shown whole later
                stages = []
            if not stages:
                continue
            actors = [(lbl, st.add_meshes(m), sd) for lbl, m, sd in stages]
            lo = np.min([m.bounds[0] for _, ms, _ in stages for m, _ in ms], axis=0)
            hi = np.max([m.bounds[1] for _, ms, _ in stages for m, _ in ms], axis=0)
            n_parts = sum(int("".join(c for c in lbl.split("(")[-1] if c.isdigit()) or 0) for lbl, _, _ in stages[1:])
            normal = board_normal(world)
            for k, (lbl, acts, sd) in enumerate(actors):
                title(f"{label}: {lbl}" if k else f"{label}: {lbl}  ({n_parts} parts)")
                off = np.zeros(3) if k == 0 else placement_offset(world, sd, 18.0)
                n = int((0.9 if k == 0 else 1.0) * fps)
                for i in range(n + 1):
                    t = _ease(i / max(n, 1))
                    for a in acts:
                        a.SetVisibility(True)
                        a.SetPosition(*(off * (1 - t)))
                    _board_camera(st, lo, hi, normal if sd == "top" else -normal, (k + t) / len(actors))
                    writer.append_data(st.snap())
                frames(int(0.3 * fps))
            for _, acts, _ in actors:
                for a in acts:
                    a.SetVisibility(False)

        if (style or video_style(workspace)) == "line":
            _line_video(st, spec, writer, fps, title, frames, move_s, hold_s, orbit_s)
            return out
        # ---- 2. assembly, camera on the moving part
        steps = [s_ for s_ in spec.assembly if s_.part in st.actors]
        for s_ in steps:
            st.place(s_.part, visible=False)
        installed: list[str] = []
        for i, step in enumerate(steps):
            d = np.asarray(step.direction, float)
            d = d / (np.linalg.norm(d) or 1)
            part = st.parts.get(step.part) if step.part in st.parts else None
            travel = max(step.travel_mm, 15.0) if i else 0.0
            note = (step.note[:70] + "...") if len(step.note) > 73 else step.note
            title(f"{i + 1}/{len(steps)}  {step.part.replace('_', ' ').replace(':', ': ')}" + (f" - {note}" if note else ""))
            if part is not None:
                lo, hi = part.mesh.bounds
            else:
                lo, hi = st.center - st.radius, st.center + st.radius
            if spec.band is not None and step.part == spec.band.band_part and part is not None:
                if _wrap_band(st, spec, part, writer, fps, title):
                    installed.append(step.part)
                    frames(int(hold_s * fps))
                    continue
            if part is not None and part.role == "strap":
                # A band slides into its lugs: frame where band and body meet (the lug), not the whole band loop.
                body = [p.mesh.bounds for p in st.parts.values() if p.kind == "enclosure" and p.role == "shell"]
                if body:
                    blo, bhi = np.min([b[0] for b in body], axis=0), np.max([b[1] for b in body], axis=0)
                    ilo, ihi = np.maximum(lo, blo), np.minimum(hi, bhi)
                    if np.all(ihi > ilo):
                        lo, hi = ilo - 3, ihi + 3
            start_lo, start_hi = lo - d * travel, hi - d * travel
            flo, fhi = np.minimum(lo, start_lo), np.maximum(hi, start_hi)
            below = float(d @ st.up) > 0.5  # travelling up into its seat: show it from below
            n = int(move_s * fps) if travel else int(0.8 * fps)
            for k in range(n + 1):
                t = _ease(k / max(n, 1))
                st.place(step.part, tuple(-d * travel * (1 - t)), True)
                st.frame(flo, fhi, 150.0 if below else 30.0, -18 if below else 22, margin=1.7)
                writer.append_data(st.snap())
            installed.append(step.part)
            frames(int(hold_s * fps))
            # Cables whose two ends are now in place: drawn on, connector to connector, camera on the route.
            for c in spec.cables:
                if c.id in st.cable_shown or c.kind == "direct" or not {c.a.part, c.b.part} <= set(installed):
                    continue
                try:
                    full = mech.cable_points(st.conns, spec, c, 0.0)
                except LookupError:
                    continue
                desc = (f"{c.pins}-pin {c.pitch_mm} mm {c.kind.upper()}" if c.kind in ("ffc", "fpc")
                        else f"{c.pins}-wire {c.kind}")
                title(f"cable {c.id}: {c.a.part} {c.a.connector} -> {c.b.part} {c.b.connector}  ({desc}, "
                      f"{c.length_mm:.0f} mm)")
                # A cable that crosses a hinge is shown with the lid open: closed, the lid covers its route.
                moving = {p for a in spec.articulations for p in a.parts}
                hinged = bool(moving & ({c.a.part, c.b.part} | {w.follows for w in c.route}))
                pose_f = 1.0 if hinged else 0.0
                if hinged:
                    st.pose(1.0, refit=False)
                    full = mech.cable_points(st.conns, spec, c, 1.0)
                lo_c, hi_c = full.min(axis=0) - 4, full.max(axis=0) + 4
                st.xray(True, keep=(c.a.part, c.b.part))
                n = int(1.4 * fps)
                for k in range(n + 1):
                    st.cable(c.id, pose_f, drawn=_ease(k / n))
                    st.frame(lo_c, hi_c, 25, -50 if below and not hinged else 50, margin=1.5)
                    writer.append_data(st.snap())
                frames(int(0.5 * fps))
                st.xray(False)
                if hinged:
                    st.pose(0.0, refit=False)
                    st.cable(c.id, 0.0)

        # ---- 3. finished product (hinged products open into their use pose first)
        if getattr(st, "wrist_actor", None) is not None:  # the wrist was for the band chapter only
            st.wrist_actor.SetVisibility(False)
        title("assembled - every part collision-checked seated and along its insertion path")
        # Press test: every button pushes its real travel onto its switch, every crown turns on its shaft.
        for a, body, tgt, inward in _actuator_views(st, workspace, spec):
            acts = st.actors.get(a.case_part, [])
            st.xray(True, keep=(a.case_part,))
            n = int(1.6 * fps)
            if a.kind in ("push", "slide"):
                title(f"press test {a.id}: {a.case_part.replace('_', ' ')} -> {a.target.ref or a.target.part} "
                      f"({a.travel_mm} mm travel)")
                for k in range(n + 1):
                    t = math.sin(math.pi * k / n)  # in and back out
                    for ac in acts:
                        ac.SetPosition(*(inward * a.travel_mm * t))
                    _actuator_camera(st, body, tgt, inward, a.kind)
                    writer.append_data(st.snap())
                for ac in acts:
                    ac.SetPosition(0, 0, 0)
            elif a.kind == "rotate":
                title(f"turn test {a.id}: {a.case_part.replace('_', ' ')} on the {a.target.ref or a.target.part} shaft")
                c = body.centroid
                for k in range(n + 1):
                    rot = trimesh.transformations.rotation_matrix(2 * math.pi * k / n, inward, c)
                    for ac in acts:
                        ac.user_matrix = rot
                    _actuator_camera(st, body, tgt, inward, a.kind)
                    writer.append_data(st.snap())
                for ac in acts:
                    ac.user_matrix = np.eye(4)
            st.xray(False)
        # Every edge port and side control, close up, so you can see it is reachable.
        # Ports always; switches only when there are a few (a keyboard's 60 keys are not 60 close-ups).
        switches = [f for f in spec.fidelity.must_match if f.kind == "switch"]
        closeups = [f for f in spec.fidelity.must_match
                    if (f.kind == "port" or (f.kind == "switch" and len(switches) <= 6))
                    and f.center_mm is not None and f.view != "any" and f.pose != "open"]
        straps = [pid for pid, p in st.parts.items() if p.role == "strap"]
        for pid in straps:  # a band crosses the back and the lug edges: it would hide the port it passes over
            st.place(pid, visible=False)
        for f in closeups:
            origin, direction = mech.feature_ray(spec, f, 0.0)
            title(f"{f.view} edge: {f.name}")
            size = max((f.size_mm or [10, 10])[:2] + [8.0])
            for _ in range(int(1.2 * fps)):
                st.look_at(origin, -np.asarray(direction, float), size * 6)
                writer.append_data(st.snap())
        for pid in straps:
            st.place(pid, visible=True)
        if spec.articulations:
            st.pose(1.0)
            open_center, open_radius = st.center, st.radius
            st.pose(0.0, refit=False)
            st.center, st.radius = open_center, open_radius
            arts = ", ".join(f"{a.id} {a.open_deg:.0f} deg on {' + '.join(a.hinge_parts) or 'hinge'}"
                             for a in spec.articulations)
            # Open, close, open: the swing (and every cable that crosses the hinge) is checked at 24 angles.
            for a0, a1, label in ((0, 1, "opening"), (1, 0, "closing"), (0, 1, "opening")):
                title(f"{label}: {arts}")
                n = int(1.4 * fps)
                for k in range(n + 1):
                    f_ = a0 + (a1 - a0) * _ease(k / n)
                    st.pose(f_, refit=False)
                    st.cables(f_)
                    st.camera(35, 20, 1.15)
                    writer.append_data(st.snap())
                frames(int(0.3 * fps))
            title("assembled - every part collision-checked seated and along its insertion path")
        n = int(orbit_s * fps)
        for k in range(n):
            st.camera(30 + 360.0 * k / n, 18 + 8 * math.sin(2 * math.pi * k / n), 1.2)
            writer.append_data(st.snap())
    finally:
        writer.close()
        st.close()
    return out


def _unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    return v / (np.linalg.norm(v) or 1.0)


def _bounds_of(parts) -> tuple[np.ndarray, np.ndarray]:
    lo = np.min([p.mesh.bounds[0] for p in parts.values()], axis=0)
    hi = np.max([p.mesh.bounds[1] for p in parts.values()], axis=0)
    return lo, hi


def _line_video(st, spec, writer, fps: int, title, frames, move_s: float, hold_s: float, orbit_s: float) -> None:
    """The "line" build film (owner feedback, laptop i12): the product rests on a table and the camera stays put.
    Parts that go in from underneath are fitted with the product turned over on the table, as on a real line;
    it turns back for the rest, the hinge opens, and the film ends on an orbit. The part being fitted is tinted."""
    table_up = _unit(spec.view.front)  # the face that looks up when the product lies on a table
    user = -_unit(spec.view.up)        # the user sits at the bottom of the front view
    st.up, st.front = table_up, user
    st.right = np.cross(st.up, st.front)
    lo, hi = _bounds_of(st.parts)
    centre = (lo + hi) / 2
    olo, ohi = _bounds_of(mech.posed(st.parts, spec, 1.0)) if spec.articulations else (lo, hi)
    span = float(np.linalg.norm(ohi - olo))
    st.table(float(np.min([lo @ table_up, hi @ table_up])), centre, span * 3)
    half_h = abs(float((hi - lo) @ table_up)) / 2
    half_d = float(np.linalg.norm([(hi - lo) @ table_up, (hi - lo) @ user])) / 2

    def cam(open_pose: bool = False, margin: float = 0.72) -> None:
        a, b = (olo, ohi) if open_pose else (lo, hi)
        st.frame(a, b, 0.0, 38.0, margin=margin)  # the base fills most of the frame width

    def turn(to_flipped: bool) -> None:
        title("turning it over on the table" if to_flipped else "turning it back over")
        n = int(1.6 * fps)
        for k in range(n + 1):
            t = _ease(k / n)
            ang = math.pi * (t if to_flipped else 1 - t)
            lift = (half_d - half_h) * math.sin(math.pi * t)
            R = trimesh.transformations.rotation_matrix(ang, st.right, centre)
            R[:3, 3] += lift * table_up
            st.set_global(R)
            cam(margin=0.72 + 0.5 * math.sin(math.pi * t))  # pull back while it lifts and turns
            writer.append_data(st.snap())
        frames(int(0.3 * fps))

    steps = [s_ for s_ in spec.assembly if s_.part in st.actors]
    for s_ in steps:
        st.place(s_.part, visible=False)
    installed: list[str] = []
    flipped = False
    for i, step in enumerate(steps):
        d = _unit(step.direction) if any(step.direction) else -table_up
        from_below = bool(float(d @ table_up) > 0.5) and i > 0
        if from_below != flipped:
            turn(from_below)
            flipped = from_below
        note = (step.note[:70] + "...") if len(step.note) > 73 else step.note
        title(f"{i + 1}/{len(steps)}  {step.part.replace('_', ' ').replace(':', ': ')}" + (f" - {note}" if note else ""))
        travel = max(step.travel_mm, 15.0) * 2.5 if i else 0.0  # drop in from well above, in plain view
        st.highlight(step.part, True)
        n = int(move_s * fps) if travel else int(0.8 * fps)
        for k in range(n + 1):
            t = _ease(k / max(n, 1))
            st.place(step.part, tuple(-d * travel * (1 - t)), True)
            cam()
            writer.append_data(st.snap())
        frames(int(hold_s * fps))
        st.highlight(step.part, False)
        installed.append(step.part)
        for c in spec.cables:
            if c.id in st.cable_shown or c.kind == "direct" or not {c.a.part, c.b.part} <= set(installed):
                continue
            moving = {p for a in spec.articulations for p in a.parts}
            hinged = bool(moving & ({c.a.part, c.b.part} | {w.follows for w in c.route}))
            desc = (f"{c.pins}-pin {c.pitch_mm} mm {c.kind.upper()}" if c.kind in ("ffc", "fpc")
                    else f"{c.pins}-wire {c.kind}")
            title(f"cable {c.id}: {c.a.part} {c.a.connector} -> {c.b.part} {c.b.connector}  ({desc}, "
                  f"{c.length_mm:.0f} mm)")
            if hinged:
                st.pose(1.0, refit=False)
            n = int(1.2 * fps)
            for k in range(n + 1):
                if st.cable(c.id, 1.0 if hinged else 0.0, drawn=_ease(k / n)) is None:
                    break
                for a in st.cable_actors.get(c.id, []):
                    a.GetProperty().SetColor(0.93, 0.48, 0.12)
                cam(hinged)
                writer.append_data(st.snap())
            frames(int(0.4 * fps))
            if hinged:
                st.pose(0.0, refit=False)
            st.cable(c.id, 0.0)
    if flipped:
        turn(False)

    # Finished: it sits on the table, the hinge opens, every edge port close up, then an orbit.
    if spec.articulations:
        arts = ", ".join(f"{a.id} {a.open_deg:.0f} deg" for a in spec.articulations)
        title(f"opening: {arts}")
        n = int(1.8 * fps)
        for k in range(n + 1):
            f_ = _ease(k / n)
            st.pose(f_, refit=False)
            st.cables(f_)
            st.frame(lo + (olo - lo) * f_, hi + (ohi - hi) * f_, 0.0, 38.0 - 14.0 * f_, margin=0.72 + 0.1 * f_)
            writer.append_data(st.snap())
        frames(int(0.4 * fps))
    for f in [f for f in spec.fidelity.must_match if f.kind == "port" and f.center_mm is not None
              and f.view != "any" and f.pose != "open"]:
        origin, direction = mech.feature_ray(spec, f, 0.0)
        title(f"{f.view} edge: {f.name}")
        size = max((f.size_mm or [10, 10])[:2] + [8.0])
        for _ in range(int(1.2 * fps)):
            st.look_at(origin, -np.asarray(direction, float), size * 6, tilt=0.12)
            writer.append_data(st.snap())
    title("assembled - every part collision-checked seated and along its insertion path")
    c_open = (olo + ohi) / 2
    n = int(orbit_s * fps)
    for k in range(n):
        st._eye(c_open, float(np.linalg.norm(ohi - olo)) / 2 / math.tan(math.radians(15)) * 0.82,
                360.0 * k / n, 24.0)
        writer.append_data(st.snap())


# ----------------------------------------------------------------------------- cinema film

CINE_FONT = ("/usr/share/fonts/truetype/ubuntu/Ubuntu-L.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-ExtraLight.ttf")
CINE_FONT_TITLE = ("/usr/share/fonts/truetype/ubuntu/Ubuntu-M.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
_CAPTIONS = (  # (pattern on part id/description, caption); first match per layer group, in stack order
    (r"batter|cell", "Battery"),
    (r"cm5|compute module", "Compute Module 5"),
    (r"^pcba$|carrier|main board", "Carrier board"),
    (r"usb", "USB-C"),
    (r"speaker", "Stereo speakers"),
    (r"keyboard", "Keyboard"),
    (r"trackpad", "Trackpad"),
    (r"display_panel|display panel|lcd|oled", "Display"),
)


def _font(paths, size):
    from PIL import ImageFont

    for p_ in paths:
        if Path(p_).exists():
            return ImageFont.truetype(p_, size)
    return ImageFont.load_default()


def _smooth(t: float) -> float:
    """Ease-in-out (quintic smootherstep): no visible start or stop."""
    t = min(max(t, 0.0), 1.0)
    return t * t * t * (t * (t * 6 - 15) + 10)


class _Film:
    """Frames out through captions and fades; captions are typeset with PIL so they can fade."""

    def __init__(self, writer, size):
        self.writer, self.size = writer, size
        self.caption: tuple[str, str] | None = None
        self.cap_alpha = 0.0
        self.fade = 1.0  # 1 = full picture, 0 = black
        self.f_big, self.f_small = _font(CINE_FONT_TITLE, int(size[1] * 0.052)), _font(CINE_FONT, int(size[1] * 0.03))

    def put(self, img: np.ndarray) -> None:
        from PIL import Image, ImageDraw

        if self.caption and self.cap_alpha > 0.01:
            im = Image.fromarray(img).convert("RGBA")
            layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(layer)
            a = int(255 * self.cap_alpha)
            x, y = int(self.size[0] * 0.065), int(self.size[1] * 0.80)
            title, sub = self.caption
            d.text((x, y), title, font=self.f_big, fill=(245, 245, 247, a))
            if sub:
                d.text((x, y + int(self.size[1] * 0.07)), sub, font=self.f_small, fill=(170, 170, 176, a))
            img = np.asarray(Image.alpha_composite(im, layer).convert("RGB"))
        if self.fade < 0.999:
            img = (img.astype(np.float32) * self.fade).astype(np.uint8)
        self.writer.append_data(img)


def _cinema_setup(st) -> None:
    pv = st.pv
    p = st.plotter
    p.set_background("#050506", top="#2b2b30")
    p.remove_all_lights()
    up, user = st.up, st.front
    right = np.cross(up, user)
    for d, inten, col in ((-0.5 * right + 0.9 * up + 0.7 * user, 0.55, "#fff4e6"),   # key, warm, high front-left
                          (0.8 * right + 0.4 * up + 0.6 * user, 0.22, "#e6eeff"),    # fill, cool, low
                          (0.9 * right + 0.6 * up - 0.8 * user, 0.5, "#ffffff"),     # rim, back-right
                          (-0.9 * right + 0.6 * up - 0.8 * user, 0.5, "#ffffff"),    # rim, back-left
                          (-0.8 * up + 0.3 * user, 0.1, "#ffffff")):                  # bounce from below
        lt = pv.Light(position=tuple(d), focal_point=(0, 0, 0), intensity=inten, color=col, light_type="scene light")
        lt.positional = False
        p.add_light(lt)
    for acts in st.actors.values():
        for a in acts:
            pr = a.GetProperty()
            pr.SetSpecular(0.45)
            pr.SetSpecularPower(40)
            pr.SetAmbient(0.06)
    try:
        # contact darkening where parts meet. Bias 1 mm (was 0.4): laptop i12's palm rest sits 0.1 mm under the
        # keyboard and trackpad tops, and its occlusion flickered with every camera move (3759 px in the probe, v121)
        p.enable_ssao(radius=6, bias=1.0, kernel_size=64, blur=True)
    except Exception:  # noqa: BLE001 - an older VTK without SSAO still renders
        pass


def _stem(pid: str, kind: str) -> str:
    """Parts of one kind share a layer: battery_cell_1..4, speaker_left/right, every board and the compute module."""
    if kind == "pcba" or re.search(r"cm\d|compute.?module|som\b", pid, re.I):
        return "boards"
    return re.sub(r"([_:]?(left|right|front|rear|top|bottom|module|\d+))+$", "", pid) or pid


def _inside_hides(st, base: list[list[str]], up) -> tuple[list[str], list[str]]:
    """Parts to hide for the inside still seen from above, and for the one seen from below. The laptop lists its top
    deck first and its bottom cover last, so hiding the first and the last layer opened it. Retro i7 lists its rear tray
    first and lies screen-up, so that hid the bottom and the camera above still saw the closed front (v107). When the
    first layer is not the top one, hide every layer above the board's middle (from above) or below it (from below)."""
    if not base:
        return [], []
    up = np.asarray(up, float)

    def mid(pids):
        zs = [float(np.dot(st.parts[p].mesh.bounds.mean(axis=0), up)) for p in pids if p in st.parts]
        return float(np.mean(zs)) if zs else 0.0

    mids = [mid(layer) for layer in base]
    if len(base) < 2 or mids[0] >= max(mids) - 1e-6:
        return base[0], base[-1] if len(base) > 1 else []
    boards = [p for p in st.parts if st.parts[p].kind == "pcba"]
    level = mid(boards) if boards else float(np.median(mids))
    above = [p for layer, m in zip(base, mids, strict=True) if m > level + 1e-6 for p in layer]
    below = [p for layer, m in zip(base, mids, strict=True) if m < level - 1e-6 for p in layer
             if st.parts.get(p) is None or st.parts[p].kind != "purchased"]
    return above, below


def _cinema_frame(st, spec) -> np.ndarray:
    """The studio frame: how the product rests on its table and where the viewer stands (film.frame: a first guess
    that the film critic can change in rea/film.yaml). Returns the table normal."""
    ws = getattr(st, "workspace", None)
    direction = film.load_direction(ws) if ws is not None else {}
    table_up, facing, why = film.frame(spec, st.parts, direction)
    st.up, st.front = table_up, facing
    st.right = np.cross(st.up, st.front)
    st.frame_why = why
    return table_up


def _film_plan(st, spec, table_up) -> film.Plan:
    ws = getattr(st, "workspace", None)
    parts = {pid: st.parts[pid] for pid in st.actors if pid in st.parts}
    p = film.plan(spec, parts, table_up, film.load_direction(ws) if ws is not None else {}, stem=_stem)
    p.rot = {pid: tf[:3, :3] for pid, tf in film._pose_tfs(spec, 1.0).items()}
    return p


def _apply_offsets(st, offs: dict) -> None:
    for pid, off in offs.items():
        for a in st.actors.get(pid, []):
            a.SetPosition(*np.asarray(off, float))


def _studio_cable(st, cid: str, fraction: float, drawn: float = 1.0) -> None:
    """A cable drawn under the studio lights (added after the setup, so its material is set here)."""
    st.cable(cid, fraction, drawn)
    for a in st.cable_actors.get(cid, []):
        pr = a.GetProperty()
        pr.SetSpecular(0.45)
        pr.SetSpecularPower(40)
        pr.SetAmbient(0.06)


ZFIGHT_VIEWS = (("hero", 30.0, None), ("face", 0.0, 60.0), ("low", -25.0, 10.0))


def _zfight_probe(st, fit_at, out_dir: Path | None = None) -> list[dict]:
    """Z-fighting shows as pixels that change when the camera moves by a hair (tablet i2's cover glass and panel
    shared a plane and striped the screen). Render each view twice, 0.05 degrees apart, and count pixels that change
    a lot away from edges."""
    from scipy.ndimage import binary_dilation

    out = []
    for name, az, el in ZFIGHT_VIEWS:
        imgs = []
        for k in range(2):
            fit_at(az, el, k)  # k = 1: the camera moved by a hair
            imgs.append(st.snap().astype(np.int16))
        diff = np.abs(imgs[0] - imgs[1]).sum(axis=2)
        gray = imgs[0].mean(axis=2)
        gy, gx = np.gradient(gray)
        edge = binary_dilation(np.hypot(gx, gy) > 6, iterations=2)
        bad = (diff > 30) & ~edge
        out.append({"view": name, "px": int(bad.sum())})
        if out_dir is not None and bad.sum() > film.ZFIGHT_MAX_PX:  # where it flickers, in red over the frame
            from PIL import Image

            im = imgs[0].astype(np.uint8).copy()
            im[binary_dilation(bad, iterations=2)] = (255, 30, 30)
            Image.fromarray(im).save(out_dir / f"zfight-{name}.png")
    return out


def _cinema_video(st, spec, workspace: Path, build: Path, writer, fps: int, size) -> None:
    """Hero, explode, glide, board interlude, reassemble, hero (owner feedback on laptop i12's line film). v121: every
    part backs out along its own assembly direction (film.plan), the camera is fitted to what is on screen, and every
    frame's part offsets and camera go to build/rea/film-log.json for film.check and the film critic."""
    film_ = _Film(writer, size)
    direction = film.load_direction(workspace)
    table_up = _cinema_frame(st, spec)
    _cinema_setup(st)
    lens = 20.0  # degrees: a longer lens, less wide-angle distortion
    aspect = size[0] / size[1]
    flat = st.frame_why.startswith("a slab") and not spec.articulations
    hero_el = float(direction.get("hero_elevation", 30.0 if flat else 17.0))
    ex_el = float(direction.get("explode_elevation", 24.0 if flat else 16.0))
    log = {"version": 1, "size": list(size), "fps": fps, "pose": 1.0, "table_up": table_up.tolist(),
           "facing": st.front.tolist(), "why": st.frame_why, "direction": direction, "skip_phases": ["boards"],
           "frames": [], "zfight": []}
    phase = ""

    def eye(look, dist, az, el):
        st._eye(np.asarray(look, float), dist, az, el)
        st.plotter.camera.view_angle = lens

    def record():
        vis, off, opac = [], {}, {}
        for pid, acts in st.actors.items():
            a = acts[0]
            if not a.GetVisibility():
                continue
            vis.append(pid)
            p = a.GetPosition()
            if any(abs(x) > 1e-9 for x in p):
                off[pid] = [round(float(x), 4) for x in p]
            base_op = getattr(a, "_rea_film_op", None)
            if base_op:
                op = a.GetProperty().GetOpacity() / base_op
                if op < 0.999:
                    opac[pid] = round(op, 3)
        cam = st.plotter.camera
        log["frames"].append({"phase": phase, "visible": vis, "off": off, "opacity": opac,
                              "cam": {"pos": [float(x) for x in cam.position],
                                      "focal": [float(x) for x in cam.focal_point],
                                      "up": [float(x) for x in cam.up], "angle": float(cam.view_angle)}})

    def shoot(n, fn):
        for k in range(n):
            fn(k / max(n - 1, 1))
            film_.put(st.snap())
            record()

    pose = film._pose_tfs(spec, 1.0)
    V = {pid: film._sample_vertices(st.parts[pid].mesh, 80) for pid in st.actors if pid in st.parts}

    def points(offs, only=None):
        out = []
        for pid, v in V.items():
            if only is not None and pid not in only:
                continue
            tf = film._tf(pose.get(pid), offs.get(pid, (0, 0, 0)))
            out.append(v @ tf[:3, :3].T + tf[:3, 3])
        return np.vstack(out)

    def fit(pts, az, el, pad=1.1):
        return film.fit(pts, st.up, st.front, az, el, lens, aspect, pad)

    def lerp_eye(a, b, s, az, el):
        (ca, da), (cb, db) = a, b
        eye(ca + (cb - ca) * s, da + (db - da) * s, az, el)

    P = _film_plan(st, spec, table_up)
    zero = {pid: np.zeros(3) for pid in V}
    full = film.offsets(P, 1.0)
    for pid in st.actors:
        st.place(pid, visible=True)
    st.pose(1.0, refit=False)
    seated_pts = points(zero)
    size_mm = float(np.max(seated_pts.max(axis=0) - seated_pts.min(axis=0)))

    # 1. hero: the finished product, open, slow push-in
    phase = "hero"
    sub = (spec.product.summary or "").split(",")[0]
    if len(sub) > 64:
        sub = sub[:64].rsplit(" ", 1)[0]
    film_.caption = (spec.product.name, sub)

    def hero_in(t):
        e = _smooth(t)
        film_.fade = min(1.0, t * 4)
        film_.cap_alpha = _smooth((t - 0.2) / 0.3) * (1 - _smooth((t - 0.85) / 0.15))
        az, el = 38 - 12 * e, hero_el - 4 + 4 * e
        c, d = fit(seated_pts, az, el)
        eye(c, d * (1.16 - 0.12 * e), az, el)
    shoot(int(5.0 * fps), hero_in)
    film_.caption = None

    # 2. explode: every layer backs out along its own assembly axis, clearing the parts fitted before it
    phase = "explode"
    hero_end = fit(seated_pts, 26, hero_el)
    hero_end = (hero_end[0], hero_end[1] * 1.04)

    def explode(t):
        e = _smooth(t)
        offs = film.offsets(P, e)
        _apply_offsets(st, offs)
        az, el = 26 + 10 * e, hero_el + (ex_el - hero_el) * e
        now = fit(points(offs), az, el)
        lerp_eye(hero_end, now, min(1.0, e * 1.5), az, el)
    shoot(int(4.5 * fps), explode)

    # 3. a slow orbit round the hovering parts, a caption for each named layer in turn (bottom to top, then lid)
    phase = "glide"
    named, used = [], set()
    base_layers = sorted((ly for ly in P.layers if ly.group == "base"),
                         key=lambda ly: float(np.mean(points(full, set(ly.pids)) @ table_up)))
    lid_layers = [ly for ly in P.layers if ly.group == "lid"][:2]  # thin lid layers read edge-on: the display
    for ly in base_layers + lid_layers:
        text = " ".join(f"{pid} {getattr(next((pp for pp in spec.purchased if pp.id == pid), None), 'description', '')}"
                        for pid in ly.pids).lower()
        for pat, cap in _CAPTIONS:
            if cap not in used and re.search(pat, text):
                named.append(cap)
                used.add(cap)
                break

    def glide(t):
        e = _smooth(t)
        az, el = 36 - 76 * e, ex_el + 5 * math.sin(math.pi * e)
        c, d = fit(points(full), az, el)
        eye(c, d, az, el)
        film_.caption, film_.cap_alpha = None, 0.0
        if named:
            slot = 1.0 / len(named)
            k = min(int(t / slot), len(named) - 1)
            u = (t - k * slot) / slot
            film_.caption = (named[k], "")
            film_.cap_alpha = _smooth(u / 0.25) * (1 - _smooth((u - 0.75) / 0.25))
    shoot(int(max(9.0, 1.8 * len(named)) * fps), glide)
    film_.caption = None

    # 4. board interlude: the main board populating, under the same light
    boards = _board_list(workspace, spec)
    if boards:
        pid, project, world, label = boards[0]
        try:
            stages = board_build_stages(project, build, pid.replace(":", "_"), world)
        except Exception:  # noqa: BLE001
            stages = []
        if stages:
            phase = "boards"
            shoot(int(0.5 * fps), lambda t: setattr(film_, "fade", 1 - t))
            hidden = [a for acts in st.actors.values() for a in acts if a.GetVisibility()]
            for a in hidden:
                a.SetVisibility(False)
            acts = [(st.add_meshes(m), sd) for _, m, sd in stages]
            for al, _ in acts:
                for a in al:
                    a.GetProperty().SetSpecular(0.45)
            blo = np.min([m.bounds[0] for _, ms, _ in stages for m, _ in ms], axis=0)
            bhi = np.max([m.bounds[1] for _, ms, _ in stages for m, _ in ms], axis=0)
            bc = (blo + bhi) / 2
            b_pts = np.array([[x, y, z] for x in (blo[0], bhi[0]) for y in (blo[1], bhi[1]) for z in (blo[2], bhi[2])])
            # a light from the camera: the studio lights graze an upright board (desktop i18's rear carrier was
            # nearly black in v121, film critic P1)
            head = st.pv.Light(light_type="headlight", intensity=0.35)
            st.plotter.add_light(head)
            n_parts = sum(int("".join(ch for ch in lbl.split("(")[-1] if ch.isdigit()) or 0) for lbl, _, _ in stages[1:])
            normal = board_normal(world)
            film_.caption = (label[0].upper() + label[1:], f"{n_parts} parts, for {fab_house(spec)} assembly")
            n_groups = len(acts)
            # look at the face being populated (desktop i18's main board stands upright at the back: v120 filmed it
            # edge-on from above)
            b_az, b_el = film.view_from(normal, st.up, st.front, high=40.0, turn=0.0)

            def populate(t):
                film_.fade = min(1.0, t * 6)
                film_.cap_alpha = _smooth((t - 0.25) / 0.2) * (1 - _smooth((t - 0.88) / 0.12))
                for g, (al, sd) in enumerate(acts):
                    start = 0.08 + 0.55 * g / max(n_groups, 1)
                    u = 1.0 if g == 0 else _smooth((t - start) / 0.25)
                    off = (normal if sd == "top" else -normal) * 14.0 * (1 - u)
                    for a in al:
                        a.SetVisibility(g == 0 or t >= start)
                        a.SetPosition(*off)
                az_, el_ = b_az - 20 + 40 * _smooth(t), b_el - 8 * _smooth(t)
                c_, d_ = fit(b_pts, az_, el_, 0.98)  # the whole board, filling the frame (v121 cropped it)
                eye(c_, d_, az_, el_)
            shoot(int(7.0 * fps), populate)
            shoot(int(0.5 * fps), lambda t: setattr(film_, "fade", 1 - t))
            st.plotter.renderer.RemoveLight(head)
            for al, _ in acts:
                for a in al:
                    st.plotter.remove_actor(a)
            for a in hidden:
                a.SetVisibility(True)
            film_.caption = None

    # 5. reassemble in assembly order; the layers over the boards (a laptop's deck, a handheld's front) fade out
    # where they hover so each cable can draw on along its real route (owner: show how each ribbon and battery lead
    # connects), then fade back in and come down over them. Shells hide the cables in the end, as in the real product.
    phase = "settle"
    cable_ids = [c.id for c in spec.cables if c.kind != "direct"]
    covers = set(P.covers)
    cover_pids = {pid for i in covers for pid in P.layers[i].pids}
    rest = [i for i in P.moving() if i not in covers]
    side = P.side if P.side is not None else table_up
    # The covers fade where they hover (v121): lifting them on (half the product's size, as v98 lifted the deck)
    # carried laptop i12's deck up through the bottom of its open lid. Where they hover is clear of everything.
    c_az, c_el = film.view_from(side, st.up, st.front)

    def cover_fade(op):
        for pid in cover_pids:
            for a in st.actors.get(pid, []):
                pr = a.GetProperty()
                a._rea_film_op = getattr(a, "_rea_film_op", pr.GetOpacity())
                pr.SetOpacity(a._rea_film_op * op)
                a.SetVisibility(op > 0.02)

    open_ids = set(V) - cover_pids
    cable_view = fit(points(zero, open_ids), c_az, c_el, 1.12)

    def blend_eye(offs, op, az, el, k_open=1.0, pad_all=1.1):
        """The camera holds every solid part while the covers are solid and closes in on the open product as they
        fade (v121: retro's lifted front left the frame before it faded)."""
        w = _smooth((0.6 - op) / 0.6)
        a_ = fit(points(offs), az, el, pad_all)
        b_ = fit(points(offs, open_ids), az, el, 1.12)
        lerp_eye(a_, (b_[0], b_[1] * k_open), w, az, el)

    def settle(t):
        film_.fade = min(1.0, t * 8)
        es = film.settle(P, t, _smooth, rest)
        for i in covers:
            es[i] = 1.0 if not P.layers[i].anchor else 0.0
        lift_e = max([es[i] for i in rest], default=0.0)
        offs = film.offsets(P, es, lift_e)
        x = _smooth((t - 0.45) / 0.55)
        _apply_offsets(st, offs)
        cover_fade(1 - x)
        e = _smooth(t)
        blend_eye(offs, 1 - x, -40 + (c_az + 40) * e, ex_el + (c_el - ex_el) * e)
    shoot(int(5.0 * fps), settle)

    phase = "wire"
    film_.caption = ("Every connection", f"{len(cable_ids)} cables, routed inside the case" if cable_ids else "")

    def wire(t):
        film_.cap_alpha = _smooth(t / 0.15) * (1 - _smooth((t - 0.85) / 0.15))
        for k, cid in enumerate(cable_ids):
            start = 0.05 + 0.6 * k / max(len(cable_ids), 1)
            if t >= start:
                _studio_cable(st, cid, 1.0, 0.05 + 0.95 * _smooth((t - start) / 0.3))
        c, d = cable_view
        eye(c, d * (1 - 0.06 * _smooth(t)), c_az + 8 * _smooth(t), c_el)
    if cable_ids:
        shoot(int(max(4.0, 0.5 * len(cable_ids)) * fps), wire)
        for cid in cable_ids:
            _studio_cable(st, cid, 1.0)
    film_.caption = None

    phase = "close_up"
    order = [i for i in P.moving() if i in covers]

    def close_up(t):
        e = _smooth(t)
        es = [0.0] * len(P.layers)
        if order:
            sub_es = film.settle(P, t, _smooth, order)
            for i in order:
                es[i] = sub_es[i]
        offs = film.offsets(P, es, 0.0)
        _apply_offsets(st, offs)
        op = min(1.0, e * 2.5)
        cover_fade(op)
        blend_eye(offs, op, c_az + 8 + (32 - c_az - 8) * e, c_el + (hero_el - c_el) * e, k_open=0.94,
                  pad_all=1.1 * 1.04)
    shoot(int(4.5 * fps), close_up)
    _apply_offsets(st, zero)
    cover_fade(1.0)

    # 6. a slow orbit to the end card
    phase = "finale"
    film_.caption = (spec.product.name, f"Designed by CopperPilot. Made for {fab_house(spec)}.")

    def finale(t):
        e = _smooth(t)
        film_.cap_alpha = _smooth((t - 0.5) / 0.2)
        film_.fade = 1 - _smooth((t - 0.9) / 0.1)
        az, el = 32 - 64 * e, hero_el - 6 * e
        c, d = fit(seated_pts, az, el)
        eye(c, d * (1.04 - 0.06 * e), az, el)
    shoot(int(8.0 * fps), finale)

    # z-fight probe on the finished product (not part of the film)
    for cid in list(st.cable_actors):
        for a in st.cable_actors.pop(cid):
            st.plotter.remove_actor(a)

    def fit_at(az, el, k):
        el = hero_el if el is None else el
        c, d = fit(seated_pts, az, el)
        eye(c, d * (1 + 0.0005 * k), az + 0.05 * k, el + 0.03 * k)
    log["zfight"] = _zfight_probe(st, fit_at, Path(workspace) / "build" / "rea")
    out = Path(workspace) / film.FILM_LOG
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(log))


# ----------------------------------------------------------------------------- systems of modules


def module_colored_meshes(mws: Path) -> list[tuple[trimesh.Trimesh, tuple]]:
    """A built module's assembled look in its own frame: every board (KiCad colours) + enclosure + purchased."""
    spec = load_spec(mws)
    build = mws / "build" / "rea"
    out: list[tuple[trimesh.Trimesh, tuple]] = []
    for pid, project, world, _ in _board_list(mws, spec):
        try:
            out += pcba_color_meshes(mws, build, project, pid.replace(":", "_") if pid != "pcba" else "main", world)
        except Exception:  # noqa: BLE001
            pass
    parts, _ = mech.load_scene(mws, spec, build, require_pcba=False)
    parts = mech.posed(parts, spec, 1.0) if spec.articulations else parts
    for p in parts.values():
        if p.kind in ("enclosure", "purchased"):
            out.append((p.mesh, _hex(p.color) if p.color.startswith("#") else (0.3, 0.3, 0.32)))
            if p.decor is not None:
                out.append((p.decor, _hex(p.decor_color)))
    return out


class SystemStage(Stage):
    def __init__(self, workspace: Path, sys_, size=(W, H)):  # noqa: D107 - deliberately not calling Stage.__init__
        from . import system as S

        pv = _pv()
        self.pv = pv
        self.plotter = pv.Plotter(off_screen=True, window_size=list(size))
        self.plotter.set_background(BG)
        self.plotter.enable_anti_aliasing("ssaa")
        self.actors: dict[str, list] = {}
        if sys_.frame == "desk":  # Z up, user at -Y
            self.up, self.front, self.right = np.array([0.0, 0, 1]), np.array([0.0, -1, 0]), np.array([1.0, 0, 0])
        else:
            self.up, self.front, self.right = np.array([0.0, 1, 0]), np.array([0.0, 0, 1]), np.array([1.0, 0, 0])
        self.bounds: dict[str, tuple] = {}
        self.parts = {}
        self.sys_ = sys_
        self.workspace = workspace
        self._place_cache: dict = {}
        for m in sys_.modules:
            tf = S.placement(workspace, sys_, m, self._place_cache)
            if m.kind == "purchased":
                box = trimesh.creation.box(extents=m.envelope_mm)
                box.apply_translation(np.asarray(m.envelope_mm, float) / 2)
                meshes = [(box, _hex(m.color) if m.color.startswith("#") else (0.2, 0.2, 0.2))]
            else:
                try:
                    meshes = module_colored_meshes(workspace / "modules" / m.id)
                except Exception:  # noqa: BLE001
                    meshes = []
            placed = []
            for mesh, color in meshes:
                mm = mesh.copy()
                mm.apply_transform(tf)
                placed.append((mm, color))
            if not placed:
                continue
            self.actors[m.id] = [self._add(mm, c) for mm, c in placed]
            lo = np.min([mm.bounds[0] for mm, _ in placed], axis=0)
            hi = np.max([mm.bounds[1] for mm, _ in placed], axis=0)
            self.bounds[m.id] = (lo, hi)
        lo = np.min([b[0] for b in self.bounds.values()], axis=0)
        hi = np.max([b[1] for b in self.bounds.values()], axis=0)
        self.center = (lo + hi) / 2
        self.radius = float(np.linalg.norm(hi - lo)) / 2
        self.plotter.add_light(pv.Light(position=(1, 1, 2), light_type="camera light", intensity=0.35))


def _system_cable(st, c, drawn: float = 1.0):
    from . import system as S

    pts = mech.resample(S.route_for(st.workspace, st.sys_, c, st._place_cache), 2.0)
    if drawn < 1.0:
        pts = pts[: max(2, int(len(pts) * drawn))]
    mesh = mech.cable_mesh(pts, 4.0, flat=False)
    return pts, (st._add(mesh, _hex("#e8e6df")) if mesh is not None else None)


def _safe_eye(st, c, d: float, az: float, el: float, boxes: list, lens: float) -> None:
    """Camera at (az, el), ``d`` from ``c``, backed off along its ray until it is outside every module box (desktop
    i18's system film framed the small power supply from inside the computer, v121)."""
    for _ in range(40):
        st._eye(np.asarray(c, float), d, az, el)
        pos = np.asarray(st.plotter.camera.position, float)
        if not any(np.all(pos >= lo - 5) and np.all(pos <= hi + 5) for lo, hi in boxes):
            break
        d *= 1.08
    st.plotter.camera.view_angle = lens


def system_render(workspace: Path, sys_, fps: int = 30, size=(W, H)) -> dict:
    """System stills (+ comparisons) and the system-assembly video segment (dark studio like the module films, v121)."""
    import imageio.v2 as imageio

    workspace = Path(workspace)
    docs = workspace / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    dark = video_style(workspace) == "cinema"
    lens = 20.0 if dark else 30.0
    st = SystemStage(workspace, sys_, size=(1200, 1200))
    if dark:
        _cinema_setup(st)
    for c in getattr(sys_, "cables", []):
        try:
            _system_cable(st, c)
        except LookupError:
            pass
    for name, az, el in (("front", 0, 10), ("rear", 180, 10), ("iso", 35, 25)):
        st.camera(az, el, 1.0)
        st.snap(docs / f"render-{name}.png")
    for i, step in enumerate(sys_.assembly):
        d = np.asarray(step.direction, float)
        d = d / (np.linalg.norm(d) or 1)
        st.place(step.module, tuple(-d * (40 + 15 * i)))
    st.camera(35, 25, 1.6)
    st.snap(docs / "render-exploded.png")
    st.close()
    # Comparisons reuse the single-product helper through a duck-typed spec.
    from types import SimpleNamespace

    comparisons(workspace, SimpleNamespace(inputs=sys_.inputs), docs)

    seg = workspace / "build" / "rea" / "system-assembly.mp4"
    seg.parent.mkdir(parents=True, exist_ok=True)
    st = SystemStage(workspace, sys_, size=size)
    if dark:
        _cinema_setup(st)
    writer = imageio.get_writer(seg, fps=fps, codec="libx264", quality=8, macro_block_size=8)
    film_ = _Film(writer, size)
    aspect = size[0] / size[1]
    log = {"fps": fps, "size": list(size), "boxes": {k: [lo.tolist(), hi.tolist()] for k, (lo, hi) in st.bounds.items()},
           "frames": []}
    offs: dict[str, np.ndarray] = {}
    phase = ""

    def snap():
        film_.put(st.snap())
        cam = st.plotter.camera
        vis = [m for m, acts in st.actors.items() if acts and acts[0].GetVisibility()]
        log["frames"].append({"phase": phase, "visible": vis,
                              "off": {m: [float(x) for x in offs.get(m, np.zeros(3))] for m in vis},
                              "cam": {"pos": [float(x) for x in cam.position]}})

    def boxes(mods):
        return [(st.bounds[m][0] + offs.get(m, 0), st.bounds[m][1] + offs.get(m, 0)) for m in mods]

    def shot_of(pts, az, el, pad, mods):
        c, d = film.fit(np.asarray(pts, float), st.up, st.front, az, el, lens, aspect, pad)
        _safe_eye(st, c, d, az, el, boxes(mods), lens)

    def corners(lo, hi):
        return [[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]

    try:
        steps = [s for s in sys_.assembly if s.module in st.actors]
        for s in steps:
            st.place(s.module, visible=False)
        names = {m.id: m.name for m in sys_.modules}
        shown: list[str] = []
        for i, step in enumerate(steps):
            phase = f"system:{step.module}"
            d = np.asarray(step.direction, float)
            d = d / (np.linalg.norm(d) or 1)
            travel = max(step.travel_mm, 40.0) if i else 0.0
            film_.caption = (f"{i + 1}/{len(steps)}  {names.get(step.module, step.module)}", step.note[:80] if step.note else "")
            lo, hi = st.bounds[step.module]
            shown.append(step.module)
            # frame everything placed so far and the moving module's whole path: never a close-up from inside a module
            pts = [p for m in shown for p in corners(*st.bounds[m])] + corners(lo - d * travel, hi - d * travel)
            n = int(1.6 * fps) if travel else int(0.8 * fps)
            for k in range(n + 1):
                t = _ease(k / max(n, 1))
                film_.cap_alpha = min(1.0, k / max(n * 0.3, 1))
                offs[step.module] = -d * travel * (1 - t)
                st.place(step.module, tuple(offs[step.module]), True)
                shot_of(pts, 30, 22, 1.15, shown)
                snap()
            for _ in range(int(0.4 * fps)):
                snap()
        film_.caption = None
        names_ = {m.id: m.name for m in sys_.modules}
        for c in getattr(sys_, "cables", []):
            phase = f"cable:{c.id}" if getattr(c, "id", "") else "cable"
            film_.caption = (f"{names_.get(c.a.module, c.a.module)} to {names_.get(c.b.module, c.b.module)}",
                             f"{c.kind}, {c.length_mm / 1000:.1f} m")
            film_.cap_alpha = 1.0
            actor = None
            n = int(1.4 * fps)
            try:
                full, _a = _system_cable(st, c)
                st.plotter.remove_actor(_a)
            except LookupError:
                continue
            # Look from the side the ports face (rear ports are filmed from behind).
            from . import system as S

            nrm = sum(S.cable_end(st.workspace, sys_, e, st._place_cache)[1] for e in (c.a, c.b))
            az = math.degrees(math.atan2(float(nrm @ st.right), float(nrm @ st.front))) if np.linalg.norm(nrm) > 0.2 else 25
            pts = np.vstack([full.min(axis=0) - 30, full.max(axis=0) + 30])
            for k in range(n + 1):
                if actor is not None:
                    st.plotter.remove_actor(actor)
                _, actor = _system_cable(st, c, drawn=_ease(k / n))
                if actor is not None and dark:
                    actor.GetProperty().SetSpecular(0.45)
                shot_of(pts, az + 20, 40, 1.3, shown)
                snap()
            for _ in range(int(0.4 * fps)):
                snap()
        phase = "system:orbit"
        film_.caption = (sys_.product.name, "Every module built, checked and assembled. Designed by CopperPilot.")
        allpts = [p for m in shown for p in corners(*st.bounds[m])]
        n = int(6 * fps)
        for k in range(n):
            film_.cap_alpha = _smooth(k / max(n * 0.2, 1))
            film_.fade = 1 - _smooth((k / n - 0.9) / 0.1)
            shot_of(allpts, 30 + 360.0 * k / n, 18 + 8 * math.sin(2 * math.pi * k / n), 1.1, shown)
            snap()
    finally:
        writer.close()
        st.close()
        out = workspace / film.SYSTEM_FILM_LOG
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(log))
    return {"segment": str(seg)}


# ------------------------------------------------------------------------------------------------- cable geometry
# Real sizes and colours (owner feedback: one 3 mm orange tube per harness looked like a cartoon).
FFC_THICKNESS_MM = 0.12
FFC_STIFFENER_MM = (5.0, 0.3)  # length at each end, thickness
FFC_COLOR, FFC_STIFFENER_COLOR = "#e9dfc4", "#2f62b5"
WIRE_DIAMETER_MM = 1.0  # ~26 AWG with insulation; power leads 1.3 mm (~22 AWG)
WIRE_COLORS = ("#c62f2f", "#1c1c1c", "#e8e8e3", "#9a9a96", "#3f6fa8", "#c9a93a", "#4f8a5f", "#7a5a9a")
HOUSING_COLOR = "#f1ede2"
COAX_DIAMETER_MM, COAX_COLOR = 1.13, "#3a3a3a"


def smooth_path(pts: np.ndarray, iterations: int = 4) -> np.ndarray:
    """Chaikin corner cutting: rounded bends through the route's waypoints, endpoints kept (no sharp kinks)."""
    p = np.asarray(pts, float)
    if len(p) > 1:  # repeated waypoints make zero-length segments (undefined tangent: the strip fanned out)
        keep = np.r_[True, np.linalg.norm(np.diff(p, axis=0), axis=1) > 1e-6]
        p = p[keep]
    for _ in range(iterations):
        if len(p) < 3:
            break
        q = [p[0]]
        for a, b in zip(p[:-1], p[1:], strict=True):
            q += [0.75 * a + 0.25 * b, 0.25 * a + 0.75 * b]
        q.append(p[-1])
        p = np.array(q)
    return p


def _frames(p: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Tangent and two normals along a path, parallel-transported (no twisting)."""
    t = np.gradient(p, axis=0)
    t /= np.linalg.norm(t, axis=1, keepdims=True) + 1e-12
    ref = np.array([0.0, 0, 1]) if abs(t[0][2]) < 0.9 else np.array([0.0, 1, 0])
    n = [np.cross(ref, t[0])]
    n[0] /= np.linalg.norm(n[0])
    for i in range(1, len(p)):
        v = n[-1] - (n[-1] @ t[i]) * t[i]
        k = np.linalg.norm(v)
        n.append(v / k if k > 1e-6 else n[-1])
    n = np.array(n)
    return t, n, np.cross(t, n)


def tube_mesh(p: np.ndarray, radius: float, sections: int = 10) -> trimesh.Trimesh | None:
    """One continuous swept tube (shared rings, end caps): smooth-shaded, no per-segment ribs."""
    if len(p) < 2:
        return None
    _, n, b = _frames(p)
    ang = np.linspace(0, 2 * np.pi, sections, endpoint=False)
    ring = np.cos(ang)[None, :, None] * n[:, None, :] + np.sin(ang)[None, :, None] * b[:, None, :]
    verts = (p[:, None, :] + radius * ring).reshape(-1, 3)
    faces = []
    for i in range(len(p) - 1):
        for j in range(sections):
            a, c = i * sections + j, i * sections + (j + 1) % sections
            faces += [[a, c, a + sections], [c, c + sections, a + sections]]
    m = len(verts)
    verts = np.vstack([verts, p[0], p[-1]])
    for j in range(sections):
        faces.append([m, (j + 1) % sections, j])
        last = (len(p) - 1) * sections
        faces.append([m + 1, last + j, last + (j + 1) % sections])
    return trimesh.Trimesh(verts, np.array(faces), process=False)


def cable_width_axis(p: np.ndarray) -> np.ndarray:
    """One width axis for a whole flat cable, across its overall run (a ribbon cannot twist)."""
    run = np.asarray(p[-1], float) - np.asarray(p[0], float)
    if np.linalg.norm(run) < 1e-6:
        run = np.asarray(p[1], float) - np.asarray(p[0], float)
    run /= np.linalg.norm(run) or 1
    for ref in (np.array([0.0, 0, 1]), np.array([0.0, 1, 0]), np.array([1.0, 0, 0])):
        a = np.cross(ref, run)
        if np.linalg.norm(a) > 0.3:
            return a / np.linalg.norm(a)
    return np.array([1.0, 0, 0])


def _width_axes(p: np.ndarray, axis: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Tangent, width and thickness directions for a flat cable: the width stays on one fixed axis (a ribbon
    bends but cannot twist; parallel transport let it fan round at vertical runs)."""
    t = np.gradient(p, axis=0)
    t /= np.linalg.norm(t, axis=1, keepdims=True) + 1e-12
    axis = cable_width_axis(p) if axis is None else axis
    up = np.array([0.0, 0, 1])
    n = []
    for ti in t:
        # lie flat: width across the route and level (turns in the plane bend the strip like a laid-down FFC);
        # on vertical runs (rising over a hinge) keep the width the strip already had, so it never fans out
        v = np.cross(up, ti)
        if np.linalg.norm(v) < 0.35:
            prev = n[-1] if n else axis
            v = prev - (prev @ ti) * ti
        v /= np.linalg.norm(v) or 1
        if n and float(v @ n[-1]) < 0:
            v = -v  # no flips
        n.append(v)
    n = np.array(n)
    return t, n, np.cross(t, n)


def ribbon_mesh(p: np.ndarray, width: float, thickness: float,
                axis: np.ndarray | None = None) -> trimesh.Trimesh | None:
    """A continuous flat strip along a path (FFC/FPC), bending without twisting."""
    if len(p) < 2:
        return None
    t, n, b = _width_axes(p, axis)
    # lay the strip's width across the route, in the plane of the first bend (parallel-transported)
    w, h = width / 2, thickness / 2
    corners = [(-w, -h), (w, -h), (w, h), (-w, h)]
    verts = np.array([pt + cx * n[i] + cy * b[i] for i, pt in enumerate(p) for cx, cy in corners])
    faces = []
    for i in range(len(p) - 1):
        for j in range(4):
            a, c = i * 4 + j, i * 4 + (j + 1) % 4
            faces += [[a, c, a + 4], [c, c + 4, a + 4]]
    faces += [[0, 2, 1], [0, 3, 2]]
    k = (len(p) - 1) * 4
    faces += [[k, k + 1, k + 2], [k, k + 2, k + 3]]
    return trimesh.Trimesh(verts, np.array(faces), process=False)


def _cut(p: np.ndarray, length: float, from_end: bool) -> np.ndarray:
    """The first (or last) ``length`` mm of a path."""
    q = p[::-1] if from_end else p
    d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))]
    k = max(2, int(np.searchsorted(d, length)) + 1)
    return q[:k]


def cable_meshes(pts: np.ndarray, cable) -> list[tuple[trimesh.Trimesh, str, float]]:
    """(mesh, colour, opacity) pieces for one cable at physical size: an FFC as a 0.12 mm translucent strip with
    blue stiffeners, a harness as one ~1 mm insulated wire per conductor (red/black power, lightly twisted) with a
    plug housing at each end, coax as a thin dark lead."""
    p = smooth_path(np.asarray(pts, float))
    if len(p) < 2:
        return []
    if cable.kind in ("ffc", "fpc"):
        width = (cable.pins * cable.pitch_mm + 1.0) if cable.pins else cable.width()
        axis = cable_width_axis(p)
        out = [(ribbon_mesh(p, width, FFC_THICKNESS_MM, axis), FFC_COLOR if cable.kind == "ffc" else "#c98a3a",
                0.95)]
        for end in (False, True):
            # a stiffener is a rigid tab: a straight piece along the cable's first direction at that end
            seg = _cut(p, FFC_STIFFENER_MM[0], end)
            tdir = seg[-1] - seg[0]
            tdir /= np.linalg.norm(tdir) or 1
            straight = np.array([seg[0] + tdir * x for x in np.linspace(0, FFC_STIFFENER_MM[0], 4)])
            out.append((ribbon_mesh(straight, width, FFC_STIFFENER_MM[1], axis), FFC_STIFFENER_COLOR, 1.0))
        return [(m, c, o) for m, c, o in out if m is not None]
    if cable.kind == "coax":
        m = tube_mesh(p, COAX_DIAMETER_MM / 2)
        return [(m, COAX_COLOR, 1.0)] if m is not None else []
    n_w = max(1, int(cable.pins or 2))
    power = any(k in (cable.id + " " + cable.note).lower() for k in ("batt", "power", "pwr", "vbus"))
    d = 1.3 if power else WIRE_DIAMETER_MM
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    out = []
    if n_w == 2:  # a gently twisted pair (one turn every 25 mm), red and black
        _, nrm, bin_ = _frames(p)
        for k in range(2):
            phase = np.pi * k + 2 * np.pi * s / 25.0
            off = (d / 2) * (np.cos(phase)[:, None] * nrm + np.sin(phase)[:, None] * bin_)
            m = tube_mesh(p + off, d / 2 * 0.97)
            if m is not None:
                out.append((m, ("#c62f2f", "#1c1c1c")[k], 1.0))
    else:  # wires laid side by side, as they leave a crimp housing
        _, wdir, _ = _width_axes(p, cable_width_axis(p))
        for k in range(n_w):
            off = (k - (n_w - 1) / 2) * d * 1.02
            m = tube_mesh(p + off * wdir, d / 2 * 0.97)
            if m is not None:
                out.append((m, WIRE_COLORS[k % len(WIRE_COLORS)], 1.0))
    r = d * n_w / 2
    # a plug housing on each end (it mates with the board's header)
    for end in (False, True):
        seg = _cut(p, 4.0, end)
        tdir = seg[1] - seg[0]
        tdir /= np.linalg.norm(tdir) or 1
        w = max(2 * r + d, 2.0 * n_w) + 1.0
        box = trimesh.creation.box([4.0, w, d + 2.0])
        tf = np.eye(4)
        yv = np.cross([0.0, 0, 1] if abs(tdir[2]) < 0.9 else [0.0, 1, 0], tdir)
        yv /= np.linalg.norm(yv)
        tf[:3, 0], tf[:3, 1], tf[:3, 2] = tdir, yv, np.cross(tdir, yv)
        tf[:3, 3] = seg[0] + tdir * 2.0
        box.apply_transform(tf)
        out.append((box, HOUSING_COLOR, 1.0))
    return out
