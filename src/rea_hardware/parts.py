"""Bought parts whose published drawing we model exactly, so every build places the same geometry.

Raspberry Pi AI Camera (SC1174), from its product brief p.4 "Physical specification" (RP-008147-DS-1,
https://pip-assets.raspberrypi.com/categories/1044-raspberry-pi-ai-camera/documents/RP-008147-DS-1-ai-camera-product-brief.pdf):

    board 25 x 23.862 mm, four Ø2.2 mm holes (Ø4.75 mm pads) 2.0 mm in from the sides and 2.0 / 14.5 mm in from the
    edge opposite the cable socket; sensor module 12.8 x 19.5 mm from the socket edge, holder 12 x 12.5 mm;
    lens Ø5.75 mm centred across, on the second hole row; 15-pin 1.0 mm socket 19.61 mm wide, 5.71 mm deep, 2.75 mm
    below the board, centred across; a 1.12 mm board (Camera Module 3's drawing, same board) under a 1.0 mm module
    plate. The side-view depths (6.98, 3.875, 2.75) are Camera Module 3's figures reused; the brief's table gives
    11.9 mm overall, so the lens front sits 11.9 - 2.75 = 9.15 mm above the board's underside. Field of view
    66.3 x 52.3 deg (+-3). The cable leaves through the socket edge with its contacts towards the camera board.

Pin 1 (Raspberry Pi camera documentation: "holding the camera board with the lens facing down and the connector
facing to your right, pin 1 is the pin closest to you"): at the +x end of the socket in the frame below. Pinout
(15 x 1.0 mm): 1 GND, 2/3 D0 N/P, 4 GND, 5/6 D1 N/P, 7 GND, 8/9 clock N/P, 10 GND, 11 CAM_IO0 (power enable),
12 CAM_IO1, 13 SCL, 14 SDA, 15 3V3.

The drawing shows nothing else under the board; Camera Module 3 (same board) has parts up to 1.85 mm there, kept
here as a slab so height checks stay on the safe side.

Canonical frame: x across the 25 mm width, y from the socket edge (y = 0) to the far edge, z = 0 at the board's
underside (facing the host board), the lens looking +z. ``ai_camera`` places it: centre of the board at ``center``
(world x, y), underside at ``z_underside``, turned ``rot_deg`` counter-clockwise about +z (0: the cable leaves
towards world -y; 90: towards +x; 180: +y; 270: -x).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import cad

W, H = 25.0, 23.862
PCB_T = 1.12
PLATE_T = 1.0
DEPTH = 11.9  # the brief's table (lens front to the socket's underside)
HOLDER_ABOVE_PLATE = 3.875
SOCKET_W, SOCKET_D, SOCKET_H = 19.61, 5.71, 2.75
UNDER_PARTS_H = 1.85  # Camera Module 3's tallest underside part (not on the AI Camera drawing; kept to be safe)
HOLES = [(2.0, H - 2.0), (W - 2.0, H - 2.0), (2.0, H - 14.5), (W - 2.0, H - 14.5)]
HOLE_D, PAD_D = 2.2, 4.75
LENS = (W / 2, H - 14.5)
LENS_D = 5.75
HFOV, VFOV, FOV_TOL = 66.3, 52.3, 3.0
LENS_ABOVE_PLATE = DEPTH - SOCKET_H - PCB_T - PLATE_T  # 7.03 (the drawing's 6.98 is Camera Module 3's)
PIN1_X = W / 2 + 7.0  # pin k at W / 2 + 8 - k


@dataclass
class Placed:
    solid: object  # cad Manifold, world frame
    center: tuple[float, float]
    z_underside: float
    rot_deg: float
    holes: list[list[float]] = field(default_factory=list)  # world x, y of the four M2 holes
    socket_rect: list[float] = field(default_factory=list)  # world [x0, y0, x1, y1] of the socket strip (plan)
    outline_rect: list[float] = field(default_factory=list)  # world [x0, y0, x1, y1] of the camera board (plan)
    connector: dict = field(default_factory=dict)  # spec PartConnector fields (world frame)
    lens: dict = field(default_factory=dict)  # spec Lens fields (world frame)

    def purchased_fields(self) -> dict:
        """What the spec's `purchased` entry for the camera needs (dims/position are the world bounding box)."""
        lo, hi = np.asarray(self._bounds[0]), np.asarray(self._bounds[1])
        return {"dims_mm": np.round(hi - lo, 3).tolist(), "position_mm": np.round(lo, 3).tolist(),
                "connectors": [self.connector], "lens": self.lens}

    _bounds: tuple = ((0, 0, 0), (0, 0, 0))


def _local_solid():
    pcb = cad.rounded_box(W, H, PCB_T, r=1.0, at=(0, 0, 0))
    for x, y in HOLES:
        pcb = pcb - cad.hole(x, y, d=HOLE_D, depth=PCB_T + 1.0, z0=-0.5)
    socket = cad.box(SOCKET_W, SOCKET_D, SOCKET_H, at=((W - SOCKET_W) / 2, 0.0, -SOCKET_H))
    under = cad.box(W - 2 * 3.0, H - SOCKET_D - 4.6, UNDER_PARTS_H, at=(3.0, SOCKET_D + 0.4, -UNDER_PARTS_H))
    for x, y in HOLES:  # keep the spacer pads clear
        under = under - cad.cylinder(PAD_D / 2 + 0.3, UNDER_PARTS_H + 1.0, at=(x, y, -UNDER_PARTS_H - 0.5))
    plate = cad.box(12.8, 19.5, PLATE_T, at=(W / 2 - 6.4, 0.0, PCB_T))
    z_plate = PCB_T + PLATE_T
    holder = cad.box(12.0, 12.5, HOLDER_ABOVE_PLATE, at=(W / 2 - 6.0, LENS[1] - 6.25, z_plate))
    barrel = cad.cylinder(LENS_D / 2, LENS_ABOVE_PLATE - HOLDER_ABOVE_PLATE,
                          at=(LENS[0], LENS[1], z_plate + HOLDER_ABOVE_PLATE))
    return cad.union(pcb, socket, under, plate, holder, barrel)


def _rot(rot_deg: float) -> np.ndarray:
    t = np.radians(rot_deg)
    return np.array([[np.cos(t), -np.sin(t), 0], [np.sin(t), np.cos(t), 0], [0, 0, 1]])


def ai_camera(center: tuple[float, float], z_underside: float, rot_deg: float = 0.0) -> Placed:
    """The AI Camera placed in the world frame (see the module docstring), with its connector and lens for the
    spec and the plan rectangles for height zones and keepouts."""
    if rot_deg % 90:
        raise ValueError("rot_deg must be a multiple of 90")
    R = _rot(rot_deg)
    c = np.array([center[0], center[1], z_underside], float)

    def w(p):  # canonical point -> world
        return R @ (np.asarray(p, float) - np.array([W / 2, H / 2, 0.0])) + c

    def wdir(v):
        return np.round(R @ np.asarray(v, float), 6) + 0.0

    solid = _local_solid().translate([-W / 2, -H / 2, 0.0]).rotate([0.0, 0.0, float(rot_deg)])
    solid = solid.translate([float(c[0]), float(c[1]), float(c[2])])

    def rect(x0, y0, x1, y1):
        pts = np.array([w((x, y, 0)) for x in (x0, x1) for y in (y0, y1)])
        return np.round([pts[:, 0].min(), pts[:, 1].min(), pts[:, 0].max(), pts[:, 1].max()], 3).tolist()

    lens_at = w((LENS[0], LENS[1], PCB_T + PLATE_T + LENS_ABOVE_PLATE))
    corners = np.array([w((x, y, z)) for x in (0, W) for y in (0, H) for z in (-SOCKET_H, DEPTH - SOCKET_H)])
    p = Placed(
        solid=solid, center=(float(center[0]), float(center[1])), z_underside=float(z_underside), rot_deg=rot_deg,
        holes=[np.round(w((x, y, 0))[:2], 3).tolist() for x, y in HOLES],
        socket_rect=rect((W - SOCKET_W) / 2, 0.0, (W + SOCKET_W) / 2, SOCKET_D),
        outline_rect=rect(0.0, 0.0, W, H),
        connector={"id": "J_CAM", "at_mm": np.round(w((W / 2, 0.0, -SOCKET_H / 2)), 3).tolist(), "pins": 15,
                   "pitch_mm": 1.0, "kind": "fpc 15 x 1.0 mm ZIF, contacts towards the camera board",
                   "mouth": wdir((0, -1, 0)).tolist(), "long_axis": wdir((1, 0, 0)).tolist(),
                   "contacts_face": [0.0, 0.0, 1.0],
                   "pin1_mm": np.round(w((PIN1_X, 0.0, -SOCKET_H / 2)), 3).tolist()},
        lens={"at_mm": np.round(lens_at, 3).tolist(), "axis": [0.0, 0.0, 1.0], "h_axis": wdir((1, 0, 0)).tolist(),
              "hfov_deg": HFOV, "vfov_deg": VFOV, "tol_deg": FOV_TOL, "diameter_mm": LENS_D},
    )
    p._bounds = (corners.min(axis=0), corners.max(axis=0))
    return p
