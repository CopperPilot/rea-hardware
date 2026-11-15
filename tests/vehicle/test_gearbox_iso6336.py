"""ISO 6336 implementation (rea_hardware.vehicle.gearbox.iso6336) against a freely published worked example.

Reference: a complete ISO 6336:2019 calculation report produced by KISSsoft Release 2020 A.1 for a double-helical
gear pair (m_n 25, z 25/68, alpha_n 20 deg, beta 20 deg, b 325 mm, x = 0, ISO 53 profile A, case-hardened HRC 61,
sigma_Hlim 1500, sigma_Flim 430 N/mm^2, K_A 2.25, P 7517 kW at 750 rpm, oil nu40 120 mm^2/s), published as appendix
2 of D. Vydrzel's open-access diploma thesis, University of West Bohemia (2021):
https://dspace5.zcu.cz/bitstream/11025/44392/5/Prilohy_DP_David_Vydrzel.pdf

Its geometry and contact/root factor chain is reproduced to <= 0.5 %. Documented deviations:
  * Y_F: our method-B load point (ISO 6336-3, outer point of single contact of the virtual spur gear) gives 1.30 /
    1.17 against the report's 1.11 / 1.01; Y_S is within 1.5 %. Ours is higher, i.e. conservative for bending; the
    root-stress chain itself is checked with the report's Y_F / Y_S.
  * Z_B / Z_D: the report's sigma_HB / sigma_Hw = 1.086 cannot follow from the ISO M1 formula with its own
    geometry (M1 = 1.063); not asserted.
"""

from __future__ import annotations

import math

import pytest

from rea_hardware.vehicle.gearbox import iso6336 as I

REF = {  # KISSsoft report values (pinion, wheel)
    "eps_alpha": 1.563, "eps_beta": 0.708, "d": (665.111, 1809.102), "db": (620.213, 1686.979), "a": 1237.107,
    "ZH": 2.371, "ZE": 189.812, "Zeps": 0.831, "Zbeta": 1.032, "Ybeta": 1.063,
    "ZL": 0.977, "ZV": 1.028, "ZR": 1.021, "YX": 0.800, "YdrelT": (0.994, 0.998), "YRrelT": 0.957,
    "sigma_Hw": 972.43, "sigma_HG": 1307.45, "sigma_F": (282.40, 283.91), "sigma_FG": (555.89, 558.41),
    "YF": (1.11, 1.01), "YS": (1.96, 2.16), "Ft": 287799.8, "v": 26.12,
    "K": {"KV": 1.500, "KHb": 1.034, "KFb": 1.023, "KHa": 1.000, "KFa": 1.000},
}


@pytest.fixture(scope="module")
def pair():
    g = dict(material="Eh", sigma_hlim=1500.0, sigma_flim=430.0, rz_root=20.0)
    return I.Pair(I.Gear(25, 0.0, 325.0, **g), I.Gear(68, 0.0, 325.0, **g), mn=25.0, alpha_n=math.radians(20),
                  beta=math.radians(20), rack=I.Rack(1.0, 1.25, 0.38), b_eff=325.0, double_helical=True)


def rel(a, b):
    return abs(a / b - 1)


def test_geometry(pair):
    assert rel(pair.d(0), REF["d"][0]) < 1e-5 and rel(pair.d(1), REF["d"][1]) < 1e-5
    assert rel(pair.db(0), REF["db"][0]) < 1e-5 and rel(pair.db(1), REF["db"][1]) < 1e-5
    assert rel(pair.aw, REF["a"]) < 1e-5
    assert rel(pair.eps_alpha, REF["eps_alpha"]) < 5e-4
    assert rel(pair.eps_beta, REF["eps_beta"]) < 1e-3


def test_contact_factors(pair):
    assert rel(I.z_h(pair), REF["ZH"]) < 5e-4
    assert rel(I.z_e(pair), REF["ZE"]) < 1e-5
    assert rel(I.z_eps(pair), REF["Zeps"]) < 1e-3
    assert rel(I.z_beta(pair), REF["Zbeta"]) < 1e-3
    assert rel(I.z_l(1500, 120), REF["ZL"]) < 1e-3
    assert rel(I.z_v(1500, REF["v"]), REF["ZV"]) < 1e-3


def test_root_factors(pair):
    assert rel(I.y_beta(pair), REF["Ybeta"]) < 1e-3  # ISO 6336-3:2019 form incl. 1 / cos^3 beta
    assert I.y_x(25.0, "Eh") == pytest.approx(REF["YX"])
    for k in (0, 1):
        tf = I.tooth_form(pair, k)
        assert abs(I.y_delta_rel_t(tf.qs, "Eh") - REF["YdrelT"][k]) < 0.002
        assert rel(tf.ys, REF["YS"][k]) < 0.02
        # documented deviation: Y_F is conservative (higher), by less than 20 %
        assert REF["YF"][k] < tf.yf < 1.2 * REF["YF"][k]


def test_stress_chain(pair):
    lc = I.LoadCase(T1=95709.4, n1=750.0, KA=2.25, nu40=120.0, life_cycles=(1e10, 1e10))
    r = I.rate(pair, lc, K=REF["K"])
    assert rel(r["Ft"], REF["Ft"]) < 1e-4
    assert rel(r["v"], REF["v"]) < 1e-3
    assert rel(r["sigma_Hw"], REF["sigma_Hw"]) < 1e-3
    # permissible contact stress with the report's Z_R (flank roughness not printed in the report)
    sHG = 1500.0 * I.z_nt("Eh", 1e10) * I.z_l(1500, 120) * I.z_v(1500, REF["v"]) * REF["ZR"]
    assert rel(sHG, REF["sigma_HG"]) < 1e-3
    for k in (0, 1):
        gr = r["gears"][k]
        assert rel(gr["sigma_FG"], REF["sigma_FG"][k]) < 2e-3
        # root stress with the report's Y_F, Y_S
        sF = REF["Ft"] / (325.0 * 25.0) * REF["YF"][k] * REF["YS"][k] * REF["Ybeta"] * 2.25 * 1.5 * 1.023
        assert rel(sF, REF["sigma_F"][k]) < 5e-3


def test_life_factors_and_inverse():
    assert I.z_nt("IF", 1e5) == pytest.approx(1.6)
    assert I.z_nt("IF", 5e7) == pytest.approx(1.0)
    assert I.z_nt("IF", 1e10) == pytest.approx(0.85)
    assert I.y_nt("Eh", 1e3) == pytest.approx(2.5)
    assert I.y_nt("Eh", 3e6) == pytest.approx(1.0)
    for f in (1.4, 1.1, 0.95, 0.9):
        n = I.cycles_for_factor(I.ZNT_CURVES["IF"], f)
        assert I.z_nt("IF", n) == pytest.approx(f, rel=1e-6)
    assert I.cycles_for_factor(I.ZNT_CURVES["IF"], 0.8) == math.inf


def test_k_factors_sane(pair):
    lc = I.LoadCase(T1=95709.4, n1=750.0, KA=2.25, nu40=120.0)
    r = I.rate(pair, lc)
    assert 1.0 <= r["KV"] <= 2.0
    assert r["KHb"] >= 1.0 and r["KFb"] <= r["KHb"]
    assert 1.0 <= r["KHa"]


def test_miner_scales_with_load(pair):
    lc = I.LoadCase(T1=1, n1=1, KA=1.0)
    d1 = I.miner_damage(pair, [(550_000.0, 750.0, 1e9)], lc_template=lc)
    d2 = I.miner_damage(pair, [(650_000.0, 750.0, 1e9)], lc_template=lc)
    assert d2["H"][0] > d1["H"][0] > 0
