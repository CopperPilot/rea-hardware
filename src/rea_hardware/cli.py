"""rea-hw: Reverse Engineer Anything, for hardware."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path


def _csv(v: str | None) -> list[str] | None:
    return [x.strip() for x in v.split(",") if x.strip()] if v else None


def cmd_doctor(a) -> int:
    from . import kicad
    from .acp import AGENTS

    ok = True
    print(f"python      {sys.version.split()[0]} ({sys.executable})")
    try:
        print(f"kicad-cli   {kicad.kicad_version()} ({kicad.kicad_cli()})")
    except kicad.KiCadError as exc:
        ok = False
        print(f"kicad-cli   MISSING: {exc}")
    for mod in ("trimesh", "manifold3d", "fcl", "pyvista", "imageio_ffmpeg"):
        try:
            __import__(mod)
            print(f"{mod:11} ok")
        except ImportError:
            print(f"{mod:11} missing" + (" (pip install rea-hardware[video])" if mod in ("pyvista", "imageio_ffmpeg") else ""))
            ok = ok and mod in ("pyvista", "imageio_ffmpeg")
    try:
        from . import cad, mech

        box = cad.to_trimesh(cad.box(10, 10, 10) - cad.hole(5, 5, 3))
        err = mech.self_test(box)
        print(f"geometry    {'ok' if box.is_watertight and not err else 'BROKEN: ' + str(err)}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        print(f"geometry    BROKEN: {exc}")
    for name, spec in AGENTS.items():
        print(f"agent       {name:13} {'found' if spec.available() else 'not on PATH'}  ({' '.join(spec.command)})")
    if shutil.which("copper-pilot"):
        import subprocess

        out = subprocess.run(["copper-pilot", "auth", "status"], capture_output=True, text=True, timeout=30)
        print(f"copper-pilot {(out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else '?'}")
    return 0 if ok else 1


def cmd_gates(a) -> int:
    from . import gates

    report = gates.run_gates(a.workspace, stages=_csv(a.stage), only=_csv(a.only), offline=a.offline, board=a.board)
    if a.json:
        print(json.dumps(report, indent=2))
    else:
        print(gates.format_report(report, verbose=a.verbose))
        print(f"report: {report.get('report_path')}")
    return 0 if report["verdict"] == "PASS" else (3 if report["verdict"] == "INCOMPLETE" else 1)


def cmd_parts(a) -> int:
    from . import lcsc

    if a.action == "search":
        results = sorted(lcsc.search(" ".join(a.query), limit=max(a.limit * 3, 20)), key=lambda p: (-p.basic, -p.stock))
        rows = [p for p in results if p.stock > 0][: a.limit] or results[: a.limit]
        if a.json:
            print(json.dumps([p.__dict__ for p in rows], indent=2))
        for p in rows:
            print(f"{p.lcsc:12} {('basic' if p.basic else 'extended'):8} stock={p.stock:<9} {p.mpn:28} {p.package:18} {p.description[:70]}")
        return 0 if rows else 1
    bad = 0
    for code in a.query:
        p = lcsc.lookup(code, use_cache=not a.no_cache)
        if a.json:
            print(json.dumps(p.__dict__))
            continue
        if p.found:
            print(f"{p.lcsc:12} OK  {('basic' if p.basic else 'extended'):8} stock={p.stock:<9} {p.mpn} | {p.package} | {p.description[:80]} | {p.datasheet}")
        else:
            bad += 1
            print(f"{code:12} NOT FOUND  {p.error}")
    return 1 if bad else 0


def cmd_lion_parts(a) -> int:
    from . import lion

    def line(p) -> str:
        where = "in-house" if p.in_house else f"{p.lead_time_days} d"
        return (f"{p.mpn:30} {'IN STOCK' if p.stock else 'NO STOCK':8} {where:8} INR {p.price_inr or 0:>9.2f}  "
                f"{p.manufacturer[:18]:18} {p.description[:70]}")

    if a.action == "search":
        rows = [p for p in lion.search(" ".join(a.query), limit=max(a.limit * 3, 20))]
        rows = sorted(rows, key=lambda p: (not p.stock, not p.in_house))[: a.limit]
        if a.json:
            print(json.dumps([p.__dict__ for p in rows], indent=2))
        else:
            for p in rows:
                print(line(p))
        return 0 if rows else 1
    bad = 0
    for mpn in a.query:
        p = lion.lookup(mpn, use_cache=not a.no_cache)
        if a.json:
            print(json.dumps(p.__dict__))
        elif p.found:
            print(("OK  " if p.stock else "OUT ") + line(p) + f" | {p.datasheet}")
        else:
            print(f"{mpn:30} NOT FOUND  {p.error}")
        bad += not (p.found and p.stock)
    return 1 if bad else 0


def cmd_init(a) -> int:
    from .scaffold import init_workspace

    prompt = Path(a.prompt_file).read_text() if a.prompt_file else (a.prompt or "")
    ws = init_workspace(Path(a.workspace), [Path(p) for p in a.images], prompt, fab=a.fab, force=a.force)
    print(ws)
    return 0


def cmd_build(a) -> int:
    from .pipeline import BuildConfig, build, load_example

    images = [Path(p) for p in a.images]
    prompt = Path(a.prompt_file).read_text() if a.prompt_file else (a.prompt or "")
    denylist: list[str] = []
    video_style = "classic"
    mount, envelope_mm = "product", []
    if a.example:
        ex_images, ex_prompt, meta = load_example(a.example)
        images = images or ex_images
        prompt = prompt or ex_prompt
        denylist = meta.get("brand_denylist", [])
        video_style = meta.get("video_style", "classic")
        mount = meta.get("mount", "product")
        envelope_mm = list(meta.get("envelope_mm") or [])
    if not images:
        print("need --images or --example", file=sys.stderr)
        return 2
    cfg = BuildConfig(workspace=Path(a.workspace), images=images, prompt=prompt, agent=a.agent,
                      mech_agent=a.mech_agent, judge_agent=a.judge_agent, fab=a.fab, effort=a.effort,
                      parallel=not a.sequential, judge=not a.no_judge, video=not a.no_video, echo=a.echo,
                      stop_after=a.stop_after, label=a.label or "", fix_rounds=a.fix_rounds, resume=a.resume, review=not a.no_review, quote=not a.no_quote,
                      brand_denylist=denylist, video_style=video_style, mount=mount, envelope_mm=envelope_mm,
                      owner_feedback=Path(a.owner_feedback).read_text() if a.owner_feedback else "",
                      fresh_budget=a.fresh_budget)
    try:
        # Agents sometimes `pkill -f <package>` to clear their own stuck commands; don't be a match.
        import setproctitle

        setproctitle.setproctitle(f"rea-hw-orchestrator {Path(a.workspace).name}")
    except ImportError:
        pass
    metrics = build(cfg)
    print(json.dumps({k: metrics.get(k) for k in ("status", "elapsed_s")}, indent=2))
    print(f"run dir: {Path(a.workspace).resolve() / 'rea' / 'runs' / 'latest'}")
    return 0 if metrics.get("status") == "pass" else 1


def cmd_fab(a) -> int:
    from . import fab
    from .spec import load_spec

    profile = a.fab or load_spec(a.workspace).fab.profile
    print(json.dumps(fab.build_package(Path(a.workspace).resolve(), profile), indent=2))
    return 0


def cmd_render(a) -> int:
    from . import render

    for p in render.stills(Path(a.workspace).resolve()):
        print(p)
    return 0


def cmd_turn_connector(a) -> int:
    from . import route

    try:
        r = route.turn_connectors(a.pcb, a.refs, a.deg)
    except RuntimeError as exc:
        print(exc)
        return 1
    print(f"{', '.join(a.refs)}: turned {a.deg:g} deg; {r['stubs_removed']} track stubs re-routed by FreeRouting. "
          "Run `rea-hw mating-zones` if needed, then the gates (DRC with zone refill) and finish any unconnected "
          "items by hand")
    return 0


def cmd_quote(a) -> int:
    """Price the finished design for 5 units at JLC (fab/quote.json, fab/QUOTE.md)."""
    from . import quote as Q

    ws = Path(a.workspace).resolve()
    q = Q.build(ws, lookup=None if a.offline else Q.catalogue_lookup)
    print(f"${q['total']:,.2f} for {q['quantity']} units (${q['per_unit']:,.2f} each); a real quote is likely "
          f"${q['likely_range'][0]:,.0f} to ${q['likely_range'][1]:,.0f}  [{q['basis']}]")
    for c in q["categories"]:
        print(f"  {c['label']:<22} ${c['total']:>10,.2f}")
        for i in c["items"]:
            print(f"      {i['label'][:64]:<64} ${i['total']:>9,.2f}  {i['confidence']}")
    print("  from: " + ", ".join(f"${v:,.2f} {k}" for k, v in q["by_basis"].items()))
    for w in q["warnings"][:20]:
        print(f"  ! {w}")
    for p in q.get("review_problems") or []:
        print(f"  review dropped: {p}")
    print(f"written: {Q.OUT_JSON}, {Q.OUT_MD}")
    return 0


def cmd_quote_benchmark(a) -> int:
    """Price one case for every JLC service subtype and say which fall outside their expected range."""
    from . import quote as Q

    r = Q.benchmark()
    for c in r["cases"]:
        mark = "ok  " if c["ok"] else "FAIL"
        extra = "".join([f" errors={c['errors'][:1]}" if c["errors"] else "", f" missing={c['missing']}" if c["missing"] else "",
                         "" if c["warned"] else " (expected warning missing)"])
        print(f"{mark} {c['id']:<34} ${c['value']:>9,.2f}  expect ${c['expect'][0]:,.2f} to ${c['expect'][1]:,.2f}{extra}")
    print(f"{r['passed']} of {r['total']} cases pass; {len(r['covered'])} subtypes covered"
          + (f"; NOT covered: {', '.join(r['uncovered'])}" if r["uncovered"] else "; every priced subtype is covered"))
    return 0 if r["passed"] == r["total"] and not r["uncovered"] else 1


def cmd_schematic_shots(a) -> int:
    """Pictures of every schematic sheet and planned block, and what the drawing checks measure."""
    from . import kicad
    from . import schematic as S
    from .spec import load_spec

    ws = Path(a.workspace).resolve()
    try:
        spec = load_spec(ws)
        projects = kicad.find_projects(ws, spec.product.slug, [b.id for b in spec.sub_boards])
    except Exception:  # noqa: BLE001 - no spec: the one project in the folder
        projects = kicad.find_projects(ws)
    code = 0
    for bid, proj in projects.items():
        if a.board and bid != a.board:
            continue
        if not proj.sch.exists():
            continue
        out = ws / "build" / "rea" / ("schematic-shots" if bid == "main" else f"schematic-shots-{bid}")
        plan = S.load_plan(ws, bid)
        m = S.analyze(proj.sch)
        print(f"[{bid}] {m['parts']} parts on {len(m['sheets'])} sheet(s); {m['wired_share']:.0%} of connected pins wired to "
              f"another part; {len(m['islands'])} parts drawn alone" + (f": {', '.join(m['islands'][:25])}" if m["islands"] else ""))
        for e in S.check_plan(proj.sch, plan)[0][:15]:
            print(f"  plan: {e}")
        try:
            for shot in S.render(proj, out, plan):
                print(f"  {Path(shot['file']).relative_to(ws)}  ({shot['what']})")
        except Exception as exc:  # noqa: BLE001
            print(f"  could not render: {exc}")
            code = 1
    return code


def cmd_mating_zones(a) -> int:
    from . import connectors as C
    from . import sexpr as sx
    from .spec import load_spec

    pcb = Path(a.pcb).resolve()
    declared: dict[str, str] = {}
    for up in [pcb.parent, *pcb.parents]:
        if (up / "rea" / "spec.yaml").exists():
            try:
                spec = load_spec(up)
                for bs in [spec.board] + list(spec.sub_boards):
                    declared.update({pl.ref: pl.mates for pl in bs.placement if pl.mates})
            except Exception:  # noqa: BLE001 - zones from families alone
                pass
            break
    out, problems = [], []
    for fp in sx.children(sx.load(pcb), "footprint"):
        m, prob = C.resolve(fp, declared)
        if prob:
            problems.append(prob)
        if m is not None and m.zone_local:
            out.append(m)
    n = C.write_zones(pcb, out, [d for d in pcb.parent.glob("*.pretty")])
    for m in out:
        print(f"{m.ref:10s} {m.family:28s} mouth {m.mouth_board.round(2).tolist()} ({m.source})")
    for p_ in problems:
        print("UNRESOLVED:", p_)
    print(f"{n} mating zones written to {pcb.name}; run DRC to see parts inside them")
    return 1 if problems else 0


def cmd_video(a) -> int:
    from . import render

    print(render.build_video(Path(a.workspace).resolve(), fps=a.fps, style=a.style))
    return 0


def cmd_film(a) -> int:
    """Re-render a finished build's stills and film, run the film checks and the film critic (v121). A system
    re-renders each module's film, then its own segment, and joins them."""
    import asyncio

    from . import system as S
    from .pipeline import BuildConfig, Pipeline, _render_film, _system_film, run_isolated

    ws = Path(a.workspace).resolve()

    def one(w: Path) -> dict:
        cfg = BuildConfig(workspace=w, agent=a.agent, judge_agent=a.judge_agent, mech_agent=a.mech_agent,
                          effort=a.effort, label=a.label or "film", resume=True, echo=a.echo)
        if a.no_critic:
            import json as _json

            from . import film

            run_isolated(_render_film, w)
            rep = film.check(w)
            print(_json.dumps({k: rep.get(k) for k in ("errors", "warnings", "metrics")}, indent=1))
            return {"status": "pass" if not rep.get("errors") else "fail"}
        return asyncio.run(Pipeline(cfg).film_only(render=not a.reuse))

    results = {}
    if (ws / S.SYSTEM_PATH).exists():
        sys_ = S.load_system(ws)
        mods = [m for m in sys_.modules if m.kind == "build" and (not a.modules or m.id in a.modules)]
        for m in mods:
            results[m.id] = one(ws / "modules" / m.id).get("status")
        films = [ws / "modules" / m.id / "docs" / "build-video.mp4" for m in sys_.modules if m.kind == "build"]
        if not a.reuse:
            run_isolated(_system_film, ws, [str(f) for f in films])
        results["system"] = "rendered"
    else:
        results[ws.name] = one(ws).get("status")
    print(json.dumps(results, indent=2))
    return 0 if all(v in ("pass", "rendered") for v in results.values()) else 1


def cmd_readme(a) -> int:
    from . import readme

    print(readme.generate(Path(a.workspace).resolve()))
    return 0


def cmd_spec_schema(a) -> int:
    from .spec import field_reference, json_schema

    if a.json:
        # Written to a file, never stdout: raw JSON Schema text in a tool result crashes some hosted agents.
        out = Path(a.out or "build/rea/spec.schema.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(json_schema(), indent=1))
        print(f"JSON schema written to {out} (use the field list from `rea-hw spec-schema` in prompts)")
    else:
        print(field_reference())
    return 0


def cmd_kicad_project(a) -> int:
    from .scaffold import create_kicad_project
    from .spec import load_spec

    ws = Path(a.workspace).resolve()
    print(create_kicad_project(ws, load_spec(ws), overwrite=a.overwrite))
    return 0


def cmd_pcb_center(a) -> int:
    from .centre import centre_board, centre_workspace

    target = Path(a.path).resolve()
    out = [centre_board(target)] if target.suffix == ".kicad_pcb" else (
        [centre_board(p) for p in sorted(target.glob("*.kicad_pcb"))] if not (target / "hardware").is_dir()
        else centre_workspace(target))
    for r in out:
        print(json.dumps(r))
    return 0 if out else 1


def cmd_mcp(a) -> int:
    from .mcp_server import main as serve

    serve()
    return 0


def cmd_setup(a) -> int:
    from .setup import setup

    return setup(a.agents, dry_run=a.dry_run)


def cmd_bench(a) -> int:
    from .bench import summarize

    print(summarize([Path(p) for p in a.runs], markdown=not a.json))
    return 0


def cmd_measure(a) -> int:
    from .measure import measure

    known = {"width_mm": a.width_mm} if a.width_mm else ({"height_mm": a.height_mm} if a.height_mm else None)
    out = Path(a.out) if a.out else Path("build/rea")
    for img in a.images:
        r = measure(img, known, out)
        if a.json:
            print(json.dumps(r, indent=1, default=float))
            continue
        print(f"{img}: product {r['product_size'][0]:.1f} x {r['product_size'][1]:.1f} {r['units'].split()[0]} "
              f"(h/w {r['aspect_h_over_w']}), annotated: {r.get('annotated')}")
        for g in r["regions"]:
            print(f"  #{g['id']:<3} center ({g['center'][0]:7.2f}, {g['center'][1]:7.2f})  size {g['size'][0]:6.2f} x "
                  f"{g['size'][1]:6.2f}  {g['shade']:7} {g['shape']:9} fill {g['fill']}")
    return 0


def cmd_lcsc_part(a) -> int:
    from .lcsc_parts import install, repair_project

    if a.repair:
        fixed = repair_project(a.repair)
        print(json.dumps({"repaired": fixed}))
        return 0
    rc = 0
    for code in a.codes:
        try:
            print(json.dumps(install(code, a.into)))
        except RuntimeError as e:
            print(str(e))
            rc = 2
    return rc


def cmd_route(a) -> int:
    from . import routing as rt
    from .route import hs_classes, route

    pcb = Path(a.pcb)
    ignore = [] if a.include_hs else hs_classes(pcb.with_suffix(".kicad_pro"))
    if a.clear and ignore and not a.force:
        bd = rt.load(pcb)
        hs = {t.net for t in bd.tracks if rt.net_class(bd.rules, t.net).get("name", "") in ignore}
        if hs:
            print(f"refusing --clear: {len(hs)} high-speed nets are routed (routed by plan, not by FreeRouting). Rip up "
                  "only what you mean to with `rea-hw unroute --nets`, or pass --force")
            return 2
    try:
        out = route(a.pcb, passes=a.passes, clear=a.clear, ignore_classes=ignore or None)
    except RuntimeError as e:
        print(str(e))
        return 2
    print(json.dumps({k: v for k, v in out.items() if k != "log"}))
    if ignore:
        print(f"FreeRouting left the high-speed classes alone ({', '.join(ignore)}): route those with "
              "`rea-hw hs-route` (by the routing plan) before this")
    if out.get("unrouted"):
        print(f"{out['unrouted']} connections are still unrouted: route those by hand (or move parts and run "
              "again), then run the gates (DRC with zone refill)")
    return 0


def _ws_of(pcb: Path, ws: str | None) -> Path:
    if ws:
        # v183 (15 Dec): a named workspace that is not there is an error, not "no high-speed groups". After a reboot
        # emptied /tmp, joins ran with every DDR net movable and re-routed 7 of them
        if not (Path(ws) / "rea" / "spec.yaml").exists():
            raise SystemExit(f"--workspace {ws}: no rea/spec.yaml there (the high-speed groups come from it)")
        return Path(ws)
    for d in [pcb.resolve().parent, *pcb.resolve().parents]:
        if (d / "rea" / "spec.yaml").exists():
            return d
    return pcb.resolve().parent


def _groups_for(ws: Path, board: str) -> list:
    from .spec import load_spec

    try:
        return [g for g in load_spec(ws).electrical.high_speed if g.board == board]
    except Exception:  # noqa: BLE001 - a board without a spec still gets the generic numbers
        return []


def cmd_unroute(a) -> int:
    from . import routing as rt

    nets = [x for x in (a.nets or "").split(",") if x]
    if not nets and not a.all:
        print("say what to rip up: --nets 'DDR_DQ*,USB1_D*' or --all (every track and via; footprints and zones stay)")
        return 2
    n = rt.unroute(a.pcb, nets or None, keep_zones=not a.drop_zones)
    print(f"removed {n} tracks/vias" + (f" of {', '.join(nets)}" if nets else "") +
          f"; the board before is {Path(a.pcb).stem}.pre-unroute.kicad_pcb")
    return 0


def cmd_escape(a) -> int:
    from . import routing as rt

    pcb = Path(a.pcb)
    ws = _ws_of(pcb, a.workspace)
    bd = rt.load(pcb)
    e = rt.escape(bd, _groups_for(ws, a.board))
    if a.json:
        print(json.dumps(e, indent=1, default=str))
        return 0
    r = e["rules"]
    print(f"rules: clearance {r['clearance']} mm, hole-to-copper {r['hole_clearance']} mm, track {r['track']} mm, "
          f"via {r['via']}/{r['drill']} mm; plane layers: {', '.join(rt.plane_layers(bd)) or 'none yet'}")
    for x in e["arrays"]:
        c, t = x["channels"], x["tracks_per_channel"]
        print(f"{x['ref']}: {x['balls']} balls, {x['pitch']} mm pitch, {x['ball']} mm pads, {x['rings']} rings "
              f"({x['signal_rings']} with signals; signals per ring {x['signals_per_ring']})")
        print(f"  channel between balls on top {c['surface']} mm ({t['surface']} track), between fan-out vias "
              f"{c['between_vias_inner']} mm ({t['inner']} at the {x['hs_track']} mm high-speed width, "
              f"{t['inner_necked']} necked to the minimum); dog-bone via fits: {x['dog_bone_fits']}")
        print(f"  escape uses top + {x['layers_used_for_escape']} more layer(s) of {x['inner_signal_layers']} inner "
              "signal layers + B.Cu" if x["layers_used_for_escape"] is not None else "  does NOT escape")
    for p in e["problems"]:
        print("PROBLEM:", p)
    for n in e["notes"]:
        print("note:", n)
    return 1 if e["problems"] else 0


def cmd_via_shorten(a) -> int:
    """v183 (15 Dec): through vias -> blind where they connect only layers near one surface (HDI); DRC-checked."""
    import shutil
    import tempfile

    from . import openfix
    from .route import drc_counts

    pcb = Path(a.pcb)
    region = tuple(float(v) for v in a.region.split(",")) if a.region else None
    if a.dry_run:
        print(json.dumps(openfix.via_shorten(pcb, region, spans=openfix.HDI3_SPANS if a.deep else openfix.HDI_SPANS,
                                             dry_run=True)))
        return 0
    pro = pcb.with_suffix(".kicad_pro")
    with tempfile.TemporaryDirectory(prefix="rea-vs-") as td:
        backup = Path(td) / pcb.name
        shutil.copy2(pcb, backup)
        before = drc_counts(pro, pcb, Path(td) / "d0.json")
        r = openfix.via_shorten(pcb, region, spans=openfix.HDI3_SPANS if a.deep else openfix.HDI_SPANS)
        after = drc_counts(pro, pcb, Path(td) / "d1.json")
        r["drc"] = {"unconnected": [before["unconnected"], after["unconnected"]],
                    "errors": [before["errors"], after["errors"]]}
        if after["errors"] > before["errors"] or after["unconnected"] > before["unconnected"]:
            shutil.copy2(backup, pcb)
            r["kept"] = False
        else:
            r["kept"] = True
    print(json.dumps(r))
    return 0 if r["kept"] else 1


def cmd_move_part(a) -> int:
    """v183 (15 Dec): move one named part (nearest legal spot toward a point), clear its stranded copper; DRC after."""
    from . import placefix
    from .route import drc_counts

    pcb = Path(a.pcb)
    tx, ty = (float(v) for v in a.toward.split(","))
    r = placefix.move_part(pcb, a.ref, (tx, ty), radius=a.radius, rotate=not a.no_rotate, dry_run=a.dry_run)
    if r.get("moved") and not a.dry_run:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="rea-move-") as td:
            r["drc"] = drc_counts(pcb.with_suffix(".kicad_pro"), pcb, Path(td) / "d.json")
        r["next"] = r["next"].replace("<pcb>", str(pcb))
    print(json.dumps(r, default=str))
    return 0 if r.get("moved") else 1


def cmd_place_fix(a) -> int:
    """v183: open escape room before routing: ESD arrays face their connectors, passives leave fine-pitch ICs'
    escape zones (placefix.py). Run after fan-out, before hs-route."""
    import shutil
    import tempfile

    from . import placefix
    from .route import drc_counts

    pcb = Path(a.pcb)
    if a.dry_run:
        print(placefix.run(pcb, dry_run=True).summary())
        print("(dry run: nothing moved)")
        return 0
    # v183 (14 Dec): kept only if DRC does not get worse (an agent's run after routing: 21 -> 22 unconnected and a
    # courtyard overlap, kept silently)
    pro = pcb.with_suffix(".kicad_pro")
    with tempfile.TemporaryDirectory(prefix="rea-placefix-") as td:
        backup = Path(td) / pcb.name
        shutil.copy2(pcb, backup)
        before = drc_counts(pro, pcb, Path(td) / "d0.json")
        rep = placefix.run(pcb)
        print(rep.summary())
        if not rep.moved:
            return 0
        after = drc_counts(pro, pcb, Path(td) / "d1.json")
        print(f"DRC: unconnected {before['unconnected']} -> {after['unconnected']}, errors {before['errors']} -> "
              f"{after['errors']} {after.get('error_types', {})}")
        if after["errors"] > before["errors"] or after["unconnected"] > before["unconnected"]:
            shutil.copy2(backup, pcb)
            print("worse than before: the board is restored (nothing moved). On a routed board, move one part at a "
                  "time and re-route what it touches.")
            return 1
    return 0


def cmd_place_decaps(a) -> int:
    """v183: decoupling caps next to their rail's balls (decap.py). Run after fan-out, before routing."""
    from . import decap

    if a.offsets:
        if a.dry_run or a.max_seconds is None:
            raise ValueError("--offsets needs --max-seconds and cannot be combined with --dry-run")
        result = decap.refine(a.pcb, json.loads(Path(a.offsets).read_text()), a.max_seconds)
        print(json.dumps(result, indent=2))
        return int(result["status"] != "kept")
    rep = decap.place(a.pcb, limit=a.limit, dry_run=a.dry_run)
    print(rep.summary(a.limit))
    if a.dry_run:
        print("(dry run: nothing moved)")
    return 0


def cmd_fanout(a) -> int:
    from . import routing as rt

    refs = a.refs.split(",")
    via_nets: set[str] = set()
    try:  # v176: lanes planned on an inner layer get a via on every ball (surface rings too)
        ws = _ws_of(Path(a.pcb), getattr(a, "workspace", None))
        bid = getattr(a, "board", None) or "main"
        via_nets = rt.lane_via_nets(rt.load(Path(a.pcb)), rt.load_plan(ws, bid), _groups_for(ws, bid))
    except Exception:  # noqa: BLE001 - no workspace or plan: the plain ring rule
        via_nets = set()
    plan_rings: dict[str, int] = {}
    try:  # v183: the plan's escape entry says how many rings escape on top (1 when two inner layers are spare)
        for e in (rt.load_plan(_ws_of(Path(a.pcb), getattr(a, "workspace", None)), getattr(a, "board", None) or "main")
                  or {}).get("escape") or []:
            plan_rings[e.get("ref")] = int(e.get("surface_rings", 2))
    except Exception:  # noqa: BLE001
        plan_rings = {}
    for ref in refs:
        rings = a.surface_rings if a.surface_rings is not None else plan_rings.get(ref, 2)
        try:
            out = rt.fanout(a.pcb, ref, a.style, rings, a.via, a.drill,
                            [x for x in (a.nets or "").split(",") if x] or None, vip_fallback=a.vip_fallback,
                            via_nets=via_nets)
        except ValueError as e:
            print(str(e))
            return 2
        print(f"{ref}: {out['style']} fan-out, {out['added']['vias']} vias ({out['via'][0]}/{out['via'][1]} mm) and "
              f"{out['added']['stubs']} stubs; signal balls in the outer {rings} rings escape on the top layer"
              + (f" (except the {len(via_nets)} nets of lanes planned on an inner layer: every ball has a via)"
                 if via_nets else ""))
        if out["skipped"]:
            print(f"  no room for a via at {len(out['skipped'])} balls: {', '.join(out['skipped'][:20])} (a part under "
                  "the ball field blocks them: move it, or --vip-fallback if the fab fills and caps vias)")
    return 0


def cmd_routing_plan(a) -> int:
    import yaml

    from . import routing as rt

    pcb = Path(a.pcb)
    ws = _ws_of(pcb, a.workspace)
    groups = _groups_for(ws, a.board)
    bd = rt.load(pcb)
    path = rt.plan_path(ws, a.board)
    if a.write:
        if path.exists() and not a.force:
            print(f"{path} exists: edit it, or pass --force to replace it with a fresh draft")
            return 2
        plan = rt.draft_plan(bd, groups, a.board)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Routing plan: the order and layer of every high-speed group. Review and edit it; the gate\n"
                        "# board.routing_plan checks the board against it. Mark a step done only when its exit\n"
                        "# criteria hold (see .copperpilot/skills/hs-routing/SKILL.md).\n"
                        + yaml.safe_dump(plan, sort_keys=False, width=120))
        print(f"wrote {path}")
    plan = rt.load_plan(ws, a.board)
    for sev, msg, where, _fix in rt.check_plan(plan, bd, groups):
        print(f"{sev}: {msg}" + (f" @ {where}" if where else ""))
    nxt = rt.plan_progress(plan)
    print(f"next step: {nxt} ({rt.STEP_TEXT.get(nxt, '')})" if nxt else "every step is done")
    return 0


def _set_avoid(a) -> None:
    if getattr(a, "avoid", None):
        os.environ["REA_AVOID"] = a.avoid


def cmd_hs_route(a) -> int:
    if getattr(a, "center_vias", False) and (not a.trial_dir or not a.nets or not a.layers or a.group or a.via_link or a.res):
        raise SystemExit("--center-vias requires --trial-dir, --nets and --layers without --via-link, --group or --res")
    if getattr(a, "trial_dir", None):
        from .route_trial import trial

        return trial(a)
    from . import hsroute
    from . import routing as rt

    reserved = hsroute.parse_regions(a.avoid) if getattr(a, "avoid", None) else []

    pcb = Path(a.pcb)
    ws = _ws_of(pcb, a.workspace)
    groups = _groups_for(ws, a.board)
    plan = rt.load_plan(ws, a.board)
    if plan is None and not a.nets:
        print("no routing plan: write one first (`rea-hw routing-plan <board> --write`, then review it)")
        return 2
    st = hsroute.Settings()
    if getattr(a, 'via_link', False):
        if not a.layers or not a.nets or a.res or a.no_verify:
            raise SystemExit("--via-link requires --layers and --nets, fixed 5 um resolution and verification")
        st.via_link = True
    if a.layers is not None:
        st.allowed_layers = tuple(_csv(a.layers) or ())
        if not st.allowed_layers:
            raise SystemExit("--layers requires at least one copper layer")
    if a.res:
        st.res = a.res
    rep = hsroute.route_groups(pcb, groups, plan, reserved=reserved,
                               only=[x for x in (a.group or "").split(",") if x] or None,
                               nets=[x for x in (a.nets or "").split(",") if x] or None,
                               layers=[x for x in (a.layers or "").split(",") if x] or None,
                               st=st, verify=not a.no_verify, dry_run=a.dry_run,
                               log=lambda *x: print(*x, flush=True), max_seconds=a.max_seconds)
    print(json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in rep.items()}))
    if hasattr(a, "_trial_report"):
        a._trial_report.update(rep)
    for f in rep["failed"]:
        print(f"FAILED {f['group']}: {', '.join(f['nets'])}: {f['why']}")
    if rep.get("partial"):
        print("Inspect the remaining connections with `rea-hw why-open <pcb>` before marking the group complete.")
    if rep.get("rolled_back"):
        print(f"rolled back after DRC: {', '.join(rep['rolled_back'])}")
    if rep["failed"]:
        print("For a net that failed: free its corridor (move a part, rip up what blocks it with `rea-hw unroute "
              "--nets`), try another planned layer (--layers), or re-order the plan; then run again. Nets with copper "
              "are left alone.")
    return 0


def cmd_why_open(a) -> int:
    """Why each open net is open, by name, and the command that should join it (openfix.why_open)."""
    from . import openfix

    pcb = Path(a.pcb)
    groups = _groups_for(_ws_of(pcb, a.workspace), a.board)
    f = openfix.why_open(pcb, groups, nets=[x for x in (a.nets or "").split(",") if x] or None,
                         layers=[x for x in (a.layers or "").split(",") if x] or None, max_seconds=a.max_seconds)
    print(json.dumps(f, indent=1) if a.json else openfix.summary(f).replace("<pcb>", str(a.pcb)))
    return 1 if f else 0


def cmd_bridge(a) -> int:
    """Close tiny gaps between pieces of open nets (openfix.bridge)."""
    from . import openfix

    r = openfix.bridge(Path(a.pcb), nets=[x for x in (a.nets or "").split(",") if x] or None, max_gap=a.max_gap,
                       dry_run=a.dry_run)
    for b in r["bridged"]:
        print(f"bridged {b['net']} on {b['layer']}: {b['gap_mm']} mm gap at {b['at']}")
    if r.get("rolled_back"):
        print(f"rolled back after DRC: {', '.join(r['rolled_back'])}")
    print(json.dumps({"bridged": len(r["bridged"]), "kept": r["kept"], "dangling_removed": r["dangling_removed"]}))
    return 0


def cmd_via_spots(a) -> int:
    """Where a through via of a net fits near a point, on every layer (openfix.via_spots)."""
    from . import openfix

    x, y = (float(v) for v in a.near.split(","))
    spots = openfix.via_spots(Path(a.pcb), a.net, x, y, radius=a.radius, count=a.count)
    if a.json:
        print(json.dumps(spots))
    elif not spots:
        print(f"no legal through-via spot for {a.net} within {a.radius} mm of ({x}, {y})")
    else:
        for s_ in spots:
            print(f"via {a.net} at ({s_['x']}, {s_['y']}) - {s_['dist_mm']} mm away, {s_['size']}/{s_['drill']} mm")
    return 0 if spots else 1


def cmd_plane_taps(a) -> int:
    """v257: tap open GND/power pads down to their inner plane with a via and stub (planetap.tap)."""
    from . import planetap

    nets = [n.strip() for n in a.nets.split(",")] if a.nets else None
    r = planetap.tap(Path(a.pcb), nets, radius=a.radius, passes=a.passes)
    print(json.dumps(r))
    return 0


def cmd_stitch_ground(a) -> int:
    from . import openfix
    from .spec import load_spec

    pcb = Path(a.pcb)
    spec = load_spec(_ws_of(pcb, a.workspace))
    if spec.fab.hdi == "none":
        print("stitch-ground needs laser microvias in the project's declared fab.hdi stack-up")
        return 2
    print(json.dumps(openfix.stitch_ground(pcb)))
    return 0


def cmd_pair_trial(a) -> int:
    from .pairtrial import attempt

    result = attempt(a.pcb, json.loads(Path(a.plan).read_text()), a.max_seconds)
    print(json.dumps(result, indent=2))
    return int(result["status"] == "rolled back")


def cmd_path_trial(a) -> int:
    from .padbridge import path_trial

    result = path_trial(a.pcb, json.loads(Path(a.plan).read_text()), a.max_seconds)
    print(json.dumps(result, indent=2))
    return int(result["status"] == "rolled back")


def cmd_pad_bridge(a) -> int:
    from .padbridge import bridge

    result = bridge(a.pcb, a.source, a.target, a.size, a.drill, a.width, a.max_seconds, via_xy=a.via_xy,
                    plan=json.loads(Path(a.plan).read_text()) if a.plan else [])
    print(json.dumps(result, indent=2))
    return int(result["status"] == "rolled back")


def cmd_via_in_pad(a) -> int:
    """Through vias in the centres of named pads (openfix.via_in_pad; the fab fills and caps them)."""
    from . import openfix

    r = openfix.via_in_pad(Path(a.pcb), [x for x in a.pads.split(",") if x], size=a.size, drill=a.drill,
                           dry_run=a.dry_run,
                           spans=(openfix.HDI3_SPANS if a.deep else openfix.HDI_SPANS) if a.hdi else None)
    for v in r["placed"]:
        print(f"via-in-pad {v['pad']} ({v['net']}) at ({v['x']}, {v['y']}), {v['size']}/{v['drill']} mm, "
              f"{'-'.join(v['layers'])}")
    for v in r["refused"]:
        print(f"refused {v['pad']}: {v['why']}")
    if r["placed"]:
        print("note for fab: these vias are in pads; order them filled and capped (POFV)")
    return 0 if r["placed"] else 1


def _drc_nets(d0: Path, d1: Path) -> dict:
    """What changed between two KiCad DRC reports: nets newly unconnected / no longer unconnected, new error types
    with their nets."""
    import re as _re

    def load(p):
        try:
            d = json.loads(Path(p).read_text())
        except (OSError, ValueError):
            return set(), []
        nets = set()
        for u in d.get("unconnected_items", []):
            for i in u.get("items", []):
                m = _re.search(r"\[([^\]]+)\]", i.get("description", ""))
                if m:
                    nets.add(m.group(1))
        errs = [(v.get("type"), sorted({m.group(1) for i in v.get("items", [])
                                         for m in [_re.search(r"\[([^\]]+)\]", i.get("description", ""))] if m}))
                for v in d.get("violations", []) if v.get("severity") == "error"]
        return nets, errs

    n0, e0 = load(d0)
    n1, e1 = load(d1)
    return {"newly_open": sorted(n1 - n0), "closed": sorted(n0 - n1),
            "new_errors": [e for e in e1 if e not in e0][:10]}


def cmd_tidy(a) -> int:
    """Duplicate vias and dangling stubs out (openfix.tidy), kept only if KiCad DRC is no worse."""
    import shutil
    import tempfile

    from . import openfix
    from .route import drc_counts

    pcb = Path(a.pcb)
    pro = pcb.with_suffix(".kicad_pro")
    with tempfile.TemporaryDirectory(prefix="rea-tidy-") as td:
        backup = Path(td) / pcb.name
        shutil.copy2(pcb, backup)
        before = drc_counts(pro, pcb, Path(td) / "d0.json")
        r = openfix.tidy(pcb, dry_run=a.dry_run)
        if not a.dry_run and (r["duplicate_vias"] or r["stubs"] or r["dangling_vias"]):
            after = drc_counts(pro, pcb, Path(td) / "d1.json")
            r["drc"] = {"unconnected": [before["unconnected"], after["unconnected"]],
                        "errors": [before["errors"], after["errors"]]}
            if after["unconnected"] > before["unconnected"] or after["errors"] > before["errors"]:
                shutil.copy2(backup, pcb)
                r["kept"] = False
            else:
                r["kept"] = True
    print(json.dumps(r))
    return 0


def cmd_return_vias(a) -> int:
    """v184: a GND via within 0.635 mm of every DDR signal via (openfix.return_vias), kept only if DRC is no worse."""
    import shutil
    import tempfile

    from . import openfix
    from .route import drc_counts

    pcb = Path(a.pcb)
    pro = pcb.with_suffix(".kicad_pro")
    with tempfile.TemporaryDirectory(prefix="rea-rv-") as td:
        backup = Path(td) / pcb.name
        shutil.copy2(pcb, backup)
        before = drc_counts(pro, pcb, Path(td) / "d0.json")
        r = openfix.return_vias(pcb, [n.strip() for n in a.nets.split(",")], dry_run=a.dry_run)
        if not a.dry_run and r["placed"]:
            after = drc_counts(pro, pcb, Path(td) / "d1.json")
            r["drc"] = {"unconnected": [before["unconnected"], after["unconnected"]],
                        "errors": [before["errors"], after["errors"]]}
            r["kept"] = not (after["unconnected"] > before["unconnected"] or after["errors"] > before["errors"])
            if not r["kept"]:
                shutil.copy2(backup, pcb)
    print(json.dumps({k: (v if k != "placed" else len(v)) for k, v in r.items()}))
    return 0


def cmd_join(a) -> int:
    """Join named open nets, letting only the nets you name make way (openfix.join); kept only if it helps."""
    from . import openfix

    _set_avoid(a)
    pcb = Path(a.pcb)
    groups = _groups_for(_ws_of(pcb, a.workspace), a.board)
    import shutil
    import tempfile

    from .route import drc_counts, hs_classes

    if not groups and hs_classes(pcb.with_suffix(".kicad_pro")):
        # the board has HS_* classes but no groups were loaded: every DDR/HDMI/USB net would count as movable
        raise SystemExit("join: the board has high-speed net classes but no high-speed groups were loaded; pass "
                         "--workspace <dir with rea/spec.yaml> so those nets stay put")

    if getattr(a, "hdi", False):
        from . import hsroute

        hsroute.BLIND_VIAS = True
    mm = a.may_move
    may = "auto" if mm == "auto" else ([x for x in mm.split(",") if x] if mm else None)
    pro = pcb.with_suffix(".kicad_pro")
    with tempfile.TemporaryDirectory(prefix="rea-join-") as td:
        backup = Path(td) / pcb.name
        shutil.copy2(pcb, backup)
        before = drc_counts(pro, pcb, Path(td) / "d0.json")
        keep_nets = [x for x in (a.keep_nets or "").split(",") if x] or None
        keep = None
        if getattr(a, "keep_copper", False):
            # v259: only add copper. A route moved to an inner layer between its vias (tau-zero's DDR CK on In2)
            # otherwise lost its fan-out vias 2 mm from the balls and came back with vias in a BGA ball and a 0201 pad
            from . import routing as rt
            from .route import copper_key

            bd0 = rt.load(pcb)
            want = openfix._match(bd0, [x for x in a.nets.split(",") if x]) or set()
            keep = {copper_key(o) for o in bd0.tracks + bd0.vias if o.net in want}
        r = openfix.join(pcb, groups, [x for x in a.nets.split(",") if x], may_move=may,
                         layers=[x for x in (a.layers or "").split(",") if x] or None, max_seconds=a.max_seconds,
                         log=lambda *x: print(*x, flush=True), keep_nets=keep_nets, keep=keep)
        if r.get("kept"):
            # v183 (15 Dec): the board's DRC decides, not the router's own count. On tau-zero a kept SPI1_MOSI join
            # took KiCad's unconnected 17 -> 18: a mover's DRC rollback left it open and the new tracks split the
            # F.Cu GND fill, neither of which the join count sees
            after = drc_counts(pro, pcb, Path(td) / "d1.json")
            if after["errors"] <= before["errors"] and after["unconnected"] >= before["unconnected"]:
                # v183 (15 Dec): the target closed but the new copper left another net open (tau-zero: LRADC closed,
                # a GND fill island split off). Join what newly opened, once, before giving up on the change
                d = _drc_nets(Path(td) / "d0.json", Path(td) / "d1.json")
                if d["closed"] and d["newly_open"]:
                    # cheap and local first: short gaps on one layer (a mover re-routed after DRC left two 0.3 mm
                    # gaps in +1V8), then a stitching via per cut-off piece of a plane net
                    r["bridge"] = openfix.bridge(pcb, d["newly_open"], max_gap=1.5)
                    r["stitch"] = {n: openfix.stitch(pcb, n) for n in d["newly_open"]}
                    after = drc_counts(pro, pcb, Path(td) / "d1.json")
                    d = _drc_nets(Path(td) / "d0.json", Path(td) / "d1.json")
                    print(f"  stitch: {r['stitch']}; KiCad unconnected now {after['unconnected']}", flush=True)
                if d["closed"] and d["newly_open"] and after["unconnected"] >= before["unconnected"]:
                    shutil.copy2(pcb, pcb.with_name(pcb.stem + ".pre-repair.kicad_pcb"))
                    shutil.copy2(Path(td) / "d1.json", pcb.with_name(pcb.stem + ".pre-repair.drc.json"))
                    print(f"  repair: {', '.join(d['newly_open'])} newly open; joining them", flush=True)
                    r["repair"] = openfix.join(pcb, groups, d["newly_open"], may_move=may,
                                               layers=[x for x in (a.layers or "").split(",") if x] or None,
                                               max_seconds=max(120, a.max_seconds // 2),
                                               log=lambda *x: print(*x, flush=True), keep_nets=keep_nets)
                    after = drc_counts(pro, pcb, Path(td) / "d1.json")
            r["drc"] = {"unconnected": [before["unconnected"], after["unconnected"]],
                        "errors": [before["errors"], after["errors"]]}
            if after["errors"] > before["errors"] or after["unconnected"] >= before["unconnected"]:
                # v183 (15 Dec): keep the rejected board and say which nets KiCad saw open or erroring, so the
                # agent (and whoever reads the log) knows what to fix instead of only that it failed
                rej = pcb.with_name(pcb.stem + ".rejected.kicad_pcb")
                shutil.copy2(pcb, rej)
                shutil.copy2(backup, pcb)
                r["kept"] = False
                r["why"] = (f"restored: KiCad DRC unconnected {before['unconnected']} -> {after['unconnected']}, "
                            f"errors {before['errors']} -> {after['errors']} (a moved net left open, or a copper "
                            f"fill split by the new tracks)")
                r["rejected_board"] = str(rej)
                r["drc_after"] = _drc_nets(Path(td) / "d0.json", Path(td) / "d1.json")
    print(json.dumps(r, default=str))
    return 0 if r.get("kept") else 1


def cmd_route_quality(a) -> int:
    from . import routing as rt

    pcb = Path(a.pcb)
    ws = _ws_of(pcb, a.workspace)
    groups = _groups_for(ws, a.board)
    bd = rt.load(pcb)
    q = rt.quality(bd, groups)
    if a.json:
        print(json.dumps(q, indent=1, default=str))
        return 0
    f = rt.quality_findings(q, groups)
    for sev, msg, where, fix in f:
        print(f"{sev}: {msg} @ {where}" + (f"\n    fix: {fix}" if fix and sev == "error" else ""))
    b = q["board"]
    print(f"whole board: {b.get('segments', 0)} segments outside ball fields, {b.get('off45', 0)} at odd angles "
          f"({b.get('off45_mm', 0):.0f} of {b.get('length', 0):.0f} mm)")
    return 1 if any(x[0] == "error" for x in f) else 0


def cmd_tune(a) -> int:
    """Length-tune DDR byte lanes and P/N pairs with serpentines (see rea_hardware.tune)."""
    from .spec import load_spec
    from .tune import summary_text, tune_board

    pcb = Path(a.pcb).resolve()
    ws = Path(a.workspace).resolve() if a.workspace else next((p for p in [pcb.parent, *pcb.parents]
                                                                if (p / "rea" / "spec.yaml").exists()), None)
    if ws is None:
        print("no rea/spec.yaml above this board: pass --workspace")
        return 2
    spec = load_spec(ws)
    bid = a.board or "main"
    groups = [g for g in spec.electrical.high_speed if g.board == bid]
    pro = pcb.with_suffix(".kicad_pro")
    split = lambda v: [x.strip() for x in (v or "").split(",") if x.strip()] or None  # noqa: E731
    rep = tune_board(pcb, pro, groups, dry_run=a.dry_run, nets=split(a.nets), lanes=split(a.lane),
                     report_dir=ws / "build" / "rea", verify=not a.no_verify, straighten_first=not a.no_straighten,
                     clearance=a.clearance, ddr_rules=spec.electrical.ddr_rules)
    out = ws / "build" / "rea" / f"tune-{bid}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps(rep, default=str) if a.json else summary_text(rep))
    print(f"report: {out}")
    return 0


def cmd_mouth(a) -> int:
    from . import mech
    from .spec import load_spec

    ws = Path(a.workspace)
    spec = load_spec(ws)
    part = "pcba" if a.board == "main" else f"pcba:{a.board}"
    mesh = mech.component_mesh(ws, spec, part, a.ref, ws / "build" / "rea")
    if mesh is None:
        print(f"{a.ref}: no 3D model on {part}")
        return 2
    mouth, scores = mech.mouth_direction(mesh)
    print(json.dumps({"ref": a.ref, "board": a.board, "mouth_faces_world": None if mouth is None else
                      [round(float(x), 2) for x in mouth], "cavity_by_ray": {str(k): round(v, 2)
                      for k, v in scores.items()}}, indent=1))
    return 0


def cmd_ref(a) -> int:
    from .refs import REFS, install

    if a.name not in REFS:
        print(f"unknown reference {a.name!r}; known: {', '.join(sorted(REFS))}")
        return 2
    if a.verify is not None:
        if REFS[a.name].get("kind") != "generated":
            built = ", ".join(sorted(k for k, v in REFS.items() if v.get("kind") == "generated"))
            print(f"--verify applies to parts rea builds from a datasheet ({built})")
            return 2
        from .refs import generated_module

        problems = generated_module(a.name).verify(a.verify or None)
        print(json.dumps({"verified": not problems, "against_pdf": bool(a.verify), "problems": problems}, indent=1))
        return 1 if problems else 0
    if not a.project_dir:
        print("give the KiCad project directory")
        return 2
    print(json.dumps(install(a.name, a.project_dir), indent=1))
    return 0


def cmd_footprint(a) -> int:
    from .footprints import info

    for r in info(a.lib_ids, heights=not a.no_height):
        if a.json:
            print(json.dumps(r))
        elif not r.get("found"):
            print(f"{r['footprint']}: NOT FOUND in the stock KiCad libraries")
        else:
            print(f"{r['footprint']}: pads={r['pads']} courtyard={r['courtyard_mm']} mm "
                  f"height={r.get('height_above_board_mm', '?')} mm below={r.get('below_board_mm', '?')} mm "
                  f"model_xy={r.get('model_bbox_xy_mm')} {'SMD' if r['smd'] else 'THT/other'}")
    return 0


def cmd_publish(a) -> int:
    """Create a GitHub repo for a generated design and push it. Explicit, never automatic."""
    import subprocess

    ws = Path(a.workspace).resolve()
    from .gates import run_gates

    report = run_gates(ws)
    if report["verdict"] != "PASS" and not a.allow_failing:
        print(f"refusing to publish: gates verdict {report['verdict']} (use --allow-failing to override)", file=sys.stderr)
        return 1
    vis = "--public" if a.public else "--private"
    cmd = ["gh", "repo", "create", a.repo, vis, "--source", str(ws), "--push",
           "--description", a.description or "Hardware design generated with rea-hardware"]
    print(" ".join(cmd))
    if a.dry_run:
        return 0
    return subprocess.run(cmd).returncode


def cmd_opensource(a) -> int:
    from .opensource import export
    from .release import check

    # v184: the export is a release; it needs passing gates (tau-zero went out with board.ddr failing)
    problems = [] if a.allow_failing else check(a.workspace)
    if problems:
        print("refusing to export: " + "; ".join(problems[:6]) + " (fix them, or --allow-failing and say so in the "
              "README)", file=sys.stderr)
        return 1
    print(export(a.workspace, a.out, a.meta))
    return 0


def cmd_release_check(a) -> int:
    """v184: run before anything leaves the workspace (a repo, a fab order, a blog post's files)."""
    from .release import check

    problems = check(a.workspace, a.publish_dir, offline=not a.online)
    for p in problems:
        print(f"BLOCK {p}")
    print("release check: " + ("PASS" if not problems else f"FAIL ({len(problems)} problems)"))
    return 0 if not problems else 1


def cmd_showcase(a) -> int:
    from .showcase import make

    print(make(a.workspace, a.dest, a.title))
    return 0


def cmd_agents(a) -> int:
    from .acp import AGENTS

    for name, spec in AGENTS.items():
        print(f"{name:13} {'found' if spec.available() else 'missing':8} {' '.join(spec.command)}\n              {spec.description}")
    return 0


def cmd_robot_tier0(a) -> int:
    try:
        from .robot.tier0 import Options, run_tier0
    except ImportError as e:  # pragma: no cover
        print(f"rea-hw robot: {e}", file=sys.stderr)
        return 2
    out = Path(a.out)
    opt = Options(trials=a.trials, quick=a.quick, save_logs=(out / "logs") if a.logs else None)
    card = run_tier0(a.variant, out=out, options=opt, description=a.description)
    print(f"\n{card.title}: {'PASS' if card.passed else 'FAIL'} {card.counts()}")
    print(f"wrote {out / 'scorecard.json'} and {out / 'scorecard.md'}")
    return 0 if card.passed else 1


def cmd_robot_tier1(a) -> int:
    try:
        from .robot.tier1 import Options, run_tier1
    except ImportError as e:  # pragma: no cover
        print(f"rea-hw robot: {e}", file=sys.stderr)
        return 2
    out = Path(a.out or f"build/robot/{a.controller}" + ("" if a.variant == "rs03" else f"_{a.variant}"))
    opt = Options(trials=a.trials, quick=a.quick, policy=a.policy, workers=a.workers,
                  events=a.events.split(",") if a.events else None, save_logs=(out / "logs") if a.logs else None)
    card = run_tier1(a.controller, a.variant, out=out, options=opt)
    print(f"\n{card.title}: {'PASS' if card.passed else 'FAIL'} {card.counts()}")
    print(f"wrote {out / 'scorecard.json'} and {out / 'scorecard.md'}")
    return 0 if card.passed else 1


def cmd_robot_compare(a) -> int:
    import json

    from .robot.tier1 import compare

    cards = {}
    for p in a.cards or ["build/robot/mpc/scorecard.json", "build/robot/rl/scorecard.json"]:
        path = Path(p)
        if path.exists():
            card = json.loads(path.read_text())
            cards[f"{card['meta'].get('controller', path.parent.name)} ({card['meta'].get('variant', '')})"] = card
    if not cards:
        print("rea-hw robot compare: no scorecards found (run rea-hw robot tier1 first)", file=sys.stderr)
        return 2
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(compare(cards))
    print(f"wrote {out} ({len(cards)} scorecards)")
    return 0


def cmd_robot_rl_train(a) -> int:
    try:
        from .robot.rl.train import PPO, train
    except ImportError as e:  # pragma: no cover
        print(f"rea-hw robot rl-train needs the robot-rl extra (jax, mujoco-mjx, brax): {e}", file=sys.stderr)
        return 2
    PPO["num_evals"] = a.evals
    env_config = {"level0": a.level0} if a.level0 is not None else None
    path = train(a.out, variant=a.variant, steps=a.steps, num_envs=a.envs, seed=a.seed, restore=a.restore,
                 env_config=env_config)
    print(f"wrote {path} (+ policy.json); copy both into src/rea_hardware/robot/data/policies/ to make it the default")
    return 0


def cmd_robot_mjcf(a) -> int:
    from .robot.description import load
    from .robot.mjcf import build_mjcf

    desc = load(a.description, variant=a.variant)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_mjcf(desc, floating=not a.fixed_base))
    print(f"wrote {out} ({len(desc.joints)} joints, {desc.total_mass():.2f} kg)")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="rea-hw", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("doctor", help="check KiCad, geometry stack and ACP agents")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("build", help="photos + prompt -> gated design repo + build video")
    s.add_argument("workspace")
    s.add_argument("--images", nargs="*", default=[])
    s.add_argument("--prompt")
    s.add_argument("--prompt-file")
    s.add_argument("--example", help="examples/<name> (retro-handheld, smart-band)")
    s.add_argument("--agent", default="copper-pilot", help="ACP agent for scope/electrical (default copper-pilot)")
    s.add_argument("--mech-agent", help="ACP agent for the enclosure (default: --agent)")
    s.add_argument("--judge-agent", help="ACP agent for the fidelity judge (default: --agent)")
    s.add_argument("--effort", default="auto", help="auto (intelligence if the plan allows) | intelligence | balanced")
    s.add_argument("--fab", default="jlcpcb")
    s.add_argument("--sequential", action="store_true", help="run electrical and mechanical one after the other")
    s.add_argument("--no-judge", action="store_true")
    s.add_argument("--no-video", action="store_true")
    s.add_argument("--stop-after", choices=["scope", "parallel"])
    s.add_argument("--fix-rounds", type=int, default=5)
    s.add_argument("--resume", action="store_true", help="skip agent phases whose gates already pass")
    s.add_argument("--fresh-budget", action="store_true",
                   help="with --resume: every design loop starts again with all its turns (rea/fix_budget.json is "
                        "cleared); without it a resumed run takes only the turns each loop has left")
    s.add_argument("--no-quote", action="store_true", help="skip the manufacturing estimate at the end")
    s.add_argument("--no-review", action="store_true", help="skip the CopperPilot validate design review per board")
    s.add_argument("--owner-feedback", help="markdown list of owner changes for a resumed build: amends the spec, "
                   "then the board and enclosure agents bring the design in line")
    s.add_argument("--label")
    s.add_argument("--echo", action="store_true", help="stream agent text to the terminal")
    s.set_defaults(fn=cmd_build)

    s = sub.add_parser("init", help="create a workspace from photos + prompt")
    s.add_argument("workspace")
    s.add_argument("--images", nargs="+", required=True)
    s.add_argument("--prompt")
    s.add_argument("--prompt-file")
    s.add_argument("--fab", default="jlcpcb")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("gates", help="run deterministic design gates")
    s.add_argument("workspace", nargs="?", default=".")
    s.add_argument("--stage", help="comma list: scope,sourcing,electrical,mechanical,integration,package,release")
    s.add_argument("--only", help="comma list of gate ids")
    s.add_argument("--offline", action="store_true")
    s.add_argument("--board", help="only this board (main or a sub_boards id) for per-board gates")
    s.add_argument("--json", action="store_true")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_gates)

    s = sub.add_parser("parts", help="live JLCPCB/LCSC part search and check")
    s.add_argument("action", choices=["search", "check"])
    s.add_argument("query", nargs="+")
    s.add_argument("--limit", type=int, default=8)
    s.add_argument("--json", action="store_true")
    s.add_argument("--no-cache", action="store_true")
    s.set_defaults(fn=cmd_parts)

    s = sub.add_parser("lion-parts", help="live Lion Circuits part search and check (by manufacturer part number)")
    s.add_argument("action", choices=["search", "check"])
    s.add_argument("query", nargs="+")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--json", action="store_true")
    s.add_argument("--no-cache", action="store_true")
    s.set_defaults(fn=cmd_lion_parts)

    for name, fn, helptext in (("fab", cmd_fab, "gerbers, drill, BOM/CPL, STEP, PDF -> fab/"),
                               ("render", cmd_render, "stills + reference comparisons -> docs/"),
                               ("readme", cmd_readme, "regenerate README.md from reports")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("workspace", nargs="?", default=".")
        if name == "fab":
            s.add_argument("--fab")
        s.set_defaults(fn=fn)

    s = sub.add_parser("turn-connector", help="turn a connector in place (default 180 deg) and re-route only its stubs")
    s.add_argument("pcb")
    s.add_argument("refs", nargs="+")
    s.add_argument("--deg", type=float, default=180.0)
    s.set_defaults(fn=cmd_turn_connector)
    s = sub.add_parser("quote", help="what 5 units cost to make at JLC, line by line (fab/quote.json, fab/QUOTE.md)")
    s.add_argument("workspace", nargs="?", default=".")
    s.add_argument("--offline", action="store_true", help="do not read part prices from the catalogue")
    s.set_defaults(fn=cmd_quote)
    s = sub.add_parser("quote-benchmark", help="price a case for every JLC service subtype (data/jlc/quote_benchmark.yaml)")
    s.set_defaults(fn=cmd_quote_benchmark)
    s = sub.add_parser("schematic-shots", help="pictures of every schematic sheet and block (build/rea/schematic-shots/), "
                                               "with what the drawing checks measure")
    s.add_argument("workspace", nargs="?", default=".")
    s.add_argument("--board", default=None)
    s.set_defaults(fn=cmd_schematic_shots)
    s = sub.add_parser("mating-zones", help="add a keep-clear mating zone in front of every connector (board + library)")
    s.add_argument("pcb")
    s.set_defaults(fn=cmd_mating_zones)
    s = sub.add_parser("video", help="3D build video from the spec's assembly order")
    s.add_argument("workspace", nargs="?", default=".")
    s.add_argument("--fps", type=int, default=30)
    s.add_argument("--style", choices=["classic", "line", "cinema"], default=None,
                   help="classic, or line: on a table, turned over for parts fitted from below, steady camera "
                        "(default: the workspace's rea/video.yaml)")
    s.set_defaults(fn=cmd_video)

    s = sub.add_parser("film", help="re-render stills + build film, check every frame, and run the film critic")
    s.add_argument("workspace", nargs="?", default=".")
    s.add_argument("--agent", default="copper-pilot")
    s.add_argument("--judge-agent", default=None, help="ACP agent for the film critic (default: --agent)")
    s.add_argument("--mech-agent", default=None)
    s.add_argument("--effort", default="auto")
    s.add_argument("--label", default="")
    s.add_argument("--echo", action="store_true")
    s.add_argument("--modules", nargs="*", help="system: only these modules' films (the rest are reused)")
    s.add_argument("--no-critic", action="store_true", help="render and run the automatic checks only")
    s.add_argument("--reuse", action="store_true", help="review the film already rendered (no re-render)")
    s.set_defaults(fn=cmd_film)

    s = sub.add_parser("kicad-project", help="(re)generate the KiCad project skeleton from rea/spec.yaml")
    s.add_argument("workspace", nargs="?", default=".")
    s.add_argument("--overwrite", action="store_true")
    s.set_defaults(fn=cmd_kicad_project)

    s = sub.add_parser("spec-schema", help="print the rea/spec.yaml field reference (--json for JSON schema)")
    s.add_argument("--json", action="store_true", help="write the JSON schema to a file")
    s.add_argument("--out")
    s.set_defaults(fn=cmd_spec_schema)

    s = sub.add_parser("mcp", help="serve the rea-hardware MCP server on stdio")
    s.set_defaults(fn=cmd_mcp)

    s = sub.add_parser("setup", help="register the MCP server with Claude Code / Codex / Cursor")
    s.add_argument("agents", nargs="*", default=["claude", "codex", "cursor"])
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_setup)

    s = sub.add_parser("bench", help="compare build runs (metrics.json) for the experiment log")
    s.add_argument("runs", nargs="+")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_bench)

    s = sub.add_parser("measure", help="measure product outline + features in photos (mm from one known size)")
    s.add_argument("images", nargs="+")
    s.add_argument("--width-mm", type=float)
    s.add_argument("--height-mm", type=float)
    s.add_argument("--out", help="directory for annotated images (default build/rea)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_measure)

    s = sub.add_parser("footprint", help="courtyard, pads and real 3D height of stock KiCad footprints")
    s.add_argument("lib_ids", nargs="+", help="e.g. Button_Switch_SMD:SW_SPST_PTS645Sx43SMTR92")
    s.add_argument("--no-height", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_footprint)

    s = sub.add_parser("mouth", help="which way a placed connector's mouth faces (from its 3D model)")
    s.add_argument("workspace")
    s.add_argument("ref")
    s.add_argument("--board", default="main", help="sub-board id (default: main board)")
    s.set_defaults(fn=cmd_mouth)

    s = sub.add_parser("lcsc-part", help="install an LCSC part's real symbol, footprint and 3D model (EasyEDA)")
    s.add_argument("codes", nargs="*", help="LCSC part numbers, e.g. C398938")
    s.add_argument("--repair", metavar="PROJECT_DIR", help="move every installed LCSC STEP onto its footprint placement")
    s.add_argument("--into", default="hardware", help="KiCad project directory (default: hardware)")
    s.set_defaults(fn=cmd_lcsc_part)

    s = sub.add_parser("pcb-center", help="move a board (everything on it) to the middle of its drawing sheet")
    s.add_argument("path", help="a .kicad_pcb, a board's project directory, or a workspace (every board)")
    s.set_defaults(fn=cmd_pcb_center)

    s = sub.add_parser("route", help="autoroute the non-critical nets with FreeRouting (keeps existing tracks; "
                       "high-speed HS_* classes are left alone)")
    s.add_argument("pcb", help="the .kicad_pcb file")
    s.add_argument("--passes", type=int, default=30, help="FreeRouting auto-router passes (default 30)")
    s.add_argument("--clear", action="store_true", help="rip up every track and via first")
    s.add_argument("--force", action="store_true", help="--clear even with routed high-speed nets")
    s.add_argument("--include-hs", action="store_true", help="let FreeRouting route the HS_* classes too (not advised)")
    s.set_defaults(fn=cmd_route)

    s = sub.add_parser("unroute", help="rip up tracks and vias (all, or some nets); footprints and zones stay")
    s.add_argument("pcb")
    s.add_argument("--nets", help="comma-separated net names or globs, e.g. 'DDR_DQ*,USB1_D*'")
    s.add_argument("--all", action="store_true", help="every track and via on the board")
    s.add_argument("--drop-zones", action="store_true", help="remove copper zones too")
    s.set_defaults(fn=cmd_unroute)

    s = sub.add_parser("escape", help="BGA escape arithmetic with this board's rules: channels, tracks per channel, "
                       "layers the rings need, and what to change when it does not fit")
    s.add_argument("pcb")
    s.add_argument("--workspace")
    s.add_argument("--board", default="main")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_escape)

    s = sub.add_parser("fanout", help="regular dog-bone (or via-in-pad) fan-out of a BGA")
    s.add_argument("pcb")
    s.add_argument("refs", help="comma-separated references, e.g. U1,UD1")
    s.add_argument("--style", choices=["auto", "dogbone", "vip"], default="auto")
    s.add_argument("--surface-rings", type=int, default=None,
                   help="outer rings whose signal balls escape on top (no via); default: the routing plan's (1 or 2)")
    s.add_argument("--via", type=float, help="via diameter (default: the board minimum)")
    s.add_argument("--drill", type=float, help="via drill (default: the board minimum)")
    s.add_argument("--nets", help="only these nets (globs)")
    s.add_argument("--vip-fallback", action="store_true", help="via in the pad where no dog-bone fits (filled vias)")
    s.set_defaults(fn=cmd_fanout)

    s = sub.add_parser("via-shorten", help="HDI: through vias that use only layers near one surface become blind "
                                           "(F.Cu-In1/In2, In7/In8-B.Cu), freeing the layers below them")
    s.add_argument("pcb")
    s.add_argument("--region", help="x0,y0,x1,y1 (mm); default the whole board")
    s.add_argument("--deep", action="store_true", help="three-stage HDI too: F.Cu-In3, In6-B.Cu")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_via_shorten)
    s = sub.add_parser("move-part", help="move one part to the nearest legal spot toward a point (routed board); "
                                         "its stranded copper goes, then `join` its nets")
    s.add_argument("pcb")
    s.add_argument("--ref", required=True)
    s.add_argument("--toward", required=True, help="x,y in mm")
    s.add_argument("--radius", type=float, default=2.0)
    s.add_argument("--no-rotate", action="store_true")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_move_part)
    s = sub.add_parser("place-fix", help="move/rotate passives and ESD arrays to open escape room (before routing)")
    s.add_argument("pcb")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_place_fix)

    s = sub.add_parser("place-decaps", help="move decoupling caps far from their BGA rail's balls next to them")
    s.add_argument("pcb")
    s.add_argument("--limit", type=float, default=3.0, help="move caps further than this from their rail's ball (mm)")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--offsets", help="post-route trial JSON mapping capacitor references to [dx, dy] mm")
    s.add_argument("--max-seconds", type=float, help="time budget for a placement trial")
    s.set_defaults(fn=cmd_place_decaps)

    s = sub.add_parser("routing-plan", help="draft (--write) or check rea/routing-plan.yaml: order, layers, steps")
    s.add_argument("pcb")
    s.add_argument("--workspace")
    s.add_argument("--board", default="main")
    s.add_argument("--write", action="store_true", help="write a draft from the board and the spec")
    s.add_argument("--force", action="store_true", help="replace an existing plan with a fresh draft")
    s.set_defaults(fn=cmd_routing_plan)

    s = sub.add_parser("hs-route", help="route high-speed groups by the routing plan: octilinear, few bends, pairs "
                       "together, on their planned layers; DRC-checked")
    s.add_argument("pcb")
    s.add_argument("--workspace")
    s.add_argument("--board", default="main")
    s.add_argument("--group", help="only these groups (comma-separated, parts of names work)")
    s.add_argument("--nets", help="only these nets (globs; P/N pairs found by name)")
    s.add_argument("--layers", help="allowed trace layers including escapes, e.g. In2.Cu,F.Cu")
    s.add_argument("--res", type=float, help="grid in mm (default 0.025)")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--no-verify", action="store_true", help="skip the DRC check and roll-back")
    s.add_argument("--max-seconds", type=float, default=600, help="stop starting new groups after this long "
                   "(default 600); each group is on the board as soon as it is routed, so run again to go on")
    s.add_argument("--avoid", help="regions nets with no pad inside stay out of: 'x0,y0,x1,y1;...' (mm)")
    s.add_argument("--center-vias", action="store_true", help="trial only: center endpoints with adjacent bends on selected nets and layers")
    s.add_argument("--via-link", action="store_true", help="join two existing pad vias on one layer at 5 um resolution")
    s.add_argument("--trial-dir", help="isolate the attempt in a new directory and enforce --max-seconds "
                   "across preflight, routing and verification. Timeout discards the trial and returns 124.")
    s.set_defaults(fn=cmd_hs_route)

    s = sub.add_parser("why-open", help="each open net: what is in the way (movable nets by name, or fixed copper) "
                       "and the command that should join it")
    s.add_argument("pcb")
    s.add_argument("--workspace")
    s.add_argument("--board", default="main")
    s.add_argument("--nets", help="only these nets (globs)")
    s.add_argument("--layers", help="layers to try, e.g. In2.Cu,In3.Cu (default: every signal layer)")
    s.add_argument("--json", action="store_true")
    s.add_argument("--max-seconds", type=float, default=600)
    s.set_defaults(fn=cmd_why_open)

    s = sub.add_parser("bridge", help="close gaps under --max-gap mm between pieces of an open net on one layer "
                       "(straight segment, exact clearance, DRC-checked)")
    s.add_argument("pcb")
    s.add_argument("--nets", help="only these nets (globs)")
    s.add_argument("--max-gap", type=float, default=0.6)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_bridge)

    s = sub.add_parser("stitch-ground", help="reconnect isolated GND pours on an HDI board with laser microvias")
    s.add_argument("pcb")
    s.add_argument("--workspace")
    s.set_defaults(fn=cmd_stitch_ground)

    s = sub.add_parser("pair-trial", help="try explicit DDR chain replacements and verify lower delay skew")
    s.add_argument("pcb")
    s.add_argument("plan", help="JSON list, each entry has net, layer, width, before and after point lists in mm")
    s.add_argument("--max-seconds", type=float, required=True)
    s.set_defaults(fn=cmd_pair_trial)

    s = sub.add_parser("path-trial", help="verify a planned path and optional escape via slide on a copy")
    s.add_argument("pcb")
    s.add_argument("plan", help="JSON with net, layer, width, path in mm and optional slide {net, from, to}")
    s.add_argument("--max-seconds", type=float, required=True)
    s.set_defaults(fn=cmd_path_trial)

    s = sub.add_parser("pad-bridge", help="join opposite SMD pads with a filled and capped through via")
    s.add_argument("pcb")
    s.add_argument("source", help="REF.NUM for via in pad")
    s.add_argument("target", help="opposite REF.NUM")
    for arg in ("size", "drill", "width", "max-seconds"):
        s.add_argument("--" + arg, type=float, required=True)
    s.add_argument("--via-xy", nargs=2, type=float, metavar=("X", "Y"), help="via centre inside source pad (mm)")
    s.add_argument("--plan", help="JSON list of exact chain replacements, as for pair-trial. Other tracks stay fixed.")
    s.set_defaults(fn=cmd_pad_bridge)

    s = sub.add_parser("via-in-pad", help="through vias in the centres of named pads (REF.NUM), if clear on every "
                       "layer; the fab fills and caps them (POFV)")
    s.add_argument("pcb")
    s.add_argument("--pads", required=True, help="e.g. ED16.4,ED16.5")
    s.add_argument("--size", type=float)
    s.add_argument("--drill", type=float)
    s.add_argument("--hdi", action="store_true", help="blind microvias (F.Cu-In1/In2, In7/In8-B.Cu) first")
    s.add_argument("--deep", action="store_true", help="with --hdi: also F.Cu-In3 / In6-B.Cu")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_via_in_pad)

    s = sub.add_parser("via-spots", help="where a through via of a net fits near a point (clear on every layer, "
                       "exact rules), nearest first")
    s.add_argument("pcb")
    s.add_argument("--net", required=True)
    s.add_argument("--near", required=True, help="x,y in mm")
    s.add_argument("--radius", type=float, default=2.0)
    s.add_argument("--count", type=int, default=8)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_via_spots)

    s = sub.add_parser("plane-taps", help="connect open GND/power pads to their inner plane: a through via beside "
                       "each pad inside the net's fill and a stub; DRC-checked, offenders removed")
    s.add_argument("pcb")
    s.add_argument("--nets", help="globs (default: every net with inner-layer fill)")
    s.add_argument("--radius", type=float, default=1.2)
    s.add_argument("--passes", type=int, default=3)
    s.set_defaults(fn=cmd_plane_taps)

    s = sub.add_parser("join", help="join named open nets; only the nets you name (--may-move, or 'auto') make way; "
                       "kept only if fewer joins stay open, DRC-checked")
    s.add_argument("pcb")
    s.add_argument("--workspace")
    s.add_argument("--board", default="main")
    s.add_argument("--nets", required=True, help="the open nets to join (globs)")
    s.add_argument("--may-move", help="nets allowed to be re-routed out of the way (globs), or 'auto' for any "
                   "signal net; omit for a plain route")
    s.add_argument("--layers", help="layers to use, e.g. In2.Cu,In3.Cu (default: every signal layer)")
    s.add_argument("--max-seconds", type=float, default=600)
    s.add_argument("--avoid", help="regions nets with no pad inside stay out of: 'x0,y0,x1,y1;...' (mm)")
    s.add_argument("--hdi", action="store_true", help="new vias may be blind (outer layer down two) where no through via fits")
    s.add_argument("--keep-nets", help="nets that must not move even with --may-move auto (globs), e.g. DDR_*")
    s.add_argument("--keep-copper", action="store_true",
                   help="keep every track and via the named nets already have; only add copper (v259)")
    s.set_defaults(fn=cmd_join)
    s = sub.add_parser("tidy", help="remove duplicate vias, unused signal vias and track stubs with KiCad DRC")
    s.add_argument("pcb")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_tidy)

    s = sub.add_parser("return-vias", help="a GND via beside every DDR signal via (0.635 mm), kept if DRC is no worse")
    s.add_argument("pcb")
    s.add_argument("--nets", default="DDR_*", help="signal nets whose vias need a return via (globs)")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_return_vias)

    s = sub.add_parser("route-quality", help="what looks autorouted: odd angles, staircases, bends, detours, pairs apart")
    s.add_argument("pcb")
    s.add_argument("--workspace")
    s.add_argument("--board", default="main")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_route_quality)

    s = sub.add_parser("tune", help="length-tune DDR byte lanes and P/N pairs with serpentines (in place, DRC-checked)")
    s.add_argument("pcb")
    s.add_argument("--workspace", help="the rea workspace (default: found above the board)")
    s.add_argument("--board", help="board id from the spec (default main)")
    s.add_argument("--nets", help="only these nets: comma-separated names or globs without the sheet path, "
                   "e.g. 'DDR_CH0_DQ*_A,DDR_CH0_DM*_A'")
    s.add_argument("--lane", help="only these byte lanes / CK channels / groups: comma-separated parts of their "
                   "names as the report prints them, e.g. 'DQS 0/A byte 1,USB3'")
    s.add_argument("--clearance", type=float, help="clearance to other copper in mm (default: the Default net "
                   "class clearance, at least the board minimum)")
    s.add_argument("--no-straighten", action="store_true", help="do not straighten staircase chains first")
    s.add_argument("--dry-run", action="store_true", help="report what each net needs and where it fits; no edit")
    s.add_argument("--no-verify", action="store_true", help="skip the DRC check and roll-back (faster, riskier)")
    s.add_argument("--json", action="store_true", help="print the full report as JSON")
    s.set_defaults(fn=cmd_tune)
    s = sub.add_parser("ref", help="install a verified reference part (symbol, footprint, 3D model, pinout)")
    s.add_argument("name", help="e.g. cm5, sc200e, rk3588")
    s.add_argument("project_dir", nargs="?", help="the KiCad project directory, e.g. hardware/")
    s.add_argument("--verify", nargs="?", const="", metavar="PDF",
                   help="check a datasheet-built part (sc200e, rk3588) against its pin table, or re-read the "
                        "maker's PDF")
    s.set_defaults(fn=cmd_ref)

    s = sub.add_parser("publish", help="create a GitHub repo for a generated design (gates must pass)")
    s.add_argument("workspace")
    s.add_argument("--repo", required=True, help="owner/name")
    s.add_argument("--public", action="store_true", help="default is private")
    s.add_argument("--description")
    s.add_argument("--allow-failing", action="store_true")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_publish)

    s = sub.add_parser("release-check", help="gates pass and the files about to be published are the checked ones")
    s.add_argument("workspace")
    s.add_argument("--publish-dir", help="the directory about to be published (repo checkout, fab order folder)")
    s.add_argument("--online", action="store_true", help="also run the gates that need the network")
    s.set_defaults(fn=cmd_release_check)

    s = sub.add_parser("opensource", help="export a finished build as a clean public repo (design, reviews, film)")
    s.add_argument("workspace")
    s.add_argument("--allow-failing", action="store_true", help="export with failing gates (the README says so)")
    s.add_argument("out")
    s.add_argument("--meta", required=True, help="examples/<name>/opensource.yaml")
    s.set_defaults(fn=cmd_opensource)

    s = sub.add_parser("showcase", help="package a finished run (prompt, inputs, renders, video, metrics) for docs")
    s.add_argument("workspace")
    s.add_argument("dest")
    s.add_argument("--title")
    s.set_defaults(fn=cmd_showcase)

    s = sub.add_parser("agents", help="list ACP agents")
    s.set_defaults(fn=cmd_agents)

    s = sub.add_parser("robot", help="humanoid-oss: MuJoCo model and Tier 0 test gates (needs the 'robot' extra)")
    rsub = s.add_subparsers(dest="robot_cmd", required=True)
    r = rsub.add_parser("tier0", help="build the model, run Tier 0 in sim, write scorecard.json + scorecard.md")
    r.add_argument("--variant", choices=["rs03", "rs04", "rs04k"], default="rs03",
                   help="rs03: RS03 at every 60 N m joint (SPEC Option A); rs04: RS04 at knees + hip pitch (A+)")
    r.add_argument("--out", default="build/robot", help="output folder (default build/robot)")
    r.add_argument("--trials", type=int, help="override every scenario's trial count")
    r.add_argument("--quick", action="store_true", help="4x faster ramps and 1 trial (smoke run)")
    r.add_argument("--logs", action="store_true", help="also save the trial-1 run logs (.npz) under OUT/logs")
    r.add_argument("--description", help="robot description YAML (default: the packaged humanoid_oss.yaml)")
    r.set_defaults(fn=cmd_robot_tier0)
    r = rsub.add_parser("tier1", help="run T0.3 + Tier 1 events with a walking controller, write scorecard.json + .md")
    r.add_argument("--controller", choices=["mpc", "rl"], default="mpc",
                   help="mpc: footstep MPC + whole-body QP; rl: PPO policy trained in MJX")
    r.add_argument("--variant", choices=["rs03", "rs04", "rs04k"], default="rs03")
    r.add_argument("--out", help="output folder (default build/robot/<controller>[_<variant>])")
    r.add_argument("--trials", type=int, help="override every scenario's trial count")
    r.add_argument("--quick", action="store_true", help="1 trial, fewer speeds / rates (smoke run)")
    r.add_argument("--events", help="comma-separated scenario ids to run (e.g. T1.1,T1.7)")
    r.add_argument("--policy", help="RL policy .npz (default: the packaged policy)")
    r.add_argument("--workers", type=int, help="parallel simulation processes")
    r.add_argument("--logs", action="store_true", help="save the trial-1 run logs (.npz) under OUT/logs")
    r.set_defaults(fn=cmd_robot_tier1)
    r = rsub.add_parser("compare", help="comparison table of Tier 1 scorecards (default: build/robot/{mpc,rl})")
    r.add_argument("cards", nargs="*", help="scorecard.json files")
    r.add_argument("--out", default="build/robot/comparison.md")
    r.set_defaults(fn=cmd_robot_compare)
    r = rsub.add_parser("rl-train", help="train the RL locomotion policy in MJX (needs the robot-rl extra and a GPU)")
    r.add_argument("--out", default=os.path.join(os.environ.get("REA_SCRATCH") or "/media/NG/rea-hardware/scratch", "humanoid-rl", "run"),
                   help="checkpoints and logs (default: $REA_SCRATCH/humanoid-rl/run)")
    r.add_argument("--variant", choices=["rs03", "rs04", "rs04k"], default="rs03")
    r.add_argument("--steps", type=float, default=100e6)
    r.add_argument("--envs", type=int, default=4096)
    r.add_argument("--evals", type=int, default=10)
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--restore", help="state_<steps>.pkl of an earlier run to continue from")
    r.add_argument("--level0", type=float, help="starting command-curriculum level 0..1 (e.g. 1 when continuing)")
    r.set_defaults(fn=cmd_robot_rl_train)
    r = rsub.add_parser("mjcf", help="write the MJCF (MuJoCo XML) generated from the robot description")
    r.add_argument("--variant", choices=["rs03", "rs04", "rs04k"], default="rs03")
    r.add_argument("--out", default="build/robot/humanoid_oss.xml")
    r.add_argument("--fixed-base", action="store_true")
    r.add_argument("--description")
    r.set_defaults(fn=cmd_robot_mjcf)

    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
