"""Package one finished run for documentation: prompt, input photos, comparisons, renders, build video
(+ an inline GIF preview), metrics and gate verdicts. Used for PRs, READMEs and the experiment log."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from PIL import Image

from .spec import load_spec


def _gif(video: Path, out: Path, width: int = 480, fps: int = 10, max_s: float = 40.0) -> Path | None:
    try:
        import imageio.v2 as imageio
        import imageio.v3 as iio
    except ImportError:
        return None
    meta = iio.immeta(video)
    src_fps = float(meta.get("fps", 30) or 30)
    step = max(1, int(round(src_fps / fps)))
    frames = []
    for i, frame in enumerate(iio.imiter(video)):
        if i % step:
            continue
        if len(frames) >= fps * max_s:
            break
        im = Image.fromarray(frame)
        im = im.resize((width, int(im.height * width / im.width)))
        frames.append(im.convert("P", palette=Image.ADAPTIVE, colors=128))
    if not frames:
        return None
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=int(1000 / fps), loop=0, optimize=True)
    imageio  # noqa: B018 - keep import for older imageio installs
    return out


def make(workspace: str | Path, dest: str | Path, title: str | None = None) -> Path:
    ws, dest = Path(workspace).resolve(), Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "inputs").mkdir(exist_ok=True)
    from . import system as S

    is_system = not (ws / "rea" / "spec.yaml").exists() and (ws / S.SYSTEM_PATH).exists()
    spec = None if is_system else load_spec(ws)
    sys_ = S.load_system(ws) if is_system else None
    prompt = (ws / "inputs" / "prompt.md").read_text().strip()
    inputs = sorted(p for p in (ws / "inputs").iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    for p in inputs:
        im = Image.open(p).convert("RGB")
        im.thumbnail((640, 640))
        im.save(dest / "inputs" / (p.stem + ".jpg"), quality=85)
    for name in ("compare-front.png", "compare-iso.png", "compare-rear.png", "render-front.png", "render-rear.png",
                 "render-iso.png", "render-exploded.png", "render-left.png", "render-right.png", "render-inside.png",
                 "render-inside-under.png", "render-actuators.png", "render-ports.png"):
        src = ws / "docs" / name
        if src.exists():
            im = Image.open(src).convert("RGB")
            im.thumbnail((1100, 1100))
            im.save(dest / (Path(name).stem + ".jpg"), quality=86)
    video = ws / "docs" / "build-video.mp4"
    gif = None
    if video.exists():
        _copy_video(video, dest / "build-video.mp4")
        gif = _gif(video, dest / "build-video.gif")
    runs = sorted(p for p in (ws / "rea" / "runs").glob("2*") if (p / "metrics.json").exists())
    metrics = json.loads((runs[-1] / "metrics.json").read_text()) if runs else {}
    gates = {}
    gp = ws / "build" / "rea" / "gates.json"
    if gp.exists():
        g = json.loads(gp.read_text())
        gates = {"verdict": g["verdict"], "counts": g["counts"], "results": {r["id"]: r["status"] for r in g["results"]}}
    fid = {}
    if (ws / "rea" / "fidelity.json").exists():
        fid = json.loads((ws / "rea" / "fidelity.json").read_text())
    stages = metrics.get("stages", {})
    product = sys_.product if sys_ is not None else spec.product
    lines = [f"# {title or product.name}", "", f"> {prompt}", "", "## Inputs", ""]
    lines += [" ".join(f"![{p.stem}](inputs/{p.stem}.jpg)" for p in inputs), ""]
    if (dest / "compare-iso.jpg").exists() or (dest / "compare-front.jpg").exists():
        lines += ["## Input vs build", ""]
        for n in ("compare-front", "compare-iso", "compare-rear"):
            if (dest / f"{n}.jpg").exists():
                lines.append(f"![{n}]({n}.jpg)")
        lines.append("")
    if gif:
        lines += ["## Build video", "", "![build video](build-video.gif)", "",
                  "Full resolution: [build-video.mp4](build-video.mp4). Parts move in the assembly order and "
                  "along the insertion paths that the collision gates verified.", ""]
    if (dest / "render-exploded.jpg").exists():
        lines += ["| Front | Rear | Exploded |", "|---|---|---|",
                  "| ![](render-front.jpg) | ![](render-rear.jpg) | ![](render-exploded.jpg) |", ""]
    # The cinema stills lift the deck (or the bottom cover) away instead of hiding every shell (v98).
    cine = (Path(ws) / "rea" / "video.yaml").exists() and "cinema" in (Path(ws) / "rea" / "video.yaml").read_text()
    extra = [(n, t) for n, t in (("render-left.jpg", "Left side"), ("render-right.jpg", "Right side"),
                                 ("render-inside.jpg", "Inside (deck lifted away, every cable)" if cine
                                  else "Inside (shells hidden, every cable)"),
                                 ("render-inside-under.jpg", "Inside from below (bottom cover lifted away)" if cine
                                  else "Inside from below"))
             if (dest / n).exists()]
    if extra:
        lines += ["| " + " | ".join(t for _, t in extra) + " |", "|" + "---|" * len(extra),
                "| " + " | ".join(f"![]({n})" for n, _ in extra) + " |", ""]
    if (dest / "render-actuators.jpg").exists():
        lines += ["**Actuators** (each button / crown / window next to the part it works, checked against the KiCad 3D "
                "model of that part):", "", "![](render-actuators.jpg)", ""]
    lines += ["## Run", "",
              f"- Pipeline {metrics.get('pipeline', '?')}, label `{metrics.get('label', '')}`, agent "
              f"`{metrics.get('config', {}).get('agent', '?')}`, status **{metrics.get('status', '?')}**, "
              f"wall clock **{round(metrics.get('elapsed_s', 0) / 60, 1)} min**, zero human messages."]
    for name in ("scope", "electrical", "mechanical", "integration", "package", "judge", "final"):
        s = stages.get(name)
        if s:
            lines.append(f"  - {name}: {round(s.get('seconds', 0) / 60, 1)} min, {s.get('agent_turns', 0)} agent turns, "
                         f"verdict {s.get('verdict', '?')}")
    if gates:
        lines.append(f"- Gates: **{gates['verdict']}** {gates['counts']}")
    if fid:
        lines.append(f"- Independent fidelity judge: **{fid.get('overall_score')}/10** (form {fid.get('form_score')}); "
                     f"top differences: " + "; ".join(fid.get("top_differences", [])[:3]))
    if sys_ is not None:
        lines += _system_section(ws, dest, sys_)
        (dest / "README.md").write_text("\n".join(lines) + "\n")
        (dest / "run.json").write_text(json.dumps({"metrics": metrics, "gates": gates, "fidelity": fid}, indent=1,
                                                  default=str))
        return dest
    lines += ["", "## Design summary", "", f"- {spec.product.summary}",
              f"- MCU: {spec.electrical.mcu}", f"- Power: {spec.electrical.power}",
              f"- Board: {spec.board.width_mm} x {spec.board.height_mm} mm, {spec.fab.layers} layers, {spec.fab.profile}",
              f"- Envelope: {spec.envelope.width_mm} x {spec.envelope.height_mm} x {spec.envelope.depth_mm} mm"]
    for d in spec.decisions[:6]:
        lines.append(f"- Decision: {d.question} -> {d.choice}")
    (dest / "README.md").write_text("\n".join(lines) + "\n")
    (dest / "run.json").write_text(json.dumps({"metrics": metrics, "gates": gates, "fidelity": fid}, indent=1, default=str))
    return dest


def _system_section(ws: Path, dest: Path, sys_) -> list[str]:
    """Per-module verdicts, judge scores and renders, plus the power tree and the inter-module cables."""
    from . import system as S

    res = S.module_results(ws, sys_)
    (dest / "modules").mkdir(exist_ok=True)
    out = ["", "## Modules", "", "| Module | Verdict | Judge | Gates | Render |", "|---|---|---|---|---|"]
    shots = []
    for m in sys_.modules:
        r = res.get(m.id, {})
        img = ""
        if m.kind == "build":
            for name in ("render-iso", "render-actuators"):
                src = ws / "modules" / m.id / "docs" / f"{name}.png"
                if src.exists():
                    im = Image.open(src).convert("RGB")
                    im.thumbnail((900, 900))
                    im.save(dest / "modules" / f"{m.id}-{name}.jpg", quality=85)
            if (dest / "modules" / f"{m.id}-render-iso.jpg").exists():
                img = f"![{m.id}](modules/{m.id}-render-iso.jpg)"
            if (dest / "modules" / f"{m.id}-render-actuators.jpg").exists():
                shots.append((m.name, f"modules/{m.id}-render-actuators.jpg"))
        out.append(f"| **{m.name}** (`{m.id}`, {m.kind}) | {r.get('verdict', 'n/a')} | {r.get('fidelity', '')} | "
                   f"{r.get('counts', '')} | {img} |")
    if shots:
        out += ["", "**Actuators per module** (checked against the KiCad 3D model of each part):", ""]
        for name, path in shots:
            out += [f"*{name}*", "", f"![]({path})", ""]
    out += ["", "## Power and cables", "", f"- Source: {sys_.power.source}"]
    for rail in sys_.power.rails:
        out.append(f"- {rail.name}: {rail.voltage_v} V up to {rail.max_current_a} A, {rail.from_module} -> "
                   f"{', '.join(rail.to_modules)}")
    for c in getattr(sys_, "cables", []):
        out.append(f"- Cable `{c.id}`: {c.kind}, {c.a.module} -> {c.b.module}, {c.length_mm / 1000:.1f} m")
    return out


MAX_VIDEO_BYTES = 10_000_000


def _copy_video(src: Path, dst: Path) -> None:
    """Copy the build video, re-encoding it (720p, CRF 30) if it is too large to commit."""
    import subprocess

    if src.stat().st_size <= MAX_VIDEO_BYTES:
        shutil.copy(src, dst)
        return
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vf", "scale=1280:-2", "-c:v", "libx264",
                        "-crf", "30", "-preset", "slow", "-pix_fmt", "yuv420p", "-an", str(dst)], check=False)
    if r.returncode != 0:
        shutil.copy(src, dst)
