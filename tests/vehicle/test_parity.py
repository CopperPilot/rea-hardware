"""Reference-parity gate: manifest validity, camera calibration on a synthetic two-wheel image, measured checks on a
stub model, DESIGN.md section 12 parsing, judge plumbing with a stub judge, and the gate verdict logic."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from rea_hardware.vehicle.parity import checks as K
from rea_hardware.vehicle.parity import deviations as DV
from rea_hardware.vehicle.parity import gate
from rea_hardware.vehicle.parity import judge as J
from rea_hardware.vehicle.parity import manifest as MF
from rea_hardware.vehicle.parity.camera import (
    Camera,
    calibrate,
    camera_from_params,
    ellipses_from_dark_mask,
    fit_ellipse,
    params_from_camera,
    tyre_circle,
)

WB = 1.352
RF, RR = 0.2588, 0.2424
FRONT, REAR = (WB, 0.0, RF), (0.0, 0.0, RR)


# ------------------------------------------------------------------------------------------- manifest
def test_manifest_is_valid():
    refs = MF.load()
    assert len(refs) >= 27
    errs = MF.validate(refs, check_images=False)
    assert errs == [], errs
    ids = {r.id for r in refs}
    for need in ("chassis_side_render", "chassis_internal", "finished_3q", "platform_exploded", "boot_space",
                 "headlight", "taillight", *(f"wa{i:02d}" for i in range(1, 21))):
        assert need in ids
    side = next(r for r in refs if r.id == "chassis_side_render")
    assert side.view == "side-left" and side.calibration["method"] == "wheel-outline"
    assert {f["name"] for f in side.features} >= {"rear shock", "front wheel", "rear wheel"}


def test_manifest_validation_catches_errors():
    refs = MF.load()
    r = refs[0]
    r.view = "upside-down"
    r.features = [{"name": "x", "box": [10, 10, 5, 20]}]
    r.calibration = {"method": "wheel-outline", "wheel_points": {"front": [[1, 1]]}}
    errs = MF.validate([r, refs[1], refs[1]], check_images=False)
    joined = " ".join(errs)
    assert "view" in joined and "bad feature" in joined and "3 points" in joined and "duplicate" in joined


def test_write_camera_keeps_the_rest(tmp_path):
    p = tmp_path / "m.yaml"
    p.write_text(MF.MANIFEST.read_text())
    cam = Camera((1.0, 2.0, 3.0), (0.5, 0.0, 0.5), (0, 0, 1), 22.5)
    MF.write_camera("wa05", cam, {"rms_px": 1.5}, path=p)
    refs = MF.load(p)
    r = next(x for x in refs if x.id == "wa05")
    assert r.camera.position == (1.0, 2.0, 3.0) and r.camera.fov == 22.5 and r.fit == {"rms_px": 1.5}
    assert len(refs) == len(MF.load()) and "# Reference manifest" in p.read_text()


# ------------------------------------------------------------------------------------------- camera
def test_projection_matches_pyvista_convention():
    cam = Camera((0.7, 5.0, 0.5), (0.7, 0.0, 0.5), (0, 0, 1), 30.0)
    uv, z = cam.project([[0.7, 0.0, 0.5], [1.7, 0.0, 0.5], [0.7, 0.0, 1.5]], (800, 600))
    assert np.allclose(uv[0], [400, 300])
    assert uv[1][0] < 400  # camera on +y (left side) looking -y: the front (+x) is on the image LEFT
    assert uv[2][1] < 300  # up is up
    f = 300 / math.tan(math.radians(15))
    assert np.isclose(400 - uv[1][0], f * 1.0 / 5.0)


def test_param_round_trip():
    cam = Camera((3.0, -2.0, 1.2), (0.6, 0.1, 0.5), (0.05, 0.0, 1.0), 33.0)
    c2 = camera_from_params(params_from_camera(cam))
    p = np.random.default_rng(0).uniform(-1, 2, (20, 3))
    assert np.allclose(cam.project(p, (640, 480))[0], c2.project(p, (640, 480))[0], atol=1e-6)


def test_fit_ellipse_recovers_parameters():
    from rea_hardware.vehicle.parity.camera import Ellipse

    e = Ellipse(320, 200, 120, 60, 30)
    g = fit_ellipse(e.points(40) + np.random.default_rng(1).normal(0, 0.3, (40, 2)))
    assert abs(g.cx - 320) < 1 and abs(g.cy - 200) < 1 and abs(g.a - 120) < 1 and abs(g.b - 60) < 1
    assert abs(((g.angle_deg - 30 + 90) % 180) - 90) < 1


def _synthetic_image(cam, size):
    """A two-wheel image: the tyre discs (projected circles of the 14"/12" wheels) in black on white."""
    from PIL import Image, ImageDraw

    im = Image.new("L", size, 255)
    d = ImageDraw.Draw(im)
    for c, r in ((FRONT, RF), (REAR, RR)):
        uv, _ = cam.project(tyre_circle(c, r, 180), size)
        d.polygon([tuple(p) for p in uv], fill=0)
        hub, _ = cam.project(tyre_circle(c, 0.6 * r, 90), size)
        d.polygon([tuple(p) for p in hub], fill=140)  # a rim (lighter) inside the tyre, as in a photo
    return np.asarray(im)


@pytest.mark.parametrize("truth", [
    Camera((0.68, 5.5, 0.55), (0.68, 0.0, 0.45), (0, 0, 1), 18.0),  # side-left
    Camera((3.0, -2.4, 1.1), (0.7, 0.0, 0.45), (0, 0, 1), 34.0),  # front-3/4-right
])
def test_calibration_on_synthetic_two_wheel_image(truth):
    size = (960, 640)
    img = _synthetic_image(truth, size)
    ells = ellipses_from_dark_mask(img, 200, 2, 300)  # rim included: the outline is the tyre's convex hull
    assert len(ells) == 2
    # ellipses left-to-right -> which is front: the projected front centre's x
    fx = truth.project([FRONT], size)[0][0, 0]
    ef, er = sorted(ells, key=lambda e: abs(e.cx - fx))
    wheels = [((FRONT, RF), ef), ((REAR, RR), er)]
    # start from a deliberately rough guess of the same view class
    p = np.asarray(truth.position) + [0.4, 0.3, -0.2]
    init = Camera(tuple(p), (0.6, 0.0, 0.5), (0, 0, 1), truth.fov + 6)
    cal = calibrate(wheels, size, init, fov_prior=(truth.fov + 4, 15))
    assert cal.rms_px < 1.5, cal
    # the recovered camera reprojects the whole vehicle like the true one (wheels, head tube, seat, tail)
    probe = np.array([FRONT, REAR, (1.05, 0, 0.8), (0.5, 0, 0.75), (-0.2, 0, 0.7), (0.7, 0.3, 0.3)])
    a = truth.project(probe, size)[0]
    b = cal.camera.project(probe, size)[0]
    assert np.abs(a - b).max() < 0.02 * size[0], (a, b)


# ------------------------------------------------------------------------------------------- measured checks (stub)
def _el_members():
    """A stub EL frame: one big down tube, two floor rails, seat hoop over the pack, rear riser to a tail loop."""
    m = lambda n, od, *pts: {"name": n, "base": n, "od_mm": od, "pts": [list(p) for p in pts]}  # noqa: E731
    return [
        m("head_tube", 54, (1.10, 0, 0.70), (1.03, 0, 0.84)),
        m("down_tube", 60, (1.09, 0, 0.72), (1.00, 0, 0.30), (0.95, 0, 0.22)),
        m("rail_L", 38, (0.95, 0.13, 0.22), (0.45, 0.13, 0.22)),
        m("rail_R", 38, (0.95, -0.13, 0.22), (0.45, -0.13, 0.22)),
        m("front_cross", 25, (0.95, 0.13, 0.22), (0.95, -0.13, 0.22)),
        m("hoop", 28, (0.55, 0.13, 0.22), (0.55, 0.13, 0.62), (0.55, -0.13, 0.62), (0.55, -0.13, 0.22)),
        m("riser_L", 38, (0.45, 0.13, 0.22), (0.15, 0.11, 0.64)),
        m("riser_R", 38, (0.45, -0.13, 0.22), (0.15, -0.11, 0.64)),
        m("tail_L", 32, (0.15, 0.11, 0.64), (-0.25, 0.08, 0.70)),
        m("tail_R", 32, (0.15, -0.11, 0.64), (-0.25, -0.08, 0.70)),
        m("tail_cross", 32, (-0.25, 0.08, 0.70), (-0.25, -0.08, 0.70)),
    ]


def stub_facts(**over):
    f = {
        "wheels": {"front": {"centre": [WB, 0, RF], "radius": RF, "rim_in": 14.0, "tyre_bead_in": 14.0},
                   "rear": {"centre": [0, 0, RR], "radius": RR, "rim_in": 12.0, "tyre_bead_in": 12.0}},
        "wheelbase": {"dynamics": WB, "frame": WB},
        "seat_height": {"reference": 0.775, "kerb": 0.770},
        "ground_clearance": {"rider": 0.165, "rider_at": "pack"},
        "travel": {"front": 0.090, "rear": 0.100, "rear_from_stroke": 0.100},
        "pivot": [0.40, 0, 0.25], "head_tube": [[1.10, 0, 0.70], [1.03, 0, 0.84]], "floor_z": 0.33,
        "shock_frame": {"top": [-0.03, -0.115, 0.64], "lower": [-0.04, -0.115, 0.30], "source": "stub"},
        "shock_dynamics": {"top": [-0.03, -0.115, 0.64], "lower": [-0.04, -0.115, 0.30], "source": "stub"},
        "gear_case": {"side_y": 1.0, "source": "stub"},
        "motor": {"centre": [0.069, 0.15, 0.279], "source": "stub", "body": "swingarm"},
        "pack": {"bbox": [[0.47, -0.11, 0.20], [0.93, 0.11, 0.33]], "top_face_z": 0.33, "bottom_z": 0.20,
                 "length": 0.46, "height_main": 0.13, "source": "stub"},
        "frame": {"name": "stub", "revision": 1}, "dynamics_frame": {"name": "stub", "revision": 1, "file": "x"},
        "members": _el_members(), "boot_l": None,
    }
    f.update(over)
    return f


def _by_id(cs):
    return {c.id: c for c in cs}


def test_stub_el_vehicle_passes_every_check():
    cs = _by_id(K.run_checks(stub_facts()))
    bad = {k: (c.value, c.detail) for k, c in cs.items() if c.status == "FAIL"}
    assert bad == {}, bad
    assert cs["boot_volume"].status == "SKIP"
    for k in ("el_down_tube", "el_floor_rails", "el_open_floor", "el_seat_hoop", "el_rear_riser",
              "rear_shock_angle_frame", "rear_shock_top_on_tail_dynamics", "pack_between_rails", "pack_top_at_floor"):
        assert cs[k].status == "PASS", k
    # every check states its target, tolerance and sources
    for c in cs.values():
        assert c.source and (c.tolerance or c.status == "SKIP" or c.target is not None), c.id


def test_stub_laid_down_shock_and_truss_fail():
    f = stub_facts(shock_dynamics={"top": [0.421, -0.125, 0.4415], "lower": [0.13, -0.115, 0.286], "source": "rev5"})
    mem = _el_members()
    mem[1] = {**mem[1], "name": "down_tube_L", "pts": [[1.09, 0, 0.72], [0.95, 0.13, 0.22]], "od_mm": 42.7}
    mem.append({"name": "down_tube_R", "base": "down_tube", "od_mm": 42.7, "pts": [[1.09, 0, 0.72], [0.95, -0.13, 0.22]]})
    mem.append({"name": "diag", "base": "diag", "od_mm": 25.4, "pts": [[0.85, 0.13, 0.33], [0.65, 0.13, 0.22]]})
    f["members"] = mem
    cs = _by_id(K.run_checks(f))
    assert cs["rear_shock_angle_dynamics"].status == "FAIL" and cs["rear_shock_angle_dynamics"].value > 60
    assert cs["rear_shock_lower_eye_dynamics"].status == "FAIL"
    assert cs["rear_shock_side_dynamics"].status == "PASS"  # right side, gear case left (owner, 10 Nov night)
    assert cs["shock_eyes_agree"].status == "FAIL"
    assert cs["rear_shock_angle_frame"].status == "PASS"
    assert cs["el_down_tube"].status == "FAIL" and cs["el_down_tube"].value == 2
    assert cs["el_open_floor"].status == "FAIL"


def test_stub_dimensions_fail_out_of_tolerance():
    f = stub_facts(wheelbase={"dynamics": 1.370}, seat_height={"kerb": 0.725},
                   ground_clearance={"rider": 0.143, "rider_at": "frame"},
                   motor={"centre": [0.14, 0.19, 0.32], "source": "stub", "body": "swingarm"})
    cs = _by_id(K.run_checks(f))
    for k in ("wheelbase_dynamics", "seat_height", "ground_clearance", "motor_ahead_of_rear_wheel"):
        assert cs[k].status == "FAIL", k


# ------------------------------------------------------------------------------------------- deviations table
MD = """# doc

## 11. Decisions log
| Item | x |
|---|---|
| not this | table |

## 12. Deviations from reference

| Item | Reference | Ours | Why | Impact | Owner |
|---|---|---|---|---|---|
| Cells and pack | Not published | 16S14P | open data | none | approved 10 Nov |
| Rear shock layout | vertical | laid down | packaging | looks different | proposed |
| Seat height | 770 | 725 | `seat_height` rider reach | lower | approved 11 Nov |
| Wheels |  | other | | | approved |

**Rule** text after the table.

## 13. Next
| Item | Reference | Ours | Why | Impact | Owner |
|---|---|---|---|---|---|
| Wheelbase | a | b | c | d | approved |
"""


def test_deviation_table_parsing():
    rows = DV.parse(MD)
    assert [r.item for r in rows] == ["Cells and pack", "Rear shock layout", "Seat height", "Wheels"]
    assert [r.approved for r in rows] == [True, False, True, False]  # proposed / empty Why are not approved
    assert rows[0].ours == "16S14P" and rows[2].owner == "approved 11 Nov"


def test_real_design_md_parses():
    rows = DV.parse()
    assert rows and all(r.item for r in rows)
    assert any(r.item == "Bought parts" and r.approved for r in rows)


def test_deviation_matching():
    rows = DV.parse(MD)
    seat = K.Check("seat_height", "Seat height", "t", "FAIL")
    shock = K.Check("rear_shock_angle_dynamics", "Rear shock layout", "t", "FAIL")
    wb = K.Check("wheelbase_frame", "Wheelbase", "t", "FAIL")
    assert DV.match_check(seat, rows).item == "Seat height"
    assert DV.match_check(shock, rows) is None  # the row exists but is not approved
    assert DV.match_check(wb, rows) is None  # only section 12 counts
    assert DV.find_row("rear shock layout", rows).item == "Rear shock layout"
    assert DV.find_row("Nope", rows) is None


# ------------------------------------------------------------------------------------------- judge + verdict
def _sim(ok=True, stale=""):
    return [{"area": "structure", "check": "S11", "status": "PASS" if ok else "FAIL", "value": "", "limit": "",
             "source": "", "stale": stale}]


def _dev_rows():
    return [d.as_dict() for d in DV.parse(MD)]


def test_verdict_logic():
    passing = [{"id": "wheelbase_frame", "item": "Wheelbase", "status": "PASS"}]
    seat_fail = passing + [{"id": "seat_height", "item": "Seat height", "status": "FAIL"}]
    shock_fail = passing + [{"id": "rear_shock_angle_frame", "item": "Rear shock layout", "status": "FAIL"}]
    good_j = {"views": [{"id": "a", "score": 8, "differences": [
        {"feature": "pack", "description": "cell slab", "severity": "minor", "deviation": "Cells and pack"}]}]}
    bad_j = {"views": [{"id": "a", "score": 3, "differences": [
        {"feature": "frame", "description": "truss, not EL", "severity": "major", "deviation": None},
        {"feature": "shock", "description": "laid down", "severity": "major", "deviation": "Rear shock layout"},
        {"feature": "x", "description": "y", "severity": "minor", "deviation": "Made-up row"}]}]}
    rows = _dev_rows()
    v = gate.verdict(passing, rows, good_j, _sim())
    assert v["parity"] == "PASS" and v["phase"] == "PASS" and len(v["approved_deviations"]) == 1
    v = gate.verdict(seat_fail, rows, good_j, _sim())  # excused by an approved row
    assert v["parity"] == "PASS" and v["excused"][0]["row"] == "Seat height"
    v = gate.verdict(shock_fail, rows, good_j, _sim())  # row not approved -> still a failure
    assert v["parity"] == "FAIL" and v["measured_failures"] == ["rear_shock_angle_frame"]
    v = gate.verdict(passing, rows, bad_j, _sim())
    assert v["parity"] == "FAIL" and len(v["unapproved_deviations"]) == 3
    assert any("not approved" in d.get("note", "") for d in v["unapproved_deviations"])
    assert any("not a section 12 row" in d.get("note", "") for d in v["unapproved_deviations"])
    v = gate.verdict(passing, rows, None, _sim())  # judge not run
    assert v["parity"] == "PENDING" and v["phase"] == "FAIL"
    v = gate.verdict(passing, rows, good_j, _sim(ok=False))  # parity passes, a sim fails
    assert v["parity"] == "PASS" and v["phase"] == "FAIL"
    v = gate.verdict(passing, rows, good_j, _sim(stale="computed on rev 5, rendered rev 4"))
    assert v["phase"] == "FAIL" and v["stale"]


def test_judge_batches_with_stub(tmp_path):
    views = [{"id": f"v{i}", "view": "side-left", "caption": "c", "sheet": str(tmp_path / f"v{i}.png"),
              "features": [{"name": "rear shock"}], "calibration": {"method": "hand"}} for i in range(7)]
    seen = []

    def respond(prompt):
        ids = [ln.split()[1] for ln in prompt.splitlines() if ln.startswith("### v")]
        seen.append(ids)
        assert "DESIGN.md section 12" in prompt and "Cells and pack" in prompt
        return {"views": [{"id": i, "score": 5, "summary": "s", "differences": [
            {"feature": "rear shock", "description": "laid down", "severity": "major", "deviation": None}]}
            for i in ids]}

    res = J.run_batches(J.stub_judge(respond), views, _dev_rows(), [], tmp_path, batch=3, parallel=2)
    assert sorted(len(s) for s in seen) == [1, 3, 3]
    assert res["errors"] == [] and len(res["views"]) == 7
    assert (tmp_path / "judge" / "batch_1.json").exists() and (tmp_path / "judge" / "batch_1_prompt.md").exists()


def test_judge_validation_and_text_parsing():
    errs = J.validate({"views": [{"id": "a", "score": 11, "differences": [{"description": "x"}]}]}, ["a", "b"])
    assert any("score" in e for e in errs) and any("severity" in e for e in errs) and any("b: not judged" in e
                                                                                          for e in errs)
    d = J.parse_text('done.\n```json\n{"views": [{"id": "a", "score": 7, "differences": []}]}\n```')
    assert d["views"][0]["score"] == 7


def test_finalize_writes_reports(tmp_path):
    m = {"generated": "now", "manifest_errors": [], "checks": [
        {"id": "seat_height", "item": "Seat height", "title": "Seat height", "status": "FAIL", "value": 719.0,
         "target": 770, "tolerance": "+-10 mm", "unit": "mm", "source": "spec", "tolerance_source": "S1",
         "detail": "d", "views": []}],
        "facts": {"frame": {"name": "f", "revision": 4, "export": "e"}, "dynamics_frame": {"file": "x", "revision": 5}},
        "views": [{"id": "a", "view": "side-left", "caption": "c", "sheet": str(tmp_path / "sheets/a.png"),
                   "calibration": {"method": "hand"}, "features": [{"name": "rear shock", "iou": 0.1}]}],
        "sim": _sim(stale="old"), "deviations": []}
    (tmp_path / "measured.json").write_text(json.dumps(m))
    r = gate.finalize(tmp_path)
    assert r["verdict"]["parity"] == "FAIL" and r["verdict"]["phase"] == "FAIL"
    md = (tmp_path / "parity.md").read_text()
    assert "Seat height" in md and "Simulation scorecard" in md and "sheets/a.png" in md
    assert json.loads((tmp_path / "parity.json").read_text())["verdict"]["measured_failures"] == ["seat_height"]


def test_shock_on_the_gear_case_side_fails():
    """Owner, 10 Nov night: the shock is on the right, opposite the gear case on the left."""
    f = stub_facts(shock_dynamics={"top": [-0.03, 0.115, 0.64], "lower": [-0.04, 0.115, 0.30], "source": "stub"})
    cs = _by_id(K.run_checks(f))
    assert cs["rear_shock_side_dynamics"].status == "FAIL" and cs["rear_shock_side_dynamics"].value == "left"


def test_run_folders_follow_the_environment(tmp_path, monkeypatch):
    """The vehicle code is not tied to the build server's disk: REA_RUNS_ROOT moves every phase folder, and paths
    recorded in result files on the build server are read from the same place under it."""
    import importlib

    from rea_hardware.vehicle import paths

    monkeypatch.setenv("REA_RUNS_ROOT", str(tmp_path))
    monkeypatch.delenv("MUSHAK_RUNS", raising=False)
    p = importlib.reload(paths)
    try:
        assert p.RUNS == tmp_path / "mushak-phase1b" and p.RUNS_P1 == tmp_path / "mushak-phase1" and p.RUNS_P0 == tmp_path / "mushak-phase0"
        assert p.relocate("/media/NG/rea-hardware/runs/mushak-phase1b/structure/export/stiffness.json") == \
            tmp_path / "mushak-phase1b" / "structure" / "export" / "stiffness.json"
        assert p.relocate("/media/NG/rea-hardware/runs/mushak-phase1/parts/x.json") == tmp_path / "mushak-phase1" / "parts" / "x.json"
        assert p.relocate("/somewhere/else.json") == p.Path("/somewhere/else.json")
        monkeypatch.setenv("MUSHAK_RUNS", str(tmp_path / "current"))
        p = importlib.reload(paths)
        assert p.RUNS == tmp_path / "current"
        assert p.relocate("/media/NG/rea-hardware/runs/mushak-phase1b/mass/mass_budget.json") == tmp_path / "current" / "mass" / "mass_budget.json"
        # with neither set (the build server), nothing is moved; this must hold on a machine that does set them
        monkeypatch.delenv("REA_RUNS_ROOT")
        monkeypatch.delenv("MUSHAK_RUNS")
        p = importlib.reload(paths)
        assert p.RUNS_ROOT == p.LEGACY_ROOT
        assert p.relocate("/media/NG/rea-hardware/runs/mushak-phase1b/x") == p.Path("/media/NG/rea-hardware/runs/mushak-phase1b/x")
    finally:
        monkeypatch.undo()
        importlib.reload(paths)


def test_overlay_fonts_are_found_without_system_fonts():
    from rea_hardware.vehicle.paths import font

    for name in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSansMono.ttf"):
        assert Path(font(name)).is_file(), name
