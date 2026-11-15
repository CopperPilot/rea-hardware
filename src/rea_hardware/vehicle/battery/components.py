"""Bought electrical parts of the pack, with the datasheet numbers used and where they come from.

Every value is tagged in `basis`: datasheet (quoted from the cited document), catalogue (distributor listing of the
manufacturer's table), estimate (no published number; class-typical, with the range used). Envelopes are mm
(x, y, z as installed), masses kg.
"""

from __future__ import annotations

CELL = {
    "name": "Molicel INR-21700-P45B",
    "source": "Molicel 'Cell Specifications of INR-21700-P45B' doc INR21700P45B-01 ver 0.2, "
              "https://www.kronium.cz/uploads/p45b-datasheet.pdf (sections 2.4.2, 4)",
    "d_mm": 21.40, "d_tol_mm": 0.15,            # datasheet 2.4.2: 21.40 +/- 0.15
    "h_mm": 70.00, "h_tol_mm": 0.15,            # datasheet 2.4.2: 70.00 +/- 0.15
    "mass_kg": 0.0675,                          # batterydesign.net measured 66.75 g + wrap (powertrain/cell.py [BD])
    "mass_max_kg": 0.0700,                      # datasheet 2.4.2: 70.0 g max
    "acir_max_ohm": 0.008,                      # datasheet 4.6: <= 8 mOhm, AC 1 kHz at 30 % SoC
    "acir_meas_ohm": 0.0062,                    # batterydesign.net, 1 kHz at 30 % SoC
    "i_dis_cont_a": 45.0, "i_chg_cont_a": 9.0,  # datasheet 4.10
    "t_env_charge_c": (0.0, 60.0), "t_env_discharge_c": (-40.0, 60.0),     # datasheet 11.1
    "t_surf_charge_c": (0.0, 70.0), "t_surf_discharge_c": (-40.0, 80.0),   # datasheet 11.2
    "basis": "datasheet",
}

AIR = {  # accumulator isolation relay (FS EV 5.6: two, mechanical, normally open, both poles)
    "name": "TE KILOVAC LEV100A4ANG (12 V coil, bottom mount)",
    "source": "TE/Tyco 'KILOVAC LEV100 Series 900 Vdc Contactor' datasheet (6 pp.), copy at "
              "https://zoro.com/static/cms/enhanced_pdf/Waldom Electronics_ddecontrolleractionshowdocdociddatasheet"
              "7f617734509xxlev100xxdcaa3d.pdf",
    "i_cont_a": 100.0, "i_3min_a": 200.0, "v_max_vdc": 900.0, "mass_kg": 0.190, "coil_w": 5.5,
    "break_1000a_cycles": 25,
    "envelope_mm": (54.0, 54.0, 58.0),
    "envelope_basis": "estimate: the LEV100 outline drawing (datasheet p.4) is an image; 53.8 x 53.8 x 58 mm is the "
                      "distributor listing of the LEV100A4BNG01 sibling. Measure / use TE STEP 4-1618391",
    "r_contact_ohm": (0.2e-3, 0.5e-3),
    "r_basis": "estimate: contact resistance not published for LEV100; 0.2-0.5 mOhm is the class range of "
               "100 A sealed DC contactors",
    "basis": "datasheet",
}

PRECHARGE_RELAY = {
    "name": "mechanical NO precharge relay, >= 100 Vdc / 10 A (FS EV 5.7.2); e.g. a second LEV-class or a "
            "small sealed DC relay",
    "source": "class part, to be selected", "mass_kg": 0.06, "mass_range_kg": (0.04, 0.10),
    "envelope_mm": (40.0, 30.0, 35.0), "basis": "estimate",
}

PRECHARGE_RESISTOR = {
    "name": "47 Ohm 50 W aluminium-housed wirewound (Arcol HS50 class)",
    "source": "class part; energy and time sized in layout.precharge()", "ohm": 47.0, "mass_kg": 0.045,
    "mass_range_kg": (0.03, 0.06), "envelope_mm": (50.0, 30.0, 17.0), "basis": "estimate",
}

DISCHARGE_RESISTOR = {
    "name": "220 Ohm 25 W wirewound on a normally-closed relay (vehicle side of the AIRs)",
    "source": "class part; sized in layout.discharge()", "ohm": 220.0, "mass_kg": 0.03,
    "envelope_mm": (40.0, 20.0, 15.0), "basis": "estimate",
}

FUSE = {
    "name": "Eaton Bussmann FWX-150A (150 A, 250 V, high-speed, bolt-on)",
    "source": "Bussmann FWX 250 V table (watts loss 15.7 W at 150 A; pre-arc I2t 1620, clearing I2t 6950 A2s) and "
              "the Eaton spec sheet listing 50 kA DC interrupting at 250 Vdc "
              "(https://s3.amazonaws.com/s3.supplyhouse.com/product_files/Cooper_Bussman_FWX-150A_Spec_Aug2026.pdf)",
    "i_rated_a": 150.0, "watts_loss_rated_w": 15.7, "i2t_clear_a2s": 6950.0, "dc_interrupt_ka": 50.0,
    "mass_kg": 0.11, "mass_range_kg": (0.08, 0.15), "mass_basis": "estimate (not found in the sources)",
    "envelope_mm": (79.0, 31.0, 31.0), "basis": "catalogue",
    "why_not_cnn": "Littelfuse CNN150E is 80 Vdc but only 2.5 kA interrupting; the pack's bolted-fault current is "
                   "~3-6 kA (layout.prospective_fault_current)",
}

SHUNT = {
    "name": "0.25 mOhm 4-terminal metal-strip shunt for the BQ76952 coulomb counter (Vishay WSBS8518 / "
            "Isabellenhuette BVR class)",
    "source": "class part, to be selected", "ohm": 0.25e-3, "mass_kg": 0.02, "envelope_mm": (60.0, 20.0, 6.0),
    "basis": "estimate",
}

HV_CONNECTOR = {
    "name": "Amphenol Excel|Mate S HVSL800022A16I 2-pole HV panel receptacle + HVSL800062A125 straight plug (built-in HVIL, IP67/IP6K9K)",
    "source": "Amphenol Excel|Mate S (HVSL800) catalog (https://www.amphenol.co.jp/military/catalog/HVSL800.pdf, pp. 3-6, 10-11) "
              "and Application Spec APCD-TD-493 Rev F (https://docs.rs-online.com/ab54/A700000011644303.pdf): "
              "200 A max at 70 degC (50 mm2) / 170 A at 70 degC and 150 A continuous at 85 degC (25 mm2), 1000 Vdc, "
              "contact resistance <= 0.5 mOhm per pole, >= 50 mating cycles, IP67/IP6K9K mated, IP2XB touch-proof, "
              "built-in 2-pin last-to-make/first-to-break HVIL interlock",
    "receptacle_mpn": "HVSL800022A16I",
    "plug_mpn": "HVSL800062A125",
    "plug_90deg_mpn": "HVSL800082A125",
    "i_max_a": 200.0, "i_cont_25mm2_85c_a": 150.0, "v_max_vdc": 1000.0,
    "r_contact_ohm": 0.5e-3, "ip": "IP67 / IP6K9K (mated), IP2XB (unmated)",
    "mass_kg": 0.085, "plug_mass_kg": 0.055, "mass_range_kg": (0.06, 0.12),
    "mass_basis": "estimate: 2-pole flange receptacle (~85 g) + mated straight plug (~55 g)",
    "envelope_mm": (51.4, 72.4, 55.1),
    "flange_mm": (51.4, 72.4), "cutout_mm": (36.6, 57.6), "bolt_pattern_mm": (37.0, 58.0),
    "shroud_above_lid_mm": 35.7, "boss_below_lid_mm": 19.4, "pole_pitch_mm": 23.0,
    "plug_envelope_mm": (36.0, 56.0, 66.0), "plug_above_lid_mm": 76.0, "cable_min_bend_r_mm": 60.0,
    "open": "order with dummy dust/IP67 cap for unmated pack storage; confirm 90-deg plug HVSL800082A125 as harness option",
    "basis": "datasheet",
}

MSD = {
    "name": "2 x two-pole tool-free maintenance plug (FS EV 5.4.4-5.4.5), automotive MSD class, >= 150 A",
    "source": "class part, to be selected (keyed, positive locking, visible open/closed)",
    "r_contact_ohm": (0.1e-3, 0.3e-3), "mass_kg": 0.12, "mass_range_kg": (0.08, 0.20),
    "envelope_mm": (46.0, 80.0, 44.0), "basis": "estimate",
}

IMD = {
    "name": "Bender ISOMETER IR155-3204 (FS EV 6.3.2 listed IMD)",
    "source": "Bender datasheet IR155-32xx-V004 D00115 (https://www.bender.de/fileadmin/content/Products/d/d/"
              "IR155-32xx-V004_D00115_D_XXDE.pdf): Un DC 0-1000 V, Us DC 10-36 V, PCB 140 x 60 x 15 mm, 52 g",
    "mass_kg": 0.052, "envelope_mm": (140.0, 60.0, 15.0), "basis": "datasheet",
    "location": "outside the pack, in the controller enclosure (FS EV 6.3.5: vehicle side of the AIRs); not in the "
                "pack mass",
}

BMS = {
    "name": "our BMS: TI BQ76952 (16S monitor, passive balance), MCU, AIR / precharge drivers, CAN, isolated "
            "TSAL voltage indicator (FS EV 5.4.8)",
    "source": "our design (phase 3); envelope is the phase-1 allowance", "board_mm": (230.0, 130.0, 1.6),
    "height_mm": 12.0, "mass_kg": 0.18, "mass_range_kg": (0.12, 0.30), "basis": "estimate",
}

VENT = {
    "name": "GORE PolyVent High Airflow PRO, M12 x 1.5 screw-in",
    "source": "GORE Screw-In Series data sheet (https://www.gore.com/node/1819, "
              "https://kr.gore.com/system/files/2025-04/gore-ptv-screwin-datasheet-en.pdf): IP68 (2 m, 1 h) and "
              "IP69K; 7600 ml/min typical at 70 mbar",
    "mass_kg": 0.004, "basis": "datasheet",
    "open": "FS EV 5.5.19 also wants a pressure relief for a sealed TSAC: a degassing vent (GORE battery-vent class) "
            "or a burst disc, to be chosen",
}

RUBBER_MOUNT = {
    "name": "bonded rubber pad, NR/CR ~50 Shore A, dia 22 x 6.2 mm, M8 through-bolt with steel sleeve and a "
            "rebound washer",
    "source": "stiffness from Gent's compression formula E_c = E (1 + 2 k S^2) (Gent & Lindley 1959), E = 2.2 MPa, "
              "k = 0.73 for 50 Shore A (handbook values); specify 300 kN/m +/-20 % and buy to the supplier's curve",
    "mass_kg": 0.012, "basis": "estimate",
}


def all_parts() -> dict:
    return {k: v for k, v in globals().items() if k.isupper() and isinstance(v, dict)}
