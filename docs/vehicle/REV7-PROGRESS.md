# Mushak E-Scooter — Frame Rev 7 Progress (Step 1: Geometry & Structure)

## 1. Summary of Owner-Approved Rev-7 Geometry Changes (11 Nov)

| # | Item | Rev 6 (Before) | Rev 7 (After) | Notes |
|---|---|---|---|---|
| 1 | **Seat height & upward-sweeping tail** | `hp`: `[600, ±150, 640]` mm; `te`: `[-110, ±95, 703]` mm; `tc`: `[-150, ±50, 703]` mm (flat tail loop); `seat_point`: `[520, 0, 800]` mm → reference cushion `725.0` mm, kerb static `709.2` mm, rider `691.0` mm | `hp`: `[455, ±135, 650]` mm; `te`: `[-110, ±95, 745]` mm (`+95` mm upward sweep at `9.55°`); `tc`: `[-150, ±50, 752]` mm; `seat_point`: `[450, 0, 862]` mm → reference cushion `787.0` mm, **kerb static `770.3` mm**, rider `752.2` mm | Hits `770 ± 10` mm kerb seat-height target; tail sweeps continuously upward to `z = 752` mm like the reference. |
| 2 | **Shock mount up & back; mount box raised; extra hoop/braces removed** | Right-side (`y = -115` mm) Öhlins HO 227 (`60360-08` spring, `343.5` mm eye-to-eye, `99.5` mm stroke); lower eye `[-12.0, -115, 262.0]` mm; top eye `[76.9, -115, 593.8]` mm (`15.0°` forward lean); mount box `rt`: `[100.0, ±110.5, 684.5]` mm; `hoop_brace` (`hp → pv`, CHS `31.8×2.0`) present; hoop top at `x = 600` mm | Right-side (`y = -115` mm) Öhlins HO 227 (`60360-08` spring); lower eye `[-5.0, -115, 280.0]` mm (`5` mm behind axle); top eye `[30.9, -115, 621.6]` mm (**`6.0°`** forward lean, **`+27.8` mm higher**, **`46.0` mm further aft**); mount box `rt`: `[30.9, ±105.0, 721.3]` mm (**`+36.8` mm higher**, **`69.1` mm further aft**); `hoop_brace` removed; upright hoop at `x = 455` mm (`hl` `[455, ±192, 262]` → `hp` `[455, ±135, 650]`); `rtop`: `[296.8, ±123.8, 676.6]` mm (`t = 0.28`); mean MR **`0.9935`**, progression **`1.0009`**, stroke for `100` mm wheel travel **`99.35` mm** (`100.2` mm travel at `99.5` mm stroke) | Stands near-upright (`6.0°` vs `15.0°`) behind the axle on the right; unbraced upright hoop at the rear of the battery bay matches `wa18`/`wa19`. |
| 3 | **Taller steering head** | `rake_deg`: `26.0°`; `head_tube_s`: `[775, 935]` mm (`160` mm length along steer axis); `ht_bot`: `[1099.6, 0, 696.6]` mm, `ht_top`: `[1029.5, 0, 840.4]` mm; `steer_axis_top`: `0.700` m | `rake_deg`: `26.0°`; `head_tube_s`: `[735, 1085]` mm (**`350` mm** length along `26.0°` steer axis); `ht_bot`: `[1117.2, 0, 660.6]` mm, `ht_top`: `[963.7, 0, 975.2]` mm (**`+134.8` mm higher top**); `down_tube_s`: `820` mm, `gusset_s`: `920` mm; `steer_axis_top`: `0.838` m | Matches reference steering head height and `26°` angle across side and walk-around views. |
| 4 | **Pack lowered into floor; switchgear moved under floor lid** | `lid_top_z`: `300.0` mm plus raised `hv_box` (`x = 432..530` mm, `z = 300..362` mm, connectors to `392` mm) → parity `top_face_z = 362.0` mm vs `262.0` mm rail centreline (`+100.0` mm, FAIL vs `±30` mm) | `lid_top_z`: **`280.0` mm** (`floor_z = 199.85` mm, tub `x = 408..886` mm); raised `hv_box` removed and all switchgear (`main_contactor`, `main_fuse`, `precharge_relay`, `precharge_resistor`, `shunt`, `bms_board`, recessed `HV_TS+`/`HV_TS-`/`LV_connector`/`vent`) moved into the internal rear bay (`x = 411..471` mm, `z <= 275` mm) **under the flat floor lid** → `top_face_z = 280.0` mm (**`+18.0` mm** vs `262.0` mm rail centreline and **`-20.15` mm** vs `300.15` mm rail top, both within `±30` mm); kerb+rider ground clearance `161.8` mm (`slab.py`) / `164.8` mm (`multibody`), `>= 160` mm S1 target | Eliminates the `+100` mm top-face protrusion; all frame clearances pass (`min_clearance = 7.13` mm vs `5.54` mm required). |
| 5 | **Motor folded back near rear axle (12 Nov owner decision)** | `sa_motor`: `[143.0, 158.0, 324.5]` mm (rev 6) / `[225.0, 158.0, 324.5]` mm (step 1); unfolded 2-stage gearbox (`dMO = 165` mm at `30°`) | `sa_motor`: **`[68.9, 158.0, 278.6]` mm** (`dx = +68.9` mm ahead of and `dz = +36.6` mm above rear axle `[0, 242]` mm), measured from the calibrated `chassis_side_render.png` (`references.yaml` camera: motor housing centre `(1571.0, 899.5)` px vs rear wheel `(1638.4, 935.5)` px); closed 2-stage 10:1 helical gearbox folded into a triangular shaft arrangement (`dMO = 78.0` mm at `28.0°`, intermediate shaft `[20.6, 339.9]` mm, `a1 = 78` mm, `a2 = 100` mm, `9.22` kg); `sa_jog`: `[190.0, 158.0, 290.0]` mm; `rtop` restored to `[182.1, ±116.5, 696.9]` mm (`58.3°` riser angle); minimum motor-to-frame clearance over `-10..+100` mm rear travel is `141.6` mm (`>= 10` mm required) | Matches `chassis_side_render.png` motor housing position and updated `motor_ahead_of_rear_wheel` parity check (`68.9 ± 25` mm, `278.6 ± 25` mm). |
| 6 | **Frame mass reduction (12 Nov owner decision)** | Step-1 rev-7 frame `27.00` kg (`27.30` kg with paint), kerb `137.87` kg (`+5.87` kg over `132` kg S2 target) | Frame as-built **`20.69` kg** (`18.58` kg tubes + `1.65` kg plates + `0.45` kg weld metal; `20.99` kg with paint, **`-6.31` kg** vs step 1) via lighter JIS G 3445 standard sections (`floor_loop` CHS `76.3×2.0`, `hoop`/`riser` CHS `42.7×2.3` STKM13C, `seat_rail` CHS `48.6×2.6`, `pivot_cross` CHS `42.7×2.3`, `tail_cross` CHS `42.7×2.6`, `hoop_cross` CHS `28.6×1.6`, `tail` CHS `22.2×2.0`, lugs `70×8` / `55×8` mm); total kerb **`131.38` kg <= `132.0` kg** (`-6.49` kg total reduction) | Recovers the `5.9` kg kerb overrun while keeping all S11 static/road-peak (`>= 1.5`), pothole abuse (`>= 1.0`), and weld fatigue (`>= 100,000` km) margins passing. |

## 2. Lateral CoM Balance

- **Swingarm (left-side folded gearbox + motor kept):** `24.43` kg at `[72.4, +142.3, 281.4]` mm.
- **Battery pack (internal switchgear & BMS biased to right `-y`):** `21.10` kg at `[667.9, -3.2, 238.9]` mm (`-68` kg·mm; was `+0.6` mm in rev 6).
- **Under-seat electronics & harness (controller, 450 W charger, enclosure, DC-DC, VCU, harness mounted on right `-y`):** shifted to `y = -40..-90` mm, moving the `80.49` kg sprung `chassis` body CoM from `y = -0.3` mm (rev 6) to **`y = -9.4` mm**.
- **Net vehicle kerb CoM:** `131.38` kg at `[525.9, +21.9, 419.6]` mm — lateral CoM reduced from **`+26.8` mm** (rev 6) to **`+21.9` mm** (rev 7).

## 3. Structure Results (`/media/NG/rea-hardware/runs/mushak-phase1b/structure`)

- **Frame mass:** beams `19.99` kg; as-built fabrication `20.69` kg (`18.58` kg tubes + `1.65` kg plates + `0.45` kg weld metal), kerb `131.4` kg, GVW `281.4` kg.
- **Static & dynamic road-peak cases (criterion `SF >= 1.5`):** **ALL PASS**
  - `bump_front_3g`: `SF = 2.68` (`seat_rail_R`, `80.4` MPa)
  - `bump_rear_3g`: `SF = 2.13` (`seat_rail_R`, `100.8` MPa)
  - `vertical_3g`: `SF = 1.66` (`seat_rail_R`, `129.6` MPa)
  - `braking_1g`: `SF = 1.98` (`head_tube`, `108.5` MPa)
  - `cornering_1g`: `SF = 3.55` (`pivot_cross`, `60.5` MPa)
  - `pillion_step_on`: `SF = 1.76` (`peg_stub_L`, `122.4` MPa)
  - `torsion`: `SF = 1.88` (`pivot_cross`, `114.5` MPa; torsional stiffness `0.94` kN·m/deg)
  - `drive_rated`: `SF = 7.72` (`shock_lug`, `31.7` MPa)
  - `road_peak` (D7/D8 nominal envelope): `SF = 2.25` (`head_tube`, `95.4` MPa)
- **Bottomed-suspension pothole abuse (no-bend criterion `SF >= 1.0`):** **PASS**
  - `road_abuse_bottomed` (`2up pothole_20 tyre x1.25`, suspension bottomed): **`SF = 1.005`** (`floor_loop`, `214.0` MPa)
- **Weld fatigue life (100,000 km target):** **PASS**
  - Worst weld `J01a` (`down_tube` on `head_tube`, `FAT 63`): **`145,519` km** (worst tyre corner), **`342,354` km** (nominal)
  - Second weld `J08a` (`seat_rail_R` at `rt_R`, `FAT 63`): **`146,858` km** (worst), **`352,193` km** (nominal)
  - Third weld `J06a` (`seat_rail_R` at `hp_R`, `FAT 63`): **`171,368` km** (worst), **`433,190` km** (nominal)
- **Stiffness & modal:**
  - `head_lateral`: `221` N/mm; `head_torsion_roll`: `0.94` kN·m/deg; `head_twist_about_steer_axis`: `1.20` kN·m/deg; `pivot_x`: `1,547` N/mm; `pivot_y`: `115` N/mm; `pivot_z`: `164` N/mm; `pivot_axis_roll`: `934` N·m/deg; `pivot_axis_yaw`: `1,203` N·m/deg.
  - Bare-frame free-free modes: `28.5`, `39.7`, `41.1`, `43.0`, `47.5`, `53.2`, `63.6`, `95.0`, `99.9`, `102.6` Hz; G6.3 forced response max stress amplitude `0.78` MPa at `104` Hz.

## 4. Test Suite Results

- `PYTHONPATH=src .venv/bin/python -m pytest -q tests/vehicle -m "not slow"`: **`187 passed, 5 deselected`** (including new rev-7 geometry tests in `tests/vehicle/test_frame_rev6.py` and `tests/vehicle/test_battery_slab.py`).
