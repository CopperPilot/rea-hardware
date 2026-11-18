"""Gates on the schematic as a drawing: planned in blocks, wired (not a list of net labels), and reviewed by eye.

v153 (owner, 18 Nov): the pendant's and the band's schematics passed ERC with every pin ending in a net label, parts
scattered with no blocks and no wires between them. The band's sheet measured 0 % of pins wired to another part and
86 % of parts drawn alone."""

from __future__ import annotations

import json

from .. import schematic as S
from . import Context, GateResult, Skip, gate
from .electrical import per_board

# Measured on hand-drawn schematics (KiCad's demos, an ESP32-S3 dev board): parts drawn alone 0-19 %, pins wired to
# another part 20-100 % (a processor's labelled I/O pins are fine). The band and the pendant: 86 % and 38 % alone, 0 % wired.
WIRED_MIN = 0.15  # share of signal pins joined to another part by a wire, not by a label's name
ISLAND_MAX = 0.25  # share of parts with no wire to any other part
SHEET_PARTS_MAX = 50  # parts on one sheet before it has to be split into sheets per function


def review_file(ctx_build, bid: str):
    return ctx_build / f"schematic-review-{bid}.json"


@gate("schematic.plan", "electrical", "The schematic follows a written block plan: every part in one block, each block in its own titled area")
def plan_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _plan(ctx, r, bid, proj))


def _plan(ctx: Context, res, bid: str, proj) -> None:
    if not proj.sch.exists():
        raise Skip("no schematic")
    plan = S.load_plan(ctx.workspace, bid)
    if plan is None or not (plan or {}).get("blocks"):
        res.error(f"no block plan for this board in {S.PLAN}",
                  fix="write the plan first (the `schematic-drawing` skill in .copperpilot/skills/ has the format), then "
                      "draw to it")
        return
    if not sum(1 for s in S.load(proj.sch) for p in s.parts if not p.power):
        raise Skip("the schematic has no parts yet")
    errors, warnings, metrics = S.check_plan(proj.sch, plan)
    res.metrics.update(metrics)
    for e in errors[:20]:
        res.error(e, fix=f"move the parts, or correct {S.PLAN} if the drawing is right")
    for w in warnings:
        res.warn(w)


@gate("schematic.drawing", "electrical", "The schematic is drawn, not listed: parts wired to their neighbours, sheets that are not crowded")
def drawing_gate(ctx: Context, res: GateResult) -> None:
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _drawing(ctx, r, bid, proj))


def _drawing(ctx: Context, res, bid: str, proj) -> None:
    if not proj.sch.exists():
        raise Skip("no schematic")
    a = S.analyze(proj.sch)
    if not a["parts"]:
        raise Skip("the schematic has no parts yet")
    res.metrics.update(parts=a["parts"], sheets=len(a["sheets"]), wired_share=a["wired_share"],
                       island_share=a["island_share"], pins=a["pins"])
    how = ("draw each block as a circuit: the IC in the middle, its resistors, capacitors and diodes next to the pins "
           "they serve and joined to them with wires. Keep labels for nets that leave the block or cross the sheet")
    if a["wired_share"] < WIRED_MIN:
        res.error(f"only {a['wired_share']:.0%} of the connected pins are wired to another part; the other "
                  f"{a['pins']['label']} end in a net label (at least {WIRED_MIN:.0%} must be wired)",
                  ", ".join(a["label_parts"][:12]), how)
    if a["island_share"] > ISLAND_MAX:
        res.error(f"{len(a['islands'])} of {a['parts']} parts are drawn alone, with no wire to any other part "
                  f"(at most {ISLAND_MAX:.0%})", ", ".join(a["islands"][:15]), how)
    for s in a["sheets"]:
        if s["parts"] > SHEET_PARTS_MAX:
            res.error(f"{s['file']} holds {s['parts']} parts (at most {SHEET_PARTS_MAX} on a sheet)", s["file"],
                      "split the design into hierarchical sheets, one per function (power, processor, sensors, "
                      "connectors); the root sheet shows the sheets and the buses between them")
        if s["parts"] >= 6 and not s["texts"]:
            res.error(f"{s['file']} has no text on it: no block titles, no notes", s["file"],
                      "write each block's title above it, and a note where a value was chosen for a reason")


@gate("schematic.review", "review", "Schematic drawing review (looked at, block by block): no open P0 or P1 findings")
def review_gate(ctx: Context, res: GateResult) -> None:
    files = sorted(ctx.build.glob("schematic-review-*.json"))
    if ctx.board_filter:
        files = [f for f in files if f.stem == f"schematic-review-{ctx.board_filter}"]
    if not files:
        raise Skip("no schematic drawing review yet (it runs once the schematic is drawn)")
    try:
        projects = {bid: proj for bid, proj, _, _ in ctx.boards(apply_filter=False)}
    except Skip:
        projects = {}
    for f in files:
        d = json.loads(f.read_text())
        bid = d.get("board", f.stem.removeprefix("schematic-review-"))
        findings = d.get("findings") or []
        res.metrics[bid] = {"verdict": d.get("verdict"), "round": d.get("round"),
                            **{p.lower(): sum(1 for x in findings if x.get("priority") == p) for p in ("P0", "P1", "P2")}}
        if d.get("verdict") == "ERROR":
            res.error(f"[{bid}] the drawing review could not run: {str(d.get('error', ''))[:200]}")
            res.status = "ERROR"
            continue
        if bid in projects and projects[bid].sch.exists() and d.get("design_digest") != S.digest(projects[bid].sch):
            res.error(f"[{bid}] the schematic changed since it was reviewed: not reviewed", "",
                      "the pipeline reviews it again before the build ends")
            res.status = "ERROR"
            res.metrics[bid]["stale"] = True
            continue
        for x in findings:
            msg = f"[{bid}] {x.get('priority', '?')}: {x.get('problem', '')}"
            where = ", ".join(str(r) for r in x.get("refs") or []) or str(x.get("where") or "")
            if x.get("priority") in ("P0", "P1"):
                res.error(msg, where, str(x.get("fix") or "")[:300])
            else:
                res.warn(msg, where)
