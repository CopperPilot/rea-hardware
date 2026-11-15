"""Pack layout: topology, FS segment limits, clearances to the phase-1 frame, crush margin, sheet sizes."""

import numpy as np
import pytest

from rea_hardware.vehicle.battery import components as K
from rea_hardware.vehicle.battery import layout as LY


@pytest.fixture(scope="module")
def L():
    return LY.build()


@pytest.fixture(scope="module")
def clr(L):
    return LY.clearance_report(L)


def test_cell_count_and_16s14p(L):
    topo = LY.topology(L)
    assert topo["n_cells"] == 224
    assert all(v == 14 for v in topo["groups"].values()) and len(topo["groups"]) == 16
    assert topo["same_polarity_in_group"] and topo["group_in_one_slab"]


def test_series_path_is_continuous(L):
    """Every group n (1..15) shares exactly one plate with group n+1, or both are segment ends (cabled via a MSD)."""
    seg_end_pairs = {(6, 7), (11, 12)}
    for g in range(1, 16):
        shared = [p for p in L.plates if p["groups"] == [g, g + 1]]
        if (g, g + 1) in seg_end_pairs:
            assert not shared
            assert any(p["groups"] == [g] for p in L.plates) and any(p["groups"] == [g + 1] for p in L.plates)
        else:
            assert len(shared) == 1
            # g's positive cap and g+1's negative cap are on that plate's face
            face = shared[0]["face_sign"]
            assert set(L.plus_y[L.group == g]) == {face}
            assert set(L.plus_y[L.group == g + 1]) == {-face}
    terms = {p["net"] for p in L.plates if len(p["groups"]) == 1}
    assert any(n.startswith("PACK-") for n in terms) and any(n.startswith("PACK+") for n in terms)


def test_no_cell_overlap(L):
    for s in LY.SLAB_ORDER:
        P = L.cells[L.slab == s][:, [0, 2]]
        d = np.linalg.norm(P[:, None] - P[None], axis=2) + np.eye(len(P)) * 1e3
        assert d.min() >= K.CELL["d_mm"] + K.CELL["d_tol_mm"] + 0.5  # max-diameter cells + holder web


def test_cells_inside_enclosure(L):
    x, y, z = L.info["x"], L.info["y"], L.info["z"]
    r = z["r_max"]
    assert L.cells[:, 0].min() - r >= x["x0"] + L.p["wall_t"]
    assert L.cells[:, 0].max() + r <= x["x1"] - L.p["wall_t"]
    for s in LY.SLAB_ORDER:
        y0, y1 = L.slab_y[s]
        assert y1 - y0 >= K.CELL["h_mm"] + K.CELL["h_tol_mm"]
        assert -y["half"] + L.p["wall_t"] < y0 and y1 < y["half"] - L.p["wall_t"]
    main = L.row < L.p["rows"]
    assert (L.cells[main, 2] - r).min() >= L.p["floor_z"] + L.p["floor_t"]
    assert (L.cells[main, 2] + r).max() <= z["z_top_main"]
    hump = ~main
    assert (L.cells[hump, 0] - L.p["pitch"] / 2).min() >= L.p["hump_x"][0] + L.p["wall_t"]
    assert (L.cells[hump, 0] + L.p["pitch"] / 2).max() <= L.p["hump_x"][1] - L.p["wall_t"]
    assert (L.cells[hump, 2] + r).max() <= z["z_hump_in"]


def test_fs_segments(L):
    for s, v in LY.topology(L)["segments"].items():
        assert v["v_max"] <= 120.0 and v["energy_MJ_FS"] <= 6.0 and v["cells"] * K.CELL["mass_max_kg"] <= 12.0, s


def test_frame_clearance_every_item(clr):
    """Every enclosure part, holder, switchgear item and every cell clears every frame tube and gusset by 5 mm static
    plus the rubber-mount travel (1 g sag + 3 g bump)."""
    assert clr["mount_travel_mm"] > 0.3
    bad = [r for r in clr["rows"] if r["clearance_mm"] < clr["required_mm"]]
    assert not bad, bad
    assert clr["min_clearance_mm"] >= 5.0 + clr["mount_travel_mm"]


def test_clearance_detects_a_collision():
    """The checker must see the frame: a box through the lower chord fails."""
    c, name, _ = LY.box_clearance((700, 120, 180), (720, 150, 200))
    assert c < 0 and "chord" in name


def test_crush_margin(clr):
    assert clr["crush_ok"] and clr["crush_margin_mm"] >= 10.0


def test_sheet_parts_within_jlccnc(L):
    for q in LY.sheet_parts(L):
        assert q["ok"], q
        assert q["max_mm"] <= 800.0 and 0.5 <= q["t"] <= 6.0


def test_mounts_and_hv(L):
    assert abs(LY.mount_stiffness_estimate() - 3.0e5) / 3.0e5 < 0.2
    pc = LY.precharge()
    assert pc["t95_s"] < 1.0
    assert LY.discharge(c_link_f=4e-3)["t_below_60V_s"] < 5.0
    i_f = LY.prospective_fault_current(5e-3)
    assert max(i_f.values()) < K.FUSE["dc_interrupt_ka"] * 1e3
    assert max(i_f.values()) > 2500  # why the 2.5 kA CNN fuse was rejected
