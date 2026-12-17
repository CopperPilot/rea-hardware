"""What an agent needs to close the last open nets: why each one is open, and a quick way to join it (v183, 14 Dec).

Aditya (14 Dec): the router does not have to solve every board alone; it has to give the agent operating it the right
feedback at the right time and take the agent's constraints, so the agent can iterate quickly. On tau-zero the
bulk router step takes ~50 min and leaves ~20 nets; the agent's old feedback was one line per net ("walled in by other
copper") and its only lever a full re-run.

``why_open``: for each open net, in about a second each, one of
  * routes now                  - nothing is in the way; ``join`` it;
  * needs room                  - it routes if the named movable nets make way (the cheapest path's crossings, from a
                                  search where their copper costs SOFT_K x); ``join --may-move`` them;
  * blocked by fixed copper     - only through high-speed, power or GND copper, or a ball's fan-out: named, with the
                                  levers that move them (another layer, re-plan the group, move a part);
  * walled in by pads           - no path even through copper: a part has to move.

``join``: join named nets, letting only the nets the agent names (or every movable net with ``auto``) make way
(``hsroute.negotiate_open``: negotiated rip-up and re-route, kept only if fewer joins are open, DRC-checked).
"""

from __future__ import annotations

import math
import re
import time
from collections import Counter
from pathlib import Path

from . import hispeed, hsroute
from . import routing as rt

POWER = re.compile(r"(^|/)(\+|VDD|VCC|VBUS|VSYS|VIN)|_5V|_3V3|_1V8", re.I)
GND = re.compile(r"(^|/)(A|D|P)?GND", re.I)


class Rules:
    """Which copper may move: signal nets that are not high-speed, power or GND, minus each ball's own dog-bone stub
    and via and anything in ``keep`` (geometry keys)."""

    def __init__(self, bd: rt.Board, groups: list, keep: set | None = None):
        self.groups = groups
        self.group_of: dict[str, str] = {}
        for g in groups:
            for n in hispeed.match(sorted(bd.nets()), g.nets):
                self.group_of[n] = g.name
        self.keep = keep or set()
        self.balls: dict[str, list] = {}
        for a in rt.arrays(bd):
            for p in a.pads:
                if p.net:
                    self.balls.setdefault(p.net, []).append((p.x, p.y))

    def kind(self, net: str) -> str:
        if not net:
            return "no net"
        if net in self.group_of:
            return f"high-speed ({self.group_of[net]})"
        if GND.search(net):
            return "GND"
        if POWER.search(net):
            return "power"
        return "signal"

    def movable(self, net: str) -> bool:
        return self.kind(net) == "signal"

    power_ok: set = set()

    def fixed(self, o) -> bool:
        from .route import copper_key

        if not hasattr(o, "a") and self.kind(o.net) == "power":
            return True  # a power net's vias (plane taps) stay; only its tracks re-route

        if self.keep and copper_key(o) in self.keep:
            return True
        own = self.balls.get(o.net, [])
        if hasattr(o, "a"):
            return o.length < 0.8 and any(min(math.dist(o.a, b), math.dist(o.b, b)) < 0.01 for b in own)
        return any(math.dist((o.x, o.y), b) < 0.8 for b in own)


def _open_nets(bd: rt.Board, zones, only: set[str] | None = None) -> list[str]:
    cnt: dict[str, int] = {}
    for p in bd.pads:
        if p.net:
            cnt[p.net] = cnt.get(p.net, 0) + 1
    return sorted(n for n, c in cnt.items() if c >= 2 and (only is None or n in only)
                  and len(hsroute.islands(bd, n, zones)) > 1)


def _match(bd: rt.Board, pats: list[str] | None) -> set[str] | None:
    if not pats:
        return None
    return set(hispeed.match(sorted(bd.nets()), pats))


def why_open(pcb: str | Path, groups: list, nets: list[str] | None = None, layers: list[str] | None = None,
             max_seconds: float = 600, keep: set | None = None) -> list[dict]:
    """One finding per open net (see the module docstring). ``nets``: globs (default: every open net with 2+ pads)."""
    pcb = Path(pcb)
    t0 = time.time()
    bd = rt.load(pcb)
    zones = rt.filled_zones(pcb)
    rules = Rules(bd, groups, keep)
    sig = layers or [L for L in bd.copper if L not in rt.plane_layers(bd)]
    router = hsroute.Router(bd, hsroute.Settings())
    router.zones = zones
    todo = _open_nets(bd, zones, _match(bd, nets))
    router.complete_nets = set(todo)
    out = []
    for n in todo:
        if time.time() - t0 > max_seconds:
            out.append({"net": hispeed.bare(n), "status": "not checked", "why": "time budget used"})
            continue
        terms = hsroute.island_terminals(bd, n, sig, zones)
        f = {"net": hispeed.bare(n), "kind": rules.kind(n), "pieces": len(terms),
             "where": [{"part": t.ref.split("#")[0], "x": round(t.centre[0], 2), "y": round(t.centre[1], 2)}
                       for t in terms][:6]}
        job = router.job_for([n], sig)
        r = router.route_net(job)
        if r.ok and not r.why:
            f.update(status="routes now", next=f"rea-hw join <pcb> --nets '{hispeed.bare(n)}'")
            out.append(f)
            continue
        # movable copper soft: the nets that would have to make way
        fixed_ids = {id(o) for o in bd.tracks + bd.vias if not rules.movable(o.net) or rules.fixed(o)}
        router.soft_ids = {id(o) for o in bd.tracks + bd.vias if o.net != n and id(o) not in fixed_ids}
        router.soft_table = None
        try:
            r1 = router.route_net(job)
        finally:
            router.soft_ids = set()
        if r1.ok and not r1.why:
            movers = sorted(hsroute._crossed(bd, r1, {o.net for o in bd.tracks + bd.vias} - {n}, router.min_clr,
                                             fixed_ids, scale=1.0))
            if not movers:  # it gets through with nothing really in the way: a plain join may do it
                f.update(status="routes now (tight)",
                         next=f"rea-hw join <pcb> --nets '{hispeed.bare(n)}'")
                out.append(f)
                continue
            ch = _chain(bd, router, rules, n, movers, sig)
            dead = [k for k, v in ch["then"].items() if not v]
            allm = movers + [m for ms in ch["then"].values() for m in ms if m not in movers]
            f.update(status="needs room" if ch["fits"] else "needs room (chain)",
                     may_move=[hispeed.bare(m) for m in movers], movers_fit=ch["fits"],
                     then={hispeed.bare(k): [hispeed.bare(m) for m in v] for k, v in ch["then"].items()})
            # v183 (15 Dec): on tau-zero every chain that did not fit with signal movers alone closed once the power
            # rails' tracks near the net could move too (their plane taps stay): 21 -> 17 open in two rounds
            pw = [] if ch["fits"] else _power_near(bd, rules, terms)
            if dead and not pw:
                f["next"] = (f"{', '.join(hispeed.bare(k) for k in dead)} would have nowhere to go once moved: free "
                             f"them first (another layer, a passive moved) or route {hispeed.bare(n)} on other layers "
                             f"(--layers)")
            else:
                f["next"] = (f"rea-hw join <pcb> --nets '{hispeed.bare(n)}' --may-move "
                             f"'{','.join([hispeed.bare(m) for m in allm] + pw)}'")
            out.append(f)
            continue
        # everything but pads soft: what fixed copper is in the way
        router.soft_ids = {id(o) for o in bd.tracks + bd.vias if o.net != n}
        try:
            r2 = router.route_net(job)
        finally:
            router.soft_ids = set()
        if r2.ok and not r2.why:
            hit = hsroute._crossed(bd, r2, {o.net for o in bd.tracks + bd.vias} - {n}, router.min_clr, set())
            fixed_hits = sorted(m for m in hit if not rules.movable(m))
            movers = sorted(m for m in hit if rules.movable(m))
            f.update(status="blocked by fixed copper",
                     blockers=[{"net": hispeed.bare(m), "kind": rules.kind(m)} for m in fixed_hits],
                     may_move=[hispeed.bare(m) for m in movers],
                     next=_fixed_advice(fixed_hits, rules, n))
            out.append(f)
            continue
        nxt = ("move a part next to the stuck piece (`rea-hw place-fix`, or by hand for an IC), or change the "
               "net's layers (--layers) if its pad has a via")
        pw = _power_near(bd, rules, terms)
        if pw:
            nxt += f"; or `rea-hw join <pcb> --nets '{hispeed.bare(n)}' --may-move 'auto,{','.join(pw)}'`"
        f.update(status="walled in by pads", why=(r2.why or r1.why or r.why)[:200], next=nxt)
        out.append(f)
    return out


POWER_REACH = 3.0  # mm round a net's pieces: power tracks there may make way


def _power_near(bd: rt.Board, rules: Rules, terms) -> list[str]:
    """Power rails (not ground) with tracks within POWER_REACH of the box round ``terms``."""
    xs = [t.centre[0] for t in terms]
    ys = [t.centre[1] for t in terms]
    if not xs:
        return []
    x0, x1, y0, y1 = min(xs) - POWER_REACH, max(xs) + POWER_REACH, min(ys) - POWER_REACH, max(ys) + POWER_REACH
    out = set()
    for t in bd.tracks:
        if rules.kind(t.net) == "power" and any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in (t.a, t.b)):
            out.add(hispeed.bare(t.net))
    return sorted(out)


def _chain(bd: rt.Board, router, rules: Rules, n: str, movers: list[str], sig: list[str]) -> dict:
    """Simulate the move: rip the movers, route ``n``, route the movers again. Each mover that no longer fits gets a
    soft route of its own, naming the nets it would need moved in turn. Returns {"fits", "then": {mover: [nets]}};
    the board is left as it was."""
    snap = (list(bd.tracks), list(bd.vias))
    try:
        ms = set(movers)
        bd.tracks = [t for t in bd.tracks if not (t.net in ms and not rules.fixed(t))]
        bd.vias = [v for v in bd.vias if not (v.net in ms and not rules.fixed(v))]
        r = router.route_net(router.job_for([n], sig))
        if not (r.ok and r.segments):
            return {"fits": False, "then": {}}
        hsroute._add_to_board(bd, r)
        failed = []
        for m in movers:
            rm = router.route_net(router.job_for([m], sig))
            if rm.ok and rm.segments:
                hsroute._add_to_board(bd, rm)
            if not rm.ok or rm.why:
                failed.append(m)
        then: dict[str, list[str]] = {}
        busy = {n} | ms
        for m in failed:
            fixed_ids = {id(o) for o in bd.tracks + bd.vias
                         if not rules.movable(o.net) or rules.fixed(o) or o.net in busy}
            router.soft_ids = {id(o) for o in bd.tracks + bd.vias if o.net != m and id(o) not in fixed_ids}
            try:
                rs = router.route_net(router.job_for([m], sig))
            finally:
                router.soft_ids = set()
            then[m] = (sorted(hsroute._crossed(bd, rs, {o.net for o in bd.tracks + bd.vias} - {m}, router.min_clr,
                                              fixed_ids)) if rs.ok and rs.segments else [])
        return {"fits": not failed, "then": then}
    finally:
        bd.tracks, bd.vias = snap


def _fixed_advice(fixed_hits: list[str], rules: Rules, net: str) -> str:
    kinds = {rules.kind(m) for m in fixed_hits}
    tips = []
    if any(k.startswith("high-speed") for k in kinds):
        grp = sorted({rules.group_of[m] for m in fixed_hits if m in rules.group_of})
        tips.append(f"re-route the high-speed group(s) {', '.join(grp)} on another planned layer, or route "
                    f"{hispeed.bare(net)} before them (`rea-hw unroute --nets` them, join this, `rea-hw hs-route`)")
    pw = [hispeed.bare(m) for m in fixed_hits if rules.kind(m) == "power"]
    if pw:
        tips.append(f"power tracks are in the way: let them re-route (their plane taps stay): `rea-hw join <pcb> "
                    f"--nets '{hispeed.bare(net)}' --may-move '{','.join(pw)}'`, or give the rail a plane area there")
    if "GND" in kinds:
        tips.append("GND copper is in the way: a GND track or stitching via; move it by hand if it is not a plane tap")
    tips.append("or try other layers: `rea-hw join <pcb> --nets ... --layers ...`")
    return "; ".join(tips)


def join(pcb: str | Path, groups: list, nets: list[str], may_move: list[str] | str | None = None,
         layers: list[str] | None = None, max_seconds: float = 600, keep: set | None = None,
         log=print, keep_nets: list[str] | None = None) -> dict:
    """Join the open nets matching ``nets``. ``may_move``: globs of nets allowed to make way, "auto" for every movable
    signal net, None for none (a plain route). Kept only if fewer joins are open; DRC-checked."""
    pcb = Path(pcb)
    bd = rt.load(pcb)
    rules = Rules(bd, groups, keep)
    targets = _match(bd, nets) or set()
    if isinstance(may_move, list) and "auto" in may_move:  # every signal net, plus the power rails named after it
        extra = [m for m in may_move if m != "auto"]
        may_move = "auto"
        named = (_match(bd, extra) or set()) - targets if extra else set()
    else:
        named = None
    if may_move == "auto":
        allowed = None
        named = named or set()
    else:
        allowed = (_match(bd, may_move if isinstance(may_move, list) else [may_move]) if may_move else set())
        allowed = (allowed or set()) | targets
        named = allowed - targets

    stay = (_match(bd, keep_nets) or set()) - targets if keep_nets else set()

    def movable(n: str) -> bool:
        # a power net moves only when the agent names it (its tracks re-route, its plane taps stay); high-speed and
        # GND never do
        if n in targets:
            return True
        if n in stay:  # v183 (15 Dec): the agent's "these stay" (tau-zero: PMU_IRQ_N closed but left DDR_ODT0 open)
            return False
        if n in named and rules.kind(n) == "power":
            return True
        return rules.movable(n) and (allowed is None or n in allowed)

    rules.power_ok = {n for n in named if rules.kind(n) == "power"}

    if may_move and may_move != "auto":
        movers = sorted(n for n in (allowed or set()) - targets if movable(n))
        if len(movers) <= MAX_ORDERED:
            return _join_ordered(pcb, bd, rules, sorted(targets), movers, layers, max_seconds, log)
    iters = 1 if not may_move else hsroute.PF_ITERS
    old = hsroute.PF_ITERS
    hsroute.PF_ITERS = iters
    try:
        return hsroute.negotiate_open(pcb, movable, rules.fixed, max_seconds=max_seconds, log=log, targets=targets,
                                      layers=layers)
    finally:
        hsroute.PF_ITERS = old


MAX_ORDERED = 4  # movers up to which ``join`` tries every order instead of negotiating


def _join_ordered(pcb: Path, bd: rt.Board, rules: Rules, targets: list[str], movers: list[str], layers, max_seconds,
                  log) -> dict:
    """Rip up the targets and the movers (their movable copper), route them again in every order (targets first),
    keep the order that leaves the fewest open joins if that beats the board as it was; DRC-checked."""
    import itertools
    import shutil

    t0 = time.time()
    zones = rt.filled_zones(pcb)
    sig = layers or [L for L in bd.copper if L not in rt.plane_layers(bd)]
    group = targets + movers
    router = hsroute.Router(bd, hsroute.Settings())
    router.zones = zones
    router.complete_nets = set(group)

    def opened() -> int:
        return sum(len(hsroute.islands(bd, n, zones)) - 1 for n in group)

    before = opened()
    snap = (list(bd.tracks), list(bd.vias))
    rip = [o for o in bd.tracks + bd.vias if o.net in set(group) and not rules.fixed(o)]
    rip_ids = {id(o) for o in rip}
    best = (before, None, None)
    orders = [targets + list(p) for p in itertools.permutations(movers)][:24]
    tried = 0
    last_why = None
    for order in orders:
        if time.time() - t0 > max_seconds:
            break
        tried += 1
        bd.tracks = [t for t in snap[0] if id(t) not in rip_ids]
        bd.vias = [v for v in snap[1] if id(v) not in rip_ids]
        res, why = [], {}
        for n in order:
            r = router.route_net(router.job_for([n], sig))
            if r.ok and r.segments:
                hsroute._add_to_board(bd, r)
                res.append(r)
            if not r.ok or r.why:
                why[hispeed.bare(n)] = (r.why or "no route")[:160]
        k = opened()
        if last_why is None or k <= best[0]:
            last_why = why
        if k < best[0]:
            best = (k, order, res)
        if k == 0:
            break
    bd.tracks, bd.vias = snap
    out = {"open_joins_before": before, "orders_tried": tried, "kept": False, "seconds": 0}
    if best[1] is not None:
        backup = pcb.with_suffix(".pre-join")
        shutil.copy2(pcb, backup)
        rt.remove_items(pcb, {o.uuid for o in rip if getattr(o, "uuid", "")})
        uids = hsroute._write(pcb, best[2])
        bad = hsroute._drc_bad_uuids(pcb, pcb.with_suffix(".kicad_pro"))
        if any(u & bad for u in uids.values()):
            shutil.copy2(backup, pcb)
            out["why"] = "the best order broke a design rule (DRC); board left as it was"
        else:
            out.update(kept=True, open_joins_after=best[0], order=[hispeed.bare(n) for n in best[1]])
        backup.unlink(missing_ok=True)
    else:
        out["why"] = ("every order left at least as many joins open as before (moving the nets in the way leaves "
                      "them, or the target, without a route)")
    if last_why:
        out["still_open"] = last_why
    out["seconds"] = round(time.time() - t0)
    log(f"  join: open joins {before} -> {out.get('open_joins_after', before)} "
        f"({'kept' if out['kept'] else 'not kept'}; {tried} orders, {out['seconds']} s)")
    for k, v in (out.get("still_open") or {}).items():
        log(f"    still open in the best order: {k}: {v}")
    if out.get("why"):
        log(f"    {out['why']}")
    return out


def summary(findings: list[dict]) -> str:
    by: dict[str, int] = {}
    for f in findings:
        by[f["status"]] = by.get(f["status"], 0) + 1
    lines = [f"{len(findings)} open nets: " + ", ".join(f"{v} {k}" for k, v in sorted(by.items(), key=lambda x: -x[1]))]
    for f in findings:
        where = "; ".join(f"{w['part']} ({w['x']}, {w['y']})" for w in f.get("where", []))
        lines.append(f"- {f['net']} [{f.get('kind', '')}, {f.get('pieces', '?')} pieces: {where}]: {f['status']}")
        if f.get("may_move"):
            fit = f.get("movers_fit")
            lines.append(f"    in the way (movable): {', '.join(f['may_move'])}" +
                         ("" if fit is None else (" - they fit elsewhere" if fit else " - not all of them fit elsewhere")))
        for k, v in (f.get("then") or {}).items():
            lines.append(f"    then {k} needs room: " + (", ".join(v) if v else "no way found (fixed copper or pads)"))
        if f.get("blockers"):
            lines.append("    in the way (fixed): " + ", ".join(f"{b['net']} ({b['kind']})" for b in f["blockers"]))
        if f.get("why"):
            lines.append(f"    why: {f['why']}")
        if f.get("next"):
            lines.append(f"    next: {f['next']}")
    return "\n".join(lines)


BRIDGE_MAX = 0.6  # mm: pieces of one net closer than this on one layer are joined by a straight segment


def _piece_geoms(bd: rt.Board, g: dict, layers: list[str]) -> dict:
    """Per layer, the piece's copper as track centrelines, via centres and pad shapes (union)."""
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union

    by: dict[str, list] = {}
    for t in g["tracks"]:
        by.setdefault(t.layer, []).append(LineString([t.a, t.b]) if t.length > 0 else Point(t.a))
    for v in g["vias"]:
        for L in layers:
            if L in bd.span(v):
                by.setdefault(L, []).append(Point(v.x, v.y))
    for p in g["pads"]:
        for L in layers:
            if p.on(L) or p.kind == "thru_hole":
                by.setdefault(L, []).append(p.geom())
    return {L: unary_union(v) for L, v in by.items() if L in layers}


def _piece_points(bd: rt.Board, g: dict, layers: list[str]) -> list[tuple[str, float, float]]:
    pts = []
    for t in g["tracks"]:
        pts += [(t.layer, t.a[0], t.a[1]), (t.layer, t.b[0], t.b[1])]
    for v in g["vias"]:
        pts += [(L, v.x, v.y) for L in layers if L in bd.span(v)]
    for p in g["pads"]:
        pts += [(L, p.x, p.y) for L in layers if p.on(L) or p.kind == "thru_hole"]
    return pts


def bridge(pcb: str | Path, nets: list[str] | None = None, max_gap: float = BRIDGE_MAX, dry_run: bool = False) -> dict:
    """v183 (14 Dec): join the pieces of an open net that lie within ``max_gap`` of each other on one layer with a
    straight segment, where it clears every other net (exact geometry), then DRC. The agent's first tau-zero run found
    WL_SDIO_CMD open over a 0.24 mm gap between two of its own B.Cu tracks: completion never closed it and why-open
    called it "needs room". Returns {"bridged": [...], "kept"}."""
    from shapely.ops import nearest_points

    pcb = Path(pcb)
    bd = rt.load(pcb)
    zones = rt.filled_zones(pcb)
    sig = [L for L in bd.copper if L not in rt.plane_layers(bd)]
    router = hsroute.Router(bd, hsroute.Settings())
    results, done = [], []
    for n in _open_nets(bd, zones, _match(bd, nets)):
        for _ in range(8):  # one bridge at a time; the pieces change after each
            isl = hsroute.islands(bd, n, zones)
            if len(isl) < 2:
                break
            geo = [_piece_geoms(bd, g, sig) for g in isl]
            best = None
            for i in range(len(isl)):
                for j in range(i + 1, len(isl)):
                    for L in sig:
                        ga, gb = geo[i].get(L), geo[j].get(L)
                        if ga is None or gb is None:
                            continue
                        d = ga.distance(gb)
                        if d <= max_gap and (best is None or d < best[0]):
                            pa, pb = nearest_points(ga, gb)
                            best = (d, L, (round(pa.x, 4), round(pa.y, 4)), (round(pb.x, 4), round(pb.y, 4)))
            if best is None:
                break
            d, L, a, b = best
            # v183 (15 Dec): an end on a pad's outline goes to the pad's centre; rounded to 0.1 um it fell just outside
            # the pad and KiCad did not count the bridge as connected (tau-zero +1V8 on B.Cu)
            from shapely.geometry import Point as _Pt

            def _inward(q):
                for g in isl:
                    for p_ in g["pads"]:
                        if (p_.on(L) or p_.kind == "thru_hole") and p_.geom().distance(_Pt(q)) < 1e-3:
                            return (round(p_.x, 4), round(p_.y, 4))
                return q

            a, b = _inward(a), _inward(b)
            ws = [t.w for g in isl for t in g["tracks"] if t.layer == L]
            w = min(ws) if ws else router.min_track
            seg = {"a": a, "b": b, "w": w, "layer": L}
            if d > 1e-6 and not router._clears([seg], w, L, {n}):
                break
            bd.tracks.append(rt.Track(n, L, w, a, b))
            results.append(hsroute.Result(n, True, "", [seg], [], d))
            done.append({"net": hispeed.bare(n), "layer": L, "gap_mm": round(d, 3), "at": [round(a[0], 3), round(a[1], 3)]})
    # dangling copper: a piece of tracks touching no pad and no via (strip leftovers; KiCad counts each one as an
    # unconnected item, and good routing has none)
    dangling = []
    for n in sorted({t.net for t in bd.tracks if t.net}):
        for g in hsroute.islands(bd, n, zones, every=True):
            if not g["pads"] and not g["vias"] and g["tracks"]:
                dangling += g["tracks"]
    out = {"bridged": done, "kept": False, "dangling_removed": len(dangling)}
    if dangling and not dry_run:
        rt.remove_items(pcb, {t.uuid for t in dangling if t.uuid})
    if results and not dry_run:
        uids = hsroute._write(pcb, results)
        bad = hsroute._drc_bad_uuids(pcb, pcb.with_suffix(".kicad_pro"))
        undo = {nn for nn, u in uids.items() if u & bad}
        if undo:
            rt.remove_items(pcb, set().union(*(uids[nn] for nn in undo)))
            out["rolled_back"] = sorted(hispeed.bare(x) for x in undo)
        out["kept"] = True
    return out


def via_spots(pcb: str | Path, net: str, x: float, y: float, radius: float = 2.0, count: int = 8,
              size: float | None = None, drill: float | None = None, layers: tuple | None = None) -> list[dict]:
    """v183 (14 Dec): where a through via of ``net`` fits near (x, y): clear of every other net's copper and holes on
    every layer (exact rules: clearance, hole clearance, hole-to-hole, board edge). The agent's first run placed vias
    by hand in the dense area and shorted inner-layer tracks each time. Nearest first; each with the free layers'
    distance to the nearest other copper. ``layers`` (v183, 15 Dec): a blind via's span, e.g. ("F.Cu", "In2.Cu"):
    only the layers it crosses must be clear."""
    import numpy as np

    pcb = Path(pcb)
    bd = rt.load(pcb)
    full = next((n for n in bd.nets() if hispeed.bare(n) == net or n == net), net)
    router = hsroute.Router(bd, hsroute.Settings())
    c = rt.net_class(bd.rules, full)
    vd = size or float(c.get("via_diameter") or bd.rules.get("min_via_diameter", 0.4))
    vh = drill or float(c.get("via_drill") or bd.rules.get("min_through_hole_diameter", 0.2))
    span = layers
    layers = list(bd.copper)
    if span:
        a, b = layers.index(span[0]), layers.index(span[1])
        layers = layers[min(a, b):max(a, b) + 1]
    win = hsroute.Window(bd, (x - radius, y - radius, x + radius, y + radius), layers, 0.025)
    job = hsroute.Job([full], router.min_track, router.min_track, router.min_clr, 0.0, (vd, vh), layers)
    if span:  # only the layers the blind via crosses must be clear (_free checks every layer)
        r = win.res * 0.71
        vf = np.ones((win.H, win.W), dtype=bool)
        for L in layers:
            vf &= hsroute.free_space(win, bd, L, {full}, max(vd / 2 + router.min_clr, vh / 2 + router.hole_clr) + r,
                                     max(vd / 2 + router.hole_clr, vh / 2 + router.hole_to_hole) + r,
                                     router.edge + vd / 2 + r)
    else:
        _free, via_free = router._free(win, job, {full})
        vf = np.frombuffer(via_free, dtype=np.uint8).reshape(win.H, win.W)
    cand = []
    step = max(1, int(0.05 / win.res))
    for j in range(0, win.H, step):
        for i in range(0, win.W, step):
            if vf[j, i]:
                px, py = win.xy(i, j)
                d = math.hypot(px - x, py - y)
                if d <= radius:
                    cand.append((d, px, py))
    cand.sort()
    out, taken = [], []
    for d, px, py in cand:
        if any(math.hypot(px - a, py - b) < vd + router.min_clr for a, b in taken):
            continue  # distinct spots, not the same one a grid cell apart
        taken.append((px, py))
        out.append({"x": round(px, 3), "y": round(py, 3), "dist_mm": round(d, 3), "size": vd, "drill": vh,
                    "layers": [layers[0], layers[-1]]})
        if len(out) >= count:
            break
    return out


def via_in_pad(pcb: str | Path, pads: list[str], size: float | None = None, drill: float | None = None,
               dry_run: bool = False, spans: tuple | None = None) -> dict:
    """v183 (14 Dec, Aditya: via-in-pad allowed, filled and capped at the fab): a via inside each pad ("REF.NUM"), if
    it clears every other net's copper and holes on the layers it crosses. For pins walled in on the surface
    (tau-zero: ED16's Ethernet pins, the PMIC's GPO/RTCLDO pins). ``spans`` (15 Dec, HDI): try these blind spans,
    shallowest first, before a through via; a through via in a 0.4 mm QFN pad or a 0.65 mm BGA ball never clears
    the inner layers. The via may sit anywhere inside the pad. Returns {"placed": [...], "refused": [...]}."""
    pcb = Path(pcb)
    bd = rt.load(pcb)
    placed, refused, items = [], [], []
    for spec in pads:
        ref, _, num = spec.partition(".")
        p = next((q for q in bd.pads if q.ref == ref and q.num == num), None)
        if p is None or not p.net:
            refused.append({"pad": spec, "why": "no such pad, or it has no net"})
            continue
        if any(v.net == p.net and math.hypot(v.x - p.x, v.y - p.y) < 0.05 for v in bd.vias):
            refused.append({"pad": spec, "why": "already has a via"})
            continue
        side = "B.Cu" if "B.Cu" in p.layers and "F.Cu" not in p.layers else "F.Cu"
        tries = [s for s in (spans or ()) if side in s]
        routed = {t.layer for t in bd.tracks}  # a span ending on a plane layer (no tracks) reaches nothing
        tries.sort(key=lambda s: (not ({s[0], s[1]} - {side}) & routed,
                                  abs(bd.copper.index(s[0]) - bd.copper.index(s[1]))))
        tries.append(None)
        geom = p.geom()
        s_ = None
        for span in tries:
            for c in via_spots(pcb, p.net, p.x, p.y, radius=0.4, count=12, size=size, drill=drill, layers=span):
                from shapely.geometry import Point
                if geom.contains(Point(c["x"], c["y"]).buffer(c["size"] / 2 * 0.5)):
                    s_ = c
                    break
            if s_:
                break
        if not s_:
            refused.append({"pad": spec, "why": "a via there would come too close to other copper or holes"})
            continue
        lay = tuple(s_["layers"])
        items.append(rt.via_sexpr(p.net, s_["x"], s_["y"], s_["size"], s_["drill"], layers=lay))
        placed.append({"pad": spec, "net": hispeed.bare(p.net), "x": s_["x"], "y": s_["y"],
                       "size": s_["size"], "drill": s_["drill"], "layers": list(lay)})
    if items and not dry_run:
        rt.insert_items(pcb, items)
    return {"placed": placed, "refused": refused}


# HDI spans a fab builds without any-layer stacking: from each outer layer down one or two layers
HDI_SPANS = (("F.Cu", "In1.Cu"), ("F.Cu", "In2.Cu"), ("In7.Cu", "B.Cu"), ("In8.Cu", "B.Cu"))
HDI3_SPANS = HDI_SPANS + (("F.Cu", "In3.Cu"), ("In6.Cu", "B.Cu"))  # three-stage HDI (phone-class)


def via_layers_used(bd: rt.Board, v, zones_by_net: dict) -> set[str]:
    """Copper layers through which via ``v`` actually connects: tracks touching it, pads under it, its net's plane
    zones."""
    from shapely.geometry import LineString, Point

    pt = Point(v.x, v.y)
    used = set()
    for t in bd.tracks:
        if t.net == v.net and LineString([t.a, t.b]).distance(pt) < max(0.01, v.size / 4):
            used.add(t.layer)
    for p in bd.pads:
        if p.net == v.net and abs(p.x - v.x) < 3 and abs(p.y - v.y) < 3 and p.geom().buffer(0.01).contains(pt):
            used |= {L for L in p.layers if L in bd.copper}
    used |= {L for L in zones_by_net.get(v.net, ()) if L in bd.copper}
    return used


def via_shorten(pcb: str | Path, region: tuple[float, float, float, float] | None = None,
                spans: tuple = HDI_SPANS, dry_run: bool = False) -> dict:
    """v183 (15 Dec): turn through vias into blind vias where they connect only layers near one surface. In
    tau-zero's PMIC/SoC corner 412 of 471 through vias did not need every layer and 78 fit an HDI span (F.Cu-In1/In2,
    In7/In8-B.Cu); each one left blocks 6-8 layers it never uses. The agent's joins then find the freed via sites and
    corridors. Picks the shortest span in ``spans`` covering the layers used; DRC-checked by the caller."""
    import re as _re

    pcb = Path(pcb)
    bd = rt.load(pcb)
    zones_by_net: dict[str, set] = {}
    for z in bd.zones:
        if not z[3]:  # not a rule area
            zones_by_net.setdefault(z[1], set()).add(z[0])
    order = {L: i for i, L in enumerate(bd.copper)}
    spans = [s for s in spans if s[0] in order and s[1] in order]
    spans.sort(key=lambda s: abs(order[s[1]] - order[s[0]]))
    change: dict[str, tuple[str, str]] = {}
    kinds: dict[str, int] = {}
    for v in bd.vias:
        if not v.uuid or len(bd.span(v)) < len(bd.copper):
            continue
        if region and not (region[0] <= v.x <= region[2] and region[1] <= v.y <= region[3]):
            continue
        used = via_layers_used(bd, v, zones_by_net)
        if len({L for L in used if L in order}) < 1:
            continue
        lo, hi = min(order[L] for L in used), max(order[L] for L in used)
        for a, b in spans:
            i, j = sorted((order[a], order[b]))
            if i <= lo and hi <= j:
                change[v.uuid] = (bd.copper[i], bd.copper[j])
                kinds[f"{bd.copper[i]}-{bd.copper[j]}"] = kinds.get(f"{bd.copper[i]}-{bd.copper[j]}", 0) + 1
                break
    out = {"shortened": len(change), "spans": kinds}
    if dry_run or not change:
        return out
    text = pcb.read_text()

    def fix(m):
        block = m.group(0)
        u = _re.search(r'\(uuid "([^"]+)"\)', block)
        if not u or u.group(1) not in change:
            return block
        a, b = change[u.group(1)]
        block = _re.sub(r"\(via(\s)", r"(via blind\1", block, count=1)
        return _re.sub(r'\(layers "[^"]+" "[^"]+"\)', f'(layers "{a}" "{b}")', block, count=1)

    text = _re.sub(r"\(via\s+\(at[^()]*\)(?:\s*\((?:[^()]|\([^()]*\))*\))*\s*\)", fix, text)
    pcb.write_text(text)
    return out


def stitch(pcb: str | Path, net: str = "GND", dry_run: bool = False, size: float | None = None,
           drill: float | None = None) -> dict:
    """v183 (15 Dec): reconnect pieces of a plane net that new tracks cut off, with one via per piece into the net's
    nearest plane layer, inside the piece's refilled pour. Tau-zero: closing RESET or GPO split an F.Cu GND pour; a
    join of GND then re-routed 18 nets and lost the change. Returns {"placed": [...], "refused": [...]}."""
    from shapely.geometry import Point

    pcb = Path(pcb)
    bd = rt.load(pcb)
    zones = rt.filled_zones(pcb)
    full = next((n for n in bd.nets() if hispeed.bare(n) == net or n == net), net)
    planes = [L for L, zn, poly, rule in zones if zn == full and not rule and L not in (bd.copper[0], bd.copper[-1])]
    pieces = hsroute.islands(bd, full, zones)
    out = {"placed": [], "refused": [], "pieces": len(pieces)}
    if len(pieces) < 2 or not planes:
        return out
    main = max(pieces, key=lambda g: len(g["pads"]) + len(g["vias"]))
    items = []
    cu = list(bd.copper)
    for g in pieces:
        if g is main:
            continue
        done = False
        for p in g["pads"]:
            side = next((L for L in (cu[0], cu[-1]) if p.on(L)), None)
            if side is None:
                continue
            plane = min(planes, key=lambda L: abs(cu.index(L) - cu.index(side)))
            span = (side, plane) if cu.index(side) < cu.index(plane) else (plane, side)
            pours = [poly for L, zn, poly, rule in zones if L == side and zn == full and not rule
                     and poly.distance(p.geom()) < 0.01]
            for c in via_spots(pcb, full, p.x, p.y, radius=2.0, count=24, size=size, drill=drill, layers=span):
                pt = Point(c["x"], c["y"])
                if p.geom().buffer(0.01).contains(pt) or any(q.buffer(-c["size"] / 2).contains(pt) for q in pours):
                    items.append(rt.via_sexpr(full, c["x"], c["y"], c["size"], c["drill"], layers=span))
                    out["placed"].append({"near": f"{p.ref}.{p.num}", "x": c["x"], "y": c["y"], "layers": list(span)})
                    done = True
                    break
            if done:
                break
        if not done:
            out["refused"].append({"piece": [f"{p.ref}.{p.num}" for p in g["pads"][:4]]})
    if items and not dry_run:
        rt.insert_items(pcb, items)
    return out


def stitch_ground(pcb: str | Path) -> dict:
    """Join isolated GND pours to an adjacent inner GND plane with laser microvias on an HDI board."""
    import tempfile

    from shapely.geometry import Point
    from shapely.ops import unary_union

    from . import kicad

    pcb = Path(pcb)
    project = kicad.Project(pcb.parent, pcb.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_sch"), pcb)
    placed = []
    with tempfile.TemporaryDirectory(prefix="rea-stitch-ground-") as td:
        report = Path(td) / "drc.json"
        before = kicad.drc(project, report, parity=False, refill=True)
        ground_open = ("unconnected_items", ("GND",))
        if not _tidy_errors(before)[ground_open]:
            return {"placed": placed}
        bd = rt.load(pcb)
        zones = rt.filled_zones(pcb)
        size, drill = rt.MICRO_VIA
        for side, inner in rt.gnd_plane_below(bd).items():
            plane = unary_union([poly for layer, net, poly, rule in zones
                                 if (layer, net) == (inner, "GND") and not rule])
            span = tuple(sorted((side, inner), key=bd.copper.index))
            for layer, net, island, rule in zones:
                if (layer, net) != (side, "GND") or rule or island.area < 0.5:
                    continue
                if any(v.net == net and side in bd.span(v) and island.covers(Point(v.x, v.y)) for v in bd.vias):
                    continue
                pads = [p for p in bd.pads if p.net == net and p.on(side) and island.distance(p.geom()) < 0.02]
                if not pads or any(p.kind == "thru_hole" for p in pads):
                    continue
                area = island.intersection(plane).buffer(-(size / 2 + 0.005))
                for point in _ground_stitch_spots(pcb, area, pads[0], span, size, drill):
                    original = pcb.read_text()
                    try:
                        rt.insert_items(pcb, [rt.via_sexpr(net, point["x"], point["y"], size, drill, span, micro=True)])
                        after = kicad.drc(project, report, parity=False, refill=True)
                    except Exception:
                        pcb.write_text(original)
                        raise
                    found = _tidy_errors(after)
                    previous = _tidy_errors(before)
                    if found - previous or found[ground_open] >= previous[ground_open]:
                        pcb.write_text(original)
                        continue
                    placed.append({"x": point["x"], "y": point["y"], "layers": span})
                    before = after
                    if not found[ground_open]:
                        return {"placed": placed}
                    break
    return {"placed": placed}


def _ground_stitch_spots(pcb, area, pad, span, size, drill):
    from shapely.geometry import Point

    if area.is_empty:
        return
    x0, y0, x1, y1 = area.bounds
    seeds = [(i / 4, j / 4) for i in range(math.ceil(x0 * 4), math.floor(x1 * 4) + 1)
             for j in range(math.ceil(y0 * 4), math.floor(y1 * 4) + 1) if area.covers(Point(i / 4, j / 4))]
    seeds.append(tuple(area.representative_point().coords[0]))
    seeds.sort(key=lambda pt: math.dist(pt, (pad.x, pad.y)))
    tried = set()
    for x, y in seeds[:12]:
        for cand in via_spots(pcb, "GND", x, y, radius=0.25, count=15, size=size, drill=drill, layers=span):
            xy = cand["x"], cand["y"]
            if xy not in tried and area.contains(Point(*xy)):
                tried.add(xy)
                yield cand
                break  # one DRC trial per neighbourhood


def tidy(pcb: str | Path, dry_run: bool = False) -> dict:
    """v183 (15 Dec): after the agent's joins, remove exact duplicate vias (same net, place and span) and the track
    stubs KiCad's DRC calls dangling (a free end: it carries no connection), repeatedly. KiCad is the judge of what
    is connected; a geometric re-implementation flagged 17 stubs where KiCad saw 11 and opened 2 nets. Tau-zero after
    the last joins: 4 duplicate vias, 11 stubs. Remove dangling signal vias only on already connected nets, so
    planned escapes on unfinished nets and power or return vias remain available."""
    import tempfile

    from . import kicad

    pcb = Path(pcb)
    bd = rt.load(pcb)
    seen, dup = set(), set()
    for v in bd.vias:
        k = (v.net, round(v.x, 3), round(v.y, 3), tuple(bd.span(v)))
        if k in seen and v.uuid:
            dup.add(v.uuid)
        seen.add(k)
    out = {"duplicate_vias": len(dup), "stubs": 0, "dangling_vias": 0}

    def drc():
        with tempfile.TemporaryDirectory(prefix="rea-tidy-") as td:
            return kicad.drc(kicad.Project(pcb.parent, pcb.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_sch"),
                                           pcb), Path(td) / "d.json", parity=False, refill=True)

    def open_nets(data) -> set[str]:
        return {m.group(1) for u in data.get("unconnected_items", []) for i in u.get("items", [])
                for m in [re.search(r"\[([^\]]+)\]", i.get("description", ""))] if m}

    data = drc()
    if dry_run:
        out["dangling_vias"] = len(_dangling_signal_vias(bd, data, open_nets(data)))
        return out
    if dup:
        rt.remove_items(pcb, dup)
        data = drc()
    base = open_nets(data)
    vias = _dangling_signal_vias(bd, data, base)
    if vias:
        text = pcb.read_text()
        try:
            rt.remove_items(pcb, vias)
            after = drc()
            if _tidy_errors(after) - _tidy_errors(data):
                pcb.write_text(text)
            else:
                out["dangling_vias"] = len(vias)
                data = after
        except Exception:
            pcb.write_text(text)
            raise
    for _ in range(6):
        stubs = {}
        for v in data.get("violations", []):
            if v.get("type") == "track_dangling":
                for i in v.get("items", []):
                    m = re.search(r"\[([^\]]+)\]", i.get("description", ""))
                    if i.get("uuid") and m:
                        stubs[i["uuid"]] = m.group(1)
        if not stubs:
            break
        text = pcb.read_text()
        previous = data
        rt.remove_items(pcb, set(stubs))
        data = drc()
        broke = open_nets(data) - base
        if broke:  # a "dangling" track that still carried a connection along its length: keep that net's stubs
            pcb.write_text(text)
            data = previous
            rest = {u for u, n in stubs.items() if n not in broke}
            if not rest:
                break
            rt.remove_items(pcb, rest)
            data = drc()
            if open_nets(data) - base:
                pcb.write_text(text)
                data = previous
                break
            out["stubs"] += len(rest)
            out.setdefault("kept_stubs_of", []).extend(sorted(broke))
            break
        out["stubs"] += len(stubs)
    return out


def _dangling_signal_vias(bd: rt.Board, data: dict, open_nets: set[str]) -> set[str]:
    zone_nets = {net for _, net, _, rule in bd.zones if net and not rule}
    candidates = {v.uuid for v in bd.vias if v.uuid and v.net and v.net not in zone_nets
                  and v.net not in open_nets and hispeed.bare(v.net) not in open_nets
                  and not POWER.search(v.net) and not GND.search(v.net)}
    return {i.get("uuid") for finding in data.get("violations", []) if finding.get("type") == "via_dangling"
            for i in finding.get("items", []) if i.get("uuid") in candidates}


def _tidy_errors(data: dict) -> Counter:
    counts = Counter()
    for finding in data.get("violations", []):
        if finding.get("severity") == "error":
            items = tuple(sorted(i.get("uuid", "") for i in finding.get("items", [])))
            counts[finding.get("type"), items] += 1
    for finding in data.get("unconnected_items", []):
        # KiCad can choose different ends of the same disconnected islands after an unrelated edit.
        nets = {n for i in finding.get("items", []) for n in re.findall(r"\[([^\]]+)\]", i.get("description", ""))}
        counts["unconnected_items", tuple(sorted(nets))] += 1
    return counts


RETURN_VIA_MM = 0.635  # Rockchip RK3588 HDG 3.4.3.2 item 2: a GND via within 25 mil of every DDR signal via


def return_vias(pcb: str | Path, nets: list[str], radius: float = RETURN_VIA_MM, dry_run: bool = False,
                net: str = "GND") -> dict:
    """v184: a GND via beside every signal via of ``nets`` (DDR) that has none within ``radius`` (centre to
    centre): the return current changes reference plane with the signal. tau-zero (16 Dec): 133 DDR signal vias had
    none; board.ddr warned, nothing placed them. Placed one at a time (each sees the ones before it), nearest legal
    spot first; GND ball pads that cross every layer count as GND vias."""
    pcb = Path(pcb)
    bd = rt.load(pcb)
    full = next((n for n in bd.nets() if hispeed.bare(n) == net or n == net), net)
    want = _match(bd, nets) or set()
    gnd = [(v.x, v.y) for v in bd.vias if v.net == full]
    gnd += [(p.x, p.y) for p in bd.pads if p.net == full and p.kind == "thru_hole"]
    todo = [(v.net, v.x, v.y) for v in bd.vias if v.net in want
            and not any(math.hypot(v.x - a, v.y - b) <= radius + 1e-6 for a, b in gnd)]
    out = {"needed": len(todo), "placed": [], "refused": []}
    for sig, x, y in todo:
        if any(math.hypot(x - a, y - b) <= radius + 1e-6 for a, b in gnd):  # a via placed for a neighbour serves
            continue
        spots = via_spots(pcb, full, x, y, radius=radius, count=1)
        if not spots:
            out["refused"].append({"net": hispeed.bare(sig), "x": round(x, 3), "y": round(y, 3)})
            continue
        c = spots[0]
        gnd.append((c["x"], c["y"]))
        out["placed"].append({"for": hispeed.bare(sig), "x": c["x"], "y": c["y"]})
        if not dry_run:
            rt.insert_items(pcb, [rt.via_sexpr(full, c["x"], c["y"], c["size"], c["drill"])])
    return out
