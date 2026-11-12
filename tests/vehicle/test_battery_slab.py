"""Phase-1b pack: one flat slab of upright cells between the rev-6 floor rails, scooter-grade HV."""

import numpy as np
import pytest

from rea_hardware.vehicle.battery import components as K
from rea_hardware.vehicle.battery import resistance as RS
from rea_hardware.vehicle.battery import slab as S
from rea_hardware.vehicle.battery import thermal as TH
from rea_hardware.vehicle.structure import frame as FR


@pytest.fixture(scope="module")
def L():
    return S.build()


@pytest.fixture(scope="module")
def clr(L):
    return S.clearance_report(L)


def test_cells_and_groups(L):
    assert len(L.cells) == 224
    assert set(np.unique(L.group)) == set(range(1, 17))
    assert all((L.group == g).sum() == 14 for g in range(1, 17))
    t = S.topology(L)
    assert t["series_chain_ok"] and t["same_polarity_in_group"]
    assert np.allclose(L.cells[:, 2], L.cells[0, 2])  # one layer
    # no overlap in plan
    d = np.linalg.norm(L.cells[:, None, :2] - L.cells[None, :, :2], axis=2) + np.eye(len(L.cells)) * 1e3
    assert d.min() >= K.CELL["d_mm"] + K.CELL["d_tol_mm"]


def test_lid_at_floor_level(L):
    spec = FR.load_spec(S.FRAME_YAML)
    floor = spec["geometry"]["floor_z"]
    pts, _ = FR._resolve_points(spec)
    rail_z = float(pts["pmf_L"][2])
    assert L.info["z"]["z_lid1"] <= floor + 1e-9
    assert abs(floor - L.info["z"]["z_lid1"]) <= 30.0  # lowered into the floor within the +-30 mm parity band
    assert abs(L.info["z"]["z_lid1"] - rail_z) <= 30.0  # and within +-30 mm of the floor-rail centreline
    assert L.info["envelope"]["switchgear_top_z_mm"] <= L.info["z"]["z_lid1"] + 1e-9  # switchgear moved under the floor lid
    assert L.info["z"]["z_cell_top"] < L.info["z"]["z_lid0"]


def test_pack_between_the_rails(L, clr):
    spec = FR.load_spec(S.FRAME_YAML)
    pts, _ = FR._resolve_points(spec)
    od = spec["sections"]["floor_loop"]["od"]
    y_in = abs(pts["pmf_L"][1]) - od / 2
    assert clr["between_rails"]
    assert L.info["y"]["half"] + L.p["flange_w"] < y_in
    x = L.info["x"]
    assert pts["pv_L"][0] < x["x0"] and x["x1"] < pts["dtb"][0]


def test_clearance_to_every_rev6_member(clr):
    assert clr["all_ok"], [r for r in clr["rows"] if not r["ok"]]
    assert clr["min_clearance_mm"] >= clr["required_mm"]
    obs = S.obstacles()
    members = {n for n in obs[2]}
    assert {"down_tube", "floor_loop", "hoop_leg_L", "riser_L", "pivot_cross", "swingarm_cross (swept)"} <= members
    assert "hoop_brace_L" not in members


def test_clearance_detects_a_collision():
    from rea_hardware.vehicle.battery import layout as LY

    c, name, _ = LY.box_clearance((700, 160, 260), (720, 200, 280), S.obstacles())
    assert c < 0 and name == "floor_loop"


def test_ground_clearance(L):
    g = S.ground_report(L)
    assert g["s1_ok"] and g["rows"]["kerb_rider"]["pack_bottom_z_mm"] >= 160.0
    assert g["rows"]["two_up"]["pack_bottom_z_mm"] > 150.0  # reported; S1 is judged at kerb + rider


def test_sheet_parts_within_jlccnc(L):
    for q in S.sheet_parts(L):
        assert q["ok"], q
        assert q["max_mm"] <= 800.0 and 0.5 <= q["t"] <= 6.0


def test_scooter_grade_hv(L):
    hv = S.hv_inventory(L)
    assert hv["contactors"] == 1 and hv["maintenance_plugs"] == 0 and hv["fs_segments"] == 0
    assert hv["main_fuse"] and hv["precharge"] and hv["bms"]
    assert hv["hv_connector"] == "HVSL800022A16I"
    assert hv["hv_plug"] == "HVSL800062A125"
    assert hv["hvil_to_bms"]
    b = RS.budget(L)
    names = [q["item"] for q in b["items"]]
    assert not any(n.startswith(("maintenance", "AIRs")) for n in names)
    assert any("main contactor" in n for n in names)
    assert any("HVSL800022A16I" in n for n in names)
    assert len(RS.plate_links(L)) == 15


def test_thermal_network_upright(L):
    m = TH.Model(L, TH.ThermalParams(air_coil_w=K.AIR["coil_w"]))
    assert np.allclose(m.G0.sum(1), 0.0, atol=1e-9)  # conductance matrix conserves heat
    fl = m.idx["floor"]
    assert all(m.G0[i, fl] < 0 for i in range(m.nc))  # every upright cell stands on the floor
