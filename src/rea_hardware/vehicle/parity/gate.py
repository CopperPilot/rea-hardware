"""Parity gate: measured checks + sheets (``run``), judge (``judge``), verdicts (``finalize``) -> parity.json / .md.

Verdicts:
* **parity** FAIL when a measured check fails and no approved DESIGN.md s12 row covers it, or the judge reports a
  difference no approved row covers (an "unapproved deviation").  PENDING while the judge has not run.  Else PASS.
* **phase** PASS only when parity PASSES and every simulation scorecard row passes and none is stale
  (DESIGN.md s12 rule: visual parity never replaces the simulations).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from . import checks as K
from . import deviations as DV
from . import manifest as MF
from . import scorecard as SC
from .camera import calibrate as fit_camera
from .camera import view_init

OUT = Path("/media/NG/rea-hardware/runs/mushak-phase1/parity")


def _jsonable(o):
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return _jsonable(o.tolist())
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, float) and o != o:
        return None
    return o


# --------------------------------------------------------------------------------------------- calibration
def calibrate_refs(refs, facts, write=False, only=None, scenes=None) -> dict:
    """Fit every wheel-outline / box-fit reference's camera; optionally write the cameras back into the manifest."""
    out = {}
    W = facts["wheels"]
    for r in refs:
        if only and r.id not in only:
            continue
        cal = r.calibration
        if cal.get("method") == "box-fit":
            from . import sheets as SH
            from .camera import calibrate_boxes

            if scenes is None:
                scenes = {}
            if r.panels not in scenes:
                scenes[r.panels] = SH.Scene(facts, panels=r.panels)
            sc = scenes[r.panels]
            boxes = {f["name"]: f["box"] for f in r.features}
            pairs = [(sc.feature_points(n), boxes[n]) for n in cal["fit_features"]]
            pairs = [(p, b) for p, b in pairs if p is not None]
            fp = tuple(cal.get("fov_prior", (50.0, 15.0)))
            c = calibrate_boxes(pairs, r.size, r.camera, fov_prior=fp)
            out[r.id] = c.as_dict()
            r.camera = c.camera
            r.fit = {"rms_px": round(c.rms_px, 1), "max_px": round(c.max_px, 1), "on": "boxes"}
            if write:
                MF.write_camera(r.id, c.camera, r.fit)
            continue
        if cal.get("method") != "wheel-outline":
            out[r.id] = {"method": "hand", "camera": r.camera.as_dict()}
            continue
        wp = cal["wheel_points"]
        wheels = [((W[w]["centre"], W[w]["radius"]), np.asarray(wp[w], float)) for w in ("front", "rear")]
        init = r.camera if r.camera else view_init(r.view)
        fp = tuple(cal.get("fov_prior", (35.0, 20.0)))
        c = fit_camera(wheels, r.size, init, fov_prior=fp)
        out[r.id] = c.as_dict()
        r.camera = c.camera
        r.fit = {"rms_px": round(c.rms_px, 1), "max_px": round(c.max_px, 1)}
        if write:
            MF.write_camera(r.id, c.camera, r.fit)
    return out


# --------------------------------------------------------------------------------------------- run
def run(out: Path = OUT, manifest: Path | None = None, sources=None, render: bool = True, only=None,
        recalibrate: bool = False) -> dict:
    """Measured checks, sheets and the sim scorecard.  Cameras come from the manifest (fitted by ``calibrate
    --write``); ``recalibrate`` refits the wheel-outline ones first."""
    from . import model_geom as G

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    facts = G.gather(sources)
    refs = MF.load(manifest)
    errs = MF.validate(refs)
    cal = calibrate_refs(refs, facts, write=False, only=None) if recalibrate else {
        r.id: r.fit for r in refs if r.fit and r.calibration.get("method") in ("wheel-outline", "box-fit")}
    checks = K.run_checks(facts)
    rows = DV.parse()
    rendered = {"name": facts["frame"].get("name"), "revision": facts["frame"].get("revision")}
    sim = SC.collect(Path(facts["frame"]["export"]).parent.parent, rendered, facts["frame"].get("yaml"))
    views = []
    scene_cache = {}
    for r in refs:
        if only and r.id not in only:
            continue
        v = {"id": r.id, "view": r.view, "caption": r.caption, "note": r.note, "phase": r.phase,
             "image": str(r.image), "camera": r.camera.as_dict(),
             "calibration": {"method": r.calibration.get("method"),
                             **({"fit_features": r.calibration["fit_features"]} if "fit_features" in r.calibration
                                else {}), **({"fit": cal.get(r.id)} if r.id in cal and
                                                                       "rms_px" in cal[r.id] else {})},
             "features": [dict(f) for f in r.features]}
        if render:
            from . import sheets as SH

            key = r.panels
            if key not in scene_cache:
                scene_cache[key] = SH.Scene(facts, panels=key)
            scene = scene_cache[key]
            W, H = r.size
            s = min(1.0, 1400 / max(W, H))
            size = (int(round(W * s)), int(round(H * s)))
            img, sil = _render(scene, r, size)
            for f in v["features"]:
                ob = scene.feature_box(f["name"], r.camera, (W, H))
                f["ours"] = ob
                f["iou"] = round(SH.iou(f["box"], ob), 2)
            fails = [c for c in checks if c.status == "FAIL" and r.id in c.views]
            fit = v["calibration"].get("fit")
            meth = r.calibration.get("method")
            cal_txt = ("camera: fitted by hand" if not fit else
                       f"camera: wheel-outline fit, RMS {fit['rms_px']} px over the tyre-edge points"
                       if meth == "wheel-outline" else
                       f"camera: labelled-box fit on {', '.join(r.calibration.get('fit_features', []))}, RMS "
                       f"{fit['rms_px']} px")
            footer = ["feature box overlap (IoU ref/ours): " + ", ".join(f"{f['name']} {f['iou']:.2f}"
                                                                         for f in v["features"])]
            footer += [f"measured FAIL: {c.title} = {K.fmt_value(c.value)} (target {c.target}, {c.tolerance})"
                       for c in fails[:5]]
            if r.note:
                footer.append("note: " + r.note[:170])
            title = f"{r.id}  [{r.view}]  {r.caption}"
            sub = (f"{cal_txt}  |  ours: frame {facts['frame']['name']} rev {facts['frame']['revision']}, shock from "
                   f"dynamics ({facts['dynamics_frame']['file']}), pack + gearbox exports")
            sheet = SH.make_sheet(r.image, img, sil, v["features"], title, sub, footer, out / "sheets" / f"{r.id}.png")
            v["sheet"] = str(sheet)
            if r.calibration.get("method") == "wheel-outline":
                from .camera import fit_ellipse

                ells = {w: fit_ellipse(np.asarray(p, float)) for w, p in r.calibration["wheel_points"].items()
                        if len(p) >= 5}
                v["calibration_overlay"] = str(SH.calibration_overlay(r.image, r.camera, facts, ells,
                                                                      out / "calibration" / f"{r.id}.png"))
        views.append(v)
    measured = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"), "seconds": round(time.time() - t0, 1),
        "manifest_errors": errs, "checks": [c.as_dict() for c in checks],
        "facts": {k: v for k, v in facts.items() if k not in ("members", "dynamics_members", "frame_points")},
        "views": views, "sim": [s.as_dict() for s in sim], "deviations": [d.as_dict() for d in rows],
    }
    prev = out / "parity.json"
    if prev.exists():
        try:
            old = json.loads(prev.read_text())
            measured["previous"] = {"generated": old.get("generated"),
                                    "checks": {c["id"]: {"value": c["value"], "status": c["status"]}
                                               for c in old.get("checks", [])}}
        except ValueError:
            pass
    (out / "measured.json").write_text(json.dumps(_jsonable(measured), indent=1))
    return finalize(out)


def _render(scene, r, size):
    if r.show or r.hide:
        keep = [it for it in scene.items if (not r.show or it[3] in r.show) and it[4] not in (r.hide or ())]
        saved, scene.items = scene.items, keep
        try:
            # a part on show (a wall) is not on the ground
            return scene.render(r.camera, size, floor=not r.show)
        finally:
            scene.items = saved
    return scene.render(r.camera, size)


# --------------------------------------------------------------------------------------------- judge
def judge(out: Path = OUT, judge_fn=None, batch: int = 5, parallel: int = 3, only=None) -> dict:
    from . import judge as J

    out = Path(out)
    m = json.loads((out / "measured.json").read_text())
    views = [v for v in m["views"] if v.get("sheet") and (not only or v["id"] in only)]
    fails = [c for c in m["checks"] if c["status"] == "FAIL"]
    judge_fn = judge_fn or J.acp_judge()
    res = J.run_batches(judge_fn, views, m["deviations"], fails, out, batch=batch, parallel=parallel)
    old = {}
    if (out / "judge.json").exists() and only:
        old = {v["id"]: v for v in json.loads((out / "judge.json").read_text()).get("views", [])}
    for v in res["views"]:
        old[v["id"]] = v
    res["views"] = list(old.values())
    res["generated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    (out / "judge.json").write_text(json.dumps(res, indent=1))
    return finalize(out)


def prepare_judge(out: Path = OUT, batch: int = 5) -> list[Path]:
    """Write the judge prompts without running a judge (for a manual CopperPilot / critic session)."""
    from . import judge as J

    out = Path(out)
    m = json.loads((out / "measured.json").read_text())
    views = [v for v in m["views"] if v.get("sheet")]
    fails = [c for c in m["checks"] if c["status"] == "FAIL"]
    paths = []
    (out / "judge").mkdir(parents=True, exist_ok=True)
    for k in range(0, len(views), batch):
        n = k // batch + 1
        p = out / "judge" / f"batch_{n}_prompt.md"
        p.write_text(J.build_prompt(views[k:k + batch], m["deviations"], fails, f"judge/batch_{n}.json", out))
        paths.append(p)
    return paths


# --------------------------------------------------------------------------------------------- verdicts
def verdict(checks: list[dict], deviations: list[dict], judgement: dict | None, sim: list[dict]) -> dict:
    rows = [DV.Deviation(**{k: d.get(k, "") for k in DV.COLUMNS}) for d in deviations]
    measured_fail, excused = [], []
    for c in checks:
        if c["status"] != "FAIL":
            continue
        r = DV.match_check(c, rows)
        if r:
            excused.append({"id": c["id"], "row": r.item})
        else:
            measured_fail.append(c["id"])
    unapproved, approved, scores = [], [], {}
    judge_state = "not run"
    if judgement is not None:
        judge_state = "ran" if not judgement.get("errors") else "ran with errors"
        for v in judgement.get("views", []):
            scores[v["id"]] = v.get("score")
            for d in v.get("differences") or []:
                row = DV.find_row(d.get("deviation"), rows)
                rec = {"view": v["id"], **d}
                if row is not None and row.approved:
                    approved.append({**rec, "row": row.item})
                else:
                    if d.get("deviation") and row is None:
                        rec["note"] = f"names {d.get('deviation')!r}, which is not a section 12 row"
                    elif row is not None:
                        rec["note"] = f"row {row.item!r} is not approved"
                    unapproved.append(rec)
    if measured_fail or unapproved:
        parity = "FAIL"
    elif judgement is None or judgement.get("errors"):
        parity = "PENDING"
    else:
        parity = "PASS"
    sim_bad = [s for s in sim if not (s["status"] in ("PASS", "REPORTED") and not s.get("stale"))]
    stale = [s for s in sim if s.get("stale")]
    phase = "PASS" if parity == "PASS" and not sim_bad else "FAIL"
    return {"parity": parity, "phase": phase, "measured_failures": measured_fail, "excused": excused,
            "unapproved_deviations": unapproved, "approved_deviations": approved, "scores": scores,
            "judge": judge_state, "sim_failures": [f"{s['area']}: {s['check']} ({s['status']}"
                                                   + (f", stale: {s['stale']}" if s.get('stale') else "") + ")"
                                                   for s in sim_bad],
            "stale": [f"{s['area']}: {s['check']}: {s['stale']}" for s in stale]}


def finalize(out: Path = OUT) -> dict:
    out = Path(out)
    m = json.loads((out / "measured.json").read_text())
    j = json.loads((out / "judge.json").read_text()) if (out / "judge.json").exists() else None
    if j is not None:  # a judgement of other sheets (stale views) is ignored
        ids = {v["id"] for v in m["views"]}
        j = {**j, "views": [v for v in j.get("views", []) if v["id"] in ids]}
    v = verdict(m["checks"], m["deviations"], j, m["sim"])
    res = {**m, "verdict": v, "judgement": j}
    (out / "parity.json").write_text(json.dumps(_jsonable(res), indent=1))
    (out / "parity.md").write_text(report_md(res))
    return res


# --------------------------------------------------------------------------------------------- report
def _val(v):
    return K.fmt_value(v)


def report_md(r: dict) -> str:
    v = r["verdict"]
    L = ["# mushak-e-scooter reference parity + simulation scorecard", "",
         f"Generated {r['generated']}.  Phase verdict: **{v['phase']}**  (parity **{v['parity']}**, simulations "
         f"**{'PASS' if not v['sim_failures'] else 'FAIL'}**)", "",
         "Rule (DESIGN.md s12): a phase passes only when the parity gate passes AND the full simulation scorecard "
         "passes on the same model; stale simulation results count as failures.", ""]
    f = r["facts"]
    L += [f"Model: released frame **{f['frame'].get('name')} rev {f['frame'].get('revision')}** (rendered, "
          f"`{f['frame'].get('export')}`); dynamics on **{f['dynamics_frame'].get('file')}** "
          f"(rev {f['dynamics_frame'].get('revision')}); pack and gearbox from their exports.", ""]
    if r.get("manifest_errors"):
        L += ["**Manifest errors:**"] + [f"- {e}" for e in r["manifest_errors"]] + [""]
    # measured
    prev = (r.get("previous") or {}).get("checks", {})
    L += ["## 1. Measured checks", "",
          "| Status | Check | Ours | Target | Tolerance | Source / tolerance source | Before |",
          "|---|---|---|---|---|---|---|"]
    exc = {e["id"]: e["row"] for e in v["excused"]}
    for c in r["checks"]:
        st = c["status"] + (f" (excused: {exc[c['id']]})" if c["id"] in exc else "")
        p = prev.get(c["id"])
        before = f"{_val(p['value'])} {p['status']}" if p else ""
        L.append(f"| {st} | {c['title']} | {_val(c['value'])} {c['unit'] if c['unit'] not in ('-', '') else ''} | "
                 f"{_val(c['target'])} | {c['tolerance']} | {c['source']} / {c['tolerance_source']} | {before} |")
    L += [""]
    det = [c for c in r["checks"] if c["status"] == "FAIL" and c.get("detail")]
    if det:
        L += ["Failure details:", ""] + [f"- **{c['id']}**: {c['detail']}" for c in det] + [""]
    # judge
    L += ["## 2. Judge", ""]
    j = r.get("judgement")
    if not j:
        L += ["Not run yet: `python -m rea_hardware.vehicle.parity judge` (CopperPilot over ACP).  Prompts: "
              "`python -m rea_hardware.vehicle.parity judge --prepare-only`.", ""]
    else:
        if j.get("errors"):
            L += ["Judge errors:"] + [f"- {e}" for e in j["errors"]] + [""]
        L += ["| View | Score | Summary |", "|---|---|---|"]
        for jv in j.get("views", []):
            L.append(f"| {jv['id']} | {jv.get('score')} | {jv.get('summary', '')} |")
        L += ["", f"Unapproved deviations ({len(v['unapproved_deviations'])}):", ""]
        L += [f"- [{d['view']}] **{d.get('feature', '')}** ({d.get('severity')}): {d['description']}"
              + (f" _({d['note']})_" if d.get("note") else "") for d in v["unapproved_deviations"]] or ["- none"]
        if v["approved_deviations"]:
            L += ["", "Covered by approved section 12 rows:", ""]
            L += [f"- [{d['view']}] {d.get('feature', '')}: {d['description']} -> {d['row']}"
                  for d in v["approved_deviations"]]
        L += [""]
    # sim
    L += ["## 3. Simulation scorecard (same model)", "", "| Area | Check | Status | Value | Limit | Stale |",
          "|---|---|---|---|---|---|"]
    for s in r["sim"]:
        L.append(f"| {s['area']} | {s['check']} | {s['status']} | {s['value']} | {s['limit']} | {s.get('stale', '')} |")
    L += [""]
    # sheets
    L += ["## 4. Sheets with the relevant simulation numbers", ""]
    sim_rows = [SC.SimRow(**s) for s in r["sim"]]
    scores = v["scores"]
    for vw in r["views"]:
        if not vw.get("sheet"):
            continue
        fit = vw["calibration"].get("fit")
        meth = vw["calibration"].get("method")
        cal = ("hand-fitted camera" if not fit else
               f"{meth} fit RMS {fit['rms_px']} px (max {fit['max_px']} px)")
        L += [f"### {vw['id']}: {vw['view']}" + (f" (judge {scores[vw['id']]}/10)" if vw["id"] in scores else ""),
              "", f"{vw['caption']}.  Camera: {cal}." + (f"  Note: {vw['note']}" if vw.get("note") else ""), "",
              f"![{vw['id']}](sheets/{Path(vw['sheet']).name})", ""]
        L += ["Feature boxes (IoU reference / ours): " + ", ".join(f"{x['name']} {x.get('iou', 0):.2f}"
                                                                    for x in vw["features"]), ""]
        rel = SC.rows_for_view(sim_rows, vw["view"])
        if rel:
            L += ["| Sim | Status | Value |", "|---|---|---|"]
            L += [f"| {s.area}: {s.check} | {s.status}{' (stale)' if s.stale else ''} | {s.value} |" for s in rel]
            L += [""]
    # deviations
    L += ["## 5. DESIGN.md section 12 deviations (parsed)", "", "| Item | Ours | Why | Owner | Approved |",
          "|---|---|---|---|---|"]
    L += [f"| {d['item']} | {d['ours']} | {d['why']} | {d['owner']} | {d['approved']} |" for d in r["deviations"]]
    L += ["", "## 6. Verdict detail", "",
          f"- measured failures not covered by section 12: {', '.join(v['measured_failures']) or 'none'}",
          f"- unapproved judge deviations: {len(v['unapproved_deviations'])} (judge {v['judge']})",
          f"- simulation failures / missing / stale: {len(v['sim_failures'])}"]
    L += [f"  - {s}" for s in v["sim_failures"]]
    return "\n".join(L) + "\n"
