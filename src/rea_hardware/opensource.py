"""Export a finished build as a clean, public open-source hardware repo.

The repo holds the design (KiCad projects, enclosure CAD, fab files), the evidence (gate report, design reviews, the
judge's notes, KiCad ERC/DRC), the media (build film, renders) and the reference the agents worked from, with a README
that says plainly what is done and what is still open. Nothing from the agents' scratch space (`.copperpilot/`,
`build/`, logs) is copied, and every absolute path on this machine is stripped.

The hand-written parts (title, overview, pending items, links) come from `examples/<name>/opensource.yaml`.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import yaml
from PIL import Image

from . import kicad
from .spec import load_spec

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path(__file__).parent / "template" / "opensource"
PHOTO_CREDIT = ("Reference photos of a commercial product, used here only for comparison. All rights belong to their "
                "owners; this project is not affiliated with or endorsed by the product's maker.")
TEXT_SUFFIXES = {".py", ".md", ".yaml", ".yml", ".json", ".csv", ".txt", ".rpt", ".kicad_pro", ".kicad_sch",
                 ".kicad_pcb", ".kicad_sym", ".kicad_mod", ".kicad_dru", ".net", ".drl", ".gbr", ".gbrjob"}
SKIP = re.compile(r"(\.copperpilot-archive/|\.kicad_prl$|-backups/|fp-info-cache|~.*\.lck$|_autosave-|__pycache__|\.pyc$)")
STILLS = [("render-iso", "Three-quarter view"), ("render-front", "Front"), ("render-rear", "Rear"),
          ("render-left", "Left side"), ("render-right", "Right side"), ("render-exploded", "Exploded"),
          ("render-inside", "Inside, top cover lifted away, every cable"),
          ("render-inside-under", "Inside from below, bottom cover lifted away"),
          ("render-ports", "Ports"), ("render-actuators", "Buttons and controls, next to the parts they press")]

# Gate id -> what a reader should take from it passing.
DONE = {
    "kicad.erc": "Schematic: KiCad ERC, 0 errors",
    "kicad.drc": "Layout: KiCad DRC with schematic parity and zone refill, 0 errors, 0 unconnected",
    "kicad.rules": "Board rules no looser than the fab's limits, nothing silenced",
    "kicad.parts": "Every part on the footprint and 3D model of its exact LCSC part",
    "sourcing.bom": "Every placed part has a live, in-stock LCSC/JLCPCB part number",
    "board.high_speed": "High-speed groups (USB, MIPI, DDR where present) routed, length-matched, on target impedance",
    "board.ddr": "LPDDR routing meets the SoC guide: byte lanes delay-matched, over solid GND, few vias, on impedance",
    "board.port_facing": "Every user-facing connector opens towards its case opening (checked on its 3D model)",
    "board.connector_mating": "Every connector mates from a known side, with a keep-clear zone KiCad DRC enforces",
    "board.cable_pinout": "Both ends of every board-to-board cable carry the same signal on each wire",
    "review.design": "Datasheet-level design review: 0 P0 and 0 P1 findings open on every board",
    "mech.meshes": "Enclosure parts are closed solids that fit the product envelope",
    "mech.dfm": "Every enclosure part is manufacturable by its process (wall thickness, build size)",
    "integration.assembly": "Full assembly with the real PCBAs: no collisions, seated or along any insertion path",
    "integration.cables": "Every cable joins two real connectors and fits its route in every pose",
    "integration.mating": "Every connector faces what mates with it; every screw hole sits on a boss",
    "integration.ports": "Every port opening has its connector right behind it",
    "integration.actuators": "Every button and control physically reaches the switch it works",
    "integration.camera_view": "Every camera's whole field of view clears the case",
    "integration.containment": "Nothing internal sticks out through the outer skin",
    "integration.retention": "Every part is held by something real (screw, snap, clip, adhesive, press fit)",
    "fab.package": "Gerbers, drill, BOM and CPL exist and agree with the PCB",
    "film.motion": "Build film: no part passes through another, the camera stays outside, the product stays in frame "
                   "and faces the viewer, no flicker",
    "film.review": "Build film reviewed frame by frame by an independent critic: a viewer understands the product",
}


WARN_OK = {"kicad.drc", "review.design", "sourcing.bom"}


def _sh(*cmd, cwd=None) -> str:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


def _tracked(ws: Path, *tops: str) -> list[str]:
    try:
        files = _sh("git", "ls-files", *tops, cwd=ws).splitlines()
    except (subprocess.CalledProcessError, FileNotFoundError):
        files = [str(p.relative_to(ws)) for t in tops for p in (ws / t).rglob("*") if p.is_file()]
    return [f for f in files if not SKIP.search(f) and (ws / f).is_file()]


def _scrub(text: str, ws: Path) -> str:
    for p in sorted({str(ws), str(ws.resolve()), str(ROOT)}, key=len, reverse=True):
        text = text.replace(p + "/", "").replace(p, ".")
    text = re.sub(r"/home/[^/\s\"']+/", "~/", text)
    # an agent's sys.path line into a dev worktree (laptop i12's case script; ROOT is the frozen venv's, not the
    # worktree's, when the export runs from runs/.venv-vNNN)
    text = re.sub(r"~/\.t3/worktrees/[^/\s\"']+/[^/\s\"']+/", "~/rea-hardware/", text)
    # runs moved to an external disk (8 Nov): /media/<disk>/rea-hardware/runs/<workspace>/... and frozen venvs there
    text = re.sub(r"/media/[^/\s\"']+/rea-hardware/runs/[^./\s\"'][^/\s\"']*/", "", text)
    return re.sub(r"/media/[^/\s\"']+/rea-hardware/", "~/rea-hardware/", text)


BRAND_LIST_RE = re.compile(r"^(?P<ind>[ \t]*)brand_marks_excluded:[ \t]*(\[[^\]\n]*\])?[ \t]*\n"
                           r"(?:(?P=ind)[ \t]*-[^\n]*\n)*", re.M)


def drop_brand_list(text: str) -> str:
    """The spec lists the reference product's brand names so the gates can keep them out of the design. Publishing
    that list puts them in the public repo (retro i7: the reference console's maker and name; the laptop's), so the
    export leaves it out."""
    return BRAND_LIST_RE.sub("", text)


def _brand_words(*workspaces: Path) -> list[str]:
    words = set()
    for ws in workspaces:
        f = ws / "rea" / "brand_denylist.txt"
        if f.exists():
            words |= {w.strip().lower() for w in f.read_text().splitlines() if w.strip()}
    return sorted(words)


def _copy(src: Path, dst: Path, ws: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() in TEXT_SUFFIXES:
        try:
            dst.write_text(_scrub(src.read_text(), ws))
            return
        except UnicodeDecodeError:
            pass
    shutil.copy2(src, dst)


def _jpg(src: Path, dst: Path, size: int, quality: int = 88) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    im = Image.open(src).convert("RGB")
    im.thumbnail((size, size))
    im.save(dst, quality=quality, optimize=True)
    return dst


def _gif(video: Path, dst: Path, width: int, fps: int, start: float = 0.0, seconds: float | None = None,
         colors: int = 160) -> Path:
    """GIF from part of a film, with a palette made for that part (ffmpeg palettegen/paletteuse)."""
    span = ["-ss", f"{start}"] + (["-t", f"{seconds}"] if seconds else [])
    vf = f"fps={fps},scale={width}:-1:flags=lanczos"
    subprocess.run(["ffmpeg", "-y", "-v", "error", *span, "-i", str(video), "-filter_complex",
                    f"[0:v]{vf},split[a][b];[a]palettegen=max_colors={colors}:stats_mode=diff[p];"
                    "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle", str(dst)], check=True)
    return dst


def _mp4(src: Path, dst: Path, max_bytes: int = 25_000_000) -> Path:
    if src.stat().st_size <= max_bytes:
        shutil.copy2(src, dst)
    else:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vf", "scale=1920:-2", "-c:v", "libx264",
                        "-crf", "26", "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an",
                        str(dst)], check=True)
    return dst


def _duration(video: Path) -> float:
    return float(_sh("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)))


def _height(video: Path) -> int:
    return int(_sh("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=height", "-of",
                   "csv=p=0", str(video)))


def short_description(text: str, limit: int = 160) -> str:
    """A bought part's one-line description: the agents' spec descriptions carry pinouts and wiring notes (retro's
    display ran to 600 characters), which belong in the spec, not the README's parts list."""
    t = " ".join(text.split()).rstrip(".")
    if len(t) <= limit:
        return t
    head = t.split(" (")[0].split("; ")[0]
    return head if len(head) <= limit else head[: limit - 1].rsplit(" ", 1)[0] + "…"


def _badge(label: str, msg: str, color: str, link: str = "") -> str:
    q = lambda s: s.replace("-", "--").replace("_", "__").replace(" ", "%20").replace("/", "%2F")  # noqa: E731
    img = f"![{label}: {msg}](https://img.shields.io/badge/{q(label)}-{q(msg)}-{color}.svg)"
    return f"[{img}]({link})" if link else img


def _pcb_stats(pcb: Path) -> dict:
    t = pcb.read_text()
    fps = re.findall(r'\(footprint "[^"]*"', t)
    refs = re.findall(r'\(property "Reference" "([^"]+)"', t)
    return {"footprints": len(fps), "parts": len({r for r in refs if not r.startswith(("#", "REF**"))}),
            "tracks": len(re.findall(r"^\t\((?:segment|arc)\b", t, re.M)),
            "vias": len(re.findall(r"^\t\(via\b", t, re.M))}


def _boards(ws: Path, spec, unit: dict | None = None) -> list[dict]:
    unit = unit or {"id": "", "name": "", "prefix": ""}
    projects = kicad.find_projects(ws, spec.product.slug, [b.id for b in spec.sub_boards])
    names = {"main": spec.product.name.split(" ")[-1] + " main board"} | {b.id: b.name for b in spec.sub_boards}
    out = []
    for bid, proj in projects.items():
        b = spec.board if bid == "main" else next(s for s in spec.sub_boards if s.id == bid)
        layers = spec.fab.layers if bid == "main" else (getattr(b, "layers", None) or spec.fab.layers)
        name = "Main board" if bid == "main" else names[bid]
        out.append({"id": f"{unit['id']}-{bid}" if unit["id"] else bid, "bid": bid, "ws": ws,
                    "name": f"{unit['name']}: {name[0].lower() + name[1:]}" if unit["id"] else name,
                    "size": f"{b.width_mm:g} × {b.height_mm:g} mm", "layers": layers,
                    "dir": (unit["prefix"] + str(proj.pro.parent.relative_to(ws))).rstrip("/."),
                    "pro": proj.pro.name, **_pcb_stats(proj.pcb)})
    return out


def _review(ws: Path, bid: str) -> dict:
    p = ws / "build" / "rea" / f"review-{bid}.json"
    return json.loads(p.read_text()) if p.exists() else {}


def _review_md(bid: str, name: str, r: dict) -> str:
    out = [f"# Design review: {name}", "",
           "Datasheet-level review of the schematic and layout by CopperPilot's independent review agent "
           "(`validate`). Severity: **P0** must be fixed before fabrication, **P1** should be fixed, **P2** worth "
           "a look.", "",
           f"Result: **{r.get('p0', 0)} P0**, **{r.get('p1', 0)} P1**, **{r.get('p2', 0)} P2**.", ""]
    for sev in ("P0", "P1", "P2"):
        fs = [f for f in r.get("findings", []) if f.get("severity") == sev]
        if not fs:
            continue
        out += [f"## {sev}", ""]
        for i, f in enumerate(fs, 1):
            loc = f.get("locator") or {}
            out += [f"### {sev}.{i} {f.get('title', '').strip()}", ""]
            if loc.get("refs"):
                out.append(f"**Parts:** {', '.join(loc['refs'])}" + (f" · **Nets:** {', '.join(loc['nets'])}"
                                                                      if loc.get("nets") else ""))
                out.append("")
            out += [f.get("detail", "").strip(), ""]
            if f.get("evidence"):
                out += [f"**Evidence:** {f['evidence'].strip()}", ""]
            if f.get("suggested_action"):
                out += [f"**Suggested fix:** {f['suggested_action'].strip()}", ""]
            out += ["**Status:** open. Agree, disagree or have a better fix? Open an issue.", ""]
    if not r.get("findings"):
        out += ["No findings.", ""]
    return "\n".join(out)


def _gates_md(g: dict, label: str = "") -> str:
    c = g["counts"]
    out = [f"# Design gates: {label}" if label else "# Design gates", "",
           "Deterministic checks run on the design files (KiCad, the enclosure meshes, the assembly and the "
           "manufacturing outputs). Each one is a pytest case in CopperPilot's build pipeline.", "",
           f"Verdict **{g['verdict']}**: {c['PASS']} pass, {c['WARN']} warn, {c['FAIL']} fail, {c['ERROR']} error, "
           f"{c['SKIP']} not applicable. Generated {g['generated_at']}.", "",
           "| Gate | What it checks | Status | Notes |", "|---|---|---|---|"]
    for r in g["results"]:
        notes = [f["message"] for f in r["findings"] if f["severity"] in ("error", "warning")][:2]
        note = "<br>".join(n.replace("|", "\\|")[:220] for n in notes)
        out.append(f"| `{r['id']}` | {r['title']} | {r['status']} | {note} |")
    return "\n".join(out) + "\n"


def _film_md(units: list[dict]) -> str:
    """The film critic's last review for each unit (a product, or each module of a system)."""
    out = ["# Build film review", "",
           "A separate agent watches the build film frame by frame and says what would confuse a viewer: parts "
           "passing through each other or flying the wrong way, the product resting upside down or with its face "
           "hidden, flicker, a camera inside a part. It can change the film's direction (how the product rests, where "
           "the viewer stands, which way parts back out), and the film is re-rendered and watched again. Automatic "
           "checks replay every frame against the 3D models as well.", ""]
    for u in units:
        p = u["ws"] / "rea" / "film_review.json"
        if not p.exists():
            continue
        r = json.loads(p.read_text())
        if len(units) > 1:
            out += [f"## {u['id']}", ""]
        out += [f"**Verdict:** {r.get('verdict')} (round {r.get('round')}). {r.get('summary', '')}", ""]
        fs = r.get("findings", []) or []
        if fs:
            out += ["| Severity | Time | Shot | What a viewer sees | Fix |", "|---|---|---|---|---|"]
            out += [f"| {f.get('severity')} | {f.get('time_s')} s | {f.get('shot')} | "
                    f"{str(f.get('issue', '')).replace('|', '/')} | {str(f.get('fix', '')).replace('|', '/')} |"
                    for f in fs]
            out.append("")
    return "\n".join(out) + "\n"


def _judge_md(fid: dict) -> str:
    def _list(v):
        if isinstance(v, str):
            try:
                import ast

                return ast.literal_eval(v)
            except (ValueError, SyntaxError):
                return [v]
        return v or []

    out = ["# Independent judge", "",
           "A separate agent compares the renders of the finished design with the reference photos, without seeing "
           "the design files or the other agents' notes.", "",
           f"**Overall {fid.get('overall_score')}/10** · form {fid.get('form_score')} · features "
           f"{fid.get('feature_score')} · requirements {fid.get('requirements_score')} (pass mark "
           f"{fid.get('threshold')}).", "", "## Differences from the reference", ""]
    out += [f"- {d}" for d in _list(fid.get("top_differences"))]
    reqs = _list(fid.get("requirements"))
    if reqs:
        out += ["", "## Requirements", "", "| Id | Verdict | Note |", "|---|---|---|"]
        out += [f"| {r.get('id')} | {r.get('verdict')} | {str(r.get('note', '')).replace('|', '/')} |" for r in reqs]
    feats = _list(fid.get("features"))
    if feats:
        out += ["", "## Features", "", "| Id | Verdict | Note |", "|---|---|---|"]
        out += [f"| {f.get('id')} | {f.get('verdict')} | {str(f.get('note', '')).replace('|', '/')} |" for f in feats]
    return "\n".join(out) + "\n"


def _runs(ws: Path) -> dict:
    ms = [json.loads(p.read_text()) for p in sorted((ws / "rea" / "runs").glob("2*/metrics.json"))]
    vers = [m.get("pipeline") for m in ms if m.get("pipeline")]
    return {"launches": len(ms), "hours": sum(m.get("elapsed_s", 0) for m in ms) / 3600,
            "first": vers[0] if vers else "?", "last": vers[-1] if vers else "?"}


RANK = {"PASS": 0, "SKIP": -1, "WARN": 1, "ERROR": 2, "FAIL": 3}


def _units(ws: Path) -> tuple[object, list[dict]]:
    """One unit for a single product; one per built module for a system (modules/<id>/ in the repo)."""
    if (ws / "rea" / "spec.yaml").exists():
        return None, [{"id": "", "name": "", "ws": ws, "prefix": ""}]
    from . import system as S

    sys_ = S.load_system(ws)
    return sys_, [{"id": m.id, "name": m.name, "ws": ws / "modules" / m.id, "prefix": f"modules/{m.id}/"}
                  for m in sys_.modules if m.kind == "build"]


def _gate_sets(ws: Path, sys_, units: list[dict]) -> list[tuple[str, dict]]:
    sets = []
    if sys_ is not None:
        sets.append(("System", json.loads((ws / "build" / "rea" / "gates-system.json").read_text())))
    for u in units:
        sets.append((u["name"] or "", json.loads((u["ws"] / "build" / "rea" / "gates.json").read_text())))
    return sets


def _combine(sets: list[tuple[str, dict]]) -> tuple[dict, dict]:
    """Summed counts and verdict, and the worst status of each gate id over every unit."""
    counts = {k: sum(g["counts"].get(k, 0) for _, g in sets) for k in ("PASS", "WARN", "FAIL", "ERROR", "SKIP")}
    verdict = "PASS" if all(g["verdict"] == "PASS" for _, g in sets) else "FAIL"
    status: dict[str, str] = {}
    for _, g in sets:
        for r in g["results"]:
            if RANK[r["status"]] > RANK.get(status.get(r["id"], "SKIP"), -1):
                status[r["id"]] = r["status"]
    return {"verdict": verdict, "counts": counts, "generated_at": max(g["generated_at"] for _, g in sets)}, status


def export(workspace: str | Path, out: str | Path, meta_file: str | Path) -> Path:
    ws, out = Path(workspace).resolve(), Path(out).resolve()
    meta = yaml.safe_load(Path(meta_file).read_text())
    sys_, units = _units(ws)
    specs = {u["id"]: load_spec(u["ws"]) for u in units}
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    sets = _gate_sets(ws, sys_, units)
    gates, status = _combine(sets)
    fid = json.loads((ws / "rea" / "fidelity.json").read_text()) if (ws / "rea" / "fidelity.json").exists() else {}
    boards = [b for u in units for b in _boards(u["ws"], specs[u["id"]], u)]
    runs = _runs(ws)

    # Design files.
    for u in units:
        for f in _tracked(u["ws"], "hardware", "case", "fab"):
            _copy(u["ws"] / f, out / u["prefix"] / f, u["ws"])
        _copy(u["ws"] / "rea" / "spec.yaml", out / u["prefix"] / "design" / "spec.yaml", u["ws"])
        sp = out / u["prefix"] / "design" / "spec.yaml"
        sp.write_text(drop_brand_list(sp.read_text()))
    if sys_ is not None:
        _copy(ws / "rea" / "system.yaml", out / "design" / "system.yaml", ws)
        sy = out / "design" / "system.yaml"  # desktop i18: a system carries the brand list here too
        sy.write_text(drop_brand_list(sy.read_text()))

    # Evidence.
    rv = out / "reviews"
    rv.mkdir()
    (rv / "gates.md").write_text("\n".join(_gates_md(g, label if len(sets) > 1 else "") for label, g in sets))
    if fid:
        (rv / "judge.md").write_text(_judge_md(fid))
    film_units = [u for u in units if (u["ws"] / "rea" / "film_review.json").exists()]
    if film_units:
        (rv / "film.md").write_text(_film_md(film_units))
    reviews = {}
    for b in boards:
        reviews[b["id"]] = r = _review(b["ws"], b["bid"])
        (rv / f"review-{b['id']}.md").write_text(_review_md(b["id"], b["name"], r))
        for kind in ("erc", "drc"):
            src = b["ws"] / "build" / "rea" / (f"{kind}.json" if b["bid"] == "main" else f"{kind}-{b['bid']}.json")
            if src.exists():
                _copy(src, rv / "kicad" / f"{kind}-{b['id']}.json", b["ws"])

    idx = ["# Reviews", "", "- [Design gates](gates.md): every deterministic check and its result."]
    idx += [f"- [{b['name']}](review-{b['id']}.md): {reviews[b['id']].get('p0', 0)} P0, "
            f"{reviews[b['id']].get('p1', 0)} P1, {reviews[b['id']].get('p2', 0)} P2" for b in boards]
    if fid:
        idx.append("- [Independent judge](judge.md): the build compared with the reference photos.")
    if film_units:
        idx.append("- [Build film review](film.md): the film watched frame by frame by a separate critic.")
    idx.append("- [KiCad ERC and DRC](kicad): the raw JSON reports for every board.")
    (rv / "README.md").write_text("\n".join(idx) + "\n")

    # Media.
    img = out / "docs" / "images"
    stills_dir = Path(meta["stills"]).expanduser() if meta.get("stills") else ws / "docs"
    stills = []
    for stem, caption in STILLS:
        src = stills_dir / f"{stem}.png"
        if src.exists():
            stills.append((_jpg(src, img / f"{stem}.jpg", 1600).name, caption))
    film_src = Path(meta["film"]).expanduser() if meta.get("film") else ws / "docs" / "build-video.mp4"
    film = _mp4(film_src, out / "docs" / "build-film.mp4")
    gif_w, gif_fps = meta.get("gif_width", 720), meta.get("gif_fps", 12)
    _gif(film, img / "build-film.gif", gif_w, gif_fps, colors=144)
    while (img / "build-film.gif").stat().st_size > 6_000_000 and gif_w > 400:
        gif_w, gif_fps = gif_w - 80, max(8, gif_fps - 1)
        _gif(film, img / "build-film.gif", gif_w, gif_fps, colors=128)
    th = meta.get("thumbnail", {})
    _gif(film, img / "thumbnail.gif", th.get("width", 480), th.get("fps", 12), th.get("start", 0),
         th.get("seconds", 8), colors=128)

    # Reference.
    ref = out / "reference"
    _copy(ws / "inputs" / "prompt.md", ref / "prompt.md", ws)
    photos = sorted(p for p in (ws / "inputs").iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    for p in photos:
        _jpg(p, ref / "photos" / f"{p.stem}.jpg", 1280, 85)
    compares = [_jpg(ws / "docs" / f"compare-{v}.png", ref / f"compare-{v}.jpg", 1600).name
                for v in ("front", "iso", "rear") if (ws / "docs" / f"compare-{v}.png").exists()]
    (ref / "README.md").write_text(
        "# Reference\n\nWhat the CopperPilot agents were given: the prompt in [prompt.md](prompt.md) and the photos "
        f"below.\n\n{PHOTO_CREDIT}\n\n" + "\n".join(f"![{p.stem}](photos/{p.stem}.jpg)" for p in photos) + "\n")

    # Boilerplate.
    shutil.copy(TEMPLATE / "LICENSE", out / "LICENSE")
    (out / ".gitignore").write_text("*.kicad_prl\n*-backups/\nfp-info-cache\n~*.lck\n_autosave-*\n__pycache__/\n"
                                    ".DS_Store\n")
    it = out / ".github" / "ISSUE_TEMPLATE"
    it.mkdir(parents=True)
    (it / "design-review.yml").write_text((TEMPLATE / "design-review.yml").read_text().replace(
        "{BOARDS}", "\n".join(f"        - {b['name']} ({b['dir']}/{b['pro']})" for b in boards)))
    (it / "config.yml").write_text((TEMPLATE / "issue-config.yml").read_text())

    (out / "README.md").write_text(_readme(meta, list(specs.values()), gates, status, sets, fid, boards, reviews,
                                           runs, stills, compares, photos, film, sys_))
    leaks = _sh("grep", "-rIl", "-e", "/home/", "-e", "t3-d3f20bea", str(out), cwd=out) if _has_leaks(out) else ""
    if leaks:
        raise RuntimeError(f"absolute paths left in the export:\n{leaks}")
    words = _brand_words(ws, *(u["ws"] for u in units))
    if words:
        args = ["grep", "-rIil"] + [a for w in words for a in ("-e", w)] + [str(out)]
        hits = subprocess.run(args, capture_output=True, text=True).stdout.strip()
        if hits:
            raise RuntimeError(f"excluded brand names left in the export:\n{hits}")
    return out


def _has_leaks(out: Path) -> bool:
    return subprocess.run(["grep", "-rIlq", "-e", "/home/", "-e", "t3-d3f20bea", str(out)]).returncode == 0


def _readme(meta, specs, gates, status, sets, fid, boards, reviews, runs, stills, compares, photos, film,
            sys_=None) -> str:
    spec = specs[0]
    c = gates["counts"]
    p0 = sum(r.get("p0", 0) for r in reviews.values())
    p1 = sum(r.get("p1", 0) for r in reviews.values())
    p2 = sum(r.get("p2", 0) for r in reviews.values())
    ok = lambda gid: status.get(gid) in ("PASS", "WARN")  # noqa: E731
    badges = [
        _badge("Designed by", "CopperPilot", "b87333", "https://copperpilot.ai"),
        _badge("KiCad", "10", "314cb0"),
        _badge("Design gates", f"{c['PASS']} pass · {c['WARN']} warn · {c['FAIL'] + c['ERROR']} fail",
               "brightgreen" if gates["verdict"] == "PASS" else "red", "reviews/gates.md"),
        _badge("ERC / DRC", "0 errors" if ok("kicad.erc") and ok("kicad.drc") else "errors",
               "brightgreen" if ok("kicad.erc") and ok("kicad.drc") else "red", "reviews/kicad"),
        _badge("Review", f"{p0} P0 · {p1} P1 open", "yellow" if p0 == 0 and p1 else
               ("brightgreen" if p0 == 0 else "red"), "reviews"),
        _badge("Hardware", meta.get("hw_status", "not yet built"), "orange"),
        _badge("License", "CERN-OHL-S-2.0", "blue", "LICENSE"),
    ]
    L = [f'<p align="center"><img src="docs/images/build-film.gif" alt="{meta["title"]}: build film" '
         f'width="100%"></p>', "", f"# {meta['title']}", "", f"**{meta['tagline']}**", "", " ".join(badges), ""]
    L += ["> [!NOTE]",
          "> **Designed by [CopperPilot](https://copperpilot.ai).** CopperPilot's agents designed every board, "
          "schematic, layout and enclosure part in this repo from one prompt and a few reference photos, then "
          "checked them with the gates and reviews below. "
          + meta.get("human_note", "Nobody edited the design files by hand.")
          + f" **{meta.get('hw_status_long', 'It has not been fabricated or powered on yet.')}** "
          "Everything here is open for review: if you see something a senior engineer would flag, "
          "[open an issue](../../issues/new/choose).", ""]
    if meta.get("overview"):
        L += [meta["overview"].strip(), ""]

    # Status.
    L += ["## Status", "", "### Done", ""]
    # A warning on these still means the goal is met (DRC warnings, P1 findings, extended parts are listed below).
    done = [s for gid, s in DONE.items() if status.get(gid) == "PASS" or (gid in WARN_OK and status.get(gid) == "WARN")]
    if sys_ is not None and status.get("system.modules") == "PASS":
        done.append("System: every module passes, the modules' cables plug into real ports, and the power tree adds up")
    if fid:
        done.append(f"Independent judge (compares renders to the reference photos): **{fid.get('overall_score')}/10**"
                    f" ([notes](reviews/judge.md))")
    L += [f"- [x] {s}" for s in done + meta.get("done", [])]
    L += ["", "### Pending", ""]
    pend = []
    for b in boards:
        r = reviews.get(b["id"], {})
        fs = [f for f in r.get("findings", []) if f.get("severity") in ("P0", "P1")]
        for f in fs:
            pend.append(f"**{f['severity']}, {b['name']}:** {f['title'].strip().rstrip('.')} "
                        f"([review](reviews/review-{b['id']}.md))")
    for label, g in sets:
        for r in g["results"]:
            if r["status"] in ("WARN", "FAIL", "ERROR") and not (r["id"] == "review.design" and r["status"] == "WARN"):
                msgs = [f["message"] for f in r["findings"] if f["severity"] in ("error", "warning")]
                if msgs:
                    where = f"{label}, gate" if len(sets) > 1 else "Gate"
                    pend.append(f"{where} `{r['id']}` {r['status'].lower()}: {msgs[0][:240].rstrip('.')}")
    pend += meta.get("pending", [])
    L += [f"- [ ] {s}" for s in pend]
    tail = ("Every P0 and P1 the reviews raised was fixed before release." if not (p0 or p1) else
            "The open P0/P1 findings above are still to do.")
    L += ["", f"{p0} P0 · {p1} P1 · {p2} P2 review findings open; the full reviews with evidence and suggested "
          f"fixes are in [reviews/](reviews). {tail}", ""]

    # Media.
    L += ["## Build film", "",
          f"[docs/build-film.mp4](docs/build-film.mp4) ({_duration(film):.0f} s, {_height(film)}p). Every part backs "
          "out along the direction it was fitted and goes back in assembly order, and every cable is drawn along its "
          "real route. Every frame is replayed against the 3D models (no part passes through another, the camera "
          "stays outside, the product stays in frame and faces you, no flicker), and a separate critic watches the "
          "film ([notes](reviews/film.md)).", ""]
    if stills:
        L += ["## Renders", ""]
        rows = [stills[i:i + 2] for i in range(0, len(stills), 2)]
        L += ["| | |", "|:---:|:---:|"]
        for row in rows:
            row = row + [("", "")] * (2 - len(row))
            L.append("| " + " | ".join(f"![{cap}](docs/images/{n})<br>*{cap}*" if n else "" for n, cap in row) + " |")
        L.append("")

    # Boards.
    L += ["## What's inside", ""]
    if meta.get("inside"):
        L += [meta["inside"].strip(), ""]
    L += ["| Board | Size | Layers | Parts | Tracks | Vias | KiCad project | Review |", "|---|---|---|---|---|---|---|---|"]
    for b in boards:
        r = reviews.get(b["id"], {})
        L.append(f"| {b['name']} | {b['size']} | {b['layers']} | {b['parts']} | {b['tracks']:,} | {b['vias']:,} | "
                 f"[`{b['dir']}/{b['pro']}`]({b['dir']}/{b['pro']}) | [{r.get('p0', 0)} P0 · {r.get('p1', 0)} P1]"
                 f"(reviews/review-{b['id']}.md) |")
    bought = {p.id: p for sp in specs for p in sp.purchased}
    if bought:
        L += ["", "**Bought parts** (modelled from their drawings; the assembly checks use these models):", ""]
        L += [f"- **{p.id.replace('_', ' ').capitalize()}**: {short_description(p.description)}" for p in bought.values()]
    L.append("")

    # Provenance.
    L += ["## How it was made", "",
          f"CopperPilot's agents worked from the prompt in [reference/prompt.md](reference/prompt.md) and "
          f"{len(photos)} reference photos ([reference/](reference)). The pipeline scopes the product into a "
          "written contract ([design/spec.yaml](design/spec.yaml)), designs the boards and the enclosure in "
          "parallel, integrates them, and only moves on when the gates pass. A separate review agent reads every "
          "board against the part datasheets, and a separate judge compares the result with the photos.", ""]
    if meta.get("process"):
        L += [meta["process"].strip(), ""]
    L += [f"- Pipeline wall clock: about **{runs['hours']:.0f} h** over {runs['launches']} launches "
          f"(pipeline {runs['first']} to {runs['last']}).", ""]
    if compares:
        L += ["**Reference vs build:**", ""] + [f"![{n}](reference/{n})" for n in compares] + [""]
    L += [f"<sub>{PHOTO_CREDIT}</sub>", ""]

    # Layout, fab, review.
    if sys_ is not None:
        L += ["## Repository layout", "", "```",
              "modules/<id>/      one folder per module, each with the layout below",
              "  hardware/        KiCad 10 projects, with every symbol, footprint and 3D model",
              "  case/out/        enclosure parts (STL); case/purchased/ bought parts used in the assembly checks",
              "  fab/             Gerbers, drill, BOM, CPL, schematic PDF and STEP; fab/mech/ enclosure STEP/STL",
              "  design/spec.yaml the module's design contract",
              "design/system.yaml how the modules connect: interfaces, power tree, cables",
              "reviews/           gate reports, design reviews, the judge's notes, KiCad ERC/DRC",
              "reference/         the prompt and the reference photos", "docs/              build film and renders",
              "```", ""]
    else:
        L += ["## Repository layout", "", "```",
              "hardware/          KiCad 10 projects (main board at the top, daughter boards in their own folders)",
              "  lcsc.*, rea_refs.*   symbols, footprints and 3D models for every part, so the project opens anywhere",
              "case/out/          enclosure parts (STL)", "case/purchased/    bought parts used in the assembly checks",
              "case/generate_case.py  the parametric enclosure source (uses CopperPilot's CAD helpers, not yet public)",
              "fab/               Gerbers, drill, BOM, CPL, schematic PDF and STEP for each board; fab/mech/ enclosure STEP/STL",
              "design/spec.yaml   the design contract the agents wrote and the gates check",
              "reviews/           gate report, design reviews, the judge's notes, KiCad ERC/DRC",
              "reference/         the prompt and the reference photos",
              "docs/              build film and renders", "```", ""]
    L += ["## Manufacture", "",
          f"Every board targets **JLCPCB** standard PCB + assembly ({spec.fab.thickness_mm} mm FR-4); every part has an "
          "LCSC number. Per board: upload `*-gerbers.zip`, then `*-bom.csv` and `*-cpl.csv` for assembly, and check "
          "the part rotations in JLCPCB's preview before ordering.", ""]
    if meta.get("manufacture"):
        L += [meta["manufacture"].strip(), ""]
    L += ["> [!WARNING]", "> This design has not been built yet. Fix or accept the open review findings above before "
          "you order boards, and expect a first revision to need changes.", ""]
    L += ["## Review this design", "",
          "Hardware gets better with more eyes on it. We'd like to hear what you'd flag:", "",
          "- **Open an issue** ([design review template](../../issues/new/choose)) for a wrong pin, a missing part, a "
          "tight clearance, a part you'd swap, or a P1 above you disagree with.",
          "- **Send a pull request** with a fix. Say which board and which reference designators it touches.",
          "- **Build one** and tell us how it went: photos, bring-up notes and failures are all welcome.", "",
          "Start with [reviews/](reviews): every finding has its evidence and a suggested fix.", ""]
    L += ["## License", "",
          "[CERN-OHL-S-2.0](LICENSE). You may use, study, modify, make and sell products from this design; "
          "modified versions must be shared under the same licence.", "",
          "Bought-part names and the Raspberry Pi Compute Module are named only to say what fits; all trademarks "
          "belong to their owners." if any("Compute Module" in sp.electrical.mcu for sp in specs) else
          "Part and product names are used only to say what fits; all trademarks belong to their owners.", "",
          '<p align="center"><a href="https://copperpilot.ai"><b>Designed by CopperPilot</b></a>: we accelerate '
          "hardware design.<br><sub>More open designs: "
          '<a href="https://github.com/CopperPilot">github.com/CopperPilot</a></sub></p>', ""]
    return "\n".join(L)
