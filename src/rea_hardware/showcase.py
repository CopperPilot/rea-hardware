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
    spec = load_spec(ws)
    prompt = (ws / "inputs" / "prompt.md").read_text().strip()
    inputs = sorted(p for p in (ws / "inputs").iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    for p in inputs:
        im = Image.open(p).convert("RGB")
        im.thumbnail((640, 640))
        im.save(dest / "inputs" / (p.stem + ".jpg"), quality=85)
    for name in ("compare-front.png", "compare-iso.png", "compare-rear.png", "render-front.png", "render-rear.png",
                 "render-iso.png", "render-exploded.png", "render-left.png", "render-right.png", "render-inside.png",
                 "render-inside-under.png", "render-actuators.png"):
        src = ws / "docs" / name
        if src.exists():
            im = Image.open(src).convert("RGB")
            im.thumbnail((1100, 1100))
            im.save(dest / (Path(name).stem + ".jpg"), quality=86)
    video = ws / "docs" / "build-video.mp4"
    gif = None
    if video.exists():
        shutil.copy(video, dest / "build-video.mp4")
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
    lines = [f"# {title or spec.product.name}", "", f"> {prompt}", "", "## Inputs", ""]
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
    extra = [(n, t) for n, t in (("render-left.jpg", "Left side"), ("render-right.jpg", "Right side"),
                                 ("render-inside.jpg", "Inside (shells hidden, every cable)"),
                                 ("render-inside-under.jpg", "Inside from below"))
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
    lines += ["", "## Design summary", "", f"- {spec.product.summary}",
              f"- MCU: {spec.electrical.mcu}", f"- Power: {spec.electrical.power}",
              f"- Board: {spec.board.width_mm} x {spec.board.height_mm} mm, {spec.fab.layers} layers, {spec.fab.profile}",
              f"- Envelope: {spec.envelope.width_mm} x {spec.envelope.height_mm} x {spec.envelope.depth_mm} mm"]
    for d in spec.decisions[:6]:
        lines.append(f"- Decision: {d.question} -> {d.choice}")
    (dest / "README.md").write_text("\n".join(lines) + "\n")
    (dest / "run.json").write_text(json.dumps({"metrics": metrics, "gates": gates, "fidelity": fid}, indent=1, default=str))
    return dest
