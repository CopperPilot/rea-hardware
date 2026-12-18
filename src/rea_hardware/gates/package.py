"""Package and release gates: fab outputs consistent, build video real, tests untampered, fidelity judged."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path

from .. import kicad
from . import Context, GateResult, NotApplicable, Skip, gate


def _read_csv(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


@gate("fab.package", "package", "Gerbers, drill, BOM and CPL exist and agree with the PCB")
def fab_gate(ctx: Context, res: GateResult) -> None:
    from .electrical import per_board

    if not (ctx.workspace / "fab").exists():
        raise Skip("fab/ not generated yet (rea-hw fab)")
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _fab_board(ctx, r, proj,
                                                                    ctx.workspace / "fab" / ("" if bid == "main" else bid)))


def _land_overlaps(pads, refs):
    """Same-net pads may pass electrical DRC even when two parts share solder lands."""
    from shapely.strtree import STRtree

    for layer in ("F.Cu", "B.Cu"):
        side = [p for p in pads if p.ref in refs and p.kind == "smd" and p.on(layer)]
        shapes = [p.geom() for p in side]
        tree = STRtree(shapes)
        for i, shape in enumerate(shapes):
            for j in tree.query(shape):
                if j <= i or side[i].ref == side[j].ref:
                    continue
                area = shape.intersection(shapes[j]).area
                if area > 1e-5:
                    yield layer, side[i], side[j], area


def _assembly_sides(board, allowed):
    """Measure populated parts on the PCB independently of the exported placement file."""
    from collections import Counter

    from ..fab import _rows_for_bom

    parts = _rows_for_bom(board)
    counts = Counter(f.side for f in parts)
    return dict(counts), sorted(f.ref for f in parts if f.side not in allowed)


def _placement_errors(board, bom, cpl, *, profile="jlcpcb", angles=None):
    from collections import Counter

    from ..fab import _rows_for_bom, lcsc_of, mpn_of

    parts = {f.ref: f for f in _rows_for_bom(board)}
    expected = {ref for ref, f in parts.items()
                if f.mount != "other" or lcsc_of(f.fields) or mpn_of(f.fields)}
    counts = Counter(row["Designator"].strip() for row in cpl)
    wrong = {ref for ref in set(counts) | expected if counts[ref] != int(ref in expected)}
    if wrong:
        yield f"Missing, extra or repeated placements: {sorted(wrong)[:10]}"
    seen = Counter()
    for row in bom:
        for name in row["Designator"].split(","):
            ref = name.strip()
            seen[ref] += 1
            if ref in parts and "LCSC Part #" in row and row["LCSC Part #"].strip() != (lcsc_of(parts[ref].fields) or ""):
                yield f"{ref}: BOM LCSC code differs from board"
    if seen != Counter(parts.keys()):
        yield "BOM must list each assembled board reference exactly once"
    x0, y0 = (0, 0) if profile == "jlcpcb" else (board.outline_bbox or (0, 0))[:2]
    for row in cpl:
        ref = row["Designator"].strip()
        if ref not in parts:
            continue
        f = parts[ref]
        values = {"Mid X": f"{f.x - x0:.4f}mm", "Mid Y": f"{y0 - f.y:.4f}mm",
                  "Layer": "Top" if f.side == "top" else "Bottom", "Rotation": f"{(angles or {}).get(ref, f.rot) % 360:.1f}"}
        stale = [key for key, value in values.items() if row.get(key) != value]
        if stale:
            yield f"{ref}: placement differs from board in {', '.join(stale)}"


def _fab_board(ctx: Context, res, proj, fab_dir: Path) -> None:
    if not fab_dir.exists():
        raise Skip(f"{fab_dir.relative_to(ctx.workspace)} not generated")
    name = proj.name
    zips = list(fab_dir.glob("*-gerbers.zip"))
    bom_p, cpl_p = fab_dir / f"{name}-bom.csv", fab_dir / f"{name}-cpl.csv"
    for p in (bom_p, cpl_p):
        if not p.exists():
            res.error(f"missing {p.name}")
    if not zips:
        res.error("missing gerber zip")
    gerbers = list((fab_dir / "gerbers").glob("*")) if (fab_dir / "gerbers").exists() else []
    board = kicad.load_board(proj.pcb)
    allowed = ctx.spec().fab.assembly_sides
    counts, misplaced = _assembly_sides(board, allowed)
    res.metrics.update(assembled_by_side=counts, disallowed_placements=misplaced)
    if misplaced:
        res.error(f"{len(misplaced)} assembled parts outside permitted sides {allowed}, "
                  f"including {', '.join(misplaced[:10])}")
    need = len(board.copper_layers) + 5
    if len(gerbers) < need:
        res.error(f"only {len(gerbers)} gerber/drill files; expected at least {need}")
    if not any(g.suffix.lower() in (".drl", ".xln") for g in gerbers):
        res.error("no drill file")
    if not (bom_p.exists() and cpl_p.exists() and zips):
        return
    bom, cpl = _read_csv(bom_p), _read_csv(cpl_p)
    bom_refs = {r.strip() for row in bom for r in row.get("Designator", "").split(",") if r.strip()}
    cpl_refs = {row.get("Designator", "").strip() for row in cpl}
    missing_lcsc = [row.get("Designator") for row in bom if not row.get("LCSC Part #", "x").strip()]
    if missing_lcsc:
        res.error(f"BOM rows without LCSC Part #: {missing_lcsc[:8]}")
    if bom_refs != cpl_refs:
        res.error(f"BOM and CPL disagree: only in BOM {sorted(bom_refs - cpl_refs)[:10]}, "
                  f"only in CPL {sorted(cpl_refs - bom_refs)[:10]}")
    board_refs = {f.ref for f in board.footprints}
    stray = bom_refs - board_refs
    if stray:
        res.error(f"BOM references not on the PCB: {sorted(stray)[:10]}")
    from .. import routing

    from ..fab import _rows_for_bom, jlc_rotations

    profile = ctx.spec().fab.profile
    angles = jlc_rotations(ctx.workspace, name, _rows_for_bom(board)) if profile == "jlcpcb" else {}
    res.metrics["supplier_angles"] = angles
    problems = list(_placement_errors(board, bom, cpl, profile=profile, angles=angles))
    for message in problems[:10]:
        res.error(message)
    overlaps = list(_land_overlaps(routing.load(proj.pcb).pads, board_refs & bom_refs))
    for layer, a, b, area in overlaps[:10]:
        res.error(f"{layer}: assembled pads {a.ref}.{a.num} and {b.ref}.{b.num} overlap "
                  f"by approximately {area:.4f} mm². Check placement and solder lands.")
    res.metrics.update(placement_errors=len(problems), overlapping_pad_pairs=len(overlaps))
    fab = ctx.fab()
    w, h = board.size
    amin = fab.get("assembly", {}).get("min_board_mm")
    if amin and (min(w, h) < min(amin) or max(w, h) < max(amin)):
        res.warn(f"board {w:.1f}x{h:.1f} mm is below {fab['id']} assembly minimum {amin}; order with rails/panel")
    res.metrics.update(bom_lines=len(bom), placements=len(cpl), gerber_files=len(gerbers))
    _gerbers_match_board(res, proj, board, zips[0])


def _plot_body(name: str, text: str) -> list[str]:
    """Keep drill spans, tool sizes, plating and X2 attributes. Ignore only volatile headers."""
    volatile = (("; DRILL file KiCad ", "; #@! TF.CreationDate,", "; #@! TF.GenerationSoftware,")
                if name.lower().endswith(".drl") else
                ("G04 Created by KiCad", "%TF.CreationDate,", "%TF.GenerationSoftware,",
                 "G04 #@! TF.CreationDate,", "G04 #@! TF.GenerationSoftware,"))
    return [line for line in text.splitlines() if line.strip() and not line.startswith(volatile)]


def _compare_plots(fresh, archive):
    from collections import Counter

    counts = Counter(n for n in archive.namelist() if not n.endswith(".gbrjob"))
    bad = set(counts).symmetric_difference(fresh)
    for name in set(counts).intersection(fresh):
        if counts[name] != 1 or _plot_body(name, archive.read(name).decode()) != fresh[name]:
            bad.add(name)
    return sorted(bad)


def _gerbers_match_board(res, proj, board, zpath: Path) -> None:
    """Replot a refilled project and compare the complete machine files in the actual upload archive."""
    import shutil
    import tempfile
    import zipfile

    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        for src in (proj.pcb, proj.pcb.with_suffix(".kicad_pro"), proj.pcb.with_suffix(".kicad_dru")):
            if src.exists():
                shutil.copy2(src, tdir / src.name)
        pcb = tdir / proj.pcb.name
        copy = kicad.Project(tdir, pcb.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_sch"), pcb)
        try:
            kicad.refill_zones(copy)
        except kicad.KiCadError as exc:
            res.error(f"Could not refill board for plot comparison: {exc}"[:300])
            return
        out = tdir / "g"
        out.mkdir()
        layers = board.copper_layers + ["F.Paste", "B.Paste", "F.Silkscreen", "B.Silkscreen",
                                        "F.Mask", "B.Mask", "Edge.Cuts"]
        for fmt, args in [("gerbers", ["-l", ",".join(layers), "--subtract-soldermask"]),
                          ("drill", ["--format", "excellon", "--excellon-separate-th"])]:
            run = kicad.run_cli("pcb", "export", fmt, "-o", str(out) + "/", *args, str(pcb))
            if run.returncode:
                res.error(f"Could not export {fmt} for comparison: {run.stderr[-300:]}")
                return
        fresh = {f.name: _plot_body(f.name, f.read_text()) for f in out.iterdir() if f.suffix != ".gbrjob"}
    drills = sum(n.endswith(".drl") for n in fresh)
    if not drills or len(fresh) - drills != len(layers) or not all(fresh.values()):
        res.error("Incomplete fresh plot or drill export")
        return
    with zipfile.ZipFile(zpath) as archive:
        bad = _compare_plots(fresh, archive)
    res.metrics.update(gerber_copper_layers_checked=len(board.copper_layers),
                       gerber_copper_layers_differ=sum("_Cu." in n for n in bad),
                       gerber_layers_checked=len(layers), drill_files_checked=drills,
                       plot_mismatches=bad)
    if bad:
        res.error(f"Missing, extra, duplicated or stale machine files in {zpath.name}: {bad[:8]}",
                  zpath.name, "refill zones, save the board and regenerate the entire fab package")


def _frame_stats(path: Path) -> tuple[float, int, float]:
    import imageio.v3 as iio
    import numpy as np

    meta = iio.immeta(path)
    fps = float(meta.get("fps", 30) or 30)
    frames = []
    count = 0
    for i, frame in enumerate(iio.imiter(path)):
        count += 1
        if i % 15 == 0:
            frames.append(np.asarray(frame[::8, ::8], dtype=np.float32))
    duration = count / fps
    if len(frames) < 3:
        return duration, count, 0.0
    diffs = [float(np.mean(np.abs(frames[k] - frames[k - 1]))) for k in range(1, len(frames))]
    moving = sum(1 for d in diffs if d > 0.5) / len(diffs)
    return duration, count, moving


@gate("video.build", "package", "3D build video exists and actually shows motion")
def video_gate(ctx: Context, res: GateResult) -> None:
    vid = ctx.workspace / "docs" / "build-video.mp4"
    if not vid.exists():
        raise Skip("docs/build-video.mp4 not rendered yet (rea-hw video)")
    try:
        duration, frames, moving = _frame_stats(vid)
    except ImportError as exc:
        raise Skip(f"video extras not installed: {exc}") from exc
    res.metrics.update(seconds=round(duration, 1), frames=frames, moving_fraction=round(moving, 2))
    if duration < 8:
        res.error(f"video is only {duration:.1f} s")
    if moving < 0.5:
        res.error(f"only {moving:.0%} of sampled frames differ from the previous one; parts are not moving")
    stills = [ctx.workspace / "docs" / n for n in ("render-front.png", "render-rear.png", "render-iso.png")]
    for s in stills:
        if not s.exists():
            res.warn(f"missing {s.relative_to(ctx.workspace)}")


@gate("tests.integrity", "release", "Generated test suite is the rea template, unmodified")
def tests_integrity(ctx: Context, res: GateResult) -> None:
    lock = ctx.workspace / "rea" / "tests.lock.json"
    if not lock.exists():
        raise Skip("rea/tests.lock.json missing (created by rea-hw init)")
    expected = json.loads(lock.read_text())
    for rel, digest in expected.items():
        p = ctx.workspace / rel
        if not p.exists():
            res.error(f"{rel} was deleted")
            continue
        have = hashlib.sha256(p.read_bytes()).hexdigest()
        if have != digest:
            res.error(f"{rel} was modified after scope; tests and tolerances only change with approval", rel)


@gate("fidelity.judge", "release", "Independent visual judge: renders match the reference photos")
def fidelity_gate(ctx: Context, res: GateResult) -> None:
    if _mount(ctx).get("mount") == "internal":
        # v150: an internal board never appears in the reference photos; board.fit checks it instead
        res.metrics.update(internal=True)
        return
    p = ctx.workspace / "rea" / "fidelity.json"
    if not p.exists():
        raise Skip("rea/fidelity.json not produced yet (judge stage)")
    data = json.loads(p.read_text())
    score = float(data.get("overall_score", 0))
    res.metrics.update(score=score, features=len(data.get("features", [])))
    threshold = float(data.get("threshold", 7.0))
    for f in data.get("features", []):
        if f.get("verdict") in ("missing", "wrong"):
            res.error(f"feature {f.get('id')}: {f.get('verdict')} - {f.get('note', '')}")
    for r in data.get("requirements", []):
        if r.get("verdict") == "not_met":
            res.error(f"requirement {r.get('id')} not met - {r.get('note', '')}")
    res.metrics["requirements_score"] = data.get("requirements_score")
    if score < threshold:
        res.error(f"fidelity score {score} < {threshold}")


def _mount(ctx: Context) -> dict:
    import yaml

    p = ctx.workspace / "rea" / "mount.yaml"
    return (yaml.safe_load(p.read_text()) or {}) if p.exists() else {}


@gate("board.fit", "release", "Internal board: the outline fits the space the vehicle model gives it")
def board_fit_gate(ctx: Context, res: GateResult) -> None:
    """v150 (owner, 15 Nov): scooter BMS/VCU/charge port are judged on fit in the rev-7 model, not on the photos."""
    m = _mount(ctx)
    if m.get("mount") != "internal":
        res.metrics.update(applies=False)
        return
    env = [float(x) for x in (m.get("envelope_mm") or [])]
    if len(env) < 2:
        res.error("rea/mount.yaml has no envelope_mm [length, width]")
        return
    proj = kicad.find_projects(ctx.workspace, ctx.spec().product.slug).get("main")
    if proj is None or not proj.pcb.exists():
        raise Skip("no main board yet")
    board = kicad.load_board(proj.pcb)
    if not board.outline_bbox:
        res.error("no Edge.Cuts outline")
        return
    x0, y0, x1, y1 = board.outline_bbox
    size = sorted([x1 - x0, y1 - y0], reverse=True)
    room = sorted(env[:2], reverse=True)
    res.metrics.update(board_mm=[round(v, 2) for v in size], envelope_mm=room)
    if size[0] > room[0] + 0.05 or size[1] > room[1] + 0.05:
        res.error(f"board {size[0]:.1f} x {size[1]:.1f} mm does not fit the {room[0]:.1f} x {room[1]:.1f} mm space "
                  "the vehicle model gives it")


def _cinema(ctx: Context) -> bool:
    from ..render import video_style

    return video_style(ctx.workspace) == "cinema"


@gate("film.motion", "package", "Build film: no part passes through another, camera outside every part, product "
                                "in frame and facing the viewer, no z-fighting")
def film_motion_gate(ctx: Context, res: GateResult) -> None:
    """Owner review of the published films (8 Nov): retro, tablet and watch exploded their rear shell up through the
    stack, the desktop lay on its back with its screen to the sky, the tablet's glass striped. Replays the film log
    against the meshes (film.check)."""
    from .. import film

    if not _cinema(ctx):
        raise NotApplicable("not a cinema film")
    if not (ctx.workspace / film.FILM_LOG).exists():
        raise Skip("build/rea/film-log.json not written yet (render the film with rea-hw video)")
    rep = film.check(ctx.workspace)
    res.metrics.update(rep.get("metrics", {}))
    for e in rep.get("errors", []):
        res.error(e, fix="change rea/film.yaml (table_up, facing, explode_out) or the assembly direction; "
                         "see the film critic's notes in rea/film_review.json")
    for w in rep.get("warnings", []):
        res.warn(w)


_CABLE = re.compile(r"\b(cable|cables|wire|wires|flex|ffc|fpc|ribbon|harness)\b", re.I)
_ESCAPE = re.compile(r"\b(outside|through|clip|clips|clipping|pokes?|sticks? out|visible|shows?|showing|exposed)\b", re.I)


def _cable_escapes(f: dict) -> bool:
    """v151 (owner, 15 Nov): the flip phone's film passed with the hinge flex running outside the case and lid cables
    showing through the display; the critic had called it a P1. A cable seen outside the product fails the film."""
    text = f"{f.get('shot', '')} {f.get('issue', '')}"
    return f.get("severity") in ("P0", "P1") and bool(_CABLE.search(text)) and bool(_ESCAPE.search(text))


@gate("film.review", "release", "Film critic: a viewer understands the product from the build film")
def film_review_gate(ctx: Context, res: GateResult) -> None:
    from .. import film

    if not _cinema(ctx):
        raise NotApplicable("not a cinema film")
    p = ctx.workspace / film.FILM_REVIEW
    if not p.exists():
        raise Skip("rea/film_review.json not produced yet (film stage)")
    data = json.loads(p.read_text())
    findings = data.get("findings", []) or []
    res.metrics.update(verdict=data.get("verdict"), findings=len(findings), rounds=data.get("round"))
    for f in findings:
        msg = f"{f.get('time_s', '?')} s ({f.get('shot', '')}): {f.get('issue', '')}"
        if f.get("severity") == "P0" or _cable_escapes(f):
            res.error(msg, fix=f.get("fix", ""))
        elif f.get("severity") == "P1":
            res.warn(msg, fix=f.get("fix", ""))
