"""Routing strategy gates (v170): the escape is possible, there is a routing plan and the board follows it, and the
high-speed routing looks like an engineer drew it. See ``rea_hardware.routing`` for why."""

from __future__ import annotations

from .. import hispeed
from . import Context, GateResult, NotApplicable, gate
from .electrical import per_board


def _groups(ctx: Context, bid: str) -> list:
    return [g for g in ctx.spec().electrical.high_speed if g.board == bid]


@gate("board.routability", "electrical",
      "Every BGA can escape with this board's rules and layers (channel arithmetic, fan-out room)")
def routability_gate(ctx: Context, res: GateResult) -> None:
    from .. import routing as rt

    def one(r, bid, proj, bs, layers):
        if not proj.pcb.exists():
            raise NotApplicable("no board yet")
        bd = rt.load(proj.pcb, proj.pro)
        arrs = rt.arrays(bd)
        if not arrs:
            raise NotApplicable("no BGA or other area-array part")
        e = rt.escape(bd, _groups(ctx, bid))
        res.metrics[f"escape:{bid}"] = e["arrays"]
        for p in e["problems"]:
            r.error(p, "", "change what the message names (rules the fab allows, layers, ball assignment), or "
                           "write it to rea/blockers.md if the spec fixes it")
        for n in e["notes"]:
            r.warn(n)
        vip = "pofv" in str(getattr(ctx.spec().fab, "via_process", "") or "").lower() or "in_pad" in str(
            getattr(ctx.spec().fab, "via_process", "") or "").lower()
        for a in arrs:
            try:
                fp = rt.fanout_plan(bd, a.ref, "auto", 2, vip_fallback=vip)
            except ValueError as exc:
                r.warn(str(exc), a.ref)
                continue
            if fp["skipped"]:
                blockers = sorted({q.ref for q in bd.pads if q.ref != a.ref
                                   and a.bbox[0] - 0.5 <= q.x <= a.bbox[2] + 0.5
                                   and a.bbox[1] - 0.5 <= q.y <= a.bbox[3] + 0.5})
                existing = sum(1 for v in bd.vias if rt.in_bga([a], v.x, v.y, 0.3))
                if existing < len(fp["vias"]) * 0.5:  # not fanned out yet: say what will block it
                    r.warn(f"{a.ref}: {len(fp['skipped'])} balls have no room for a fan-out via "
                           f"({', '.join(fp['skipped'][:10])}); parts under or beside the ball field: "
                           f"{', '.join(blockers[:12])}", a.ref,
                           "move bottom-side parts that sit under the ball field off its fan-out grid "
                           "(small decoupling caps between via rows are fine)")

    per_board(ctx, res, one)


@gate("board.decoupling", "electrical",
      "Every decoupling cap on a BGA rail sits within a few mm of a ball of its rail")
def decoupling_gate(ctx: Context, res: GateResult) -> None:
    """v183 (tau-zero, 8 Dec): 28 of the 29 SoC/DRAM caps were 4-32 mm from their rail's balls; nothing said so.
    A cap that far adds the trace's inductance to its own, and an inner-layer power island under the balls cannot
    reach it (25 of the board's 93 unconnected items). Warning above 3 mm, error above 10 mm."""
    per_board(ctx, res, lambda r, bid, proj, bs, layers: check_decoupling(r, bid, proj))


def check_decoupling(r, bid, proj):
    from .. import decap
    from .. import routing as rt

    if not proj.pcb.exists():
        raise NotApplicable("no board yet")
    bd = rt.load(proj.pcb, proj.pro)
    if not rt.arrays(bd):
        raise NotApplicable("no BGA or other area-array part")
    rep = decap.audit(bd)
    vals = decap.values(proj.pcb)
    fills = rt.filled_zones(proj.pcb) if bd.zones else []
    if bd.zones and not fills:
        r.error("No filled copper was recovered for the decoupling audit", bid)
    feeds = {}
    far_vias = decap.pad_vias(bd, rep, fills=fills, evidence=feeds)
    thin = decap.coverage(bd, rep, vals)
    r.metrics[f"decoupling:{bid}"] = {"caps": len(rep.caps), "far": len(rep.far),
                                        "worst_mm": round(max((c.dist for c in rep.caps), default=0), 1),
                                        "verified_feeds": feeds, "pads_without_via": len(far_vias), "rails_short_of_caps": len(thin)}
    fix = ("`rea-hw place-decaps` moves them to the nearest free spot round their balls (before routing), "
           "or move them by hand: bottom side under or beside the ball field, rail pad next to a rail via")
    for c in rep.caps:
        uf = decap.microfarads(vals.get(c.ref, ""))
        hf = uf is None or uf <= decap.HF_MAX_UF
        limit = decap.HF_LIMIT_MM if hf else decap.BULK_LIMIT_MM
        if c.dist <= decap.LIMIT_MM:
            continue
        msg = (f"{c.ref} ({vals.get(c.ref, '?')}, {hispeed.bare(c.rail)}) is {c.dist:.1f} mm from "
               f"{c.ball[0]}.{c.ball[1]}, the nearest ball of its rail"
               f"{'' if hf else ' (bulk cap)'}")
        (r.error if c.dist > limit else r.warn)(msg, c.ref, fix)
    # v184: each pad straight to its plane, and every rail covered
    for ref, net, d in far_vias:
        target = "same-net via"
        if any(n == net and not rule and (not bd.power_layers or layer in bd.power_layers)
               for layer, n, _, rule in bd.zones):
            target = "via contacting refilled copper"
        elif bd.power_layers:
            target = "connected via feeding another contact"
        near = "none found" if d is None else f"nearest {d:.2f} mm"
        r.error(f"{ref} {hispeed.bare(net)} pad has no {target} within {decap.PAD_VIA_MM} mm ({near})",
                ref, "inspect the local feed and return path and verify loop impedance")
    for arr, rail, n, near, need in thin:
        r.error(f"{arr} {hispeed.bare(rail)}: {n} balls but {near} decoupling caps within {decap.COVER_MM:g} mm "
                f"of them (wants {need}: one per {decap.BALLS_PER_CAP} balls)", arr,
                "add caps on that rail under or beside its balls (bottom side), each with its own vias")



@gate("board.routing_plan", "electrical",
      "A routing plan (rea/routing-plan.yaml) orders the work and the board follows it")
def routing_plan_gate(ctx: Context, res: GateResult) -> None:
    from .. import routing as rt

    def one(r, bid, proj, bs, layers):
        groups = _groups(ctx, bid)
        if not groups:
            raise NotApplicable("no high-speed groups on this board")
        if not proj.pcb.exists():
            raise NotApplicable("no board yet")
        bd = rt.load(proj.pcb, proj.pro)
        plan = rt.load_plan(ctx.workspace, bid)
        for sev, msg, where, fix in rt.check_plan(plan, bd, groups):
            if sev == "error":
                r.error(msg, where, fix)
            else:
                r.warn(msg, where)
        nxt = rt.plan_progress(plan)
        res.metrics[f"next_step:{bid}"] = nxt or "done"
        # v176: routing progress, so a fix turn that routes more high-speed nets counts as a gain (FixBudget.no_gain)
        res.metrics[f"hs_routed:{bid}"] = rt.hs_routed(bd, groups)[0]
        if plan is not None and nxt:
            r.info(f"next step of the routing plan: {nxt} ({rt.STEP_TEXT.get(nxt, '')})")
        if plan is not None and nxt and nxt not in ("review",):
            routed, total = rt.hs_routed(bd, groups)
            if total and routed == total and rt.STEPS.index(nxt) <= rt.STEPS.index("critical"):
                r.warn(f"every high-speed net has copper but the plan's step '{nxt}' is not marked done")
        if plan is not None and nxt and rt.STEPS.index(nxt) < rt.STEPS.index("review"):
            r.error(f"the routing plan is not finished: step '{nxt}' is open ({rt.STEP_TEXT.get(nxt, '')})", "steps",
                    "work through the steps in order and mark each `done: true` when its exit criteria hold")

    per_board(ctx, res, one)


@gate("board.route_quality", "electrical",
      "High-speed routing looks engineered: octilinear, few bends, pairs together, lanes on one layer")
def route_quality_gate(ctx: Context, res: GateResult) -> None:
    from .. import routing as rt

    def one(r, bid, proj, bs, layers):
        groups = _groups(ctx, bid)
        if not proj.pcb.exists():
            raise NotApplicable("no board yet")
        bd = rt.load(proj.pcb, proj.pro)
        if not bd.tracks:
            raise NotApplicable("nothing routed yet")
        q = rt.quality(bd, groups)
        res.metrics[f"board:{bid}"] = q["board"]
        res.metrics[f"groups:{bid}"] = {k: {"main_layer": v["main_layer"], "main_layer_share": v["main_layer_share"],
                                            "pairs": v["pairs"], "via_spread": v["via_spread"]}
                                        for k, v in q["groups"].items()}
        findings = rt.quality_findings(q, groups)
        for sev, msg, where, fix in findings:
            if sev == "error":
                r.error(msg, where, fix)
            else:
                r.warn(msg, where)
        # v176: a picture of every group with an error, so the agent can look at what the numbers say
        bad = {where for sev, _, where, _ in findings if sev == "error"}
        if bad:
            from .. import routing_render

            try:
                pics = routing_render.render_groups(bd, groups, ctx.workspace / "build" / "rea" / "routing", only=bad)
                res.metrics[f"pictures:{bid}"] = [str(p.relative_to(ctx.workspace)) for p in pics]
            except Exception as exc:  # noqa: BLE001 - a picture is a help, never a gate failure
                res.metrics[f"pictures:{bid}"] = f"failed: {type(exc).__name__}: {exc}"[:200]
        b = q["board"]
        if b.get("length") and b.get("off45_mm", 0) / b["length"] > 0.02:
            r.warn(f"{b.get('off45', 0)} track segments ({b.get('off45_mm', 0):.0f} mm, "
                   f"{b['off45_mm'] / b['length']:.0%} of the routed length) are at angles other than 0/45/90 degrees")

    per_board(ctx, res, one)
