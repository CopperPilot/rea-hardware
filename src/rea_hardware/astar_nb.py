"""Compiled twin of ``hsroute.astar_cells`` (v183, 14 Dec 2026), used when numba is installed.

PathFinder (``hsroute.negotiate_open``) needs 20-30 rounds over 40-100 nets; the pure-Python A* gave six rounds in
35 minutes on tau-zero. Same search, same costs (bends, vias, layer costs, soft-copper cost table, ball-field mask,
diagonal block), same tie-breaking order, so results match the Python version.
"""

from __future__ import annotations

import math

import numpy as np

try:
    import numba as _nb

    AVAILABLE = True
except Exception:  # noqa: BLE001 - numba is optional (the `vehicle` extra)
    _nb = None
    AVAILABLE = False

SQ2 = math.sqrt(2.0)

if AVAILABLE:
    import heapq

    @_nb.njit(cache=True)
    def _search(free, via_free, has_via, sl, sx, sy, goal, gx0, gy0, layer_cost, cf, has_cf, table, fmask, has_fm,
                field_k, dblock, has_db, b45, b90, bvia, hk, max_exp, bvia_soft, btop, bbot, bcore):
        L, H, W = free.shape
        HW = H * W
        N = L * HW
        g = np.full(N, 1e18)
        came = np.full(N, -2, dtype=np.int64)
        dirof = np.full(N, -1, dtype=np.int8)
        closed = np.zeros(N, dtype=np.bool_)
        DX = np.array([1, 1, 0, -1, -1, -1, 0, 1])
        DY = np.array([0, 1, 1, 1, 0, -1, -1, -1])
        k2 = SQ2 - 1.0
        heap = [(0.0, 0.0, np.int64(0))]
        heap.pop()
        for k in range(sl.shape[0]):
            x, y, ly = sx[k], sy[k], sl[k]
            if x < 0 or x >= W or y < 0 or y >= H:
                continue
            c0 = (ly * H + y) * W + x
            if g[c0] == 0.0:
                continue
            g[c0] = 0.0
            came[c0] = -1
            dx = abs(x - gx0)
            dy = abs(y - gy0)
            hh = (dx + k2 * dy if dx > dy else dy + k2 * dx) * hk
            heapq.heappush(heap, (hh, 0.0, np.int64(c0)))
        n = 0
        found = -1
        order = np.empty(5, dtype=np.int64)
        while len(heap) > 0:
            f, gc, cell = heapq.heappop(heap)
            if closed[cell]:
                continue
            closed[cell] = True
            n += 1
            if n > max_exp:
                break
            if goal[cell]:
                found = cell
                break
            ly = cell // HW
            rem = cell - ly * HW
            y = rem // W
            x = rem - y * W
            d = dirof[cell]
            lc = layer_cost[ly]
            if d < 0:
                cnt = 8
            else:
                order[0] = d
                order[1] = (d + 1) % 8
                order[2] = (d + 7) % 8
                order[3] = (d + 2) % 8
                order[4] = (d + 6) % 8
                cnt = 5
            for q in range(cnt):
                nd = q if d < 0 else order[q]
                dx = DX[nd]
                dy = DY[nd]
                nx = x + dx
                ny = y + dy
                if nx < 0 or nx >= W or ny < 0 or ny >= H:
                    continue
                if not free[ly, ny, nx]:
                    continue
                diag = dx != 0 and dy != 0
                if diag and not (free[ly, y, nx] or free[ly, ny, x]):
                    continue
                ri = ny * W + nx
                if diag and has_db and (dblock[ri] or dblock[y * W + x]):
                    continue
                ni = ly * HW + ri
                if closed[ni]:
                    continue
                c = (SQ2 if diag else 1.0) * lc
                if has_cf:
                    v = cf[ly, ny, nx]
                    if v:
                        c *= table[v]
                if has_fm and fmask[ri]:
                    c *= field_k
                if d >= 0:
                    turn = (nd - d) % 8
                    if turn == 1 or turn == 7:
                        c += b45
                    elif turn == 2 or turn == 6:
                        c += b90
                ng = gc + c
                if ng < g[ni]:
                    g[ni] = ng
                    came[ni] = cell
                    dirof[ni] = nd
                    ddx = abs(nx - gx0)
                    ddy = abs(ny - gy0)
                    hh = (ddx + k2 * ddy if ddx > ddy else ddy + k2 * ddx) * hk
                    heapq.heappush(heap, (ng + hh, ng, np.int64(ni)))
            if has_via and L > 1 and via_free[rem]:
                vv = via_free[rem]
                for nl in range(L):
                    if nl == ly or not free[nl, y, x]:
                        continue
                    # hard: through (1) or a blind/core span (4/8/16) holding both layers; soft (negotiation, over
                    # movable copper): 2 through, 32/64/128 the same spans
                    tp = btop[ly] and btop[nl]
                    bt = bbot[ly] and bbot[nl]
                    co = bcore[ly] and bcore[nl]
                    if (vv & 1) or ((vv & 4) and tp) or ((vv & 8) and bt) or ((vv & 16) and co):
                        vc = bvia
                    elif (vv & 2) or ((vv & 32) and tp) or ((vv & 64) and bt) or ((vv & 128) and co):
                        vc = bvia_soft
                    else:
                        continue
                    ni = nl * HW + rem
                    if closed[ni]:
                        continue
                    ng = gc + vc
                    if ng < g[ni]:
                        g[ni] = ng
                        came[ni] = cell
                        dirof[ni] = d
                        ddx = abs(x - gx0)
                        ddy = abs(y - gy0)
                        hh = (ddx + k2 * ddy if ddx > ddy else ddy + k2 * ddx) * hk
                        heapq.heappush(heap, (ng + hh, ng, np.int64(ni)))
        if found < 0:
            return np.empty((0, 3), dtype=np.int64), n
        m = 0
        c = found
        while c != -1:
            m += 1
            c = came[c]
        out = np.empty((m, 3), dtype=np.int64)
        c = found
        i = m - 1
        while c != -1:
            ly = c // HW
            rem = c - ly * HW
            out[i, 0] = ly
            out[i, 1] = rem % W
            out[i, 2] = rem // W
            i -= 1
            c = came[c]
        return out, n


def astar_cells(win, free, starts, goals, goal_pts, st, via_free, layer_cost, cost_field=None, discount=1.0,
                field_mask=None, field_k=1.0, diag_block=None, cost_table=None, via_soft_k=1.0, blind_top=None,
                blind_bot=None, blind_core=None):
    """Drop-in for ``hsroute.astar_cells`` (same arguments, same result)."""
    W, H = win.W, win.H
    L = len(free)
    res = win.res
    fr = np.stack([np.frombuffer(bytes(f), dtype=np.uint8).reshape(H, W) for f in free])
    hmin = min(min(layer_cost), discount if cost_field else 1.0)
    gx0 = sum(p[0] for p in goal_pts) / len(goal_pts)
    gy0 = sum(p[1] for p in goal_pts) / len(goal_pts)
    goal = np.zeros(L * H * W, dtype=np.bool_)
    goal[np.fromiter(goals, dtype=np.int64, count=len(goals))] = True
    st_ = np.array(starts, dtype=np.int64).reshape(-1, 3)
    has_via = via_free is not None
    vf = np.frombuffer(via_free, dtype=np.uint8) if has_via else np.zeros(1, dtype=np.uint8)
    has_cf = bool(cost_field)
    cf = (np.stack([np.frombuffer(bytes(c), dtype=np.uint8).reshape(H, W) for c in cost_field]) if has_cf
          else np.zeros((1, 1, 1), dtype=np.uint8))
    table = np.array(cost_table if cost_table is not None else [1.0] + [discount] * 255, dtype=np.float64)
    has_fm = field_mask is not None
    fm = np.frombuffer(field_mask, dtype=np.uint8) if has_fm else np.zeros(1, dtype=np.uint8)
    has_db = diag_block is not None
    db = np.frombuffer(diag_block, dtype=np.uint8) if has_db else np.zeros(1, dtype=np.uint8)
    path, n = _search(fr, vf, has_via, st_[:, 0].copy(), st_[:, 1].copy(), st_[:, 2].copy(), goal, gx0, gy0,
                      np.array(layer_cost, dtype=np.float64), cf, has_cf, table, fm, has_fm, float(field_k), db,
                      has_db, st.bend45 / res, st.bend90 / res, st.via_cost / res, hmin * st.greed,
                      int(st.max_expansions), st.via_cost / res * via_soft_k,
                      np.array(blind_top if blind_top else [False] * L, dtype=np.bool_),
                      np.array(blind_bot if blind_bot else [False] * L, dtype=np.bool_),
                      np.array(blind_core if blind_core else [False] * L, dtype=np.bool_))
    if path.shape[0] == 0:
        return None, int(n)
    return [(int(a), int(b), int(c)) for a, b, c in path], int(n)
