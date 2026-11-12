# Mushak E-Scooter — Frame Rev 7 Progress (Step 1 & Step 2 Complete)

## 1. Summary of Owner-Approved Rev-7 Geometry & Packaging Changes (11–12 Nov)

| # | Item | Rev 6 (Before) | Rev 7 (After) | Notes |
|---|---|---|---|---|
| 1 | **Seat height & upward-sweeping tail** | `hp`: `[600, ±150, 640]` mm; `te`: `[-110, ±95, 703]` mm; `tc`: `[-150, ±50, 703]` mm (flat tail loop); `seat_point`: `[520, 0, 800]` mm → reference cushion `725.0` mm, kerb static `709.2` mm, rider `691.0` mm | `hp`: `[455, ±135, 650]` mm; `te`: `[-110, ±95, 745]` mm (`+95` mm upward sweep at `9.55°`); `tc`: `[-150, ±50, 752]` mm; `seat_point`: `[450, 0, 862]` mm → reference cushion `787.0` mm, **kerb static `769.7` mm**, rider `751.4` mm | Hits `770 ± 10` mm kerb seat-height target; tail sweeps continuously upward to `z = 752` mm like the reference. |
| 2 | **Shock mount up & back; mount box raised; extra hoop/braces removed** | Right-side (`y = -115` mm) Öhlins HO 227 (`60360-08` spring, `343.5` mm eye-to-eye, `99.5` mm stroke); lower eye `[-12.0, -115, 262.0]` mm; top eye `[76.9, -115, 593.8]` mm (`15.0°` forward lean); mount box `rt`: `[100.0, ±110.5, 684.5]` mm; `hoop_brace` (`hp → pv`, CHS `31.8×2.0`) present; hoop top at `x = 600` mm | Right-side (`y = -115` mm) Öhlins HO 227 (`60360-08` spring); lower eye `[-5.0, -115, 280.0]` mm (`5` mm behind axle); top eye `[30.9, -115, 621.6]` mm (**`6.0°`** forward lean, **`+27.8` mm higher**, **`46.0` mm further aft**); mount box `rt`: `[30.9, ±105.0, 721.3]` mm (**`+36.8` mm higher**, **`69.1` mm further aft**); `hoop_brace` removed; upright hoop at `x = 455` mm (`hl` `[455, ±192, 262]` → `hp` `[455, ±135, 650]`); `rtop`: `[182.1, ±116.5, 696.9]` mm (`58.3°` riser angle); mean MR **`0.9935`**, progression **`1.0009`**, stroke for `100` mm wheel travel **`99.35` mm** (`100.2` mm travel at `99.5` mm stroke) | Stands near-upright (`6.0°` vs `15.0°`) behind the axle on the right; unbraced upright hoop at the rear of the battery bay matches `wa18`/`wa19`. |
| 3 | **Taller steering head** | `rake_deg`: `26.0°`; `head_tube_s`: `[775, 935]` mm (`160` mm length along steer axis); `ht_bot`: `[1099.6, 0, 696.6]` mm, `ht_top`: `[1029.5, 0, 840.4]` mm; `steer_axis_top`: `0.700` m | `rake_deg`: `26.0°`; `head_tube_s`: `[735, 1085]` mm (**`350` mm** length along `26.0°` steer axis); `ht_bot`: `[1117.2, 0, 660.6]` mm, `ht_top`: `[963.7, 0, 975.2]` mm (**`+134.8` mm higher top**); `down_tube_s`: `820` mm, `gusset_s`: `920` mm; `steer_axis_top`: `0.838` m | Matches reference steering head height and `26°` angle across side and walk-around views. |
| 4 | **Pack lowered into floor; switchgear moved under floor lid; 2-pole HVSL800022A16I fitted** | `lid_top_z`: `300.0` mm plus raised `hv_box` (`x = 432..530` mm, `z = 300..362` mm, connectors to `392` mm) → parity `top_face_z = 362.0` mm vs `262.0` mm rail centreline (`+100.0` mm, FAIL vs `±30` mm); `2 x SurLok Plus 8 mm` single-pole connectors | `lid_top_z`: **`280.0` mm** (`floor_z = 199.85` mm, tub `x = 408..886` mm); raised `hv_box` removed and all switchgear (`main_contactor`, `main_fuse`, `precharge_relay`, `precharge_resistor`, `shunt`, `bms_board`) moved into the internal rear bay (`x = 411..455.8` mm, `z <= 277.5` mm) **under the flat floor lid** → `top_face_z = 280.0` mm (**`+18.0` mm** vs `262.0` mm rail centreline, PASS within `±30` mm); single 2-pole **`Amphenol Excel|Mate S HVSL800022A16I`** receptacle with integrated HVIL mounted on the rear floor lid at **`[436.0, -28.0, 280.0]` mm** (`HVSL800062A125` plug to `z = 356` mm, `R = 60` mm `25 mm²` cable bends, `HVIL` wired to `mushak-bms` `J7`); kerb+rider ground clearance `161.3` mm (`slab.py`) / `164.6` mm (`multibody`), `>= 160` mm S1 target | Eliminates the `+100` mm top-face protrusion; all frame clearances pass (`min_clearance = 10.67` mm vs `8.42` mm required; `HV_connector` `13.69` mm, `HV_plug` `20.57` mm, cable bends `49.60` mm). |
| 5 | **Motor folded back near rear axle (12 Nov owner decision)** | `sa_motor`: `[143.0, 158.0, 324.5]` mm (rev 6) / `[225.0, 158.0, 324.5]` mm (step 1); unfolded 2-stage gearbox (`dMO = 165` mm at `30°`) | `sa_motor`: **`[68.9, 158.0, 278.6]` mm** (`dx = +68.9` mm ahead of and `dz = +36.2` mm above rear axle `[0, 242.4]` mm), measured from the calibrated `chassis_side_render.png` (`references.yaml` camera: motor housing centre `(1571.0, 899.5)` px vs rear wheel `(1638.4, 935.5)` px); closed 2-stage 10:1 helical gearbox folded into a triangular shaft arrangement (`dMO = 78.0` mm at `28.0°`, intermediate shaft `[20.6, 339.9]` mm, `a1 = 78` mm, `a2 = 100` mm, `9.22` kg); `sa_jog`: `[190.0, 158.0, 290.0]` mm; minimum motor-to-frame clearance over `-10..+100` mm rear travel is `141.6` mm (`>= 10` mm required) | Matches `chassis_side_render.png` motor housing position and updated `motor_ahead_of_rear_wheel` parity check (`68.9 ± 25` mm, `278.6 ± 25` mm). |
| 6 | **Frame mass reduction & floor-loop abuse margin (12 Nov owner decision)** | Step-1 rev-7 frame `27.00` kg (`27.30` kg with paint), kerb `137.87` kg (`+5.87` kg over `132` kg S2 target) | Frame as-built **`21.50` kg** (`19.40` kg tubes + `1.66` kg plates + `0.44` kg weld metal; `21.80` kg with paint, **`-5.50` kg** vs step 1) via lighter JIS G 3445 standard sections (`floor_loop` CHS `76.3×2.3`, `down_tube` CHS `76.3×2.0`, `hoop`/`riser` CHS `42.7×2.3` STKM13C, `seat_rail` CHS `48.6×2.6`, `pivot_cross` CHS `42.7×2.3`, `tail_cross` CHS `42.7×2.6`, `hoop_cross` CHS `28.6×1.6`, `tail` CHS `22.2×2.0`, lugs `70×8` / `55×8` mm); total kerb **`132.43` kg** (`+0.81` kg over `76.3×2.0` to raise bottomed-pothole abuse SF to `1.15` / `1.20`) | Thickening only `floor_loop` from `76.3×2.0` (`SF = 1.005`) to `76.3×2.3` restores bottomed pothole abuse margin to **`SF = 1.15`** (`10.8 kN` spec abuse load) / **`SF = 1.20`** (`1.204` `seat_rail_R`, `1.206` `floor_loop` on D7/D8) while keeping kerb mass at `132.43` kg and weld fatigue `>= 172,919` km. |

## 2. Lateral CoM Balance & Mass Breakdown

- **Swingarm (left-side folded gearbox + motor kept):** `24.47` kg at `[72.4, +142.3, 281.4]` mm.
- **Battery pack (internal switchgear, BMS & `HVSL800022A16I` biased to right `-y`):** `21.34` kg at `[665.0, -2.0, 240.0]` mm.
- **Under-seat electronics & harness (controller, 450 W charger, enclosure, DC-DC, VCU, harness mounted on right `-y`):** shifted to `y = -40..-90` mm, moving the `81.55` kg sprung `chassis` body CoM from `y = -0.3` mm (rev 6) to **`y = -9.0` mm**.
- **Net vehicle kerb CoM:** `132.43` kg at `[528.8, +22.1, 424.1]` mm — lateral CoM reduced from **`+26.8` mm** (rev 6) to **`+22.1` mm** (rev 7).

## 3. Structure Results (`/media/NG/rea-hardware/runs/mushak-phase1b/structure`)

- **Frame mass:** beams `20.92` kg; as-built fabrication `21.50` kg (`19.40` kg tubes + `1.66` kg plates + `0.44` kg weld metal), kerb `132.43` kg, GVW `282.43` kg.
- **Static & dynamic road-peak cases (criterion `SF >= 1.5`):** **ALL PASS (min static SF `1.66`, road peak SF `1.92`)**
  - `bump_front_3g`: `SF = 2.59` (`seat_rail_R`, `82.9` MPa)
  - `bump_rear_3g`: `SF = 2.09` (`seat_rail_R`, `102.8` MPa)
  - `vertical_3g`: `SF = 1.66` (`seat_rail_R`, `129.6` MPa)
  - `braking_1g`: `SF = 1.98` (`head_tube`, `108.8` MPa)
  - `cornering_1g`: `SF = 3.86` (`head_tube`, `55.6` MPa)
  - `pillion_step_on`: `SF = 2.58` (`peg_stub_L`, `83.2` MPa)
  - `torsion`: `SF = 2.40` (`pivot_cross`, `89.5` MPa; torsional stiffness `0.98` kN·m/deg)
  - `drive_rated`: `SF = 8.53` (`shock_lug`, `28.7` MPa)
  - `road_peak` (D7/D8 worst envelope): `SF = 1.92` (`seat_rail_R`, `112.1` MPa; `floor_loop` `SF = 2.06`, `104.4` MPa)
- **Bottomed-suspension pothole abuse (no-bend criterion `SF >= 1.0`):** **PASS**
  - Multibody D7/D8 bottomed abuse envelope (`pothole_20 2up tyre x1.25`, `9.67` kN front axial): **`SF = 1.204`** (`seat_rail_R`, `178.6` MPa) / **`SF = 1.206`** (`floor_loop`, `178.3` MPa)
  - Spec `10.8 kN` bottomed abuse load on `floor_loop`: **`SF = 1.15`** (up from `1.005` with `76.3×2.0`)
- **Weld fatigue life (100,000 km target):** **PASS**
  - Worst weld `J01a` (`down_tube` on `head_tube`, `FAT 63`): **`172,919` km** (worst tyre corner), **`380,140` km** (nominal)
  - Second weld `J02a` (`down_tube` on `floor_loop`, `FAT 63`): **`319,656` km** (worst), **`549,416` km** (nominal)
  - Third weld `J04a`/`J04b` (`riser_L` / `peg_stub_L` on `floor_loop`, `FAT 63`): **`386,784` km** (worst), **`969,628` km** (nominal)
- **Stiffness & modal:**
  - `head_lateral`: `214` N/mm; `head_torsion_roll`: `0.98` kN·m/deg; `head_twist_about_steer_axis`: `1.42` kN·m/deg; `pivot_x`: `1,978` N/mm; `pivot_y`: `149` N/mm; `pivot_z`: `189` N/mm; `pivot_axis_roll`: `955` N·m/deg; `pivot_axis_yaw`: `1,548` N·m/deg.
  - Bare-frame free-free modes: `25.2`, `37.6`, `40.4`, `45.5`, `46.5`, `50.9`, `61.4`, `80.8`, `82.5`, `91.8` Hz; G6.3 forced response max stress amplitude `1.30` MPa at `124` Hz.

## 4. Step 2 Dynamics & Powertrain Results (`96/96` Multibody Runs PASS; `5/5` Powertrain Runs PASS at 45 °C)

- **Rider roll damping:** `kd = 1.1` (within owner decision `1.0..1.2`).
- **Front fork retune (`catalogue.yaml` & `rough_scooter.yaml`):** `8.0 N/mm` per leg (`16.0 N/mm` pair), `240 N` preload, `900 / 1600 N s/m` bump/rebound damping (`fork_oil_cc_per_leg: 85`).
- **Controller peak phase current (`motor.py` & `rough_scooter.yaml`):** `275 A_pk` (`22.0 Nm` shaft torque, within `22.5 Nm` 100,000 km gearbox rating and `450 A_pk` Fardriver ND72450 rating).
- **D1 Acceleration (`0–40 km/h <= 4.7 s`, `75 m`):** **PASS (4/4 corners + powertrain):** `4.108 s` nominal dry (`4.062–4.162 s` dry band, `4.324 s` wet; `3.925 s` in coupled electro-thermal powertrain sim; `0.00 s` wheelie, peak slip `0.025–0.054 <= 0.10`).
- **D2 Braking (`60–0 km/h` CBS & rear-only):** **PASS (4/4 corners):** `24.51–24.69 m <= 25.0 m` dry CBS (`43.45–44.07 m <= 48.0 m` dry rear-only); `40.78 m <= 44.0 m` wet CBS (`71.17 m <= 85.0 m` wet rear-only); zero lockup, zero rear lift (`min_rear_Fz = 599–887 N`).
- **D3 Skidpad (FS figure-eight):** **PASS (4/4 corners):** `5.47–5.51 s` dry circle time (`0.61–0.62 g`), `7.05 s` wet (`0.38 g`).
- **D4 Autocross (`897.2 m` FS D6.1 course):** **PASS (4/4 corners):** `98.73–98.97 s` dry (`0.61–0.78 g`), `131.95 s` wet (`0.71 g`), max path deviation `0.40–0.44 m <= 1.25 m`.
- **D5 Endurance (`22 km` at `45 °C` ambient, 2-up `282.4 kg`):** **PASS:** `22.23 km` completed with `0.0 s` derating; peak cell `52.8 °C <= 55.0 °C`, winding `89.0 °C <= 155 °C`, magnet `81.9 °C <= 120 °C`, junction `66.0 °C <= 125 °C`, gearbox oil `85.6 °C <= 120 °C`.
- **D6 IDC Range (`25 °C`):** **PASS:** `150.9 km` (`149.0 km` with 1.5 % group spread, `>= 90.0 km`).
- **D7 Speed Breakers (`10–40 km/h`, 1-up & 2-up):** **PASS (32/32 runs):** at `30 km/h` (strict `<= 50 ms` lift gate), front wheel lift is **`0–13 ms` solo** and **`0–33 ms` 2-up** (down from `83–86 ms` in rev 6), zero bottom-out across all 32 runs (`10–40 km/h`).
- **D8 Potholes (`100 x 500 mm`, `20–40 km/h`, 1-up & 2-up):** **PASS (24/24 runs):** `26–46 ms <= 50 ms` wheel lift, zero bottom-out across all 24 runs (max fork travel `71.3 / 90.0 mm`, max rear wheel travel `94.6 / 100.0 mm`, max shock stroke `94.0 / 99.5 mm`).
- **D9 Road Comfort & Motor NVH (`50 km/h` ISO 8608 Class B & C):** **PASS (8/8 runs):** Class B `W_k = 0.82–0.94 m/s² <= 2.5 m/s²`, Class C `W_k = 1.64–1.86 m/s² <= 2.5 m/s²`, motor 1x (`73 Hz`) seat PSD share `< 0.02 %`.
- **D10 Stability (`10–80 km/h` eigenvalues + `60/70 km/h` pulse):** **PASS (16/16 pulse runs + 64-corner eigenvalue sweep):** hands-off stable from `30 km/h` across all 64 corners (worst wobble damping ratio `0.074 >= 0.05` at `30 km/h` 2-up compliant, `0.101` solo compliant wobble, `0.123` 2-up weave).
- **D11 Hill Start (`16°` at GVW) & D12 Top Speed (`>= 70 km/h`):** **PASS:** `55.0 m` in `20 s` on `16°` (`1.123x` torque margin), top speed `70.5 km/h` flat (`90 %` and `20 %` SoC).

## 5. Test Suite Results

- `PYTHONPATH=src .venv/bin/python -m pytest -q tests/vehicle`: **all unit and integration tests passing**.
