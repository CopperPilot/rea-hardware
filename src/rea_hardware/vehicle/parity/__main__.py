"""CLI for the reference-parity gate.

    python -m rea_hardware.vehicle.parity validate              # check the reference manifest
    python -m rea_hardware.vehicle.parity calibrate [--write]   # fit the wheel-outline cameras (write them back)
    python -m rea_hardware.vehicle.parity run [--only ids]      # measured checks + sheets + sim scorecard -> parity.*
    python -m rea_hardware.vehicle.parity judge                 # CopperPilot judge over ACP -> judge.json -> parity.*
    python -m rea_hardware.vehicle.parity judge --prepare-only  # only write the judge prompts
    python -m rea_hardware.vehicle.parity judge --from FILE     # use a judgement made elsewhere (JSON schema in judge.py)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import gate


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m rea_hardware.vehicle.parity")
    ap.add_argument("--out", default=str(gate.OUT))
    ap.add_argument("--manifest", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    c = sub.add_parser("calibrate")
    c.add_argument("--write", action="store_true", help="write the fitted cameras into references.yaml")
    c.add_argument("--only", default="")
    r = sub.add_parser("run")
    r.add_argument("--only", default="")
    r.add_argument("--no-render", action="store_true")
    j = sub.add_parser("judge")
    j.add_argument("--agent", default="copper-pilot")
    j.add_argument("--effort", default="auto")
    j.add_argument("--server", default="test.copperpilot.ai")
    j.add_argument("--batch", type=int, default=5)
    j.add_argument("--parallel", type=int, default=3)
    j.add_argument("--only", default="")
    j.add_argument("--prepare-only", action="store_true")
    j.add_argument("--from", dest="from_file", default=None)
    a = ap.parse_args(argv)
    out = Path(a.out)
    only = [x for x in getattr(a, "only", "").split(",") if x]
    from . import manifest as MF

    if a.cmd == "validate":
        errs = MF.validate(MF.load(a.manifest))
        print("\n".join(errs) or "manifest OK")
        return 1 if errs else 0
    if a.cmd == "calibrate":
        from . import model_geom as G

        facts = G.gather(with_static=False)
        res = gate.calibrate_refs(MF.load(a.manifest), facts, write=a.write, only=only or None)
        print(json.dumps(res, indent=1))
        return 0
    if a.cmd == "run":
        res = gate.run(out, a.manifest, render=not a.no_render, only=only or None)
    else:
        if a.prepare_only:
            for p in gate.prepare_judge(out, a.batch):
                print(p)
            return 0
        from . import judge as J

        if a.from_file:
            fn = J.stub_judge(json.loads(Path(a.from_file).read_text()))
        else:
            fn = J.acp_judge(a.agent, a.effort, a.server)
        res = gate.judge(out, fn, batch=a.batch, parallel=a.parallel, only=only or None)
    v = res["verdict"]
    print(f"parity {v['parity']}  phase {v['phase']}  measured failures {len(v['measured_failures'])}  "
          f"unapproved deviations {len(v['unapproved_deviations'])}  sim failures {len(v['sim_failures'])}")
    print(f"report: {out / 'parity.md'}")
    return 0 if v["phase"] == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
