# mushak-e-scooter Phase 2: Vehicle PCB Architecture, Harness & BMS Specification

Status: Phase 2 PCB planning and first-board (`mushak-bms`) specification, 11 Nov 2026.
Baseline vehicle: `mushak-e-scooter` (16S14P Molicel INR-21700-P45B pack, 57.6 V nominal / 67.2 V max / 40.0 V cutoff, 3.63 kWh; 4.7 kW peak QS138-class PMSM with 10:1 two-stage gearbox; bought Fardriver ND72450-class inverter, 450 W sealed onboard charger, and 60 V -> 12 V 150 W isolated DC-DC converter).
All custom PCBs are fabricated and assembled at **JLCPCB** using live-verified LCSC in-stock parts. Frame geometry (`src/rea_hardware/vehicle/structure/frame_p1_rev6.yaml`) is read-only in this task and runs in parallel with the frame rev-7 parity update.

---

## 1. System Block Diagram & Electrical Architecture

### 1.1 High-Voltage (HV) Tractive Domain & Low-Voltage (LV) Control Domain

The electrical system is partitioned into two galvanically isolated domains separated by a reinforced **`5 kVrms` (`5,000 Vrms` UL 1577)** isolation barrier across `ISO7741DWR` (`C571196`) and `ADUM6000ARIZ` (`C662492`) (or **`6 kVdc / 4.2 kVrms`** reinforced if the `H0505S-1WR2` `C7598645` / `C5369568` SIP-4 DC-DC option is populated; creepage `>= 3.0 mm` on PCB, `>= 500 Ohm/V` isolation resistance target):

1. **HV Tractive Domain (`PACK+` / `PACK-`, 40.0-67.2 Vdc):**
   - **16S14P Cell Stack (`battery/slab.py`):** 224 upright Molicel P45B cells in a single hex slab between the floor rails; Ni201 per-cell fuse tabs (0.2 mm thick, 2.0 x 3.0 mm neck, adiabatic melt $I^2t \approx 3350\text{--}6030\text{ A}^2\text{s}$).
   - **Main Fuse (`F1`):** Eaton Bussmann `FWX-150A` (150 A, 250 Vdc, 50 kA DC interrupting, clearing $I^2t = 6950\text{ A}^2\text{s}$) bolted in series with `PACK+` inside the rear HV switchgear box.
   - **Current Shunt (`R_SHUNT`):** `0.25 mOhm` 4-terminal metal-strip shunt (`Vishay WSBS8518` / `Isabellenhuette BVR` class) on the `PACK-` busbar return in the HV box, Kelvin-routed to the BMS.
   - **Main Contactor (`K_MAIN`):** Single TE KILOVAC `LEV100A4ANG` (900 Vdc, 100 A continuous, 12 V 5.5 W coil) on `PACK+` (scooter-grade HV safety per `DESIGN.md` section 11, 10 Nov decision).
   - **Precharge Path (`K_PRE` + `R_PRE`):** Sealed 100 Vdc / 10 A NO precharge relay (`K_PRE`) in series with a `47 Ohm 50 W` aluminium-housed wirewound resistor (`Arcol HS50` class) bypassing `K_MAIN` to charge the Fardriver DC-link capacitance ($C_{\text{dc}} = 2.0\text{ mF}$ nominal, $1.5\text{--}2.2\text{ mF}$ typical, $1.0\text{--}4.0\text{ mF}$ check range in `battery/layout.py`; $\tau = 94\text{ ms}$ nominal, $t_{90\%} = 216\text{ ms}$ / $162\text{--}238\text{ ms}$, $t_{95\%} = 282\text{ ms}$ / $211\text{--}310\text{ ms}$, valid completion window **`150–500 ms`** to `90 %` / **`140–600 ms`** to `95 %`) before `K_MAIN` closes.
   - **Active Discharge Path (`K_DIS` + `R_DIS`):** Normally-closed relay (`K_DIS`) in series with a `220 Ohm 25 W` wirewound bleed resistor across the vehicle-side `HV_LINK+` / `HV_LINK-` bus.
   - **Traction Inverter & Chargers:** Fardriver `ND72450`-class controller (100 A bus limit, 35 A regen limit) and 450 W sealed onboard charger (plus optional 450 W offboard charger path) connected via a single 2-pole **`Amphenol Excel|Mate S HVSL800022A16I`** (`HVSL800 02 2 A` Coding A) IP67/IP6K9K HV panel receptacle (`HV_TS+`, `HV_TS-`, plus built-in 2-pin HVIL interlock contacts; rated `200 A` max at `70 °C` with `50 mm²` cable and `150 A` continuous at `85 °C` / `170 A` at `70 °C` with `25 mm²` cable, `1000 Vdc`, `>= 50` mating cycles) mounted on the rear switchgear-bay lid at `[436.0, -28.0, 280.0] mm` (behind the `x = 455 mm` seat-frame hoop, under the hinged seat / service cover), mated to an `HVSL800062A125` straight plug (or `HVSL800082A125` 90° plug) **[decided 11 Nov; updated for Rev 7]** .

2. **LV Chassis Domain (`+12V_AUX` / `+12V_IGN` / `+12V_SW`, 9-16 Vdc):**
   - Supplied by the bought **60 V -> 12 V 150 W (12.5 A) isolated DC-DC converter** in the under-seat controller enclosure, backed by a hold-up bulk capacitor / 12 V LiFePO4 or AGM buffer rail so contactor sequencing, hazard lamps, and BMS logging operate during precharge and after HV shutdown.
   - Distributed and protected by `mushak-vcu` using automotive smart high-side switches (`TI TPS1H100` / `ST VN7050ASTR`) with per-channel current sense and short-circuit foldback—no expendable blade fuses required for lighting or horn branches.

### 1.2 System Topology Diagram

```
====================================================================================================
                               HIGH-VOLTAGE TRACTIVE DOMAIN (40.0 - 67.2 Vdc)
====================================================================================================

  +---------------------------+        +--------------+        +--------------------+
  | 16S14P Molicel P45B Stack |        | Main Fuse F1 |        |  K_PRE + R_PRE     |
  | 224 cells, Ni201 tabs     |        | FWX-150A     |   +--->|  100V NO + 47R 50W |--+
  | 17 cell taps (C0..C16)    |--PACK+->| 150A 250Vdc  |--+    +--------------------+  |
  | 8 pack NTCs (T1..T8)      |        +--------------+  |                             +--> HV_TS+
  +-------------+-------------+                          +---->|  K_MAIN            |--+   (HVSL800022A16I
                |                                              |  LEV100A4ANG (12V) |      2-Pole + HVIL)
                +--PACK---> [ R_SHUNT 0.25 mOhm 4-wire ] ----->+--------------------+-------> HV_TS-
                    |                      |                                                 |
       (17 taps, 8 NTCs)          (Kelvin SRP/SRN)             [ K_DIS (NC) + R_DIS 220R ]   |
                    v                      v                   (Vehicle-side bus bleed)      |
  +--------------------------------------------------------+                 |               |
  | 1. mushak-bms (Inside Pack HV Box, Vertical on FR-4)   |<--- HV_LINK+ ---+---------------+
  |  - HV Side: TI BQ76952PFBR (16S AFE, Passive Balance,  |                 |
  |    Hardware SCD/OCD/COV/CUV, Internal/Ext NTCs)        |                 +--> Fardriver ND72450
  |  =====[ 5 kVrms Isolation: ISO7741DWR + ADUM6000ARIZ ]=|                 +--> 450W Onboard OBC
  |  - LV Side: STM32G473RCT6 + CAN_PT + Contactor/Prechg  |                 +--> 60V->12V 150W DCDC
  |    Drivers + IMD Hook (Bender IR155-3204) + TSAL       |                 +--> IMD HV Sense Taps
  +---------------------------+----------------------------+
                              |
             Deutsch DT 12-pin| (12V, GND, CAN_PT, SHUTDOWN_LOOP, HVIL, IMD_OK)
                              v
====================================================================================================
                               LOW-VOLTAGE CONTROL DOMAIN (12 Vdc, Isolated)
====================================================================================================

                  CAN_PT (500 kbps: BMS, VCU, Fardriver Inverter, OBC)
    <==================================================================================>
          |                                      |                              |
          |                                      v                              v
          |                   +------------------------------------+   +----------------+
          |                   | 2. mushak-vcu (Under Seat Front)   |   | 8. mushak-     |
          |                   |  - STM32G473RCT6 (Dual FDCAN)      |   |    charge-port |
          |                   |  - Dual APPS1/APPS2 Conditioning   |<->|  - Plug Sense  |
          |                   |  - Hardware BSPD (Brake+APPS Comp) |   |    (HW Inhibit)|
          |                   |  - Shutdown/HVIL Loop Supervisor   |   |  - Flap Lock   |
          |                   |  - Smart High-Side Load Switches   |   |  - RGB Status  |
          |                   |    (VN7050ASTR / TPS1H100)         |   |  - Inlet NTC   |
          |                   +----+------------+-------------+----+   +----------------+
          |                        |            |             |
          |       CAN_BODY         |            |             +---> Rear Harness (H6):
          |      (500 kbps)        |            |                   +--------------------+
          v                        v            |                   | 7. mushak-taillight|
  +----------------------------+   |            |                   |  - Tail/Stop Red   |
  | 3. mushak-dash (Handlebar) |<--+            |                   |  - Turn L/R Amber  |
  |  - 7" 1024x600 TFT Carrier |                |                   |  - Plate Lamp White|
  |  - ESP32-S3-WROOM-1-N16R8  |                |                   +--------------------+
  |    (BLE 5.0 Phone + UI)    |                +---> Front Steer Harness (H3/H4/H5):
  |  - STM32G473RCT6 (CAN +    |                      +----------------------------------+
  |    Hardware Tell-Tales)    |                      | 4. mushak-switch-left            |
  |  - TPS61165 Backlight Boost|                      |    (Dip, Horn, Turn L/R, Pass)   |
  |  - VEML7700 ALS + USB-C    |                      +----------------------------------+
  +----------------------------+                      | 5. mushak-switch-right           |
                                                      |    (Kill/Run, Start/Ready, Park) |
                                                      +----------------------------------+
                                                      | 6. mushak-headlight              |
                                                      |    (Low/High Beam, DRL, Fr Turn) |
                                                      +----------------------------------+
```

### 1.3 Hardware Shutdown & Interlock Chain (`SHUTDOWN_LOOP`)

Following Formula Student EV safety principles adapted to a road scooter (`DESIGN.md` section 11), the 12 V supply to the `main_contactor` (`K_MAIN`) and `precharge_relay` (`K_PRE`) high-side coil drivers passes through a physical series interlock loop before reaching the BMS low-side coil switches:

```
+12V_IGN (Mechanical Key ON)
   |
   +--> [ Right Switch Cluster: Kill / Run Switch (NC in RUN) ]
   |
   +--> [ Charge Port Board: Plug-Not-Inserted Interlock (NC when unplugged; bypassed only in CHARGE mode for OBC) ]
   |
   +--> [ Pack 2-Pole HV Connector Built-In HVIL Pins (Amphenol HVSL800022A16I -> mushak-bms J7) ]
   |
   +--> [ IMD OK Solid-State Contact (Bender IR155-3204 on mushak-bms J6) ]
   |
   +--> [ VCU Hardware Watchdog & Latching Fault Gate ]
   |
   +--> [ BMS Hardware Protection Gate: BQ76952 ~ALERT/CFETOFF/DFETOFF + Hardware OT Comparator ]
   |
   +--> Contactor & Precharge Coil High-Side Supply (`+12V_COIL_SAFE`)
```

Any open switch or hardware fault immediately removes `+12V_COIL_SAFE`, dropping `K_MAIN` and `K_PRE` within **< 20 ms** independent of MCU firmware execution, and releasing the normally-closed active discharge relay `K_DIS`.

---

## 2. Board Inventory, Mounting Locations (Rev-6 Frame) & Rev-7 Movement Flags

All coordinates are in the vehicle reference frame (`src/rea_hardware/vehicle/structure/frame_p1_rev6.yaml` and `src/rea_hardware/vehicle/render/vehicle_geom.py`): origin on the ground under the rear axle (`[0, 0, 0]`), `+x` forward, `+y` left, `+z` up, units in millimetres.

| # | Example Dir | Board Name | Rigid Body | Rev-6 Centre `[x, y, z]` mm | PCB Outline & Layers | Enclosure / IP & Vibration | Rev-7 Frame Migration Risk & Mitigation |
|---|---|---|---|---|---|---|---|
| 1 | `examples/mushak-bms` | Battery Management System (`mushak-bms`) | `chassis` (inside pack) | `[461.5, 0.0, 238.5]` (`x: 455.5..467.5`, `y: -80..+80`, `z: 204.35..272.65`) | `160 x 65 mm`, 4-layer 1.6 mm FR-4, 2 oz outer / 1 oz inner | Inside IP67 TIG-welded 5052 pack (`slab.py`); ISO 16750-3 sprung chassis profile (`3.5 g rms`), `-20..+85 C` | **RESOLVED IN REV 7:** Rev 7 removed the raised `z = 362 mm` HV box and placed all switchgear inside the rear floor bay (`x = 411..467 mm`, under the `z = 280 mm` lid); `mushak-bms` mounts vertically on the rear face of the FR-4 cell barrier at `x = 455.5..467.5 mm`. |
| 2 | `examples/mushak-vcu` | Vehicle Control Unit (`mushak-vcu`) | `chassis` (under seat front) | `[420.0, 0.0, 560.0]` (ahead of controller box `[300, 0, 615]`, behind hoop `[600, +-150, 640]`) | `120 x 90 mm`, 4-layer 1.6 mm FR-4, 1 oz | Sealed IP67 die-cast / CNC aluminium housing with Gore breather; ISO 16750-3 chassis (`3.5 g rms`), `-20..+85 C` | **HIGH (Seat / Tail / Boot):** Rev 7 adjusts the rear shock top mount (`rt` `x=100` -> `x~-50..+77`) and 31 L boot clearance (`boot_space.png`). Mount VCU on the forward hoop cross (`hp_L`/`hp_R` at `x=600, z=640`) with a 150 mm harness service loop. |
| 3 | `examples/mushak-dash` | 7-Inch Dashboard Carrier (`mushak-dash`) | `steer` (handlebar cowl) | `[877.2, 0.0, 1155.5]` (tilted with 26 deg rake above bar centre `[859.3, 0, 1086.8]`) | `165 x 100 mm`, 4-layer 1.6 mm FR-4, 1 oz | IP65 front-bonded 7" TFT housing (`200 x 130 x 60 mm`), rear Gore vent; ISO 16750-3 handlebar (`5.0 g rms`), `-20..+85 C` | **MEDIUM (Steering Head):** Rev 7 may shift `ht_bot`/`ht_top` (`z=696.6..840.4`) to match `wa03` and measured fork stem length. Relative position on the handlebar stays fixed; allow `+40 mm` slack in the head-tube flex loop. |
| 4 | `examples/mushak-switch-left` | Left Handlebar Switch Cluster (`mushak-switch-left`) | `steer` (left bar) | `[859.3, +213.0, 1086.8]` (inside `60 x 44 x 45 mm` ABS clamshell on 22.2 mm bar) | `52 x 36 mm` (with `R12 mm` bar-clearance notch), 2-layer 1.6 mm FR-4 | IP54 two-piece clamshell (`catalogue.yaml` `switch_left`) + urethane conformal coating + IP67 sealed tact switches; `5.0 g rms` | **LOW:** Clamps directly to the 22.2 mm handlebar tube (`y = +213 mm`). Only the main steer-to-chassis harness length is affected by rev-7 headstock height changes. |
| 5 | `examples/mushak-switch-right` | Right Handlebar Switch Cluster (`mushak-switch-right`) | `steer` (right bar) | `[859.3, -213.0, 1086.8]` (inside `60 x 44 x 45 mm` ABS clamshell on 22.2 mm bar) | `52 x 36 mm` (with `R12 mm` bar-clearance notch), 2-layer 1.6 mm FR-4 | IP54 two-piece clamshell (`catalogue.yaml` `switch_right`) + conformal coating + IP67 sealed tact switches; `5.0 g rms` | **LOW:** Clamps directly to the 22.2 mm handlebar tube (`y = -213 mm`). Same steer harness slack allowance as `mushak-switch-left`. |
| 6 | `examples/mushak-headlight` | Headlamp, DRL & Front Indicator Board (`mushak-headlight`) | `steer` (front handlebar cowl) | `[958.1, 0.0, 1060.0]` (inside `120 x 220 x 130 mm` housing, lens `[983, 0, 1084]`) | `160 x 70 mm`, 2-layer 1.6 mm FR-4 with heavy thermal via arrays (2 oz Cu) | IP65 sealed polycarbonate lens + rear heatsink housing (`headlight.png`, `finished_3q.png`); `5.0 g rms`, `-20..+85 C` | **MEDIUM (Steering Head / Apron):** Moves with `steer` assembly if headstock height changes in rev 7; mounting bosses use 4 x M4 slots with `+-10 mm` pitch tolerance. |
| 7 | `examples/mushak-taillight` | Tail, Brake, Rear Indicator & Plate Lamp (`mushak-taillight`) | `chassis` (tail cowl) | `[-270.0, 0.0, 700.0]` (mounted off rev-6 `tail_loop` `tc = [-150, +-50, 703]`) | `140 x 45 mm`, 2-layer 1.6 mm FR-4, 1 oz | IP65 ultrasonic-welded red/clear PMMA tail lens (`160 x 60 x 50 mm`, `taillight.png`); `4.5 g rms` (rear overhang), `-20..+85 C` | **HIGH (Tail Subframe):** Rev 7 is tuning `te` (`x=-110`) and `tc` (`x=-150`) for reference tail overhang and shock mount box position. Rear harness `H6` includes a 150 mm service loop behind `rt` (`x=100`). |
| 8 | `examples/mushak-charge-port` | Charge Port & Inlet Interlock Board (`mushak-charge-port`) | `chassis` (inner leg shield) | `[950.0, 0.0, 600.0]` (near down-tube node `dtm = [1046.4, 0, 518.3]`, below key `[980, 0, 800]`) | `65 x 50 mm`, 2-layer 1.6 mm FR-4, 1 oz | IP67 mated / IP55 flap-closed rear potting pocket behind charge inlet; `3.5 g rms`, `-20..+85 C` | **MEDIUM (Down Tube / Leg Shield):** Down-tube bend `dtk`/`dtm` may shift `+-40 mm` in x/z in rev 7 as headstock and floor-loop radii are finalised; connects via a 300 mm branch to the main spine harness. |

---

## 3. Per-Board Requirements, Connectors & Vehicle Harness Map

### 3.1 Harness Architecture & Connector Standard

- **Inside dry / semi-enclosed PCB housings (switch clamshells, dash bezel, lamp housings, BMS internal cell taps):**
  - **Power & multi-wire board connectors:** **Molex Micro-Fit 3.0** (`43045` series SMD/TH right-angle headers, 3.0 mm pitch, 5 A/pin, positive latch, polarized) — live in stock at JLCPCB (`43045-10A` `C22383215`, `43045-12A` `C22383216`, `43045-14A` `C22383217`, `43045-16A` `C22383218`).
  - **BMS cell-tap & thermistor headers:** **JST-XH 2.50 mm** (`B9B-XH-A(LF)(SN)` `C157966` for C0-C8, `B10B-XH-A(LF)(SN)` `C144400` for C8-C16, `B10B-XH-A(LF)(SN)` `C144400` for 8 pack NTCs) and **JST-PH 2.0 mm** SMD (`B2B-PH-SM4-TB` `C160352`, `B4B-PH-SM4-TB` `C160354`, `B6B-PH-SM4-TB` `C471518`).
- **External frame-routed bulkheads:** Bulkhead pigtails transition from the PCB Molex Micro-Fit 3.0 header through an O-ring gland or potting dam to **Deutsch DT** (IP67/IP68, as already modeled in `battery/slab.py` for `LV_connector`: 12-pin Deutsch DT `DT04-12P` at `[509, 62, 362] mm`).

### 3.2 Harness Runs (`H1` – `H10`)

| Run ID | From -> To | Waypoints (Rev-6 Frame Coordinates, mm) | Length (m) | Signals & Wire Gauges | PCB Connector (Board Side) |
|---|---|---|---|---|---|
| `H1_HV_TRAC` | Pack 2-Pole HV Receptacle (`[436, -39.5 / -16.5, 280]`) -> Fardriver ND72450 (`[300, -45, 590]`) | `[436, -39.5 / -16.5, 356]` -> `[376, -39.5 / -16.5, 416]` (`R = 60 mm` bend) -> `[300, -45, 590]` | `0.45 m` x 2 | `HV_LINK+`, `HV_LINK-` (`25 mm2` class-5 orange shielded HV cable) + internal HVIL bridge | Amphenol `HVSL800022A16I` (plug `HVSL800062A125` / `HVSL800082A125`) -> M8 ring lugs |
| `H2_PACK_LV` | `mushak-bms` (`[453.8, 0, 243.4]`) -> Pack `LV_connector` (`[432, 87, 280]`) -> `mushak-vcu` (`[420, -40, 560]`) | `[451, 40, 260]` -> `[432, 87, 298]` -> `[426, 20, 440]` -> `[420, -40, 560]` | `0.40 m` | `+12V_IGN` (`0.75 mm2`), `GND_LV` (`0.75 mm2`), `CAN_PT_H/L` (`2x 0.35 mm2` twisted), `SHUTDOWN_IN`, `SHUTDOWN_OUT`, `HVIL_IN`, `HVIL_OUT`, `IMD_OK`, `CHARGE_EN` | BMS `J4` (`43045-12A` `C22383216`) <-> VCU `J1` (`43045-16A` `C22383218`) |
| `H3_POWERTRAIN` | `mushak-vcu` (`[420, 0, 560]`) -> Fardriver Inverter, 450 W OBC & 150 W DC-DC (`[300..380, 0, 590..640]`) | `[420, -20, 560]` -> `[380, 0, 600]` -> `[300, 0, 615]` | `0.35 m` | `+12V_DCDC_IN` (`1.5 mm2`), `GND_LV` (`1.5 mm2`), `CAN_PT_H/L` (`0.35 mm2` TW), `INV_EN`, `THROTTLE_OUT_DAC` (`0.8-4.2 V` buffered, BSPD-cut), `OBC_EN`, `IMD_OK`, `IMD_PWM` | VCU `J1` (`43045-16A` `C22383218`) |
| `H4_SPINE_FWD` | `mushak-vcu` (`[420, 0, 560]`) -> Headstock Junction (`ht_dt` `[1084, 0, 728]`) -> `mushak-dash` (`[877, 0, 1155]`) | `[420, 0, 560]` -> `hl_L` `[640, 192, 262]` -> `fc_L` `[1000, 192, 262]` -> `dtm` `[1046, 0, 518]` -> `ht_top` `[1030, 0, 840]` -> `bc` `[859, 0, 1087]` | `1.55 m` | `+12V_IGN` (`0.75 mm2`), `+12V_BATT` (`0.5 mm2`), `GND_LV` (`1.0 mm2`), `CAN_BODY_H/L` (`0.35 mm2` TW), `APPS1`, `APPS2`, `5V_APPS`, `GND_APPS`, `BRAKE_F`, `BRAKE_R`, `KEY_SENSE`, `SHUTDOWN_SW` | VCU `J2` (`43045-14A` `C22383217`) -> Dash `J1` (`43045-10A` `C22383215`) |
| `H5_BAR_LEFT` | Handlebar Cowl Junction (`[859, 0, 1087]`) -> `mushak-switch-left` (`[859, +213, 1087]`) | Inside 22.2 mm bar cover `[859, 0..213, 1087]` | `0.32 m` | `GND_SW`, `SW_HIGH_BEAM`, `SW_PASS`, `SW_HORN`, `SW_TURN_L`, `SW_TURN_R`, `+5V_DIAG` (`7x 0.35 mm2`) | Switch-L `J1` (`B8B-PH-SM4-TB` `C495548` or `43045-10A` `C22383215`) |
| `H6_BAR_RIGHT` | Handlebar Cowl Junction (`[859, 0, 1087]`) -> `mushak-switch-right` (`[859, -213, 1087]`) + Hall Twist-Grip | Inside 22.2 mm bar cover `[859, 0..-213, 1087]` | `0.32 m` | `SHUTDOWN_IN`, `SHUTDOWN_OUT` (Kill/Run), `SW_START_READY`, `SW_PARK_REV`, `GND_SW`, `+5V_DIAG` (`6x 0.35 mm2`) | Switch-R `J1` (`B6B-PH-SM4-TB` `C471518` or `43045-10A` `C22383215`) |
| `H7_HEADLIGHT` | `mushak-vcu` (`[420, 0, 560]`) via Front Spine -> `mushak-headlight` (`[958, 0, 1060]`) | Along `H4_SPINE_FWD` to `[958, 0, 1060]` | `1.50 m` | `+12V_DRL`, `+12V_LOW_BEAM`, `+12V_HIGH_BEAM`, `+12V_TURN_FL`, `+12V_TURN_FR`, `GND_PWR` (`6x 0.75 mm2`) + `HEADLIGHT_FAULT` | VCU `J3` (`43045-12A` `C22383216`) -> Headlight `J1` (`43045-10A` `C22383215`) |
| `H8_TAILLIGHT` | `mushak-vcu` (`[420, 0, 560]`) -> `mushak-taillight` (`[-270, 0, 700]`) | `[420, 0, 560]` -> `rtop_L` `[181, 118, 677]` -> `rt_L` `[100, 111, 684]` -> `te_L` `[-110, 95, 703]` -> `[-270, 0, 700]` (+150 mm rev-7 loop) | `0.95 m` | `+12V_TAIL_PLATE`, `+12V_STOP`, `+12V_TURN_RL`, `+12V_TURN_RR`, `GND_PWR` (`5x 0.50 mm2`) | VCU `J3` (`43045-12A` `C22383216`) -> Taillight `J1` (`B6B-PH-SM4-TB` `C471518`) |
| `H9_CHARGE_PORT` | `mushak-vcu` (`[420, 0, 560]`) -> `mushak-charge-port` (`[950, 0, 600]`) | `[420, 0, 560]` -> `hl_R` `[640, -192, 262]` -> `fc_R` `[1000, -192, 262]` -> `[950, 0, 600]` | `1.10 m` | `+12V_AUX`, `GND_LV`, `CAN_BODY_H/L`, `CHG_PLUG_INTERLOCK_NC`, `FLAP_LOCK_SOL+`, `FLAP_LOCK_SOL-`, `OBC_PILOT` (`8x 0.50 mm2`) | VCU `J2` -> Charge Port `J1` (`43045-10A` `C22383215`) |
| `H10_CHASSIS_SENS` | `mushak-vcu` (`[420, 0, 560]`) -> Side-Stand Switch (`[600, 150, 215]`), Horn (`[1046, 0, 518]`), Seat Lock (`[40, 0, 680]`) | Branching from floor rail `hl_L` and seat rail `rs_L` | `0.65 m` | `SIDE_STAND_HALL` (3-wire), `HORN+`/`HORN-` (`1.0 mm2`), `SEAT_SOL+`/`SEAT_SOL-` (`0.75 mm2`) | VCU `J3` (`43045-12A` `C22383216`) |

---

## 4. Scrutineering & Simulation/Test Gates (Adapted from Formula Student EV)

Per `DESIGN.md` sections 6, 8, 11, and 12, every vehicle PCB must pass both the deterministic `rea-hw` hardware gates (`sch.erc`, `board.drc`, `board.routed`, `board.placement`, `sourcing.bom`, `mech.enclosure`, `brand.clean`) and the scooter-adapted Formula Student EV electrical scrutineering gates (`E1`–`E8`):

| Gate ID | Scrutineering / Physics Check | FS-Rules 2024/2026 Basis | Scooter Pass Mark (Mushak 57.6 V Nominal / 67.2 V Max) | Owning Board(s) | Verification Method |
|---|---|---|---|---|---|
| **E1** | **Galvanic Isolation & Insulation Monitoring (IMD)** | EV 4.3, EV 6.3 (`>= 500 Ohm/V`) | Isolation resistance between `PACK+`/`PACK-` and LV chassis `GND_LV` **>= 100 kOhm** warning, **<= 35 kOhm** (`520 Ohm/V` at 67.2 V) hard trip opening `K_MAIN` in `< 200 ms`. Reinforced **`5 kVrms`** (`5,000 Vrms` UL 1577) PCB isolation barrier (`>= 3.0 mm` creepage / clearance) across `ISO7741DWR` (`C571196`) and `ADUM6000ARIZ` (`C662492`) (or `6 kVdc / 4.2 kVrms` across `H0505S-1WR2` `C7598645` / `C5369568`). | `mushak-bms`, `mushak-vcu` | KiCad net-class clearance DRC (`>= 3.0 mm` HV-to-LV); SPICE/analytical injection of `30 kOhm` fault resistor on `PACK+` and `PACK-` to `GND_LV`. |
| **E2** | **Hardware Shutdown Loop & HVIL Continuity** | EV 6.1, EV 5.6 | Series hardware shutdown chain (Key -> Kill Switch -> Charge Unplugged Interlock -> Pack HVIL -> IMD OK -> VCU Watchdog -> BMS Hardware Fault Gate) directly supplies `+12V_COIL_SAFE`. Any open circuit drops `K_MAIN` and `K_PRE` in **<= 20 ms** with zero MCU involvement. | `mushak-bms`, `mushak-vcu`, `mushak-switch-right`, `mushak-charge-port` | Schematic connectivity check + transient coil turn-off simulation (`L_coil = 25 mH`, `R_coil = 26 Ohm` with `SMBJ24A` clamp -> current decay `< 5 ms`). |
| **E3** | **Precharge & Active Discharge Timing** | EV 5.7 | **Precharge:** `R_PRE = 47 Ohm 50 W` charges `C_dc = 2.0 mF` nominal (`1.5–2.2 mF` typical, `1.0–4.0 mF` range in `layout.precharge()`; $\tau = 94.0\text{ ms}$ nominal, $70.5\text{--}103.4\text{ ms}$ typical) to `>= 90 %` of `V_pack` in **`216 ms` nominal (`162–238 ms` for `1.5–2.2 mF`; valid window `150–500 ms`)** and to `>= 95 %` of `V_pack` in **`282 ms` nominal (`211–310 ms` for `1.5–2.2 mF`, `141–563 ms` for `1.0–4.0 mF`; valid window `140–600 ms`, `<= 500 ms / 600 ms` timeout; resistor energy $\frac{1}{2} C V^2 = 4.52\text{ J}$ at `2.0 mF` / `5.0 J` at `2.2 mF`, `96.1 W` peak)**. `K_MAIN` closes only if `V_link >= 0.90 V_pack` (`>= 0.95 V_pack` target) within **`150–500 ms`** (`140–600 ms` for `95 %`) and `dV/dt >= 20 V/s`. **Discharge:** `R_DIS = 220 Ohm 25 W` bleeds `C_dc` below `60 Vdc` in **`49.7 ms`** (`2.0 mF`, `99.4 ms` at `4.0 mF`) and below `5 Vdc` in **<= 1.3 s** ($\tau = 0.44\text{--}0.48\text{ s}$, `< 5.0 s` limit). | `mushak-bms` | Analytical & PySpice RC transient verification (`precharge_t90 = 2.303 * R_PRE * C_dc`, `precharge_t95 = 2.996 * R_PRE * C_dc`, `discharge_t5V = R_DIS * C_dc * ln(67.2/5.0)`). |
| **E4** | **Dual-Channel APPS (Throttle) Plausibility** | T 11.8 (APPS) | Two independent Hall throttle channels (`APPS1`: `0.5–4.5 V`, `APPS2`: `0.5–2.25 V` or inverted `4.5–0.5 V`). Out-of-range (`< 0.35 V` or `> 4.65 V` wire break / short) or `|APPS1_norm - APPS2_norm| > 10 %` for **> 100 ms** commands `0 Nm` torque and opens Fardriver `INV_EN`. | `mushak-vcu` | Window comparator / ADC transfer equations + fault injection test vector. |
| **E5** | **Hardware BSPD (Brake-Over-Throttle Plausibility)** | EV 4.7 / T 11.9 | Dual check (analog comparator `LM393DR` `C67470` on `mushak-vcu` + MCU timer): if mechanical brake switch (`BRAKE_F` or `BRAKE_R`) is asserted AND `APPS1 > 25 %` (or tractive power `> 300 W` / `I_pack > 5 A`) for **> 300 ms**, hardware latch pulls `INV_EN` low and cuts the buffered `0.8–4.2 V` `THROTTLE_DAC_OUT` to `0.0 V` until `APPS1 < 5 %`. | `mushak-vcu` | RC delay + Schmitt latch calculation (`t_trip = 250 ms +- 10 %`) + ERC/netlist verification. |
| **E6** | **Charge Interlock & Cold-Charge Inhibit** | EV 5.8 / AIS-156 | Inserting the charge plug opens `CHG_PLUG_INTERLOCK_NC` on `mushak-charge-port`, inhibiting VCU `READY` state and traction enable in hardware. BMS blocks charging (`OBC_EN = 0`) if any cell `< 0 C` or `> 50 C`, or any cell `> 4.22 V`. | `mushak-charge-port`, `mushak-bms`, `mushak-vcu` | Interlock truth-table check + `pack.py` cold-charge derate alignment. |
| **E7** | **Thermal Endurance (D5 at 45 C Ambient)** | `DESIGN.md` D5, AIS-156 | At `45 C` ambient, cell surface `<= 55 C` during D5 endurance (`<= 60 C` hardware trip); BMS passive balancing (`125 mA`/ch) throttles if PCB NTC `> 75 C`; LED drivers (`AL8860`/`AL8861`) derate above `80 C` MCPCB temp; all PCB hot spots `<= 85 C`. | `mushak-bms`, `mushak-headlight`, `mushak-taillight` | Copper pour / thermal via dissipation calculation & `battery/thermal.py` alignment. |
| **E8** | **CAN Bus Integrity & Watchdog Timeout** | EV 5.4 / ISO 11898-2 | `CAN_PT` and `CAN_BODY` run at `500 kbps` with `120 Ohm` split termination (`2 x 60.4 Ohm` + `4.7 nF` to GND) at the physical bus ends (`mushak-bms` and `Fardriver`/`mushak-vcu`; `mushak-vcu` and `mushak-dash`), `PESD2CAN` ESD protection, CRC-8 + 4-bit rolling counter on `0x100`/`0x101`/`0x110`. Missing `BMS_Status` or `VCU_Command` for **> 100 ms** triggers safe torque zero / contactor drop within **200 ms**. | `mushak-bms`, `mushak-vcu`, `mushak-dash`, `mushak-charge-port` | Differential impedance (`120 Ohm`) + bus termination & timeout state-machine check. |

---

## 5. First Board Selection & Detailed Specification: `mushak-bms`

### 5.1 Why `mushak-bms` is Built First

1. **Fixed Mechanical Envelope Already in CAD:** `src/rea_hardware/vehicle/battery/slab.py` (`Box("bms_board", ...)`) already reserves an exact `160 x 67.6 x 12 mm` volume on the FR-4 barrier between the 224-cell stack and the rear HV switchgear box (`x = 443.9..455.9 mm`, `y = -80..+80 mm`, `z = 224.35..292.0 mm`), and `resistance.py` / `thermal.py` depend on its shunt, fuse, and thermistor topology.
2. **Defines the HV/LV Safety Boundary & CAN Contract:** Every other powertrain and body board depends on the BMS LV connector pinout (`LV_connector` Deutsch DT 12-pin in `slab.py`), the `SHUTDOWN_LOOP` electrical levels, and the `CAN_PT` message definitions.
3. **Zero Ambiguity on Cell Count:** The 16S14P Molicel P45B configuration (`57.6 V` nominal, `67.2 V` max) is an approved decision in `DESIGN.md` section 12 (`approved 10 Nov`), and a single 16-series industrial/automotive AFE covers the entire stack without multi-chip daisy-chain complexity.

---

### 5.2 AFE Choice & Live JLCPCB/LCSC Stock Survey

| Candidate AFE | Series Cells | Package | LCSC Code | Live Stock | Unit Price | Assessment |
|---|---|---|---|---|---|---|
| **TI `BQ76952PFBR` (Selected)** | **3S to 16S (Single IC)** | `TQFP-48 (7x7 mm)` | **`C2862742`** | **12,960** | **$2.93** | **Best fit.** Matches `components.py` (`K.BMS`), handles all 16 series groups in one chip, integrated 16-bit delta-sigma voltage ADC + 24-bit coulomb counter ADC, autonomous hardware SCD/OCD1/OCD2/COV/CUV/OT/UT state machine, SPI/I2C with CRC, internal + external cell balancing support, 85 V abs max pins. |
| TI `BQ7694203PFBR` (2x Stacked) | 3S to 10S per IC | `TQFP-48 (7x7 mm)` | `C3681813` | 6 | $5.84 | Low stock (6 pcs); requires high-side I2C level-shifting isolator between upper (6S) and lower (10S) AFEs—unnecessary when `BQ76952PFBR` natively covers 16S with 12,960 pcs in stock. |
| TI `BQ7693001DBT` + `BQ76920` | 6S to 10S + 5S | `TSSOP-30` | `C2861237` | 8 | $9.49 | Legacy family, low stock (8 pcs), higher cost, lower ADC resolution. |

**Decision:** Use one **TI `BQ76952PFBR` (`C2862742`, 12,960 in stock)** for all 16 series groups (`G1`–`G16`).

---

### 5.3 Complete BOM of Key Components (`mushak-bms`, All Verified In-Stock at LCSC)

| RefDes | Function | MPN | Manufacturer | Package | LCSC Code | Live Stock |
|---|---|---|---|---|---|---|
| `U1` | 16S Battery Monitor & Hardware Protector AFE | `BQ76952PFBR` | Texas Instruments | `TQFP-48 (7x7)` | `C2862742` | 12,960 |
| `U2` | BMS Host MCU (170 MHz Cortex-M4F, 3x FDCAN, 12-bit ADC) | `STM32G473RCT6` | STMicroelectronics | `LQFP-64 (10x10)` | `C529361` | 3,205 |
| `U3` | Reinforced 5 kVrms Quad Digital Isolator (I2C/SPI + ALERT) | `ISO7741DWR` | Texas Instruments | `SOIC-16-300mil` | `C571196` | 12,374 |
| `U4` | Reinforced 5 kVrms Isolated 5 V -> 5 V DC-DC (`SOIC-16W` 400 mW; or `6 kVdc / 4.2 kVrms` 1 W `SIP-4` option) | `ADUM6000ARIZ` (or `H0505S-1WR2`) | Analog Devices / EVISUN (YLPTEC) | `SOIC-16-300mil` (`SIP-4`) | `C662492` (`C7598645` / `C5369568`) | 30 (647 / 600) |
| `U5` | Automotive Fault-Protected CAN FD Transceiver (`CAN_PT`) | `SIT1042AQT` (or `SN65HVD230DR`) | SIT / TI | `SOP-8` / `SOIC-8` | `C5382541` (`C12084`) | 4,664 (195,100) |
| `U6` | Redundant High-Side/Low-Side Shunt & Bus Amplifier | `INA240A1PWR` | Texas Instruments | `TSSOP-8` | `C93965` | 9,715 |
| `U7` | 8-Channel Analog Multiplexer for Pack NTCs (`T1`–`T8`) | `CD4051BM96` | Texas Instruments | `SOIC-16-150mil` | `C21379` | 14,727 |
| `U8` | LV Buck Converter (`+12V_IGN` -> `+5V_LV`, 3 A) | `TPS54302DDCR` | Texas Instruments | `TSOT-23-6` | `C311983` | 69,593 |
| `U9` | LV 3.3 V LDO (`+5V_LV` -> `+3V3_MCU`, 500 mA) | `AMS1117-3.3` | AMS | `SOT-223` | `C6186` | 1,499,508 |
| `U10` | Dual Comparator for Hardware OT / Precharge / IMD Interlock | `LM393DR` | Texas Instruments | `SOIC-8` | `C67470` | 97,647 |
| `U11`, `U12` | Single Schmitt-Trigger AND Gate (Hardware Shutdown Interlock) | `SN74LVC1G08DBVR` | Texas Instruments | `SOT-23-5` | `C7666` | 82,895 |
| `U13`, `U14` | Optical Solid-State Relay (`HV_LINK+` & `PACK+` Sleep-Disconnect Sense Dividers to `PACK-`) | `KAQY212A` (or `TLP241A`) | Cosmo / Toshiba | `SMD-4P` | `C194713` (`C2152214`) | 10,708 (3,846) |
| `Q1`–`Q16` | External Passive Cell-Balancing N-MOSFETs (16 channels) | `AO3400A` | Alpha & Omega | `SOT-23` | `C20917` | 930,104 |
| `Q17`–`Q20` | Contactor (`K_MAIN`), Precharge (`K_PRE`), Discharge (`K_DIS`) & TSAL Drivers | `DMN6040SSD-13` | Diodes Inc. | `SO-8` | `C154876` | 4,449 |
| `D1` | Pack HV Transient Suppressor (`PACK+` to `PACK-` after fuse) | `SMBJ70A` | Littelfuse / Diodes | `DO-214AA (SMB)` | `C152089` | 6,462 |
| `D2`, `D3` | 12 V Rail & Contactor Coil Clamp TVS | `SMBJ24A` | Littelfuse / Diodes | `DO-214AA (SMB)` | `C87268` | 16,635 |
| `D4` | CAN Bus ESD Protection (`CAN_PT_H` / `CAN_PT_L`) | `PESD2CAN` | Nexperia | `SOT-23` | `C284078` | 74,885 |
| `D5`–`D8` | Contactor Freewheeling & Reverse-Polarity Diodes | `SS34` | MDD | `SMA (DO-214AC)` | `C8678` | 2,818,560 |
| `RT1`, `RT2` | On-Board Balance Bank & AFE Zone NTCs (`10 kOhm 1% B=3435`) | `NCP18XH103F03RB` | Murata | `0603` | `C13564` | 298,952 |
| `J1` | Lower Cell Sense Tap Header (`C0`..`C8`, 9 pins) | `B9B-XH-A(LF)(SN)` | JST | `TH 2.50 mm` | `C157966` | 7,829 |
| `J2` | Upper Cell Sense Tap Header (`C8`..`C16`, 10 pins, `C8` bridged) | `B10B-XH-A(LF)(SN)` | JST | `TH 2.50 mm` | `C144400` | 8,390 |
| `J3` | Pack NTC Thermistor Array Header (`T1`..`T8` + `GND`, 10 pins) | `B10B-XH-A(LF)(SN)` | JST | `TH 2.50 mm` | `C144400` | 8,390 |
| `J4` | LV Vehicle & Contactor Control Header (to Deutsch DT 12-pin) | `43045-12A` | Molex | `TH/SMD 3.0 mm` | `C22383216` | 1,009 |
| `J5` | HV Sense & Shunt Kelvin Header (`PACK+`, `HV_LINK+`, `SRP`, `SRN`, `PACK-`) | `43045-10A` (polarized with gap pins for creepage) | Molex | `TH/SMD 3.0 mm` | `C22383215` | 1,112 |
| `J6` | IMD & TSAL Header (`IMD_PWR`, `IMD_GND`, `IMD_OK`, `IMD_PWM`, `TSAL_R`, `TSAL_G`) | `B6B-PH-SM4-TB(LF)(SN)` | JST | `SMD 2.0 mm` | `C471518` | 7,039 |
| `J7` | Internal Pack HV Connector HVIL Loop Header (`HVIL_CONN_OUT`, `HVIL_CONN_IN` to `HVSL800022A16I`) | `B2B-PH-SM4-TB(LF)(SN)` | JST | `SMD 2.0 mm` | `C160352` | 71,671 |

---

### 5.4 Cell-Tap Input Filtering & External Passive Balancing Design

1. **16S Sense Tap Routing (`C0` to `C16`):**
   - `C0` connects to the cell-side Kelvin terminal of `G1-` (`PACK-`), and `C1`..`C16` connect to the nickel-plated copper busbar plates `G1+`..`G16+` (`slab.py`).
   - Split across two differently-keyed headers (`J1` 9-pin for `C0`–`C8`, `J2` 10-pin for `C8`–`C16`) so a 9-pin plug cannot be accidentally plugged into the upper-voltage 10-pin header during assembly.
   - Each tap passes through a dedicated `100 Ohm 0603` input filter resistor (`R_IN0`..`R_IN16`) and a `220 nF 50 V X7R 0603` differential capacitor (`C_IN1`..`C_IN16`) to the adjacent lower tap, forming a `7.2 kHz` anti-aliasing filter ahead of `VC0`..`VC16` on `BQ76952PFBR`.

2. **External Passive Balancing (`125 mA` per Channel):**
   - To keep `BQ76952PFBR` die heating negligible during 45 °C charging, each cell channel drives an external `AO3400A` SOT-23 N-MOSFET (`Q1`–`Q16`, $V_{\text{DS}} = 30\text{ V}$, $R_{\text{DS(on)}} < 26\text{ m}\Omega$) whose gate is pulled between `VC(n)` and `VC(n-1)` when `BQ76952` activates its internal balancing pull-down through `100 Ohm` gate/sense resistors, protected by a `5.6 V` gate Zener + `10 kOhm` gate-source bleed resistor.
   - Each MOSFET switches a `33 Ohm 2512 1 W` bleed resistor across cell `n`:
     $$I_{\text{bal}} = \frac{4.15\text{ V}}{33\text{ }\Omega} = 125.8\text{ mA}, \quad P_{\text{bal,ch}} = \frac{(4.15\text{ V})^2}{33\text{ }\Omega} = 0.522\text{ W}$$
   - At `450 W` charging (`I_chg <= 8.0 A`, CV tail `1.6 A`), `125.8 mA` removes `0.126 Ah/h` per group (`~0.2 % SoC/h` on the `63 Ah` 14P group), easily correcting cell self-discharge spread during the CV top-balance window (`V_cell >= 4.00 V` and `dV > 10 mV`).
   - **Thermal Derating:** At most 8 non-adjacent channels (odd or even groups) balance simultaneously (`P_total <= 4.18 W` spread across a `140 x 25 mm` 2 oz copper zone with thermal vias). On-board thermistor `RT1` (`NCP18XH103F03RB` `C13564`) sits at the centre of the balance bank; duty cycle scales down linearly from `70 C` to `0 %` at `80 C`.

---

### 5.5 Current Sense, Contactor / Precharge Control & Insulation Hook

1. **Dual-Path Current Sensing (`R_SHUNT = 0.25 mOhm`):**
   - Primary coulomb counter and hardware short-circuit/overcurrent protection: `R_SHUNT` (`0.25 mOhm` 4-terminal shunt in the HV box) feeds `SRP`/`SRN` on `BQ76952PFBR` through a differential RC filter (`2 x 100 Ohm` + `100 nF` differential + `2 x 10 nF` common-mode).
   - At `100 A` max controller bus current, $V_{\text{shunt}} = 25.0\text{ mV}$ ($P_{\text{shunt}} = 2.5\text{ W}$); at `600 A` bolted short-circuit threshold, $V_{\text{shunt}} = 150\text{ mV}$ (matching `BQ76952` hardware SCD threshold `150 mV`, tripping in `< 100 us`).
   - Secondary check: `INA240A1PWR` (`C93965`, `G = 20 V/V`, `V_out = 0.50 V` at `100 A` relative to `V_ref = 1.65 V`) provides a fast analog current signal for the MCU (`STM32G473` 12-bit ADC) to cross-check the `BQ76952` coulomb counter and detect shunt sense faults.

2. **Precharge, Main Contactor & Active Discharge Sequencing:**
   - **Pre-Check (`STATE_IDLE` -> `STATE_PRECHARGE`):** Verify `SHUTDOWN_LOOP` healthy (`+12V_COIL_SAFE` present), `IMD_OK == HIGH`, `CHG_PLUG_INTERLOCK` valid, all 16 cell voltages within `[2.80 V, 4.20 V]`, all 8 pack NTCs within `[-20 C, +55 C]` (`[0 C, +45 C]` for charge), and `V_link < 5.0 V` (proves `K_MAIN` is not welded closed prior to start!).
   - **Step 1 (Open Discharge, Close Precharge):** Energize `K_DIS` coil (opens the NC `220 Ohm` bleed path) and energize `K_PRE` coil (closes the `47 Ohm 50 W` precharge path).
   - **Step 2 (Monitor Precharge Ramp):** Measure both `V_pack` (`BQ76952` `PACK`/`TOP` pin + HV divider) and `V_link` (vehicle side of `K_MAIN`, read via HV divider `4 x 249 kOhm 1206` + `KAQY212A` optical disconnect switch `U13` referenced to `PACK-` so zero parasitic current flows when sleeping). With `R_PRE = 47 Ohm` and Fardriver bus capacitance $C_{\text{dc}} = 2.0\text{ mF}$ nominal ($1.5\text{--}2.2\text{ mF}$ typical, $1.0\text{--}4.0\text{ mF}$ full range in `layout.precharge()`), $\tau = R_{\text{PRE}} C_{\text{dc}} = 94.0\text{ ms}$ nominal ($70.5\text{--}103.4\text{ ms}$ typical), giving $t_{90\%} = 2.303\,\tau = 216\text{ ms}$ nominal ($162\text{--}238\text{ ms}$ for $1.5\text{--}2.2\text{ mF}$) and $t_{95\%} = 2.996\,\tau = 282\text{ ms}$ nominal ($211\text{--}310\text{ ms}$ for $1.5\text{--}2.2\text{ mF}$; $141\text{--}563\text{ ms}$ for $1.0\text{--}4.0\text{ mF}$). Require:
     - Initial slope `dV_link/dt >= 20 V/s` within the first `50 ms` (detects shorted DC link or open `R_PRE`);
     - `V_link >= 0.90 * V_pack` reached within **`150–500 ms`** (`150 ms <= t_pre <= 500 ms`; and `V_link >= 0.95 * V_pack` / `|V_pack - V_link| <= 3.4 V` within **`140–600 ms`** across the full `1.0–4.0 mF` range).
   - **Step 3 (Close Main Contactor, Open Precharge):** Energize `K_MAIN` (`LEV100A4ANG`), wait `30 ms` overlap for mechanical contact bounce to settle, verify coil current via low-side sense resistor, then de-energize `K_PRE`. Broadcast `BMS_State = HV_ACTIVE` on `CAN_PT`.
   - **Step 4 (Shutdown / Fault -> Active Discharge):** De-energize `K_MAIN` and `K_PRE` immediately; de-energize `K_DIS` coil so the NC contacts connect `R_DIS = 220 Ohm 25 W` across `HV_LINK+`/`HV_LINK-`, discharging the inverter bus below `60 Vdc` in `< 50 ms` and below `5 Vdc` in `< 1.5 s`. If `V_link` stays `> 0.50 * V_pack` for `> 100 ms` after `K_MAIN` coil current drops to `0 A`, latch a **Contactor Weld Fault** in non-volatile flash and assert the red TSAL fault flash.

3. **Insulation Monitoring Interface (`J6`, External Bender `IR155-3204` Only) **[decided 11 Nov]**:**
   - Insulation monitoring uses the external **Bender `ISOMETER IR155-3204`** (`K.IMD` in `battery/components.py`) exclusively; no on-board `2 x 1.0 MOhm` HV-to-LV measuring bridge or HV-to-LV optical relays are populated across the BMS isolation barrier.
   - `J6` (`B6B-PH-SM4-TB(LF)(SN)`, LCSC `C471518`) provides switched `+12V_IGN` and `GND_LV` to the Bender `IR155-3204`, receives `IMD_OK` (open-collector hardware status into `U10`/`U11` hardware `SHUTDOWN_LOOP` AND gate + `STM32G473` GPIO), and receives `IMD_PWM` (`10–50 Hz` Bender `IR155-3204` insulation resistance telemetry into `STM32G473` `TIM2_CH1` input capture to report `R_iso_kOhm` on `CAN_PT` `0x108`).

---

### 5.6 Thermal Sense Count & Placement (8 Pack NTCs + 2 On-Board NTCs)

Per `src/rea_hardware/vehicle/battery/run.py` (`NON_CAD_ITEMS`: *"sense harness (17 leads), 8 NTC thermistors"*), `mushak-bms` monitors **10 thermistors total**:
- **8 External Pack NTCs (`T1`–`T8` on `J3`, `10 kOhm 1% B=3950/3435` epoxy-bead NTCs):**
  - `T1` (`G1`/`G2`, Front-Left cell row 1, near `PACK-` return strip start)
  - `T2` (`G4`/`G5`, Front-Centre cell row 5, core of front thermal zone)
  - `T3` (`G7`/`G8`, Mid-Left cell row 9, core of middle thermal zone)
  - `T4` (`G9`/`G10`, Mid-Right cell row 11, core of middle thermal zone — peak cell hotspot region in `battery/thermal.py`)
  - `T5` (`G12`/`G13`, Rear-Left cell row 15)
  - `T6` (`G15`/`G16`, Rear-Right cell row 19, near `PACK+` lead and FR-4 barrier)
  - `T7` (`K_MAIN` / `F1` busbar joint inside the raised HV switchgear box)
  - `T8` (`R_SHUNT` / `HV_TS-` terminal lug inside the raised HV switchgear box)
  - **Dual-Path Safety Readout:** `T2`, `T4`, and `T6` (front, middle hotspot, and rear cell zones) connect directly to `TS1`, `TS2`, and `TS3` on `BQ76952PFBR` so hardware OT/UT protection trips autonomously even if the MCU is halted; all 8 channels (`T1`–`T8`) are also scanned every `50 ms` by the `CD4051BM96` (`C21379`) 8:1 mux into the isolated ADC / MCU.
- **2 On-Board SMD NTCs (`RT1`, `RT2`, `NCP18XH103F03RB` `C13564`):**
  - `RT1`: Center of the 16-channel passive balancing resistor array (`R_BAL1`–`R_BAL16`).
  - `RT2`: Adjacent to `BQ76952PFBR` (`U1`) and contactor driver MOSFETs (`Q17`–`Q20`).

---

### 5.7 CAN Protocol (`CAN_PT` & `CAN_BODY`, 500 kbps, 11-Bit IDs)

All safety-critical frames (`0x100`, `0x101`, `0x110`, `0x200`) carry a **4-bit rolling alive counter** (`Byte 6 [3:0]`) and a **SAE J1850 CRC-8** (`Byte 7`, polynomial `0x1D`) over Bytes 0–6.

| CAN ID | Bus | Sender -> Receiver | Period | Frame Name | Payload Layout (Little-Endian) |
|---|---|---|---|---|---|
| `0x100` | `CAN_PT` | `BMS -> VCU, Dash` | `10 ms` | `BMS_Status` | `B0`: `State` (`0=Init, 1=Idle, 2=Precharge, 3=HV_Active, 4=Charge, 5=Fault_Latched`); `B1`: `Flags` (`b0=K_MAIN_Closed, b1=K_PRE_Closed, b2=K_DIS_Open, b3=Balancing_Active, b4=HVIL_OK, b5=IMD_OK, b6=Chg_Plug, b7=Weld_Fault`); `B2-3`: `V_pack` (`u16, 0.01 V/lsb`); `B4-5`: `I_pack` (`s16, 0.05 A/lsb`, discharge > 0); `B6`: `SoC` (`u4/u8: [7:4]=AliveCnt, B6_full or split`); `B7`: `CRC8` |
| `0x101` | `CAN_PT` | `BMS -> VCU, Inv, OBC` | `20 ms` | `BMS_Current_Limits` | `B0-1`: `I_dis_max_A` (`u16, 0.1 A/lsb`, from `pack.py` `current_limits()`); `B2-3`: `I_chg_max_A` (`u16, 0.1 A/lsb`); `B4`: `SoC_pct` (`u8, 0.5 %/lsb`); `B5`: `SoH_pct` (`u8, 0.5 %/lsb`); `B6`: `[3:0]=AliveCnt, [7:4]=DerateReason`; `B7`: `CRC8` |
| `0x102` | `CAN_PT` | `BMS -> VCU, Dash` | `50 ms` | `BMS_Cell_Summary` | `B0-1`: `V_cell_min_mV` (`u16, 1 mV/lsb`); `B2-3`: `V_cell_max_mV` (`u16, 1 mV/lsb`); `B4`: `Min_Cell_Idx` (`1..16`); `B5`: `Max_Cell_Idx` (`1..16`); `B6-7`: `V_link_V` (`u16, 0.01 V/lsb`) |
| `0x103`–`0x106` | `CAN_PT` | `BMS -> VCU, Dash` | `200 ms` | `BMS_Cell_V_1..4` | 4 frames x 4 cells per frame: `B0-1`: `V_cell_(4k+1)` (`u16, 1 mV/lsb`) .. `B6-7`: `V_cell_(4k+4)` (`u16, 1 mV/lsb`) for `G1`..`G16` |
| `0x107` | `CAN_PT` | `BMS -> VCU, Dash` | `200 ms` | `BMS_Temperatures` | `B0..B7`: `T1..T8` (`s8, 1 degC/lsb`, `-40..+125 C`) |
| `0x108` | `CAN_PT` | `BMS -> VCU, Dash` | `100 ms` | `BMS_Faults_Balancing` | `B0-1`: `Fault_Bitmask` (`b0=SCD, b1=OCD1, b2=OCD2, b3=COV, b4=CUV, b5=OTD, b6=OTC, b7=UTD, b8=UTC, b9=OpenWire, b10=PrechgFault, b11=WeldFault, b12=HVIL, b13=IMD, b14=CANTimeout, b15=AFEFault`); `B2-3`: `Balance_Bitmask_G1_G16` (`u16`); `B4-5`: `R_iso_kOhm` (`u16, 1 kOhm/lsb`); `B6`: `T_pcb_max_C` (`s8`); `B7`: `CRC8` |
| `0x110` | `CAN_PT` | `VCU -> BMS` | `10 ms` | `VCU_BMS_Command` | `B0`: `Req_State` (`0=Open_HV, 1=Close_HV_Drive, 2=Close_HV_Charge, 3=Clear_Faults`); `B1`: `Vehicle_Flags` (`b0=Key_On, b1=Kill_Run, b2=SideStand_Up, b3=Brake_Pressed, b4=Chg_Plug, b5=BSPD_Trip`); `B2-3`: `Vehicle_Speed_kmh` (`u16, 0.01 km/h/lsb`); `B6`: `AliveCnt`; `B7`: `CRC8` |
| `0x200` | `CAN_BODY` | `VCU -> Dash, ChgPort` | `20 ms` | `VCU_Dash_Telemetry` | `B0`: `Drive_Mode` (`0=Park, 1=Eco, 2=Ride, 3=Sport, 4=ParkAssist_Fwd, 5=ParkAssist_Rev, 6=Charge, 7=Fault`); `B1`: `TellTales` (`b0=TurnL, b1=TurnR, b2=HighBeam, b3=DRL, b4=StopLamp, b5=SideStand, b6=MIL_Fault, b7=TSAL_HV`); `B2-3`: `Speed_kmh` (`0.01 km/h`); `B4-5`: `Power_W` (`s16, 1 W/lsb`); `B6`: `SoC_pct`; `B7`: `CRC8` |
| `0x201` | `CAN_BODY` | `VCU -> Dash` | `100 ms` | `VCU_Range_Thermals` | `B0-1`: `Est_Range_km` (`u16, 0.1 km/lsb`); `B2`: `T_cell_max_C` (`s8`); `B3`: `T_motor_C` (`s8`); `B4`: `T_inv_C` (`s8`); `B5`: `Odo_km_lsb`; `B6-7`: `V_pack_0p1V` |

---

### 5.8 BMS Fault Thresholds & Reaction Times

| Fault Condition | Detection Path | Threshold | Reaction Time | Action & Recovery |
|---|---|---|---|---|
| **Short Circuit in Discharge (SCD)** | `BQ76952PFBR` hardware comparator across `SRP`/`SRN` | `I_pack >= 600 A` (`V_shunt >= 150 mV`) | **<= 100 us** (AFE hardware) + `< 15 ms` contactor open | Hardware `DFETOFF`/`~ALERT` pulls contactor gate low immediately; latched until key cycle + fault clear. |
| **Overcurrent Discharge Tier 2 (OCD2)** | `BQ76952PFBR` hardware comparator + `INA240` ADC | `I_pack >= 180 A` (`45 mV`) | **<= 10 ms** | Opens `K_MAIN` via hardware gate; latched. |
| **Overcurrent Discharge Tier 1 (OCD1)** | `BQ76952PFBR` + MCU coulomb counter | `I_pack >= 120 A` (`> 100 A` bus limit + 20 %) | **<= 200 ms** | Broadcasts `I_dis_max = 0 A` at `10 ms`; if current remains `> 110 A` at `200 ms`, opens `K_MAIN`. |
| **Overcurrent Charge (OCC)** | `BQ76952PFBR` + MCU | `I_chg >= 45 A` (regen) or `>= 12 A` (OBC mode) | **<= 100 ms** | Drops `OBC_EN` and opens `K_MAIN`. |
| **Cell Overvoltage (COV)** | `BQ76952PFBR` ADC + hardware protector (`G1`–`G16`) | `V_cell >= 4.220 V` (derate starts at `4.18 V`) | **<= 250 ms** | Opens `K_MAIN` and disables `OBC_EN`; recovers when `V_cell_max <= 4.10 V`. |
| **Cell Undervoltage (CUV)** | `BQ76952PFBR` ADC + hardware protector (`G1`–`G16`) | `V_cell <= 2.500 V` (power derate starts at `2.80 V`) | **<= 500 ms** | Linearly ramps `I_dis_max` to `0 A` between `2.80 V` and `2.55 V`; opens `K_MAIN` at `2.50 V`. |
| **Cell Overtemperature Discharge (OTD)** | `BQ76952PFBR` (`TS1`–`TS3`) + `LM393` + `CD4051` (`T1`–`T6`) | Derate `50 -> 58 C`; Hard trip **`>= 60.0 C`** (D5 pass mark `<= 55 C`) | **<= 500 ms** | Linear current derate `50–58 C`; opens `K_MAIN` at `60.0 C`. |
| **Cell Overtemperature Charge (OTC)** | `BQ76952PFBR` + `CD4051` (`T1`–`T6`) | Derate `42 -> 48 C`; Hard trip **`>= 50.0 C`** | **<= 500 ms** | Drops `OBC_EN` and opens `K_MAIN` at `50.0 C`. |
| **Cell Undertemperature Charge (UTC)** | `BQ76952PFBR` + `CD4051` (`T1`–`T6`) | Hard inhibit **`< 0.0 C`** (`0.3 C` cold limit `0..10 C` per `pack.py`) | **<= 500 ms** | Blocks charging below `0.0 C` to prevent lithium plating on P45B anodes. |
| **Open Cell Sense Wire (`C0`..`C16`)** | `BQ76952PFBR` open-wire check current pulse | `|dV_openwire| > 500 mV` or adjacent cell `< 1.0 V` / `> 4.5 V` | **<= 1.0 s** | Inhibits balancing immediately, sets `I_dis_max = 0`, opens `K_MAIN`. |
| **Precharge Window / Timeout / Shorted Bus** | `STM32G473` HV divider (`V_pack` vs `V_link`) | `V_link < 0.90 V_pack` outside **`150–500 ms`** (`< 0.95 V_pack` outside **`140–600 ms`**), or `dV_link/dt < 20 V/s` at `50 ms` | **<= 50 ms / 500 ms (600 ms at 95 %)** | Opens `K_PRE` before `R_PRE` (`47 Ohm 50 W`) overheats; latches `PrechgFault`. |
| **Hardware Shutdown / HVIL Open** | Hardware `SHUTDOWN_LOOP` (`SN74LVC1G08` + high-side coil supply) | Loop voltage `< 6.0 V` | **<= 15 ms** (hardware) | Directly removes `+12V_COIL_SAFE` from `K_MAIN` and `K_PRE` coils; `K_DIS` closes. |
| **Insulation Fault (`IMD_OK` Low)** | Bender `IR155-3204` (`IMD_OK` + `IMD_PWM` on `J6`) | `R_iso < 35 kOhm` (`< 500 Ohm/V` at `67.2 V`) | **<= 200 ms** | Hardware AND gate drops `+12V_COIL_SAFE`; latches `IMD` fault in NVM. |
| **CAN Heartbeat Timeout (`VCU_BMS_Command`)** | `STM32G473` FDCAN watchdog | Missing or invalid CRC on `0x110` for **`> 100 ms`** | **<= 200 ms** | Sets `I_dis_max = 0 A` at `100 ms`; opens `K_MAIN` at `200 ms`. |

---

## 6. Owner Decisions (11 Nov) & Frame / Pack Rev-7 Handoff

All five architecture questions from the initial Phase 2 draft were decided by the owner on 11 Nov 2026. Unchosen alternatives have been removed from the board specifications.

### 6.1 Q1 [decided 11 Nov — Option B]: 2-Pole HV Connector with Integrated HVIL (`Amphenol Excel|Mate S HVSL800022A16I`)

- **Decision:** Replace the two single-pole `Amphenol SurLok Plus 8 mm` receptacles with a single 2-pole HV panel receptacle with built-in HVIL interlock pins, rated `>= 150 A` continuous at `>= 80 Vdc`.
  *(Note: TE `HVA 280` `4-2103015-1` is a 2-pole HVIL header family for `4–6 mm²` wire rated only `40 A` continuous; the 8 mm contact 2-pole equivalents for `25–50 mm²` traction cables are **Amphenol `Excel|Mate S HVSL800`** and **TE `AMP+ HVP800` `2141227-1` / `2322122-1`**.)*
- **Selected Part Numbers & Published Sources:**
  - **Pack Panel Receptacle (Flange Mount, 2-Pole + Integrated HVIL, Coding A):** **`Amphenol Industrial HVSL800022A16I`** (catalog root `HVSL800 02 2 A`; RS Stock No. `243-5018`, Mouser `523-HVSL800022A16I`).
  - **Mating Harness Plug (2-Pole + HVIL Shunt Bridge, Coding A, `25 mm²` Shielded Cable):** **`Amphenol HVSL800062A125`** (straight plug) or **`Amphenol HVSL800082A125`** (90° right-angle plug).
  - **Published Customer Drawing, Derating & Application Spec:**
    1. Amphenol `Excel|Mate S (HVSL800)` Catalog (`https://www.amphenol.co.jp/military/catalog/HVSL800.pdf`, pages 3–6, 10–11): dimensioned 3-view drawings of `HVSL800022A`, `HVSL800062A`, and `HVSL800082A`, 2-pin panel cut-out drawing (p. 10), and `25 mm²` / `50 mm²` current-temperature derating curves (p. 11).
    2. Amphenol Application Specification `APCD-TD-493 Rev F` (`https://docs.rs-online.com/ab54/A700000011644303.pdf`, 25 pp.): full material list, HVIL contact assembly, `25 mm²` strip/crimp dimensions, and M5/M6 fastener torque specifications (`8–10 N·m`).
    3. **3D STEP Model:** Published by Amphenol Industrial PCD / RS Components (`243-5018`, part `HVSL800022A16I`) / TraceParts (`HVSL800022A16I`).
  - **Verified Ratings (from `HVSL800.pdf` pp. 3, 11):**
    - **Continuous Current Rating:** **`200 A` max at `70 °C` ambient** (`50 mm²` cable); **`170 A` at `70 °C` ambient and `150 A` continuous at `85 °C` ambient with `25 mm²` cable** (exceeding both the `>= 150 A` requirement and the `100 A` Fardriver bus limit).
    - **Voltage & Insulation Rating:** **`1000 Vdc`** rated working voltage (`>= 80 Vdc` requirement), `3000 Vac` dielectric withstand, `> 100 MOhm` insulation resistance.
    - **Mechanical Durability:** **`>= 50` mating cycles**, `< 100 N` insertion/extraction force, tool-free unmating with secondary Connector Position Assurance (CPA) latch.
    - **Sealing, Shielding & Touch Protection:** **`IP67` / `IP6K9K` (mated)**, **`IP2XB` touch-proof** on both plug and receptacle, `360°` EMI shielding, `-40 °C to +125 °C` operating range (USCAR-2, USCAR-37).
- **HVIL Loop Routing:**
  - The `SHUTDOWN_LOOP` series chain enters the pack via the 12-pin Deutsch DT `LV_connector` (`J4` on `mushak-bms`), routes out through `mushak-bms` `J7` (`B2B-PH-SM4-TB(LF)(SN)`, LCSC `C160352`, 2-pin internal HVIL header) via a `120 mm` 2-wire `0.5 mm²` internal jumper to the `HVSL800022A16I` receptacle's built-in 2-pin HVIL terminals, is bridged by the mating plug's shorter last-to-make / first-to-break HVIL shunt tab, and returns to `J7` into the `mushak-bms` hardware shutdown gate (`U11` `SN74LVC1G08DBVR` `C7666`) and back to the VCU shutdown chain (`HVIL_OUT`/`HVIL_IN` on `J4` <-> VCU `J1`). Unlatching the HV plug breaks the HVIL loop and drops `K_MAIN` and `K_PRE` (`< 15 ms`) before the 8 mm power contacts separate.
- **Implemented Rev-7 Pack Geometry in `src/rea_hardware/vehicle/battery/*` (`components.py`, `slab.py`, `resistance.py`, `run.py`):**
  1. **Connector & Mated Plug Placement (`src/rea_hardware/vehicle/battery/components.py` `K.HV_CONNECTOR` & `slab.py` `_switchgear`):**
     - Rev 7 removed the rev-6 raised HV box (`z = 362.0 mm`) and moved all switchgear (`K_MAIN`, `F_MAIN`, `K_PRE`, `R_PRE`, `R_SHUNT`, and vertical `mushak-bms`) into the rear floor bay under the flat lid at **`z = 280.0 mm`** (`x = 411..455.8 mm`, behind the `x = 455 mm` upright seat-frame hoop and directly under the forward-hinged seat nose for tool-free service reach, shielded from the rider's feet on the floorboard and from road spray).
     - Replaced `2 x Amphenol SurLok Plus 8 mm` with **`1 x Amphenol Excel|Mate S HVSL800022A16I`** panel receptacle centred on the rear floor lid at **`[436.0, -28.0, 280.0] mm`** (long axis along `y`, biased to the right `-y` side above the internal contactor/fuse lane).
     - Flange outer dimensions (`HVSL800.pdf` p. 4): **`51.4 mm` (along `x`, spanning `x = 410.3..461.7 mm`) x `72.4 mm` (along `y`, spanning `y = -64.2..+8.2 mm`, clearing `LV_connector` at `y = +76..+98 mm` and `vent` at `y = +108..+122 mm`)**.
     - Vertical profile: **`35.7 mm` shroud height above lid** (`z = 280.0..315.7 mm`), **`19.4 mm` rear busbar boss + `6.0 mm` M6 terminal posts below lid** (`z = 254.6..280.0 mm`, clearing `F_MAIN` top at `z = 235.35 mm` by `19.25 mm`), and **`76.0 mm` mated `HVSL800062A125` straight plug height above lid** (`z = 290.0..356.0 mm`, `36.0 x 56.0 x 66.0 mm` envelope).
     - **Minimum Frame/Swingarm Clearances (`slab.clearance_report` against `8.42 mm` requirement):** Receptacle `HV_connector` **`13.69 mm`** (to `swingarm_cross (swept)`), mated plug `HV_plug` **`20.57 mm`**, and `2 x 25 mm²` shielded HV cable bends (`hv_cable_bend_TS+`, `hv_cable_bend_TS-`, `OD = 11.5 mm`, **`R = 60.0 mm >= 5 x OD`** sweeping from `z = 356 mm` at `[436.0, -39.5 / -16.5, 356.0] mm` up and rearward to `[376.0, -39.5 / -16.5, 416.0] mm` into the under-seat inverter bay) **`49.60 mm`**.
  2. **Rear Floor Lid Cut-Out Size (`slab.py` / JLCCNC `2.5 mm` 5052-H32 `lid` rear zone at `z = 280.0 mm`, per `HVSL800.pdf` p. 10 *"2 PIN PANEL CUT-OUT"*):**
     - Cut **one capsule/obround aperture `57.6 x 36.6 mm`** centred at `[436.0, -28.0] mm` (`21.0 mm` straight span along `y` between two `R18.3 mm` (`Ø36.6 mm`) semicircles, with `R3.0 mm` corner transition radii).
     - Drill **`4 x Ø5.2 mm` mounting holes (fitted with blind M5 PEM nuts / closed-end rivet nuts) on a `58.0 mm (y) x 37.0 mm (x)` rectangular bolt pattern** around `[436.0, -28.0] mm` (`8–10 N·m` M5 fastener torque; sealed by the receptacle's integrated perimeter silicone flange gasket).
  3. **Internal Rear Bay Busbar, Inter-Pole Barrier & HVIL Jumper (`slab.py`, `resistance.py`):**
     - **Pole Pitch (`23.0 mm`) & Stud Thread (`M6`):** The two rear silver-plated copper-alloy busbar posts on `HVSL800022A16I` sit at **`23.0 mm` centre-to-centre pitch (`y = -39.5 mm` for `HV_TS+`, `y = -16.5 mm` for `HV_TS-`)** at `x = 436.0 mm`, `z = 254.6..260.6 mm` (`19.4 mm` boss below the `z = 280.0 mm` lid underside) with **`M6` internal threads** (`APCD-TD-493` section 4.6.2; `0.30 mOhm` max contact resistance per pole).
     - **Busbar Geometry:** `lead_PACK+` (`25 mm²`) routes from `G16+` (`z = 207.85 mm`) -> `F_MAIN` (`main_fuse` at `y = -70..+9 mm`) -> `K_MAIN` (`main_contactor` at `y = -128..-74 mm`) -> `[436.0, -39.5, 260.6] mm` (`HV_TS+` M6 post). `strip_PACK-` (`25 mm²` copper return bus) routes along the `-y` side lane -> `R_SHUNT` (`shunt` at `x = 437..457 mm, y = +12..+72 mm`) -> `[436.0, -16.5, 260.6] mm` (`HV_TS-` M6 post).
     - **Phase Barrier & HVIL Pigtail:** `hv_pole_barrier_fr4` (`3.0 mm` FR-4 insulating fin at `x = 418..454 mm, y = -29.5..-26.5 mm, z = 248.6..277.5 mm`) separates the `HV_TS+` (`y = -39.5 mm`) and `HV_TS-` (`y = -16.5 mm`) M6 posts below the lid, and `hvil_jumper_BMS_J7` (`0.5 mm²` 2-wire internal jumper, `132.4 mm` routed length) connects the receptacle's underside built-in HVIL pins (`[444.0, -4.0, 264.0] mm`) directly to `mushak-bms` `J7` (`[451.0, 0.0, 246.0] mm`).

### 6.2 Q2 [decided 11 Nov]: Insulation Monitoring — External Bender IR155-3204 Only
- **Decision:** Use the external **Bender `ISOMETER IR155-3204`** (`K.IMD` in `battery/components.py`) only. The on-board `2 x 1.0 MOhm` HV-to-LV measuring bridge and its HV-to-LV optical relays are removed from `mushak-bms`, keeping the `>= 3.0 mm` PCB isolation barrier free of resistive dividers between HV and `GND_LV`.
- **Implementation on `mushak-bms`:** Retain the 6-pin `J6` header (`B6B-PH-SM4-TB(LF)(SN)`, LCSC `C471518`), its switched `+12V_IGN` / `GND_LV` supply to the Bender unit, its `IMD_OK` status and `10–50 Hz` `IMD_PWM` input capture channels, and its direct hardware fault gating into the `SHUTDOWN_LOOP` (`U10` `LM393DR` / `U11` `SN74LVC1G08DBVR`).

### 6.3 Q3 [decided 11 Nov]: VCU Throttle to Fardriver ND72450 — CAN Torque Command + Buffered 0.8–4.2 V Analog Throttle with Hardware BSPD Cut; Dual APPS Kept
- **Decision:** Keep the dual-channel Hall twist-grip throttle inputs (`APPS1`: `0.5–4.5 V`, `APPS2`: `0.5–2.25 V`, 10 % plausibility check over `100 ms`) on `mushak-vcu`, and drive the Fardriver `ND72450` with **both** the `CAN_PT` torque command AND a buffered `0.8–4.2 V` analog throttle signal (`THROTTLE_DAC_OUT` on `J1`).
- **Hardware BSPD Cut Path:** `STM32G473RCT6` (`C529361`) 12-bit `DAC1_OUT1` is buffered and scaled to `0.8–4.2 V` by a rail-to-rail operational amplifier (`LMV358IDR`, LCSC `C63813`, 137,215 in stock) and routed through a hardware analog switch (`SN74LVC1G3157DBVR` LCSC `C10426`, 95,754 in stock, or `SN74LVC1G66DBVR` LCSC `C133643` + `AO3400A` LCSC `C20917` pull-down) controlled directly by the hardware BSPD comparator latch (`LM393DR` `C67470` + `SN74LVC1G08DBVR` `C7666`). Any hardware BSPD trip or `SHUTDOWN_LOOP` fault immediately disconnects the op-amp output and clamps `THROTTLE_DAC_OUT` to `0.0 V` (`< 0.35 V` Fardriver zero-torque/fault band) while simultaneously pulling `INV_EN` low, with zero software involvement.

### 6.4 Q4 [decided 11 Nov]: Dashboard Compute Architecture — `ESP32-S3-WROOM-1-N16R8` + `STM32G473RCT6`
- **Decision:** `mushak-dash` uses the instant-on dual-microcontroller architecture: **`ESP32-S3-WROOM-1-N16R8`** (`16 MB Flash, 8 MB Octal PSRAM`, LCSC `C2913202`) for BLE 5.0 phone sync and 16-bit RGB TFT UI rendering, paired with **`STM32G473RCT6`** (LCSC `C529361`) for `< 50 ms` instant-on `CAN_BODY` decoding, backlight dimming control, and statutory hardware tell-tale LEDs.

### 6.5 Q5 [decided 11 Nov]: Front & Rear Turn Indicators — Integrated on `mushak-headlight` and `mushak-taillight`
- **Decision:** Front left/right amber turn-indicator LED arrays (`XL-2835UYC-02` LCSC `C2843872` + `AL8860WT-7` LCSC `C125330` constant-current drivers) are integrated directly on the outboard wings of **`mushak-headlight`**, and rear left/right amber turn-indicator LED arrays (`XL-2835UYC-02` + `AL8860WT-7`) plus the white number-plate downlight (`XL-2835UWC-05` LCSC `C2843881`) are integrated directly on **`mushak-taillight`**. Separate satellite turn-indicator PCBs are not used.
