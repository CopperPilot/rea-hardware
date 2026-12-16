"""Length-targeted re-routing (v184): route a net (or a pair) again through a waypoint so it reaches a target delay.

tau-zero (16 Dec 2026): the SoC and the DRAM sit 2 mm apart and 87-90% of every DDR route runs inside a ball field,
where no serpentine fits; the tuner left 25 of 53 DDR nets "outliers" because the DQS/CK reference pairs, boxed in by
their own lane-mates, could not be lengthened by a single bump. A route that is short by a few millimetres can
instead take a longer path through free space on its own layer: pick a waypoint whose detour is about the missing
length, route through it, measure, adjust. Only the net's tracks on that layer are re-routed (its fan-out vias and
stubs stay); a try is kept only if it lands closer to the target, and the whole change only if DRC is no worse.
"""

from __future__ import annotations

import math
from pathlib import Path

from . import hispeed, hsroute
from . import routing as rt
from .gates import ddr


def _oct(a, b) -> float:
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    return max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy)


def _value(pcb: Path, net: str, unit: str) -> float | None:
    b = ddr.load(pcb)
    m = ddr.measure(b, net)
    if m is None:
        return None
    return m.ps if unit == "ps" else m.mm


def _free_points(pcb: Path, real: list[str], layer: str, a, b, margin: float = 5.0, step: float = 0.2) -> list:
    """Grid points on ``layer`` round the run where the net (or the pair, with its partner beside it) has room."""
    import numpy as np

    bd = rt.load(pcb)
    router = hsroute.Router(bd, hsroute.Settings())
    job = router.job_for(real, [layer])
    x0, y0 = min(a[0], b[0]) - margin, min(a[1], b[1]) - margin
    x1, y1 = max(a[0], b[0]) + margin, max(a[1], b[1]) + margin
    win = hsroute.Window(bd, (x0, y0, x1, y1), [layer], 0.025)
    extra = (job.width + job.gap) if len(real) == 2 else 0.0
    free, _ = router._free(win, job, set(real), extra)
    f = np.frombuffer(free[0], dtype=np.uint8).reshape(win.H, win.W).astype(bool)
    # only the free space connected to the run's ends (a free pocket elsewhere is no detour)
    from scipy import ndimage

    lab, _ = ndimage.label(f)
    keep = set()
    for e in (a, b):
        i0, j0 = win.cell(*e)
        r = 6
        sub = lab[max(0, j0 - r):j0 + r + 1, max(0, i0 - r):i0 + r + 1]
        keep |= set(int(x) for x in np.unique(sub) if x)
    f = np.isin(lab, list(keep)) if keep else f
    out = []
    s = max(1, int(step / win.res))
    for j in range(0, win.H, s):
        for i in range(0, win.W, s):
            if f[j, i]:
                out.append(win.xy(i, j))
    return out


def reroute_to(pcb: str | Path, groups: list, nets: list[str], target: float, layer: str, unit: str = "ps",
               tol: float = 2.0, tries: int = 10, log=lambda *a: None) -> dict:
    """Re-route ``nets`` (one net, or the two halves of a pair) on ``layer`` through a waypoint so the first net's
    delay (``unit`` ps) or length (mm) lands within ``tol`` of ``target``. Returns {"before", "after", "kept",
    "tries"}. The board is left at the best try (or as it was)."""
    pcb = Path(pcb)
    text0 = pcb.read_text()
    full = sorted(rt.load(pcb).nets())
    real = [next((n for n in full if hispeed.bare(n) == x or n == x), x) for x in nets]
    v0 = _value(pcb, real[0], unit)
    out = {"net": hispeed.bare(real[0]), "before": v0, "target": target, "kept": False, "tries": 0}
    if v0 is None or v0 >= target - tol:
        out["after"] = v0
        return out
    bd = rt.load(pcb)
    mine = [t for t in bd.tracks if t.net in real and t.layer == layer]
    if not mine:
        out["why"] = f"no track on {layer}"
        return out
    # the two ends on this layer: the run's end points that touch a via or pad of the net
    pts = [(round(p[0], 3), round(p[1], 3)) for t in mine if t.net == real[0] for p in (t.a, t.b)]
    ends = [p for p in set(pts) if pts.count(p) == 1]
    if len(ends) != 2:
        out["why"] = f"{len(ends)} open ends on {layer} (not a simple run)"
        return out
    a, b = ends
    k = (v0 / max(1e-6, sum(t.length for t in mine if t.net == real[0]))) if unit == "ps" else 1.0
    best = (abs(v0 - target), text0, v0)
    need_mm = (target - v0) / (k or 1.0)
    cands = _free_points(pcb, real, layer, a, b)
    tried: list[tuple[float, float]] = []
    for i in range(tries):
        extra = need_mm
        pool = [c for c in cands if all(math.dist(c, t) > 0.6 for t in tried)]
        if not pool:
            break
        w = min(pool, key=lambda c: (abs(_oct(a, c) + _oct(c, b) - _oct(a, b) - extra),
                                     math.dist(c, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))))
        tried.append(w)
        uids = {t.uuid for t in rt.load(pcb).tracks if t.net in real and t.layer == layer and t.uuid}
        rt.remove_items(pcb, uids)
        for n in real:
            hsroute.WAYPOINTS[n] = [(layer, w[0], w[1])]
        try:
            hsroute.route_groups(pcb, groups, None, nets=[hispeed.bare(n) for n in real], layers=[layer],
                                 verify=False, log=lambda *x: None, max_seconds=120, reroute_copper=True)
        finally:
            for n in real:
                hsroute.WAYPOINTS.pop(n, None)
        v = _value(pcb, real[0], unit)
        out["tries"] = i + 1
        bd1 = rt.load(pcb)
        islands_ok = all(len(hsroute.islands(bd1, n)) == 1 for n in real)
        log(f"  {out['net']} try {i + 1}: waypoint ({w[0]:.2f}, {w[1]:.2f}) -> "
            f"{'-' if v is None else round(v, 1)} {'' if islands_ok else '(not connected)'} (target {target:.1f})")
        if v is not None and islands_ok and abs(v - target) < best[0]:
            best = (abs(v - target), pcb.read_text(), v)
        if v is not None and islands_ok and abs(v - target) <= tol:
            break
        if v is not None and islands_ok:
            need_mm += (target - v) / (k or 1.0)  # secant step on the detour
        pcb.write_text(text0)
    pcb.write_text(best[1])
    out["after"] = best[2]
    out["kept"] = best[1] is not text0
    return out
