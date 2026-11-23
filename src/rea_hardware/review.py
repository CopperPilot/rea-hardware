"""Hosted design review: run `copper-pilot validate` on one board and summarise its findings.

ERC/DRC prove a board is drawn consistently; they cannot tell that a 20-pin header will not mate with a 200-pin
compute module, or that a USB-C port without CC pull-ups will never power up. CopperPilot's validate graph
reviews architecture, power tree and boot path against datasheets. rea runs it per board once the board passes
its deterministic gates, feeds P0/P1 findings back to that board's electrical agent, and records the result
for the `review.design` gate.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import tempfile
import time
from pathlib import Path

REVIEWER_TIMEOUT_S = 3600
DEFAULT_CHECKS = "arch.review"


def _copy_board(project, dest: Path) -> Path:
    src = project.pro.parent
    for f in (project.pro, project.sch, project.pcb):
        if f.exists():
            shutil.copy(f, dest / f.name)
    for extra in ("fp-lib-table", "sym-lib-table"):
        if (src / extra).exists():
            shutil.copy(src / extra, dest / extra)
    # project-local libraries the lib tables point at (${KIPRJMOD}/*.kicad_sym, e.g. rea_refs.kicad_sym): without
    # them kicad-cli cannot export the netlist and the review errors (desktop i10 mouse, every rea_refs board)
    for lib in list(src.glob("*.kicad_sym")) + list(src.glob("*.kicad_dru")):
        shutil.copy(lib, dest / lib.name)
    for sub in src.iterdir():
        if sub.is_dir() and (sub.suffix in (".pretty", ".3dshapes") or sub.name in ("libs", "lib", "3d", "3dmodels")):
            shutil.copytree(sub, dest / sub.name, dirs_exist_ok=True)
    for sch in src.glob("*.kicad_sch"):
        if not (dest / sch.name).exists():
            shutil.copy(sch, dest / sch.name)  # hierarchical sheets
    return dest


def _design_names(project) -> tuple[set[str], set[str]]:
    """(refdes, net names) on the board, upper-case, nets with and without KiCad's hierarchical path prefix."""
    refs: set[str] = set()
    nets: set[str] = set()
    for f in (project.pcb, project.sch):
        if f.exists():
            text = f.read_text(errors="replace")
            for name in re.findall(r'\(net\s+(?:\d+\s+)?"([^"]*)"', text):
                nets.add(name.upper())
                nets.add(name.rsplit("/", 1)[-1].upper())
            for name in re.findall(r'\(label\s+"([^"]*)"', text) + re.findall(r'\(global_label\s+"([^"]*)"', text):
                nets.add(name.upper())
            refs.update(r.upper() for r in re.findall(r'\(property\s+"Reference"\s+"([^"]+)"', text))
    return refs, nets


def reground(finding: dict, refs: set[str], nets: set[str]) -> bool:
    """copper-pilot marks a finding ungrounded when its refs/nets are not in its design index; KiCad 10 names nets
    "/RAIL" while reviewers cite "RAIL", so re-check against the board ourselves before discarding anything."""
    loc = finding.get("locator") or {}
    want_refs = [r.upper() for r in loc.get("refs") or []]
    want_nets = [n.upper().lstrip("/") for n in loc.get("nets") or []]
    return all(r in refs for r in want_refs) and all(n in nets for n in want_nets)


_MISSING = re.compile(r"\b(missing|absent|not (present|included|implemented|in the (kicad )?project))\b", re.I)


def _sibling_boards(workspace: Path, project) -> dict[str, set[str]]:
    """Other board projects in the workspace (hardware/ and hardware/<id>/): id -> its reference designators."""
    from types import SimpleNamespace

    out: dict[str, set[str]] = {}
    own = project.pro.parent.resolve()
    hw = Path(workspace) / "hardware"
    for d in [hw, *(x for x in hw.iterdir() if x.is_dir())] if hw.exists() else []:
        if d.resolve() == own:
            continue
        sch = sorted(d.glob("*.kicad_sch"))
        if not sch:
            continue
        pcb = next(iter(sorted(d.glob("*.kicad_pcb"))), d / "none.kicad_pcb")
        refs, _ = _design_names(SimpleNamespace(pcb=pcb, sch=sch[0]))
        out["main" if d == hw else d.name] = refs
    return out


def _claims_sibling_missing(finding: dict, siblings: dict[str, set[str]], own_refs: set[str]) -> str | None:
    """The sibling board a 'something is missing' finding is really about, else None."""
    text = f"{finding.get('title', '')} {finding.get('detail', '')}"
    if not siblings or not _MISSING.search(text):
        return None
    for bid, sib_refs in siblings.items():
        if re.search(rf"\b{re.escape(bid)}\b", text, re.I):
            return bid
        cited = [r.upper() for r in (finding.get("locator") or {}).get("refs") or []]
        if cited and all(r in sib_refs and r not in own_refs for r in cited):
            return bid
    return None


def design_digest(project) -> str:
    """Hash of a board's project file, schematic sheets and PCB: which design a review summary belongs to. The
    project file holds the net classes and rules (since v117: camera i1's net-class fix for a review P1 left the
    digest unchanged, so two review rounds were cache hits on the old design and the loop ended)."""
    import hashlib

    h = hashlib.sha1()
    for f in [project.pro] + sorted(project.pro.parent.glob("*.kicad_sch")) + [project.pcb]:
        if f.exists():
            h.update(f.read_bytes())
    return h.hexdigest()


def review_state(workspace: Path, project, board_id: str) -> str:
    """'current' if build/rea/review-<board>.json reviewed this exact design, else 'missing', 'error' or 'stale'."""
    f = Path(workspace) / "build" / "rea" / f"review-{board_id}.json"
    if not f.exists():
        return "missing"
    try:
        d = json.loads(f.read_text())
    except ValueError:
        return "missing"
    if d.get("verdict") == "ERROR":
        return "error"  # the review never ran: not a record of anything
    return "current" if d.get("design_digest") == design_digest(project) else "stale"


SIBLING_SCH_MAX = 500_000  # bytes: daughterboard schematics ride along; a large main-board one does not


def other_boards_context(workspace: Path, board_id: str, build: Path) -> list[str]:
    """A multi-board product's other boards, for the reviewer: since v119 (tablet i2's reviews raised "the USB-C
    daughterboard design files are missing" as a P0 in three of five rounds, and laptop i12's the same for its
    usb_left and audio_right boards: each review saw one board and took functions on the others as absent)."""
    from . import kicad
    from .spec import load_spec

    try:
        spec = load_spec(workspace)
        if not spec.sub_boards:
            return []
        projects = kicad.find_projects(workspace, spec.product.slug, [b.id for b in spec.sub_boards])
    except Exception:  # noqa: BLE001 - no readable spec: nothing to add
        return []
    names = {"main": "main board"} | {b.id: b.name or b.id for b in spec.sub_boards}
    lines = [f"# This product has {len(projects)} boards; this review covers `{board_id}` only",
             "", "The other boards are separate KiCad projects with their own design reviews. A function that sits on "
             "another board (named below) is not missing from the product; check the interface to it instead.", ""]
    extra: list[str] = []
    for bid, proj in projects.items():
        if bid == board_id:
            continue
        lines.append(f"- `{bid}` ({names.get(bid, bid)}): {proj.sch.relative_to(workspace)}")
        if proj.sch.exists() and proj.sch.stat().st_size <= SIBLING_SCH_MAX:
            extra.append(str(proj.sch))
    links = []
    for c in spec.cables:
        ends = [getattr(e, "part", "") for e in (getattr(c, "a", None), getattr(c, "b", None)) if e is not None]
        if any(":" in e for e in ends):
            links.append(f"- cable `{c.id}`: {' <-> '.join(ends)}")
    if links:
        lines += ["", "Board-to-board cables (`pcba` is the main board, `pcba:<id>` another board):", *links]
    note = build / f"other-boards-{board_id}.md"
    note.write_text("\n".join(lines) + "\n")
    return [str(note), *extra]


# copper-pilot's default config runs arch.review at Intelligence effort, which CopperPilot refuses on a free plan
# ("Upgrade to a paid plan to use Intelligence.", HTTP 402). Since v157 the review then runs at Balanced, like the
# agents do (acp/client.py), and every later review in this build starts there.
PLAN_REFUSED = re.compile(r"paid plan to use intelligence|INTELLIGENCE_EFFORT_REQUIRED", re.I)
FALLBACK_EFFORT = "balanced"
_effort: str | None = None  # None: copper-pilot's per-check default (Intelligence for arch.review)
# Since v159 the fallback outlives the process: Builder restarts a build many times a day, and each new process paid
# a refused Intelligence call first. It is kept in the workspace for EFFORT_MEMORY_S, so a plan upgraded since is
# tried at Intelligence again within the day.
EFFORT_FILE = "design-review-effort.json"  # not review-*.json: those are read as the boards' reviews
EFFORT_MEMORY_S = 12 * 3600


# CopperPilot's usage-limit refusals ("You have reached the current usage window. Usage limit resets at ...").
USAGE_REFUSED = re.compile(r"reached the current usage window|usage limit resets|reached your weekly usage|"
                           r"weekly usage limit|usage limit reached", re.I)


def usage_refused(summary: dict) -> str:
    """The refusal line when the review errored on the account's usage limit, else "". Retrying cannot help until
    the limit lifts; the build has to wait for it (or have it reset), like an agent turn that hits it."""
    if summary.get("verdict") != "ERROR":
        return ""
    text = f"{summary.get('log_tail') or ''}\n{summary.get('error') or ''}"
    for line in text.splitlines():
        if USAGE_REFUSED.search(line):
            return re.sub(r"^\s*ERROR\s+\S+\s+(P\d=\d+\s*)*", "", line).strip()[:400]
    return ""


def plan_refused(summary: dict) -> bool:
    """The check errored because the account's plan does not allow Intelligence."""
    return bool(PLAN_REFUSED.search(f"{summary.get('log_tail') or ''}\n{summary.get('error') or ''}"))


def _remembered_effort(workspace: Path) -> str | None:
    """The effort an earlier review in this workspace fell back to, while it is recent (else None)."""
    f = Path(workspace) / "build" / "rea" / EFFORT_FILE
    try:
        d = json.loads(f.read_text())
        if time.time() - float(d.get("at") or 0) < EFFORT_MEMORY_S and d.get("effort") == FALLBACK_EFFORT:
            return FALLBACK_EFFORT
    except (OSError, ValueError, TypeError):
        pass
    return None


def _remember_effort(workspace: Path, reason: str) -> None:
    build = Path(workspace) / "build" / "rea"
    build.mkdir(parents=True, exist_ok=True)
    (build / EFFORT_FILE).write_text(json.dumps({"effort": FALLBACK_EFFORT, "at": time.time(), "reason": reason}))


def _refusal_line(summary: dict) -> str:
    for line in f"{summary.get('log_tail') or ''}\n{summary.get('error') or ''}".splitlines():
        if PLAN_REFUSED.search(line):
            return re.sub(r"^\s*ERROR\s+\S+\s+(P\d=\d+\s*)*", "", line).strip()[:300]
    return ""


async def run_review(workspace: Path, project, board_id: str, checks: str = DEFAULT_CHECKS,
                     timeout_s: float = REVIEWER_TIMEOUT_S + 600, attempts: int = 2) -> dict:
    """Run the review; a hosted failure of the check itself (no findings, check ERROR) is retried once. A plan that
    refuses Intelligence is not a failure: the review runs again at Balanced (not counted as an attempt).

    Only the review's outcome is written to build/rea/review-<board>.json. Before v159 the refused Intelligence attempt
    was written there as an ERROR and stayed for the 8-20 min the Balanced review took; Builder's orchestrator read it
    as "the design review is broken on this plan" and filed a blocker (issue p4svv7dj986m) for reviews that passed."""
    global _effort
    if _effort is None:
        _effort = _remembered_effort(workspace)
    summary: dict = {}
    fallback = ""
    attempt = 0
    while attempt < attempts:
        summary = await _run_review_once(workspace, project, board_id, checks, timeout_s, effort=_effort)
        if summary.get("verdict") != "ERROR":
            break
        if _effort != FALLBACK_EFFORT and plan_refused(summary):
            _effort = FALLBACK_EFFORT
            fallback = _refusal_line(summary) or "Intelligence refused for this plan"
            _remember_effort(workspace, fallback)
            continue
        if usage_refused(summary):
            break  # refused for the usage limit: a retry now is refused too (v158)
        attempt += 1
        summary["attempts"] = attempt
    if _effort:
        summary["effort"] = _effort
    if fallback:
        summary["effort_fallback"] = fallback
    build = Path(workspace) / "build" / "rea"
    build.mkdir(parents=True, exist_ok=True)
    (build / f"review-{board_id}.json").write_text(json.dumps(summary, indent=1, default=str))
    return summary


async def _run_review_once(workspace: Path, project, board_id: str, checks: str = DEFAULT_CHECKS,
                           timeout_s: float = REVIEWER_TIMEOUT_S + 600, effort: str | None = None) -> dict:
    # absolute: copper-pilot runs kicad-cli from inside the snapshot, so a relative --out lands the netlist there
    # and intake reports "did not write netlist.xml"
    workspace = Path(workspace).resolve()
    build = workspace / "build" / "rea"
    build.mkdir(parents=True, exist_ok=True)
    out_dir = build / f"validate-{board_id}"
    context = [str(p) for p in (workspace / "rea" / "spec.yaml", workspace / "inputs" / "prompt.md") if p.exists()]
    context += other_boards_context(workspace, board_id, build)
    owner = workspace / "rea" / "owner_feedback.applied.md"
    if owner.exists():  # since v116: the reviewer judged camera i1 against the prompt alone and flagged the owner's changes
        decisions = build / "owner-decisions.md"
        decisions.write_text("# Owner decisions made after the prompt\n\nThe product owner asked for these changes "
                             "after reviewing an earlier build. Where they differ from the prompt, they win and are "
                             "not a divergence to report.\n\n" + owner.read_text())
        context.append(str(decisions))
    summary: dict = {"board": board_id, "checks": checks, "design_digest": design_digest(project)}
    with tempfile.TemporaryDirectory(prefix=f"rea-review-{board_id}-") as td:
        snap = _copy_board(project, Path(td))
        # copper-pilot waits reviewer.timeout_s (default 1800 s) for a hosted reviewer; arch.review on a large CM5
        # board needs longer (desktop i10/i12 and laptop i7 timed out at 1800 s, repeatedly)
        cfg = build / "validate-config.yaml"  # outside the snapshot copper-pilot copies
        cfg.write_text(f"extends: default\nreviewer:\n  timeout_s: {REVIEWER_TIMEOUT_S}\n")
        cmd = ["copper-pilot", "validate", str(snap), "--only", checks, "--gate", "full", "--out", str(out_dir),
               "--config", str(cfg)]
        if effort:
            cmd += ["--effort", effort]  # a run option wins over the check's own effort in copper-pilot
        if context:
            cmd += ["--context", *context]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.STDOUT)
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
            summary["exit_code"] = proc.returncode
            summary["log_tail"] = out.decode(errors="replace")[-1500:]
        except (FileNotFoundError, asyncio.TimeoutError) as exc:
            summary.update(verdict="ERROR", error=f"{type(exc).__name__}: {exc}")
            return summary
    # run_review writes build/rea/review-<board>.json once it has the outcome (v159)
    return summarize(workspace, project, board_id, checks, summary)


def summarize(workspace: Path, project, board_id: str, checks: str = DEFAULT_CHECKS, summary: dict | None = None) -> dict:
    """Read the latest `copper-pilot validate` report for a board into rea's review summary (re-grounded)."""
    workspace = Path(workspace)
    out_dir = workspace / "build" / "rea" / f"validate-{board_id}"
    summary = summary if summary is not None else {"board": board_id, "checks": checks}
    runs = sorted((out_dir / "runs").glob("*/report.json")) if (out_dir / "runs").exists() else []
    if not runs:
        summary.update(verdict="ERROR", error="validate produced no report")
    else:
        report = json.loads(runs[-1].read_text())
        errored = [r.get("check_id") for r in report.get("results", []) if r.get("status") == "ERROR"]
        if errored:
            # The check itself failed (e.g. a hosted "CopperPilot ran into an error"): no findings is not "clean".
            summary.update(verdict="ERROR", error=f"review check(s) {errored} errored; see "
                           f"{runs[-1].with_name('REPORT.md').relative_to(workspace)}")
            return summary
        refs, nets = _design_names(project)
        siblings = _sibling_boards(workspace, project)
        findings = []
        for r in report.get("results", []):
            for f in r.get("findings", []) or []:
                row = {k: f.get(k) for k in ("severity", "title", "detail", "suggested_action", "locator",
                                             "evidence", "confidence")} | {"check": r.get("check_id")}
                row["grounded"] = f.get("grounded") is not False or reground(f, refs, nets)
                if row["grounded"] and f.get("grounded") is False:
                    row["regrounded"] = True  # copper-pilot's index missed KiCad 10 "/NET" names
                    row["title"] = re.sub(r"^\[UNGROUNDED:[^\]]*\]\s*", "", row["title"] or "")
                other = _claims_sibling_missing(f, siblings, refs)
                if row["grounded"] and other:
                    # each board is reviewed alone: "the front sub-board is missing" is not a finding about this board
                    row["grounded"] = False
                    row["sibling"] = other
                    row["note"] = f"refers to board '{other}', which is a separate project in this workspace"
                findings.append(row)
        sev = [f["severity"] for f in findings if f["grounded"]]
        # A finding about a sibling board is not this board's to fix (laptop i11: "audio_board and sensor_board are
        # missing" went to the main board's fix agent as an unverified P0 and kept the review rounds going).
        loose = [f["severity"] for f in findings if not f["grounded"] and not f.get("sibling")]
        verdict = report.get("verdict")
        if sev.count("P0") and verdict != "FAIL":
            verdict = "FAIL"  # blocking findings, whatever copper-pilot's grounding concluded
        summary.update(verdict=verdict, p0=sev.count("P0"), p1=sev.count("P1"), p2=sev.count("P2"),
                       ungrounded_p0=loose.count("P0"), ungrounded_p1=loose.count("P1"),
                       sibling_findings=sum(1 for f in findings if f.get("sibling")),
                       regrounded=sum(1 for f in findings if f.get("regrounded")),
                       findings=findings, report=str(runs[-1].with_name("REPORT.md").relative_to(workspace)))
    return summary


def open_items(summary: dict) -> list[dict]:
    items = [f for f in summary.get("findings", []) if f["severity"] in ("P0", "P1") and not f.get("sibling")]
    items.sort(key=lambda f: (not f.get("grounded", True), f["severity"]))
    return items


SAVE_TO_HARDWARE = ("Turns are cut at 45 minutes and only the files under hardware/ count: if you work on a staging copy, copy each result back into hardware/ as soon as it checks out (laptop i12's usb_left lost two 45-minute turns of GND stitching to a staging copy that never reached hardware/).")


def fix_prompt(summary: dict, rhw: str, board_flag: str, items: list[dict] | None = None,
               part: tuple[int, int] | None = None) -> str:
    """The review-fix brief. ``items``/``part``: one batch of the findings (short turns survive hosted failures)."""
    items = open_items(summary) if items is None else items
    lines = [f"- [{f['severity']}{'' if f.get('grounded', True) else ', unverified: check it against the board first'}] "
             f"{f['title']}\n  why: {(f.get('detail') or '')[:600]}\n  action: "
             f"{(f.get('suggested_action') or '')[:400]}" for f in items[:14]]
    batch = (f" This is batch {part[0]} of {part[1]}: fix only these now; the rest follow in the next turn."
             if part and part[1] > 1 else "")
    return ("An independent datasheet-level design review of your board (CopperPilot validate, "
            f"{summary.get('checks')}) found these blocking problems.{batch} Fix every one in the schematic and PCB "
            "(different parts, values or connectors where needed). If a fix needs a part, value or net different from "
            "what `rea/spec.yaml` lists (`bom`, `electrical.nets_must_connect`), change the spec too and record why "
            "in `rea/spec_changes.yaml` (`<field path>: <reason>`): the board and the spec must never disagree, and "
            "the review checks the board against the spec. Keep board placement as the spec has it. Keep the "
            "deterministic gates passing "
            f"(`{rhw} gates . --stage electrical,sourcing{board_flag}`), and reply with what you changed. Before you "
            "finish, re-read each part you touched against its datasheet: a fix that adds a new fault (a regulator "
            "without headroom, a pin left floating, a rail shorted) is worse than none. " + SAVE_TO_HARDWARE + "\n\n"
            + "\n".join(lines))
