# Mushak E-Scooter — Frame Rev 7 Progress (Step 1: Geometry & Structure)

## 1. Summary of Owner-Approved Rev-7 Geometry Changes (11 Nov)

| # | Item | Rev 6 (Before) | Rev 7 (After) | Notes |
|---|---|---|---|---|
| 1 | **Seat height & upward-sweeping tail** | `hp`: `[600, ±150, 640]` mm; `te`: `[-110, ±95, 703]` mm; `tc`: `[-150, ±50, 703]` mm (flat tail loop); `seat_point`: `[520, 0, 800]` mm → reference cushion `725.0` mm, kerb static `709.2` mm, rider `691.0` mm | `hp`: `[455, ±135, 650]` mm; `te`: `[-110, ±95, 745]` mm (`+95` mm upward sweep at `9.55°`); `tc`: `[-150, ±50, 752]` mm; `seat_point`: `[450, 0, 862]` mm → reference cushion `787.0` mm, **kerb static `770.3` mm**, rider `752.2` mm | Hits `770 ± 10` mm kerb seat-height target; tail sweeps continuously upward to `z = 752` mm like the reference. |
| 2 | **Shock mount up & back; mount box raised; extra hoop/braces removed** | Right-side (`y = -115` mm) Öhlins HO 227 (`60360-08` spring, `343.5` mm eye-to-eye, `99.5` mm stroke); lower eye `[-12.0, -115, 262.0]` mm; top eye `[76.9, -115, 593.8]` mm (`15.0°` forward lean); mount box `rt`: `[100.0, ±110.5, 684.5]` mm; `hoop_brace` (`hp → pv`, CHS `31.8×2.0`) present; hoop top at `x = 600` mm | Right-side (`y = -115` mm) Öhlins HO 227 (`60360-08` spring); lower eye `[-5.0, -115, 280.0]` mm (`5` mm behind axle); top eye `[30.9, -115, 621.6]` mm (**`6.0°`** forward lean, **`+27.8` mm higher**, **`46.0` mm further aft**); mount box `rt`: `[30.9, ±105.0, 721.3]` mm (**`+36.8` mm higher**, **`69.1` mm further aft**); `hoop_brace` removed; upright hoop at `x = 455` mm (`hl` `[455, ±192, 262]` → `hp` `[455, ±135, 650]`); `rtop`: `[296.8, ±123.8, 676.6]` mm (`t = 0.28`); mean MR **`0.9935`**, progression **`1.0009`**, stroke for `100` mm wheel travel **`99.35` mm** (`100.2` mm travel at `99.5` mm stroke) | Stands near-upright (`6.0°` vs `15.0°`) behind the axle on the right; unbraced upright hoop at the rear of the battery bay matches `wa18`/`wa19`. |
| 3 | **Taller steering head** | `rake_deg`: `26.0°`; `head_tube_s`: `[775, 935]` mm (`160` mm length along steer axis); `ht_bot`: `[1099.6, 0, 696.6]` mm, `ht_top`: `[1029.5, 0, 840.4]` mm; `steer_axis_top`: `0.700` m | `rake_deg`: `26.0°`; `head_tube_s`: `[735, 1085]` mm (**`350` mm** length along `26.0°` steer axis); `ht_bot`: `[1117.2, 0, 660.6]` mm, `ht_top`: `[963.7, 0, 975.2]` mm (**`+134.8` mm higher top**); `down_tube_s`: `820` mm, `gusset_s`: `920` mm; `steer_axis_top`: `0.838` m | Matches reference steering head height and `26°` angle across side and walk-around views. |
| 4 | **Pack lowered into floor; switchgear moved under floor lid** | `lid_top_z`: `300.0` mm plus raised `hv_box` (`x = 432..530` mm, `z = 300..362` mm, connectors to `392` mm) → parity `top_face_z = 362.0` mm vs `262.0` mm rail centreline (`+100.0` mm, FAIL vs `±30` mm) | `lid_top_z`: **`280.0` mm** (`floor_z = 199.85` mm, tub `x = 408..886` mm); raised `hv_box` removed and all switchgear (`main_contactor`, `main_fuse`, `precharge_relay`, `precharge_resistor`, `shunt`, `bms_board`, recessed `HV_TS+`/`HV_TS-`/`LV_connector`/`vent`) moved into the internal rear bay (`x = 411..471` mm, `z <= 275` mm) **under the flat floor lid** → `top_face_z = 280.0` mm (**`+18.0` mm** vs `262.0` mm rail centreline and **`-20.15` mm** vs `300.15` mm rail top, both within `±30` mm); kerb+rider ground clearance `161.8` mm (`slab.py`) / `164.8` mm (`multibody`), `>= 160` mm S1 target | Eliminates the `+100` mm top-face protrusion; all frame clearances pass (`min_clearance = 7.13` mm vs `5.54` mm required). |
| 5 | **Motor moved forward** | `sa_motor`: `[143.0, 158.0, 324.5]` mm (`143.0` mm ahead of rear axle, FAIL vs `>= 217` mm parity check) | `sa_motor`: **`[225.0, 158.0, 324.5]` mm** (**`225.0` mm** ahead of rear axle, `+82.0` mm forward, `>= 217` mm parity check); `sa_jog`: `[295.0, 163.0, 312.0]` mm; `pivot`: `[355.0, ±132.0, 325.0]` mm; minimum motor-to-frame clearance over `-10..+100` mm rear travel is `16.5` mm (`>= 10` mm required) | Meets `motor_ahead_of_rear_wheel` (`217 <= 225 <= 405` mm) and clears the frame over full suspension travel. |

## 2. Lateral CoM Balance

- **Swingarm (left-side drive kept):** `24.61` kg at `[139.2, +143.0, 302.6]` mm (`+3,519` kg·mm).
- **Battery pack (internal switchgear & BMS biased to right `-y`):** `21.10` kg at `[667.9, -3.2, 238.9]` mm (`-68` kg·mm; was `+0.6` mm in rev 6).
- **Under-seat electronics & harness (controller, 450 W charger, enclosure, DC-DC, VCU, harness mounted on right `-y`):** shifted to `y = -40..-90` mm, moving the `86.80` kg sprung `chassis` body CoM from `y = -0.3` mm (rev 6) to **`y = -8.9` mm** (`-769` kg·mm).
- **Net vehicle kerb CoM:** `137.87` kg at `[535.9, +21.1, 427.6]` mm — lateral CoM reduced from **`+26.8` mm** (rev 6) to **`+21.1` mm** (rev 7), and **`+13.7` mm** with the `75` kg rider (`212.87` kg total).

## 3. Structure Results (`/media/NG/rea-hardware/runs/mushak-phase1b/structure`)

- **Frame mass:** beams `26.14` kg; as-built fabrication `27.0` kg (`24.13` kg tubes + `2.13` kg plates + `0.74` kg weld metal), kerb `137.9` kg, GVW `287.9` kg.
- **Static & dynamic road-peak cases (criterion `SF >= 1.5`):** **ALL PASS**
  - `bump_front_3g`: `SF = 2.99` (`down_tube`, `71.8` MPa)
  - `bump_rear_3g`: `SF = 2.23` (`seat_rail_R`, `96.2` MPa)
  - `vertical_3g`: `SF = 1.81` (`seat_rail_R`, `119.0` MPa)
  - `braking_1g`: `SF = 1.94` (`head_tube`, `110.8` MPa)
  - `cornering_1g`: `SF = 3.72` (`head_tube`, `57.8` MPa)
  - `pillion_step_on`: `SF = 2.58` (`peg_stub_L`, `83.2` MPa)
  - `torsion`: `SF = 3.27` (`down_tube`, `65.7` MPa; torsional stiffness `1.19` kN·m/deg)
  - `drive_rated`: `SF = 9.44` (`seat_rail_R`, `22.8` MPa)
  - `road_peak` (D7/D8 nominal envelope): `SF = 2.23` (`head_tube`, `96.3` MPa)
- **Bottomed-suspension pothole abuse (no-bend criterion `SF >= 1.0`):** **PASS**
  - `road_abuse_bottomed` (`2up pothole_20 tyre x1.25`, suspension bottomed): **`SF = 1.10`** (`floor_loop`, `196.1` MPa)
- **Weld fatigue life (100,000 km target):** **PASS**
  - Worst weld `J01a` (`down_tube` on `head_tube`, `FAT 63`): **`146,513` km** (worst tyre corner), **`330,296` km** (nominal)
  - Second weld `J02a` (`down_tube` on `floor_loop`, `FAT 63`): **`285,739` km** (worst), **`563,135` km** (nominal)
- **Stiffness & modal:**
  - `head_lateral`: `298` N/mm; `head_torsion_roll`: `1.19` kN·m/deg; `head_twist_about_steer_axis`: `1.49` kN·m/deg; `pivot_x`: `2,108` N/mm; `pivot_y`: `164` N/mm; `pivot_z`: `214` N/mm; `pivot_axis_roll`: `1,270` N·m/deg; `pivot_axis_yaw`: `1,670` N·m/deg.
  - Bare-frame free-free modes: `28.0`, `40.5`, `43.4`, `44.6`, `46.2`, `49.2`, `61.5`, `89.1`, `90.9`, `95.9` Hz; G6.3 forced response max stress amplitude `1.40` MPa at `100` Hz.

## 4. Test Suite Results

- `PYTHONPATH=src .venv/bin/python -m pytest -q tests/vehicle -m "not slow"`: **`187 passed, 5 deselected`** (including new rev-7 geometry tests in `tests/vehicle/test_frame_rev6.py` and `tests/vehicle/test_battery_slab.py`).
