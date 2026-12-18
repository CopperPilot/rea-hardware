"""The build pipeline: photos + prompt -> gated design repo + build video, with per-stage metrics.

    scope (1 agent) -> [electrical || mechanical] (2 agents, contract = rea/spec.yaml)
      -> integration (real KiCad PCBA vs enclosure) -> package (deterministic: fab, renders, video)
      -> judge (independent agent vs the input photos) -> final gates + pytest + commit

Every agent phase ends only when its deterministic gates pass (or its fix budget runs out).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from importlib import resources
from pathlib import Path
from string import Template

import yaml

from . import gates as G
from .acp import AgentSession, TaskResult
from .scaffold import create_kicad_project, init_workspace
from .spec import load_spec, validate_file

PROMPTS = resources.files("rea_hardware") / "prompts"
REVIEW_TURN_S = 45 * 60  # longest design-review fix turn before it is cut and continued fresh
SYSTEM_FIX_ROUNDS = 3  # system gates + system judge fix rounds (v112)
FIX_TURN_S = 45 * 60  # longest gate-fix turn (laptop i9: an uncapped fix turn ran 100 min)
DESIGN_TURN_S = 90 * 60  # longest first design turn of a stage (real board designs took up to ~60 min)
AGENT_DEAD_TURNS = 3  # turns in a row the agent never started before the build stops (v152)
FIT_GATES = ["integration.assembly", "integration.containment"]  # a build video is only made of a design that passes these
SCH_GATES = ["schematic.plan", "schematic.drawing", "kicad.erc", "sourcing.bom"]  # what the schematic turn is held to
PIPELINE_VERSION = "v231"  # bump with every frozen pipeline change (see EXPERIMENTS.md)


def _gates_child(ws: Path, stages, only, board) -> dict:
    return G.run_gates(ws, stages, only, False, True, board)


def run_gates_isolated(ws: Path, stages=None, only=None, board=None) -> dict:
    """Run gates in a fresh spawned process and return its report. Until v103 the orchestrator ran them in its own
    process: meshes, OCP shapes and caches were never handed back, and after 8 h the laptop's orchestrator held 7 GB,
    sat at 95 % memory pressure under its 6 GB MemoryHigh, and pushed the user session past systemd-oomd's limit,
    which killed the camera build (2-3 Nov). A spawned child gives all of it back when it exits."""
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(max_workers=1, mp_context=mp.get_context("spawn")) as pool:
        return pool.submit(_gates_child, Path(ws), stages, only, board).result()
def _system_film(ws: Path, films: list[str]) -> None:
    from . import render
    from . import system as S

    seg = render.system_render(Path(ws), S.load_system(Path(ws)))
    S.concat_videos([Path(f) for f in films] + [Path(seg["segment"])], Path(ws) / "docs" / "build-video.mp4")


FILM_ROUNDS = 3  # film critic rounds: look, change rea/film.yaml, re-render


def _render_film(ws: Path) -> None:
    from . import render

    render.stills(Path(ws))
    render.build_video(Path(ws))


def _film_material(ws: Path, out_dir: Path) -> tuple[dict, list[str]]:
    from . import film

    rep = film.check(Path(ws))
    return rep, [str(p) for p in film.critic_sheets(Path(ws), Path(out_dir))]


def run_isolated(fn, *args):
    """``fn(*args)`` in a fresh spawned process. Desktop i18 (3 Nov, 21:33): the system render ran inside an
    orchestrator that had already built three modules in-process (4 GB of its 6 GB MemoryHigh); the render pushed
    the user slice's memory pressure past systemd-oomd's 50 % and the build was killed. A child gives it all back."""
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(max_workers=1, mp_context=mp.get_context("spawn")) as pool:
        return pool.submit(fn, *args).result()


# integration.assembly since v118: laptop i12's judge revision put a part 0.39 mm into the CM5 module, the board agent
# was never held to the assembly, and the build ended FAIL on it.
BOARD_FIT_GATES = ["integration.ports", "integration.mating", "integration.actuators", "integration.band",
                   "integration.assembly"]
BLOCKER_ROUNDS = 2  # PCB-side integration hand-offs (each: board fix, then one case pass)


@dataclass
class BuildConfig:
    workspace: Path
    images: list[Path] = field(default_factory=list)
    prompt: str = ""
    agent: str = "copper-pilot"
    mech_agent: str | None = None
    judge_agent: str | None = None
    fab: str = "jlcpcb"
    effort: str = "auto"
    parallel: bool = True
    scope_rounds: int = 3
    fix_rounds: int = 5
    integrate_rounds: int = 3
    judge: bool = True
    fidelity_rounds: int = 2
    video: bool = True
    echo: bool = False
    stop_after: str | None = None  # scope | parallel | integration | package
    label: str = ""
    brand_denylist: list[str] = field(default_factory=list)
    video_style: str = "classic"  # classic | line (examples/<name>/example.yaml: video_style)
    # v150: "internal" = a board that mounts bare inside a larger product (scooter BMS/VCU/charge port): no look-alike
    # judge (the reference photos never show it), judged on fit instead (board.fit against envelope_mm)
    mount: str = "product"
    envelope_mm: list[float] = field(default_factory=list)  # [length, width] of the space the board must fit
    resume: bool = False
    review: bool = True  # CopperPilot validate design review per board after its gates pass
    review_rounds: int = 3  # P1s are fixed too (owner, 2 Nov): one more round than the P0-only loop had
    owner_feedback: str = ""  # resumed build: owner changes routed like judge items (scope, then boards + enclosure)
    fresh_budget: bool = False  # v169: a resumed build whose loops start again with all their turns (FixBudget)
    # v153: the schematic is planned in blocks, drawn and looked at by a reviewer before the PCB turn starts
    schematic_fix_rounds: int = 2  # gate-fix turns in the schematic phase
    schematic_review_rounds: int = 2  # drawing-review rounds whose P0/P1 findings go back to the board's agent
    quote: bool = True  # v154: a line-by-line manufacturing estimate for 5 units, reviewed by the agent against the web
    autoroute: bool = True  # v141: FreeRouting runs before an electrical fix turn when a board has many open connections
    autoroute_runs: int = 2  # per board per build: a second pass after the agent moved parts; never a loop


class AgentUnavailable(RuntimeError):
    """The agent cannot be reached (login expired, service refusing): the build stops where it is, to be resumed."""


def _never_ran(r) -> bool:
    """The turn was refused before the agent did anything: an error, no tool call, back within seconds. A usage limit
    is not this (it has its own handling), and neither is a turn that worked and then timed out or died."""
    err = (getattr(r, "error", None) or "").lower()
    return bool(err) and "usage" not in err and not (getattr(r, "tool_calls", 0) or 0) and (getattr(r, "seconds", 0) or 0) < 30


def _usage_stop(r) -> bool:
    """The turn was cut by the CopperPilot usage limit: it is not one of the loop's turns, the run stops here."""
    return bool(getattr(r, "error", None)) and "usage" in (r.error or "").lower()


RATCHET_SLACK = 2  # v179: high-speed nets a turn may lose (re-routing in progress) before the board is restored
NO_GAIN_TURNS = 3  # v169: a design loop ends after this many fix turns in a row that make its gate results no better


class FixBudget:
    """The agent turns each design loop of this build has used, kept in the workspace (`rea/fix_budget.json`) so a
    resumed run carries on with what is left of a loop instead of starting it again (v169).

    4G phone y8s9479gqh42 on Builder (v168, 3-4 Dec): 18 runs in 23 h, each cut by the usage limit and resumed. A
    resume skipped a stage only when its gates passed, so every run gave electrical and mechanical a new design turn
    and five new fix rounds: mechanical redid its 5-6 rounds 18 times, ending on the same two gates, and electrical
    never ran out of rounds inside one usage window, so the run never went on to integration and the final checks.

    A loop that ended (it passed, ran out of turns or stalled) is not run again on a resume while it still fails;
    a loop that ended passing and fails now (another stage changed its work) gets a new budget. Owner changes
    (`--owner-feedback`), `--fresh-budget` and a new build start every loop afresh."""

    FILE = "rea/fix_budget.json"

    def __init__(self, ws: Path) -> None:
        self.path = ws / self.FILE

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        tmp.replace(self.path)

    def reset(self) -> None:
        self.path.unlink(missing_ok=True)

    def entry(self, key: str) -> dict:
        e = self.load().get(key)
        return e if isinstance(e, dict) else {}

    def use(self, key: str) -> None:
        data = self.load()
        e = data.setdefault(key, {"turns": 0, "ended": None})
        e["turns"] = int(e.get("turns") or 0) + 1
        self._save(data)

    def end(self, key: str, verdict: str) -> None:
        data = self.load()
        data.setdefault(key, {"turns": 0})["ended"] = verdict
        self._save(data)

    def no_gain(self, key: str, report: dict) -> int:
        """Record a fix turn's gate result; the number of fix turns in a row (across runs) that beat neither the fewest
        failing gates nor the fewest errors this loop has had."""
        fails = sum(1 for r in report.get("results", []) if r.get("status") in ("FAIL", "ERROR"))
        errs = sum(sum(1 for f in r.get("findings", []) if f.get("severity") == "error") for r in report.get("results", []))
        # v176: high-speed nets routed (board.routing_plan) are progress too. While the plan's critical step is open,
        # every newly routed net adds length/skew findings, so the error count rises as the routing advances.
        routed = sum(int(v) for r in report.get("results", []) for k, v in (r.get("metrics") or {}).items()
                     if k.startswith("hs_routed:") and isinstance(v, int | float))
        data = self.load()
        e = data.setdefault(key, {"turns": 0, "ended": None})
        best = e.get("best")
        if best is not None and len(best) < 3:
            best = [*best, 0]
        gain = best is None or fails < best[0] or errs < best[1] or routed > best[2]
        e["best"] = [fails, errs, routed] if best is None else [min(fails, best[0]), min(errs, best[1]),
                                                               max(routed, best[2])]
        e["no_gain"] = 0 if gain else int(e.get("no_gain") or 0) + 1
        self._save(data)
        return e["no_gain"]

    def left(self, key: str, total: int) -> int:
        """Turns this loop may still take (`total`: its first turn plus its fix rounds)."""
        e = self.entry(key)
        if e.get("ended"):
            return 0
        return max(0, total - int(e.get("turns") or 0))

    def spent(self, key: str, total: int) -> bool:
        """This loop has had its turns and ended (or used them all) without passing: do not run it again. One that
        ended passing and fails now starts again with a new budget."""
        e = self.entry(key)
        if not e:
            return False
        if e.get("ended") == "PASS":
            data = self.load()
            data.pop(key, None)
            self._save(data)
            return False
        return self.left(key, total) == 0


class Recorder:
    def __init__(self, run_dir: Path, cfg: BuildConfig):
        self.run_dir = run_dir
        self.dead_turns = 0
        run_dir.mkdir(parents=True, exist_ok=True)
        self.t0 = time.time()
        self.metrics: dict = {
            "pipeline": PIPELINE_VERSION, "label": cfg.label, "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "config": {k: (str(v) if isinstance(v, Path) else v) for k, v in asdict(cfg).items() if k not in ("images",)},
            "stages": {}, "status": "running",
        }
        self.metrics["config"]["images"] = [str(p) for p in cfg.images]
        self.flush()

    def event(self, stage: str, kind: str, **data) -> None:
        rec = {"t": round(time.time() - self.t0, 1), "stage": stage, "kind": kind, **data}
        with open(self.run_dir / "events.jsonl", "a") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        print(f"[{rec['t']:>7.1f}s] {stage:12} {kind} {json.dumps(data, default=str)[:300]}", flush=True)

    def stage(self, name: str) -> dict:
        return self.metrics["stages"].setdefault(name, {"rounds": [], "agent_turns": 0, "tool_calls": 0, "tokens": 0})

    def agent_result(self, stage: str, r: TaskResult) -> None:
        s = self.stage(stage)
        s["agent_turns"] += 1
        s["tool_calls"] += r.tool_calls
        s["tokens"] += r.tokens
        # what CopperPilot billed (CopperPilot tokens; 0 from an older copper-pilot-cli or another agent)
        for key, value in (("billed_input_tokens", r.billed_input_tokens), ("billed_output_tokens", r.billed_output_tokens),
                           ("billed_reports", r.billed_reports)):
            s[key] = s.get(key, 0) + value
        s.setdefault("agent_seconds", 0.0)
        s["agent_seconds"] = round(s["agent_seconds"] + r.seconds, 1)
        s["effort"] = r.effort
        if r.error:
            s.setdefault("errors", []).append(r.error[:300])
        self.event(stage, "agent_done", seconds=r.seconds, tools=r.tool_calls, stop=r.stop_reason, error=r.error)
        self.flush()
        # Pendant on Builder (18 Nov): the login was revoked mid-build, every turn came back in 0.2 s with "Your
        # session has expired", and each one was counted as a fix round. In 8 minutes the electrical, enclosure and
        # integration loops ran out of rounds with nothing changed, and the build went on to package a board that sat
        # 15.6 mm inside the front shell. A turn that never ran is not a fix round: after a few in a row the build stops.
        self.dead_turns = self.dead_turns + 1 if _never_ran(r) else 0
        if self.dead_turns >= AGENT_DEAD_TURNS:
            raise AgentUnavailable((r.error or "")[:300])

    def gate_round(self, stage: str, report: dict) -> None:
        fails = [r["id"] for r in report["results"] if r["status"] in ("FAIL", "ERROR")]
        n_err = sum(sum(1 for f in r["findings"] if f["severity"] == "error") for r in report["results"])
        self.stage(stage)["rounds"].append({"t": round(time.time() - self.t0, 1), "verdict": report["verdict"],
                                            "failing": fails, "errors": n_err})
        self.event(stage, "gates", verdict=report["verdict"], failing=fails, errors=n_err)
        self.flush()

    def timed(self, stage: str):
        rec = self

        class _T:
            def __enter__(self):
                self.t = time.time()
                rec.event(stage, "start")
                rec.stage(stage)["start_s"] = round(self.t - rec.t0, 1)

            def __exit__(self, *exc):
                s = rec.stage(stage)
                s["seconds"] = round(time.time() - self.t, 1)
                rec.event(stage, "end", seconds=s["seconds"])
                rec.flush()

        return _T()

    def flush(self, **extra) -> None:
        self.metrics.update(extra)
        self.metrics["elapsed_s"] = round(time.time() - self.t0, 1)
        (self.run_dir / "metrics.json").write_text(json.dumps(self.metrics, indent=2, default=str))


def write_mount(ws: Path, mount: str, envelope_mm: list[float]) -> None:
    """rea/mount.yaml: how the board is mounted (v150). Removed for ordinary products so a re-used workspace is clean."""
    p = ws / "rea" / "mount.yaml"
    if mount == "internal":
        p.write_text(yaml.safe_dump({"mount": "internal", "envelope_mm": [float(x) for x in envelope_mm]}))
    elif p.exists():
        p.unlink()


def read_mount(ws: Path) -> dict:
    p = Path(ws) / "rea" / "mount.yaml"
    return (yaml.safe_load(p.read_text()) or {}) if p.exists() else {}


def _unconnected_stuck(seen: list[int]) -> bool:
    """A few unconnected items the agent cannot close: the same non-zero count two gate rounds running. Flip phone i1
    lid_board (14 Nov): 4 unconnected camera-rail nets (/CAM_1V2_EN, /CAM_AVDD_2V8) sat through 4 fix turns, below the
    10-item autoroute floor. The router keeps its result only if the board improves, so trying it is safe."""
    return len(seen) >= 2 and seen[-1] > 0 and seen[-1] == seen[-2]


def _nudge_ran(r) -> bool:
    """Did a nudge turn actually work? A clean finish did; so did one that ran tools and was then cut by the turn cap
    (mushak-bms i1, 13 Nov: three nudges ran ~47 min and 80+ tool calls each, timed out, and v147 read the timeout as
    "never ran", so 9 h passed with no edit). Only a turn refused at once ("A turn is already running") never ran."""
    return not r.error or (r.tool_calls or 0) > 0


def _design_digest(project) -> str:
    from .review import design_digest

    return design_digest(project)


def missing_runtime(video: bool = True) -> list[str]:
    """Modules a build needs before it starts: OCP for STEP alignment and CAD export, pyvista/imageio for renders."""
    import importlib.util

    need = ["OCP"] + (["pyvista", "imageio", "imageio_ffmpeg"] if video else [])
    return [m for m in need if importlib.util.find_spec(m) is None]


def _work_digest(ws: Path) -> str:
    """What a fix turn can change: hardware/, case/ and rea/ (sizes and mtimes; build output is not work).

    rea/runs/ is not work either: it is the build's own record (events.jsonl, metrics.json, every session's transcript),
    written during every turn. Until v160 it was hashed, so every turn looked like a change and the stall check never
    fired on a single-board product (Builder, 21-22 Nov: USB4 dock, band, watch, pendant ran 4-9 straight 45-min fix
    turns in .copperpilot/tmp/staging, the same gate errors each time, the .kicad_pcb untouched)."""
    import hashlib

    h = hashlib.sha256()
    runs = ws / "rea" / "runs"
    for top in ("hardware", "case", "rea"):
        for f in sorted((ws / top).rglob("*")) if (ws / top).exists() else []:
            if f.is_file() and runs not in f.parents:
                st = f.stat()
                h.update(f"{f.relative_to(ws)}:{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()



def _unpromoted_staging(ws: Path) -> list[str]:
    """Staged KiCad files newer than their hardware/ counterpart (or with no counterpart), with how much they hold.

    Flip phone, VR puck and RK3588 (10 Nov): agents built schematics in .copperpilot/tmp/**/candidate/hardware/
    for several 45-minute turns and never copied them back. The puck's 29-symbol schematic passed ERC while
    hardware/ held an empty sheet, and every gate kept reporting "missing from PCB". The fix prompt names them."""
    import re

    out = []
    tmp = ws / ".copperpilot" / "tmp"
    if not tmp.exists():
        return out
    for f in sorted(tmp.rglob("candidate/hardware/**/*.kicad_*")):
        if f.suffix not in (".kicad_sch", ".kicad_pcb") or _archived_candidate(tmp, f):
            continue
        rel = Path(*f.parts[f.parts.index("candidate") + 1:])
        live = ws / rel
        if live.exists() and live.stat().st_mtime >= f.stat().st_mtime:
            continue
        text = f.read_text(errors="ignore")
        n = len(re.findall(r"\(lib_id ", text)) if f.suffix == ".kicad_sch" else len(re.findall(r"\n\s*\(footprint ", text))
        n_live = _live_items(live)
        what = "symbols" if f.suffix == ".kicad_sch" else "footprints"
        out.append(f"{f.relative_to(ws)} ({n} {what}) is newer than {rel} ({n_live} {what})")
    return out


def _cut_unit(ws: Path, board: str | None = None) -> dict | None:
    """The staging copy a cut-off turn left unfinished: the newest folder under .copperpilot/tmp whose candidate/
    holds edits to this board's schematic sheets or PCB that hardware/ does not have yet (newer and different).

    v167, Builder 9thx3trpa8gc (RC car, 24 Nov) and pvkgz3rt437x (USB4 dock, 23 Nov): each 45-minute turn, and each turn
    cut by the 64 MiB stream budget, began a new staging copy of hardware/ (op_review_fixes_sch, op-main-review-fixes,
    op-arch-fix-r7; clean_route, fix_routing, fix_route) and redid the same fix from the start, so no turn ever finished
    a unit. The copies were unfinished, not unpromoted: the RC car's last one had 4 DRC errors and 19 unconnected
    items where hardware/ had none, so copying it back would have made the board worse."""
    tmp = ws / ".copperpilot" / "tmp"
    if not tmp.exists():
        return None
    dirs: set[Path] | None = None
    try:
        from . import kicad

        spec = load_spec(ws)
        projects = kicad.find_projects(ws, spec.product.slug, [b.id for b in spec.sub_boards])
        dirs = {pr.pro.parent for k, pr in projects.items() if not board or k == board}
    except Exception:  # noqa: BLE001 - without the spec, any board's files count
        pass
    ops: dict[Path, list[tuple[float, str]]] = {}
    for f in tmp.rglob("candidate/hardware/**/*.kicad_*"):
        if f.suffix not in (".kicad_sch", ".kicad_pcb") or not f.is_file() or _archived_candidate(tmp, f):
            continue
        i = f.parts.index("candidate")
        live = ws / Path(*f.parts[i + 1:])
        if dirs is not None and live.parent not in dirs:
            continue
        mtime = f.stat().st_mtime
        if live.exists() and (live.stat().st_mtime >= mtime or live.read_bytes() == f.read_bytes()):
            continue
        ops.setdefault(Path(*f.parts[:i]), []).append((mtime, str(live.relative_to(ws))))
    if not ops:
        return None
    op, files = max(ops.items(), key=lambda kv: max(t for t, _ in kv[1]))
    return {"op": str(op.relative_to(ws)), "files": sorted(x for _, x in files), "t": max(t for t, _ in files)}


def _cut_unit_note(unit: dict | None) -> str:
    """The prompt line that sends a continuing session back into the cut-off staging copy ("" if there is none)."""
    if not unit:
        return ""
    files = ", ".join(unit["files"][:6]) + (f" and {len(unit['files']) - 6} more" if len(unit["files"]) > 6 else "")
    when = time.strftime("%H:%M UTC", time.gmtime(unit["t"]))
    return (f"The previous turn ended before its staging copy reached hardware/: `{unit['op']}/candidate/` holds "
            f"unfinished edits to {files} (last written {when}) that hardware/ does not have. Continue in that staging copy: do "
            "not start a new one from hardware/, which throws those edits away (earlier builds began a new copy every "
            "turn and never finished a fix). Finish the change there, check it, and copy it into hardware/ as soon as "
            "it is no worse than hardware/; the gates and the design review read hardware/ only, and this turn is cut "
            "at 45 minutes too.\n\n")

def _kicad_items(path: Path) -> int:
    """Symbols in a schematic, footprints in a board: how much a KiCad file holds."""
    import re

    try:
        text = path.read_text(errors="ignore")
    except OSError:
        return 0
    return len(re.findall(r"\(lib_id ", text)) if path.suffix == ".kicad_sch" else len(re.findall(r"\n\s*\(footprint ", text))


def _schematic_items(sch: Path) -> int:
    """Symbols in a schematic and every sheet under it. A hierarchical root holds only sheet blocks: counting its own
    symbols called a drawn 125-part board empty and ended the build (v157, Builder pv7z9anybsvc, 21 Nov)."""
    import re

    seen: set[Path] = set()
    todo, n = [Path(sch)], 0
    while todo:
        f = todo.pop()
        key = f.resolve()
        if key in seen or not f.is_file():
            continue
        seen.add(key)
        n += _kicad_items(f)
        try:
            text = f.read_text(errors="ignore")
        except OSError:
            continue
        todo += [f.parent / name for name in re.findall(r'\(property\s+"Sheet ?[Ff]ile"\s+"([^"]+)"', text)]
    return n


_ARCHIVED = re.compile(r"(archive|^stale|^old[-_]|backup)", re.I)


def _archived_candidate(tmp: Path, f: Path) -> bool:
    """A staged copy kept as a backup, not work in progress: a folder on its way from .copperpilot/tmp to candidate/
    named like an archive (.copperpilot-archive, stale-*, old-*, *backup*). Builder 9thx3trpa8gc (22 Nov): an agent
    parked old candidates in .copperpilot/tmp/lcsc_new_parts/.copperpilot-archive/stale-38x66/, and the promote copied
    one of them back over the live schematic after every turn (v161)."""
    try:
        parts = f.relative_to(tmp).parts
    except ValueError:
        return True
    upto = parts[:parts.index("candidate")] if "candidate" in parts else parts
    return any(_ARCHIVED.search(x) for x in upto)


def _live_items(path: Path) -> int:
    """How much a live KiCad file holds: a schematic counted with every sheet under it, a board by its footprints."""
    if not path.exists():
        return 0
    return _schematic_items(path) if path.suffix == ".kicad_sch" else _kicad_items(path)


def _has_sheets(path: Path) -> bool:
    try:
        return bool(re.search(r'\(property\s+"Sheet ?[Ff]ile"', path.read_text(errors="ignore")))
    except OSError:
        return False


def _balanced(path: Path) -> bool:
    """A file the agent was cut off in the middle of writing has unbalanced parentheses; KiCad refuses it."""
    try:
        text = path.read_text(errors="ignore")
    except OSError:
        return False
    return text.count("(") == text.count(")") and text.strip().endswith(")")


def _promote_staged(ws: Path, board: str | None = None) -> list[dict]:
    """Copy a staged schematic or board into hardware/ when it holds far more than the live one. Call it between turns.

    quantum-linux-kit-oss (16 Nov): after 4.5 h the electrical agents' schematics (214 KB and 294 KB) sat in
    .copperpilot/tmp/staging/*/candidate/ while hardware/ still held the empty 273-byte sheets. Every gate reads
    hardware/ only, so each round reported the same 15 and 19 errors, the stall check ended the stage, and the build went
    on to integration with two empty boards. The agent's own flow is stage, check, promote; the turn cap (90 / 45 min)
    ends it before the promote. Only the file at the same path in the board's own project is copied, only when the
    live file is empty or less than two thirds of it (so a hand-fixed live file is never overwritten by an older stage),
    the replaced file is kept in .copperpilot-archive/ and the copy is a git commit.

    v161 (Builder 9thx3trpa8gc, 22 Nov): a live schematic is counted with every sheet under it (a hierarchical root
    holds no symbol of its own), a staged copy older than the live file or parked in an archive folder is never
    copied, and neither is a staged hierarchical root (its sheets would not come with it)."""
    tmp = ws / ".copperpilot" / "tmp"
    if not tmp.exists():
        return []
    allowed: set[Path] | None = None
    try:
        from . import kicad

        spec = load_spec(ws)
        projects = kicad.find_projects(ws, spec.product.slug, [b.id for b in spec.sub_boards])
        if board:
            projects = {k: v for k, v in projects.items() if k == board}
        allowed = {f for pr in projects.values() for f in (pr.sch, pr.pcb)}
    except Exception:  # noqa: BLE001 - without the spec, only a named board is unknowable: promote nothing then
        if board:
            return []
    best: dict[Path, tuple[int, Path]] = {}
    for f in tmp.rglob("candidate/hardware/**/*.kicad_*"):
        if f.suffix not in (".kicad_sch", ".kicad_pcb") or not f.is_file() or _archived_candidate(tmp, f):
            continue
        live = ws / Path(*f.parts[f.parts.index("candidate") + 1:])
        if allowed is not None and live not in allowed:
            continue
        if live.exists() and live.stat().st_mtime >= f.stat().st_mtime:
            continue  # older than the live file: the agent has worked on hardware/ since (or restored it on purpose)
        if f.suffix == ".kicad_sch" and _has_sheets(f):
            continue  # a hierarchical root needs its sheets with it; copying the root alone breaks the design
        n = _kicad_items(f)
        if n > best.get(live, (0, f))[0]:
            best[live] = (n, f)
    out = []
    for live, (n, staged) in best.items():
        n_live = _live_items(live)
        if n < 5 or n_live * 3 > n * 2 or not _balanced(staged):
            continue
        archive = ws / ".copperpilot-archive" / ("promoted-" + time.strftime("%Y%m%d-%H%M%S"))
        if live.exists():
            archive.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(live, archive / live.name)
        live.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(staged, live)
        out.append({"file": str(live.relative_to(ws)), "staged": str(staged.relative_to(ws)), "items": n, "was": n_live})
    if out:
        _git_commit(ws, "rea: staged " + ", ".join(f"{o['file']} ({o['items']} items)" for o in out) + " copied into hardware/")
    return out


def _board_digest(ws: Path, board: str | None) -> str:
    """What a fix turn on one board can change: that board's KiCad project, or all work when no board is named.

    VR glasses i1 (10 Nov): left_rim and right_rim were fixed in parallel in one module workspace. The stall check
    hashed all of hardware/, so each rim's edits made the other look busy, and neither stopped. The left rim's PCB
    did not change from 09:36 to 15:20 (8 turns), and the right rim's from 11:11 (7 turns)."""
    if board:
        try:
            from . import kicad

            spec = load_spec(ws)
            projects = kicad.find_projects(ws, spec.product.slug, [b.id for b in spec.sub_boards])
            if board in projects:
                return _design_digest(projects[board])
        except Exception:  # noqa: BLE001 - fall back to the whole workspace
            pass
    return _work_digest(ws)


def _archive_scratch(ws: Path, board: str | None) -> list[str]:
    """Move stale CopperPilot scratch out of the agent's sight (nothing is deleted).

    Each fresh session re-read old staging boards, DRC reports and notes in .copperpilot/tmp and notes and trusted them
    (VR glasses: 3.1 GB, 427 items; flip phone: 715 MB). With a board named, only entries whose name mentions it move,
    because boards fixed in parallel share the folder."""
    moved = []
    dest = ws / ".copperpilot-archive" / time.strftime("%Y%m%d-%H%M%S")
    for sub in ("tmp", "notes"):
        src = ws / ".copperpilot" / sub
        if not src.exists():
            continue
        for f in sorted(src.iterdir()):
            if board and board.lower() not in f.name.lower():
                continue
            (dest / sub).mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(dest / sub / f.name))
            moved.append(f"{sub}/{f.name}")
    return moved


def _render(name: str, **kw) -> str:
    common = Template((PROMPTS / "common.md").read_text()).safe_substitute(**kw)
    body = Template((PROMPTS / f"{name}.md").read_text()).safe_substitute(**kw)
    return body + "\n\n" + common


def _install_refs(rec, ws: Path) -> list[dict]:
    """Install the verified reference parts the locked spec needs (refs.auto_install) and log each one."""
    from .refs import auto_install

    out = auto_install(ws)
    for r in out:
        rec.event("scope", "reference_part", **r)
    return out


SKILLS = Path(__file__).parent / "data" / "skills"


def install_skills(ws: Path, rhw: str) -> list[str]:
    """Put rea-hardware's CopperPilot skills into the workspace (`.copperpilot/skills/<id>/`), with this build's
    rea-hw command filled in. v144: `length-tune` (serpentines from the gates' own targets); agents read the folder."""
    out = []
    for src in sorted(SKILLS.iterdir()) if SKILLS.is_dir() else []:
        if not (src / "SKILL.md").exists():
            continue
        dst = ws / ".copperpilot" / "skills" / src.name
        dst.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.is_file():
                text = f.read_text().replace("{rhw}", rhw)
                (dst / f.name).write_text(text)
                if f.suffix == ".sh":
                    (dst / f.name).chmod(0o755)
        out.append(src.name)
    return out


def _exclude_nested_repos(ws: Path) -> None:
    """Keep KiCad 10's local history (``<project>/.history/``, a git repository of its own) and any other nested
    repository out of the workspace commit: one made ``git add -A`` abort ("does not have a commit checked out"), and
    the flip phone's workspace went two days (9-11 Nov) without a commit."""
    info = ws / ".git" / "info"
    if not info.is_dir():
        return
    want = {".history/"}
    for g in ws.glob("**/.git"):
        rel = g.parent.relative_to(ws)
        if str(rel) != "." and len(rel.parts) <= 6:
            want.add(f"/{rel.as_posix()}/")
    ex = info / "exclude"
    have = set(ex.read_text().splitlines()) if ex.exists() else set()
    new = sorted(want - have)
    if new:
        with ex.open("a") as f:
            f.write("".join(x + "\n" for x in new))


def _git_commit(ws: Path, msg: str) -> None:
    """Commit the workspace; a failure is printed to the run log (laptop i7 had no commits at all for a day)."""
    with contextlib.suppress(OSError, ValueError):
        _exclude_nested_repos(ws)
    for attempt in range(2):
        add = subprocess.run(["git", "add", "-A"], cwd=ws, capture_output=True, text=True)
        com = subprocess.run(["git", "-c", "user.name=rea-hardware", "-c",
                              "user.email=rea-hardware@users.noreply.github.com", "commit", "-q", "-m", msg],
                             cwd=ws, capture_output=True, text=True)
        out = (add.stderr + com.stdout + com.stderr).strip()
        if com.returncode == 0 or "nothing to commit" in out:
            return
        if attempt == 0 and "index.lock" in out:
            time.sleep(5)  # an agent's git command was mid-flight
            continue
        print(f"[git] commit failed in {ws}: {out[-400:]}", flush=True)
        return


TUNE_FINDINGS = re.compile(r"ohm|skew|longer than|shorter than|lengths spread|ps\b|serpentine|delay", re.I)


def _routing_focus(report: dict) -> dict:
    """The gate report for a board whose routing plan has not reached 'tune': length, skew and impedance findings of
    half-routed high-speed groups are the tune step's work, so they are folded into one line. v176: on tau-zero each
    fix prompt listed ~50 of them while the plan was at 'critical', and the agent chased skew on nets that were not
    connected yet."""
    out = []
    for r in report.get("results", []):
        if r.get("id") not in ("board.high_speed", "board.ddr"):
            out.append(r)
            continue
        keep = [f for f in r.get("findings", []) if not TUNE_FINDINGS.search(str(f.get("message", "")))]
        held = len(r.get("findings", [])) - len(keep)
        if held:
            keep.append({"severity": "note", "message": f"{held} length, skew and impedance findings are held back "
                         "until the routing plan's 'critical' step is done (they are the 'tune' step's work)",
                         "where": "", "fix": ""})
        out.append({**r, "findings": keep})
    return {**report, "results": out}


def _short_report(report: dict, limit: int = 40) -> str:
    text = G.format_report({**report, "results": [r for r in report["results"] if r["status"] not in ("PASS", "SKIP")]})
    lines = text.splitlines()
    return "\n".join(lines[:limit] + ([f"... ({len(lines) - limit} more lines in {report.get('report_path')})"] if len(lines) > limit else []))


OLD_JLC_2L_VIA_RING = 0.18


def relax_stale_via_ring(ws: Path) -> list[str]:
    """Projects scaffolded before v101 carry JLCPCB's PTH ring (0.18 mm) as their via ring rule: lower it to the
    profile's via minimum so KiCad DRC stops failing standard vias the fab accepts (retro i7: 62 vias)."""
    from .gates import load_fab_profile

    out = []
    local = ws / "fab" / "jlcpcb.yaml"
    if local.exists():
        # The workspace's own copy of the profile (gates read it before the packaged one) carries the old value too.
        text = local.read_text()
        new_text = re.sub(r"^(\s*)min_annular_ring_mm: \{two_layer: 0\.18, multilayer: 0\.05\}.*$",
                          r"\1min_annular_ring_mm: {two_layer: 0.05, multilayer: 0.05}  # vias (v101); 0.18 is the PTH ring",
                          text, flags=re.M)
        if new_text != text:
            local.write_text(new_text)
            out.append("fab/jlcpcb.yaml")
    try:
        fab = load_fab_profile((yaml.safe_load((ws / "rea" / "spec.yaml").read_text()) or {}).get("fab", {}).get(
            "profile", "jlcpcb"), ws)
    except (OSError, ValueError, AttributeError, KeyError):
        return []
    if fab.get("id") != "jlcpcb":
        return []
    ring = fab["pcb"]["min_annular_ring_mm"]
    new = min(ring.values()) if isinstance(ring, dict) else ring
    for pro in sorted((ws / "hardware").rglob("*.kicad_pro")) if (ws / "hardware").exists() else []:
        try:
            data = json.loads(pro.read_text())
        except (OSError, ValueError):
            continue
        rules = data.get("board", {}).get("design_settings", {}).get("rules", {})
        have = rules.get("min_via_annular_width")
        if have is not None and abs(float(have) - OLD_JLC_2L_VIA_RING) < 1e-6 and new < have:
            rules["min_via_annular_width"] = new
            pro.write_text(json.dumps(data, indent=2) + "\n")
            out.append(str(pro.relative_to(ws)))
    return out


class Pipeline:
    def __init__(self, cfg: BuildConfig):
        self.cfg = cfg
        self.ws = Path(cfg.workspace).resolve()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.run_dir = self.ws / "rea" / "runs" / (stamp + (f"-{cfg.label}" if cfg.label else ""))
        self.rec: Recorder | None = None
        self.python = sys.executable
        self.rhw = f"{sys.executable} -m rea_hardware"
        self.stack = contextlib.AsyncExitStack()

    # --------------------------------------------------------------------------- helpers
    def kw(self, **extra) -> dict:
        brands = ""
        try:
            brands = ", ".join(load_spec(self.ws).fidelity.brand_marks_excluded) or "(see spec)"
        except Exception:  # noqa: BLE001
            brands = "(list them in the spec)"
        base = {"workspace": str(self.ws), "python": self.python, "rhw": self.rhw, "brands": brands,
                "user_prompt": self.cfg.prompt.strip().replace("\n", "\n> ")}
        try:
            spec = load_spec(self.ws)
            base.update(slug=spec.product.slug, fab=spec.fab.profile, layers=spec.fab.layers)
        except Exception:  # noqa: BLE001
            pass
        base.update(extra)
        return base

    def inputs(self) -> list[Path]:
        return sorted(p for p in (self.ws / "inputs").iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))

    async def gates(self, stages: list[str] | None = None, only: list[str] | None = None,
                    board: str | None = None) -> dict:
        return await asyncio.to_thread(run_gates_isolated, self.ws, stages, only, board)

    async def session(self, agent: str, name: str) -> AgentSession:
        s = AgentSession(agent, self.ws, self.run_dir / f"{name}.jsonl", effort=self.cfg.effort, label=name,
                         echo=self.cfg.echo)
        return await self.stack.enter_async_context(s)

    async def replace_session(self, old: AgentSession | None, agent: str, name: str) -> AgentSession:
        """A fresh session in place of ``old``, which is closed now. Until v101 a replaced session's agent process stayed
        alive until the build ended: retro i7 held 8 copper-pilot processes, five builds about 25, and with an
        uncapped FreeRouting JVM the machine ran out of memory (2 Nov, 15:34-16:20) and every build died."""
        if old is not None:
            try:
                await old.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001 - closing a dead session must never stop the build
                pass
        return await self.session(agent, name)

    async def agent_loop(self, stage: str, sess: AgentSession, first_prompt: str, images: list[Path],
                         stages: list[str] | None, only: list[str] | None, rounds: int,
                         board: str | None = None, first_timeout_s: float = DESIGN_TURN_S,
                         budget: str | None = None) -> dict:
        """The first turn, then fix rounds until the gates pass. `budget`: the loop's key in FixBudget, so a resumed run
        takes only the turns this loop has left (its first turn plus `rounds`), and the loop is marked ended."""
        if budget:
            rounds = max(0, self.budget.left(budget, rounds + 1) - 1)
        r = await sess.prompt(first_prompt, images=images, timeout_s=first_timeout_s)
        self.rec.agent_result(stage, r)
        if budget and not _usage_stop(r):
            self.budget.use(budget)
        if stage.startswith("electrical"):
            self._promote_event(stage, board)
        if stage == "scope" and (self.ws / "rea" / "system.yaml").exists():
            # The scope agent decided this product is a system of separately built modules.
            stages, only = None, ["system.valid", "inputs.present"]
        report = await self.gates(stages, only, board)
        self.rec.gate_round(stage, report)
        ratchet_note = ""
        if stage.startswith("electrical"):
            ratchet_note, report = await self._routing_ratchet(stage, board, report, stages, only)
        if budget and not _usage_stop(r):
            self.budget.no_gain(budget, report)  # the result the fix turns must beat
        gate_args = " ".join(x for x in (f"--stage {','.join(stages)}" if stages else "",
                                         f"--only {','.join(only)}" if only else "") if x)
        if board:
            gate_args += f" --board {board}"
        unchanged = 0
        retried = stall_note = False
        # An electrical turn's work is its board's KiCad project. A single-board product names no board here; hashing
        # all of hardware/, case/ and rea/ then counted the mechanical agent's parallel edits as electrical work (v160).
        digest_board = board or ("main" if stage.startswith("electrical") else None)
        for _ in range(rounds):
            if report["verdict"] == "PASS" or (report["verdict"] == "INCOMPLETE" and not any(
                    x["status"] in ("FAIL", "ERROR") for x in report["results"])):
                break
            if r.error and "usage" in (r.error or "").lower():
                self.rec.event(stage, "usage_limit", error=r.error)
                break
            routed_note = ""
            if stage.startswith("electrical") and getattr(getattr(self, "cfg", None), "autoroute", False):
                routed_note = await self._autoroute(stage, board, report)
                if routed_note:
                    report = await self.gates(stages, only, board)
                    self.rec.gate_round(stage, report)
                    if report["verdict"] == "PASS":
                        break
            hint = self.__dict__.pop("_route_hint", "")
            fix = _render("fix", **self.kw(report=_short_report(_routing_focus(report) if hint else report),
                                           gate_args=gate_args))
            if ratchet_note:
                fix = ratchet_note + "\n\n" + fix
                ratchet_note = ""
            if routed_note:
                fix = routed_note + "\n\n" + fix
            if hint:
                # v176: the routing plan is open; FreeRouting waits for its 'tune' step (tau-zero study: the prompt
                # offered FreeRouting next to a hint saying the pipeline would not autoroute)
                fix = re.sub(r"If a change needs re-routing, `[^`]*` \(FreeRouting\) is available, and ",
                             "High-speed nets are routed with `rea-hw hs-route` in the plan's order; FreeRouting "
                             "comes only after the plan's 'tune' step. Also, ", fix)
                fix = hint + "\n\n" + fix
            if r.error and "usage" not in r.error.lower():
                # The hosted turn died (often context pressure on long sessions). Continue in a fresh session
                # with the original brief; the work so far is on disk.
                self.rec.event(stage, "fresh_session", reason=r.error[:120])
                sess = await self.replace_session(sess, sess.spec.name, f"{stage}-r{sess.turns}")
                if stage in self.sessions:
                    self.sessions[stage] = sess
                fix = (f"You are continuing an interrupted {stage} phase; the files on disk hold the work so far. "
                       f"The original brief follows, then the current gate failures.\n\n{first_prompt}\n\n---\n\n{fix}")
            if unchanged:
                fix = ("Your last turn changed nothing under hardware/, case/ or rea/, so the failures below still "
                       "stand. Edits in a staging copy do not count: copy the result back now.\n\n" + fix)
            if stall_note:
                stall_note = False
                fix = ("Two earlier turns left this board unchanged and their scratch files were archived. Start from "
                       "the files in hardware/ and the exact failures below, and make the fixes in hardware/ "
                       "itself (kicad-cli and the pcbnew Python API are installed; `rea-hw route` re-routes). If a "
                       "connection cannot fit, move parts or write the problem to rea/blockers.md.\n\nThe original brief:\n\n"
                       + first_prompt + "\n\n---\n\n" + fix)
            unit = _cut_unit(self.ws, board) if stage.startswith("electrical") else None
            staged = [] if unit else _unpromoted_staging(self.ws)
            if staged:
                fix = ("Work that is not in hardware/ yet (the gates only see hardware/): " + "; ".join(staged[:6])
                       + ". If it checks out, copy it into hardware/ first, then continue there.\n\n" + fix)
            fix = _cut_unit_note(unit) + fix
            before = _board_digest(self.ws, digest_board)
            r = await sess.prompt(fix, timeout_s=FIX_TURN_S)
            self.rec.agent_result(stage, r)
            if budget and not _usage_stop(r):
                self.budget.use(budget)
            if stage.startswith("electrical"):
                self._promote_event(stage, board)
            report = await self.gates(stages, only, board)
            self.rec.gate_round(stage, report)
            if stage.startswith("electrical"):
                ratchet_note, report = await self._routing_ratchet(stage, board, report, stages, only)
            if budget and not _usage_stop(r) and report["verdict"] != "PASS" \
                    and self.budget.no_gain(budget, report) >= NO_GAIN_TURNS:
                # 4G phone y8s9479gqh42: every turn and autoroute touched the board, so `work_unchanged` never fired,
                # while the same gates failed with 11-13 errors for 18 runs. Changed files are not progress.
                self.rec.event(stage, "fix_no_gain", turns=NO_GAIN_TURNS, board=board or "")
                break
            if _board_digest(self.ws, digest_board) == before and not (r.error and "usage" in r.error.lower()):
                unchanged += 1
                self.rec.event(stage, "work_unchanged", count=unchanged)
                if unchanged >= 2:
                    # Laptop i12 usb_left: three gate-fix turns (~3 h) stitched GND islands in a staging copy that
                    # never reached hardware/. Twice with nothing changed: archive the scratch and retry once in a
                    # fresh session (owner's rule, 10 Nov); a second stall stops, and the failures stay open honestly.
                    if retried:
                        self.rec.event(stage, "fix_stalled", where="gate_fix", board=board or "")
                        break
                    retried, unchanged = True, 0
                    moved = _archive_scratch(self.ws, board)
                    self.rec.event(stage, "stall_retry", board=board or "", archived=len(moved))
                    sess = await self.replace_session(sess, sess.spec.name, f"{stage}-stall")
                    if stage in self.sessions:
                        self.sessions[stage] = sess
                    stall_note = True
                    r = TaskResult(agent=sess.spec.name)  # the stale error must not trigger another fresh session
            else:
                unchanged = 0
        self.rec.stage(stage)["verdict"] = report["verdict"]
        if budget and not _usage_stop(r):
            self.budget.end(budget, report["verdict"])
        return report

    def _start_budget(self) -> None:
        """A new build, owner changes or `--fresh-budget`: every loop starts again with all its turns (FixBudget)."""
        cfg = self.cfg
        if cfg.resume and not cfg.owner_feedback and not cfg.fresh_budget:
            return
        had = self.budget.load()
        self.budget.reset()
        if had:
            self.rec.event("scope", "fix_budget_reset", loops=sorted(had),
                           why="new build" if not cfg.resume else "owner feedback" if cfg.owner_feedback else "asked")

    @property
    def budget(self) -> FixBudget:
        b = self.__dict__.get("_budget")
        if b is None:
            b = self.__dict__["_budget"] = FixBudget(self.ws)
        return b

    def _budget_spent(self, stage: str, key: str) -> bool:
        """A resumed run: this loop ended in an earlier run, failing, with nothing since that gives it a new budget.
        It is not run again; the stage keeps its failures and the build goes on (to integration and the final checks,
        where they are reported), instead of starting the loop again on every resume."""
        if not self.cfg.resume or not self.budget.spent(key, self.cfg.fix_rounds + 1):
            return False
        e = self.budget.entry(key)
        self.rec.event(stage, "resume_budget_spent", loop=key, turns=e.get("turns"), ended=e.get("ended"))
        self.rec.stage(stage)["verdict"] = f"{e.get('ended') or 'FAIL'} (carried)"
        return True

    def _promote_event(self, stage: str, board: str | None) -> None:
        for x in _promote_staged(self.ws, board):
            self.rec.event(stage, "staged_promoted", **x)

    async def _routing_ratchet(self, stage: str, board: str | None, report: dict, stages, only) -> tuple[str, dict]:
        """v179: keep the best routed board of this loop. After each electrical turn, a board with fewer high-speed
        nets routed (board.routing_plan's hs_routed) and no fewer route-quality errors than the best so far goes back
        to the best one, and the next prompt says so. Tau-zero runs 3 and 4: fix turns ripped up routed, coupled
        DQS pairs and CKE nets to make room and ended lower (45 -> 37, 36 -> 28 high-speed nets)."""
        bid = board or "main"
        routed = rq = None
        for r in report.get("results", []):
            if r.get("id") == "board.routing_plan":
                v = (r.get("metrics") or {}).get(f"hs_routed:{bid}")
                routed = int(v) if isinstance(v, int | float) else routed
            if r.get("id") == "board.route_quality":
                rq = sum(1 for f in r.get("findings", []) if f.get("severity") == "error")
        if routed is None:
            return "", report
        from . import kicad

        spec = load_spec(self.ws)
        proj = kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards]).get(bid)
        if proj is None or not proj.pcb.exists():
            return "", report
        best = self.__dict__.setdefault("_ratchet", {}).get(bid)
        keep = self.run_dir / f"best-routing-{bid}.kicad_pcb"
        rq = rq or 0
        if best is None or routed > best["routed"] or (routed == best["routed"] and rq < best["rq"]):
            shutil.copy2(proj.pcb, keep)
            self._ratchet[bid] = {"routed": routed, "rq": rq}
            return "", report
        if routed < best["routed"] - RATCHET_SLACK and rq >= best["rq"]:
            shutil.copy2(proj.pcb, self.run_dir / f"rejected-routing-{bid}-{int(time.time())}.kicad_pcb")
            shutil.copy2(keep, proj.pcb)
            self.rec.event(stage, "routing_ratchet", board=bid, routed=routed, best=best["routed"], rq=rq,
                           best_rq=best["rq"])
            report = await self.gates(stages, only, board)
            self.rec.gate_round(stage, report)
            return (f"The pipeline put the board back to its best routing so far: your last turn left {routed} "
                    f"high-speed nets routed against {best['routed']} before, with no fewer route-quality errors "
                    f"({rq} vs {best['rq']}). Do not rip up routed, passing nets to make room; route the missing ones "
                    "around them, and rip up only a net that blocks a ball outright (`rea-hw unroute --nets`), then "
                    "route both again in the same turn."), report
        return "", report

    async def _autoroute(self, stage: str, board: str | None, report: dict) -> str:
        """v141: route a board with FreeRouting before its agent's fix turn, when the DRC shows many unconnected
        items. RK3588 i1 (11 Nov): 499 unconnected items and 138 unrouted DDR nets after 10 hours of agent turns that
        wrote Python routers and changed nothing on the board. Returns the note for the fix prompt ("" if not run)."""
        from . import kicad, route

        drc = next((x for x in report.get("results", []) if x.get("id") == "kicad.drc"), None)
        n = 0
        for f in (drc or {}).get("findings", []):
            m = re.match(r"(\d+) unconnected items", str(f.get("message", "")))
            n = max(n, int(m.group(1))) if m else n
        bid = board or "main"
        done = self.__dict__.setdefault("_autoroute_done", {}).setdefault(bid, [])
        seen = self.__dict__.setdefault("_unconnected_seen", {}).setdefault(bid, [])
        seen.append(n)
        if n < route.AUTOROUTE_MIN_UNCONNECTED and not _unconnected_stuck(seen) \
                or len(done) >= self.cfg.autoroute_runs or n in done:
            return ""
        spec = load_spec(self.ws)
        projects = kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards])
        proj = projects.get(bid)
        if proj is None or not proj.pcb.exists():
            return ""
        groups = [g for g in spec.electrical.high_speed if g.board == bid]
        if groups:
            # v170: a board with high-speed groups is routed by its plan: planes, fan-out and the critical nets
            # first (`rea-hw hs-route`), and only then the rest with FreeRouting. Autorouting the whole board first
            # is what left tau-zero, the RK3588 board and others with staircases and split pairs.
            from . import routing as rt

            plan = rt.load_plan(self.ws, bid)
            nxt = rt.plan_progress(plan)
            if nxt and rt.STEPS.index(nxt) < rt.STEPS.index("rest"):
                self.rec.event(stage, "autoroute_waits_for_plan", board=bid, unconnected=n, next_step=nxt)
                self.__dict__["_route_hint"] = (
                    "The pipeline did not autoroute this board: it has high-speed groups, and their routing plan "
                    f"(rea/{rt.plan_path(self.ws, bid).name}) is at step '{nxt}' ({rt.STEP_TEXT.get(nxt, '')}). "
                    "Follow .copperpilot/skills/hs-routing/SKILL.md: write or review the plan, pour the planes, fan "
                    "out, route the critical groups with `rea-hw hs-route`, tune, and mark each step done. Once "
                    "'tune' is done, FreeRouting routes the rest around the locked high-speed nets.")
                return ""
        done.append(n)
        self.rec.event(stage, "autoroute_start", board=bid, unconnected=n, groups=len(groups))
        try:
            out = await asyncio.to_thread(route.autoroute_board, proj.pro, proj.pcb, groups,
                                          ground_microvias=spec.fab.hdi != "none")
        except Exception as exc:  # noqa: BLE001 - the router is a helper; the agent turn goes ahead without it
            self.rec.event(stage, "autoroute_error", board=bid, error=f"{type(exc).__name__}: {exc}"[:300])
            return ""
        self.rec.event(stage, "autoroute", board=bid, kept=out.get("kept"), before=out.get("before"),
                       after=out.get("after"), router=out.get("router"), seconds=out.get("seconds"),
                       error=out.get("error"), classes=len((out.get("classes") or {}).get("classes", [])),
                       notes=out.get("notes", [])[:6])
        if not out.get("kept"):
            return ""
        _git_commit(self.ws, f"rea: {bid} autorouted (FreeRouting, {out['before']['unconnected']} -> "
                             f"{out['after']['unconnected']} unconnected)")
        notes = "".join(f"\n- {x}" for x in out.get("notes", []))
        return ("The pipeline routed this board with FreeRouting before this turn: unconnected items "
                f"{out['before']['unconnected']} -> {out['after']['unconnected']}, DRC errors {out['before']['errors']}"
                f" -> {out['after']['errors']}. It sized one net class per high-speed group (HS_* in the .kicad_pro) "
                "from the stackup and the BGA pitch. Building on these tracks, what is left: length-tune the "
                "groups (serpentines), fix the DRC errors and connect the leftovers listed below; `rea-hw route` "
                "can re-route after moving parts. FreeRouting left the high-speed classes alone: they are routed "
                "by the routing plan with `rea-hw hs-route`."
                + (f"\nWhat the net classes could not meet:{notes}" if notes else ""))

    # --------------------------------------------------------------------------- stages
    async def scope(self) -> None:
        stage = "scope"
        with self.rec.timed(stage):
            from .system import validate_system

            sys_, sys_problems = validate_system(self.ws)
            if sys_ is not None and not sys_problems and not (self.ws / "rea" / "spec.yaml").exists():
                self.rec.event(stage, "reuse_existing_system")
                self.rec.stage(stage)["verdict"] = "PASS"
                self.is_system = True
                return
            spec, problems = validate_file(self.ws)
            if spec is not None and not problems:
                rep = await self.gates(["scope"])
                if rep["verdict"] == "PASS":
                    self.rec.event(stage, "reuse_existing_spec")
                    self.rec.stage(stage)["verdict"] = "PASS"
                    locked = self.ws / "rea" / "spec.locked.yaml"
                    if not locked.exists():
                        # A run stopped after writing its spec but before scope locked it (tablet i1, v67 -> v68)
                        # resumed with no lock: spec.locked SKIPped and the contract could drift unchecked.
                        shutil.copy(self.ws / "rea" / "spec.yaml", locked)
                        self.rec.event(stage, "spec_locked_on_reuse")
                    return
            sess = await self.session(self.cfg.agent, "scope")
            example = (PROMPTS / "spec_example.yaml").read_text()
            text = _render("scope", **self.kw(spec_example=example,
                                               system_example=(PROMPTS / "system_example.yaml").read_text()))
            rep = await self.agent_loop(stage, sess, text, self.inputs(), ["scope"], None, self.cfg.scope_rounds)
            if rep["verdict"] == "FAIL":
                raise RuntimeError("scope gates still failing; see " + rep.get("report_path", ""))
        if (self.ws / "rea" / "system.yaml").exists() and not (self.ws / "rea" / "spec.yaml").exists():
            self.is_system = True
            _git_commit(self.ws, "rea: system decomposition")
            return
        spec = load_spec(self.ws)
        shutil.copy(self.ws / "rea" / "spec.yaml", self.ws / "rea" / "spec.locked.yaml")
        create_kicad_project(self.ws, spec)
        _install_refs(self.rec, self.ws)
        _git_commit(self.ws, "rea: scope contract + generated KiCad project")

    def _centre_boards(self) -> None:
        from .centre import centre_workspace

        try:
            moved = [r for r in centre_workspace(self.ws) if r.get("moved") or r.get("origin_set")]
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            self.rec.event("scope", "board_centre_failed", error=str(exc)[:300])
            return
        if moved:
            self.rec.event("scope", "boards_centred", boards=moved)
            _git_commit(self.ws, "rea: boards moved to the middle of their drawing sheets")

    def _board_review_p0(self, bid: str) -> int:
        """Grounded P0s open in a board's last design review (0 without a review record)."""
        f = self.ws / "build" / "rea" / f"review-{bid}.json"
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            return 0
        found = d.get("findings")
        if found is None:
            return int(d.get("p0") or 0)
        return sum(1 for x in found if x.get("severity") == "P0" and x.get("grounded", True))

    def _review_stale(self, bid: str) -> bool:
        """The board changed since its last design review (a review that never ran is not stale, just missing)."""
        from . import kicad
        from .review import review_state

        try:
            spec = load_spec(self.ws)
            proj = kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards]).get(bid)
        except Exception:  # noqa: BLE001 - no readable spec or project: nothing to compare the review with
            return False
        return proj is not None and review_state(self.ws, proj, bid) == "stale"

    def _board_review_open(self, bid: str) -> int:
        """Grounded P0s and P1s open in a board's last design review: the owner wants P1s fixed too (2 Nov)."""
        f = self.ws / "build" / "rea" / f"review-{bid}.json"
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            return 0
        found = d.get("findings")
        if found is None:
            return int(d.get("p0") or 0) + int(d.get("p1") or 0)
        return sum(1 for x in found if x.get("severity") in ("P0", "P1") and x.get("grounded", True))

    def _review_unusable(self, bid: str) -> bool:
        """The board's last review ended in ERROR (camera i1: the usage limit), so it records nothing."""
        from . import kicad
        from .review import review_state

        try:
            spec = load_spec(self.ws)
            proj = kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards]).get(bid)
        except Exception:  # noqa: BLE001
            return False
        return proj is not None and review_state(self.ws, proj, bid) == "error"

    def _needs_review(self, bid: str) -> bool:
        # Laptop i12's last resumes edited the boards with reviews off; the final gate then reported four P0s from
        # reviews of an older design, two of them already fixed. Since v101 open P1s count as well. Since v115 an
        # errored review does too: camera i1 resumed after the usage limit with an ERROR review, skipped the
        # electrical stage, and its 3 P1s only surfaced at the final gate, which has no fix rounds.
        return bool(self._board_review_open(bid)) or self._review_stale(bid) or self._review_unusable(bid)

    async def _already_done(self, stage: str, stages: list[str]) -> bool:
        if not self.cfg.resume:
            return False
        rep = await self.gates(stages)
        done = rep["verdict"] == "PASS"
        if done and stage == "electrical" and self.cfg.review:
            open_p0 = {bid: self._board_review_open(bid) for bid, _, _ in load_spec(self.ws).boards()
                       if self._needs_review(bid)}
            if open_p0:
                # Laptop i12 resumed on v79 with every gate passing and 3 + 2 review P0s open: v78 skipped the whole
                # stage, and with it the review-fix rounds the owner asked to keep running.
                self.rec.event(stage, "resume_open_review", p0=open_p0)
                return False
        if done:
            self.rec.event(stage, "resume_skip")
            self.rec.stage(stage)["verdict"] = "PASS (resumed)"
        return done

    async def electrical(self) -> None:
        stage = "electrical"
        if await self._already_done(stage, ["electrical", "sourcing"]):
            return
        spec = load_spec(self.ws)
        with self.rec.timed(stage):
            if self.cfg.resume:
                self._promote_event(stage, None)
            if not spec.sub_boards:
                if self._budget_spent(stage, "electrical"):
                    return
                sess = await self.session(self.cfg.agent, "electrical")
                self.sessions["electrical"] = sess
                sess = await self._schematic_phase(stage, sess, "main", spec, None)
                rep = await self.agent_loop(stage, sess, _render("electrical", **self.kw(**self._board_kw(spec, "main"))),
                                            [], ["electrical", "sourcing"], None, self.cfg.fix_rounds, budget="electrical")
                await self._review_board(stage, sess, "main", rep, spec)
                return
            # One agent per PCB, in parallel; each one is held to its own board's gates.
            async def one(bid: str) -> None:
                if self.cfg.resume:
                    rep = await self.gates(["electrical", "sourcing"], None, bid)
                    if rep["verdict"] == "PASS":
                        if not self.cfg.review or not self._needs_review(bid):
                            self.rec.event(f"electrical:{bid}", "resume_skip")
                            return
                        # Gates pass and review P0s are open: go straight to the review-fix rounds (no design turn).
                        sess = await self.session(self.cfg.agent, f"electrical-{bid}-review")
                        self.sessions[f"electrical:{bid}"] = sess
                        self.rec.event(f"electrical:{bid}", "resume_review", p0=self._board_review_p0(bid),
                                       stale=self._review_stale(bid))
                        await self._review_board(f"electrical:{bid}", sess, bid, rep, spec)
                        return
                if self._budget_spent(f"electrical:{bid}", f"electrical:{bid}"):
                    return
                sess = await self.session(self.cfg.agent, f"electrical-{bid}")
                self.sessions[f"electrical:{bid}"] = sess
                if bid == "main":
                    self.sessions["electrical"] = sess
                sess = await self._schematic_phase(f"electrical:{bid}", sess, bid, spec, bid)
                rep = await self.agent_loop(f"electrical:{bid}", sess,
                                            _render("electrical", **self.kw(**self._board_kw(spec, bid))),
                                            [], ["electrical", "sourcing"], None, self.cfg.fix_rounds, board=bid,
                                            budget=f"electrical:{bid}")
                await self._review_board(f"electrical:{bid}", sess, bid, rep, spec)

            results = await asyncio.gather(*(one(bid) for bid, _, _ in spec.boards()), return_exceptions=True)
            for r in results:
                if isinstance(r, AgentUnavailable):
                    raise r
            for (bid, _, _), r in zip(spec.boards(), results, strict=True):
                if isinstance(r, Exception):
                    # One board's agent failing must not take the others down; record it and retry it once.
                    self.rec.event(stage, "board_agent_error", board=bid, error=f"{type(r).__name__}: {r}"[:200])
                    try:
                        await one(bid)
                    except AgentUnavailable:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        self.rec.event(stage, "board_agent_failed", board=bid, error=str(exc)[:200])
            rep = await self.gates(["electrical", "sourcing"])
            self.rec.gate_round(stage, rep)
            self.rec.stage(stage)["verdict"] = rep["verdict"]

    def _empty_boards(self) -> list[str]:
        """Boards whose schematic in hardware/ has no symbol at all after the electrical stage."""
        try:
            from . import kicad

            spec = load_spec(self.ws)
            projects = kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards])
        except Exception:  # noqa: BLE001 - not knowing the boards is not a reason to stop the build
            return []
        return [bid for bid, pr in projects.items() if not pr.sch.exists() or _schematic_items(pr.sch) == 0]

    # ------------------------------------------------------------------ schematic: plan, draw, look (v153)
    async def _schematic_phase(self, stage: str, sess: AgentSession, bid: str, spec, board: str | None) -> AgentSession:
        """Before the PCB turn: the board's agent plans the schematic in blocks and draws it, the drawing gates hold
        it to the plan, and a reviewer who did not draw it looks at pictures of every sheet and block; its P0/P1
        findings go back to the agent. A schematic that already passes and was reviewed as it is now is left alone.

        Owner (18 Nov): the pendant's and the band's schematics were "a mess of net labels and symbols", no blocks,
        no wires, one sheet. They passed every gate, because ERC was the only schematic gate."""
        from . import kicad
        from . import schematic as S

        projects = kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards])
        proj = projects.get(bid)
        if proj is None:
            return sess
        drawing = ["schematic.plan", "schematic.drawing"]
        rep = await self.gates(None, drawing, board)
        drawn = rep["verdict"] == "PASS"
        if drawn and self._schematic_review_current(bid, proj):
            self.rec.event(stage, "schematic_kept", board=bid)
            return sess
        if not drawn:
            exists = proj.sch.exists() and _schematic_items(proj.sch) > 0
            note = ("A schematic already exists and its connections are being kept: **redraw it**, do not redesign it. "
                    "Same parts, same nets, same references. Group the parts into the planned blocks, replace labels "
                    "inside a block with wires, add titles, split into sheets if the plan calls for it. If a PCB "
                    "exists, update it from the schematic afterwards (re-link footprints by reference) so parity "
                    "stays clean. What the checks say about the drawing now:\n\n```\n" + _short_report(rep) + "\n```"
                    if exists else "Nothing is drawn yet: plan first, then draw.")
            kw = self.kw(**self._board_kw(spec, bid))
            text = _render("schematic", **{**kw, "mode": "redraw the existing schematic" if exists else "new design",
                                           "mode_note": note,
                                           "electrical_brief": _render("electrical", **kw).split("## Ground rules")[0]})
            self.rec.event(stage, "schematic_phase", board=bid, mode="redraw" if exists else "new")
            await self.agent_loop(stage, sess, text, [], None, SCH_GATES, self.cfg.schematic_fix_rounds, board=board,
                                  first_timeout_s=DESIGN_TURN_S)
            sess = self.sessions.get(stage, sess)
            _git_commit(self.ws, f"rea: {bid} schematic planned and drawn")
        if not self.cfg.review:
            return sess
        previous = ""
        for k in range(self.cfg.schematic_review_rounds + 1):
            projects = kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards])
            if bid not in projects:
                break
            summary = await self._schematic_review_once(stage, bid, projects[bid], k + 1, previous)
            todo = [x for x in summary.get("findings") or [] if x.get("priority") in ("P0", "P1")]
            if summary.get("verdict") == "ERROR" or not todo or k == self.cfg.schematic_review_rounds:
                break
            lines = "\n".join(f"- {x['priority']} [{x.get('sheet', '')} / {x.get('block', '')}] "
                              f"{', '.join(str(r) for r in x.get('refs') or [])}: {x.get('problem', '')}\n  fix: {x.get('fix', '')}"
                              for x in todo)
            previous = ("\nRound " + str(k + 1) + " found these; check whether each is really fixed in the pictures, "
                        "and do not repeat one that is:\n" + lines + "\n")
            fix = ("A reviewer looked at pictures of your schematic (they are in build/rea/schematic-shots"
                   + ("" if bid == "main" else f"-{bid}") + "/) and found these problems with the drawing. Fix every "
                   "one in the schematic under hardware/, without changing which parts and nets there are, and keep "
                   f"`{S.PLAN}` true to the drawing. Then run `{self.rhw} gates . --only "
                   f"{','.join(SCH_GATES)}{' --board ' + board if board else ''}` and `{self.rhw} schematic-shots ."
                   f"{' --board ' + board if board else ''}`, look at the new pictures, and reply with what you "
                   "changed for each finding.\n\n" + lines)
            r = await sess.prompt(fix, timeout_s=FIX_TURN_S)
            self.rec.agent_result(stage, r)
            if r.error:
                break
            _git_commit(self.ws, f"rea: {bid} schematic drawing review round {k + 1} fixed")
        return sess

    def _schematic_review_current(self, bid: str, proj) -> bool:
        """This drawing, as it is on disk now, was reviewed and nothing P0 or P1 is open (or reviews are off)."""
        from . import schematic as S

        if not self.cfg.review:
            return True
        try:
            d = json.loads((self.ws / "build" / "rea" / f"schematic-review-{bid}.json").read_text())
        except (OSError, ValueError):
            return False
        return (d.get("verdict") != "ERROR" and d.get("design_digest") == S.digest(proj.sch)
                and not any(x.get("priority") in ("P0", "P1") for x in d.get("findings") or []))

    async def _schematic_review_once(self, stage: str, bid: str, proj, rnd: int, previous: str = "") -> dict:
        """One look at the drawing by a fresh session that sees only the pictures, the plan and the measurements.
        Its file becomes build/rea/schematic-review-<board>.json, stamped with the drawing it was made for."""
        from . import schematic as S

        build = self.ws / "build" / "rea"
        out = build / f"schematic-review-{bid}.json"
        review_rel = f"rea/schematic-review-{bid}.json"
        mine = self.ws / review_rel
        mine.unlink(missing_ok=True)  # the reviewer never reads an earlier verdict
        plan = S.load_plan(self.ws, bid)
        data: dict
        try:
            shots = await asyncio.to_thread(S.render, proj, build / ("schematic-shots" if bid == "main" else f"schematic-shots-{bid}"), plan)
            a = S.analyze(proj.sch)
            errors, warnings, _m = S.check_plan(proj.sch, plan)
            checks = (f"{a['parts']} parts on {len(a['sheets'])} sheet(s); {a['wired_share']:.0%} of connected pins are "
                      f"wired to another part; {len(a['islands'])} parts drawn alone"
                      + (f" ({', '.join(a['islands'][:20])})" if a["islands"] else "")
                      + "".join(f"\nplan: {e}" for e in errors[:12]) + "".join(f"\nplan (warning): {w}" for w in warnings[:4]))
            text = _render("schematic_critic", **self.kw(
                board=bid, round=rnd, n_shots=len(shots), review_file=review_rel, previous=previous, checks=checks,
                shots="\n".join(f"{i + 1}. {s['what']}" for i, s in enumerate(shots)),
                plan=yaml.safe_dump(plan, sort_keys=False, allow_unicode=True)[:6000] if plan else "(no plan was written)",
            )).split("## Ground rules")[0]
            async with AgentSession(self.cfg.judge_agent or self.cfg.agent, self.ws,
                                    self.run_dir / f"schematic-critic-{bid}-{rnd}.jsonl", effort=self.cfg.effort,
                                    label="schematic-critic") as critic:
                r = await critic.prompt(text, images=[Path(s["file"]) for s in shots], timeout_s=FIX_TURN_S)
            self.rec.agent_result(stage, r)
            try:
                data = json.loads(mine.read_text())
                if not isinstance(data, dict):
                    raise ValueError("not an object")
            except (OSError, ValueError) as exc:
                data = {"verdict": "ERROR", "error": r.error or f"the reviewer wrote no usable {review_rel} ({exc})"}
        except AgentUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - no pictures or no reviewer: recorded as an error, never as a pass
            data = {"verdict": "ERROR", "error": f"{type(exc).__name__}: {exc}"[:300]}
        findings = [x for x in data.get("findings") or [] if isinstance(x, dict)]
        for x in findings:
            x["priority"] = str(x.get("priority") or "P2").upper()
        data.update(board=bid, round=rnd, findings=findings, design_digest=S.digest(proj.sch) if proj.sch.exists() else "")
        if data.get("verdict") != "ERROR":
            data["verdict"] = "FAIL" if any(x["priority"] in ("P0", "P1") for x in findings) else "PASS"
        out.write_text(json.dumps(data, indent=1))
        mine.unlink(missing_ok=True)
        n = {p: sum(1 for x in findings if x["priority"] == p) for p in ("P0", "P1", "P2")}
        self.rec.event(stage, "schematic_review", board=bid, round=rnd, verdict=data["verdict"], p0=n["P0"], p1=n["P1"],
                       p2=n["P2"], error=data.get("error"))
        self.rec.stage(stage).setdefault("schematic_reviews", []).append({"verdict": data["verdict"], **n})
        return data

    async def _schematic_reviews_refresh(self, stage: str) -> None:
        """Before the final gates: a board whose schematic changed after its drawing review (a part swapped in a PCB
        fix round) is looked at once more, so `schematic.review` speaks about the drawing that ships."""
        from . import kicad

        if not self.cfg.review or not (self.ws / "rea" / "spec.yaml").exists():
            return
        spec = load_spec(self.ws)
        for bid, proj in kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards]).items():
            f = self.ws / "build" / "rea" / f"schematic-review-{bid}.json"
            if not proj.sch.exists() or not _schematic_items(proj.sch):
                continue
            try:
                from . import schematic as S

                d = json.loads(f.read_text())
                if d.get("verdict") != "ERROR" and d.get("design_digest") == S.digest(proj.sch):
                    continue
            except (OSError, ValueError):
                pass
            self.rec.event(stage, "schematic_review_refresh", board=bid)
            await self._schematic_review_once(stage, bid, proj, 0)

    async def _review_board(self, stage: str, sess: AgentSession, bid: str, rep: dict, spec) -> None:
        """Datasheet-level review of a board that already passes its gates; P0/P1 findings go back to its agent."""
        if not self.cfg.review or rep.get("verdict") == "FAIL" or not shutil.which("copper-pilot"):
            return
        multi = bool(spec.sub_boards)
        best: dict = {}
        try:
            await self._review_rounds(stage, sess, bid, spec, multi, best)
        finally:
            self._restore_best(stage, bid, spec, best)

    def _design_files(self, proj_dir: Path) -> list[Path]:
        """The files a board agent edits: its KiCad files, project libraries and lib tables (not other boards')."""
        out = [f for f in proj_dir.iterdir() if f.is_file() and (f.suffix in (".kicad_sch", ".kicad_pcb", ".kicad_pro",
                                                                              ".kicad_sym") or f.name.endswith("lib-table"))]
        out += [d for d in proj_dir.iterdir() if d.is_dir() and (d.suffix in (".pretty", ".3dshapes") or d.name == "3d")]
        return out

    def _snapshot_best(self, bid: str, proj_dir: Path, score: tuple, summary: dict, best: dict) -> None:
        """Keep the design with the fewest open review findings so far (a fix round can make it worse: desktop
        i15's mouse went 1 -> 2 P0s, laptop i9's usb_left 0 -> 2)."""
        if best and score >= best["score"]:
            return
        snap = self.ws / "build" / "rea" / f"best-{bid}"
        if snap.exists():
            shutil.rmtree(snap)
        snap.mkdir(parents=True)
        for f in self._design_files(proj_dir):
            (shutil.copytree if f.is_dir() else shutil.copy2)(f, snap / f.name)
        best.update(score=score, summary=dict(summary), dir=proj_dir, snap=snap)

    def _restore_best(self, stage: str, bid: str, spec, best: dict) -> None:
        from . import kicad
        from .review import design_digest

        if not best:
            return
        projects = kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards])
        rv = self.ws / "build" / "rea" / f"review-{bid}.json"
        try:
            now = json.loads(rv.read_text())
        except (OSError, ValueError):
            return
        if now.get("verdict") == "ERROR":
            # An errored review says nothing about the design: keep it (the final stage re-reviews). Watch i11 lost
            # its round-1 fixes to a hosted review error under v45-v64, restored to a 2-P0 design.
            self.rec.event(stage, "best_kept_on_error", board=bid, best_p0_p1=list(best["score"]))
            return
        now_score = (int(now.get("p0") or 0) + int(now.get("ungrounded_p0") or 0), int(now.get("p1") or 0))
        if now_score <= best["score"]:
            return
        for f in best["snap"].iterdir():
            dst = best["dir"] / f.name
            if dst.is_dir():
                shutil.rmtree(dst)
            (shutil.copytree if f.is_dir() else shutil.copy2)(f, dst)
        summary = dict(best["summary"])
        if bid in projects:
            summary["design_digest"] = design_digest(projects[bid])
        summary["restored_best"] = True
        rv.write_text(json.dumps(summary, indent=1, default=str))
        self.rec.event(stage, "restored_best", board=bid, best_p0_p1=list(best["score"]), last_p0_p1=list(now_score))
        _git_commit(self.ws, f"rea: {bid} restored to its best reviewed design")

    async def _run_review(self, stage: str, proj, bid: str) -> dict:
        """`run_review`, and when CopperPilot refused it for the usage limit, the same `usage_limit` event an agent
        turn gives, so whoever runs the build (Builder) pauses or resets the usage and resumes (v158)."""
        from .review import run_review, usage_refused

        summary = await run_review(self.ws, proj, bid)
        if summary.get("effort_fallback"):  # v159: the plan refused Intelligence; this review (and later ones) ran at Balanced
            self.rec.event(stage, "review_effort", board=bid, effort=summary.get("effort"),
                           reason=summary["effort_fallback"])
        refused = usage_refused(summary)
        if refused:
            self.rec.event(stage, "usage_limit", error=f"CopperPilot usage limit reached (design review of {bid}): {refused}")
        return summary

    async def _review_rounds(self, stage: str, sess: AgentSession, bid: str, spec, multi: bool, best: dict) -> None:
        from . import kicad
        from .review import fix_prompt, open_items

        for k in range(self.cfg.review_rounds + 1):
            projects = kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards])
            if bid not in projects:
                return
            t0 = time.time()
            summary = await self._run_review(stage, projects[bid], bid)
            if summary.get("verdict") != "ERROR":
                score = (int(summary.get("p0") or 0) + int(summary.get("ungrounded_p0") or 0),
                         int(summary.get("p1") or 0))
                self._snapshot_best(bid, projects[bid].pro.parent, score, summary, best)
            self.rec.event(stage, "review", round=k, verdict=summary.get("verdict"), p0=summary.get("p0"),
                           p1=summary.get("p1"), seconds=round(time.time() - t0, 1))
            self.rec.stage(stage).setdefault("reviews", []).append(
                {k2: summary.get(k2) for k2 in ("verdict", "p0", "p1", "p2")})
            # Rounds continue while P0s or P1s are open. v52-v100 stopped at 0 P0 to save time (P1-only rounds cost
            # ~45 min of fixing plus a 20-40 min review); laptop i12 then shipped with 9 P1s and the owner asked for
            # every finding to be fixed (2 Nov).
            n_open = sum(summary.get(x) or 0 for x in ("p0", "ungrounded_p0", "p1"))
            if k == self.cfg.review_rounds or summary.get("verdict") == "ERROR" or not n_open:
                return
            # Findings go out in batches of 3: a 2-hour, 200-tool-call turn dies to hosted errors and restarts; short
            # turns save progress (and re-check the gates) between batches.
            items = open_items(summary)
            batches = [items[i:i + 3] for i in range(0, len(items), 3)][:5]
            for bi, batch in enumerate(batches):
                if getattr(sess, "exhausted", False):  # its conversation is full: start a new one for this batch
                    self.rec.event(stage, "fresh_session", reason="conversation too large")
                    sess = await self.replace_session(sess, sess.spec.name, f"{stage}-review{k}-{bi}-fresh")
                ask = fix_prompt(summary, self.rhw, f" --board {bid}" if multi else "", batch, (bi + 1, len(batches)))
                before = _design_digest(projects[bid])
                # Cap a fix turn at 45 min: past that, turns die to hosted errors or a full conversation anyway.
                # The work is on disk; the error path below continues it in a fresh session.
                r = await sess.prompt(ask, timeout_s=REVIEW_TURN_S)
                self.rec.agent_result(stage, r)
                if r.error:
                    # A timed-out or failed hosted turn can keep running server-side ("A turn is already running"):
                    # never reuse that session - and the new one needs the findings again, not just the gate report.
                    self.rec.event(stage, "fresh_session", reason=r.error[:120])
                    sess = await self.replace_session(sess, sess.spec.name, f"{stage}-review{k}-{bi}")
                    r = await sess.prompt("You are continuing an interrupted design-review fix; the files on disk hold "
                                          "the work so far.\n\n" + _cut_unit_note(_cut_unit(self.ws, bid)) + ask,
                                          timeout_s=REVIEW_TURN_S)
                    self.rec.agent_result(stage, r)
                if _design_digest(projects[bid]) == before:
                    # The turn did not touch the design: say so plainly and give it one more go.
                    self.rec.event(stage, "design_unchanged", round=k, batch=bi)
                    if r.error:  # the retry itself failed and may still be running: never nudge that session
                        sess = await self.replace_session(sess, sess.spec.name, f"{stage}-review{k}-{bi}-nudge")
                    r = await sess.prompt("Your last turn did not change the schematic or the PCB, so every finding "
                                          "below still stands. Make the changes now.\n\n"
                                          + _cut_unit_note(_cut_unit(self.ws, bid)) + ask, timeout_s=REVIEW_TURN_S)
                    self.rec.agent_result(stage, r)
                    if _nudge_ran(r) and _design_digest(projects[bid]) == before:
                        # (a nudge that errored never ran: laptop i11's was refused at once, "A turn is already
                        # running", and v57 wrongly called that a stall.) Twice with nothing on the board: stop paying for it. Band i7 spent 6.4 h (~600 tool calls)
                        # in a staging copy, hand-writing a router, without one edit reaching hardware/. The open
                        # findings stay open (review.design fails honestly at the end).
                        self.rec.event(stage, "fix_stalled", round=k, batch=bi)
                        return
                if r.error:
                    # the same rule as above: a failed turn may still be running server-side (band i7 resume: the
                    # re-check prompt hit "A turn is already running" on the nudged session)
                    self.rec.event(stage, "fresh_session", reason=r.error[:120])
                    sess = await self.replace_session(sess, sess.spec.name, f"{stage}-review{k}-{bi}-check")
                await self.agent_loop(stage, sess, _render("fix", **self.kw(
                    report="Re-check after the design-review fixes.", gate_args="--stage electrical,sourcing")),
                    [], ["electrical", "sourcing"], None, self.cfg.fix_rounds, board=bid if multi else None,
                    # a re-check is a fix turn, not a design turn (laptop i12 usb_left: 90-min caps, one ran 3 h)
                    first_timeout_s=FIX_TURN_S)

    def _board_kw(self, spec, bid: str) -> dict:
        if bid == "main":
            path = f"hardware/{spec.product.slug}"
            layers, what = spec.fab.layers, "the main board"
        else:
            sb = next(b for b in spec.sub_boards if b.id == bid)
            path = f"hardware/{bid}/{spec.product.slug}-{bid}"
            layers, what = sb.layers or spec.fab.layers, f"the `{bid}` board ({sb.name or bid})"
        others = [b for b, _, _ in spec.boards() if b != bid]
        scope_note = ""
        if others:
            scope_note = (f"This product has several PCBs; you own only {what} (`board.placement` for it is under "
                          f"{'`board`' if bid == 'main' else f'`sub_boards[id={bid}]`'}). Other agents build "
                          f"{', '.join(others)} in parallel: do not touch their folders. Inter-board connections "
                          "(cables, connectors) are in the spec; put your side's connector where the spec places it.")
        return {"project": path, "board_id": bid, "layers": layers, "board_note": scope_note,
                "board_flag": f" --board {bid}" if others else ""}

    async def mechanical(self) -> None:
        stage = "mechanical"
        if await self._already_done(stage, ["mechanical"]):
            return
        if self._budget_spent(stage, "mechanical"):
            return
        with self.rec.timed(stage):
            sess = await self.session(self.cfg.mech_agent or self.cfg.agent, "mechanical")
            self.sessions["mechanical"] = sess
            await self.agent_loop(stage, sess, _render("mechanical", **self.kw()), self.inputs(), ["mechanical"], None,
                                  self.cfg.fix_rounds, budget="mechanical")

    async def integrate(self) -> None:
        stage = "integration"
        with self.rec.timed(stage):
            only = ["mech.meshes", "mech.openings", "integration.assembly", "integration.cables", "integration.actuators", "integration.ports", "integration.mating", "integration.band", "integration.retention", "integration.battery_fill", "integration.rf", "integration.camera_view", "integration.containment", "spec.locked", "spec.valid"]
            rep = await self.gates(None, only)
            self.rec.gate_round(stage, rep)
            # v169: the rounds an earlier run of this build already took count (FixBudget)
            rounds = int(self.budget.entry("integration").get("turns") or 0) if self.cfg.resume else 0
            while rep["verdict"] != "PASS" and rounds < self.cfg.integrate_rounds:
                rounds += 1
                sess = await self._mech_session("integration")
                r = await self._mech_prompt(sess, _render("integrate", **self.kw(report=_short_report(rep))))
                self.rec.agent_result(stage, r)
                if not _usage_stop(r):
                    self.budget.use("integration")
                rep = await self.gates(None, only)
                self.rec.gate_round(stage, rep)
            # PCB-side blockers (a missing cable connector, a part on the wrong edge) go to the electrical agent.
            # Judged by the integration gates, not the electrical ones: those already pass, so one board turn lost to
            # a hosted error ended the hand-off with nothing done (desktop i15: four USB-C mouths still facing down).
            blockers = self.ws / "rea" / "blockers.md"
            for attempt in range(BLOCKER_ROUNDS):
                if rep["verdict"] == "PASS" or not (blockers.exists() and blockers.read_text().strip()):
                    break
                if self._budget_spent(stage, f"integration-blockers-{attempt}"):
                    continue
                sess = self.sessions.get("electrical") if attempt == 0 else None
                if sess is None or getattr(sess, "exhausted", False):
                    sess = await self.replace_session(sess, self.cfg.agent, f"electrical-blockers{attempt}")
                    self.sessions["electrical"] = sess
                msg = ("Integration with the enclosure found problems only the PCB can fix:\n\n" + blockers.read_text()
                       + "\n\nThe integration gates still failing:\n\n```\n" + _short_report(rep) + "\n```\n\n"
                       + f"Fix them in hardware/ and keep `{self.rhw} gates . --stage electrical,sourcing` passing. "
                       "Change the part or its footprint placement, never its 3D model's rotation or offset: the model "
                       "must show where the real part is (`kicad.models` checks it). Then re-check with "
                       f"`{self.rhw} gates . --only {','.join(only)}`.")
                self.rec.event(stage, "blockers_to_electrical", attempt=attempt)
                await self.agent_loop("electrical", sess, msg, [], ["electrical", "sourcing"], None, self.cfg.fix_rounds,
                                      budget=f"integration-blockers-{attempt}")
                if blockers.exists():  # the board agent may have cleared or renamed it itself (desktop i17 crashed here)
                    blockers.replace(blockers.with_suffix(".done.md"))
                rep = await self.gates(None, only)
                self.rec.gate_round(stage, rep)
                if rep["verdict"] != "PASS":  # the case may need to follow the board's change
                    msess = await self._mech_session("integration")
                    r = await self._mech_prompt(msess, _render("integrate", **self.kw(report=_short_report(rep))))
                    self.rec.agent_result(stage, r)
                    rep = await self.gates(None, only)
                    self.rec.gate_round(stage, rep)
            self.rec.stage(stage)["verdict"] = rep["verdict"]
        _git_commit(self.ws, "rea: electrical + mechanical integrated")

    async def package(self) -> None:
        from . import fab, readme

        stage = "package"
        with self.rec.timed(stage):
            spec = load_spec(self.ws)
            try:
                log = await asyncio.to_thread(fab.build_package, self.ws, spec.fab.profile)
                self.rec.event(stage, "fab", files=log.get("files"))
            except Exception as exc:  # noqa: BLE001
                self.rec.event(stage, "fab_error", error=str(exc)[:400])
            try:
                from . import render

                await asyncio.to_thread(run_isolated, render.stills, self.ws)
                await self._build_video(stage)
            except Exception as exc:  # noqa: BLE001
                self.rec.event(stage, "render_error", error=f"{type(exc).__name__}: {exc}"[:400])
            await asyncio.to_thread(readme.generate, self.ws)

    async def _build_video(self, stage: str) -> None:
        """Render docs/build-video.mp4, but only of a design whose parts go together. The film shows the product being
        assembled; with the board through the shell (pendant, 18 Nov) it showed a collision as a finished product. While
        a fit gate fails there is no build video (an older one is removed: it shows a design that no longer exists); the
        stills are still rendered, and the video is made on the first round after the gates pass."""
        from . import render

        if not self.cfg.video:
            return
        rep = await self.gates(None, FIT_GATES)
        failing = [x["id"] for x in rep["results"] if x["status"] in ("FAIL", "ERROR")]
        if failing:
            video = self.ws / "docs" / "build-video.mp4"
            stale = video.exists()
            video.unlink(missing_ok=True)
            self.rec.event(stage, "video_skipped", failing=failing, removed_stale=stale)
            return
        t = time.time()
        await asyncio.to_thread(run_isolated, render.build_video, self.ws)
        self.rec.event(stage, "video", seconds=round(time.time() - t, 1))

    async def _judge_once(self, round_no: int) -> dict:
        stage = "judge"
        renders = [self.ws / "docs" / f"render-{n}.png"
                   for n in ("front", "rear", "iso", "exploded", "left", "right", "inside", "inside-under", "actuators", "ports")]
        renders = [r for r in renders if r.exists()]
        spec = load_spec(self.ws)
        feats = "\n".join(f"- {f.id}: {f.name} ({f.kind}, {f.view} view)" for f in spec.fidelity.must_match)
        reqs = "\n".join(f"- {r.id}: {r.text} -> {r.how_met}" for r in spec.requirements) or "- (none listed)"
        inputs = self.inputs()
        # A fresh session each round: the judge never sees its own earlier verdicts.
        async with AgentSession(self.cfg.judge_agent or self.cfg.agent, self.ws, self.run_dir / f"judge-{round_no}.jsonl",
                                effort=self.cfg.effort, label="judge") as sess:
            text = _render("judge", **self.kw(n_inputs=len(inputs), features=feats, requirements=reqs)).split("## Ground rules")[0]
            r = await sess.prompt(text, images=inputs + renders, timeout_s=DESIGN_TURN_S)
        self.rec.agent_result(stage, r)
        rep = await self.gates(None, ["fidelity.judge"])
        self.rec.gate_round(stage, rep)
        try:
            data = json.loads((self.ws / "rea" / "fidelity.json").read_text())
        except Exception:  # noqa: BLE001
            data = {}
        self.rec.stage(stage).setdefault("scores", []).append(data.get("overall_score"))
        self.rec.stage(stage)["score"] = data.get("overall_score")
        return {"report": rep, "data": data}

    async def film(self, render_first: bool = False) -> None:
        """The film critic (owner, 8 Nov: someone has to watch the film). The deterministic checks (film.check) replay
        every frame against the meshes; a fresh CopperPilot session per round looks at the frames, says what would
        confuse a viewer and changes rea/film.yaml (rest pose, viewer side, explode directions); the film is
        re-rendered and looked at again. A design cause goes to the enclosure session; a renderer cause fails
        film.review with the critic's report."""
        from . import film as F
        from . import render

        if not self.cfg.video or render.video_style(self.ws) != "cinema":
            return
        stage = "film"
        with self.rec.timed(stage):
            if render_first or not (self.ws / F.FILM_LOG).exists():
                await asyncio.to_thread(run_isolated, _render_film, self.ws)
            previous = ""
            for rnd in range(1, FILM_ROUNDS + 1):
                rep, sheets = await asyncio.to_thread(run_isolated, _film_material, self.ws, self.run_dir / f"film-{rnd}")
                self.rec.event(stage, "checks", round=rnd, errors=rep.get("errors"), warnings=rep.get("warnings"),
                               metrics=rep.get("metrics"))
                log = json.loads((self.ws / F.FILM_LOG).read_text())
                spec = load_spec(self.ws)
                checks = "\n".join([f"- ERROR: {e}" for e in rep.get("errors", [])]
                                    + [f"- warning: {w}" for w in rep.get("warnings", [])]) or "- all pass"
                fy = self.ws / F.FILM_YAML
                text = _render("film_critic", **self.kw(
                    product_name=spec.product.name, product_summary=spec.product.summary or "",
                    frame_why=log.get("why", ""), table_up=[round(x, 3) for x in log.get("table_up", [])],
                    facing=[round(x, 3) for x in log.get("facing", [])],
                    view=f"spec.view up {spec.view.up}, front {spec.view.front}",
                    direction=fy.read_text().strip() if fy.exists() else "{}", checks=checks, previous=previous,
                    round=rnd)).split("## Ground rules")[0]
                before = F.direction_digest(self.ws)
                old = self.ws / F.FILM_REVIEW
                if old.exists():
                    # The critic read the last build's review from disk and repeated it word for word (desktop i18's
                    # "board deep in the case" after v123 had brought the board out); v125 moved it into the run
                    # folder and the critic found it there. v126: it is deleted (git keeps it); only its verdict is
                    # logged, and the critic starts from the frames.
                    try:
                        prev = json.loads(old.read_text())
                        self.rec.event(stage, "previous_review", verdict=prev.get("verdict"),
                                       findings=len(prev.get("findings", []) or []))
                    except (OSError, ValueError):
                        pass
                    old.unlink()
                async with AgentSession(self.cfg.judge_agent or self.cfg.agent, self.ws,
                                        self.run_dir / f"film-critic-{rnd}.jsonl", effort=self.cfg.effort,
                                        label="film") as sess:
                    r = await sess.prompt(text, images=[Path(x) for x in sheets], timeout_s=FIX_TURN_S)
                self.rec.agent_result(stage, r)
                try:
                    review = json.loads((self.ws / F.FILM_REVIEW).read_text())
                except (OSError, ValueError):
                    review = {}
                findings = review.get("findings", []) or []
                self.rec.event(stage, "critic", round=rnd, verdict=review.get("verdict"),
                               findings=[f"{f.get('severity')} {f.get('time_s')}s {f.get('shot')}: {f.get('issue')}"
                                         for f in findings][:20])
                changed = F.direction_digest(self.ws) != before
                design = [f for f in findings if f.get("severity") == "P0" and f.get("cause") == "design"]
                if design and rnd < FILM_ROUNDS:
                    items = "\n".join(f"- {f.get('issue')} (fix: {f.get('fix', '')})" for f in design)
                    r = await self._mech_prompt(await self._mech_session("mechanical-film"), (
                        "The build film's critic found these problems that come from the design (the 3D models or the "
                        "assembly directions in rea/spec.yaml), not from the film:\n" + items + "\n\nFix them in the "
                        "enclosure, the purchased-part models or the assembly steps, and keep every integration gate "
                        f"passing ({self.rhw} gates <workspace> --stage integration)."))
                    self.rec.agent_result(stage, r)
                    changed = True
                if not changed:
                    break
                _git_commit(self.ws, f"rea: film direction, critic round {rnd}")
                await asyncio.to_thread(run_isolated, _render_film, self.ws)
                previous = ("**Last round you found** (and changed rea/film.yaml; this is the re-render):\n"
                            + "\n".join(f"- {f.get('severity')} at {f.get('time_s')} s ({f.get('shot')}): "
                                         f"{f.get('issue')} -> {f.get('fix', '')}" for f in findings))
            rep = await self.gates(None, ["video.build", "film.motion", "film.review"])
            self.rec.gate_round(stage, rep)
            self.rec.stage(stage)["verdict"] = rep["verdict"]

    async def film_only(self, render: bool = True) -> dict:
        """rea-hw film: re-render a finished build's stills and film (unless ``render`` is off and a film log exists)
        and run the film critic on it."""
        self.rec = Recorder(self.run_dir, self.cfg)
        self.sessions = {}
        if not self.cfg.prompt and (self.ws / "inputs" / "prompt.md").exists():
            self.cfg.prompt = (self.ws / "inputs" / "prompt.md").read_text()
        status = "ok"
        try:
            async with self.stack:
                await self.film(render_first=render)
            status = "pass" if self.rec.stage("film").get("verdict") == "PASS" else "fail"
        except Exception as exc:  # noqa: BLE001
            self.rec.event("film", "error", error=f"{type(exc).__name__}: {exc}")
            status = "error"
        _git_commit(self.ws, f"rea: build film re-rendered and reviewed ({status})")
        return self._finish(status)

    async def _mech_session(self, name: str):
        """The mechanical agent's session, replaced (and re-briefed) when its conversation is full."""
        sess = self.sessions.get("mechanical")
        if sess is None or getattr(sess, "exhausted", False) or getattr(sess, "failed", False):
            sess = await self.session(self.cfg.mech_agent or self.cfg.agent, name)
            # The brief rides on the session's first real prompt (_mech_prompt). As its own turn it ran the full 45
            # minutes on laptop i12's resume, its result unused, and the integration prompt that followed hit "A turn
            # is already running".
            sess._brief = ("You are taking over the enclosure work on this product; the files on disk hold the work "
                           "so far. Your brief:\n\n" + _render("mechanical", **self.kw()) + "\n\n---\n\n")
            self.sessions["mechanical"] = sess
        return sess

    async def _mech_prompt(self, sess, text: str):
        """Prompt the enclosure session (with its takeover brief the first time); a failed turn retires the session,
        because the hosted turn may still be running."""
        brief = getattr(sess, "_brief", "")
        sess._brief = ""
        r = await sess.prompt(brief + text, timeout_s=FIX_TURN_S)
        if r.error:
            sess.failed = True
        return r

    async def _ensure_reviews(self, stage: str) -> None:
        """The pipeline, not an agent, owns the design review: before the final gates, every board whose review
        summary is missing or was made for an older design is reviewed again (desktop i10's mouse agent deleted
        build/rea/review-main.json so review.design skipped instead of failing)."""
        import shutil as _sh

        from . import kicad
        from .review import review_state

        await self._schematic_reviews_refresh(stage)
        if not self.cfg.review or not _sh.which("copper-pilot") or not (self.ws / "rea" / "spec.yaml").exists():
            return
        spec = load_spec(self.ws)
        projects = kicad.find_projects(self.ws, spec.product.slug, [b.id for b in spec.sub_boards])
        for bid, proj in projects.items():
            state = review_state(self.ws, proj, bid)
            if state == "current":
                continue
            self.rec.event(stage, "review_refresh", board=bid, reason=state)
            summary = await self._run_review(stage, proj, bid)
            self.rec.event(stage, "review", round="final", board=bid, verdict=summary.get("verdict"),
                           p0=summary.get("p0"), p1=summary.get("p1"))

    def _open_review_findings(self) -> bool:
        for f in (self.ws / "build" / "rea").glob("review-*.json"):
            rv = json.loads(f.read_text())
            # P1s too since v115: camera i1's judge liked the design and stopped with 3 review P1s open
            if any(x.get("severity") in ("P0", "P1") and x.get("grounded", True) for x in rv.get("findings", [])):
                return True
        return False

    async def _revise_from_judge(self, data: dict, k: int, electrical_only: bool = False, head: str | None = None,
                                 stage: str = "judge", review_p0: bool = True, all_boards: bool = False) -> None:
        """Route each failing verdict to its owner. Wrong/too-small parts go back to scope (spec amended and
        re-locked), then electrical and mechanical fix in parallel, then integration."""
        items = [x for x in data.get("requirements", []) if x.get("verdict") in ("not_met", "partial")]
        items += [x for x in data.get("features", []) if x.get("verdict") in ("wrong", "missing", "approximate")]
        by_owner: dict[str, list[str]] = {"mechanical": [], "electrical": [], "scope": []}
        for x in items:
            by_owner.get(x.get("owner", "mechanical"), by_owner["mechanical"]).append(
                f"- {x.get('id')}: {x.get('verdict')} - {x.get('note', '')}")
        # Datasheet-review P0s still open after the per-board review rounds ride along with the judge's electrical
        # items, so they are fixed in this revision instead of only failing `review.design` at the end.
        per_board: dict[str, list[str]] = {}
        for f in sorted((self.ws / "build" / "rea").glob("review-*.json")) if review_p0 else []:
            rv = json.loads(f.read_text())
            bid = rv.get("board", f.stem.removeprefix("review-"))
            for x in rv.get("findings", []):
                if x.get("severity") in ("P0", "P1") and x.get("grounded", True):  # P1s too since v115 (owner, 2 Nov)
                    per_board.setdefault(bid, []).append(f"- [design review {x.get('severity')}] {x.get('title')}: "
                                                         f"{(x.get('suggested_action') or '')[:300]}")
        diffs = "\n".join(f"- {d}" for d in data.get("top_differences", []))
        head = head or (f"An independent reviewer compared renders of the design with the input photos and the user's request "
                f"and scored it {data.get('overall_score')}/10 (form {data.get('form_score')}, requirements "
                f"{data.get('requirements_score')}). Most important differences:\n{diffs}\n\n")
        self.rec.event(stage, "revise", owners={o: len(v) for o, v in by_owner.items()})
        if by_owner["scope"]:
            sess = await self.session(self.cfg.agent, f"rescope-{k + 1}")
            msg = (head + "These need a different part or architecture in `rea/spec.yaml` (you own the spec in this step):\n"
                   + "\n".join(by_owner["scope"]) + "\n\nAmend the spec: change the parts/purchased modules/board/"
                   "placement/requirements needed, keep everything else, record each change in `decisions`, check parts "
                   f"with `{self.rhw} parts search`, and make `{self.rhw} gates . --stage scope` pass. Do not touch "
                   "hardware/ or case/.")
            r = await sess.prompt(msg, timeout_s=FIX_TURN_S)
            self.rec.agent_result(stage, r)
            rep = await self.gates(["scope"])
            self.rec.gate_round(stage, rep)
            if rep["verdict"] != "FAIL":
                shutil.copy(self.ws / "rea" / "spec.yaml", self.ws / "rea" / "spec.locked.yaml")
                self.rec.event(stage, "spec_relocked")
                _git_commit(self.ws, f"rea: spec amended after review round {k + 1}")
                by_owner["electrical"].append("- the spec was amended (see `decisions` and `git diff HEAD~1 rea/spec.yaml`); "
                                              "bring the schematic and PCB in line with it")
                by_owner["mechanical"].append("- the spec was amended (see `git diff HEAD~1 rea/spec.yaml`); "
                                              "bring the enclosure in line with it")
        jobs = []
        # Electrical work goes to the agent that owns each board: judge items (no board named) to the main board,
        # open design-review P0s to the board they were found on.
        spec = load_spec(self.ws)
        multi = bool(spec.sub_boards)
        for bid in ([b for b, _, _ in spec.boards()] if all_boards else ["main"]):
            per_board.setdefault(bid, [])[:0] = by_owner["electrical"]
        for bid, lines in per_board.items():
            if not lines:
                continue
            sess = self.sessions.get(f"electrical:{bid}") or (self.sessions.get("electrical") if bid == "main" else None)
            full = sess if sess is not None and getattr(sess, "exhausted", False) else None
            if full is not None:
                sess = None  # full conversation: brief a new agent below
            if sess is None:
                sess = await self.replace_session(full, self.cfg.agent, f"electrical-{bid}-rev{k + 1}")
                lines = [_render("electrical", **self.kw(**self._board_kw(spec, bid))), "", "---", ""] + lines
            flag = f" --board {bid}" if multi else ""
            fit = ",".join(BOARD_FIT_GATES)
            msg = head + f"Electrical items for {'board ' + bid if multi else 'the board'}:\n" + "\n".join(lines) + (
                f"\n\nFix them in hardware/ and keep `{self.rhw} gates . --stage electrical,sourcing --only {fit}{flag}` "
                "passing: the enclosure is built around this board now, so a moved or swapped connector, contact or "
                "switch must still meet its opening, cable, charger or button.")
            # The fit gates ride along: band i7's review fix shortened its charging contacts and left the charger
            # 6 mm away, and only the post-revision integration check (owned by the case agent) saw it.
            jobs.append(self.agent_loop(f"electrical:{bid}" if multi else "electrical", sess, msg, [],
                                        ["electrical", "sourcing"], BOARD_FIT_GATES, self.cfg.fix_rounds,
                                        board=bid if multi else None))
        if not electrical_only:
            mech_items = by_owner["mechanical"] or ["- improve overall form towards the photos"]
            msg = head + "Enclosure items:\n" + "\n".join(mech_items) + (
                f"\n\nFix them in case/generate_case.py and keep `{self.rhw} gates . --stage mechanical` passing.")
            jobs.append(self.agent_loop("mechanical", await self._mech_session(f"mechanical-rev{k + 1}"), msg,
                                        self.inputs(), ["mechanical"],
                                        None, self.cfg.fix_rounds))
        await asyncio.gather(*jobs)
        rep = await self.gates(None, ["mech.meshes", "mech.openings", "integration.assembly", "integration.cables", "integration.actuators", "integration.ports", "integration.mating", "integration.band", "integration.retention", "integration.battery_fill", "integration.rf", "integration.camera_view", "integration.containment", "spec.locked", "spec.valid"])
        self.rec.gate_round(stage, rep)
        if rep["verdict"] == "FAIL":  # a resumed build has no enclosure session yet: open one (v118, laptop i12)
            r = await self._mech_prompt(await self._mech_session("mechanical-int"),
                                        _render("integrate", **self.kw(report=_short_report(rep))))
            self.rec.agent_result(stage, r)
        from . import fab

        spec = load_spec(self.ws)
        await asyncio.to_thread(fab.build_package, self.ws, spec.fab.profile)

    async def _apply_owner_feedback(self) -> None:
        """Owner changes on a resumed build: the spec is amended first, then every board and the enclosure."""
        text = self.cfg.owner_feedback.strip()
        done = self.ws / "rea" / "owner_feedback.applied.md"
        if not text or (done.exists() and done.read_text().strip() == text):
            return  # already applied: a later resume of the same build must not redo it
        stage = "owner"
        with self.rec.timed(stage):
            self.rec.event(stage, "owner_feedback", chars=len(text))
            data = {"requirements": [{"id": "owner", "verdict": "not_met", "owner": o, "note": "see the owner's list above"}
                                     for o in ("scope", "electrical", "mechanical")]}
            head = ("The owner reviewed the last build and asks for these changes. They override earlier decisions; "
                    "do the parts that concern you and leave the rest:\n\n" + text + "\n\n")
            # Laptop i12: the owner moved the battery from 1S to 2S. The old review P0s were about the 1S power path,
            # so they stay out of this round (the boards are re-reviewed afterwards).
            await self._revise_from_judge(data, -1, head=head, stage=stage, review_p0=False, all_boards=True)
            done.write_text(text + "\n")
            _git_commit(self.ws, "rea: owner feedback applied")

    async def judge(self) -> None:
        from . import render

        stage = "judge"
        if not (self.ws / "docs" / "render-front.png").exists():
            self.rec.event(stage, "skipped", reason="no renders")
            return
        if read_mount(self.ws).get("mount") == "internal":
            # v150: the reference photos never show an internal board; it is judged on fit (board.fit) instead.
            # Its datasheet-review findings still get their revise rounds.
            self.rec.event(stage, "skipped", reason="internal board: judged on fit (board.fit)")
            with self.rec.timed(stage):
                await self._ensure_reviews(stage)
            return
        with self.rec.timed(stage):
            # a resumed run skips the electrical stage, and with it the per-board review: review now, so the
            # revise loop below sees any open P0 (desktop i10's computer reached the judge never reviewed)
            await self._ensure_reviews(stage)
            res = await self._judge_once(1)
            for k in range(self.cfg.fidelity_rounds):
                judged_ok = res["report"]["verdict"] == "PASS"
                # A design the judge likes can still have open datasheet-review P0s: keep revising (electrical only).
                # (sessions are opened on demand: a resumed run has none, and must still revise)
                if judged_ok and not self._open_review_findings():
                    break
                await self._revise_from_judge(res["data"], k, electrical_only=judged_ok)
                # re-review boards the revision changed, so the next check sees which P0s are really closed
                await self._ensure_reviews(stage)
                await asyncio.to_thread(run_isolated, render.stills, self.ws)
                await self._build_video(stage)
                res = await self._judge_once(k + 2)
            self.rec.stage(stage)["verdict"] = res["report"]["verdict"]

    async def quote(self) -> None:
        """What five units cost to make at JLC, line by line (`fab/quote.json`, `fab/QUOTE.md`). The price model reads
        the finished design and prices each item against JLC's services and limits; then a fresh session checks it
        against the design files and the web (how each part should really be made, prices it can verify, what JLC
        cannot do) and the model runs again with that review. The build's verdict does not depend on it."""
        from . import quote as Q

        if not self.cfg.quote:
            return
        stage = "quote"
        with self.rec.timed(stage):
            try:
                review_file = self.ws / Q.REVIEW
                review_file.unlink(missing_ok=True)  # the review belongs to the design as it is now
                first = await asyncio.to_thread(Q.build, self.ws)
                build = self.ws / "build" / "rea"
                build.mkdir(parents=True, exist_ok=True)
                (build / "quote-facts.json").write_text(json.dumps(await asyncio.to_thread(Q.facts, self.ws), indent=1, default=str))
                shutil.copy(Q.DATA / "capabilities.yaml", build / "jlc-capabilities.yaml")
                self.rec.event(stage, "estimate", total=first["total"], per_unit=first["per_unit"], by_basis=first["by_basis"],
                               warnings=len(first["warnings"]))
                if not self.cfg.review:
                    return
                text = _render("quote", **self.kw(quantity=Q.QUANTITY, review_file=Q.REVIEW)).split("## Ground rules")[0]
                async with AgentSession(self.cfg.judge_agent or self.cfg.agent, self.ws, self.run_dir / "quote.jsonl",
                                        effort=self.cfg.effort, label="quote") as sess:
                    r = await sess.prompt(text, timeout_s=FIX_TURN_S)
                self.rec.agent_result(stage, r)
                if not review_file.exists():
                    self.rec.event(stage, "no_review", error=r.error or "the agent wrote no review file")
                    return
                final = await asyncio.to_thread(Q.build, self.ws)
                self.rec.event(stage, "reviewed", total=final["total"], per_unit=final["per_unit"], by_basis=final["by_basis"],
                               dropped=final.get("review_problems") or [], was=first["total"])
                self.rec.stage(stage).update(total=final["total"], basis=final["basis"])
            except AgentUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001 - an estimate that could not be made must not end the build
                self.rec.event(stage, "quote_error", error=f"{type(exc).__name__}: {exc}"[:400])
        _git_commit(self.ws, "rea: manufacturing estimate")

    async def final(self) -> dict:
        from . import readme

        stage = "final"
        with self.rec.timed(stage):
            await self._ensure_reviews(stage)
            rep = await self.gates()
            self.rec.gate_round(stage, rep)
            await asyncio.to_thread(readme.generate, self.ws)
            proc = await asyncio.to_thread(subprocess.run, [self.python, "-m", "pytest", "-q", "tests"], cwd=self.ws,
                                           capture_output=True, text=True)
            tail = proc.stdout.strip().splitlines()[-1:] if proc.stdout else []
            self.rec.stage(stage).update(verdict=rep["verdict"], counts=rep["counts"], pytest=tail)
        _git_commit(self.ws, f"rea: build complete ({rep['verdict']})")
        return rep

    # --------------------------------------------------------------------------- run
    async def run(self) -> dict:
        cfg = self.cfg
        missing = missing_runtime(cfg.video)
        if missing:
            # v69-v82's frozen venvs were built with `uv pip install .` (no extras): tablet i2's package step had no
            # renders and no video, and the judge was skipped ("no renders"), 13 hours into the run.
            raise RuntimeError(f"missing runtime modules {missing}: install rea-hardware with the [video,cad] extras")
        if not (cfg.resume and (self.ws / "rea" / "spec.yaml").exists()):
            init_workspace(self.ws, cfg.images, cfg.prompt, fab=cfg.fab, force=True)
        relaxed = relax_stale_via_ring(self.ws)
        if cfg.brand_denylist:
            (self.ws / "rea" / "brand_denylist.txt").write_text("\n".join(cfg.brand_denylist) + "\n")
        if cfg.video_style != "classic":
            (self.ws / "rea" / "video.yaml").write_text(f"style: {cfg.video_style}\n")
        write_mount(self.ws, cfg.mount, cfg.envelope_mm)
        if not cfg.prompt and (self.ws / "inputs" / "prompt.md").exists():
            cfg.prompt = (self.ws / "inputs" / "prompt.md").read_text()
        elif cfg.prompt and cfg.resume:
            # Camera i1: the example prompt was rewritten after the owner's camera and 6-layer decisions, the agents got
            # the new text but the design review (and the open-source export) read the workspace's old copy, so every
            # review round raised "diverges from prompt.md" against the owner's own changes.
            cur = self.ws / "inputs" / "prompt.md"
            if cur.exists() and cur.read_text().strip() != cfg.prompt.strip():
                cur.write_text(cfg.prompt.strip() + "\n")
                _git_commit(self.ws, "rea: inputs/prompt.md refreshed from the example prompt")
        self.rec = Recorder(self.run_dir, cfg)
        self._start_budget()
        with contextlib.suppress(OSError):
            installed = install_skills(self.ws, self.rhw)
            if installed:
                self.rec.event("scope", "skills_installed", skills=installed)
        if relaxed:
            self.rec.event("scope", "via_ring_rule_relaxed", projects=relaxed)
        if cfg.resume:
            # v155: a board made before boards were centred on their drawing sheet is moved there once, as a whole,
            # so `board.contract` does not send an agent round to do it by hand.
            self._centre_boards()
        self.sessions: dict[str, AgentSession] = {}
        self.is_system = False
        status = "ok"
        try:
            async with self.stack:
                await self.scope()
                if cfg.resume and cfg.owner_feedback and not self.is_system:
                    await self._apply_owner_feedback()
                if cfg.stop_after == "scope":
                    return self._finish("stopped_after_scope")
                if self.is_system:
                    status = await self.run_system()
                    return self._finish(status)
                if cfg.parallel:
                    res = await asyncio.gather(self.electrical(), self.mechanical(), return_exceptions=True)
                    for r in res:
                        if isinstance(r, AgentUnavailable):
                            raise r
                    for name, r in zip(("electrical", "mechanical"), res, strict=True):
                        if isinstance(r, Exception):
                            self.rec.event(name, "stage_error", error=f"{type(r).__name__}: {r}"[:300])
                            await (self.electrical() if name == "electrical" else self.mechanical())
                else:
                    await self.electrical()
                    await self.mechanical()
                if cfg.stop_after == "parallel":
                    return self._finish("stopped_after_parallel")
                empty = self._empty_boards()
                if empty:
                    # quantum-linux-kit-oss: integration, package and the judge ran against two boards that held only
                    # mounting holes; the integration agent wrote that down and the electrical agent was sent back for
                    # another 90-minute turn. Resume (`--resume`) picks the electrical work up where it is.
                    self.rec.event("electrical", "boards_empty", boards=empty)
                    return self._finish("electrical_failed")
                await self.integrate()
                await self.package()
                if cfg.judge:
                    await self.judge()
                await self.film()
                await self.quote()
                rep = await self.final()
                status = "pass" if rep["verdict"] == "PASS" else "fail"
        except AgentUnavailable as exc:
            # Nothing is packaged, filmed or judged from here: the design on disk is as the last real turn left it,
            # and `--resume` carries on once the agent answers again.
            self.rec.event("pipeline", "agent_unavailable", error=str(exc), turns=AGENT_DEAD_TURNS)
            status = "agent_unavailable"
            self.rec.metrics["error"] = f"agent unavailable: {exc}"
        except Exception as exc:  # noqa: BLE001
            self.rec.event("pipeline", "error", error=f"{type(exc).__name__}: {exc}")
            status = "error"
            self.rec.metrics["error"] = f"{type(exc).__name__}: {exc}"
        return self._finish(status)

    async def run_system(self) -> str:
        """Build every module as its own full rea build, in parallel, then integrate the system."""
        from dataclasses import replace

        from . import readme, render
        from . import system as S

        sys_ = S.load_system(self.ws)
        mods = S.init_modules(self.ws, sys_, self.cfg.prompt)
        self.rec.event("modules", "start", modules=[m.id for m, _ in mods])

        async def one(m, mws):
            sub = replace(self.cfg, workspace=mws, images=[], prompt=(mws / "inputs" / "prompt.md").read_text(),
                          label=f"{self.cfg.label}-{m.id}".strip("-"), brand_denylist=[], stop_after=None)
            metrics = await Pipeline(sub).run()
            return m.id, metrics

        with self.rec.timed("modules"):
            results = await asyncio.gather(*(one(m, w) for m, w in mods), return_exceptions=True)
        summary = {}
        for (m, _), r in zip(mods, results, strict=True):
            if isinstance(r, Exception):
                summary[m.id] = {"status": "error", "error": f"{type(r).__name__}: {r}"[:300]}
            else:
                summary[m.id] = {"status": r[1].get("status"), "elapsed_s": r[1].get("elapsed_s")}
        self.rec.metrics["modules"] = summary
        if any(v.get("status") == "agent_unavailable" for v in summary.values()):
            raise AgentUnavailable("a module build stopped because the agent could not be reached")
        self.rec.event("modules", "done", summary=summary)
        films = [self.ws / "modules" / m.id / "docs" / "build-video.mp4" for m, _ in mods]

        async def integrate() -> None:
            try:
                await asyncio.to_thread(run_isolated, _system_film, self.ws, [str(f) for f in films])
            except Exception as exc:  # noqa: BLE001
                self.rec.event("system", "render_error", error=f"{type(exc).__name__}: {exc}"[:300])
            await asyncio.to_thread(readme.generate_system, self.ws)

        with self.rec.timed("system"):
            # v166: refresh the top-level scope report; one written before the scope agent chose a system kept a stale
            # spec.valid FAIL in Builder's check list for the whole build.
            await self.gates(["scope"])
            rep = await self.gates(["system"])
            self.rec.gate_round("system", rep)
            await integrate()
        if self.cfg.judge:
            await self._system_judge(sys_)
        rep = await self.gates(["system"], ["fidelity.judge"])
        rep = await self._system_fix(sys_, rep, integrate)
        self.rec.gate_round("final", rep)
        self.rec.stage("final").update(verdict=rep["verdict"], counts=rep["counts"])
        await asyncio.to_thread(readme.generate_system, self.ws)
        _git_commit(self.ws, f"rea: system build complete ({rep['verdict']})")
        return "pass" if rep["verdict"] == "PASS" else "fail"

    async def _system_fix(self, sys_, rep: dict, integrate) -> dict:
        """System gates and the system judge get fix rounds too. Until v112 the system stage only reported: desktop
        i18 ended with the keyboard cable routed through the keyboard and a fidelity score of 5 (the standing
        keyboard hid the media slot), and every resume would have ended the same way."""
        stage = "system_fix"
        for k in range(SYSTEM_FIX_ROUNDS):
            if rep["verdict"] == "PASS":
                break
            failing = [x for x in rep["results"] if x["status"] in ("FAIL", "ERROR")]
            judge = ""
            with contextlib.suppress(OSError):
                judge = (self.ws / "rea" / "fidelity.json").read_text()[:6000]
            before = _work_digest(self.ws) + "".join(_work_digest(self.ws / "modules" / m.id) for m in sys_.modules
                                                     if (self.ws / "modules" / m.id).exists())
            text = (f"This product is a system of separately built modules (rea/system.yaml; each module is its own "
                    f"rea workspace under modules/<id>/). The system gates or the system judge failed (round {k + 1}"
                    f" of {SYSTEM_FIX_ROUNDS}). Fix the causes, not the checks:\n\n{_short_report(rep)}\n\n"
                    + (f"The system judge (rea/fidelity.json):\n{judge}\n\n" if judge else "")
                    + "- Desk layout, cables between modules and how the modules sit together: rea/system.yaml. "
                    f"Check with `{self.rhw} gates . --stage system`.\n"
                    "- A module's own design (its case, its boards): edit it in modules/<id>/ and re-run "
                    f"`{self.rhw} gates modules/<id>` until it passes, so system.modules reads a current verdict.\n"
                    "- Make the system renders show what the photos show (nothing hiding a must-match feature).\n"
                    "The pipeline re-renders, re-judges and re-runs the gates after your turn.")
            async with AgentSession(self.cfg.agent, self.ws, self.run_dir / f"{stage}-{k}.jsonl",
                                    effort=self.cfg.effort, label=stage) as sess:
                r = await sess.prompt(text, timeout_s=FIX_TURN_S)
            self.rec.agent_result(stage, r)
            changed = before != _work_digest(self.ws) + "".join(
                _work_digest(self.ws / "modules" / m.id) for m in sys_.modules if (self.ws / "modules" / m.id).exists())
            await integrate()
            if self.cfg.judge:
                await self._system_judge(sys_)
            rep = await self.gates(["system"], ["fidelity.judge"])
            self.rec.gate_round(stage, rep)
            if not changed:
                self.rec.event(stage, "fix_stalled", round=k)
                break
        return rep

    async def _system_judge(self, sys_) -> None:
        stage = "judge"
        renders = [self.ws / "docs" / f"render-{n}.png"
                   for n in ("front", "rear", "iso", "exploded", "left", "right", "inside", "inside-under", "actuators", "ports")]
        renders = [r for r in renders if r.exists()]
        with self.rec.timed(stage):
            inputs = self.inputs()
            feats = "\n".join(f"- {f.id}: {f.name} ({f.kind}, {f.view} view)" for f in sys_.fidelity.must_match)
            reqs = "\n".join(f"- {r.id}: {r.text} -> {r.how_met}" for r in sys_.requirements) or "- (none)"
            async with AgentSession(self.cfg.judge_agent or self.cfg.agent, self.ws, self.run_dir / "judge-system.jsonl",
                                    effort=self.cfg.effort, label="judge") as sess:
                text = _render("judge", **self.kw(n_inputs=len(inputs), features=feats, requirements=reqs)).split(
                    "## Ground rules")[0]
                text += ("\n\nThis product was built as separate modules; their own reports are in "
                         "modules/<id>/rea/fidelity.json and modules/<id>/README.md. Judge the whole system: are all "
                         "modules present, do they look like the photos together, is the power path complete?")
                r = await sess.prompt(text, images=inputs + renders, timeout_s=DESIGN_TURN_S)
            self.rec.agent_result(stage, r)
            try:
                self.rec.stage(stage)["score"] = json.loads((self.ws / "rea" / "fidelity.json").read_text()).get(
                    "overall_score")
            except Exception:  # noqa: BLE001
                pass

    def _finish(self, status: str) -> dict:
        self.rec.flush(status=status, finished=time.strftime("%Y-%m-%dT%H:%M:%S"))
        latest = self.ws / "rea" / "runs" / "latest"
        with contextlib.suppress(OSError):
            if latest.is_symlink() or latest.exists():
                latest.unlink()
            latest.symlink_to(self.run_dir.name)
        return self.rec.metrics


def build(cfg: BuildConfig) -> dict:
    return asyncio.run(Pipeline(cfg).run())


def load_example(name_or_path: str) -> tuple[list[Path], str, dict]:
    """examples/<name>/{inputs/*, prompt.md, example.yaml} -> (images, prompt, meta)."""
    p = Path(name_or_path).expanduser()
    if not p.exists():
        for root in (Path.cwd() / "examples", Path(__file__).resolve().parents[2] / "examples"):
            if (root / name_or_path).exists():
                p = root / name_or_path
                break
        else:
            raise FileNotFoundError(f"example '{name_or_path}' not found (pass a path to an examples/<name> dir)")
    meta = yaml.safe_load((p / "example.yaml").read_text()) if (p / "example.yaml").exists() else {}
    images_dir = Path(meta.get("images_dir", p / "inputs")).expanduser()
    if not images_dir.is_absolute():
        images_dir = p / images_dir
    images = sorted(x for x in images_dir.iterdir() if x.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
    prompt = (p / "prompt.md").read_text()
    return images, prompt, meta


def copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
