"""Side-by-side parity sheets: reference | our vehicle from the reference's camera | edge + silhouette overlay.

Our vehicle is drawn with the vehicle renderer's own geometry (``render.vehicle_geom.build``: the structure export
frame mesh, catalogue parts, stand-ins) and its PBR material helper (``render.engine.add_pbr``), at the dynamics
reference pose, with the battery and gearbox exports in place of their stand-ins when they exist.  The rear shock is
drawn between the dynamics model's eyes (what the simulations use).  Feature boxes on our render are the projections
of the same features in 3D (model_geom facts + geometry parts), so the boxes can be compared one to one.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .camera import Camera, tyre_circle

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
BARE_DROP = {"seat", "mirror", "mirror_left", "mirror_right", "headlamp", "dash", "floor", "taillamp", "grab_rail",
             "fender", "peg"}
PALETTE = ["#ffd400", "#ff4081", "#00e5ff", "#76ff03", "#ff9100", "#b388ff", "#ffffff", "#ff5252"]


def _font(size, bold=False):
    try:
        return ImageFont.truetype(FONT_B if bold else FONT, size)
    except OSError:
        return ImageFont.load_default()


# ------------------------------------------------------------------------------------------- scene
class Scene:
    """Our vehicle's meshes (reference pose), built once and rendered from many cameras."""

    def __init__(self, facts: dict, panels: str = "hidden"):
        from .. import model as VM
        from ..render import vehicle_geom as VG
        from ..render.config import VehicleLook
        from ..render.engine import segment_matrix

        self.facts = facts
        mesh = facts["frame"].get("mesh")
        old = os.environ.get("REA_FRAME_MESH")
        if mesh:
            os.environ["REA_FRAME_MESH"] = mesh
        try:
            m = VM.load()
            self.geom = VG.build(m.raw, m.hardpoints, VehicleLook(body_panels=panels))
        finally:
            if old is None:
                os.environ.pop("REA_FRAME_MESH", None)
            else:
                os.environ["REA_FRAME_MESH"] = old
        self.hp = {k: np.asarray(v, float) for k, v in m.hardpoints.items()}
        g = self.geom
        drop = set()
        self.items = []  # (mesh, material, colour, group, role)
        runs_battery = Path(facts.get("pack", {}).get("source", "")) if facts.get("pack") else None
        if runs_battery and runs_battery.suffix == ".stl" and runs_battery.exists():
            self.items.append((VG.load_mesh(runs_battery), "battery_pack", "#b9bec4", "trim", "pack"))
            drop.add("pack")
        gc = facts.get("gear_case")
        if gc and Path(gc["source"]).exists():
            self.items.append((VG.load_mesh(gc["source"]), "aluminium_cast", "#3a3d42", "running", "gearbox"))
            drop |= {"gearbox"}
        mo = facts.get("motor")
        if mo and str(mo.get("source", "")).endswith(".stl") and Path(mo["source"]).exists():
            self.items.append((VG.load_mesh(mo["source"]), "motor", "#2b2d30", "running", "motor"))
            drop |= {"motor"}
        if panels == "hidden":  # bare-chassis references: no seat, lamps, mirrors, floorboard, body trim
            drop |= BARE_DROP
        for p in g.parts:
            if p.role in drop:
                continue
            if p.group == "panel" and panels == "hidden":
                continue
            col = p.color
            if p.group == "frame":
                col = "#a7aaad"  # bare steel, like the reference chassis renders
            self.items.append((p.mesh, p.material, col, p.group, p.role))
        # rear shock between the dynamics eyes (render.engine._pose_set at the reference pose)
        sh = g.shock
        top, bot = np.asarray(sh["top"], float), np.asarray(sh["bottom_ref"], float)
        L0 = sh["length"]
        ez = (top - bot) / np.linalg.norm(top - bot)
        for role, mesh, mat in sh["parts"]:
            if role == "top":
                M = segment_matrix(top - ez * L0, top, L0, np.array([0, 1.0, 0]))
            elif role == "bottom":
                M = segment_matrix(bot, bot + ez * L0, L0, np.array([0, 1.0, 0]))
            else:
                M = segment_matrix(bot, top, L0, np.array([0, 1.0, 0]))
            self.items.append((mesh.transform(M, inplace=False), mat, None, "running", "shock"))
        self.shock = (top, bot)

    # ------------------------------------------------------------------ rendering
    def render(self, cam: Camera, size: tuple[int, int], studio=True, floor=True) -> tuple[np.ndarray, np.ndarray]:
        """(RGB image, silhouette mask) of our vehicle from ``cam`` at ``size`` (W, H)."""
        import pyvista as pv

        from ..render import assets
        from ..render.engine import add_pbr

        pv.OFF_SCREEN = True
        W, H = size
        pl = pv.Plotter(off_screen=True, window_size=(W, H), lighting="three lights")
        env = assets.environment_texture("studio_small_09_2k.hdr") if studio else None
        if env is not None:
            pl.set_environment_texture(env, is_srgb=False, resample=1 / 4)
            pl.renderer.SetEnvironmentUp(0, 0, 1)
            pl.renderer.SetEnvironmentRight(1, 0, 0)
        pl.set_background("#8d9196", top="#c9ccd0")
        if floor:
            pl.add_mesh(pv.Plane(center=(0.7, 0, -0.001), direction=(0, 0, 1), i_size=12, j_size=12),
                        color="#b4b7bb", ambient=0.5, diffuse=0.5, specular=0.0)
        for mesh, mat, col, _, _ in self.items:
            add_pbr(pl, mesh, mat, color=col)
        self._camera(pl, cam)
        img = pl.screenshot(return_img=True)[:, :, :3]
        pl.close()
        # silhouette
        pl = pv.Plotter(off_screen=True, window_size=(W, H))
        pl.set_background("black")
        for mesh, *_ in self.items:
            pl.add_mesh(mesh, color="white", lighting=False)
        self._camera(pl, cam)
        sil = pl.screenshot(return_img=True)[:, :, 0] > 127
        pl.close()
        return np.ascontiguousarray(img), sil

    @staticmethod
    def _camera(pl, cam: Camera):
        pl.camera.position = tuple(cam.position)
        pl.camera.focal_point = tuple(cam.focal_point)
        pl.camera.up = tuple(cam.up)
        pl.camera.view_angle = float(cam.fov)
        pl.camera.clipping_range = (0.02, 200.0)
        pl.camera_set = True  # otherwise the first render resets the camera to fit the scene

    # ------------------------------------------------------------------ features
    def feature_points(self, name: str) -> np.ndarray | None:
        """3D points of a named feature on our vehicle (for its image-space box)."""
        from .checks import el_arrangement

        f = self.facts
        n = name.lower()
        W = f["wheels"]
        hp = self.hp

        def wheel(which):
            w = W[which]
            c = np.asarray(w["centre"], float)
            ring = tyre_circle(c, w["radius"], 36)
            half = 0.5 * (w.get("section_width_mm", 95.0)) * 1e-3
            return np.vstack([ring + [0, half, 0], ring - [0, half, 0]])

        def role(*roles):
            ms = [m for m, _, _, _, r in self.items if r in roles]
            if not ms:
                return None
            return np.vstack([np.asarray(m.points)[:: max(1, m.n_points // 400)] for m in ms])

        def members(ids):
            mem = f.get("members", [])
            pts = [np.asarray(mem[i]["pts"], float) for i in ids]
            return np.vstack(pts) if pts else None

        arr = el_arrangement(f)
        ht = np.asarray(f["head_tube"], float)
        if "front" in n and ("wheel" in n or "tyre" in n):
            return wheel("front")
        if ("rear" in n or "12" in n) and ("wheel" in n or "tyre" in n):
            return wheel("rear")
        if "shock" in n and "subframe" not in n:
            top, bot = self.shock
            return np.vstack([top + d for d in ([0, 0.03, 0], [0, -0.03, 0], [0.03, 0, 0], [-0.03, 0, 0])] +
                             [bot + d for d in ([0, 0.03, 0], [0, -0.03, 0], [0.03, 0, 0], [-0.03, 0, 0])])
        if "mount box" in n:
            top, _ = self.shock
            return np.vstack([top + np.array(d) * 0.06 for d in np.ndindex(2, 2, 2)] + [top - 0.03])
        if "hoop" in n:
            return members(arr["hoops"])
        if "subframe" in n or "seat frame" in n:
            tp = arr["tail_pts"]
            return tp if len(tp) else None
        if "downtube" in n or "down tube" in n:
            return members(arr["down_tubes"])
        if "complete frame" in n or "whole vehicle" in n:  # the walk-around box covers the whole chassis
            return np.vstack([np.asarray(m.points)[:: max(1, m.n_points // 300)] for m, *_ in self.items])
        if n == "frame":
            mem = f.get("members", [])
            return np.vstack([np.asarray(m["pts"]) for m in mem]) if mem else role("frame")
        if "port" in n or "connector" in n:
            pk = f.get("pack")
            if not pk:
                return None
            lo, hi = np.asarray(pk["bbox"][0]), np.asarray(pk["bbox"][1])
            return np.array([[lo[0], lo[1], pk["top_face_z"]], [lo[0] + 0.1, hi[1], hi[2]]])
        if "battery" in n or "pack" in n:
            pk = f.get("pack")
            if not pk:
                return role("pack")
            lo, hi = np.asarray(pk["bbox"][0]), np.asarray(pk["bbox"][1])
            return np.array([lo + (hi - lo) * np.array(ix) for ix in np.ndindex(2, 2, 2)])
        if "motor" in n:
            mo = f.get("motor", {})
            if "bbox" in mo:
                lo, hi = np.asarray(mo["bbox"][0]), np.asarray(mo["bbox"][1])
                return np.array([lo + (hi - lo) * np.array(ix) for ix in np.ndindex(2, 2, 2)])
            return role("motor")
        if "handlebar" in n and "head" in n:
            p = role("handlebar")
            return np.vstack([p, ht]) if p is not None else ht
        if "handlebar" in n:
            return role("handlebar", "grip", "switch_left", "switch_right", "cbs_lever", "front_master_cylinder")
        if "head" in n and "fork" in n:
            return np.vstack([x for x in (role("front_fork", "fork"), ht) if x is not None])
        if "triple" in n or "headstock" in n or "steering head" in n:
            return np.vstack([ht + [0, 0.05, 0], ht - [0, 0.05, 0], ht + [0.05, 0, 0], ht - [0.05, 0, 0]])
        if "steering" in n or "column" in n or "stem" in n:
            return np.vstack([ht, hp["head_top"][None, :]]) + 0.0
        if "fork" in n:
            return role("front_fork", "fork")
        if "seat" in n:
            return role("seat")
        if "head" in n and "lamp" in n or "headlight" in n:
            return role("headlamp")
        if "tail" in n and ("lamp" in n or "light" in n):
            return role("taillamp")
        if "boot" in n:
            s = role("seat")
            if s is None:
                return None
            return np.vstack([s, s - [0, 0, 0.25]])
        if "floor" in n:
            return role("floor")
        return None

    def feature_box(self, name: str, cam: Camera, size) -> list | None:
        pts = self.feature_points(name)
        if pts is None or not len(pts):
            return None
        uv, z = cam.project(pts, size)
        uv = uv[z > 0.02]
        if not len(uv):
            return None
        W, H = size
        x0, y0 = np.clip(uv.min(0), 0, [W, H])
        x1, y1 = np.clip(uv.max(0), 0, [W, H])
        if x1 - x0 < 2 or y1 - y0 < 2:
            return None
        return [float(x0), float(y0), float(x1), float(y1)]


# ------------------------------------------------------------------------------------------- sheet drawing
def iou(a, b) -> float:
    if not a or not b:
        return 0.0
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return float(inter / ua) if ua > 0 else 0.0


def edges(gray: np.ndarray, q: float = 0.88) -> np.ndarray:
    from scipy import ndimage

    g = ndimage.gaussian_filter(gray.astype(float), 1.2)
    mag = np.hypot(ndimage.sobel(g, 0), ndimage.sobel(g, 1))
    return mag > np.quantile(mag, q)


def _boxes(img: Image.Image, feats, scale, key="box"):
    d = ImageDraw.Draw(img)
    f = _font(14, True)
    for k, ft in enumerate(feats):
        b = ft.get(key)
        if not b:
            continue
        col = PALETTE[k % len(PALETTE)]
        x0, y0, x1, y1 = (v * scale for v in b)
        d.rectangle([x0, y0, x1, y1], outline=col, width=3)
        label = ft["name"]
        tw = d.textlength(label, font=f)
        ty = y0 - 20 if y0 > 22 else y1 + 2
        d.rectangle([x0, ty, x0 + tw + 6, ty + 19], fill=col)
        d.text((x0 + 3, ty + 1), label, fill="black", font=f)


def make_sheet(ref_path: Path, render_rgb: np.ndarray, sil: np.ndarray, feats: list, title: str, subtitle: str,
               footer: list[str], out: Path, panel_h: int = 720) -> Path:
    ref = Image.open(ref_path).convert("RGB")
    W, H = ref.size
    s = panel_h / H
    pw = int(round(W * s))
    ours = Image.fromarray(render_rgb).resize(ref.size)
    a = ref.resize((pw, panel_h))
    b = ours.resize((pw, panel_h))
    # overlay: faded reference, its edges (cyan), our silhouette outline (orange) and fill
    g = np.asarray(ref.convert("L"), float)
    e = edges(g)
    from scipy import ndimage

    sil_r = np.asarray(Image.fromarray(sil.astype(np.uint8) * 255).resize(ref.size)) > 127
    outline = sil_r & ~ndimage.binary_erosion(sil_r, iterations=2)
    ov = (0.45 * np.asarray(ref, float) + 0.55 * 255).astype(np.uint8)
    ov[sil_r] = (0.55 * ov[sil_r] + 0.45 * np.array([255, 170, 60])).astype(np.uint8)
    ov[e] = [0, 150, 220]
    ov[outline] = [230, 90, 0]
    c = Image.fromarray(ov).resize((pw, panel_h))
    _boxes(a, feats, s, "box")
    _boxes(b, feats, s, "ours")
    _boxes(c, feats, s, "box")
    top, bot = 64, 26 + 20 * max(1, len(footer))
    sheet = Image.new("RGB", (3 * pw + 40, panel_h + top + bot + 26), "#1d1f22")
    d = ImageDraw.Draw(sheet)
    d.text((12, 8), title, fill="white", font=_font(24, True))
    d.text((12, 38), subtitle, fill="#c8ccd0", font=_font(15))
    for i, (im, lab) in enumerate(((a, "reference"), (b, "ours (same camera)"),
                                   (c, "overlay: reference edges (blue), our silhouette (orange)"))):
        x = 10 + i * (pw + 10)
        sheet.paste(im, (x, top + 22))
        d.text((x, top + 2), lab, fill="#e0e0e0", font=_font(15, True))
    y = top + 22 + panel_h + 8
    for line in footer:
        d.text((12, y), line, fill="#e8e8e8", font=_font(15))
        y += 20
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out


def calibration_overlay(ref_path: Path, cam: Camera, facts: dict, ellipses: dict, out: Path) -> Path:
    """Reference with the image ellipses (green) and our projected tyre circles (red): calibration evidence."""
    ref = Image.open(ref_path).convert("RGB")
    d = ImageDraw.Draw(ref)
    w = max(2, ref.size[0] // 400)
    for ell in ellipses.values():
        pts = [tuple(p) for p in ell.points(120)]
        d.line(pts + [pts[0]], fill=(40, 220, 60), width=w)
    for which in ("front", "rear"):
        wh = facts["wheels"][which]
        uv, z = cam.project(tyre_circle(wh["centre"], wh["radius"], 120), ref.size)
        if (z > 0).all():
            pts = [tuple(p) for p in uv]
            d.line(pts + [pts[0]], fill=(230, 40, 40), width=w)
    out.parent.mkdir(parents=True, exist_ok=True)
    ref.save(out)
    return out

