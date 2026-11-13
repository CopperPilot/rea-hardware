"""Replay -> 1080p MP4: pyvista PBR scene (HDR sky, sun shadows, tone mapping), crash-test dummies, overlays,
ghost runs, telemetry panel and HUD, piped to ffmpeg.  Deterministic: no randomness at render time (scene noise is
seeded), fixed frame clock, fixed camera paths.
"""

from __future__ import annotations

import json
import math
import subprocess
import warnings
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore", message=".*extract_surface.*")
warnings.filterwarnings("ignore", category=DeprecationWarning, module="pyvista")

from . import assets, scene as SC, vehicle_geom as VG
from .config import RenderConfig
from .dummy import Dummy
from .replay import Replay
from .telemetry import Panel

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_M = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
# rider ankle (chassis coordinates): heel on the floorboard, behind the phase-1 frame down tubes (x > 0.85)
RIDER_ANKLE = np.array([0.765, 0.125, 0.495])
GHOST_SKIP = {"tyre_f", "tyre_r", "rim_f", "rim_r", "front_wheel", "rear_wheel", "disc", "front_disc", "calliper",
              "front_caliper", "lever", "mirror", "mirror_left", "mirror_right", "cbs_lever", "front_master_cylinder",
              "switch_left", "switch_right", "grab_rail", "peg", "stand", "side_stand", "centre_stand", "front_fork"}
EVENT_TITLES = {"D1": "D1 Acceleration, 75 m", "D2": "D2 Braking, 60-0 km/h (CBS)",
                "D3": "D3 Skidpad, FS figure eight", "D4": "D4 Autocross, FS D6.1 course",
                "D7": "D7 Speed breaker, IRC:99 hump", "D8": "D8 Pothole, 100 mm x 500 mm",
                "D9": "D9 Ride & vibration, ISO 8608 road"}


def _pv():
    import pyvista as pv

    pv.OFF_SCREEN = True
    return pv


# ------------------------------------------------------------------------------------------- actor helpers
def add_pbr(pl, mesh, mat, color=None, opacity=1.0, texture=None, roughness=None, lighting=True, ghost=None):
    m = assets.material(mat)
    col = color or m["color"]
    if ghost is not None:  # translucent tinted ghost: unlit-ish flat material reads clearly over the scene
        a = pl.add_mesh(mesh, color=ghost[0], opacity=ghost[1], smooth_shading=True, specular=0.2, ambient=0.35,
                        diffuse=0.7)
        return a
    a = pl.add_mesh(mesh, color=col if texture is None else "white", pbr=True, metallic=m["metallic"],
                    roughness=m["roughness"] if roughness is None else roughness, opacity=opacity, smooth_shading=True,
                    lighting=lighting)
    if texture is not None:
        a.GetProperty().SetBaseColorTexture(texture)
    return a


def unit_arrow():
    pv = _pv()
    return pv.Arrow(start=(0, 0, 0), direction=(1, 0, 0), tip_length=0.18, tip_radius=0.05, shaft_radius=0.018,
                    scale=1.0)


def arrow_matrix(p, v, length, thick=1.0):
    """Unit +x arrow -> from p along v with ``length`` (radius scaled by ``thick``)."""
    n = np.linalg.norm(v)
    M = np.eye(4)
    if n < 1e-9 or length < 1e-6:
        M[:3, :3] *= 1e-6
        M[:3, 3] = p
        return M
    ex = v / n
    up = np.array([0, 0, 1.0]) if abs(ex[2]) < 0.9 else np.array([1.0, 0, 0])
    ey = np.cross(up, ex)
    ey /= np.linalg.norm(ey)
    ez = np.cross(ex, ey)
    M[:3, :3] = np.column_stack([ex * length, ey * thick, ez * thick])
    M[:3, 3] = p
    return M


def segment_matrix(p0, p1, L_ref, lateral):
    """Map a mesh built along +z (0..L_ref) to the segment p0 -> p1 (scaled along its axis)."""
    d = p1 - p0
    n = np.linalg.norm(d)
    ez = d / max(n, 1e-9)
    ex = np.cross(lateral, ez)
    ex /= max(np.linalg.norm(ex), 1e-9)
    ey = np.cross(ez, ex)
    M = np.eye(4)
    M[:3, :3] = np.column_stack([ex, ey, ez * (n / L_ref)])
    M[:3, 3] = p0
    return M


# ------------------------------------------------------------------------------------------- renderer
class Renderer:
    def __init__(self, replay: Replay, cfg: RenderConfig, ghosts=()):
        self.rp = replay
        self.cfg = cfg
        self.ghosts = [g if isinstance(g, Replay) else Replay(g) for g in ghosts]
        self.ghost_cfg = list(cfg.ghosts)
        L = cfg.look
        self.W3, self.H = L.view_width, L.height
        self.WP = L.width - L.view_width
        self.labels = []  # (world point, text, colour) collected per frame, drawn by PIL
        self._build()

    # ---------------------------------------------------------------- scene
    def _build(self):
        pv = _pv()
        cfg, rp, L = self.cfg, self.rp, self.cfg.look
        self.ss = 2 if L.ssaa else 1  # supersampling: render at 2x and downsample (vtkSSAAPass breaks layers)
        pl = pv.Plotter(off_screen=True, window_size=(self.W3 * self.ss, self.H * self.ss), lighting=None)
        self.pl = pl
        studio = L.environment == "studio"
        surface = rp.scene.get("surface", rp.variant.get("surface", "dry"))
        env = assets.environment_texture(L.studio_hdri if studio else L.hdri, scale=L.env_scale * (1.25 if studio
                                                                                                   else 1.0))
        if env is not None:
            pl.set_environment_texture(env, is_srgb=False, resample=1 / 4)
            pl.renderer.SetEnvironmentUp(0, 0, 1)
            pl.renderer.SetEnvironmentRight(1, 0, 0)
        if studio:
            pl.set_background("#f3f1ec", top="#e2ded5")
        else:
            pl.set_background("#c9d8e6", top="#5f8fbf")
            # The HDR itself is the visible backdrop: every frame the camera's view of the equirectangular sky is
            # resampled into the renderer's background texture (vtkSkybox drew its lower hemisphere in front of
            # the scene under the shadow / tone-mapping passes, and a sky dome would shadow the whole scene).
            got = assets._hdr_array(L.hdri)
            if got is not None:
                img, _, arr = got
                nx, ny = img.dimensions[0], img.dimensions[1]
                self.sky = arr.reshape(ny, nx, -1)[:, :, :3]  # VTK rows run bottom-up: row 0 = nadir
                pl.renderer.TexturedBackgroundOn()
        # sun: directional, shadow casting; the HDR's own sun is clipped out in assets.environment_texture
        az, el = math.radians(L.sun_azimuth_deg), math.radians(L.sun_elevation_deg)
        self.sun_dir = np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
        sun = pv.Light(light_type="scene light", intensity=L.sun_intensity)
        sun.positional = False
        sun.position = tuple(self.sun_dir * 50)
        sun.focal_point = (0, 0, 0)
        pl.add_light(sun)
        self.sun = sun
        self._passes(L)

        # surfaces
        kind = rp.scene.get("kind")
        x = rp.ch["x"]
        if kind == "skidpad":
            self.scene = SC.skidpad_scene(rp.scene, surface, studio)
        elif kind == "autocross":
            self.scene = SC.autocross_scene(rp.scene, surface, studio)
        else:
            hump = rp.scene.get("hump") if kind == "hump" else None
            sf = None
            if kind == "straight":
                fx = rp.hp["front_axle"][0]
                sf = (rp.scene["start_x"] + fx, rp.scene["finish_x"] + fx)
            pots = rp.scene.get("potholes", [])
            self.scene = SC.road_scene(float(x.min()), float(x.max()), surface, hump=hump, potholes=pots,
                                       start_finish=sf, studio=studio)
            self.scene.profile = rp.scene.get("profile")
            if kind == "slalom" and rp.scene.get("cones"):  # D10 low-speed slalom cones on the centre line
                cs = [SC.cone((c[0], c[1])) for c in rp.scene["cones"]]
                self.scene.props.append(SC.Prop("slalom cones", SC._merge([m for m, _ in cs]), "cone_orange"))
                self.scene.props.append(SC.Prop("slalom cone bands", SC._merge([b for _, b in cs]), "paint_white"))
        for p in self.scene.props:
            add_pbr(pl, p.mesh, p.material, color=p.color, texture=p.texture, roughness=p.roughness,
                    opacity=p.opacity, lighting=p.lighting)
        self.reflect = L.reflections == "on" or (L.reflections == "auto" and (studio or surface == "wet"))

        # vehicle + dummies for the main run and every ghost
        self.geom = VG.build(rp.model, rp.hp, cfg.vehicle, run_dir=rp.path.parent.parent)
        self.main = self._vehicle_actors(rp, ghost=None)
        if self.reflect:
            self.mirror = self._vehicle_actors(rp, ghost=None, mirror=True)
        self.ghost_sets = []
        for k, g in enumerate(self.ghosts):
            gc = self.ghost_cfg[k] if k < len(self.ghost_cfg) else None
            col = gc.color if gc else "#3a7bd5"
            alpha = gc.alpha if gc else 0.22
            self.ghost_sets.append(self._vehicle_actors(g, ghost=(col, alpha)))
        self._overlays()
        self.panel = Panel(rp, cfg, self.WP, self.H, ghosts=self.ghosts, slowmo=cfg.slowmo) if self.WP > 0 else None

    def _passes(self, L):
        import vtk

        pl = self.pl
        cam = vtk.vtkCameraPass()
        if L.shadows:
            seq = vtk.vtkSequencePass()
            passes = vtk.vtkRenderPassCollection()
            sh = vtk.vtkShadowMapPass()
            sh.GetShadowMapBakerPass().SetResolution(L.shadow_resolution)
            passes.AddItem(sh.GetShadowMapBakerPass())
            passes.AddItem(sh)
            passes.AddItem(vtk.vtkTranslucentPass())  # ghosts: translucent, depth-tested against the opaque scene
            seq.SetPasses(passes)
            cam.SetDelegatePass(seq)
        else:
            cam.SetDelegatePass(vtk.vtkRenderStepsPass())
        last = cam
        if L.tone_mapping:
            tm = vtk.vtkToneMappingPass()
            tm.SetToneMappingType(vtk.vtkToneMappingPass.GenericFilmic)
            tm.SetGenericFilmicDefaultPresets()
            tm.SetExposure(L.exposure)
            tm.SetDelegatePass(last)
            last = tm
        pl.renderer.SetPass(last)
        self._keep = (cam, last)
        # layer 1: ghost runs, translucent, depth-tested against the solid scene so the nominal vehicle stays in
        # front where it is in front; layer 2: overlays (force arrows, friction circles, CoM, sensor glow) on top
        self.gh_ren, self.ov_ren = vtk.vtkRenderer(), vtk.vtkRenderer()
        for k, r in ((1, self.gh_ren), (2, self.ov_ren)):
            r.SetLayer(k)
            r.SetActiveCamera(pl.renderer.GetActiveCamera())
            r.InteractiveOff()
        self.gh_ren.PreserveDepthBufferOn()
        self.gh_ren.PreserveColorBufferOn()  # draw over the scene image (no background fill)
        pl.ren_win.SetNumberOfLayers(3)
        pl.ren_win.AddRenderer(self.gh_ren)
        pl.ren_win.AddRenderer(self.ov_ren)

    def _add(self, mesh, mat, color, opacity, ghost):
        """Scene actor (PBR), or for a ghost run a lit translucent solid on the ghost layer (the shadow-map pass
        does not draw translucent geometry)."""
        if ghost is None:
            return add_pbr(self.pl, mesh, mat, color=color, opacity=opacity)
        return self.add_overlay(mesh, ghost[0], ghost[1], lit=True, ren=self.pl.renderer)

    def add_overlay(self, mesh, color, opacity=1.0, scalars=None, cmap=None, lit=False, ren=None):
        pv = _pv()
        mapper = pv.DataSetMapper(mesh)
        if scalars is not None:
            mapper.scalar_range = (0, 1)
            mapper.lookup_table = pv.LookupTable(cmap)
            mapper.SetScalarModeToUsePointFieldData()
            mapper.SelectColorArray(scalars)
            mapper.ScalarVisibilityOn()
        else:
            mapper.ScalarVisibilityOff()
        a = pv.Actor(mapper=mapper)
        a.prop.color = color
        a.prop.opacity = opacity
        a.prop.lighting = lit
        if lit:
            a.prop.ambient, a.prop.diffuse, a.prop.specular = 0.45, 0.65, 0.15
        (ren or self.ov_ren).AddActor(a)
        return a

    # ---------------------------------------------------------------- vehicle actors
    def _vehicle_actors(self, rp, ghost=None, mirror=False):
        pl, cfg = self.pl, self.cfg
        V = cfg.vehicle
        out = {"rp": rp, "bodies": {}, "panels": [], "frame": [], "shock": [], "dummies": [], "sensors": []}
        mode = V.body_panels
        if ghost is not None:  # ghost wheels: plain solid discs (tread / spokes / rims would turn into a blob)
            pv = _pv()
            for body, c, w in (("fwheel", rp.hp["front_axle"], rp.model["wheels"]["front"]),
                               ("rwheel", rp.hp["rear_axle"], rp.model["wheels"]["rear"])):
                disc = pv.Cylinder(center=c, direction=(0, 1, 0), radius=w["radius"], height=2 * w["crown_radius"],
                                   resolution=60)
                out["bodies"].setdefault(body, []).append(self._add(disc, "rubber", None, 1.0, ghost))
            for side in (-1, 1):  # fork leg as one tube
                fa = rp.hp["front_axle"] + np.array([0, side * 0.08, 0])
                leg = VG.tube(fa, fa + 0.62 * rp.hp["steer_dir"], 0.022, 16)
                out["bodies"].setdefault("steer", []).append(self._add(leg, "chrome", None, 1.0, ghost))
        for body, parts in self.geom.by_body().items():
            for p in parts:
                if p.group == "panel" and mode == "hidden":
                    continue
                if ghost is not None and (p.group == "frame" or p.role in GHOST_SKIP):
                    continue  # thin tubes, tread, spokes read as a wireframe blob when translucent
                if p.group == "panel" and ghost is None:
                    op = V.panel_alpha if mode == "glass" else 1.0
                    a = add_pbr(pl, p.mesh, "glass" if mode == "glass" else p.material, opacity=op,
                                color="#dbe9f5" if mode == "glass" else None)
                elif p.group == "frame" and ghost is None:
                    a = add_pbr(pl, p.mesh, p.material, color=V.frame_colour)
                else:
                    a = self._add(p.mesh, p.material, p.color, p.opacity, ghost)
                out["bodies"].setdefault(body, []).append(a)
                if p.group == "panel":
                    out["panels"].append(a)
                if p.group == "frame":
                    out["frame"].append(a)
        # rear shock: body (chassis eye) + shaft / lower eye (swingarm eye) + coil spring stretched between them
        for role, mesh, mat in self.geom.shock["parts"]:  # catalogue shock (or stand-in), +z from the lower eye
            out["shock"].append((role, self._add(mesh, mat, None, 1.0, ghost)))
        # dummies
        if V.show_rider and rp.rider.get("mass", 1) > 0:
            d = Dummy(role="rider")
            out["dummies"].append((d, self._dummy_actors(d, ghost)))
        if V.show_pillion and rp.pillion:
            d = Dummy(role="pillion", skin="pillion_skin")
            out["dummies"].append((d, self._dummy_actors(d, ghost)))
        # sensors (glow): seat accelerometer on the chassis, helmet accelerometer on the rider's head
        if cfg.overlays.sensors and ghost is None and not mirror:
            pv = _pv()
            for nm in ("seat", "helmet"):  # glow on the overlay layer: always visible, not tone-mapped
                core = self.add_overlay(pv.Sphere(radius=0.017, theta_resolution=16, phi_resolution=12), "#7CFF6B")
                halo = self.add_overlay(pv.Sphere(radius=0.04, theta_resolution=20, phi_resolution=14), "#7CFF6B",
                                        0.3)
                box_ = add_pbr(pl, pv.Box(bounds=(-0.022, 0.022, -0.018, 0.018, -0.012, 0.0)), "aluminium_black")
                out["sensors"].append((nm, core, halo, box_))
        out["mirror"] = mirror
        return out

    def _dummy_actors(self, d, ghost):
        acts = {}
        for name, seg in d.segments.items():
            acts[name] = [self._add(m, mat, None, 1.0, ghost) for m, mat in seg.meshes
                          if ghost is None or not (mat.startswith("target") or mat == "dummy_dark")]
        return acts

    # ---------------------------------------------------------------- overlays
    def _overlays(self):
        pl, O = self.pl, self.cfg.overlays
        pv = _pv()
        self.ov = {}
        if O.tyre_forces:
            arr = unit_arrow()
            self.ov["Fh"] = [self.add_overlay(arr, "#ff8c1a") for _ in range(2)]
            self.ov["Fz"] = [self.add_overlay(arr, "#1f77d0") for _ in range(2)]
        if O.friction_circle:
            ring = pv.Disc(inner=0.94, outer=1.0, c_res=72)
            fill = pv.Disc(inner=0.0, outer=0.94, c_res=72)
            self.ov["fc"] = [(self.add_overlay(ring, "#ffffff", 0.95), self.add_overlay(fill, "#ffffff", 0.2))
                             for _ in range(2)]
        if O.com_marker:
            s = pv.Sphere(radius=0.055, theta_resolution=32, phi_resolution=24)
            q = s.points
            s.point_data["oct"] = ((q[:, 0] > 0) ^ (q[:, 1] > 0) ^ (q[:, 2] > 0)).astype(float)
            self.ov["com"] = self.add_overlay(s, "#111111", scalars="oct", cmap=["#111111", "#f5f5f5"])
            self.ov["com_line"] = self.add_overlay(pv.Line((0, 0, 0), (0, 0, -1)).tube(radius=0.004), "#111111")
        if O.gravity_vector:
            self.ov["grav"] = self.add_overlay(unit_arrow(), "#6a1b9a")
        if O.path_trace:
            self.ov["trace"] = None
        if self.cfg.vehicle.section:
            import vtk

            self.clip = vtk.vtkPlane()
            sets = [self.main] + ([self.mirror] if self.reflect else [])
            for st in sets:
                for acts in st["bodies"].values():
                    for a in acts:
                        a.mapper.AddClippingPlane(self.clip)
                        bp = vtk.vtkProperty()  # cut faces show the back faces in a section colour
                        bp.SetColor(0.85, 0.15, 0.12)
                        bp.SetAmbient(0.6)
                        a.SetBackfaceProperty(bp)
                for nm, a in st["shock"]:
                    a.mapper.AddClippingPlane(self.clip)

    # ---------------------------------------------------------------- per-frame pose
    def _pose_set(self, st, tt, mirror=False):
        rp = st["rp"]
        i = rp.index(tt)
        F = np.diag([1.0, 1.0, -1.0, 1.0]) if mirror else np.eye(4)
        mats = {}
        for body, acts in st["bodies"].items():
            M = F @ rp.matrix(body, i)
            mats[body] = M
            for a in acts:
                a.user_matrix = M
        Mc = rp.matrix("chassis", i)
        Ms = rp.matrix("steer", i)
        Mw = rp.matrix("swingarm", i)
        Mr = rp.matrix("rider", i) if rp.has_rider_body else Mc
        sh = self.geom.shock
        if st["shock"]:
            top = Mc[:3, :3] @ sh["top"] + Mc[:3, 3]
            bot = Mw[:3, :3] @ sh["bottom_ref"] + Mw[:3, 3]
            lat = Mc[:3, 1]
            L0 = sh["length"]
            d = top - bot
            n = np.linalg.norm(d)
            ez = d / n
            for nm, a in st["shock"]:
                if nm == "top":  # rigid with the top eye
                    M = segment_matrix(top - ez * L0, top, L0, lat)
                elif nm == "bottom":  # rigid with the bottom eye
                    M = segment_matrix(bot, bot + ez * L0, L0, lat)
                else:  # spring: stretched between the seats
                    M = segment_matrix(bot, top, L0, lat)
                a.user_matrix = F @ M
        self.compressed_shock = float(sh["length"] - np.linalg.norm(
            (Mc[:3, :3] @ sh["top"] + Mc[:3, 3]) - (Mw[:3, :3] @ sh["bottom_ref"] + Mw[:3, 3])))
        grips = [Ms[:3, :3] @ self.geom.points[k] + Ms[:3, 3] for k in ("grip_L", "grip_R")]
        hip = np.asarray(rp.rider.get("hip", rp.hp["seat"]), float)
        joints_out = {}
        for d, acts in st["dummies"]:
            if d.role == "rider":
                ank = RIDER_ANKLE.copy()  # feet flat on the floorboard: ankle 75 mm above the mat
                ank[2] = float(self.geom.points.get("floor_z", 0.420)) + 0.075
                J = d.joints(Mc, Mr, grips, hip, ank)
            else:
                # rear half of the seat (catalogue h_point_pillion), feet on the frame's pillion pegs (ball of the
                # foot on the peg, ankle behind / above it), knees splayed outside the rider's hips, hands on the
                # rider's waist (or on his own thighs when riding alone in a ghost set)
                pb = rp.variant.get("pillion_body") or {}
                ph = np.asarray(self.geom.points.get("pillion_hip", pb.get("hip", [0.20, 0.0, 0.845])), float)
                peg = np.asarray(self.geom.points.get("pegs", pb.get("pegs", [0.36, 0.235, 0.30])), float)
                ankle = peg + np.array([-0.06, 0.03, 0.05])
                rj = joints_out.get("rider")
                if rj:
                    Jr = rj[0]
                    waist = [Jr["OMPH"] + 0.03 * Jr["up_c"] + s * 0.175 * Jr["lat_c"] - 0.05 * Jr["fwd_c"]
                             for s in (1, -1)]
                    J = d.joints(Mc, Mc, waist, ph, ankle, knee_hint=(0.55, 1.4, 0.35))
                else:
                    J = d.joints(Mc, Mc, grips, ph, ankle, hands_on_thighs=True, knee_hint=(0.55, 1.4, 0.35))
            Ms_ = d.matrices(J)
            for name, la in acts.items():
                for a in la:
                    a.user_matrix = F @ Ms_[name]
            joints_out[d.role] = (J, Ms_)
        st["joints"] = joints_out
        st["mats"] = mats
        # sensors
        for nm, core, halo, box_ in st["sensors"]:
            if nm == "seat":
                p = Mc[:3, :3] @ self.geom.points["seat_sensor"] + Mc[:3, 3]
                a = abs(rp.ch["seat_az"][i] / 9.81)
                R = Mc[:3, :3]
            else:
                if "rider" not in joints_out:
                    continue
                Mh = joints_out["rider"][1]["head"]
                rider_dummy = next(d for d, _ in st["dummies"] if d.role == "rider")
                p = rider_dummy.helmet_sensor(Mh)
                a = abs(rp.ch.get("helmet_az", rp.ch["seat_az"])[i] / 9.81)
                R = Mh[:3, :3]
            M = np.eye(4)
            M[:3, :3] = R
            M[:3, 3] = p + R @ np.array([0, 0, 0.012])
            core.user_matrix = M
            box_.user_matrix = M
            Mh2 = M.copy()
            s = 0.8 + 1.2 * min(a, 2.0)
            Mh2[:3, :3] = R * s
            halo.user_matrix = Mh2
            col = _glow(a)
            core.prop.color = col
            halo.prop.color = col
            halo.prop.opacity = 0.18 + 0.25 * min(a, 1.5) / 1.5
        return i

    def _pose_overlays(self, tt, i):
        rp, O = self.rp, self.cfg.overlays
        ch = rp.ch
        scale = O.force_scale / 1000.0
        self.labels = []
        for k, w in enumerate(("front", "rear")):
            P = np.array([ch[f"{w}_P_x"][i], ch[f"{w}_P_y"][i], ch.get(f"{w}_P_z", np.zeros(len(rp.t)))[i]])
            P[2] = max(P[2], float(self.scene.height(P[0]))) + 0.004
            F = np.array([ch[f"{w}_Fw_x"][i], ch[f"{w}_Fw_y"][i], ch[f"{w}_Fw_z"][i]]) if f"{w}_Fw_x" in ch else \
                np.array([0, 0, ch[f"{w}_Fz"][i]])
            Fz = max(ch[f"{w}_Fz"][i], 0.0)
            Fh = F.copy()
            Fh[2] = 0.0
            if "Fh" in self.ov:
                self.ov["Fh"][k].user_matrix = arrow_matrix(P + [0, 0, 0.01], Fh, np.linalg.norm(Fh) * scale, 1.4)
                self.ov["Fz"][k].user_matrix = arrow_matrix(P, np.array([0, 0, 1.0]), Fz * scale, 1.4)
                if O.labels and Fz > 0:
                    self.labels.append((P + np.array([0, 0, Fz * scale + 0.06]), f"{Fz / 1000:.2f} kN", "#1f5fa8"))
            if "fc" in self.ov:
                mu = rp.variant.get("mu", rp.model["tyres"][w]["mux"])
                r = mu * Fz * scale
                use = ch.get(f"{w}_mu_use", np.zeros(len(rp.t)))[i]
                ring, fill = self.ov["fc"][k]
                M = np.eye(4)
                M[:3, :3] *= max(r, 1e-4)
                M[:3, 3] = P + [0, 0, 0.003]
                ring.user_matrix = M
                fill.user_matrix = M
                col = _usage_colour(use)
                ring.prop.color = col
                fill.prop.color = col
            if O.slip_angle and O.labels:
                al = math.degrees(ch[f"{w}_alpha"][i])
                kp = 100 * ch[f"{w}_kappa"][i]
                self.labels.append((P + np.array([0.0, 0.0, -0.02]), f"a {al:+.1f} deg  k {kp:+.1f} %", "#333333"))
        if "com" in self.ov:
            c = np.array([ch["com_x"][i], ch["com_y"][i], ch["com_z"][i]])
            M = np.eye(4)
            M[:3, 3] = c
            self.ov["com"].user_matrix = M
            M2 = np.eye(4)
            M2[2, 2] = c[2]
            M2[:3, 3] = c
            self.ov["com_line"].user_matrix = M2
            if O.labels:
                self.labels.append((c + np.array([0, 0, 0.08]), f"CoM h {c[2] * 1000:.0f} mm", "#111111"))
        if "grav" in self.ov:
            c = np.array([ch["com_x"][i], ch["com_y"][i], ch["com_z"][i]])
            m = rp.rider.get("total_mass", 200.0)
            self.ov["grav"].user_matrix = arrow_matrix(c, np.array([0, 0, -1.0]), m * 9.81 * scale, 1.6)
        if O.path_trace:
            pv = _pv()
            t0 = max(rp.t[0], tt - O.trace_seconds)
            j0 = rp.index(t0)
            if i - j0 > 2:
                if self.ov.get("trace") is not None:
                    self.pl.remove_actor(self.ov["trace"])
                idx = np.arange(j0, i + 1, max(1, (i - j0) // 200))
                pts = np.column_stack([ch["rear_P_x"][idx], ch["rear_P_y"][idx], np.full(len(idx), 0.006)])
                pts[:, 2] = self.scene.height(pts[:, 0]) + 0.006
                line = pv.lines_from_points(pts)
                self.ov["trace"] = self.pl.add_mesh(line.tube(radius=0.018, n_sides=6), color="#00a0b0",
                                                    lighting=False, opacity=0.9)
        if self.cfg.vehicle.section:
            Mc = self.main["mats"]["chassis"]
            n = Mc[:3, :3] @ np.asarray(self.cfg.vehicle.section_normal, float)
            o = Mc[:3, :3] @ np.array([0.6, 0.0, 0.5]) + Mc[:3, 3] + n * self.cfg.vehicle.section_offset
            self.clip.SetNormal(*n)  # keep the far half: the near half (towards the camera) is cut away
            self.clip.SetOrigin(*o)

    # ---------------------------------------------------------------- camera
    def _camera(self, shot, tt, i, first):
        pl, rp = self.pl, self.rp
        c = rp.pos["chassis"][i]
        yaw = rp.ch["yaw"][i]
        if first or self._yaw_s is None:
            self._yaw_s = yaw
        else:
            dy = (yaw - self._yaw_s + math.pi) % (2 * math.pi) - math.pi
            self._yaw_s += shot.smooth * 4 * dy if shot.kind in ("chase", "front34") else dy
        ys = self._yaw_s + math.radians(shot.azimuth_deg)
        fwd = np.array([math.cos(ys), math.sin(ys), 0.0])
        left = np.array([-fwd[1], fwd[0], 0.0])
        fh = np.array([math.cos(yaw), math.sin(yaw), 0.0])
        focus = np.array([c[0], c[1], 0.62]) + 0.15 * fh
        up = (0, 0, 1)
        k = shot.kind
        if k == "chase":
            pos = focus - shot.distance * fwd + np.array([0, 0, shot.height - 0.62])
            foc = focus + 1.2 * fh
        elif k == "front34":
            pos = focus + shot.distance * fwd + np.array([0, 0, shot.height - 0.62])
            foc = focus
        elif k == "side":
            pos = focus - shot.distance * left + np.array([0, 0, shot.height - 0.62])
            foc = focus + np.array([0, 0, -0.05])
        elif k == "top":
            pos = np.array([c[0], c[1], shot.height])
            foc = np.array([c[0], c[1], 0.0])
            up = tuple(fh)
        elif k == "trackside":
            pos = np.asarray(shot.position, float)
            foc = focus
            dist = float(np.linalg.norm(pos - focus))
            fov_adapt = math.degrees(2 * math.atan(2.4 / max(dist, 1.0)))  # TV zoom: keep ~2.4 m framed
            shot_fov = min(shot.fov_deg, max(fov_adapt, 6.0))
        elif k == "orbit":
            a = ys + 2 * math.pi * (tt - (shot.t0 or 0)) / 12.0
            pos = focus + shot.distance * np.array([math.cos(a), math.sin(a), 0]) + [0, 0, shot.height - 0.62]
            foc = focus
        elif k == "onboard":
            J = self.main.get("joints", {}).get("rider")
            Mr = rp.matrix("rider", i) if rp.has_rider_body else rp.matrix("chassis", i)
            if J:
                head = J[1]["head"]
                pos = head[:3, :3] @ np.array([0.10, 0.0, 0.12]) + head[:3, 3]
            else:
                pos = c + [0, 0, 1.0]
            fwd_r = Mr[:3, 0]
            foc = pos + 3.0 * fwd_r - 1.15 * Mr[:3, 2]  # eyes down the road, bars and dash in view
            up = tuple(Mr[:3, 2])
        else:
            pos, foc = focus + [0, -4, 1], focus
        pl.camera.position = tuple(pos)
        pl.camera.focal_point = tuple(foc)
        pl.camera.up = up
        pl.camera.view_angle = shot_fov if k == "trackside" else shot.fov_deg
        pl.camera.clipping_range = (0.05, 400.0)
        # hide the rider's head in the onboard (dummy-eye) view
        onb = k == "onboard"
        for d, acts in self.main["dummies"]:
            if d.role == "rider":
                for nm in ("head", "neck"):
                    for a in acts[nm]:
                        a.SetVisibility(not onb)
        for nm, core, halo, box_ in self.main["sensors"]:
            if nm == "helmet":
                for a in (core, halo, box_):
                    a.SetVisibility(not onb)
        # the sun follows the action so the shadow map stays sharp around the vehicle
        self.sun.position = tuple(np.array([c[0], c[1], 0.0]) + self.sun_dir * 50)
        self.sun.focal_point = (c[0], c[1], 0.0)

    def _update_sky(self, w=480):
        """Resample the HDR sky as seen by the current camera into the background texture (LDR, filmic)."""
        sky = getattr(self, "sky", None)
        if sky is None:
            return
        cam = self.pl.camera
        p, f = np.array(cam.position), np.array(cam.focal_point)
        fwd = (f - p) / np.linalg.norm(f - p)
        up = np.array(cam.up, float)
        right = np.cross(fwd, up)
        right /= np.linalg.norm(right)
        up = np.cross(right, fwd)
        h = int(round(w * self.H / self.W3))
        t = math.tan(math.radians(cam.view_angle) / 2)
        xs = np.linspace(-1, 1, w) * t * self.W3 / self.H
        ys = np.linspace(1, -1, h) * t
        d = fwd[None, None, :] + xs[None, :, None] * right[None, None, :] + ys[:, None, None] * up[None, None, :]
        d /= np.linalg.norm(d, axis=-1, keepdims=True)
        el = np.arcsin(np.clip(d[..., 2], 0.012, 1.0))  # below the horizon: horizon haze (the ground hides it)
        az = np.arctan2(d[..., 1], d[..., 0])
        ny, nx = sky.shape[:2]
        row = np.clip(((el + math.pi / 2) / math.pi * ny).astype(int), 0, ny - 1)
        col = (((az / (2 * math.pi)) % 1.0) * nx).astype(int) % nx
        v = np.minimum(sky[row, col], 12.0) * self.cfg.look.sky_scale
        v = (v / (1.0 + v)) ** (1 / 2.2)
        img = (np.clip(v, 0, 1) * 255).astype(np.uint8)
        tex = assets.texture_from_array(img, srgb=False)
        self._sky_tex = tex
        self.pl.renderer.SetBackgroundTexture(tex)

    def project(self, p):
        """World point -> pixel (x, y) in the 3D viewport (y down) or None if behind the camera."""
        ren = self.pl.renderer
        ren.SetWorldPoint(float(p[0]), float(p[1]), float(p[2]), 1.0)
        ren.WorldToDisplay()
        x, y, z = ren.GetDisplayPoint()
        if z < 0 or z > 1:
            return None
        return x / self.ss, self.H - y / self.ss

    # ---------------------------------------------------------------- one frame
    def shot_at(self, tt):
        for s in self.cfg.shots:
            if (s.t0 is None or tt >= s.t0) and (s.t1 is None or tt < s.t1):
                return s
        return self.cfg.shots[-1]

    def render_frame(self, tt, first=False):
        i = self._pose_set(self.main, tt)
        if self.reflect:
            self._pose_set(self.mirror, tt, mirror=True)
        for g in self.ghost_sets:
            self._pose_set(g, tt)
        self._pose_overlays(tt, i)
        shot = self.shot_at(tt)
        if first or shot is not getattr(self, "_shot", None):
            self._yaw_s = None
        self._shot = shot
        self._camera(shot, tt, i, first or self._yaw_s is None)
        self._update_sky()
        self.pl.render()
        img = self.pl.screenshot(return_img=True)[:, :, :3]
        if self.ss > 1:
            from PIL import Image

            img = np.asarray(Image.fromarray(img).resize((self.W3, self.H), Image.LANCZOS))
        img = np.ascontiguousarray(img[: self.H, : self.W3, :3])
        return i, img, shot

    def close(self):
        self.pl.renderer.SetPass(None)
        self.pl.close()


def _glow(a):
    """Accelerometer glow colour: green (quiet) -> amber -> red (> 1 g)."""
    a = float(np.clip(a / 1.2, 0, 1))
    c0, c1, c2 = np.array([0.45, 1.0, 0.42]), np.array([1.0, 0.78, 0.15]), np.array([1.0, 0.18, 0.12])
    return tuple(c0 + (c1 - c0) * a * 2) if a < 0.5 else tuple(c1 + (c2 - c1) * (a - 0.5) * 2)


def _usage_colour(u):
    u = float(np.clip(u, 0, 1.2))
    if u < 0.6:
        return (0.25, 0.75, 0.35)
    if u < 0.9:
        return (0.98, 0.72, 0.15)
    return (0.92, 0.2, 0.15)


# ------------------------------------------------------------------------------------------- composition
def frame_times(cfg: RenderConfig, t0, t1, fps):
    """Video frame -> replay time, with slow motion inside the configured windows."""
    out = []
    t = t0
    while t <= t1 + 1e-9:
        out.append(t)
        rate = 1.0
        for w in cfg.slowmo:
            if w.t0 <= t < w.t1:
                rate = w.rate
        t += rate / fps
    return np.array(out)


class HUD:
    def __init__(self, W3, H):
        from PIL import ImageFont

        self.W3, self.H = W3, H
        self.f_title = ImageFont.truetype(FONT_B, 30)
        self.f_sub = ImageFont.truetype(FONT, 20)
        self.f_small = ImageFont.truetype(FONT, 17)
        self.f_mono = ImageFont.truetype(FONT_M, 22)
        self.f_lab = ImageFont.truetype(FONT_B, 17)
        self.f_cap = ImageFont.truetype(FONT, 24)

    def draw(self, img, title, sub, readout, slow, labels, legend, caption, progress, marks):
        from PIL import Image, ImageDraw

        im = Image.fromarray(img).convert("RGBA")
        ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        # title card (top-left)
        tw = max(d.textlength(title, font=self.f_title), d.textlength(sub, font=self.f_sub)) + 40
        d.rounded_rectangle([18, 16, 18 + tw, 104], 10, fill=(248, 247, 243, 225))
        d.rectangle([18, 16, 26, 104], fill=(155, 45, 32, 255))
        d.text((38, 24), title, font=self.f_title, fill=(28, 30, 34, 255))
        d.text((38, 66), sub, font=self.f_sub, fill=(70, 74, 80, 255))
        # readout (bottom-left)
        rw = d.textlength(readout, font=self.f_mono) + 32
        d.rounded_rectangle([18, self.H - 112, 18 + rw, self.H - 64], 8, fill=(20, 22, 26, 200))
        d.text((34, self.H - 103), readout, font=self.f_mono, fill=(240, 240, 240, 255))
        if slow:
            sw = d.textlength(slow, font=self.f_lab) + 28
            d.rounded_rectangle([self.W3 - sw - 18, 18, self.W3 - 18, 52], 8, fill=(199, 146, 20, 230))
            d.text((self.W3 - sw - 4, 25), slow, font=self.f_lab, fill=(20, 20, 20, 255))
        # overlay legend (top-right, under the slow-mo tag)
        y = 64
        for txt, col in legend:
            w = d.textlength(txt, font=self.f_small)
            d.rounded_rectangle([self.W3 - w - 52, y, self.W3 - 18, y + 28], 6, fill=(248, 247, 243, 210))
            d.rectangle([self.W3 - w - 44, y + 9, self.W3 - w - 30, y + 19], fill=col)
            d.text((self.W3 - w - 24, y + 4), txt, font=self.f_small, fill=(30, 30, 30, 255))
            y += 32
        for p, txt, col in labels:
            w = d.textlength(txt, font=self.f_lab)
            x0, y0 = p[0] - w / 2 - 6, p[1] - 14
            d.rounded_rectangle([x0, y0, x0 + w + 12, y0 + 24], 5, fill=(255, 255, 255, 215))
            d.text((x0 + 6, y0 + 2), txt, font=self.f_lab, fill=col)
        if caption:
            lines = _wrap(d, caption, self.f_cap, self.W3 - 160)
            hh = 34 * len(lines) + 20
            y0 = self.H - 64 - hh - 60
            d.rounded_rectangle([80, y0, self.W3 - 80, y0 + hh], 10, fill=(18, 20, 24, 215))
            for k, ln in enumerate(lines):
                d.text((100, y0 + 10 + 34 * k), ln, font=self.f_cap, fill=(245, 245, 245, 255))
        # timeline (bottom)
        y = self.H - 40
        d.rounded_rectangle([18, y, self.W3 - 18, y + 14], 6, fill=(20, 22, 26, 150))
        for a, b, col in marks:
            d.rectangle([18 + a * (self.W3 - 36), y + 2, 18 + b * (self.W3 - 36), y + 12], fill=col)
        d.rounded_rectangle([18, y + 3, 18 + max(progress, 0.005) * (self.W3 - 36), y + 11], 4,
                            fill=(240, 240, 240, 255))
        return np.asarray(Image.alpha_composite(im, ov).convert("RGB"))


def _wrap(d, text, font, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if d.textlength(t, font=font) > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    return lines


def default_title(rp: Replay):
    ev = rp.event
    title = EVENT_TITLES.get(ev, ev)
    v = rp.variant
    if ev in ("D7", "D8"):
        title = f"{title}  {rp.ch['speed'][0] * 3.6:.0f} km/h"
    who = "2-up (rider + pillion)" if v.get("pillion") else "solo rider"
    mu = v.get("mu")
    corner = v.get("corner", "nominal").replace("_", "/")
    sub = f"mushak-e-scooter phase 1b (rev-6 EL frame)  |  {who}  |  {v.get('surface', 'dry')} mu {mu:.2f}  |  tyre band: {corner}" \
        if mu else "mushak-e-scooter phase 1"
    return title, sub


def render_replay(h5path, mp4path, cfg: RenderConfig | None = None, ghosts=(), stills=None, t_range=None,
                  quality_report=True):
    """Render one replay (plus optional ghost replays) to an MP4; returns (mp4, stills, quality dict)."""
    from PIL import Image

    from . import quality as Q
    from .config import preset

    rp = Replay(h5path)
    cfg = cfg or preset(rp.event)
    if not cfg.ghosts and ghosts:
        from .config import Ghost

        cfg.ghosts = [Ghost(str(g)) for g in ghosts]
    gpaths = [g.replay for g in cfg.ghosts]
    R = Renderer(rp, cfg, ghosts=gpaths)
    title, sub = default_title(rp)
    title = cfg.title or title
    sub = cfg.subtitle or sub
    hud = HUD(R.W3, R.H)
    L = cfg.look
    tr = t_range or cfg.t_range or (rp.t[0], rp.t[-1])
    times = frame_times(cfg, tr[0], tr[1], L.fps)
    mp4path = Path(mp4path)
    mp4path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
                             f"{L.width}x{L.height}", "-r", str(L.fps), "-i", "-", "-c:v", "libx264", "-pix_fmt",
                             "yuv420p", "-crf", str(L.crf), "-preset", "medium", "-movflags", "+faststart",
                             str(mp4path)], stdin=subprocess.PIPE)
    stills = sorted(stills if stills is not None else cfg.stills)
    stills_out, qrows = [], []
    legend = []
    O = cfg.overlays
    if O.tyre_forces:
        legend += [("tyre force, in road plane", (255, 140, 26, 255)), ("tyre load Fz", (31, 119, 208, 255))]
    if O.friction_circle:
        legend.append(("friction circle (mu Fz), colour = use", (64, 190, 90, 255)))
    if O.path_trace:
        legend.append(("rear contact path", (0, 160, 176, 255)))
    if O.sensors:
        legend.append(("accelerometers (glow = |a_z|)", (124, 255, 107, 255)))
    for k, g in enumerate(cfg.ghosts):
        c = tuple(int(g.color[j:j + 2], 16) for j in (1, 3, 5)) + (255,)
        legend.append((f"ghost: {g.label or Path(g.replay).parent.name}", c))
    span = max(tr[1] - tr[0], 1e-9)
    marks = [((w.t0 - tr[0]) / span, (w.t1 - tr[0]) / span, (199, 146, 20, 255)) for w in cfg.slowmo]
    q_every = max(1, len(times) // 24)
    for n, tt in enumerate(times):
        i, img, shot = R.render_frame(tt, first=(n == 0))
        labels = []
        for p, txt, col in R.labels:
            px = R.project(p)
            if px and 0 < px[0] < R.W3 and 0 < px[1] < R.H:
                labels.append((px, txt, col))
        for k, g in enumerate(R.ghosts):
            gi = g.index(tt)
            p = g.pos["chassis"][gi] + np.array([0, 0, 1.05])
            px = R.project(p)
            if px and 0 < px[0] < R.W3 and 0 < px[1] < R.H:
                gc = cfg.ghosts[k]
                end = " (run ended)" if tt > g.t[-1] else ""
                # stacked above the vehicle, one row per ghost, so labels never overlap
                labels.append(((px[0], px[1] - 50 - 34 * k), (gc.label or g.name) + end, gc.color))
        slow = ""
        for w in cfg.slowmo:
            if w.t0 <= tt < w.t1:
                slow = f"SLOW MOTION {w.rate:g}x" + (f"  {w.label}" if w.label else "")
        ch = rp.ch
        rl = math.degrees(ch["rider_lean"][i]) if "rider_lean" in ch else 0.0
        readout = (f"t {rp.t[i]:5.2f} s   v {ch['speed'][i] * 3.6:5.1f} km/h   bike lean "
                   f"{math.degrees(ch['roll'][i]):+5.1f} deg   rider lean {rl:+4.1f} deg   cam {shot.kind}")
        cap = ""
        for e in cfg.explain:
            if e["t0"] <= tt < e["t1"]:
                cap = e["text"]
        img = hud.draw(img, title, sub, readout, slow, labels, legend, cap, (tt - tr[0]) / span, marks)
        if R.panel is not None:
            pan = R.panel.frame(rp.t[i], header=f"Telemetry   t = {rp.t[i]:5.2f} s")
            frame = np.concatenate([img, pan[: R.H, : R.WP]], axis=1)
        else:
            frame = img
        proc.stdin.write(np.ascontiguousarray(frame, dtype=np.uint8).tobytes())
        if quality_report and (n % q_every == 0 or (stills and tt >= stills[0])):
            qrows.append(Q.check_frame(R, tt, i, shot))
        while stills and tt >= stills[0]:
            sp = mp4path.with_name(mp4path.stem + f"_t{stills[0]:05.2f}.png")
            Image.fromarray(frame).save(sp)
            stills_out.append(str(sp))
            stills.pop(0)
    proc.stdin.close()
    proc.wait()
    rep = Q.summarise(R, qrows, cfg, mp4path, stills_out) if quality_report else {}
    R.close()
    return mp4path, stills_out, rep


def montage(videos, out, titles=None, size=(1920, 1080), fps=30):
    """Concatenate clips (paths, or (path, start, duration) excerpts) with 2 s title cards (re-encoded so cards
    and clips share one stream format)."""
    from PIL import Image, ImageDraw, ImageFont

    out = Path(out)
    tmp = out.parent / (out.stem + "_parts")
    tmp.mkdir(parents=True, exist_ok=True)
    parts = []
    for k, v in enumerate(videos):
        if titles:
            im = Image.new("RGB", size, (243, 241, 236))
            d = ImageDraw.Draw(im)
            f1, f2 = ImageFont.truetype(FONT_B, 64), ImageFont.truetype(FONT, 34)
            t1, t2 = titles[k]
            d.rectangle([140, 430, 156, 650], fill=(155, 45, 32))
            d.text((190, 440), t1, font=f1, fill=(28, 30, 34))
            d.text((192, 540), t2, font=f2, fill=(80, 84, 90))
            d.text((192, 600), "mushak-e-scooter  |  rea-hardware vehicle dynamics, phase 1", font=f2,
                   fill=(130, 130, 130))
            png = tmp / f"card{k}.png"
            im.save(png)
            card = tmp / f"card{k}.mp4"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(png), "-t", "2.0", "-r",
                            str(fps), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str(card)], check=True)
            parts.append(card)
        if isinstance(v, (tuple, list)):  # (video, start s, duration s): an excerpt
            src, ss, du = v
            cut = tmp / f"cut{k}.mp4"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(ss), "-i", str(src), "-t", str(du),
                            "-r", str(fps), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-an", str(cut)],
                           check=True)
            parts.append(cut)
        else:
            parts.append(Path(v))
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{Path(p).resolve()}'\n" for p in parts))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c:v",
                    "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-r", str(fps), str(out)], check=True)
    for p in tmp.iterdir():
        p.unlink()
    tmp.rmdir()
    return out


def describe_sources(R: Renderer):
    return json.dumps(R.geom.sources, default=str)
