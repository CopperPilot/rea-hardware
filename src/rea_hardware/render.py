"""Stills, reference comparisons and the 3D build video, driven by the same spec.assembly the tests use.

The board comes from KiCad's own GLB export (real models and colours); enclosure parts from the
generated STLs; purchased parts from their datasheet boxes. Requires the ``video`` extra.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import numpy as np
import trimesh

from . import kicad, mech
from .spec import Spec, load_spec

W, H = 1280, 720
BG = "#f4f1ea"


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


class Stage:
    """A pyvista plotter with every part added once; parts are moved by updating actor positions."""

    def __init__(self, workspace: Path, spec: Spec, build: Path, size=(W, H)):
        pv = _pv()
        self.pv = pv
        self.spec = spec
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
            opacity = 0.55 if p.role == "window" else (0.35 if p.role == "strap" else 1.0)
            self.actors[pid] = [self._add(p.mesh, color, opacity)]
        self.parts = parts
        lo = np.min([p.mesh.bounds[0] for p in parts.values()], axis=0)
        hi = np.max([p.mesh.bounds[1] for p in parts.values()], axis=0)
        self.center = (lo + hi) / 2
        self.radius = float(np.linalg.norm(hi - lo)) / 2
        self.plotter.add_light(pv.Light(position=(1, 1, 2), light_type="camera light", intensity=0.35))

    def _add(self, mesh: trimesh.Trimesh, color, opacity: float = 1.0):
        pm = self.pv.wrap(mesh).compute_normals(feature_angle=35, split_vertices=True, auto_orient_normals=False)
        return self.plotter.add_mesh(pm, color=color, smooth_shading=True, specular=0.25, specular_power=20,
                                     opacity=opacity, show_scalar_bar=False)

    def place(self, pid: str, offset=(0.0, 0.0, 0.0), visible: bool = True) -> None:
        for a in self.actors.get(pid, []):
            a.SetPosition(*offset)
            a.SetVisibility(visible)

    def camera(self, azimuth_deg: float, elevation_deg: float, distance_scale: float = 2.6, look=None) -> None:
        c = self.center if look is None else np.asarray(look)
        # distance_scale 1.0 frames the whole assembly's bounding sphere in the 30 degree view.
        d = self.radius / math.tan(math.radians(15)) * distance_scale
        az, el = math.radians(azimuth_deg), math.radians(elevation_deg)
        # Azimuth 0 = looking at the front (+Z side) with Y up.
        pos = c + d * np.array([math.sin(az) * math.cos(el), math.sin(el), math.cos(az) * math.cos(el)])
        self.plotter.camera_position = [tuple(pos), tuple(c), (0, 1, 0)]
        self.plotter.camera.view_angle = 30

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
    st = Stage(workspace, spec, build, size=(1200, 1200))
    paths = []
    straps = [pid for pid, p in st.parts.items() if p.role == "strap"]
    for name, az, el in (("front", 0, 0), ("rear", 180, 0), ("iso", 35, 25)):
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
    paths += comparisons(workspace, spec, out_dir)
    return paths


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
        ref = Image.open(imgs[0] if name != "rear" or len(imgs) < 2 else imgs[1]).convert("RGB")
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


def build_video(workspace: Path, out: Path | None = None, fps: int = 30, move_s: float = 1.6, hold_s: float = 0.4,
                orbit_s: float = 6.0, size=(W, H)) -> Path:
    import imageio.v2 as imageio

    workspace = Path(workspace)
    spec = load_spec(workspace)
    build = workspace / "build" / "rea"
    out = out or workspace / "docs" / "build-video.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    st = Stage(workspace, spec, build, size=size)
    steps = [s for s in spec.assembly if s.part in st.actors]
    for s in steps:
        st.place(s.part, visible=False)
    writer = imageio.get_writer(out, fps=fps, codec="libx264", quality=8, macro_block_size=8)
    title_actor = None

    def title(text: str) -> None:
        nonlocal title_actor
        if title_actor is not None:
            st.plotter.remove_actor(title_actor)
        title_actor = st.plotter.add_text(text, position="upper_left", font_size=14, color="#202020")

    try:
        installed: list[str] = []
        az0 = 30.0
        for i, step in enumerate(steps):
            d = np.asarray(step.direction, float)
            d = d / (np.linalg.norm(d) or 1)
            travel = max(step.travel_mm, 25.0) if i else 0.0
            note = (step.note[:70] + "...") if len(step.note) > 73 else step.note
            title(f"{i + 1}/{len(steps)}  {step.part.replace('_', ' ')}" + (f" - {note}" if note else ""))
            below = d[2] > 0.5  # parts that come in from the back: show from behind
            az = 150.0 if below else az0
            n = int(move_s * fps) if travel else int(0.8 * fps)
            for k in range(n + 1):
                t = _ease(k / max(n, 1))
                st.place(step.part, tuple(-d * travel * (1 - t)), True)
                st.camera(az, 22 if not below else -18, 1.3)
                writer.append_data(st.snap())
            installed.append(step.part)
            for _ in range(int(hold_s * fps)):
                writer.append_data(st.snap())
        title("assembled - collision-checked seated and along every insertion path")
        n = int(orbit_s * fps)
        for k in range(n):
            st.camera(az0 + 360.0 * k / n, 18 + 8 * math.sin(2 * math.pi * k / n), 0.95)
            writer.append_data(st.snap())
    finally:
        writer.close()
        st.close()
    return out
