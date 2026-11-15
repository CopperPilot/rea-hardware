"""Render configuration: one dataclass tree, loadable from / savable to YAML, with per-event presets.

Every field the agent or the owner may want to change for a video lives here.  ``RenderConfig.from_yaml(path)``
reads a partial YAML (unspecified fields keep their defaults); ``preset(event, ...)`` gives the event defaults.

    look:        environment ("road" textured asphalt + HDR sky, or "studio" neutral grid), quality, sun
    vehicle:     body panels (opaque / glass / hidden / section), frame colouring (none / von_mises / strain /
                 fatigue / temperature), section plane, part visibility
    overlays:    tyre force arrows, friction-circle usage, slip angle, suspension travel bars with bump-stop
                 warning, CoM marker, path trace, sensor glow, harness current glow / heat map hooks
    cameras:     a shot list (chase, side, top, trackside, onboard / dummy-eye), each with a time window
    timing:      slow-motion windows around key events
    telemetry:   panel channels (name, channel expression, unit, scale), layout
    ghosts:      comparison runs drawn as translucent vehicles + shaded bands in the plots
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PANEL_MODES = ("opaque", "glass", "hidden", "section")
FRAME_COLOURING = ("none", "von_mises", "strain", "fatigue", "temperature")
CAMERA_KINDS = ("chase", "side", "top", "trackside", "onboard", "orbit", "front34")


@dataclass
class Look:
    environment: str = "road"  # "road" (textured asphalt, HDR sky, painted features) or "studio" (neutral grid)
    hdri: str = "kloofendal_48d_partly_cloudy_puresky_2k.hdr"
    studio_hdri: str = "studio_small_09_2k.hdr"
    env_scale: float = 0.30  # HDR radiance scale (the sun is clipped out of the HDR and replaced by a shadowing light)
    sun_intensity: float = 4.2
    sky_scale: float = 4.0  # HDR radiance scale for the visible sky backdrop (filmic-mapped to LDR)
    sun_azimuth_deg: float = 125.0  # direction the sunlight comes FROM (world x-y plane): behind-left, so shadows fall towards the right-side cameras
    sun_elevation_deg: float = 52.0
    shadows: bool = True
    shadow_resolution: int = 4096
    tone_mapping: bool = True
    exposure: float = 1.0
    reflections: str = "auto"  # "on" / "off" / "auto" (on for studio and wet roads: mirrored geometry under a glossy floor)
    width: int = 1920
    height: int = 1080
    view_width: int = 1260  # 3D viewport width; the telemetry panel takes the rest
    fps: int = 30
    ssaa: bool = True
    crf: int = 18


@dataclass
class VehicleLook:
    body_panels: str = "glass"  # opaque / glass / hidden / section
    panel_alpha: float = 0.28
    frame_colouring: str = "none"  # none / von_mises / strain / fatigue / temperature (data via hooks.frame_field)
    frame_colour: str = "#9b2d20"  # powder-coat oxide red (structure stills use the same frame colour family)
    section: bool = False  # cut the vehicle (and dummy) with a plane: Adams-style section view
    section_normal: tuple = (0.0, 1.0, 0.0)  # in vehicle (chassis) axes; default: mid-plane cut, left half removed
    section_offset: float = 0.0  # [m] along the normal from the chassis mid-plane
    show_rider: bool = True
    show_pillion: bool = True  # only drawn for 2-up replays
    frame_source: str = "auto"  # "auto": phase-1 structure export if found, else rough_frame.yaml tubes
    parts_source: str = "auto"  # "auto": data/parts catalogue meshes if found, else stand-ins


@dataclass
class Overlays:
    tyre_forces: bool = True
    force_scale: float = 0.22  # [m per kN]
    friction_circle: bool = True
    slip_angle: bool = False
    suspension_bars: bool = True  # HUD bars in the panel, red when inside the bump-stop zone
    com_marker: bool = False
    path_trace: bool = True
    trace_seconds: float = 6.0
    sensors: bool = True  # glowing seat + helmet accelerometers (readings in the telemetry)
    harness_glow: bool = False  # hook: hooks.harness_current(t) -> {run: amps}; no harness yet
    heat_map: bool = False  # hook: hooks.temperature(t) -> per-part temperatures; no thermal coupling yet
    gravity_vector: bool = False
    labels: bool = True  # 3D callouts for overlays (force values, CoM)
    hud: bool = True  # top-left caption: event, variant, time, speed


@dataclass
class Shot:
    kind: str = "chase"  # chase / side / top / trackside / onboard / orbit / front34
    t0: float | None = None  # replay time window (None = from start / to end)
    t1: float | None = None
    distance: float = 4.2  # [m] camera distance (chase / side / orbit)
    height: float = 1.4  # [m] camera height above the road
    azimuth_deg: float = 0.0  # extra azimuth about the vehicle (+ = towards the vehicle's left)
    fov_deg: float = 38.0
    position: tuple | None = None  # trackside: fixed world position of the camera
    smooth: float = 0.06  # heading smoothing (0..1 per frame)


@dataclass
class SlowMo:
    t0: float
    t1: float
    rate: float = 0.25  # replay seconds per video second inside the window
    label: str = ""


@dataclass
class Channel:
    label: str
    expr: str  # channel name, or an expression over channels: "speed*3.6", "deg(roll)"
    unit: str = ""
    color: str = ""


@dataclass
class Plot:
    title: str
    channels: list = field(default_factory=list)  # list[Channel]
    ylim: tuple | None = None
    hlines: list = field(default_factory=list)  # [(value, label)] reference lines (limits, pass marks)


@dataclass
class Telemetry:
    plots: list = field(default_factory=list)  # list[Plot]
    window_s: float | None = None  # rolling time window (None: whole run with a moving cursor)
    font_px: int = 15  # tick label size at 1080p (readability gate: >= 13)
    theme: str = "light"


@dataclass
class Ghost:
    replay: str  # path to another replay of the same event
    label: str = ""
    color: str = "#3a7bd5"
    alpha: float = 0.22


@dataclass
class RenderConfig:
    title: str = ""
    subtitle: str = ""
    look: Look = field(default_factory=Look)
    vehicle: VehicleLook = field(default_factory=VehicleLook)
    overlays: Overlays = field(default_factory=Overlays)
    shots: list = field(default_factory=lambda: [Shot()])
    slowmo: list = field(default_factory=list)
    telemetry: Telemetry = field(default_factory=Telemetry)
    ghosts: list = field(default_factory=list)
    band_from_ghosts: bool = True  # shade min/max of the ghost runs in the plots
    t_range: tuple | None = None
    stills: tuple = ()  # replay times to also save as PNG
    explain: list = field(default_factory=list)  # [{t0, t1, text}] captions explaining the result (overlay videos)

    # ------------------------------------------------------------------ yaml
    def to_dict(self):
        return dataclasses.asdict(self)

    def to_yaml(self, path=None):
        s = yaml.safe_dump(_plain(self.to_dict()), sort_keys=False)
        if path:
            Path(path).write_text(s)
        return s

    @classmethod
    def from_dict(cls, d: dict) -> RenderConfig:
        return _build(cls, d or {})

    @classmethod
    def from_yaml(cls, path_or_text) -> RenderConfig:
        p = Path(str(path_or_text))
        s = str(path_or_text)
        text = p.read_text() if ("\n" not in s and len(s) < 1024 and p.exists()) else s
        return cls.from_dict(yaml.safe_load(text) or {})

    def update(self, d: dict) -> RenderConfig:
        """Deep-merge a partial dict (e.g. from YAML) into a copy of this config."""
        base = self.to_dict()
        _deep(base, d)
        return RenderConfig.from_dict(base)


_LISTS = {("RenderConfig", "shots"): Shot, ("RenderConfig", "slowmo"): SlowMo, ("RenderConfig", "ghosts"): Ghost,
          ("Telemetry", "plots"): Plot, ("Plot", "channels"): Channel}


def _build(cls, d):
    kw = {}
    hints = {f.name: f for f in dataclasses.fields(cls)}
    for k, v in d.items():
        if k not in hints:
            raise KeyError(f"unknown render config field {cls.__name__}.{k}")
        sub = _LISTS.get((cls.__name__, k))
        default = hints[k].default_factory() if hints[k].default_factory is not dataclasses.MISSING else None
        if sub is not None:
            kw[k] = [x if dataclasses.is_dataclass(x) else _build(sub, x) for x in (v or [])]
        elif dataclasses.is_dataclass(default) and isinstance(v, dict):
            kw[k] = _build(type(default), v)
        elif isinstance(v, list) and k in ("section_normal", "position", "t_range", "ylim", "stills"):
            kw[k] = tuple(v)
        else:
            kw[k] = v
    return cls(**kw)


def _deep(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            _deep(a[k], v)
        else:
            a[k] = v


def _plain(o):
    if isinstance(o, dict):
        return {k: _plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_plain(v) for v in o]
    if hasattr(o, "item") and not isinstance(o, (str, bytes)):  # numpy scalars
        return o.item()
    return o


# ---------------------------------------------------------------------------------------------- presets
def _ch(label, expr, unit="", color=""):
    return Channel(label, expr, unit, color)


def default_plots(event: str) -> list:
    speed = Plot("Speed", [_ch("speed", "speed*3.6", "km/h", "#1f5fa8")])
    lean = Plot("Lean / steer / rider", [_ch("bike lean", "deg(roll)", "deg", "#d9822b"),
                                        _ch("rider lean (rel)", "deg(rider_lean)", "deg", "#7a3ea1"),
                                        _ch("steer x5", "5*deg(steer)", "deg", "#2e8b57")])
    travel = Plot("Suspension travel", [_ch("fork", "fork_travel*1000", "mm", "#7a3ea1"),
                                        _ch("rear wheel", "rear_travel*1000", "mm", "#13867f")],
                  hlines=[])
    loads = Plot("Tyre load", [_ch("front Fz", "front_Fz/1000", "kN", "#c0392b"),
                               _ch("rear Fz", "rear_Fz/1000", "kN", "#1f5fa8")])
    accel = Plot("Accelerometers (vertical)", [_ch("seat", "seat_az/9.81", "g", "#c27c0e"),
                                               _ch("helmet", "helmet_az/9.81", "g", "#b3245b")])
    slip = Plot("Rear slip / friction use", [_ch("rear slip", "rear_kappa*100", "%", "#c27c0e"),
                                             _ch("rear mu use", "rear_mu_use*100", "%", "#5d6d7e")],
                hlines=[(10.0, "10 % slip limit")])
    lat = Plot("Lateral", [_ch("a_y", "speed*yaw_rate/9.81", "g", "#c27c0e"),
                           _ch("steer torque", "in_steer_torque/10", "x10 N m", "#5d6d7e")])
    if event in ("D1", "D2"):
        return [speed, slip, loads, Plot("Pitch / rider hunch", [_ch("pitch", "deg(pitch)", "deg", "#d9822b"),
                                                                 _ch("rider hunch", "deg(rider_hunch)", "deg",
                                                                     "#7a3ea1")])]
    if event in ("D3", "D4"):
        return [speed, lean, lat, loads]
    if event == "D10":
        return [Plot("Steer (wobble)", [_ch("steer", "deg(steer)", "deg", "#2e8b57"),
                                        _ch("pulse torque /10", "in_pulse_torque/10", "x10 N m", "#5d6d7e")]),
                Plot("Frame compliance", [_ch("twist x10", "10*deg(frame_twist)", "deg", "#c0392b"),
                                          _ch("bend x10", "10*deg(frame_bend)", "deg", "#1f5fa8")]),
                Plot("Roll / yaw rate", [_ch("bike lean", "deg(roll)", "deg", "#d9822b"),
                                         _ch("yaw rate", "deg(yaw_rate)", "deg/s", "#7a3ea1")]),
                Plot("Front tyre", [_ch("Fy", "front_Fy/1000", "kN", "#c0392b"),
                                    _ch("Fz", "front_Fz/1000", "kN", "#5d6d7e")])]
    return [travel, loads, accel, Plot("Pitch / rider hunch", [_ch("pitch", "deg(pitch)", "deg", "#d9822b"),
                                                               _ch("rider hunch", "deg(rider_hunch)", "deg",
                                                                   "#7a3ea1")])]


def preset(event: str, **over) -> RenderConfig:
    """Event defaults (BikeSim-style engineering view)."""
    cfg = RenderConfig(telemetry=Telemetry(plots=default_plots(event)))
    if event == "D1":
        cfg.shots = [Shot("front34", t1=1.2, distance=4.6, height=1.3, azimuth_deg=-25, fov_deg=36),
                     Shot("side", t0=1.2, t1=4.5, distance=6.0, height=1.0, fov_deg=36, azimuth_deg=180),
                     Shot("chase", t0=4.5, distance=5.5, height=1.7, azimuth_deg=-35, fov_deg=40)]
    elif event == "D3":
        cfg.shots = [Shot("chase", t1=6.0, distance=5.2, height=2.0, azimuth_deg=-30, fov_deg=42),
                     Shot("trackside", t0=6.0, t1=14.0, position=(-2.0, -21.0, 3.2), fov_deg=34),
                     Shot("top", t0=14.0, t1=20.0, height=8.0, fov_deg=45),
                     Shot("onboard", t0=20.0, t1=24.0, fov_deg=78),
                     Shot("chase", t0=24.0, distance=5.2, height=2.0, azimuth_deg=30, fov_deg=42)]
    elif event == "D10":
        cfg.shots = [Shot("front34", distance=3.6, height=1.5, azimuth_deg=-30, fov_deg=36)]
    else:
        # right side: the rev-6 rear shock is on the right (owner, 10 Nov), the gear case on the left
        cfg.shots = [Shot("side", distance=7.2, height=1.0, fov_deg=30, azimuth_deg=-6)]
    for k, v in over.items():
        setattr(cfg, k, v)
    return cfg
