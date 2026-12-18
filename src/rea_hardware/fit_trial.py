"""Run one placement/escape plan under a wall clock budget, outside the source project.

python -m rea_hardware.fit_trial design.kicad_pcb plan.json --trial-dir NEW --max-seconds 120
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from . import escape_fit as fit
from . import route_trial
from . import routing as rt


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(command):
    status = subprocess.run(command, capture_output=True, text=True)
    if status.returncode:
        raise ValueError(f"{command[0]} exited {status.returncode}: {(status.stderr or status.stdout)[-1200:]}")


def _drc(board, output, stage):
    flags = {"baseline": [], "fill": ["--refill-zones", "--save-board"],
             "saved": [], "refill": ["--refill-zones"]}
    path = output / (stage + ".json")
    _run(["kicad-cli", "pcb", "drc", "--format", "json", "--schematic-parity", "--severity-all",
          "--output", str(path), *flags[stage], str(board)])
    raw = json.loads(path.read_bytes())
    fields = ["violations", "schematic_parity", "unconnected_items", "ignored_checks"]
    if not {"error", "warning"} <= set(raw.get("included_severities", [])) or any(
            not isinstance(raw.get(k), list) for k in fields):
        raise ValueError("Incomplete KiCad DRC report")
    report = {k: len(raw[k]) for k in fields}
    return {"counts": report, "clean": not any(report.values()),
            "remaining": {k: raw[k][:12] for k in fields if raw[k]}}


def _save(path, report):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, allow_nan=False, indent=2)+"\n")
    tmp.replace(path)


def _worker(root, opts):
    source = Path(opts["pcb"])
    out = root / "stage"
    out.mkdir()
    report = {"discarded": True, "status": "blocked", "checks": {}, "source_sha256": _digest(source)}

    def stage(name, next_step):
        report.update(stage=name, next=next_step)
        _save(root / "progress.json", report)

    try:
        stage("copy", "Supply the board, project, design rules and matching schematic together")
        cfg = fit.Plan.model_validate_json(Path(opts["plan"]).read_bytes())
        if not source.with_suffix(".kicad_pro").is_file() or not source.with_suffix(".kicad_sch").is_file():
            raise ValueError("Missing KiCad project or schematic")
        pro = json.loads(source.with_suffix(".kicad_pro").read_bytes())
        if pro.get("board", {}).get("design_settings", {}).get("drc_exclusions"):
            raise ValueError("Project has DRC exclusions")
        checks = report["checks"]
        project = out / "hardware"
        shutil.copytree(source.parent, project, ignore=shutil.ignore_patterns(
            ".git", "*.lck", "*.kicad_prl", "*-backups", "fp-info-cache"))
        pcb = project / source.name
        if _digest(pcb) != report["source_sha256"]:
            raise ValueError("Source changed during snapshot")
        stage("baseline", "Start from a clean saved board with no ignored checks")
        checks["baseline"] = _drc(pcb, out, "baseline")
        if not checks["baseline"]["clean"]:
            raise ValueError("Source DRC failed")
        source_board = rt.load(pcb)
        stage("measure", "Check the DDR loads, routing and board stack")
        report["before"] = fit._measure(source_board, cfg)
        report["before"]["land_margin_mm"] = fit._margins(source_board, cfg, [])
        report["before"]["ball_gaps"] = fit._ball_clearance(source_board, cfg)
        stage("solve", "Reduce the move, free a bend or shrink the motion region")
        result = fit._plan(source_board, cfg, opts["max_seconds"])
        motion = result.pop("motion_nm", [])
        report["solve"] = result
        if result["status"] != "proposed":
            report["status"] = result["status"]
            raise ValueError(result["reason"])
        if not motion:
            raise ValueError("No layout change at KiCad precision")
        report["placements_nm"] = {ref: v for ref, v in motion if isinstance(ref, str)}
        report["copper_points"] = len(motion)-len(report["placements_nm"])
        stage("apply", "Check KiCad Python and item locks")
        _save(out / "motion-nm.json", motion)
        _run([opts["pcbnew_python"], str(Path(__file__).with_name("_apply_fit.py")), str(pcb),
              str(out / "motion-nm.json")])
        for name in ["fill", "saved", "refill"]:
            stage(name, "Review failing endpoints and protect the conflicting copper")
            checks[name] = _drc(pcb, out, name)
            if not checks[name]["clean"]:
                raise ValueError(f"KiCad {name} rejected the proposal")
        stage("compare", "Reduce displacement or preserve the affected pair")
        final = rt.load(pcb)
        fit._verify_motion(source_board, final, motion)
        report["after"] = fit._measure(final, cfg)
        gaps = fit._ball_clearance(final, cfg)
        report["after"]["ball_gaps"] = gaps
        for pin, target in cfg.ball_track_mm.items():
            if gaps[pin] is not None and gaps[pin]["gap_mm"] < target - 1e-9:
                raise ValueError(f"{pin} ball clearance below requested limit")
        # Check both moved original contacts and newly covered terminations.
        original = fit._margins(source_board, cfg, motion)
        arrived = fit._margins(final, cfg, [])
        margins = {key: min(original[key], arrived[key]) for key in cfg.land_margin_mm}
        report["after"]["land_margin_mm"] = margins
        for pin, target in cfg.land_margin_mm.items():
            if margins[pin] < target - 1e-7:
                raise ValueError(f"{pin} land margin below requested limit")
        report["skew_regressions"] = list(fit._regressions(report["before"], report["after"], cfg))
        if report["skew_regressions"]:
            raise ValueError("Remeasured skew outside the plan")
        if _digest(source) != report["source_sha256"]:
            raise ValueError("Source changed during trial")
        counts = Counter(p.net for p in final.pads if p.net)
        report.update(status="verified_trial", discarded=False, stage="complete",
                      result_sha256=_digest(pcb), complete_nets=sorted(n for n, count in counts.items() if count >= 2),
                      single_pad_nets=sum(x == 1 for x in counts.values()), partial_nets=[],
                      next="Review changed geometry, coupling, return coverage and manufacturing gates before adoption")
        _save(out / "plan.json", cfg.model_dump(mode="json"))
        _save(out / "trial.json", report)
    except (ValueError, OSError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        report.update(reason=str(exc), discarded=True)
        _save(root / "progress.json", report)
        return 124 if report["status"] == "timeout" else 2
    return 0


def trial(args):
    start = time.monotonic()
    source = Path(args.pcb).resolve(strict=True)
    dest = Path(args.trial_dir).resolve()
    if (dest.exists() or Path(args.trial_dir).is_symlink() or dest.is_relative_to(source.parent)
            or not dest.parent.is_dir()):
        raise SystemExit("Choose a new trial directory outside the source project with an existing parent")
    if not math.isfinite(args.max_seconds) or args.max_seconds <= 0:
        raise SystemExit("Set a finite positive wall clock budget")
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".fit-") as td:
        root = Path(td)
        _save(root / "options.json", {**vars(args), "pcb": str(source)})
        try:
            code = route_trial._run([sys.executable, "-m", "rea_hardware.fit_trial", "--worker", td],
                                    args.max_seconds - (time.monotonic()-start))
        except subprocess.TimeoutExpired:
            code = 124
        elapsed = time.monotonic() - start
        if elapsed > args.max_seconds:
            code = 124
        if code:
            progress = root / "progress.json"
            report = json.loads(progress.read_bytes()) if progress.exists() else {
                "stage": "startup", "next": "Allow time for startup and preflight"}
            report.update(status="timeout" if code == 124 else "blocked", discarded=True, elapsed_s=elapsed)
            print(json.dumps(report))
            return code
        if dest.exists() or dest.is_symlink():
            raise SystemExit("Trial destination appeared during the run")
        path = root / "stage/trial.json"
        report = json.loads(path.read_bytes())
        report["elapsed_s"] = elapsed
        _save(path, report)
        path.parent.rename(dest)
        print(json.dumps(report))
        return 0


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        root = Path(sys.argv[2])
        return _worker(root, json.loads((root / "options.json").read_bytes()))
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("pcb")
    p.add_argument("plan")
    p.add_argument("--trial-dir", required=True)
    p.add_argument("--max-seconds", type=float, required=True)
    p.add_argument("--pcbnew-python", default="/usr/bin/python3")
    return trial(p.parse_args())


if __name__ == "__main__":
    sys.exit(main())
