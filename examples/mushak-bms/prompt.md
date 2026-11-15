Build the rev A Battery Management System (`mushak-bms`) for the `mushak-e-scooter` 16S14P Molicel INR-21700-P45B
battery pack (`57.6 V` nominal, `67.2 V` max, `40.0 V` cutoff, `3.63 kWh`). The board mounts vertically on the FR-4
barrier inside the IP67 TIG-welded 5052 aluminium floor-slab pack (`src/rea_hardware/vehicle/battery/slab.py`,
`Box("bms_board")` at the rev-7 vehicle coordinates `x = 455.5..467.5 mm`, `y = -80..+80 mm`, `z = 204.35..272.65 mm`,
on the rear face of the cell barrier in the rear floor bay under the `z = 280 mm` lid).
Fabricated and assembled at JLCPCB; every part must have a live-verified in-stock LCSC part number.

**What it has (all decided; see `docs/vehicle/PCB-PHASE.md` section 5 for full specification):**
- **Form factor and stack-up:** `160 x 65 mm`, 4-layer `1.6 mm` FR-4 (`F.Cu`, `In1.Cu` GND/PACK- split planes,
  `In2.Cu` power/routing, `B.Cu`), `4 x M3` mounting holes (`3.2 mm` drill, `6.5 mm` pad/keep-out) inset `4.0 mm` from
  corners so the board fits the vertical FR-4 barrier slot (`160 x 67.6 mm`) in the rev-7 rear floor bay. Max component height `<= 12.0 mm`.
- **Galvanic isolation boundary (`>= 3.0 mm` creepage/clearance):** Split the board clearly into an **HV Pack Domain**
  (referenced to `PACK-` / `C0`) and an **LV Chassis Domain** (referenced to vehicle `GND_LV` `12 V` return) with a
  `>= 3.0 mm` copper-free isolation keep-out strip across all 4 layers (and milled slot under the isolator/DC-DC).
  No copper, vias, or planes may cross this boundary.
- **16S AFE (`U1`):** TI `BQ76952PFBR` (`TQFP-48`, LCSC `C2862742`). Monitors all 16 series cell groups (`VC0`..`VC16`),
  stack top (`BAT`/`PACK`/`LD`), and low-side current shunt (`SRP`/`SRN`) via external `0.25 mOhm` 4-terminal shunt
  (`K.SHUNT` in `battery/components.py`), with autonomous hardware protection (`SCD <= 100 us` at `600 A` / `150 mV`,
  `OCD1`, `OCD2`, `COV` `4.22 V`, `CUV` `2.50 V`, `OTD` `60 C`, `OTC` `50 C`, `UTC` `0 C`).
- **Cell sense taps and external passive balancing (`125 mA`/channel):**
  - 17 sense taps (`C0` = `PACK-` through `C16` = `PACK+`) split across two differently-pin-counted polarized headers
    to prevent cross-plugging: `J1` (`B9B-XH-A(LF)(SN)`, LCSC `C157966`, 9-pin for `C0`..`C8`) and `J2`
    (`B10B-XH-A(LF)(SN)`, LCSC `C144400`, 10-pin for `C8`..`C16`).
  - Each tap has a `100 Ohm 0603` series filter resistor + `220 nF 50 V 0603` differential capacitor.
  - External passive bleed stage per channel: 16x `AO3400A` (`SOT-23`, LCSC `C20917`) N-MOSFETs with gate-source
    `10 kOhm` resistor + `5.6 V` Zener clamp, each switching a `33 Ohm 2512 1 W` bleed resistor (`125.8 mA` at `4.15 V`,
    `0.52 W`/ch). Place an on-board SMD NTC (`RT1`, `NCP18XH103F03RB`, LCSC `C13564`) in the centre of the balance
    resistor array for thermal throttling above `70 C`.
- **Redundant current & HV bus voltage sensing:**
  - Kelvin sense header `J5` (`43045-10A`, LCSC `C22383215`, with unused gap pins for HV creepage) brings in `SRP`/`SRN`
    from the external `0.25 mOhm` shunt, `PACK+` (pre-contactor), and `HV_LINK+` (post-contactor vehicle bus).
  - Secondary current sense amplifier `INA240A1PWR` (`TSSOP-8`, LCSC `C93965`) on the shunt Kelvin pair.
  - High-voltage resistive dividers (`4 x 249 kOhm 1206` in series per string, switched to `PACK-` by optical SSR
    `KAQY212A`, LCSC `C194713`) measure `V_pack` and `V_link` so precharge completion (`R_PRE = 47 Ohm 50 W` charging
    `C_dc = 2.0 mF` nominal / `1.5–2.2 mF` typical, `tau = 94 ms` nominal: `V_link >= 0.90 V_pack` in `216 ms` nominal
    / `162–238 ms` typical within the **`150–500 ms`** window, and `V_link >= 0.95 V_pack` in `282 ms` nominal /
    `211–310 ms` typical within **`140–600 ms`**, with `dV_link/dt >= 20 V/s` at `50 ms`) and contactor weld detection
    (`V_link > 0.50 V_pack` after turn-off) are verified.
- **Thermistors (8 external pack NTCs + 2 on-board NTCs):**
  - `J3` (`B10B-XH-A(LF)(SN)`, LCSC `C144400`) connects 8 external `10 kOhm 1%` pack NTCs (`T1`..`T6` across the 21x11
    cell slab rows, `T7` on main contactor/fuse busbar, `T8` on shunt/HV_TS- lug).
  - `T2`, `T4` (mid-pack hotspot), and `T6` wire directly to `BQ76952PFBR` `TS1`..`TS3` for autonomous hardware cutoff,
    and all 8 channels scan through an 8:1 mux (`CD4051BM96`, LCSC `C21379`) into the ADC.
- **Isolated MCU, CAN_PT & Hardware Shutdown / Contactor Control (LV Domain):**
  - Reinforced `5 kVrms` (`5,000 Vrms` UL 1577) digital isolator `ISO7741DWR` (`SOIC-16-300mil`, LCSC `C571196`) +
    reinforced `5 kVrms` isolated DC-DC `ADUM6000ARIZ` (`SOIC-16-300mil`, LCSC `C662492`, `5 V -> 5 V 400 mW`; or
    `6 kVdc / 4.2 kVrms` reinforced `H0505S-1WR2` `SIP-4`, LCSC `C7598645` / `C5369568`, `5 V -> 5 V 1 W`) bridge the
    `BQ76952PFBR` (`I2C`/`SPI` + `~ALERT`/`DFETOFF`) to the LV domain across the `>= 3.0 mm` isolation barrier.
  - LV MCU: `STM32G473RCT6` (`LQFP-64`, LCSC `C529361`), powered from `+12V_IGN` via `TPS54302DDCR` (`5 V 3 A` buck,
    LCSC `C311983`) and `AMS1117-3.3` (`LCSC C6186`), with `SMBJ24A` (`LCSC C87268`) input transient clamp.
  - `CAN_PT` (`500 kbps`): `SIT1042AQT` (`LCSC C5382541`) or `SN65HVD230DR` (`LCSC C12084`) transceiver + `PESD2CAN`
    (`LCSC C284078`) ESD protection + switchable `120 Ohm` split termination (`2 x 60.4 Ohm` + `4.7 nF`).
  - Hardware shutdown gate (`SN74LVC1G08DBVR`, LCSC `C7666` + `LM393DR`, LCSC `C67470`): combines `SHUTDOWN_IN` (from
    Kill Switch / VCU), the pack 2-pole HV connector built-in HVIL loop on `J7` (`B2B-PH-SM4-TB(LF)(SN)`, LCSC
    `C160352`, wired to the `Amphenol Excel|Mate S HVSL800022A16I` receptacle's internal HVIL pins and returned to the
    VCU shutdown chain via `J4`), `IMD_OK` (from the external Bender `IR155-3204` IMD on `J6` `B6B-PH-SM4-TB(LF)(SN)`
    `C471518`, which also supplies switched `+12V_IGN`/`GND_LV` and feeds `10–50 Hz` `IMD_PWM` insulation telemetry into
    `STM32G473` `TIM2_CH1`; no on-board HV-to-LV measuring bridge across the isolation barrier), and inverted `BQ76952`
    hardware fault into `+12V_COIL_SAFE`.
  - Low-side/high-side coil drivers (`DMN6040SSD-13`, LCSC `C154876` + `SS34` `C8678` + `SMBJ24A` `C87268` fast decay)
    for `K_MAIN` (`LEV100A4ANG`), `K_PRE` (`47 Ohm 50 W` path), `K_DIS` (`220 Ohm 25 W` NC bleed path), and TSAL
    green/red status output on `J4` (`43045-12A`, LCSC `C22383216`, wired to the pack's 12-pin Deutsch DT receptacle).
