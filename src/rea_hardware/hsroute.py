"""A router for the critical nets, routed the way a layout engineer draws them (v170).

FreeRouting is a fine tool for the last 70% of a board, but on high-speed nets it leaves staircases, splits a
differential pair over two layers, and knows nothing of a byte lane. This router does a narrow job well:

- **octilinear only** (0/45/90 degrees), with a cost on every bend, so routes are a few long straight runs;
- **the plan's layers only**: a group stays on the layer the routing plan gives it (plus its escape layer);
- **neck-down only inside the BGA field**: tracks there use the board's minimum width, and the class width outside;
- **pairs together**: the P half is routed with room for its partner, then the N half is routed alongside it at
  the pair pitch (width + gap), on the same layers; a pair whose halves end up apart is reported, not hidden;
- **buses in order**: a group's nets are routed one after another, each seeing the ones before as obstacles;
- **checked**: every new track is checked against the copper it must clear, and after writing, KiCad's DRC runs and
  any net with a new violation is taken out again.

It is a grid A* (default 0.025 mm cells) over (layer, x, y, direction). It does not tune lengths: that is the next
step of the plan (``tune``), done once the topology is final.
"""

from __future__ import annotations

import heapq
import math
import os
import re
import shutil
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from . import hispeed
from . import routing as rt
from . import sexpr as sx

try:
    from . import astar_nb as _astar_nb

    _FAST = _astar_nb.astar_cells if _astar_nb.AVAILABLE and os.environ.get("REA_ASTAR_NUMBA", "1") != "0" else None
except Exception:  # noqa: BLE001
    _FAST = None

DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]  # index = 45-degree steps
SQ2 = math.sqrt(2)
# v175: tracks neck down this far round the balls (playbook: the footprint + about 1 mm). Beyond the outer ring's
# dog-bone vias a full-width track has to thread between them, and zig-zags if it is not necked there.
NECK_MARGIN = 1.3
NECK_MERGE = 2.0  # mm: neck zones closer than this merge into one (v178)
NECK_BRIDGE = 2.5  # mm: a full-width run shorter than this between necked runs is necked too (v182)
DETOUR_SLACK = 2.0  # mm a lane connection may exceed detour_cap x its octilinear distance (breakout jogs; v182)
BREAKOUT_REACH = 2.5  # mm beyond the edge of a net's own pads where its escape layer may still be used (v176)


def _neck_box(a):
    """Where a track may neck down: the ball field's bounding box grown by NECK_MARGIN. v176: the union of the balls
    (as before) has holes, such as an LPDDR4's empty middle, so a track crossing the package necked, widened and
    necked again (tau-zero: up to 6 width changes per net; good boards change width once at the field edge)."""
    from shapely.geometry import box

    return box(*a.bbox).buffer(NECK_MARGIN, join_style=2)


@dataclass
class Settings:
    res: float = 0.025  # mm per cell
    bend45: float = 0.4  # cost of a 45-degree bend, in mm of track
    bend90: float = 1.5  # cost of a 90-degree bend
    via_cost: float = 2.5  # mm of track a new via is worth
    margin: float = 4.0  # mm of board round the net's pads searched
    max_expansions: int = 3_000_000
    cells: bool = True  # v173: one A* state per cell (astar_cells), not per (cell, direction)
    greed: float = 1.8  # weighted A*: heuristic x this (paths within a few % of optimal, far fewer expansions)
    breakout_only: bool = os.environ.get("REA_HSROUTE_BREAKOUT", "1") != "0"  # escape layers near pads only
    exact_escapes: bool = os.environ.get("REA_HSROUTE_ESCAPES", "1") != "0"  # v181: exact inner-layer BGA escapes
    # v182: no via past a net's via budget: "lanes" (default) for DDR byte lanes and their DQS pairs (a lane takes
    # the same two fan-out vias on every net, or the net stays unrouted for the next step), "1" everywhere, "0" never
    via_hard_mode: str = os.environ.get("REA_HSROUTE_VIA_HARD", "lanes")
    carve: bool = os.environ.get("REA_HSROUTE_CARVE", "1") != "0"  # v182: exact BGA channels opened in the grid
    margin_k: float = float(os.environ.get("REA_HSROUTE_MARGIN", "0.75"))  # grid safety margin, in cells
    detour_cap: float = float(os.environ.get("REA_HSROUTE_DETOUR_CAP", "1.6"))  # v182: lane nets; 0 = off
    escapes_first: bool = os.environ.get("REA_HSROUTE_ESCAPES_FIRST", "0") == "1"  # v182: every ball's escape planned
    # before any route (shortest way out of the field), the routes join escape ends
    pair_discount: float = 0.3  # cost factor for the N half on cells at the pair pitch from P
    lane_discount: float = float(os.environ.get("REA_HSROUTE_LANE_DISCOUNT", "1.0"))  # v182: byte-lane ribbon (off: 63 vs 65 routed)
    # v183 (11 Dec): inside a ball field a track keeps to the channels (0/90 degrees) except next to its own ball and via;
    # tau-zero 10L: DQ21's only channel out of U1 was cut by a byte-mate running at 45 degrees through the via field
    field_ortho: bool = os.environ.get("REA_HSROUTE_FIELD_ORTHO", "0") != "0"
    field_cost: float = float(os.environ.get("REA_HSROUTE_FIELD_COST", "1"))  # v182: track inside a ball field, away
    # from the net's own balls, costs this many times its length: a route leaves the field by the shortest way
    via_link: bool = False
    allowed_layers: tuple[str, ...] = ()  # explicit CLI trace layers, including pad escapes
    layer_cost: dict = field(default_factory=dict)  # layer -> cost factor (non-preferred layers > 1)


@dataclass
class Terminal:
    """Where a route may start or end: points on layers (a pad on its layers, its fan-out via on every layer)."""
    ref: str
    points: list[tuple[str, float, float]]
    centre: tuple[float, float]
    pads: tuple[str, ...] = ()

    def describe(self) -> str:
        if not self.pads:
            return f"{self.ref} at ({self.centre[0]:.3f}, {self.centre[1]:.3f})"
        suffix = f" (+{len(self.pads) - 4} more)" if len(self.pads) > 4 else ""
        return ", ".join(self.pads[:4]) + suffix


def _blocked_link(connected: list[Terminal], target: Terminal, sizes: dict) -> str:
    """Compare reachable regions without inferring which endpoint caused the blockage."""
    source = " / ".join(t.describe() for t in connected[:3])
    if len(connected) > 3:
        source += f" (+{len(connected) - 3} more pieces)"
    return (f"{source} to {target.describe()} disconnected on the search grid "
            f"({sizes['start']} vs {sizes['goal']} reachable cells)")


@dataclass
class Result:
    net: str
    ok: bool
    why: str = ""
    segments: list[dict] = field(default_factory=list)
    vias: list[dict] = field(default_factory=list)
    length: float = 0.0
    seconds: float = 0.0
    expansions: int = 0


# --------------------------------------------------------------------------------------------------- obstacles
class Window:
    """A rectangle of the board on a grid, with free-space rasters per layer."""

    def __init__(self, bd: rt.Board, box: tuple[float, float, float, float], layers: list[str], res: float,
                 origin: tuple[float, float] | None = None):
        x0, y0, x1, y1 = box
        if origin is not None:  # put a grid point exactly on the origin (the first pad's centre)
            ox, oy = origin
            x0 = ox - math.ceil((ox - x0) / res) * res
            y0 = oy - math.ceil((oy - y0) / res) * res
        self.bd, self.res, self.layers = bd, res, layers
        self.center_raster = False
        self.x0, self.y0 = x0, y0
        self.W = int(math.ceil((x1 - x0) / res)) + 1
        self.H = int(math.ceil((y1 - y0) / res)) + 1

    def cell(self, x: float, y: float) -> tuple[int, int]:
        return int(round((x - self.x0) / self.res)), int(round((y - self.y0) / self.res))

    def xy(self, i: int, j: int) -> tuple[float, float]:
        return self.x0 + i * self.res, self.y0 + j * self.res

    def raster(self, geoms) -> np.ndarray:
        """True where any of the shapely geometries covers a cell centre."""
        from PIL import Image, ImageDraw

        img = Image.new("1", (self.W, self.H), 0)
        dr = ImageDraw.Draw(img)
        r = self.res
        for g in geoms:
            if g.is_empty:
                continue
            polys = getattr(g, "geoms", [g])
            for p in polys:
                if p.geom_type != "Polygon":
                    continue
                # Pillow truncates coordinates. Round to nearest cell for narrow via channels.
                bias = .5 if self.center_raster else 0.0
                pts = [((x - self.x0) / r + bias, (y - self.y0) / r + bias) for x, y in p.exterior.coords]
                if len(pts) >= 3:
                    dr.polygon(pts, fill=1, outline=1)
                for hole in p.interiors:
                    hp = [((x - self.x0) / r, (y - self.y0) / r) for x, y in hole.coords]
                    if len(hp) >= 3:
                        dr.polygon(hp, fill=0)
        return np.array(img, dtype=bool)


def _copper(bd: rt.Board, layer: str, skip: set[str], bbox: tuple | None = None) -> list:
    """(geometry, kind) of every copper feature of other nets on ``layer``: pads, tracks, vias. ``bbox`` (x0, y0, x1,
    y1): only what comes near it (v183, 14 Dec: building every feature of the board for each window was 70% of a
    route's time on tau-zero)."""
    from shapely.geometry import LineString, Point

    if bbox is None:
        bx0 = by0 = -1e9
        bx1 = by1 = 1e9
    else:
        bx0, by0, bx1, by1 = bbox
    out = []
    for p in bd.pads:
        if p.net in skip and p.net:
            continue
        r = max(p.w, p.h)
        if p.x + r < bx0 or p.x - r > bx1 or p.y + r < by0 or p.y - r > by1:
            continue
        if p.on(layer):
            out.append(p.geom())
    for t in bd.tracks:
        if t.layer == layer and t.net not in skip:
            if max(t.a[0], t.b[0]) < bx0 or min(t.a[0], t.b[0]) > bx1 or max(t.a[1], t.b[1]) < by0 \
                    or min(t.a[1], t.b[1]) > by1:
                continue
            out.append(LineString([t.a, t.b]).buffer(t.w / 2, 8) if t.length > 0 else Point(t.a).buffer(t.w / 2))
    for v in bd.vias:
        if v.net not in skip and layer in bd.span(v):
            if v.x < bx0 or v.x > bx1 or v.y < by0 or v.y > by1:
                continue
            out.append(Point(v.x, v.y).buffer(v.size / 2, 12))
    return out


def _holes(bd: rt.Board, skip: set[str], layer: str | None = None) -> list:
    """Every drilled hole (vias, plated and unplated pad holes) as (x, y, radius), own nets' holes too (a new
    track may not pass closer than the hole clearance to its own net's other vias either, but those are its own
    copper, so only other nets' holes are kept). ``layer``: only holes that exist there (a blind via's drill stops
    at its span; v183, 15 Dec)."""
    out = []
    for v in bd.vias:
        if v.net not in skip and (layer is None or layer in bd.span(v)):
            out.append((v.x, v.y, v.drill / 2))
    for p in bd.pads:
        if p.drill and (p.net not in skip or not p.net):
            out.append((p.x, p.y, p.drill / 2))
    return out


def free_space(win: Window, bd: rt.Board, layer: str, skip: set[str], infl: float, hole_infl: float,
               edge: float) -> np.ndarray:
    """Cells where a track centre may go on ``layer``: away from other nets' copper by ``infl``, from holes by
    ``hole_infl`` (both include half the track width), and inside the board by ``edge``."""
    from shapely.geometry import Point, box
    from shapely.prepared import prep

    m = 1.0 + infl
    bb = (win.x0 - m, win.y0 - m, win.x0 + win.W * win.res + m, win.y0 + win.H * win.res + m)
    wb = box(win.x0 - 1, win.y0 - 1, win.x0 + win.W * win.res + 1, win.y0 + win.H * win.res + 1)
    pw = prep(wb)
    geoms = [g.buffer(infl, 6) for g in _copper(bd, layer, skip, bb) if pw.intersects(g)]
    wx0, wy0, wx1, wy1 = wb.bounds
    geoms += [Point(x, y).buffer(r + hole_infl, 12) for x, y, r in _holes(bd, skip, layer)
              if wx0 < x < wx1 and wy0 < y < wy1]
    blocked = win.raster(geoms)
    if bd.outline is not None:
        inside = win.raster([bd.outline.buffer(-edge)])
        blocked |= ~inside
    return ~blocked


# --------------------------------------------------------------------------------------------------- search
def astar(win: Window, free: list[bytes], starts: list[tuple[int, int, int]], goals: set[int],
          goal_pts: list[tuple[int, int]], st: Settings, via_free: bytes | None, layer_cost: list[float],
          cost_field: list[bytes] | None = None, discount: float = 1.0,
          field_mask: bytes | None = None, field_k: float = 1.0, diag_block: bytes | None = None,
          cost_table: list[float] | None = None) -> tuple[list[tuple[int, int, int]] | None, int]:
    """A* on (layer, x, y, dir). ``free[ly]`` is a bytes raster (1 = free) per layer; goals are flat cell ids
    ``(ly*H + y)*W + x``. Returns the path of (layer, x, y) cells and the number of expansions."""
    W, H = win.W, win.H
    L = len(free)
    res = win.res
    b45, b90, bvia = st.bend45 / res, st.bend90 / res, st.via_cost / res
    hmin = min(min(layer_cost), discount if cost_field else 1.0)

    # one target point (the goals' centre: they are the cells of one pad or via), weighted (see Settings.greed)
    gx0 = sum(p[0] for p in goal_pts) / len(goal_pts)
    gy0 = sum(p[1] for p in goal_pts) / len(goal_pts)
    hk = hmin * st.greed
    k2 = SQ2 - 1

    def h(x, y):
        dx = x - gx0 if x > gx0 else gx0 - x
        dy = y - gy0 if y > gy0 else gy0 - y
        return (dx + k2 * dy if dx > dy else dy + k2 * dx) * hk

    openq: list = []
    g: dict[int, float] = {}
    parent: dict[int, int] = {}
    for (ly, x, y) in starts:
        if not (0 <= x < W and 0 <= y < H):
            continue
        for d in range(8):
            s = ((ly * H + y) * W + x) * 9 + d
            g[s] = 0.0
            parent[s] = -1
            heapq.heappush(openq, (h(x, y), 0.0, s))
    steps = [(dx, dy, SQ2 if dx and dy else 1.0) for dx, dy in DIRS]
    n = 0
    goal_state = None
    while openq:
        f, gc, s = heapq.heappop(openq)
        if gc > g.get(s, 1e18):
            continue
        n += 1
        if n > st.max_expansions:
            break
        cell, d = divmod(s, 9)
        if cell in goals:
            goal_state = s
            break
        ly, rem = divmod(cell, H * W)
        y, x = divmod(rem, W)
        lc = layer_cost[ly]
        fr = free[ly]
        cf = cost_field[ly] if cost_field else None
        for nd in (d, (d + 1) % 8, (d + 7) % 8, (d + 2) % 8, (d + 6) % 8):
            dx, dy, ln = steps[nd]
            nx, ny = x + dx, y + dy
            if not (0 <= nx < W and 0 <= ny < H):
                continue
            ni = (ly * H + ny) * W + nx
            ri = ny * W + nx
            if not fr[ri]:
                continue
            if dx and dy and not (fr[y * W + nx] or fr[ny * W + x]):
                continue
            if dx and dy and diag_block is not None and (diag_block[ri] or diag_block[y * W + x]):
                continue  # no diagonal squeeze between two blocked cells
            turn = (nd - d) % 8
            c = ln * lc
            if cf is not None and cf[ri]:
                c *= cost_table[cf[ri]] if cost_table is not None else discount
            if field_mask is not None and field_mask[ri]:
                c *= field_k
            if turn in (1, 7):
                c += b45
            elif turn in (2, 6):
                c += b90
            ns = ni * 9 + nd
            ng = gc + c
            if ng < g.get(ns, 1e18):
                g[ns] = ng
                parent[ns] = s
                heapq.heappush(openq, (ng + h(nx, ny), ng, ns))
        # a via: change layer here (direction kept)
        if via_free is not None and L > 1 and via_free[rem]:
            for nl in range(L):
                if nl == ly or not free[nl][rem]:
                    continue
                ni = (nl * H + y) * W + x
                ns = ni * 9 + d
                ng = gc + bvia
                if ng < g.get(ns, 1e18):
                    g[ns] = ng
                    parent[ns] = s
                    heapq.heappush(openq, (ng + h(x, y), ng, ns))
    if goal_state is None:
        return None, n
    path = []
    s = goal_state
    while s != -1:
        cell = s // 9
        ly, rem = divmod(cell, H * W)
        y, x = divmod(rem, W)
        if not path or path[-1] != (ly, x, y):
            path.append((ly, x, y))
        s = parent[s]
    path.reverse()
    return path, n


def astar_cells(win: Window, free: list[bytes], starts: list[tuple[int, int, int]], goals: set[int],
                goal_pts: list[tuple[int, int]], st: Settings, via_free: bytes | None, layer_cost: list[float],
                cost_field: list[bytes] | None = None, discount: float = 1.0,
          field_mask: bytes | None = None, field_k: float = 1.0, diag_block: bytes | None = None,
          cost_table: list[float] | None = None, via_soft_k: float = 1.0, blind_top=None,
                blind_bot=None, blind_core=None) -> tuple[list[tuple[int, int, int]] | None, int]:
    """A* with one state per cell (v173): the direction a cell was reached from is kept beside it and the bend cost
    is charged from that. Not exactly optimal for bend counts (a cell is settled by its first cheap arrival), but
    about eight times fewer states than ``astar``; string pulling straightens what is left."""
    if _FAST is not None:  # v183 (14 Dec): the compiled twin (numba), same search
        return _FAST(win, free, starts, goals, goal_pts, st, via_free, layer_cost, cost_field, discount, field_mask,
                     field_k, diag_block, cost_table, via_soft_k, blind_top, blind_bot, blind_core)
    return _astar_cells_py(win, free, starts, goals, goal_pts, st, via_free, layer_cost, cost_field, discount,
                           field_mask, field_k, diag_block, cost_table, via_soft_k, blind_top, blind_bot, blind_core)


SOFT_VIAS = os.environ.get("REA_SOFT_VIAS", "1") != "0"
# v183 (15 Dec): new vias may be blind (outer layer down two, the HDI spans via_shorten uses) where no through via fits.
# Via raster bits: 1 through, 2 through over movable copper (negotiation), 4 top blind, 8 bottom blind.
BLIND_VIAS = os.environ.get("REA_BLIND_VIAS", "0") != "0"


BLIND_LAYERS = int(os.environ.get("REA_BLIND_LAYERS", "3"))  # layers a blind via spans from the outer one (3: down two)


def core_span(copper: list[str]) -> list[str]:
    """Buried core via (REA_CORE_VIAS=1): from the top span's last layer to the bottom span's first (three-stage HDI
    3+N+3: In3-In6 on 10 layers). A top blind, a core and a bottom blind via stacked cross the board where no through
    via fits (tau-zero: SoC balls whose nets go to bottom-side parts)."""
    if os.environ.get("REA_CORE_VIAS", "0") == "0":
        return []
    k = BLIND_LAYERS
    return list(copper[k - 1:len(copper) - k + 1]) if len(copper) >= 2 * k else []


def blind_spans(copper: list[str]) -> tuple[list[str], list[str]]:
    """Layers of the top and bottom blind spans (the outer layer and BLIND_LAYERS - 1 below it)."""
    k = BLIND_LAYERS
    return (list(copper[:k]), list(copper[-k:])) if len(copper) >= 2 * k else ([], [])
SOFT_VIA_K = 2.0  # a via over movable copper crosses several layers' tracks: costed above one soft cell


def _astar_cells_py(win, free, starts, goals, goal_pts, st, via_free, layer_cost, cost_field=None, discount=1.0,
                    field_mask=None, field_k=1.0, diag_block=None, cost_table=None, via_soft_k=1.0, blind_top=None,
                    blind_bot=None, blind_core=None):
    W, H = win.W, win.H
    L = len(free)
    res = win.res
    b45, b90, bvia = st.bend45 / res, st.bend90 / res, st.via_cost / res
    hmin = min(min(layer_cost), discount if cost_field else 1.0)
    gx0 = sum(p[0] for p in goal_pts) / len(goal_pts)
    gy0 = sum(p[1] for p in goal_pts) / len(goal_pts)
    hk = hmin * st.greed
    k2 = SQ2 - 1

    def h(x, y):
        dx = x - gx0 if x > gx0 else gx0 - x
        dy = y - gy0 if y > gy0 else gy0 - y
        return (dx + k2 * dy if dx > dy else dy + k2 * dx) * hk

    openq: list = []
    g: dict[int, float] = {}
    came: dict[int, int] = {}
    dirof: dict[int, int] = {}
    for (ly, x, y) in starts:
        if not (0 <= x < W and 0 <= y < H):
            continue
        c0 = (ly * H + y) * W + x
        if c0 in g:
            continue
        g[c0] = 0.0
        came[c0] = -1
        dirof[c0] = -1
        heapq.heappush(openq, (h(x, y), 0.0, c0))
    steps = [(dx, dy, SQ2 if dx and dy else 1.0) for dx, dy in DIRS]
    closed = set()
    n = 0
    goal = None
    HW = H * W
    while openq:
        f, gc, cell = heapq.heappop(openq)
        if cell in closed:
            continue
        closed.add(cell)
        n += 1
        if n > st.max_expansions:
            break
        if cell in goals:
            goal = cell
            break
        ly, rem = divmod(cell, HW)
        y, x = divmod(rem, W)
        d = dirof[cell]
        lc = layer_cost[ly]
        fr = free[ly]
        cf = cost_field[ly] if cost_field else None
        for nd in range(8) if d < 0 else (d, (d + 1) % 8, (d + 7) % 8, (d + 2) % 8, (d + 6) % 8):
            dx, dy, ln = steps[nd]
            nx, ny = x + dx, y + dy
            if not (0 <= nx < W and 0 <= ny < H):
                continue
            ri = ny * W + nx
            if not fr[ri]:
                continue
            if dx and dy and not (fr[y * W + nx] or fr[ny * W + x]):
                continue
            if dx and dy and diag_block is not None and (diag_block[ri] or diag_block[y * W + x]):
                continue
            ni = ly * HW + ri
            if ni in closed:
                continue
            c = ln * lc
            if cf is not None and cf[ri]:
                c *= cost_table[cf[ri]] if cost_table is not None else discount
            if field_mask is not None and field_mask[ri]:
                c *= field_k
            if d >= 0:
                turn = (nd - d) % 8
                if turn in (1, 7):
                    c += b45
                elif turn in (2, 6):
                    c += b90
            ng = gc + c
            if ng < g.get(ni, 1e18):
                g[ni] = ng
                came[ni] = cell
                dirof[ni] = nd
                heapq.heappush(openq, (ng + h(nx, ny), ng, ni))
        if via_free is not None and L > 1 and via_free[rem]:
            vv = via_free[rem]
            for nl in range(L):
                if nl == ly or not free[nl][rem]:
                    continue
                # hard: through (1) or a blind/core span (4/8/16) holding both layers; soft (negotiation, a via
                # over movable copper, at the pressure's cost): 2 through, 32/64/128 the same spans
                tp = bool(blind_top and blind_top[ly] and blind_top[nl])
                bt = bool(blind_bot and blind_bot[ly] and blind_bot[nl])
                co = bool(blind_core and blind_core[ly] and blind_core[nl])
                if vv & 1 or (vv & 4 and tp) or (vv & 8 and bt) or (vv & 16 and co):
                    vc = bvia
                elif vv & 2 or (vv & 32 and tp) or (vv & 64 and bt) or (vv & 128 and co):
                    vc = bvia * via_soft_k
                else:
                    continue
                ni = nl * HW + rem
                if ni in closed:
                    continue
                ng = gc + vc
                if ng < g.get(ni, 1e18):
                    g[ni] = ng
                    came[ni] = cell
                    dirof[ni] = d
                    heapq.heappush(openq, (ng + h(x, y), ng, ni))
    if goal is None:
        return None, n
    path = []
    c = goal
    while c != -1:
        ly, rem = divmod(c, HW)
        y, x = divmod(rem, W)
        path.append((ly, x, y))
        c = came[c]
    path.reverse()
    return path, n


def _reachable(win: Window, free, via_free: bytes | None, starts, goals, sizes: dict | None = None) -> bool:
    """Is any goal cell in the same free region as a start, with regions on different layers joined where a via may
    go? (Connected components: a blocked net fails in milliseconds instead of exhausting the search.)"""
    from scipy import ndimage

    W, H = win.W, win.H
    labels, offset, parent = [], 0, {}
    eight = np.ones((3, 3), dtype=int)
    for f in free:
        a = np.frombuffer(bytes(f), dtype=np.uint8).reshape(H, W)
        lab, n = ndimage.label(a, structure=eight)
        lab = np.where(lab > 0, lab + offset, 0)
        labels.append(lab)
        offset += n

    def find(x):
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    if via_free is not None and len(labels) > 1:
        vf = np.frombuffer(via_free, dtype=np.uint8).reshape(H, W).astype(bool)
        stack = np.stack(labels)
        cols = stack[:, vf]  # (layers, via cells)
        pairs = set()
        for i in range(cols.shape[1]):
            ids = [int(x) for x in cols[:, i] if x]
            for a_, b_ in zip(ids, ids[1:], strict=False):
                pairs.add((a_, b_))
        for a_, b_ in pairs:
            ra, rb = find(a_), find(b_)
            if ra != rb:
                parent[ra] = rb
    start_ids = {find(int(labels[ly][y, x])) for ly, x, y in starts
                 if 0 <= x < W and 0 <= y < H and labels[ly][y, x]}
    goal_ids = set()
    for gid in goals:
        ly, rem = divmod(gid, H * W)
        y, x = divmod(rem, W)
        if labels[ly][y, x]:
            g = find(int(labels[ly][y, x]))
            if g in start_ids:
                return True
            goal_ids.add(g)
    if sizes is not None:
        # free cells each side can reach: the smaller side is the piece that is walled in (v183, 15 Dec: why-open
        # blamed CP12 for Net-(U2-GPO) on tau-zero, the agent moved CP12, and the PMIC pin was the enclosed one)
        cnt: dict[int, int] = {}
        for lab in labels:
            ids, n = np.unique(lab[lab > 0], return_counts=True)
            for i, c in zip(ids.tolist(), n.tolist(), strict=False):
                r = find(i)
                cnt[r] = cnt.get(r, 0) + c
        sizes["start"] = sum(cnt.get(i, 0) for i in start_ids)
        sizes["goal"] = sum(cnt.get(i, 0) for i in goal_ids)
    return False


def _polyline(path: list[tuple[int, int, int]]) -> list[tuple[int, list[tuple[int, int]]]]:
    """Cells -> runs per layer: [(layer, [corner cells])], corners only where the direction changes."""
    runs = []
    cur_l, pts = None, []
    for ly, x, y in path:
        if ly != cur_l:
            if pts:
                runs.append((cur_l, pts))
            cur_l, pts = ly, [(x, y)]
            continue
        if len(pts) >= 2:
            (ax, ay), (bx, by) = pts[-2], pts[-1]
            if (np.sign(bx - ax), np.sign(by - ay)) == (np.sign(x - bx), np.sign(y - by)):
                pts[-1] = (x, y)
                continue
        if (x, y) != pts[-1]:
            pts.append((x, y))
    if pts:
        runs.append((cur_l, pts))
    return runs


def _line_free(fr: bytes, W: int, a: tuple[int, int], b: tuple[int, int]) -> bool:
    (ax, ay), (bx, by) = a, b
    n = max(abs(bx - ax), abs(by - ay))
    for k in range(n + 1):
        x = ax + round((bx - ax) * k / n) if n else ax
        y = ay + round((by - ay) * k / n) if n else ay
        if not fr[y * W + x]:
            return False
    return True


def _octi_ok(a, b) -> bool:
    dx, dy = b[0] - a[0], b[1] - a[1]
    return dx == 0 or dy == 0 or abs(dx) == abs(dy)


def _dogleg(a, b, first_diag: bool):
    """The octilinear two-segment link a -> b: diagonal then straight, or straight then diagonal."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    m = min(abs(dx), abs(dy))
    diag = (a[0] + m * int(np.sign(dx)), a[1] + m * int(np.sign(dy)))
    if first_diag:
        return [a, diag, b] if diag not in (a, b) else [a, b]
    mid = (b[0] - m * int(np.sign(dx)), b[1] - m * int(np.sign(dy)))
    return [a, mid, b] if mid not in (a, b) else [a, b]


def _diag_ok(a, b, W: int, block: bytes | None) -> bool:
    """A 45-degree segment may not run through ``block`` (the ball-field interior, v183)."""
    if block is None or a[0] == b[0] or a[1] == b[1]:
        return True
    n = max(abs(b[0] - a[0]), abs(b[1] - a[1]))
    sx, sy = (b[0] - a[0]) // n, (b[1] - a[1]) // n
    return not any(block[(a[1] + k * sy) * W + a[0] + k * sx] for k in range(n + 1))


def _simplify(pts: list[tuple[int, int]], fr: bytes, W: int, block: bytes | None = None) -> list[tuple[int, int]]:
    """Pull the string: replace runs of corners by a straight octilinear line or one dogleg where that is free.
    This is what turns a staircase into one 45-degree run."""
    if len(pts) <= 2:
        return pts
    out = [pts[0]]
    i = 0
    while i < len(pts) - 1:
        best = i + 1
        best_path = [pts[i + 1]]
        for j in range(len(pts) - 1, i + 1, -1):
            a, b = pts[i], pts[j]
            if _octi_ok(a, b) and _line_free(fr, W, a, b) and _diag_ok(a, b, W, block):
                best, best_path = j, [b]
                break
            done = False
            for fd in (True, False):
                dl = _dogleg(a, b, fd)
                if all(_line_free(fr, W, p, q) and _diag_ok(p, q, W, block) for p, q in zip(dl, dl[1:], strict=False)):
                    # a dogleg replaces >= 2 corners only if it saves bends
                    if j - i >= 3:
                        best, best_path = j, dl[1:]
                        done = True
                        break
            if done:
                break
        out += best_path
        i = best
    # drop collinear points
    clean = [out[0]]
    for p in out[1:]:
        if len(clean) >= 2:
            a, b = clean[-2], clean[-1]
            if (np.sign(b[0] - a[0]), np.sign(b[1] - a[1])) == (np.sign(p[0] - b[0]), np.sign(p[1] - b[1])):
                clean[-1] = p
                continue
        if p != clean[-1]:
            clean.append(p)
    return clean


# --------------------------------------------------------------------------------------------------- nets
def terminals(bd: rt.Board, net: str, layers: list[str]) -> list[Terminal]:
    """One terminal per part the net touches: its pads on the allowed layers, plus its fan-out vias (own-net vias
    within 1.2 mm of the pad, connected to it) on every allowed layer they span."""
    out: dict[str, Terminal] = {}
    vias = [v for v in bd.vias if v.net == net]
    for p in bd.pads:
        if p.net != net:
            continue
        t = out.setdefault(p.ref, Terminal(p.ref, [], (p.x, p.y)))
        for L in layers:
            if p.on(L):
                t.points.append((L, p.x, p.y))
        for v in vias:
            if math.dist((v.x, v.y), (p.x, p.y)) <= 1.2:
                for L in layers:
                    if L in bd.span(v):
                        t.points.append((L, v.x, v.y))
    # v181: a dangling end of the net's own track (an exact escape out of a ball field, or a partial route) is where
    # the route continues: a point of the part it leads to
    ends: dict[tuple, int] = {}
    own = [tr for tr in bd.tracks if tr.net == net and tr.layer in layers]
    for tr in own:
        for q in (tr.a, tr.b):
            k = (tr.layer, round(q[0], 3), round(q[1], 3))
            ends[k] = ends.get(k, 0) + 1
    anchors = {(round(v.x, 3), round(v.y, 3)) for v in vias} | {(round(p.x, 3), round(p.y, 3)) for p in bd.pads
                                                                 if p.net == net}
    for (L, x, y), n in ends.items():
        if n != 1 or (x, y) in anchors:
            continue
        near = min(((math.dist((x, y), (p.x, p.y)), p.ref) for p in bd.pads if p.net == net), default=None)
        if near and near[0] <= 8.0 and near[1] in out:
            out[near[1]].points.append((L, x, y))
    return [t for t in out.values()]


def islands(bd: rt.Board, net: str, zones: list | None = None, every: bool = False) -> list[dict]:
    """v183: the net's connected pieces: pads, vias and tracks that touch, joined through the net's inner-layer zones
    (a plane connects every via and through-hole pad of the net inside its outline). Each piece: {"pads", "vias",
    "tracks"} (lists of the board's objects). One piece = the net is complete."""
    from shapely.geometry import LineString, Point

    pads = [p for p in bd.pads if p.net == net]
    vias = [v for v in bd.vias if v.net == net]
    tracks = [t for t in bd.tracks if t.net == net]
    items = [("p", p) for p in pads] + [("v", v) for v in vias] + [("t", t) for t in tracks]
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(i, j):
        a, b = find(i), find(j)
        if a != b:
            parent[a] = b

    geo = []
    for kind, o in items:
        if kind == "p":
            geo.append(o.geom())
        elif kind == "v":
            geo.append(Point(o.x, o.y).buffer(o.size / 2, 8))
        else:
            geo.append(LineString([o.a, o.b]).buffer(max(o.w / 2, 0.005), 4))

    def layers_of(kind, o):
        if kind == "p":
            return set(bd.copper) if o.kind == "thru_hole" else {L for L in bd.copper if o.on(L)}
        if kind == "v":
            return set(bd.span(o))
        return {o.layer}

    lay = [layers_of(k, o) for k, o in items]
    from shapely.strtree import STRtree

    tree = STRtree(geo) if geo else None
    for i in range(len(items)):
        for j in tree.query(geo[i].buffer(0.002)) if tree is not None else []:
            j = int(j)
            if j > i and lay[i] & lay[j] and geo[i].distance(geo[j]) < 0.002:
                join(i, j)
    for L, zn, poly, rule in zones or []:  # inner planes and outer pours alike (DRC after the refill is the judge)
        if rule or zn != net:
            continue
        inside = [i for i, (k, o) in enumerate(items) if L in lay[i] and k != "t" and poly.contains(geo[i].centroid)]
        for i in inside[1:]:
            join(inside[0], i)
    groups: dict[int, dict] = {}
    for i, (k, o) in enumerate(items):
        g = groups.setdefault(find(i), {"pads": [], "vias": [], "tracks": []})
        g[{"p": "pads", "v": "vias", "t": "tracks"}[k]].append(o)
    if every:  # track-only pieces too (dangling copper)
        return list(groups.values())
    return [g for g in groups.values() if g["pads"]] + [g for g in groups.values() if not g["pads"] and g["vias"]]


# v184: net -> predicate(layer, x, y) on terminal points. A CA/CK net to both channels of a x32 LPDDR4 is a tree; on
# one layer twelve such trees cannot be laid out without crossing (each tree's two branches enclose the others).
# Routed branch by branch instead: SoC -> channel A on one layer, SoC -> channel B on another, both from the SoC's
# fan-out via (three vias per net, one per end).
POINT_FILTER: dict = {}
DDR_SPACING = float(os.environ.get("REA_DDR_SPACING_W", "0") or 0)  # v185: centre-to-centre spacing in widths (3 = 3w)
# v184: net -> [(layer, x, y), ...]: a two-ended net is routed through these points in order (length targeting)
WAYPOINTS: dict = {}
# v184: net -> shapely polygon the net's route must stay inside (a byte lane's corridor between its two ball groups)
CORRIDOR: dict = {}


def island_terminals(bd: rt.Board, net: str, layers: list[str], zones: list | None = None) -> list[Terminal]:
    """One terminal per connected piece of the net (``islands``), with every pad, via and track point of the piece on
    the allowed layers: completion routes only join pieces, never re-route what is already connected."""
    out = []
    for k, g in enumerate(islands(bd, net, zones)):
        pts = []
        for p in g["pads"]:
            pts += [(L, p.x, p.y) for L in layers if p.on(L) or p.kind == "thru_hole"]
        for v in g["vias"]:
            pts += [(L, v.x, v.y) for L in layers if L in bd.span(v)]
        for t in g["tracks"]:
            if t.layer in layers:
                pts += [(t.layer, t.a[0], t.a[1]), (t.layer, t.b[0], t.b[1])]
        if not pts:
            continue
        cx = sum(x for _, x, _ in pts) / len(pts)
        cy = sum(y for _, _, y in pts) / len(pts)
        ref = g["pads"][0].ref if g["pads"] else f"island{k}"
        names = tuple(sorted({f"{p.ref}.{p.num}" for p in g["pads"] if p.num}))
        out.append(Terminal(f"{ref}#{k}", pts, (cx, cy), names))
    return out


def _branch_cells(win: Window, segments: list[dict], vias: list[dict]):
    """Only attach later branches to copper that survived simplification and channel snapping."""
    seen = set()
    for s in segments:
        layer = win.layers.index(s["layer"])
        ax, ay = s["a"]
        bx, by = s["b"]
        steps = max(1, math.ceil(max(abs(bx - ax), abs(by - ay)) / win.res))
        for k in range(steps + 1):
            x, y = ax + (bx - ax) * k / steps, ay + (by - ay) * k / steps
            i, j = win.cell(x, y)
            cell = (layer, i, j)
            if cell not in seen and math.dist(win.xy(i, j), (x, y)) <= s["w"] / 2:
                seen.add(cell)
                yield cell
    for via in vias:
        i, j = win.cell(via["x"], via["y"])
        for layer in via["layers"]:
            if layer in win.layers and (win.layers.index(layer), i, j) not in seen:
                yield win.layers.index(layer), i, j


def _ordered(terms: list[Terminal], *, narrow_first: bool = False) -> list[Terminal]:
    """Route the two farthest-apart terminals first, then attach the rest nearest-first (a short tree)."""
    if narrow_first and len(terms) == 2:
        # Start at the only escape. A plated pad is cheap as a goal but seeds a frontier on every layer.
        a, b = terms
        if (len(b.points) == 1 and len({layer for layer, _, _ in a.points}) > 1
                and len({(x, y) for _, x, y in a.points}) == 1):
            return [b, a]
    if len(terms) <= 2:
        return terms
    a, b = max(((x, y) for x in terms for y in terms if x is not y), key=lambda p: math.dist(p[0].centre, p[1].centre))
    rest = [t for t in terms if t is not a and t is not b]
    return [a, b] + sorted(rest, key=lambda t: min(math.dist(t.centre, a.centre), math.dist(t.centre, b.centre)))


@dataclass
class Job:
    nets: list[str]  # one net, or [P, N] for a pair
    width: float
    neck: float
    clearance: float
    gap: float = 0.0
    via: tuple[float, float] = (0.4, 0.2)
    layers: list[str] = field(default_factory=list)
    escape: list[str] = field(default_factory=list)  # breakout-only layers: a run there costs three times as much
    via_budget: int | None = None  # the group's via limit per net (fan-out vias count): beyond it a via costs 20x


class Router:
    def __init__(self, bd: rt.Board, st: Settings | None = None):
        self.bd = bd
        self.st = st or Settings()
        self.complete_nets: set[str] = set()  # v183: nets routed island to island (``route_groups(complete=True)``)
        self.zones: list = []
        # v183 (14 Dec): negotiated completion. Tracks and vias in ``soft_ids`` (ids) are passable at ``soft_k`` x the
        # cost; the caller rips up the nets the route crosses (``negotiate_open``)
        self.soft_ids: set[int] = set()
        self.soft_k: float = SOFT_K
        self.reserved: list = []
        self.avoid: list | None = None  # regions through traffic stays out of (None: REA_AVOID)
        self.soft_table: list[float] | None = None  # PathFinder: cost factor per soft level (1 + history)
        self.soft_hist = None  # PathFinder: (origin x, origin y, res, {layer: uint8 grid of conflicts})
        self.soft_cells: list = []  # (layer, x, y) of soft cells the last routes went through
        self.arrs = rt.arrays(bd)
        R = bd.rules
        self.min_clr = float(R.get("min_clearance", 0.1))
        self.hole_clr = float(R.get("min_hole_clearance", 0.25))
        self.edge = float(R.get("min_copper_edge_clearance", 0.3))
        self.hole_to_hole = float(R.get("min_hole_to_hole", 0.25))
        self.min_track = float(R.get("min_track_width", 0.1))

    def _avoid(self, win: Window, free: list[bytes], job: Job) -> list[bytes]:
        """v183 (14 Dec): regions (x0, y0, x1, y1) that nets with no pad inside stay out of (the agent's "keep the
        through traffic out of here"). Tau-zero: 147 mm of copper in the PMIC's area belonged to 26 nets passing
        through, the USB pairs among them, while the nets that end there had no room."""
        poly = CORRIDOR.get(job.nets[0])
        if poly is not None:  # v184: the net stays inside its lane's corridor (no loops round the ball fields)
            inside = win.raster([poly]).reshape(-1).astype(np.uint8)
            free = [(np.frombuffer(f, dtype=np.uint8) & inside).tobytes() for f in free]
        if self.reserved:
            # An explicit agent request takes precedence over ambient completion preferences.
            regions = self.reserved
        else:
            regions = self.avoid if self.avoid is not None else _env_regions()
        if not regions:
            return free
        from shapely.geometry import Point, box

        mine = [Point(p.x, p.y) for p in self.bd.pads if p.net in job.nets]
        if self.reserved:
            shut = [box(*r).buffer(job.width / 2 + win.res) for r in regions
                    if not any(box(*r).covers(q) for q in mine)]
        else:
            shut = [box(*r) for r in regions if not any(box(*r).buffer(0.3).contains(q) for q in mine)]
        if not shut:
            return free
        m = win.raster(shut).reshape(-1).astype(bool)
        if not m.any():
            return free
        keep = (~m).astype(np.uint8)
        return [(np.frombuffer(f, dtype=np.uint8) & keep).tobytes() for f in free]

    def _hist_window(self, win: Window, layer: str) -> np.ndarray:
        ox, oy, res, grids = self.soft_hist
        g = grids.get(layer)
        out = np.zeros((win.H, win.W), dtype=np.uint8)
        if g is None:
            return out
        i0, j0 = int(round((win.x0 - ox) / res)), int(round((win.y0 - oy) / res))
        a0, b0 = max(0, -i0), max(0, -j0)
        a1, b1 = min(win.W, g.shape[1] - i0), min(win.H, g.shape[0] - j0)
        if a0 < a1 and b0 < b1:
            out[b0:b1, a0:a1] = g[j0 + b0:j0 + b1, i0 + a0:i0 + a1]
        return out

    def _hard(self, net: str) -> bool:
        m = self.st.via_hard_mode
        return m == "1" or (m == "lanes" and net in getattr(self, "hard_nets", set()))

    def _neck_zone(self):
        """Where tracks neck down: every ball field's box grown by NECK_MARGIN, with gaps narrower than NECK_MERGE
        between them closed. v178: tau-zero's SoC and DRAM zones were 0.5 mm apart, and tracks crossing that gap
        widened for half a millimetre and necked again (the "blobs" in run 4's pictures)."""
        if getattr(self, "_nz", None) is None:
            from shapely.geometry import Polygon
            from shapely.ops import unary_union

            u = unary_union([_neck_box(a) for a in self.arrs]) if self.arrs else Polygon()
            self._nz = u.buffer(NECK_MERGE / 2, join_style=2).buffer(-NECK_MERGE / 2, join_style=2) if self.arrs else u
        return self._nz

    def job_for(self, nets: list[str], layers: list[str]) -> Job:
        c = rt.net_class(self.bd.rules, nets[0])
        w = float(c.get("track_width") or self.min_track)
        clr = max(float(c.get("clearance") or self.min_clr), self.min_clr)
        if DDR_SPACING and re.search(r"DDR|DRAM", str(c.get("name", "")), re.I):
            # v185: TI SPRAD06C 3w centre to centre outside the ball fields (inside them tracks neck to the board
            # minimum, which TI allows near the ends); KiCad's class clearance stays at the minimum for the breakout
            clr = max(clr, DDR_SPACING * w - w)
        gap = float(c.get("diff_pair_gap") or clr) if len(nets) == 2 else 0.0
        if len(nets) == 2:
            w = float(c.get("diff_pair_width") or w)
        via = (float(c.get("via_diameter") or 0.4), float(c.get("via_drill") or 0.2))
        return Job(nets, w, min(w, self.min_track), clr, gap, via, layers)

    def _window(self, nets: list[str], layers: list[str]) -> Window:
        pts = [(p.x, p.y) for p in self.bd.pads if p.net in nets]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        m = self.st.margin
        box = (min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m)
        if self.bd.outline is not None:
            bx0, by0, bx1, by1 = self.bd.outline.bounds
            box = (max(box[0], bx0), max(box[1], by0), min(box[2], bx1), min(box[3], by1))
        first = next(p for p in self.bd.pads if p.net == nets[0])
        return Window(self.bd, box, layers, self.st.res, origin=(first.x, first.y))

    def _free(self, win: Window, job: Job, skip: set[str], extra_w: float = 0.0) -> tuple[list[bytes], bytes]:
        """Free rasters per layer (full width outside ball fields, necked inside) and the via raster. ``extra_w``
        (room kept for a pair's partner) applies away from the pair's own pads only: at a connector the partner's pad
        is right beside the start."""
        from shapely.geometry import Point

        r = win.res * self.st.margin_k
        bga = win.raster([self._neck_zone()])
        near = None
        if extra_w:
            near = win.raster([Point(p.x, p.y).buffer(1.0, 12) for p in self.bd.pads if p.net in job.nets])
        frees = []
        for L in win.layers:
            full = free_space(win, self.bd, L, skip, job.width / 2 + job.clearance + r + extra_w,
                              job.width / 2 + self.hole_clr + r + extra_w, self.edge + job.width / 2 + r)
            if near is not None:
                plain = free_space(win, self.bd, L, skip, job.width / 2 + job.clearance + r,
                                   job.width / 2 + self.hole_clr + r, self.edge + job.width / 2 + r)
                full = np.where(near, plain, full)
            neck = free_space(win, self.bd, L, skip, job.neck / 2 + self.min_clr + r,
                              job.neck / 2 + self.hole_clr + r, self.edge + job.neck / 2 + r)
            frees.append(np.where(bga, neck, full))
        vd, vh = job.via
        via_ok = np.ones((win.H, win.W), dtype=bool)
        for L in self.bd.copper:
            # v176: the via's drill keeps the hole clearance from other copper too (tau-zero study: vias placed
            # 0.15-0.16 mm from neighbouring balls against a 0.20 mm rule, and DRC rolled back 30 of 32 nets)
            via_ok &= free_space(win, self.bd, L, skip, max(vd / 2 + job.clearance, vh / 2 + self.hole_clr) + r,
                                 max(vd / 2 + self.hole_clr, vh / 2 + self.hole_to_hole) + r, self.edge + vd / 2 + r)
        self._bga = bga
        vr = via_ok.astype(np.uint8)
        if BLIND_VIAS:
            for bit, span in ((4, blind_spans(self.bd.copper)[0]), (8, blind_spans(self.bd.copper)[1]),
                              (16, core_span(self.bd.copper))):
                if not span:
                    continue
                ok = np.ones((win.H, win.W), dtype=bool)
                for L in span:
                    ok &= free_space(win, self.bd, L, skip, max(vd / 2 + job.clearance, vh / 2 + self.hole_clr) + r,
                                     max(vd / 2 + self.hole_clr, vh / 2 + self.hole_to_hole) + r,
                                     self.edge + vd / 2 + r)
                vr |= np.where(ok, bit, 0).astype(np.uint8)
        return [f.astype(np.uint8).tobytes() for f in frees], vr.tobytes()

    def _carve(self, win: Window, free: list[bytes], job: Job, skip: set[str]) -> list[bytes]:
        """v182: open the BGA channels the grid cannot see. Between dog-bone vias every ball row and column is a
        channel with 5 um (0.65 mm pitch) to 80 um (0.8 mm) to spare at a 0.20 mm hole rule: less than the grid's
        cell plus safety margin, so the raster shows them shut. Each channel piece (ball to ball along a row or
        column, on the cell row or column nearest it) is checked against the real copper and holes with exact
        geometry; where a necked track fits, that one line of cells is made free. The track is then drawn on cell
        centres that passed the exact check. Tau-zero bench: at a 0.13 mm hole rule (channels the grid can see) 62
        nets routed against 43 at 0.20 mm."""
        from shapely.geometry import LineString, Point, box
        from shapely.strtree import STRtree

        wb = box(win.x0, win.y0, win.x0 + win.W * win.res, win.y0 + win.H * win.res)
        hw = job.neck / 2
        holes = [(x, y, r) for x, y, r in _holes(self.bd, skip) if wb.buffer(1).contains(Point(x, y))]
        hole_g = [Point(x, y).buffer(r, 12) for x, y, r in holes]
        out = list(free)
        snaps: dict = {}
        self._snaps = snaps
        for li, L in enumerate(win.layers):
            wb1 = wb.buffer(1)
            cop = [g for g in _copper(self.bd, L, skip, wb1.bounds) if g.intersects(wb1)]
            geoms = cop + hole_g
            if not geoms:
                continue
            need = [hw + self.min_clr] * len(cop) + [hw + self.hole_clr] * len(hole_g)
            tree = STRtree(geoms)
            arr = bytearray(free[li])
            opened = 0
            for a in self.arrs:
                xs = sorted({round(p.x, 4) for p in a.pads})
                ys = sorted({round(p.y, 4) for p in a.pads})
                x0, y0, x1, y1 = a.bbox
                m = 0.6
                for horiz, coords, along in ((True, ys, [x0 - m, *xs, x1 + m]), (False, xs, [y0 - m, *ys, y1 + m])):
                    for c in coords:
                        # the cell row/column nearest the channel; the exact check is done where the track will be
                        if horiz:
                            j = int(round((c - win.y0) / win.res))
                            if not 0 <= j < win.H:
                                continue
                            cc = win.y0 + j * win.res
                        else:
                            i = int(round((c - win.x0) / win.res))
                            if not 0 <= i < win.W:
                                continue
                            cc = win.x0 + i * win.res
                        for u, v in zip(along, along[1:], strict=False):
                            # exact check on the channel's own centre line; a run drawn on the nearest cell line is
                            # snapped onto it in _emit
                            ln = LineString([(u, c), (v, c)] if horiz else [(c, u), (c, v)])
                            if not ln.intersects(wb):
                                continue
                            ok = True
                            for k in tree.query(ln.buffer(hw + max(self.min_clr, self.hole_clr) + 0.05)):
                                if ln.distance(geoms[int(k)]) < need[int(k)] - 1e-4:
                                    ok = False
                                    break
                            if not ok:
                                continue
                            snaps.setdefault((li, horiz, j if horiz else i), c)
                            if horiz:
                                for ii in range(max(0, int(math.ceil((u - win.x0) / win.res))),
                                                min(win.W, int(math.floor((v - win.x0) / win.res)) + 1)):
                                    arr[j * win.W + ii] = 1
                            else:
                                for jj in range(max(0, int(math.ceil((u - win.y0) / win.res))),
                                                min(win.H, int(math.floor((v - win.y0) / win.res)) + 1)):
                                    arr[jj * win.W + i] = 1
                            opened += 1
            out[li] = bytes(arr)
        return out

    def _breakout_only(self, win: Window, free: list[bytes], job: Job, layers: list[str], net: str) -> list[bytes]:
        """An escape layer is for the breakout only: inside a ball field's neck box or within BREAKOUT_REACH of the
        net's own pads. v176: as a mere 3x cost, the router ran long stretches on F.Cu and Antmicro's stripped
        lpddr4-testbed came back with 55% of each lane on its planned layer (Antmicro's own: 74%, the rest the
        breakout)."""
        esc = [i for i, L in enumerate(layers) if L in job.escape]
        if not self.st.breakout_only or not esc or len(esc) == len(layers):
            return free

        zone = [self._neck_zone()]
        zone += [p.geom().buffer(BREAKOUT_REACH, 8) for p in self.bd.pads if p.net == net]
        allow = win.raster(zone).reshape(-1).astype(np.uint8)
        out = list(free)
        for i in esc:
            out[i] = (np.frombuffer(free[i], dtype=np.uint8) & allow).tobytes()
        return out

    def _via_link(self, job: Job, layers: list[str], vias: list[rt.Via]) -> Result:
        """Search one tight window per common layer, without adding drills or moving copper."""
        net = job.nets[0]
        started = time.monotonic()
        pads = [p for p in self.bd.pads if p.net == net and p.num]
        if len(vias) != 2 or len(pads) != 2 or any(t.net == net for t in self.bd.tracks):
            return Result(net, False, "via link needs two pads, two existing vias and no tracks")
        a, b = sorted(vias, key=lambda v: (v.x, v.y))
        from shapely.geometry import Point

        def lands(v, p):
            return any(p.on(l) for l in self.bd.span(v)) and p.geom().covers(Point(v.x, v.y))

        if not any(lands(a, p) and lands(b, q) for p, q in (pads, pads[::-1])):
            return Result(net, False, "each via must land on a different pad")
        common = [l for l in layers if l in self.bd.span(a) and l in self.bd.span(b)]
        if not common:
            return Result(net, False, "no permitted layer spans both vias")
        # A fine raster is affordable on one local layer at a time. Cap memory before allocating.
        bounds = (a.x - 1, min(a.y, b.y) - 1, b.x + 1, max(a.y, b.y) + 1)
        best = None
        for layer in common:
            win = Window(self.bd, bounds, [layer], .005, origin=(a.x, a.y))
            win.center_raster = True
            if win.W * win.H > 6_000_000:
                return Result(net, False, "via link exceeds six million cells")
            start, end = win.cell(a.x, a.y), win.cell(b.x, b.y)
            radius = job.width / 2
            mask = free_space(win, self.bd, layer, {net}, radius + job.clearance + .002,
                              radius + self.hole_clr + .001, radius + self.edge + .003)
            free = self._avoid(win, [mask.tobytes()], job)
            goal = end[1] * win.W + end[0]
            if not free[0][goal] or not free[0][start[1] * win.W + start[0]]:
                continue
            path, expansions = astar_cells(win, free, [(0, *start)], {goal}, [end], self.st, None, [1.])
            if not path:
                continue
            corners = _simplify(_polyline(path)[0][1], free[0], win.W)
            points = [win.xy(*p) for p in corners]
            segs = [dict(a=p, b=q, layer=layer, w=job.width) for p, q in zip(points, points[1:])]
            if not segs or not self._clears(segs, job.width, layer, {net}):
                continue
            if self.reserved and _enters_reservation(self.bd, job.nets, self.reserved, segs, []):
                continue
            length = sum(math.dist(s["a"], s["b"]) for s in segs)
            if self.st.detour_cap and length > self.st.detour_cap * math.dist(points[0], points[-1]):
                continue
            cost = length + .15 * len(segs)
            if best is None or cost < best[0]:
                best = cost, Result(net, True, segments=segs, length=round(length, 3), expansions=expansions)
        if best is None:
            return Result(net, False, f"no clear local via link on {', '.join(common)}")
        best[1].seconds = round(time.monotonic() - started, 2)
        return best[1]

    def route_net(self, job: Job, others_done: list[Result] | None = None, follow: Result | None = None,
                  lane_follow: Result | None = None) -> Result:
        """Route one net (``job.nets[0]``) tree-wise over its terminals."""
        t0 = time.time()
        net = job.nets[0]
        bd = self.bd
        layers = list(job.layers or [L for L in bd.copper if L not in rt.plane_layers(bd)])
        if self.st.allowed_layers:
            layers = [layer for layer in layers if layer in self.st.allowed_layers]
            if not layers:
                return Result(net, False, "no route layers permitted by --layers")
        # a part whose pads are only on another layer (a bottom-side termination resistor) is reached by a short run
        # on its own layer, at the escape cost
        planes = set(rt.plane_layers(bd))
        own_vias = [v for v in bd.vias if v.net == net]
        if self.st.via_link:
            return self._via_link(job, layers, own_vias)
        for p in bd.pads:
            if not self.st.allowed_layers and p.net == net and not any(p.on(L) for L in layers):
                # v185: a pad whose fan-out via already reaches an allowed layer needs no escape layer (tau-zero:
                # the channel-B CA branches on In6 hopped up to F.Cu and back, 4-5 vias instead of 3)
                # opt-in: without the escape layer 6 of 24 tau-zero branches found no way at all (run I, 16 Dec)
                if os.environ.get("REA_NO_ESCAPE_HOP", "0") != "0" and any(
                        math.dist((v.x, v.y), (p.x, p.y)) <= 1.2 and any(L in bd.span(v) for L in layers)
                        for v in own_vias):
                    continue
                extra_l = next((L for L in bd.copper if p.on(L) and L not in planes), None)
                if extra_l and extra_l not in layers:
                    layers.append(extra_l)
                    job.escape = list(job.escape) + [extra_l]
        win = self._window(job.nets, layers)
        skip = {net}
        extra = 0.0
        if len(job.nets) == 2 and follow is None:
            extra = job.width + job.gap + 2 * self.st.res  # room for the partner (and the grid margin) outside ball fields
        free, via_free = self._free(win, job, skip, extra)
        self._snaps = None
        if self.st.carve and self.arrs:
            free = self._carve(win, free, job, skip)
        soft_field = None
        via_k = 1.0
        if self.soft_ids and follow is None and lane_follow is None:
            # the movable tracks and vias of other nets are hidden; their pads and fixed copper stay obstacles
            keep_t, keep_v = bd.tracks, bd.vias
            bd.tracks = [t for t in keep_t if id(t) not in self.soft_ids or t.net == net]
            bd.vias = [v for v in keep_v if id(v) not in self.soft_ids or v.net == net]
            try:
                # vias keep the board's real via raster: a through via over a soft track on another layer would
                # cross it at no cost (one soft route at 1000x avoided every soft cell and still hit 9-14 nets)
                sfree, soft_vias = self._free(win, job, skip, extra)
                if self.st.carve and self.arrs:
                    sfree = self._carve(win, sfree, job, skip)
            finally:
                bd.tracks, bd.vias = keep_t, keep_v
            if SOFT_VIAS and via_free is not None and soft_vias is not None:
                # v183 (15 Dec): a via may also go where only movable copper is (value 2), at the pressure's cost.
                # With the hard via raster alone a net that had to change layer in the PMIC/SoC corner could not:
                # every via site there touched some movable track on one of 8 layers (tau-zero, 17 open nets)
                hv = np.frombuffer(via_free, dtype=np.uint8)
                sv = np.frombuffer(soft_vias, dtype=np.uint8)
                # v183 (15 Dec): blind and core sites over movable copper too (32/64/128 = soft 4/8/16): a pin on the
                # PMIC's 0.4 mm QFN could only leave by a blind via onto In2, whose copper under it was movable
                soft = np.where(((hv & 1) == 0) & ((sv & 1) > 0), 2, 0)
                for hb in (4, 8, 16):
                    soft |= np.where(((hv & hb) == 0) & ((sv & hb) > 0), hb * 8, 0)
                via_free = ((hv & 29) | soft).astype(np.uint8).tobytes()
                via_k = (self.soft_table[1] if self.soft_table else self.soft_k) * SOFT_VIA_K
            soft_field = []
            for li_, (a, b) in enumerate(zip(sfree, free, strict=True)):
                m = (np.frombuffer(a, dtype=np.uint8) & ~np.frombuffer(b, dtype=np.uint8) & 1).reshape(win.H, win.W)
                if self.soft_hist is not None:  # PathFinder: a cell fought over before costs more (level 1 + history)
                    m = m * (1 + self._hist_window(win, layers[li_])).astype(np.uint8)
                soft_field.append(m.astype(np.uint8).tobytes())
            hard_free = free
            free = sfree
        if follow is not None:  # the partner's copper is an obstacle; cells at the pair pitch from it are cheap
            free = self._minus_result(win, free, follow, job)
            free = self._corridor(win, free, follow, job)
            via_free = self._via_minus(win, via_free, follow, job)
        free = self._breakout_only(win, free, job, layers, net)
        free = self._avoid(win, free, job)
        # v183: one terminal per unconnected piece of the net, not per part. Per part, the DRAM's channel A and B
        # balls of a CA net (and a USB-C connector's A6/B6 pins) were one terminal: the route reached one of them and
        # the net counted as done; KiCad found 25 of tau-zero's "routed" high-speed nets open (7 Dec).
        terms = (island_terminals(bd, net, layers, self.zones) if os.environ.get("REA_HSROUTE_PART_TERMS") != "1"
                 else terminals(bd, net, layers))
        flt = POINT_FILTER.get(net)
        if flt is not None:  # v184: route one branch of a tree (an LPDDR4 CA net's channel A or B) on its own layers
            terms = [Terminal(t.ref, [q for q in t.points if flt(*q)], t.centre, t.pads) for t in terms]
            terms = [t for t in terms if t.points]
        if len(terms) < 2:
            return Result(net, False, "fewer than two parts to connect on the allowed layers "
                                      f"({', '.join(layers)}); fan the BGA out first")
        partial = net in self.complete_nets
        if partial:
            # v183 completion: grow from the net's biggest piece (its plane body) and join each other piece nearest
            # first; a piece that cannot be reached is reported, not a reason to give up on the rest (tau-zero +1V8:
            # one walled-in pull-up of 22 pieces failed the whole net)
            root = max(terms, key=lambda t: len(t.points))
            terms = [root] + sorted((t for t in terms if t is not root),
                                    key=lambda t: math.dist(t.centre, root.centre))
        else:
            narrow = (len(job.nets) == 1 and follow is None and lane_follow is None and not own_vias
                      and not WAYPOINTS.get(net) and flt is None and not any(t.net == net for t in bd.tracks))
            terms = _ordered(terms, narrow_first=narrow)
        chain = WAYPOINTS.get(net) if follow is None else None  # a pair's second half follows the first's corridor
        if chain and len(terms) == 2:
            # v184: through waypoints, in order (a length-targeted route: the agent or the tuner picks the points)
            a, b = terms
            w0 = (chain[0][1], chain[0][2])
            if math.dist(b.centre, w0) < math.dist(a.centre, w0):
                a, b = b, a
            terms = [a] + [Terminal(f"waypoint{k}", [tuple(w)], (w[1], w[2])) for k, w in enumerate(chain)
                           if w[0] in layers] + [b]
        else:
            chain = None
        skipped: list[str] = []
        li = {L: i for i, L in enumerate(layers)}
        layer_cost = [3.0 if L in job.escape else self.st.layer_cost.get(L, 1.0) for L in layers]
        tree: list[tuple[int, int, int]] = []
        segs, vias = [], []
        total_exp = 0
        cost_field = self._pitch_field(win, follow, job) if follow is not None else None
        discount = self.st.pair_discount
        if soft_field is not None:
            cost_field, discount = soft_field, self.soft_k
        if follow is None and lane_follow is not None and self.st.lane_discount < 1.0:
            # v182 (literature review C3): a byte lane runs as a ribbon. Each net is drawn to the lane pitch beside the
            # lane-mate routed before it (bus order, outermost first), so the lane bends together and its nets do not
            # cut across one another (tau-zero: 62 of 76 blocks of failed lane nets were lane-mates' tracks)
            cost_field = self._pitch_field(win, lane_follow, job, pitch=job.width + max(job.clearance, job.width))
            discount = self.st.lane_discount
        field_mask = None
        if self.st.field_cost > 1.0 and self.arrs:
            # v182: tau-zero's lanes ran along the DRAM's ball columns on In2/In3 and left it on the far side, walling
            # in the balls behind them (22 nets "walled in"). Antmicro's leave the field at once, toward their target.
            from shapely.geometry import Point

            own = [Point(p.x, p.y).buffer(0.7, 8) for p in bd.pads if p.net in job.nets]
            own += [Point(v.x, v.y).buffer(0.7, 8) for v in bd.vias if v.net in job.nets]
            fm = self._bga.reshape(win.H, win.W).astype(bool) & ~win.raster(own).reshape(win.H, win.W).astype(bool)
            field_mask = fm.astype(np.uint8).tobytes()
        diag_block = None
        if self.st.field_ortho and self.arrs and getattr(self, "_bga", None) is not None:
            from shapely.geometry import Point

            own = [Point(p.x, p.y).buffer(0.7, 8) for p in bd.pads if p.net in job.nets]
            own += [Point(v.x, v.y).buffer(0.7, 8) for v in bd.vias if v.net in job.nets]
            db = self._bga.reshape(win.H, win.W).astype(bool) & ~win.raster(own).reshape(win.H, win.W).astype(bool)
            diag_block = db.astype(np.uint8).tobytes()
        self._diag_block = diag_block
        # copper already placed by this net (fan-out stubs etc.) counts as connected
        connected = [terms[0]]
        for tgt in terms[1:]:
            starts = []
            for t in (connected[-1:] if chain else connected):  # a chain leg starts at the previous point only
                for (L, x, y) in t.points:
                    i, j = win.cell(x, y)
                    starts.append((li[L], i, j))
            if not chain:
                starts += tree
            goals, gpts = set(), []
            for (L, x, y) in tgt.points:
                i, j = win.cell(x, y)
                if 0 <= i < win.W and 0 <= j < win.H:
                    goals.add((li[L] * win.H + j) * win.W + i)
                    gpts.append((i, j))
            if not goals:
                if partial:
                    skipped.append(f"{tgt.describe()}: on none of the layers")
                    continue
                return Result(net, False, f"{tgt.describe()}'s pad is on none of the layers {', '.join(layers)} and has no "
                                          "via there")
            # the pad and via cells themselves may sit inside their own inflated copper: free them
            fr = [bytearray(f) for f in free]
            for (ly, i, j) in starts:
                self._open(fr[ly], win, i, j)
            for gid in goals:
                ly, rem = divmod(gid, win.H * win.W)
                jj, ii = divmod(rem, win.W)
                self._open(fr[ly], win, ii, jj)
            sizes: dict = {}
            if not _reachable(win, fr, via_free, starts, goals, sizes):
                reason = _blocked_link(connected, tgt, sizes)
                if partial:
                    skipped.append(reason)
                    continue
                return Result(net, False, f"{reason} on {', '.join(layers)}",
                              expansions=total_exp, seconds=round(time.time() - t0, 1))
            search = astar_cells if self.st.cells else astar
            st_ = self.st
            if job.via_budget is not None:
                # v178: the fan-out vias are the net's via budget (tau-zero run 4: 19 of 30 route-quality errors were
                # nets over the group's 2 vias, the router adding layer changes on top of both fan-out vias)
                own = sum(1 for v in bd.vias if v.net == net) + len(vias)
                if own >= job.via_budget:
                    st_ = replace(self.st, via_cost=self.st.via_cost * 20)
                    if self._hard(net):
                        # v182: no new via at all past the budget (a net with 4-6 vias fails the gate anyway; it
                        # is better left for rip-up and retry to find room on its layer)
                        via_free = bytes(len(via_free)) if via_free is not None else via_free
            if follow is not None:
                # the following half: the exact search (it is not string-pulled off the band), kept to a corridor
                # within 1 mm of its partner, which is where it belongs and what makes the exact search cheap
                search = astar
            path, n = search(win, [bytes(f) for f in fr], starts, goals, gpts, st_, via_free, layer_cost,
                            cost_field, discount if cost_field else 1.0, field_mask, self.st.field_cost,
                            diag_block=diag_block,
                            **({"cost_table": self.soft_table} if soft_field is not None and self.soft_table
                               else {}), **({"via_soft_k": via_k} if via_k != 1.0 and search is astar_cells else {}),
                            **(self._blind_masks(layers) if BLIND_VIAS and search is astar_cells else {}))
            self._via_raster = via_free
            total_exp += n
            if path is not None and job.via_budget is not None:
                # v182: one search can add several vias; past the budget, search again with vias at 20x (and, with
                # via_hard, give up rather than keep a net the gate fails). Antmicro testbed: CA2 came back with 5.
                own = sum(1 for v in bd.vias if v.net == net) + len(vias)
                nv = sum(1 for a_, b_ in zip(path, path[1:], strict=False) if a_[0] != b_[0])
                if own + nv > job.via_budget and st_.via_cost == self.st.via_cost:
                    st2 = replace(self.st, via_cost=self.st.via_cost * 20)
                    p2, n2 = search(win, [bytes(f) for f in fr], starts, goals, gpts, st2, via_free, layer_cost,
                                    cost_field, discount if cost_field else 1.0, field_mask,
                                    self.st.field_cost, diag_block=diag_block)
                    total_exp += n2
                    if p2 is not None:
                        path = p2
                        nv = sum(1 for a_, b_ in zip(path, path[1:], strict=False) if a_[0] != b_[0])
                if own + nv > job.via_budget and self._hard(net):
                    return Result(net, False, f"no route to {tgt.describe()} within the group's {job.via_budget} vias "
                                              f"({', '.join(layers)})", expansions=total_exp,
                                  seconds=round(time.time() - t0, 1))
            if path is not None and self._hard(net) and self.st.detour_cap:
                # v182 (literature review C5): a lane net forced round a fence has no cost bound and comes back as a
                # loop (tau-zero: 2.6-3.5x); past the cap it fails honestly and rip-up gets a go at its blockers
                plen = sum(math.hypot(b_[1] - a_[1], b_[2] - a_[2]) for a_, b_ in zip(path, path[1:], strict=False))
                (sx, sy), (gx, gy) = path[0][1:], path[-1][1:]
                dx, dy = abs(gx - sx), abs(gy - sy)
                octile = max(dx, dy) + (SQ2 - 1) * min(dx, dy)
                if plen * win.res > self.st.detour_cap * octile * win.res + DETOUR_SLACK:
                    return Result(net, False, f"only a detour of {plen / max(octile, 1):.1f}x to {tgt.describe()} "
                                              f"(at most {self.st.detour_cap}x)", expansions=total_exp,
                                  seconds=round(time.time() - t0, 1))
            if path is None:
                why = "search limit reached" if n > self.st.max_expansions else "no free path on the allowed layers"
                if partial:
                    skipped.append(f"{tgt.describe()}: {why}")
                    continue
                return Result(net, False, f"{why} to {tgt.describe()} ({', '.join(layers)})", expansions=total_exp,
                              seconds=round(time.time() - t0, 1))
            connected.append(tgt)
            if soft_field is not None:
                for (pl_, pi_, pj_) in path:
                    if soft_field[pl_][pj_ * win.W + pi_]:
                        self.soft_cells.append((layers[pl_], *win.xy(pi_, pj_)))
            if follow is None and soft_field is not None:
                # negotiating: straightening may not cut across other nets' copper the search paid to avoid; it
                # keeps to free cells and the path's own (else one soft route crossed 10-18 nets)
                pull_fr = []
                for ly_, hf in enumerate(hard_free):
                    m = np.frombuffer(bytes(hf), dtype=np.uint8).reshape(win.H, win.W).copy()
                    for (pl_, pi_, pj_) in path:
                        if pl_ == ly_:
                            m[max(0, pj_ - 1):pj_ + 2, max(0, pi_ - 1):pi_ + 2] = 1
                    pull_fr.append(bytearray(m.tobytes()))
            elif follow is None:
                pull_fr = fr
            else:  # the half following its partner is string-pulled only along the pair band (it stays coupled)
                # and in its breakout, within 1 mm of the pair's pads
                pull_fr = []
                for f, c in zip(fr, cost_field, strict=True):
                    fa = np.frombuffer(bytes(f), dtype=np.uint8).reshape(win.H, win.W).astype(bool)
                    ca = np.frombuffer(bytes(c), dtype=np.uint8).reshape(win.H, win.W).astype(bool)
                    pull_fr.append(bytearray((fa & (ca | self._near_pads(win, job))).astype(np.uint8).tobytes()))
            s2, v2 = self._emit(win, path, job, layers, pull_fr, tgt)
            if not chain and tgt is not terms[-1]:
                tree.extend(_branch_cells(win, s2, v2))
            segs += s2
            vias += v2
        vias = _new_vias(self.bd.vias, net, vias)
        if self.reserved and _enters_reservation(self.bd, job.nets, self.reserved, segs, vias):
            return Result(net, False, "emitted copper intersects an explicit --avoid region")
        length = sum(math.dist(s["a"], s["b"]) for s in segs)
        if partial and skipped and not segs:
            return Result(net, False, f"no piece could be joined ({'; '.join(skipped[:4])})", expansions=total_exp,
                          seconds=round(time.time() - t0, 1))
        res = Result(net, True, "", segs, vias, round(length, 3), round(time.time() - t0, 1), total_exp)
        if skipped:
            res.why = f"joined {len(connected) - 1} pieces; left {len(skipped)}: {'; '.join(skipped[:4])}"
        return res

    def _open(self, fr: bytearray, win: Window, i: int, j: int, rad: int = 2) -> None:
        for y in range(max(0, j - rad), min(win.H, j + rad + 1)):
            for x in range(max(0, i - rad), min(win.W, i + rad + 1)):
                fr[y * win.W + x] = 1

    def _minus_result(self, win: Window, free: list[bytes], other: Result, job: Job) -> list[bytes]:
        from shapely.geometry import LineString, Point

        out = []
        r = win.res * self.st.margin_k
        for li, L in enumerate(win.layers):
            geoms = [LineString([s["a"], s["b"]]).buffer(s["w"] / 2 + job.width / 2 + job.gap * 0.98 - r, 6)
                     for s in other.segments if s["layer"] == L]
            # v180: the partner's via holes keep the hole clearance too (HTX0_N ran 0.165 mm from HTX0_P's via drill,
            # rule 0.20, and DRC rolled the pair back)
            geoms += [Point(v["x"], v["y"]).buffer(max(v["size"] / 2 + job.clearance, v["drill"] / 2 + self.hole_clr)
                                                   + job.width / 2 + r, 8) for v in other.vias]
            arr = np.frombuffer(free[li], dtype=np.uint8).reshape(win.H, win.W).astype(bool)
            if geoms:
                arr &= ~win.raster(geoms)
            out.append(arr.astype(np.uint8).tobytes())
        return out

    def _corridor(self, win: Window, free: list[bytes], other: Result, job: Job) -> list[bytes]:
        """Free cells within 1 mm of the partner's route (any layer it uses) or 1.5 mm of the pair's pads."""
        from shapely.geometry import LineString, Point

        geoms = [LineString([s["a"], s["b"]]).buffer(1.0, 6) for s in other.segments]
        geoms += [Point(p.x, p.y).buffer(1.5, 12) for p in self.bd.pads if p.net in job.nets or p.net == other.net]
        keep = win.raster(geoms)
        out = []
        for f in free:
            a = np.frombuffer(f, dtype=np.uint8).reshape(win.H, win.W).astype(bool) & keep
            out.append(a.astype(np.uint8).tobytes())
        return out

    def _near_pads(self, win: Window, job: Job) -> np.ndarray:
        from shapely.geometry import Point

        key = (id(win), tuple(job.nets))
        if getattr(self, "_near_key", None) != key:
            nets = set(job.nets) | {n for p in self.bd.pads if p.net in job.nets for n in [p.net]}
            # the partner's pads too: the pair breaks out together
            partner = {q.net for q in self.bd.pads for p in self.bd.pads if p.net in job.nets and q.ref == p.ref
                       and q.net != p.net and math.dist((p.x, p.y), (q.x, q.y)) < 1.5 and q.net}
            self._near = win.raster([Point(p.x, p.y).buffer(1.0, 12) for p in self.bd.pads
                                     if p.net in nets or p.net in partner])
            self._near_key = key
        return self._near

    def _blind_masks(self, layers: list[str]) -> dict:
        top, bot = blind_spans(self.bd.copper)
        core = core_span(self.bd.copper)
        return {"blind_top": [L in top for L in layers], "blind_bot": [L in bot for L in layers],
                "blind_core": [L in core for L in layers]}

    def _via_layers(self, win: Window, i: int, j: int, layers: list[str], la: int, lb: int) -> tuple[str, str]:
        """The via a layer change at cell (i, j) from window layer ``la`` to ``lb`` needs: through, unless only a
        blind via fits there (BLIND_VIAS)."""
        full = (self.bd.copper[0], self.bd.copper[-1])
        vr = getattr(self, "_via_raster", None)
        if not BLIND_VIAS or vr is None or not (0 <= i < win.W and 0 <= j < win.H):
            return full
        v = vr[j * win.W + i]
        if v & 1:
            return full
        top, bot = blind_spans(self.bd.copper)
        core = core_span(self.bd.copper)
        # hard spans first, then soft (over movable copper) blind/core spans before a soft through via: the
        # shorter via crosses fewer layers' movable copper
        for shift in (1, 8):
            if v & (4 * shift) and layers[la] in top and layers[lb] in top:
                return (top[0], top[-1])
            if v & (8 * shift) and layers[la] in bot and layers[lb] in bot:
                return (bot[0], bot[-1])
            if v & (16 * shift) and core and layers[la] in core and layers[lb] in core:
                return (core[0], core[-1])
        return full

    def _via_minus(self, win: Window, via_free: bytes, other: Result, job: Job) -> bytes:
        """No new via of this net within clearance of the partner's tracks and vias (on any layer: a via goes
        through them all)."""
        from shapely.geometry import LineString, Point

        r = win.res * self.st.margin_k
        vd, vh = job.via
        geoms = [LineString([s["a"], s["b"]]).buffer(s["w"] / 2 + max(vd / 2 + job.clearance, vh / 2 + self.hole_clr)
                                                     + r, 6) for s in other.segments]
        geoms += [Point(v["x"], v["y"]).buffer(max(v["size"] / 2 + vd / 2 + job.clearance,
                                                   v["drill"] / 2 + vh / 2 + self.hole_to_hole,
                                                   v["drill"] / 2 + vd / 2 + self.hole_clr) + r, 8)
                  for v in other.vias]
        arr = np.frombuffer(via_free, dtype=np.uint8).reshape(win.H, win.W).copy()
        if geoms:
            arr[win.raster(geoms).astype(bool)] = 0
        return arr.tobytes()

    def _pitch_field(self, win: Window, other: Result, job: Job, pitch: float | None = None) -> list[bytes]:
        """Cells whose distance to the partner's centre line is the pair pitch (within a cell): cheap to run on."""
        from shapely.geometry import LineString

        pitch = pitch or job.width + job.gap
        out = []
        for L in win.layers:
            lines = [LineString([s["a"], s["b"]]) for s in other.segments if s["layer"] == L]
            if not lines:
                out.append(bytes(win.W * win.H))
                continue
            ring_out = win.raster([ln.buffer(pitch + win.res * 3.0, 6) for ln in lines])
            ring_in = win.raster([ln.buffer(pitch - win.res * 0.6, 6) for ln in lines])
            out.append((ring_out & ~ring_in).astype(np.uint8).tobytes())
        return out

    def _emit(self, win: Window, path, job: Job, layers: list[str], fr, tgt: Terminal,
              pull: bool = True) -> tuple[list[dict], list[dict]]:
        """Cells -> straight octilinear segments (string-pulled), split at ball-field edges into necked and full
        width, with a via at every layer change."""
        segs, vias = [], []
        runs = _polyline(path)
        for k, (ly, pts) in enumerate(runs):
            ci, cj = pts[-1]
            if pull:  # a half following its partner keeps the path A* found along the pair band
                pts = _simplify(pts, bytes(fr[ly]), win.W, getattr(self, "_diag_block", None))
            xy = [win.xy(i, j) for i, j in pts]
            snaps = getattr(self, "_snaps", None)
            if snaps:  # v182: a run along a carved BGA channel goes on the channel's exact centre line
                xy = [list(q) for q in xy]
                for q in range(len(pts) - 1):
                    (i1, j1), (i2, j2) = pts[q], pts[q + 1]
                    if j1 == j2 and (ly, True, j1) in snaps:
                        xy[q][1] = xy[q + 1][1] = snaps[(ly, True, j1)]
                    elif i1 == i2 and (ly, False, i1) in snaps:
                        xy[q][0] = xy[q + 1][0] = snaps[(ly, False, i1)]
                xy = [tuple(q) for q in xy]
            for a, b in zip(xy, xy[1:], strict=False):
                segs += self._split(a, b, layers[ly], job)
            if k + 1 < len(runs):
                x, y = xy[-1]
                vl = self._via_layers(win, ci, cj, layers, ly, runs[k + 1][0])
                vias.append({"x": x, "y": y, "size": job.via[0], "drill": job.via[1], "layers": vl})
        # v182: a short full-width stretch between two necked ones stays necked (a route skirting a ball field's edge
        # went neck-full-neck-full: tau-zero's HDMI pairs changed width 3-5 times; narrowing never costs clearance)
        if job.neck < job.width and len(segs) > 2:
            runs_, cur = [], [0]
            for q in range(1, len(segs)):
                if segs[q]["w"] == segs[cur[0]]["w"] and segs[q]["layer"] == segs[cur[0]]["layer"]:
                    cur.append(q)
                else:
                    runs_.append(cur)
                    cur = [q]
            runs_.append(cur)
            for r_i in range(1, len(runs_) - 1):
                run = runs_[r_i]
                if segs[run[0]]["w"] != job.width:
                    continue
                before, after = segs[runs_[r_i - 1][0]], segs[runs_[r_i + 1][0]]
                if before["w"] == job.neck and after["w"] == job.neck and before["layer"] == after["layer"] == \
                        segs[run[0]]["layer"]:
                    if sum(math.dist(segs[q]["a"], segs[q]["b"]) for q in run) < NECK_BRIDGE:
                        for q in run:
                            segs[q]["w"] = job.neck
            # and a necked dip between two full-width runs (a route passing a ball field's neck margin, not entering
            # the field) is widened where the full width clears the real copper
            for r_i in range(1, len(runs_) - 1):
                run = runs_[r_i]
                if segs[run[0]]["w"] != job.neck:
                    continue
                before, after = segs[runs_[r_i - 1][0]], segs[runs_[r_i + 1][0]]
                lay_ = segs[run[0]]["layer"]
                if before["w"] == after["w"] == job.width and before["layer"] == after["layer"] == lay_ \
                        and self._clears([segs[q] for q in run], job.width, lay_, set(job.nets)):
                    for q in run:
                        segs[q]["w"] = job.width
        return segs, vias

    def _clears(self, segs, w: float, layer: str, nets: set[str]) -> bool:
        """Do these segments, at width ``w``, clear every other net's copper and hole on ``layer`` (exact)?"""
        from shapely.geometry import LineString, Point

        lines = [LineString([s_["a"], s_["b"]]) for s_ in segs if math.dist(s_["a"], s_["b"]) > 1e-6]
        if not lines:
            return True
        env = lines[0].envelope
        for ln in lines[1:]:
            env = env.union(ln.envelope)
        env = env.buffer(w / 2 + max(self.min_clr, self.hole_clr) + 0.3)
        for g in _copper(self.bd, layer, nets):
            if g.intersects(env) and any(ln.distance(g) < w / 2 + self.min_clr - 1e-4 for ln in lines):
                return False
        for x, y, r in _holes(self.bd, nets, layer):
            pt = Point(x, y)
            if env.contains(pt) and any(ln.distance(pt) < r + w / 2 + self.hole_clr - 1e-4 for ln in lines):
                return False
        return True

    def _split(self, a, b, layer: str, job: Job) -> list[dict]:
        from shapely.geometry import LineString
        from shapely.ops import unary_union

        if math.dist(a, b) < 1e-6:
            return []
        if job.neck >= job.width or not self.arrs:
            return [{"a": a, "b": b, "w": job.width, "layer": layer}]
        field_ = self._neck_zone()
        ln = LineString([a, b])
        inside = ln.intersection(field_)
        if inside.is_empty:
            return [{"a": a, "b": b, "w": job.width, "layer": layer}]
        if ln.within(field_):
            return [{"a": a, "b": b, "w": job.neck, "layer": layer}]
        # cut points along the line
        ts = {0.0, 1.0}
        for g in getattr(inside, "geoms", [inside]):
            for c in g.coords:
                ts.add(ln.project(__import__("shapely.geometry", fromlist=["Point"]).Point(c)) / ln.length)
        ts = sorted(ts)
        out = []
        for t1, t2 in zip(ts, ts[1:], strict=False):
            if t2 - t1 < 1e-6:
                continue
            p = ln.interpolate(t1, normalized=True)
            q = ln.interpolate(t2, normalized=True)
            mid = ln.interpolate((t1 + t2) / 2, normalized=True)
            w = job.neck if field_.contains(mid) else job.width
            out.append({"a": (p.x, p.y), "b": (q.x, q.y), "w": w, "layer": layer})
        return out


# --------------------------------------------------------------------------------------------------- driver
def _write(pcb: Path, results: list[Result]) -> dict[str, set[str]]:
    """Write routed nets to the board; returns the uuids written per net."""
    import re as _re

    items, uids = [], {}
    for r in results:
        if not r.ok:
            continue
        mine = set()
        for s in r.segments:
            sx_ = rt.segment_sexpr(r.net, s["a"], s["b"], round(s["w"], 4), s["layer"])
            mine.add(_re.search(r'\(uuid "([^"]+)"\)', sx_).group(1))
            items.append(sx_)
        for v in r.vias:
            vx = rt.via_sexpr(r.net, v["x"], v["y"], v["size"], v["drill"], v.get("layers") or ("F.Cu", "B.Cu"))
            mine.add(_re.search(r'\(uuid "([^"]+)"\)', vx).group(1))
            items.append(vx)
        uids[r.net] = mine
    rt.insert_items(pcb, items)
    return uids


def _route_drc(pcb: Path, pro: Path) -> dict:
    from . import kicad

    with tempfile.TemporaryDirectory(prefix="rea-hsroute-drc-") as td:
        return kicad.drc(kicad.Project(pcb.parent, pro, pcb.with_suffix(".kicad_sch"), pcb), Path(td) / "drc.json",
                         parity=False, refill=True)


def _bad_uuids(data: dict) -> set[str]:
    bad = set()
    for v in data.get("violations", []):
        if v.get("severity") != "error":
            continue
        for it in v.get("items", []):
            if it.get("uuid"):
                bad.add(it["uuid"])
    return bad


def _drc_bad_uuids(pcb: Path, pro: Path) -> set[str]:
    """UUIDs of items in a DRC violation (clearance, shorts, widths, holes), unconnected items ignored."""
    return _bad_uuids(_route_drc(pcb, pro))


def _uncapped_connectivity(pcb: Path, nets: list[str]) -> dict:
    import json
    import subprocess

    from .route import kicad_python

    script = Path(__file__).with_name("_route_connectivity.py")
    result = subprocess.run([kicad_python(), str(script), str(pcb)], input=json.dumps(nets),
                            text=True, capture_output=True, timeout=60, check=True)
    return json.loads(result.stdout)


def _check_routed_connections(report: dict, data: dict, log, pcb: Path | None = None) -> None:
    """KiCad connectivity after refill decides which of the nets with new copper are complete."""
    open_by_net = Counter()
    for finding in data.get("unconnected_items", []):
        names = {name.replace("{slash}", "/") for item in finding.get("items", [])
                 for name in re.findall(r"\[([^\]]+)\]", item.get("description", ""))}
        open_by_net.update(names)
    components = {}
    routed, partial = [], []
    # KiCad 10.0.4 listed only 499 opens on an 806-open board. Missing rows cannot prove connectivity.
    if len(data.get("unconnected_items", [])) >= 499 and report["routed"]:
        import subprocess

        try:
            result = _uncapped_connectivity(pcb, [e["net"] for e in report["routed"]])
            report["board_opens"] = result["board_opens"]
            components = result["components"]
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, KeyError) as exc:
            log(f"  Incomplete DRC report, unable to verify connectivity ({exc})")
        report["unverified"] = []
    for entry in report["routed"]:
        n = entry["net"]
        if "unverified" in report and not components.get(n):
            report["unverified"].append(entry)
            log(f"  {n}: unverified because KiCad may have truncated the report")
            continue
        if len(components.get(n, [])) > 1:
            entry = {**entry, "components": components[n]}
            log(f"  {n}: separated endpoints {components[n]}")
        if count := max(open_by_net[n.replace("{slash}", "/")], len(components.get(n, [])) - 1):
            partial.append({**entry, "unconnected": count})
            log(f"  {entry['group']}: {hispeed.bare(n)} still has {count} open connection(s) after KiCad refill")
        else:
            routed.append(entry)
    report["routed"], report["partial"] = routed, partial


def route_groups(pcb: str | Path, groups: list, plan: dict | None = None, only: list[str] | None = None,
                 nets: list[str] | None = None, layers: list[str] | None = None, st: Settings | None = None,
                 verify: bool = True, dry_run: bool = False, log=print, max_seconds: float | None = 600,
                 complete: bool = False, zones: list | None = None, reroute_copper: bool = False,
                 reserved: list | None = None) -> dict:
    """Route high-speed groups (in the plan's order) or some nets, on the board, in place.

    ``only``: group names (or parts of them); ``nets``: net names/globs (pairs found by name); ``layers``
    overrides the plan's layers. Nets that already have copper are left alone (rip them up first with
    ``rea-hw unroute --nets``).

    v174: each group is written to the board as soon as it is routed, so a run that is stopped (an agent's
    ``timeout``) keeps what it routed. ``max_seconds`` stops starting new groups after that long, then verifies and
    returns. The board before the run is kept as ``<name>.pre-hsroute-<time>.kicad_pcb``."""
    pcb = Path(pcb).resolve()
    pro = pcb.with_suffix(".kicad_pro")
    bd = rt.load(pcb)
    st = st or Settings()
    if st.allowed_layers:
        unknown = set(st.allowed_layers) - set(bd.copper)
        if unknown:
            raise ValueError("unknown copper layers: " + ", ".join(sorted(unknown)))
        layers = list(st.allowed_layers)
    order = (plan or {}).get("order") or [{"group": g.name, "layers": []} for g in groups]
    by = {g.name: g for g in groups}
    all_nets = sorted(bd.nets())
    routed_already = set() if reroute_copper else routed_nets(bd)  # v184: a second branch joins a routed net
    jobs: list[tuple[str, list[str], list[str]]] = []
    escape_of: dict[str, list[str]] = {}
    if nets:
        members = hispeed.match(all_nets, nets)
        prs, lone = hispeed.pairs(members)
        for p, n in prs:
            jobs.append(("(nets)", [p, n], layers or []))
        for n in lone:
            jobs.append(("(nets)", [n], layers or []))
    else:
        for o in order:
            name = o.get("group")
            g = by.get(name)
            if g is None or (only and not any(x.lower() in name.lower() for x in only)):
                continue
            esc = [L for L in (o.get("escape_layers") or []) if L not in (o.get("layers") or [])]
            lay = layers or list(o.get("layers") or []) + esc
            escape_of[name] = esc
            members = hispeed.match(all_nets, g.nets)
            if g.kind == "diff_pairs":
                prs, lone = hispeed.pairs(members)
                jobs += [(name, [p, n], lay) for p, n in prs] + [(name, [n], lay) for n in lone]
            else:
                # a bus is routed in ball order across the lane, so neighbours stay neighbours
                jobs += [(name, [n], lay) for n in _bus_order(bd, members)]
    router = Router(bd, st)
    router.reserved = reserved or []
    router.zones = zones if zones is not None else hispeed.load_zones(sx.load(pcb), bd.copper)
    if not complete and os.environ.get("REA_AVOID_HS", "0") != "1":
        router.avoid = []  # avoid regions keep low-speed through traffic out; high-speed groups route by their plan
        # (tau-zero 14 Dec: with the PMIC's area shut to them too, the USB2 pair found no way and stayed open)
    if complete and nets:
        # v183 completion: the rest of the board. Each net joins its unconnected pieces (planes count as connections);
        # a net in one piece is done. Nets with copper are not skipped: completing them is the point.
        router.complete_nets = {n for _, ns, _ in jobs for n in ns}
        done_nets = {n for n in router.complete_nets if len(islands(bd, n, router.zones)) < 2}
        jobs = [j for j in jobs if not set(j[1]) <= done_nets]
        routed_already = set()
        log(f"  completion: {len(jobs)} nets have pieces to join, {len(done_nets)} already whole")
    # by group membership, not job name: with --nets every job is "(nets)" and the agent's re-route of byte-lane nets
    # on several layers came back with 3-6 vias each (agent check, 6 Dec)
    router.hard_nets = {n for g in groups if _is_lane(g.name) for n in hispeed.match(all_nets, g.nets)}
    for g in groups:
        for n in hispeed.match(all_nets, g.nets):
            by.setdefault(f"net:{n}", g)
    first_escapes: dict[str, list] = {}
    if not st.allowed_layers and st.escapes_first and plan and not dry_run:
        from . import escape_route

        want_nets = {n for _, ns, _ in jobs for n in ns if not any(m in routed_already for m in ns)}
        for e in escape_route.plan_escapes(bd, groups, plan):
            if e.net in want_nets:
                first_escapes.setdefault(e.net, []).append(e)
        for es in first_escapes.values():
            for e in es:
                for a, b in zip(e.pts, e.pts[1:], strict=False):
                    if math.dist(a, b) > 1e-6:
                        bd.tracks.append(rt.Track(e.net, e.layer, e.width, tuple(a), tuple(b)))
        log(f"  escapes first: {sum(map(len, first_escapes.values()))} ball escapes for {len(first_escapes)} nets")
    pre_items = {id(x) for x in bd.tracks} | {id(x) for x in bd.vias}  # the board's copper before this run
    results: list[Result] = []
    report = {"routed": [], "failed": [], "skipped": [], "seconds": 0.0}
    t0 = time.time()
    groups_in_order: list[str] = []
    for name, _, _ in jobs:
        if name not in groups_in_order:
            groups_in_order.append(name)
    uids: dict[str, set[str]] = {}
    backup = None
    for gi, name in enumerate(groups_in_order):
        if max_seconds and time.time() - t0 > max_seconds:
            left = groups_in_order[gi:]
            report["not_started"] = left
            log(f"  time budget ({max_seconds:.0f} s) used: stopping before {', '.join(left)}; run again to go on")
            break
        gjobs = [(ns, lay) for n_, ns, lay in jobs if n_ == name]
        todo = []
        for ns, lay in gjobs:
            if any(n in routed_already for n in ns):
                report["skipped"].append({"group": name, "nets": ns, "why": "already has copper"})
            else:
                todo.append((ns, lay))
        best = None
        order = todo
        last_bad: set = set()
        for attempt in range(3):  # rip up the group and route its failures first (a cheap negotiation)
            snap = (list(bd.tracks), list(bd.vias))
            got, bad = [], []
            prev = None  # the lane-mate routed last (ribbon, v182)
            lane = _is_lane(name) and getattr(by.get(name), "kind", "") != "diff_pairs"
            for ns, lay in order:
                done, why = _route_job(router, bd, ns, lay, escape_of.get(name),
                                       _vb(by, name, ns), prev if lane else None)
                if done and lane and len(done) == 1:
                    prev = done[0]
                if done:
                    for r in done:
                        _add_to_board(bd, r)
                    got.append((ns, done))
                else:
                    bad.append((ns, lay, why))
            if best is None or len(got) > len(best[0]):
                best = (got, bad)
            bd.tracks, bd.vias = snap
            if not bad:
                break
            failed = [(ns, lay) for ns, lay, _ in bad]
            if attempt and {tuple(x) for x, _ in failed} == last_bad:
                break  # routing the failures first did not help: they are blocked, not crowded out
            if max_seconds and time.time() - t0 > max_seconds:
                break
            last_bad = {tuple(x) for x, _ in failed}
            order = failed + [(ns, lay) for ns, lay in order if (ns, lay) not in failed]
        got, bad = best or ([], [])
        group_results = []
        for ns, done in got:
            for r in done:
                _add_to_board(bd, r)
                results.append(r)
                group_results.append(r)
                report["routed"].append({"group": name, "net": r.net, "length": r.length, "vias": len(r.vias),
                                         "seconds": r.seconds})
            log(f"  {name}: {', '.join(hispeed.bare(n) for n in ns)} copper found "
                f"({', '.join(f'{r.length:.1f} mm' for r in done)})")
        for ns, _lay, why in bad:
            report["failed"].append({"group": name, "nets": ns, "why": why})
            log(f"  {name}: {', '.join(hispeed.bare(n) for n in ns)}: FAILED ({why})")
        if group_results and not dry_run:
            if backup is None:
                backup = pcb.with_name(pcb.stem + time.strftime(".pre-hsroute-%H%M%S.kicad_pcb"))
                shutil.copy2(pcb, backup)
            uids.update(_write(pcb, group_results))  # on the board now: a stopped run keeps it
            log(f"  {name}: written to the board ({len(group_results)} nets)")
    if report["failed"] and not dry_run and results and not st.via_link:
        _negotiate(pcb, bd, router, jobs, by, escape_of, results, report, uids, pre_items, t0, max_seconds, log)
    if first_escapes:
        # a net that failed gives its escapes back (they would only be in the way of the rescue)
        routed_set = {r.net for r in results}
        segs = {n: {(tuple(a), tuple(b)) for e in es for a, b in zip(e.pts, e.pts[1:], strict=False)}
                for n, es in first_escapes.items() if n not in routed_set}
        bd.tracks = [t for t in bd.tracks if not (t.net in segs and (tuple(t.a), tuple(t.b)) in segs[t.net])]
        first_escapes = {n: es for n, es in first_escapes.items() if n in routed_set}
    if not st.allowed_layers and report["failed"] and not dry_run and st.exact_escapes and plan:
        _rescue_with_escapes(pcb, bd, router, groups, plan, jobs, by, escape_of, results, report, uids, t0, max_seconds,
                             log)
    if report["failed"] and not dry_run and results and os.environ.get("REA_HSROUTE_QUEUE", "0") != "0":
        _ripup_queue(pcb, bd, router, jobs, by, escape_of, results, report, uids, pre_items, t0,
                     float(os.environ.get("REA_HSROUTE_QUEUE_SECONDS", "600")), log)
    if report["failed"] and not dry_run and results and os.environ.get("REA_HSROUTE_LANE_REORDER", "1") != "0":
        _reorder_lanes(pcb, bd, router, jobs, by, escape_of, results, report, uids, pre_items, t0, max_seconds, log)
    if report["failed"] and not dry_run and results and os.environ.get("REA_HSROUTE_VIA_FLIP", "1") != "0":
        _flip_vias(pcb, bd, router, jobs, by, escape_of, results, report, uids, pre_items, t0, max_seconds, log)
    if (not st.allowed_layers and report["failed"] and not dry_run and results
            and os.environ.get("REA_HSROUTE_LAST_RESORT", "1") != "0"):
        _last_resort(pcb, bd, router, jobs, by, escape_of, results, report, uids, t0, max_seconds, log)
    if report["failed"] and not dry_run and results and os.environ.get("REA_HSROUTE_BIT_SWAP", "0") != "0":
        _swap_bits(pcb, bd, router, jobs, by, escape_of, results, report, uids, pre_items, t0, max_seconds, log)
    # the per-net diagnosis routes each failed net once more: on for high-speed groups, opt-in for completion runs
    # of the whole rest of the board (tau-zero: 50+ failures, most of a 25 min pass)
    diag_default = "0" if router.complete_nets else "1"
    if report["failed"] and os.environ.get("REA_HSROUTE_DIAG", diag_default) != "0":
        # v183: every net that still fails says why, by name (v182 had this behind REA_HSROUTE_DIAG=1). The agents'
        # traces (7 Dec) show one string, "walled in by other copper", sending them into 20-60 min of blind --layers
        # retries; one of them rebuilt this neighbour table by hand and still had no next step.
        job_of = {n: (nm, ns, ly) for nm, ns, ly in jobs for n in ns}
        tot: dict = {}
        report["diagnosis"] = []
        for f in report["failed"]:
            k: dict = {}
            b = _blockers(router, bd, job_of, set(f["nets"]), results, pre_items, by, escape_of, k)
            for kk, vv in k.items():
                tot[kk] = tot.get(kk, 0) + vv
            d = _diagnose(bd, router, f, b, k)
            report["diagnosis"].append(d)
            log(f"  why {', '.join(map(hispeed.bare, f['nets']))}: {d['cause']}; next: {d['next']}")
        report["diag"] = tot
    if first_escapes:
        routed_set = {r.net for r in results}
        for n, es in first_escapes.items():
            if n in routed_set:
                # on the board with its route; its uuids are the net's (DRC rollback takes them too)
                uids.setdefault(n, set()).update(escape_route.write_escapes(
                    pcb, rt.Board(bd.path, bd.copper, [], [], [], [], None, {}, bd.stack), es))
        report["escapes_first"] = sum(len(es) for n, es in first_escapes.items() if n in routed_set)
    report["seconds"] = round(time.time() - t0, 1)
    if dry_run or not results:
        return report
    if verify and uids:
        data = _route_drc(pcb, pro)
        bad = _bad_uuids(data)
        undo = {n for n, u in uids.items() if u & bad}
        # a pair goes or stays as one
        for _name, ns, _ in jobs:
            if len(ns) == 2 and (ns[0] in undo or ns[1] in undo):
                undo |= set(ns)
        if undo:
            rt.remove_items(pcb, set().union(*(uids[n] for n in undo if n in uids)))
            report["rolled_back"] = sorted(undo)
            report["routed"] = [x for x in report["routed"] if x["net"] not in undo]
            log(f"  DRC: rolled back {len(undo)} nets with new violations: {', '.join(sorted(map(hispeed.bare, undo)))}")
            if report["routed"]:
                data = _route_drc(pcb, pro)
        _check_routed_connections(report, data, log, pcb)
    report["backup"] = str(backup)
    return report


VICTIM_REACH = 0.6  # mm round a failed net's balls and fan-out vias: nets routed that close are its blockers
MAX_VICTIMS = 10  # a failed net whose blockers are more than this is left failed (the corridor is full, not taken)


SOFT_K = float(os.environ.get("REA_SOFT_K", "60"))  # cost factor of a cell another movable net holds: a crossing ~ 18 mm of detour
CASCADE_MAX = int(os.environ.get("REA_CASCADE_MAX", "10"))  # nets one negotiated move may involve
SOFT_MAX_VICTIMS = int(os.environ.get("REA_SOFT_VICTIMS", "4"))  # a soft route that crosses more nets than this is not tried


def _crossed(bd: rt.Board, r: Result, nets: set[str], clr: float, pre_items: set[int], scale: float = 0.8) -> set[str]:
    """The nets in ``nets`` whose copper laid in this run the result ``r`` comes within clearance of."""
    from shapely.geometry import LineString, Point
    from shapely.strtree import STRtree

    # 80% of the clearance: legal neighbours sit at the clearance (plus the grid margin); at exactly the clearance two
    # tracks ending at adjacent 0.5 mm-pitch pads touched, and PathFinder saw 108 nets in conflict that never cleared
    clr = scale * clr
    mine: dict[str, list] = {}
    for s_ in r.segments:
        mine.setdefault(s_["layer"], []).append(LineString([s_["a"], s_["b"]]).buffer(s_["w"] / 2 + clr, 4))
    # v183 (15 Dec): vias by the layers they span. With 205 tau-zero vias made blind/buried, a blind F.Cu-In2 via
    # counted as hitting In6 tracks, and the false conflicts fed PathFinder's cascade (6 -> 28 -> 66 -> 78 nets)
    cu = list(bd.copper)

    def vspan(lay) -> list[str]:
        if not lay or lay[0] not in cu or lay[1] not in cu:
            return cu
        i, j = sorted((cu.index(lay[0]), cu.index(lay[1])))
        return cu[i:j + 1]

    vby: dict[str, list] = {}
    for v in r.vias:
        g = Point(v["x"], v["y"]).buffer(v["size"] / 2 + clr, 8)
        for L in vspan(v.get("layers")):
            vby.setdefault(L, []).append(g)
    out: set[str] = set()
    trees = {L: STRtree(g) for L, g in mine.items()}
    vtrees = {L: STRtree(g) for L, g in vby.items()}
    for t in bd.tracks:
        if t.net not in nets or t.net in out or id(t) in pre_items:
            continue
        g = LineString([t.a, t.b]).buffer(t.w / 2, 4) if t.length > 0 else Point(t.a).buffer(t.w / 2)
        tr, vt = trees.get(t.layer), vtrees.get(t.layer)
        if (tr is not None and len(tr.query(g, predicate="intersects"))) or (
                vt is not None and len(vt.query(g, predicate="intersects"))):
            out.add(t.net)
    for v in bd.vias:
        if v.net not in nets or v.net in out or id(v) in pre_items:
            continue
        g = Point(v.x, v.y).buffer(v.size / 2, 8)
        sp = bd.span(v)
        if any(len(trees[L].query(g, predicate="intersects")) for L in sp if L in trees) or any(
                len(vtrees[L].query(g, predicate="intersects")) for L in sp if L in vtrees):
            out.add(v.net)
    return out


PF_ITERS = int(os.environ.get("REA_PF_ITERS", "6"))  # PathFinder rounds
PF_PRES0 = float(os.environ.get("REA_PF_PRES0", "4"))  # present-congestion factor of round 1 (doubles each round)
PF_HIST_K = float(os.environ.get("REA_PF_HIST", "0.5"))  # extra cost per past conflict in a cell


def _new_vias(existing, net: str, proposed: list[dict]) -> list[dict]:
    """Reuse an identical drill on the same net, including earlier branches of this route."""
    if not proposed:
        return []
    seen = {(v.x, v.y, v.size, v.drill, tuple(v.layers)) for v in existing if v.net == net}
    out = []
    for v in proposed:
        # Match the coordinates via_sexpr will write. Keep existing KiCad coordinates at full precision.
        key = (round(v["x"], 4), round(v["y"], 4), v["size"], v["drill"],
               tuple(v.get("layers") or ("F.Cu", "B.Cu")))
        if key not in seen:
            seen.add(key)
            out.append(v)
    return out


def _enters_reservation(bd, nets, regions, segments, vias):
    from shapely.geometry import LineString, Point, box

    pads = [Point(p.x, p.y) for p in bd.pads if p.net in nets]
    for region in regions:
        area = box(*region)
        if any(area.covers(p) for p in pads):
            continue
        if any(area.distance(LineString([s["a"], s["b"]])) <= s["w"] / 2 for s in segments):
            return True
        if any(area.distance(Point(v["x"], v["y"])) <= v["size"] / 2 for v in vias):
            return True
    return False


def parse_regions(value: str) -> list[tuple]:
    out = []
    for part in value.split(";"):
        if not part.strip():
            continue
        coords = [float(t) for t in part.split(",")]
        if len(coords) != 4 or not all(map(math.isfinite, coords)):
            raise ValueError("expected four finite coordinates per --avoid region")
        x, y, u, v = coords
        if x == u or y == v:
            raise ValueError("--avoid needs a nonempty rectangle")
        out.append((min(x, u), min(y, v), max(x, u), max(y, v)))
    return out


def _env_regions() -> list[tuple]:
    """REA_AVOID="x0,y0,x1,y1;x0,y0,x1,y1" (mm)."""
    out = []
    for part in os.environ.get("REA_AVOID", "").split(";"):
        v = [float(t) for t in part.split(",") if t.strip()]
        if len(v) == 4:
            out.append((min(v[0], v[2]), min(v[1], v[3]), max(v[0], v[2]), max(v[1], v[3])))
    return out


def negotiate_open(pcb: str | Path, movable, fixed, max_seconds: float = 1500, log=print,
                   targets: set[str] | None = None, layers: list[str] | None = None) -> dict:
    """v183 (14 Dec): negotiated completion (PathFinder, McMurchie & Ebeling 1995) for the nets completion left open.

    Tau-zero 10L: completion without FreeRouting joined 101 nets and left 29 (with FreeRouting: 24 signal nets), nearly
    all "walled in" by nets routed before them. Hidden all at once, the other movable copper would let 29 of the 34
    open nets through; ripping up neighbours one step at a time (``_ripup_queue``, ``route.ripup_rest``, a one-step
    negotiation) gained nothing: each move walled in the net it displaced.

    Here every open net routes with the other movable nets' copper passable at a cost: the present factor (PF_PRES0,
    doubling each round) times 1 + PF_HIST_K x the conflicts seen in that cell before. Nets that end a round in
    conflict (each other's copper within clearance) route again next round, the ones they collide with too. After
    PF_ITERS rounds what still collides is ripped (the most-fought-over first) and routed with hard obstacles. The
    result is written only if fewer joins are open than before.

    ``movable(net)``: may be re-routed; ``fixed(item)``: a track or via that stays (fan-out, what was there before
    routing). Returns {"open_before", "open_after", "rounds", "kept", "seconds", ...}."""
    pcb = Path(pcb)
    t0 = time.time()
    bd = rt.load(pcb)
    zones = rt.filled_zones(pcb)
    sig = layers or [L for L in bd.copper if L not in rt.plane_layers(bd)]
    cnt: dict[str, int] = {}
    for p in bd.pads:
        if p.net:
            cnt[p.net] = cnt.get(p.net, 0) + 1
    nets = {n for n, c in cnt.items() if c >= 2 and movable(n)}
    router = Router(bd, Settings())
    router.zones = zones
    router.complete_nets = set(nets)

    def opened(ns) -> int:
        return sum(len(islands(bd, n, zones)) - 1 for n in ns)

    fixed_ids = {id(o) for o in bd.tracks + bd.vias if o.net not in nets or fixed(o)}
    open0 = sorted(n for n in nets if len(islands(bd, n, zones)) > 1 and (targets is None or n in targets))
    tg = set(open0)
    out = {"open_before": len(open0), "joins_before": opened(nets), "target_joins_before": opened(tg), "rounds": 0,
           "kept": False}
    if not open0:
        out["seconds"] = round(time.time() - t0)
        return out
    snap = (list(bd.tracks), list(bd.vias))
    ox, oy, ex, ey = bd.outline.bounds if bd.outline is not None else (0, 0, 300, 300)
    res = router.st.res
    grids = {L: np.zeros((int((ey - oy) / res) + 2, int((ex - ox) / res) + 2), dtype=np.uint8) for L in sig}
    router.soft_hist = (ox, oy, res, grids)
    new: dict[str, Result] = {}  # net -> its copper laid here (in memory until the end)
    gone: list = []  # the board's own items ripped (removed from the file at the end)

    def rip(m):
        ids = {id(o) for o in bd.tracks + bd.vias if o.net == m and id(o) not in fixed_ids}
        gone.extend(o for o in bd.tracks + bd.vias if id(o) in ids and getattr(o, "uuid", ""))
        bd.tracks = [t for t in bd.tracks if id(t) not in ids]
        bd.vias = [v for v in bd.vias if id(v) not in ids]
        new.pop(m, None)

    def conflicts(m, scale: float = 0.8) -> set[str]:
        r = new.get(m)
        if r is None:
            return set()
        own = {id(o) for o in bd.tracks + bd.vias if o.net == m}
        return _crossed(bd, r, nets - {m}, router.min_clr, fixed_ids | own, scale=scale)

    queue = list(open0)
    fought: dict[str, int] = {}
    try:
        for it in range(PF_ITERS):
            if not queue or time.time() - t0 > max_seconds:
                break
            out["rounds"] = it + 1
            pres = PF_PRES0 * 2 ** it
            router.soft_table = [1.0] + [pres * (1 + PF_HIST_K * (v - 1)) for v in range(1, 256)]
            got = 0
            for m in queue:
                if time.time() - t0 > max_seconds:
                    break
                rip(m)
                router.soft_ids = {id(o) for o in bd.tracks + bd.vias if o.net in nets and o.net != m
                                   and id(o) not in fixed_ids}
                router.soft_cells = []
                try:
                    r = router.route_net(router.job_for([m], sig))
                finally:
                    router.soft_ids = set()
                if r.ok and r.segments:
                    _add_to_board(bd, r)
                    new[m] = r
                    got += 1
                for L, x, y in router.soft_cells:  # history: these cells were fought over
                    g = grids.get(L)
                    if g is None:  # v259: a pad's own layer outside --layers (join --layers In2.Cu hit F.Cu)
                        continue
                    j, i = int(round((y - oy) / res)), int(round((x - ox) / res))
                    if 0 <= j < g.shape[0] and 0 <= i < g.shape[1] and g[j, i] < 200:
                        g[max(0, j - 2):j + 3, max(0, i - 2):i + 3] += 1
            clash: set[str] = set()
            for m in list(new):
                c = conflicts(m)
                if c:
                    clash |= c | {m}
            strict = ""
            if not clash:
                # v183 (15 Dec): a clean round at 80% of the clearance is checked at 97% before it counts as
                # converged; tau-zero's converged joins lost to a 0.077 and a 0.083 mm gap (rule 0.09)
                for m in list(new):
                    c = conflicts(m, 0.97)
                    if c:
                        clash |= c | {m}
                strict = " (at the full clearance)" if clash else ""
            for m in clash:
                fought[m] = fought.get(m, 0) + 1
            log(f"  pathfinder round {it + 1}: {got} of {len(queue)} routed, {len(clash)} nets in conflict "
                f"(open joins {opened(nets)}){strict}" + (f": {', '.join(sorted(hispeed.bare(m) for m in clash))}"
                                                  if 0 < len(clash) <= 4 else ""))
            queue = sorted(clash, key=lambda m: (-fought[m], m))
        converged = out["rounds"] > 0 and not queue
        # v183 (15 Dec): a last round without conflicts is a consistent board as it stands: keep it. The merge below
        # re-adds routes one by one onto the old board, where a mover collides with the old copper of the net it made
        # way for; tau-zero's RESET/GPO/IRQ converged to 0 conflicts in 4-7 rounds and the merge dropped them all
        out["converged"] = converged
        router.soft_table = None
        router.soft_hist = None
        if not converged:
            # merge (monotonic): back to the board as it was, then each net's new route goes in only if it collides
            # with nothing and leaves the net no less joined; the nets that made way first, then the open ones. Ripping
            # whatever still collided instead lost more than it gained on a FreeRouting board (16 -> 30 open nets).
            router.soft_table = None
            router.soft_hist = None
            cand = dict(new)
            new.clear()
            gone.clear()
            bd.tracks, bd.vias = list(snap[0]), list(snap[1])
            order = [m for m in cand if m not in open0] + [m for m in cand if m in open0]
            for _pass in range(2):
                took = 0
                for m in order:
                    if m in new:
                        continue
                    r = cand[m]
                    was = len(islands(bd, m, zones))
                    t0_, v0_ = list(bd.tracks), list(bd.vias)
                    g0 = len(gone)
                    rip(m)
                    _add_to_board(bd, r)
                    new[m] = r
                    if conflicts(m) or len(islands(bd, m, zones)) > was:
                        bd.tracks, bd.vias = t0_, v0_
                        del gone[g0:]
                        new.pop(m, None)
                        continue
                    took += 1
                if not took:
                    break
        out["merged"] = len(new)
        # what is still open gets one plain try on the merged board: the targets, and (v183, 15 Dec) movers that
        # made way and then found no route (tau-zero: LRADC closed, three movers left open, 2 -> 3)
        for m in sorted(n for n in nets if len(islands(bd, n, zones)) > 1 and n not in new
                        and (targets is None or n in targets or n in fought)):
            if time.time() - t0 > max_seconds * 1.2:
                break
            r = router.route_net(router.job_for([m], sig))
            if r.ok and r.segments:  # hard obstacles everywhere: legal as it is
                _add_to_board(bd, r)
                new[m] = r
    finally:
        router.soft_table = None
        router.soft_hist = None
    after = opened(nets)
    still = sorted(hispeed.bare(n) for n in nets if len(islands(bd, n, zones)) > 1)
    out["still_open"] = still[:12]
    out.update(joins_after=after, open_after=len(still),
               rerouted=len(new), target_joins_after=opened(tg))
    if after < out["joins_before"]:
        text0 = pcb.read_text()
        rt.remove_items(pcb, {o.uuid for o in gone if o.uuid})
        uids = _write(pcb, list(new.values()))
        out["kept"] = True
        # DRC: a net whose new copper breaks a rule goes again (it stays open; the rest is kept)
        bad = _drc_bad_uuids(pcb, pcb.with_suffix(".kicad_pro"))
        undo = {n for n, u in uids.items() if u & bad}
        if undo and os.environ.get("REA_PF_KEEP_PRE_ROLLBACK"):
            shutil.copy2(pcb, pcb.with_name(pcb.stem + ".pre-rollback.kicad_pcb"))
        if undo:
            # v183 (15 Dec): first re-route just the nets DRC flagged, on the board as written, every other copper
            # hard. Tau-zero: one WL_BT_ANT via 0.077 mm from a pad (rule 0.09, a grid rounding) made the rollback
            # below restore old copper that collided with the new routes, and the whole converged join was lost
            rt.remove_items(pcb, set().union(*(uids[n] for n in undo)))
            bd2 = rt.load(pcb)
            r2 = Router(bd2, Settings())
            r2.zones = rt.filled_zones(pcb)
            fixed_up = {}
            for n in sorted(undo):
                rr = r2.route_net(r2.job_for([n], sig))
                if rr.ok and rr.segments:
                    _add_to_board(bd2, rr)
                    fixed_up[n] = rr
            if fixed_up:
                u2 = _write(pcb, list(fixed_up.values()))
                uids.update(u2)
            bad = _drc_bad_uuids(pcb, pcb.with_suffix(".kicad_pro"))
            redo = {n for n, u in uids.items() if u & bad}
            failed = set(undo) - set(fixed_up)
            if not redo and not failed:
                out["rerouted_after_drc"] = sorted(hispeed.bare(n) for n in undo)
                undo = set()
            else:
                undo |= redo
        for _ in range(3):
            if not undo:
                break
            # v183 (15 Dec): a net rolled back gets its old copper back. Removing only its new copper left a mover
            # (tau-zero: +1V8) in pieces, KiCad unconnected 4 -> 30. Rewrite from the file as it was, without them
            pcb.write_text(text0)
            keep = {n: r for n, r in new.items() if n not in undo}
            rt.remove_items(pcb, {o.uuid for o in gone if o.uuid and o.net in keep})
            uids = _write(pcb, list(keep.values()))
            out["rolled_back"] = sorted(hispeed.bare(n) for n in undo)
            bad = _drc_bad_uuids(pcb, pcb.with_suffix(".kicad_pro"))
            undo |= {n for n, u in uids.items() if u & bad}
            if not any(u & bad for u in uids.values()):
                break
    else:
        bd.tracks, bd.vias = snap
    out["seconds"] = round(time.time() - t0)
    log(f"  pathfinder: the {len(tg)} requested nets' open joins {out['target_joins_before']} -> "
        f"{out['target_joins_after']}; every movable net's {out['joins_before']} -> {after} "
        f"({'kept' if out['kept'] else 'not kept: the whole board must not get worse'}, {out['seconds']} s)")
    return out


def _negotiate(pcb, bd, router, jobs, by, escape_of, results, report, uids, pre_items, t0, max_seconds, log) -> None:
    """v180: rip-up and retry, one failed net at a time. Tau-zero's DQS pairs and byte-lane nets failed as "walled in"
    at the DRAM because CA and the first lanes had routed past their balls. For each failed net, the nets this run
    routed within VICTIM_REACH of its balls and fan-out vias are ripped up, the failed net routes first, then they
    route again around it. The attempt is kept only if all of them route, so routing never loses a net."""
    from shapely.geometry import LineString, Point

    job_of = {}
    for name, ns, lay in jobs:
        for n in ns:
            job_of[n] = (name, ns, lay)
    gained = tried = 0
    for f in list(report["failed"]):
        if max_seconds and time.time() - t0 > 1.5 * max_seconds:
            break
        fnets = set(f["nets"])
        spots = [Point(p.x, p.y) for p in bd.pads if p.net in fnets]
        spots += [Point(v.x, v.y) for v in bd.vias if v.net in fnets]
        victims = set()
        for r in results:
            if any(LineString([sg["a"], sg["b"]]).distance(q) < VICTIM_REACH for sg in r.segments for q in spots):
                victims.add(r.net)
        # v182: the nets that fence it off further out. Tau-zero's byte-lane balls failed as "walled in" with open
        # copper round their vias: lane-mates and the CA bus routed before them ran from edge to edge of the field.
        # Route the failed net as if this run's routes were not there; the nets its path runs into are the blockers.
        victims |= _blockers(router, bd, job_of, fnets, results, pre_items, by, escape_of)
        for n in list(victims):  # a pair goes as one
            victims |= set(job_of.get(n, (None, [n], None))[1])
        victims -= fnets
        if not victims or len(victims) > MAX_VICTIMS:
            continue
        tried += 1
        snap = (list(bd.tracks), list(bd.vias))
        bd.tracks = [t for t in bd.tracks if not (t.net in victims and id(t) not in pre_items)]
        bd.vias = [v for v in bd.vias if not (v.net in victims and id(v) not in pre_items)]
        order, seen = [], set()
        for n in [*sorted(fnets), *sorted(victims)]:
            name, ns, lay = job_of.get(n, (None, None, None))
            if ns is None or tuple(ns) in seen:
                continue
            seen.add(tuple(ns))
            order.append((name, ns, lay))
        new, ok = [], True
        for name, ns, lay in order:
            done, _why = _route_job(router, bd, ns, lay, escape_of.get(name), _vb(by, name, ns))
            if not done:
                ok = False
                break
            for r in done:
                _add_to_board(bd, r)
            new.append((name, done))
        if not ok:
            bd.tracks, bd.vias = snap
            continue
        rt.remove_items(pcb, set().union(*(uids.pop(n, set()) for n in victims)))
        flat = [r for _, d in new for r in d]
        uids.update(_write(pcb, flat))
        results[:] = [r for r in results if r.net not in victims] + flat
        report["routed"] = [x for x in report["routed"] if x["net"] not in victims] + [
            {"group": name, "net": r.net, "length": r.length, "vias": len(r.vias), "seconds": r.seconds}
            for name, d in new for r in d]
        report["failed"] = [x for x in report["failed"] if x is not f]
        gained += len(fnets)
        log(f"  rip-up and retry: {', '.join(map(hispeed.bare, sorted(fnets)))} routed after re-routing "
            f"{', '.join(map(hispeed.bare, sorted(victims)))}")
    if tried:
        log(f"  rip-up and retry: {gained} more nets routed ({tried} failed nets tried)")
        report["negotiation"] = {"tried": tried, "gained": gained}


def _reorder_lanes(pcb, bd, router, jobs, by, escape_of, results, report, uids, pre_items, t0, max_seconds,
                   log) -> None:
    """v183: a byte lane whose own bits fence each other routes again as a whole, in another order.

    Tau-zero (7 Dec diagnosis, default on): every DDR net still failing after rip-up was "fenced by" lane-mates of the
    same byte (DQ17/18/20/21/23/DM2 by DQ16, DQ19 and DQS2, routed before them). One-net rip-up cannot fix that: freeing
    one bit walls in the next, and its all-or-nothing keep throws the attempt away. Here the lane's routed nets come
    up together and the lane routes in a few orders (failed bits first, reversed, by ball position across and along the
    field); the order that routes the most of the lane is kept, if it beats what the lane had."""
    by_group: dict[str, list] = {}
    for name, ns, lay in jobs:
        by_group.setdefault(name, []).append((name, ns, lay))
    failed_groups = {f["group"] for f in report["failed"] if _is_lane(f["group"])}
    gained = 0
    for g in sorted(failed_groups):
        if max_seconds and time.time() - t0 > 2.0 * max_seconds:
            break
        gjobs = list(by_group.get(g, []))
        fn0 = {n for f in report["failed"] if f["group"] == g for n in f["nets"]}
        # the lane's strobe and the nets the diagnosis finds in the way come up too (7 Dec: byte 2 was fenced by
        # DQS2, CA2 and ODT0 as much as by its own bits)
        job_of = {n: j for j in jobs for n in j[1]}
        extra: set[str] = set()
        m = re.search(r"(\d+)$", g)
        for name2, js in by_group.items():
            if m and name2 != g and "DQS" in name2.upper() and name2.endswith(m.group(1)):
                extra |= {n for _, ns, _ in js for n in ns}
        for n in sorted(fn0):
            extra |= _blockers(router, bd, job_of, {n}, results, pre_items, by, escape_of)
        extra -= {n for _, ns, _ in gjobs for n in ns}
        if len(extra) <= 8:
            seen = {tuple(j[1]) for j in gjobs}
            for n in sorted(extra):
                j = job_of.get(n)
                if j and tuple(j[1]) not in seen:
                    seen.add(tuple(j[1]))
                    gjobs.append(j)
        gnets = {n for _, ns, _ in gjobs for n in ns}
        before = {r.net for r in results if r.net in gnets}
        fnets = {n for f in report["failed"] if f["group"] == g for n in f["nets"]}

        def anchor(ns):
            pts = [(p.x, p.y) for p in bd.pads if p.net in ns]
            return (sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts)) if pts else (0.0, 0.0)

        base = list(gjobs)
        orders = {
            "failed first": sorted(base, key=lambda j: (not (set(j[1]) & fnets), base.index(j))),
            "reversed": base[::-1],
            "by y": sorted(base, key=lambda j: anchor(j[1])[1]),
            "by -y": sorted(base, key=lambda j: -anchor(j[1])[1]),
            "by x": sorted(base, key=lambda j: anchor(j[1])[0]),
            "by -x": sorted(base, key=lambda j: -anchor(j[1])[0]),
        }
        snap = (list(bd.tracks), list(bd.vias))
        best = (len(before), None, None)
        for label, order in orders.items():
            bd.tracks = [t for t in snap[0] if not (t.net in gnets and id(t) not in pre_items)]
            bd.vias = [v for v in snap[1] if not (v.net in gnets and id(v) not in pre_items)]
            new = []
            for name, ns, lay in order:
                done, _why = _route_job(router, bd, ns, lay, escape_of.get(name), _vb(by, name, ns))
                for r in done or []:
                    _add_to_board(bd, r)
                    new.append(r)
            if len({r.net for r in new}) > best[0]:
                best = (len({r.net for r in new}), label, new)
        bd.tracks, bd.vias = snap
        if best[1] is None:
            continue
        _, label, new = best
        bd.tracks = [t for t in snap[0] if not (t.net in gnets and id(t) not in pre_items)]
        bd.vias = [v for v in snap[1] if not (v.net in gnets and id(v) not in pre_items)]
        for r in new:
            _add_to_board(bd, r)
        rt.remove_items(pcb, set().union(*(uids.pop(n, set()) for n in before)))
        uids.update(_write(pcb, new))
        results[:] = [r for r in results if r.net not in gnets] + new
        routed_now = {r.net for r in new}
        grp = {n: j[0] for j in gjobs for n in j[1]}
        report["routed"] = [x for x in report["routed"] if x["net"] not in gnets] + [
            {"group": grp.get(r.net, g), "net": r.net, "length": r.length, "vias": len(r.vias), "seconds": r.seconds}
            for r in new]
        report["failed"] = [x for x in report["failed"] if not set(x["nets"]) & gnets] + [
            {"group": nm, "nets": ns, "why": "lost its place when the lane routed again in a new order"}
            for nm, ns, _ in gjobs if not set(ns) <= routed_now]
        gained += len(routed_now) - len(before)
        log(f"  lane re-order: {g} routed {len(routed_now)}/{len(gnets)} in order '{label}' (was {len(before)})")
    if gained:
        report["lane_reorder"] = {"gained": gained}


_BIT = re.compile(r"(^|_)DQ\d+$", re.I)  # a data bit (not DQS, not DM): the ones a byte may swap among themselves

_SWAP_PCB = r"""
import json, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
for sw in json.load(open(sys.argv[2])):
    fp = b.FindFootprintByReference(sw["ref"])
    nets = {k: b.FindNet(v) for k, v in (("a", sw["a_net"]), ("b", sw["b_net"]))}
    for pad in fp.Pads():
        if pad.GetNumber() == sw["a_ball"]:
            pad.SetNet(nets["b"])
        elif pad.GetNumber() == sw["b_ball"]:
            pad.SetNet(nets["a"])
    for t in b.GetTracks():
        p = t.GetPosition() if t.Type() == pcbnew.PCB_VIA_T else None
        pts = [p] if p is not None else [t.GetStart(), t.GetEnd()]
        near = lambda xy: any(abs(pcbnew.ToMM(q.x) - xy[0]) < 0.005 and abs(pcbnew.ToMM(q.y) - xy[1]) < 0.005 for q in pts)
        if any(near(xy) for xy in sw["a_copper"]) and t.GetNetname() == sw["a_net"]:
            t.SetNet(nets["b"])
        elif any(near(xy) for xy in sw["b_copper"]) and t.GetNetname() == sw["b_net"]:
            t.SetNet(nets["a"])
b.Save(sys.argv[1])
"""


def swap_bits_in_schematic(sch_dir: Path, ref: str, swaps: list[dict]) -> list[str]:
    """v183: the schematic side of a DQ bit swap. On the sheet that holds ``ref`` (the DRAM), each swapped net has one
    label at the DRAM pin; swapping the two labels' text moves the connections exactly as the board's pads moved.
    Returns what it changed (or why it could not)."""
    out = []
    sheets = [p for p in sorted(Path(sch_dir).glob("*.kicad_sch")) if f'(property "Reference" "{ref}"' in p.read_text()]
    if len(sheets) != 1:
        return [f"{ref}: on {len(sheets)} sheets; swap the labels by hand: {swaps}"]
    sh = sheets[0]
    text = sh.read_text()
    for sw in swaps:
        a, b = hispeed.bare(sw["a_net"]), hispeed.bare(sw["b_net"])
        pat = lambda n: re.compile(r'\((global_label|label|hierarchical_label) "' + re.escape(n) + r'"')
        if len(pat(a).findall(text)) != 1 or len(pat(b).findall(text)) != 1:
            out.append(f"{sh.name}: {a} / {b} not one label each; swap them by hand")
            continue
        text = pat(a).sub(lambda m: f'({m.group(1)} "\x00SWAP\x00"', text)
        text = pat(b).sub(lambda m: f'({m.group(1)} "{a}"', text)
        text = text.replace('"\x00SWAP\x00"', f'"{b}"')
        out.append(f"{sh.name}: {ref} pins of {a} and {b} swapped")
    sh.write_text(text)
    return out


def _swap_bits(pcb, bd, router, jobs, by, escape_of, results, report, uids, pre_items, t0, max_seconds, log) -> None:
    """v183 (11 Dec): DQ bit swapping within a byte, driven by the router.

    Tau-zero on 10 layers: DQ21 and DQ29 failed in every run, fenced only by their own byte-mates. The SoC's ball order
    does not follow the DRAM's, so on one layer one bit has to cross the others; a fixed swap table (from straight
    lines between the balls) only moved the failure to DQ20/DQ23, because real routes bend round the fan-out. LPDDR4
    lets the data bits of a byte be swapped (DQS and DM stay). For a bit still failing, its DRAM ball trades nets with
    a byte-mate's (nearest first), the byte routes again, and the swap is kept only if the byte routes more nets. The
    board's pads and fan-out copper move with it; the schematic follows (``swap_bits_in_schematic``)."""
    by_group: dict[str, list] = {}
    for name, ns, lay in jobs:
        by_group.setdefault(name, []).append((name, ns, lay))
    arr_size = {a.ref: len(a.pads) for a in rt.arrays(bd)}
    swaps_done = []
    for g in sorted({f["group"] for f in report["failed"] if _is_lane(f["group"])}):
        if max_seconds and time.time() - t0 > 2.5 * max_seconds:
            break
        m = re.search(r"(\d+)$", g)
        gjobs = list(by_group.get(g, []))
        for name2, js in by_group.items():
            if m and name2 != g and "DQS" in name2.upper() and name2.endswith(m.group(1)):
                gjobs += js
        gnets = {n for _, ns, _ in gjobs for n in ns}
        bits = sorted(n for n in gnets if _BIT.search(hispeed.bare(n)))
        for fn in sorted({n for f in report["failed"] if f["group"] == g for n in f["nets"]} & set(bits)):
            if {r.net for r in results} >= {fn}:
                continue
            ends = [p for p in bd.pads if p.net == fn and p.ref in arr_size]
            if len({p.ref for p in ends}) < 2:
                continue
            dram = min({p.ref for p in ends}, key=lambda r: arr_size[r])
            pa = next(p for p in ends if p.ref == dram)
            mates = []
            for n2 in bits:
                if n2 == fn:
                    continue
                pb = next((p for p in bd.pads if p.net == n2 and p.ref == dram), None)
                if pb:
                    mates.append((math.dist((pa.x, pa.y), (pb.x, pb.y)), n2, pb))
            before = len({r.net for r in results if r.net in gnets})

            def fanout_copper(p):
                ts = [t for t in bd.tracks if id(t) in pre_items and t.length < 0.8 and t.net == p.net
                      and min(math.dist(t.a, (p.x, p.y)), math.dist(t.b, (p.x, p.y))) < 0.01]
                ends_ = [t.b if math.dist(t.a, (p.x, p.y)) < 0.01 else t.a for t in ts] + [(p.x, p.y)]
                vs = [v for v in bd.vias if v.net == p.net and any(math.dist((v.x, v.y), e) < 0.01 for e in ends_)]
                return ts, vs

            def swap(pa_, pb_):
                ca, cb = fanout_copper(pa_), fanout_copper(pb_)
                na, nb = pa_.net, pb_.net
                pa_.net, pb_.net = nb, na
                for o in ca[0] + ca[1]:
                    o.net = nb
                for o in cb[0] + cb[1]:
                    o.net = na
                return ca, cb

            snap = (list(bd.tracks), list(bd.vias))
            kept = False
            for _d, n2, pb in sorted(mates, key=lambda x: x[0])[:4]:
                a_net, b_net = pa.net, pb.net
                ca, cb = swap(pa, pb)
                # keep the byte's other routes; only the failed bit and the mate it trades balls with route again, in
                # both orders (a whole-byte re-route without the breakout and rescue passes routes far fewer: 5-7/11)
                keep_r = [r for r in results if r.net in gnets and r.net not in (fn, n2)]
                base_t = [t for t in snap[0] if not (t.net in (fn, n2) and id(t) not in pre_items)]
                base_v = [v for v in snap[1] if not (v.net in (fn, n2) and id(v) not in pre_items)]
                pair_jobs = [j for j in gjobs if fn in j[1] or n2 in j[1]]
                best_new: list = []
                for order in (pair_jobs, pair_jobs[::-1]):
                    bd.tracks, bd.vias = list(base_t), list(base_v)
                    cand = []
                    for name, ns, lay in order:
                        done, _w = _route_job(router, bd, ns, lay, escape_of.get(name), _vb(by, name, ns))
                        for r in done or []:
                            _add_to_board(bd, r)
                            cand.append(r)
                    if len(cand) > len(best_new):
                        best_new = cand
                    if len(cand) == len(pair_jobs):
                        break
                bd.tracks, bd.vias = list(base_t), list(base_v)
                for r in best_new:
                    _add_to_board(bd, r)
                new = keep_r + best_new
                got = {r.net for r in new}
                log(f"  bit swap try: {hispeed.bare(fn)} with {hispeed.bare(n2)} ({dram}.{pa.num}/{pb.num}): "
                    f"{len(got)}/{len(gnets)} routed (was {before}); open: "
                    f"{', '.join(sorted(hispeed.bare(x) for x in gnets - got))}")
                if len(got) > before:
                    rec = {"ref": dram, "a_ball": pa.num, "b_ball": pb.num, "a_net": a_net, "b_net": b_net,
                           "a_copper": [list(t.a) for t in ca[0]] + [list(t.b) for t in ca[0]] + [[v.x, v.y] for v in ca[1]],
                           "b_copper": [list(t.a) for t in cb[0]] + [list(t.b) for t in cb[0]] + [[v.x, v.y] for v in cb[1]],
                           "group": g}
                    old = {r.net for r in results if r.net in gnets}
                    rt.remove_items(pcb, set().union(*(uids.pop(n, set()) for n in old)))
                    import json as _json
                    import subprocess
                    import tempfile

                    from .route import kicad_python

                    with tempfile.TemporaryDirectory(prefix="rea-swap-") as td:
                        (Path(td) / "s.py").write_text(_SWAP_PCB)
                        (Path(td) / "s.json").write_text(_json.dumps([rec]))
                        subprocess.run([kicad_python(), str(Path(td) / "s.py"), str(pcb), str(Path(td) / "s.json")],
                                       capture_output=True, timeout=600)
                    uids.update(_write(pcb, new))
                    results[:] = [r for r in results if r.net not in gnets] + new
                    report["routed"] = [x for x in report["routed"] if x["net"] not in gnets] + [
                        {"group": g, "net": r.net, "length": r.length, "vias": len(r.vias), "seconds": r.seconds}
                        for r in new]
                    report["failed"] = [x for x in report["failed"] if not set(x["nets"]) & gnets] + [
                        {"group": nm, "nets": ns, "why": "still fenced after a bit swap"}
                        for nm, ns, _ in gjobs if not set(ns) <= got]
                    swaps_done.append(rec)
                    log(f"  bit swap: {dram}.{pa.num} {hispeed.bare(a_net)} <-> {dram}.{pb.num} {hispeed.bare(b_net)}: "
                        f"{g} routes {len(got)}/{len(gnets)} (was {before})")
                    kept = True
                    break
                swap(pa, pb)  # undo
            if not kept:
                bd.tracks, bd.vias = snap
    if swaps_done:
        report["bit_swaps"] = [{k: v for k, v in sw.items() if not k.endswith("_copper")} for sw in swaps_done]
        sch = swap_bits_in_schematic(Path(pcb).parent, swaps_done[0]["ref"], swaps_done)
        report["bit_swaps_schematic"] = sch
        for line in sch:
            log(f"  {line}")


def _flip_vias(pcb, bd, router, jobs, by, escape_of, results, report, uids, pre_items, t0, max_seconds, log) -> None:
    """v183 (11 Dec): a failed lane bit's fan-out via moves to another diagonal of its ball.

    Tau-zero 10L: DQ20/21/29 failed in every run, walled in at their SoC balls: the dog-bone via pointed where the
    byte's ribbon passes. Bit swaps, a second layer and channel-only routing all measured worse or equal. Here each
    other diagonal of the ball that is legal (copper, hole and hole-to-hole clearance) is tried; the net routes alone
    and the first position that gets it through is kept (board edited: old via and stub out, new ones in)."""
    from shapely.geometry import LineString, Point

    R = bd.rules
    clr = float(R.get("min_clearance", 0.1))
    hole_clr = float(R.get("min_hole_clearance", 0.25))
    h2h = float(R.get("min_hole_to_hole", 0.25))
    arr_refs = {a.ref for a in rt.arrays(bd)}
    job_of = {n: j for j in jobs for n in j[1]}
    done_any = []
    for f in list(report["failed"]):
        if max_seconds and time.time() - t0 > 2.5 * max_seconds:
            break
        if not _is_lane(f["group"]) or len(f["nets"]) != 1:
            continue
        fn = f["nets"][0]
        j = job_of.get(fn)
        if j is None:
            continue
        got = None
        for p in [q for q in bd.pads if q.net == fn and q.ref in arr_refs]:
            v = next((v for v in bd.vias if v.net == fn and id(v) in pre_items
                      and 0.2 < math.dist((v.x, v.y), (p.x, p.y)) < 0.8), None)
            if v is None:
                continue
            stub = next((t for t in bd.tracks if t.net == fn and id(t) in pre_items and
                         {tuple(map(lambda c: round(c, 3), t.a)), tuple(map(lambda c: round(c, 3), t.b))} ==
                         {(round(p.x, 3), round(p.y, 3)), (round(v.x, 3), round(v.y, 3))}), None)
            if stub is None:
                continue
            ox, oy = v.x - p.x, v.y - p.y
            for sx, sy in ((-1, 1), (1, -1), (-1, -1)):
                nx, ny = p.x + sx * ox, p.y + sy * oy
                c = Point(nx, ny)
                bad = False
                for o in bd.vias:
                    if o is v:
                        continue
                    dd = math.dist((o.x, o.y), (nx, ny))
                    if dd < o.drill / 2 + v.drill / 2 + h2h or (o.net != fn and dd < o.size / 2 + v.size / 2 + clr):
                        bad = True
                        break
                if bad:
                    continue
                for q in bd.pads:
                    if q.net != fn and q.geom().distance(c) < max(v.size / 2 + clr, v.drill / 2 + hole_clr):
                        bad = True
                        break
                if bad:
                    continue
                seg = LineString([(p.x, p.y), (nx, ny)])
                for t in bd.tracks:
                    if t.net != fn and (LineString([t.a, t.b]).distance(c) < max(v.size / 2, v.drill / 2 + hole_clr
                                                                               - clr) + t.w / 2 + clr - 1e-6
                                        or (t.layer == stub.layer and LineString([t.a, t.b]).distance(seg)
                                            < t.w / 2 + stub.w / 2 + clr - 1e-6)):
                        bad = True
                        break
                if bad:
                    continue
                old = (v.x, v.y, stub.a, stub.b)
                v.x, v.y = nx, ny
                stub.a, stub.b = (p.x, p.y), (nx, ny)
                res, _w = _route_job(router, bd, j[1], j[2], escape_of.get(j[0]), _vb(by, j[0], j[1]))
                if res:
                    got = (v, stub, res, p)
                    break
                v.x, v.y, stub.a, stub.b = old
            if got:
                break
        if not got:
            log(f"  via flip: {hispeed.bare(fn)}: no other diagonal gets it out")
            continue
        v, stub, res, p = got
        rt.remove_items(pcb, {v.uuid, stub.uuid})
        rt.insert_items(pcb, [rt.via_sexpr(fn, v.x, v.y, v.size, v.drill),
                              rt.segment_sexpr(fn, stub.a, stub.b, stub.w, stub.layer)])
        for r in res:
            _add_to_board(bd, r)
        uids.update(_write(pcb, res))
        results.extend(res)
        report["routed"].extend({"group": f["group"], "net": r.net, "length": r.length, "vias": len(r.vias),
                                 "seconds": r.seconds} for r in res)
        report["failed"] = [x for x in report["failed"] if x is not f]
        done_any.append(hispeed.bare(fn))
        log(f"  via flip: {hispeed.bare(fn)}: {p.ref}.{p.num}'s via to the other diagonal, routed")
    if done_any:
        report["via_flips"] = done_any


def _last_resort(pcb, bd, router, jobs, by, escape_of, results, report, uids, t0, max_seconds, log) -> None:
    """v183 (11 Dec): a lane bit that every other step failed routes with every signal layer allowed.

    Tau-zero 10L: DQ21/DQ29 stayed open after re-ordering, bit swaps, via flips, a second layer for the whole byte
    (worse: 4 open) and channel-only routing (worse: 6 open). An open bit is a dead board; a bit with a via pair more
    than its byte-mates is a delay to match. The extra layers are given to that one net only; the report and the
    quality gate name it (its via count differs from the byte's)."""
    sig = [L for L in bd.copper if L not in rt.plane_layers(bd)]
    job_of = {n: j for j in jobs for n in j[1]}
    rescued = []
    for f in list(report["failed"]):
        if max_seconds and time.time() - t0 > 3.0 * max_seconds:
            break
        if not _is_lane(f["group"]) or len(f["nets"]) != 1:
            continue
        j = job_of.get(f["nets"][0])
        if j is None:
            continue
        lay = list(j[2]) + [L for L in sig if L not in j[2]]
        res, why = _route_job(router, bd, j[1], lay, escape_of.get(j[0]), None)
        if not res:
            log(f"  last resort: {hispeed.bare(f['nets'][0])} fails on every layer too ({why})")
            continue
        for r in res:
            _add_to_board(bd, r)
        uids.update(_write(pcb, res))
        results.extend(res)
        report["routed"].extend({"group": f["group"], "net": r.net, "length": r.length, "vias": len(r.vias),
                                 "seconds": r.seconds, "extra_layers": True} for r in res)
        report["failed"] = [x for x in report["failed"] if x is not f]
        rescued.append(hispeed.bare(f["nets"][0]))
        log(f"  last resort: {hispeed.bare(f['nets'][0])} routed with every signal layer: {len(res[0].vias)} via(s) "
            "of its own beyond its fan-out (its byte-mates use their planned layer only); match its delay")
    if rescued:
        report["extra_layer_nets"] = rescued


RIP_LIMIT = 3  # times one net may be ripped up by the queue (history: stops two nets from trading places forever)


def _ripup_queue(pcb, bd, router, jobs, by, escape_of, results, report, uids, pre_items, t0, budget, log) -> None:
    """v183: rip-up and re-route with a queue (the negotiation the literature review ranked first).

    The rest of tau-zero (7 Dec): 47 of 51 failures were "fenced" by nets routed earlier in the same pass. One-net
    rip-up (``_negotiate``) keeps an attempt only if every ripped net routes again, so with crowded neighbours it
    never moves. Here a failed net rips up the nets in its way (``_blockers``), routes, and the ripped nets route
    again; those that cannot go back on the queue. A move is kept when the run's routed count does not drop and the
    failed net got through; each net may be ripped ``RIP_LIMIT`` times. Stops when a full pass gains nothing or the
    time budget is spent."""
    job_of = {n: (name, ns, lay) for name, ns, lay in jobs for n in ns}
    ripped: dict[str, int] = {}
    t_start = time.time()
    gained_total = moves = 0
    for _pass in range(4):
        gained = 0
        for f in list(report["failed"]):
            if time.time() - t_start > budget:
                break
            if f not in report["failed"]:
                continue
            fnets = set(f["nets"])
            k: dict = {}
            blockers = _blockers(router, bd, job_of, fnets, results, pre_items, by, escape_of, k)
            for n in list(blockers):
                blockers |= set(job_of.get(n, (None, [n], None))[1])
            blockers -= fnets
            if not blockers or any(ripped.get(n, 0) >= RIP_LIMIT for n in blockers) or len(blockers) > 8:
                continue
            before = len({r.net for r in results})
            snap = (list(bd.tracks), list(bd.vias), list(results))
            bd.tracks = [t for t in bd.tracks if not (t.net in blockers and id(t) not in pre_items)]
            bd.vias = [v for v in bd.vias if not (v.net in blockers and id(v) not in pre_items)]
            name, ns, lay = job_of[sorted(fnets)[0]]
            done, _why = _route_job(router, bd, ns, lay, escape_of.get(name), _vb(by, name, ns))
            if not done:
                bd.tracks, bd.vias, _ = snap
                continue
            for r in done:
                _add_to_board(bd, r)
            new, lost, seen = list(done), [], set()
            for n in sorted(blockers):
                j = job_of.get(n)
                if j is None or tuple(j[1]) in seen:
                    continue
                seen.add(tuple(j[1]))
                d2, w2 = _route_job(router, bd, j[1], j[2], escape_of.get(j[0]), _vb(by, j[0], j[1]))
                if d2:
                    for r in d2:
                        _add_to_board(bd, r)
                    new += d2
                else:
                    lost.append((j, w2))
            after = before - len(blockers) + len({r.net for r in new})
            if after < before:
                bd.tracks, bd.vias, _ = snap
                continue
            for n in blockers:
                ripped[n] = ripped.get(n, 0) + 1
            rt.remove_items(pcb, set().union(*(uids.pop(n, set()) for n in blockers)))
            uids.update(_write(pcb, new))
            results[:] = [r for r in results if r.net not in blockers] + new
            got = {r.net for r in new}
            report["routed"] = [x for x in report["routed"] if x["net"] not in blockers] + [
                {"group": job_of[r.net][0], "net": r.net, "length": r.length, "vias": len(r.vias), "seconds": r.seconds}
                for r in new]
            report["failed"] = [x for x in report["failed"] if not set(x["nets"]) & got and x is not f] + [
                {"group": j[0], "nets": j[1], "why": f"ripped up for {', '.join(map(hispeed.bare, sorted(fnets)))}: {w2}"}
                for j, w2 in lost]
            gained += after - before
            moves += 1
        gained_total += gained
        if gained <= 0 or time.time() - t_start > budget:
            break
    if moves:
        log(f"  rip-up queue: {moves} moves, {gained_total:+d} nets routed ({round(time.time() - t_start)} s)")
        report["ripup_queue"] = {"moves": moves, "gained": gained_total}


def _vb(by: dict, name: str, ns: list[str]) -> int | None:
    """The via budget of a job's group; for --nets jobs ("(nets)"), the group of its first net (v182)."""
    g = by.get(name) or by.get(f"net:{ns[0]}")
    return getattr(g, "max_vias", None)


def _is_lane(group: str) -> bool:
    """A DDR byte lane or its strobe (DQ/DM bits, DQS pair): the groups held to their fan-out vias (v182)."""
    return bool(re.search(r"BYTE|DQS|(?<![A-Z])DQ\d|LANE", (group or "").upper()))


def _blockers(router, bd, job_of, fnets, results, pre_items, by, escape_of, kinds: dict | None = None) -> set[str]:
    """Nets routed in this run whose copper the failed nets' unobstructed route runs into. ``kinds`` (if given)
    counts what was hit: "track" or "via" (a via the router added), and "none" when even the unobstructed route fails
    (the fan-out and the board itself wall the ball in)."""
    from shapely.geometry import LineString, Point

    name, ns, lay = job_of.get(sorted(fnets)[0], (None, None, None))
    if ns is None:
        return set()
    snap = (bd.tracks, bd.vias)
    bd.tracks = [t for t in snap[0] if id(t) in pre_items or t.net in fnets]
    bd.vias = [v for v in snap[1] if id(v) in pre_items or v.net in fnets]
    try:
        done, _ = _route_job(router, bd, ns, lay, escape_of.get(name), _vb(by, name, ns))
    finally:
        bd.tracks, bd.vias = snap
    if not done:
        if kinds is not None:
            kinds["none"] = kinds.get("none", 0) + 1
        return set()
    out = set()
    clr = router.min_clr
    for r in results:
        if r.net in fnets:
            continue
        for d in done:
            hit = False
            for sg in d.segments:
                a = LineString([sg["a"], sg["b"]])
                reach = sg.get("w", 0.1) / 2 + clr + 0.1
                for so in r.segments:
                    if so.get("layer") == sg.get("layer") and a.distance(LineString([so["a"], so["b"]])) < reach:
                        hit = "track"
                        break
                if not hit:
                    for v in r.vias:
                        if a.distance(Point(v["x"], v["y"])) < reach + 0.15:
                            hit = "via"
                            break
                if hit:
                    break
            if hit:
                out.add(r.net)
                if kinds is not None:
                    kinds[hit] = kinds.get(hit, 0) + 1
                break
    return out


def _neighbours(bd, net: str, reach: float = 1.0, pieces: list | None = None) -> list[dict]:
    """Other nets' copper round the net's own vias and pads: what a walled-in piece is walled in by. v183: pads and
    tracks too, and only round the piece (tau-zero's PMIC: the old via-only search listed vias from across the board
    for a QFN pin that FreeRouting's tracks had sealed in, and told the agent to share BGA fan-out vias)."""
    from shapely.geometry import LineString, Point

    allL = set(bd.copper)

    def players(p):
        return allL if p.kind == "thru_hole" or "*.Cu" in p.layers else {L for L in bd.copper if p.on(L)}

    if pieces:  # v183: round the stuck pieces only (islands): a BGA ball, its via and dog-bone included
        own = [(Point(v.x, v.y).buffer(v.size / 2, 8), (v.x, v.y), "via", allL) for g in pieces for v in g["vias"]]
        own += [(p.geom(), (p.x, p.y), f"{p.ref}.{p.num}", players(p)) for g in pieces for p in g["pads"]]
        own += [(LineString([t.a, t.b]).buffer(t.w / 2, 4), t.a, f"track {t.layer}", {t.layer})
                for g in pieces for t in g["tracks"]]
    else:
        own = [(Point(v.x, v.y).buffer(v.size / 2, 8), (v.x, v.y), "via", allL) for v in bd.vias if v.net == net]
        arr = {a.ref for a in rt.arrays(bd)}
        own += [(p.geom(), (p.x, p.y), f"{p.ref}.{p.num}", players(p)) for p in bd.pads
                if p.net == net and p.ref not in arr]
    if not own:
        return []
    others = []
    for o in bd.vias:
        if o.net != net:
            others.append((Point(o.x, o.y).buffer(o.size / 2, 8), "via", (o.x, o.y), o.net, allL))
    for t in bd.tracks:
        if t.net != net:
            others.append((LineString([t.a, t.b]).buffer(t.w / 2, 4), f"track {t.layer}", t.a, t.net, {t.layer}))
    for q in bd.pads:
        if q.net != net and q.net:
            others.append((q.geom(), f"pad {q.ref}.{q.num}", (q.x, q.y), q.net, players(q)))
    from shapely.strtree import STRtree

    tree = STRtree([g for g, *_ in others])
    lim = 0.45 if pieces or any(k != "via" for _g, _a, k, _l in own) else reach
    out, seen = [], set()
    for g, at, what, layers in own:
        for i in tree.query(g.buffer(lim)):
            og, kind, oat, onet, olayers = others[i]
            if not (layers & olayers):
                continue
            d = g.distance(og)
            key = (onet, kind, round(oat[0], 2), round(oat[1], 2))
            if d < lim and key not in seen:
                seen.add(key)
                out.append({"net": hispeed.bare(onet) or "?", "what": kind, "at": [round(oat[0], 2), round(oat[1], 2)],
                            "dist": round(d if what != "via" else math.dist(at, oat), 2), "from": what})
    return sorted(out, key=lambda x: x["dist"])[:24 if pieces else 8]


_PLANE_NET = re.compile(r"(^|/)(GND|VSS|\+|VDD|VCC)", re.I)


def _diagnose(bd, router, f: dict, blockers: set[str], kinds: dict) -> dict:
    """One failed net (or pair): cause, the copper responsible, and the next step that could change the outcome."""
    nets = f["nets"]
    name = ", ".join(map(hispeed.bare, nets))
    if kinds.get("none"):
        nb = []
        for n in nets:
            ids = [int(k) for k in re.findall(r"#(\d+): walled in", f.get("why", ""))]
            isl = islands(bd, n, getattr(router, "zones", None)) if ids else []
            pieces = [isl[k] for k in ids if k < len(isl)]
            nb += _neighbours(bd, n, pieces=pieces or None)
        shareable = [x for x in nb if _PLANE_NET.search(x["net"])]
        walls = ", ".join(f"{x['net']} {x.get('what', 'via')} {x['dist']} mm from {x.get('from', 'its via')}"
                          for x in nb[:4])
        nxt = []
        tracks = sorted({x["net"] for x in nb if str(x.get("what", "")).startswith("track")})
        if tracks:
            nxt.append(f"route it before {', '.join(tracks[:4])} (their tracks seal it in: rip them up near it, route "
                       "this first, re-route them)")
        if shareable and not tracks:
            nxt.append(f"share or move the {', '.join(sorted({x['net'] for x in shareable}))} fan-out via"
                       f"{'s' if len(shareable) > 1 else ''} next to it (`rea-hw fanout --share`)")
        nxt.append("move the part with its fan-out, or plan the group on a layer its ball reaches")
        return {"nets": [hispeed.bare(n) for n in nets], "cause": "static",
                "detail": f"fails even without this run's other routes: walled in by {walls or 'pads'}",
                "neighbours": nb, "blockers": [], "next": "; or ".join(nxt),
                "reason": f.get("why", "")}
    if blockers:
        bl = sorted(map(hispeed.bare, blockers))
        return {"nets": [hispeed.bare(n) for n in nets], "cause": f"fenced by {', '.join(bl[:6])}"
                + (f" (+{len(bl) - 6})" if len(bl) > 6 else ""),
                "detail": f"routes alone; this run's {', '.join(f'{v} {k}' for k, v in kinds.items())} hits are in the way",
                "neighbours": [], "blockers": bl,
                "next": f"route {name} before {bl[0]} (`rea-hw hs-route --nets {hispeed.bare(nets[0])},{bl[0]}`), "
                        f"or move {bl[0]} to another planned layer", "reason": f.get("why", "")}
    return {"nets": [hispeed.bare(n) for n in nets], "cause": f.get("why", "unknown"),
            "detail": "routes alone and hits nothing routed in this run: a budget limit (via budget or detour cap)",
            "neighbours": [], "blockers": [], "next": "check the via budget / detour cap in the reason, or re-plan "
            "its layer", "reason": f.get("why", "")}


def _rescue_with_escapes(pcb, bd, router, groups, plan, jobs, by, escape_of, results, report, uids, t0, max_seconds,
                         log) -> None:
    """v181: a net still failing gets exact BGA escapes (``escape_route``: on its ball row or column, checked with exact
    geometry, where the grid router cannot see a 5 um slot), on its planned layer or, failing that, another inner
    signal layer; then it routes from the escape ends. Kept only if it connects: nothing routed before is touched."""
    from . import escape_route

    job_of = {n: (name, ns, lay) for name, ns, lay in jobs for n in ns}
    inner = [L for L in bd.copper[1:-1] if L not in rt.plane_layers(bd)] + [bd.copper[-1]]
    gained = 0
    arr_refs = {a.ref for a in rt.arrays(bd)}
    # v182: first the plain way: the whole net on one other signal layer (its fan-out vias its only layer changes).
    # Tau-zero's CA bus holds only the DRAM's middle rows of In3; its byte lanes' corners there are free.
    for f in list(report["failed"]):
        if max_seconds and time.time() - t0 > 2.0 * max_seconds:
            break
        name, ns, lay = job_of.get(f["nets"][0], (f["group"], f["nets"], None))
        esc_l = list(escape_of.get(name) or [])
        main = [L for L in (lay or []) if L not in esc_l]
        for L in [x for x in inner if x not in main]:
            done, _why = _route_job(router, bd, ns, [L, *esc_l], esc_l, _vb(by, name, ns))
            if not done:
                continue
            for r in done:
                _add_to_board(bd, r)
                results.append(r)
                report["routed"].append({"group": name, "net": r.net, "length": r.length, "vias": len(r.vias),
                                         "seconds": r.seconds})
            uids.update(_write(pcb, done))
            report["failed"] = [x for x in report["failed"] if x is not f]
            gained += len(ns)
            log(f"  other layer: {', '.join(map(hispeed.bare, ns))} routed on {L}")
            break
    for f in list(report["failed"]):
        if max_seconds and time.time() - t0 > 2.0 * max_seconds:
            break
        name, ns, lay = job_of.get(f["nets"][0], (f["group"], f["nets"], None))
        o = next((x for x in plan.get("order") or [] if x.get("group") == name), None)
        if o is None:
            continue
        snap = (list(bd.tracks), list(bd.vias))
        layer_sets = [list(o.get("layers") or [])] + [[L] for L in inner if L not in (o.get("layers") or [])]
        # v182: the first escape that fits is often the one that leads into the crowd; try each exit direction too
        refs = sorted({p.ref for p in bd.pads if p.net in ns and p.ref in arr_refs})
        dirs = [None] + [{r: d} for r in refs for d in ((1, 0), (-1, 0), (0, 1), (0, -1))]
        tries = [(ls, d) for ls in layer_sets for d in dirs]
        ok, seen_esc = False, set()
        for layers, direction in tries:
            if max_seconds and time.time() - t0 > 2.0 * max_seconds:
                break
            sub = {"order": [{**o, "layers": layers}]}
            g = [by[name]] if name in by else []
            escs = [e for e in escape_route.plan_escapes(bd, g, sub, direction=direction) if e.net in ns]
            key = tuple(sorted((e.net, e.layer, tuple(map(tuple, e.pts))) for e in escs))
            if not escs or key in seen_esc:
                continue
            seen_esc.add(key)
            for e in escs:
                for a, b in zip(e.pts, e.pts[1:], strict=False):
                    bd.tracks.append(rt.Track(e.net, e.layer, e.width, tuple(a), tuple(b)))
            # v182: first the whole net on the escape's layer (its fan-out vias are its only layer changes), then
            # with the planned layers too (the router may hop between them, at a via each)
            esc_l = list(escape_of.get(name) or [])
            done = None
            for use in (list(dict.fromkeys([*layers, *esc_l])), list(dict.fromkeys([*(lay or []), *layers]))):
                done, _why = _route_job(router, bd, ns, use, escape_of.get(name),
                                        _vb(by, name, ns))
                if done:
                    break
            if done:
                esc_items = escape_route.write_escapes(pcb, rt.Board(bd.path, bd.copper, [], [], [], [], None, {},
                                                                      bd.stack), escs)
                for r in done:
                    _add_to_board(bd, r)
                    results.append(r)
                    report["routed"].append({"group": name, "net": r.net, "length": r.length, "vias": len(r.vias),
                                             "seconds": r.seconds})
                w = _write(pcb, done)
                for n in ns:
                    w.setdefault(n, set()).update(esc_items)
                uids.update(w)
                report["failed"] = [x for x in report["failed"] if x is not f]
                gained += len(ns)
                log(f"  exact escapes: {', '.join(map(hispeed.bare, ns))} routed (escape on {', '.join(layers)}, "
                    f"{direction or 'toward the far end'})")
                ok = True
                break
            bd.tracks, bd.vias = list(snap[0]), list(snap[1])
        if not ok:
            bd.tracks, bd.vias = snap
    if gained:
        log(f"  exact escapes: {gained} more nets routed")
        report["escapes"] = gained


def _coupling(a: Result, b: Result, reach: float) -> float:
    """Share of ``b``'s length (outside nothing: whole route) within ``reach`` (centre to centre) of ``a`` on the same
    layer."""
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union

    tot = near = 0.0
    by = {}
    for s in a.segments:
        by.setdefault(s["layer"], []).append(LineString([s["a"], s["b"]]))
    union = {L: unary_union(v) for L, v in by.items()}
    for s in b.segments:
        L = math.dist(s["a"], s["b"])
        n = max(1, int(L / 0.25))
        for i in range(n):
            f = (i + 0.5) / n
            pt = Point(s["a"][0] + f * (s["b"][0] - s["a"][0]), s["a"][1] + f * (s["b"][1] - s["a"][1]))
            tot += L / n
            if s["layer"] in union and union[s["layer"]].distance(pt) <= reach:
                near += L / n
    return near / tot if tot else 0.0


def _route_job(router: Router, bd: rt.Board, ns: list[str], lay: list[str],
               escape: list[str] | None = None, via_budget: int | None = None,
               lane_prev: Result | None = None) -> tuple[list[Result] | None, str]:
    """Route one net, or a pair: one half with room for its partner, then the partner alongside it on the same
    layers. Both orders are tried when the first leaves the halves apart (their balls can swap sides between the two
    parts); the better-coupled result is kept."""
    lay = [L for L in (lay or []) if L in bd.copper] or [L for L in bd.copper if L not in rt.plane_layers(bd)]
    if router.st.via_link and len(ns) != 1:
        return None, "via link requires independent single-ended nets"
    job = router.job_for(ns, lay)
    job.escape = list(escape or [])
    job.via_budget = via_budget
    if len(ns) == 1:
        r1 = router.route_net(job, lane_follow=lane_prev)
        return ([r1], "") if r1.ok else (None, r1.why)
    best, why = None, ""
    reach = job.width + 2 * job.gap
    for first, second in ((ns[0], ns[1]), (ns[1], ns[0])):
        j1 = Job([first, second], job.width, job.neck, job.clearance, job.gap, job.via, lay, job.escape, via_budget)
        r1 = router.route_net(j1)
        if not r1.ok:
            why = r1.why
            continue
        # v183 (14 Dec): the partner keeps to the first half's layers when it can (tau-zero: HTX0, HTXC, USB1 came
        # back with one half on an extra layer, and HTX1/USB1 side by side for only 13-17% of their length)
        r2 = None
        own_l = [L for L in lay if L in set(r1_layers(r1))]
        if own_l and len(own_l) < len(lay):
            j2 = Job([second], job.width, job.neck, job.clearance, job.gap, job.via, own_l,
                     [L for L in job.escape if L in own_l], via_budget)
            r2 = router.route_net(j2, follow=r1)
        if r2 is None or not r2.ok:
            j2 = Job([second], job.width, job.neck, job.clearance, job.gap, job.via, lay, job.escape, via_budget)
            r2 = router.route_net(j2, follow=r1)
        if not r2.ok:
            why = f"second half next to its partner: {r2.why}"
            continue
        c = min(_coupling(r1, r2, reach), _coupling(r2, r1, reach))
        # both orders are tried (v175: pair routing is fast now): coupled first, then the fewest segments
        key = (min(c, 0.8), -(len(r1.segments) + len(r2.segments)), c)
        if best is None or key > best[0]:
            best = (key, [r1, r2])
    if best is None:
        return None, why
    return best[1], ""


def routed_nets(bd: rt.Board) -> set[str]:
    """Nets whose pads are already one connected piece (v183: connectivity; a breakout escape or a partial route is
    not a route, and hs-route continues from its dangling end)."""
    out = set()
    for n in {t.net for t in bd.tracks if t.net}:
        if len({p.ref for p in bd.pads if p.net == n}) >= 2 and len(islands(bd, n)) == 1:
            out.add(n)
    return out


def r1_layers(r: Result) -> list[str]:
    return sorted({s["layer"] for s in r.segments})


def _add_to_board(bd: rt.Board, r: Result) -> None:
    for s in r.segments:
        bd.tracks.append(rt.Track(r.net, s["layer"], s["w"], tuple(s["a"]), tuple(s["b"])))
    for v in r.vias:
        bd.vias.append(rt.Via(r.net, v["x"], v["y"], v["size"], v["drill"], tuple(v.get("layers") or ("F.Cu", "B.Cu"))))


def _bus_order(bd: rt.Board, members: list[str]) -> list[str]:
    """Members sorted across the direction of travel (start part to end part), outermost first."""
    pos: dict[str, list[tuple[float, float]]] = {}
    for p in bd.pads:
        if p.net in members:
            pos.setdefault(p.net, []).append((p.x, p.y))
    if len(pos) < 2:
        return members
    starts = [v[0] for v in pos.values()]
    ends = [v[-1] for v in pos.values()]
    sx_, sy_ = np.mean([p[0] for p in starts]), np.mean([p[1] for p in starts])
    ex, ey = np.mean([p[0] for p in ends]), np.mean([p[1] for p in ends])
    d = np.array([ex - sx_, ey - sy_])
    if np.linalg.norm(d) < 1e-6:
        return members
    nrm = np.array([-d[1], d[0]]) / np.linalg.norm(d)
    key = {n: float(np.dot(np.array(pos[n][0]) - [sx_, sy_], nrm)) for n in pos}
    return sorted(members, key=lambda n: key.get(n, 0.0))
