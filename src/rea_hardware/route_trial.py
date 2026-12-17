"""Run a verified hs-route experiment in a disposable checkout under one wall clock budget."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time


def _run(command, seconds):
    with subprocess.Popen(command, start_new_session=True) as proc:
        try:
            return proc.wait(timeout=max(0, seconds))
        finally:
            if proc.poll() is None:
                if os.name == "posix":
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    proc.kill()


def trial(args):
    started = time.monotonic()
    src, dest = Path(args.pcb).resolve(), Path(args.trial_dir).absolute()
    if not math.isfinite(args.max_seconds) or args.max_seconds <= 0:
        raise SystemExit("trial requires a finite positive --max-seconds")
    if args.no_verify or args.dry_run:
        raise SystemExit("trial needs KiCad verification and an output board")
    if dest.exists():
        raise SystemExit("choose a new trial directory")
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".hs-trial-") as tmp:
        root = Path(tmp)
        config = root / "args.json"
        config.write_text(json.dumps({**vars(args), "fn": None, "pcb": str(src)}, default=str))
        try:
            status = _run([sys.executable, "-m", "rea_hardware.route_trial", str(config)],
                      args.max_seconds - (time.monotonic() - started))
        except subprocess.TimeoutExpired:
            snapshot = root / "before.json"
            before = None
            if snapshot.is_file():
                try:
                    before = json.loads(snapshot.read_text())
                except json.JSONDecodeError:
                    pass
            print(json.dumps({"status": "timeout", "discarded": True, "before": before,
                              "next": "try one pair or a smaller layer set" if before else
                                      "allow more time for KiCad preflight"}))
            return 124
        if status:
            print(json.dumps({"status": "discarded", "exit": status}))
            return status
        if dest.exists():
            raise SystemExit("trial destination appeared during routing")
        (root / "candidate").rename(dest)
        print((dest / "trial.json").read_text())
        return 0


def worker(config):
    from argparse import Namespace
    from . import cli, hispeed, hsroute, routing

    args = Namespace(**json.loads(config.read_text()))
    src = Path(args.pcb)
    ws = cli._ws_of(src, args.workspace)
    root = config.parent / "candidate"
    root.mkdir()
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        f = src.with_suffix(ext)
        if f.is_file():
            shutil.copy2(f, root / f.name)
    board = root / src.name
    bd = routing.load(board)
    patterns = cli._csv(args.nets)
    if not patterns:
        only = cli._csv(args.group)
        patterns = [n for g in cli._groups_for(ws, args.board)
                    if not only or any(k.lower() in g.name.lower() for k in only) for n in g.nets]
    nets = hispeed.match(sorted(bd.nets()), patterns)
    if not nets:
        raise SystemExit("trial matched no nets")
    before = hsroute._uncapped_connectivity(board, nets)
    (root.parent / "before.json").write_text(json.dumps(before))
    args.pcb = str(board)
    args.workspace = str(ws) if (ws / "rea" / "spec.yaml").exists() else None
    args.trial_dir = None
    args._trial_report = {}
    if getattr(args, "center_vias", False):
        from .center_vias import trial as center_trial
        after, report = center_trial(board, bd, nets, args, before)
    else:
        if cli.cmd_hs_route(args):
            return 2
        after = hsroute._uncapped_connectivity(board, nets)
        report = args._trial_report
    report.pop("backup", None)
    final = routing.load(board)
    delta = {"vias": len(final.vias) - len(bd.vias), "tracks": len(final.tracks) - len(bd.tracks),
             "length_mm": round(sum(t.length for t in final.tracks) - sum(t.length for t in bd.tracks), 4)}
    result = {"before": before, "after": after, "routing": report, "delta": delta}
    (root / "trial.json").write_text(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(worker(Path(sys.argv[1])))
