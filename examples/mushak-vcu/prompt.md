Build the rev A Vehicle Control Unit (`mushak-vcu`) for the `mushak-e-scooter`. In the rev-6 frame model
(`src/rea_hardware/vehicle/structure/frame_p1_rev6.yaml` and `mass/items.yaml`), the VCU mounts at `[420, 0, 560] mm`
under the seat front between the seat-frame hoop (`hp = [600, +-150, 640] mm`) and the controller/charger enclosure
(`[300, 0, 615] mm`). Include a `150 mm` harness service loop and slotted mounting brackets on the enclosure so rev-7
seat/tail subframe adjustments require zero board changes. Fabricated and assembled at JLCPCB using live in-stock LCSC
parts.

**What it has (all decided; see `docs/vehicle/PCB-PHASE.md` sections 1-4):**
- **Form factor and stack-up:** `120 x 90 mm`, 4-layer `1.6 mm` FR-4, housed in an IP67 CNC/die-cast aluminium box
  with a Gore breather membrane and three right-angle Molex Micro-Fit 3.0 headers along the front edge:
  - `J1` (`43045-16A`, LCSC `C22383218`): Powertrain & Pack LV interface (`+12V_DCDC_IN`, `GND_LV`, `CAN_PT_H/L`,
    `SHUTDOWN_TO_BMS`, `HVIL_LOOP`, `IMD_OK`, `IMD_PWM`, `INV_EN`, `THROTTLE_DAC_OUT`, `OBC_EN`).
  - `J2` (`43045-14A`, LCSC `C22383217`): Front Spine & Charge Port interface (`+12V_IGN`, `CAN_BODY_H/L`, `APPS1`,
    `APPS2`, `+5V_APPS`, `GND_APPS`, `BRAKE_F`, `BRAKE_R`, `KEY_SENSE`, `KILL_SW_RETURN`, `CHG_PLUG_INTERLOCK_NC`).
  - `J3` (`43045-12A`, LCSC `C22383216`): Switched 12 V Loads & Chassis Sensors (`+12V_DRL`, `+12V_LOW_BEAM`,
    `+12V_HIGH_BEAM`, `+12V_TAIL_STOP`, `+12V_TURN_L`, `+12V_TURN_R`, `HORN_OUT`, `SEAT_LOCK_OUT`, `SIDE_STAND_IN`).
- **MCU & Dual CAN FD Buses:**
  - `STM32G473RCT6` (`LQFP-64`, LCSC `C529361`, 170 MHz Cortex-M4F).
  - `CAN_PT` (`500 kbps` to BMS, Fardriver ND72450 inverter, and 450 W OBC) and `CAN_BODY` (`500 kbps` to 7-inch
    dashboard and charge port board), each using a fault-protected CAN transceiver (`SIT1042AQT` LCSC `C5382541` or
    `SN65HVD230DR` LCSC `C12084`), `PESD2CAN` (`LCSC C284078`) ESD protection, and `120 Ohm` split termination.
- **Dual-Channel APPS (Hall Twist-Grip) & Validated Throttle Output:**
  - Dedicated tracked/protected `+5V_APPS` sensor supply with overcurrent protection, RC anti-aliasing filters, and
    clamp diodes on `APPS1` (`0.5–4.5 V`) and `APPS2` (`0.5–2.25 V` half-slope reference).
  - Software + window comparator check (`E4`): out-of-range (`< 0.35 V` or `> 4.65 V`) or `|APPS1_norm - APPS2_norm| > 10 %`
    for `> 100 ms` zeroes torque command and drops `INV_EN`.
  - Dual output to Fardriver ND72450: primary torque command over `CAN_PT` plus a buffered `0.8–4.2 V` analog throttle
    output (`THROTTLE_DAC_OUT` on `J1`) driven by `STM32G473` `DAC1_OUT1` through a rail-to-rail operational amplifier
    buffer (`LMV358IDR`, `SOIC-8`, LCSC `C63813`) and a hardware analog cut switch (`SN74LVC1G3157DBVR` `SOT-23-6` LCSC
    `C10426` / `SN74LVC1G66DBVR` LCSC `C133643` + `AO3400A` LCSC `C20917` pull-down) controlled by the hardware BSPD
    latch (`SN74LVC1G08DBVR` `C7666`) that forces `0.0 V` whenever the hardware BSPD or shutdown loop trips.
- **Hardware BSPD (Brake-Over-Throttle Plausibility, Gate `E5`):**
  - Analog window/threshold comparator (`LM393DR`, LCSC `C67470`) + RC delay (`250 ms`) + Schmitt latch
    (`SN74LVC1G08DBVR` `C7666` / `SN74LVC1G14DBVR` `C7835`): if (`BRAKE_F` OR `BRAKE_R` active) AND (`APPS1 > 25 %`
    throttle voltage `> 1.50 V`) persists for `> 300 ms`, the hardware latch immediately pulls `INV_EN` low and
    clamps `THROTTLE_DAC_OUT` to `0 V` without software intervention, resetting only when `APPS1 < 5 %` (`< 0.70 V`).
- **Smart High-Side Load Distribution (Fuse-Free Solid-State Switching):**
  - Reverse-polarity ideal diode input stage (`LM5050MK-1/NOPB`, LCSC `C129323` driving an N-MOSFET) + `SMBJ24A`
    (`LCSC C87268`) transient suppression on `+12V_DCDC_IN`, stepping down via `TPS54302DDCR` (`LCSC C311983`) and
    `AMS1117-3.3` (`LCSC C6186`).
  - Smart high-side power switches (`VN7050ASTR` `SO-8` LCSC `C443993` / `BTS7040-2EPA` `TSDSO-14` LCSC `C534839` /
    `DMN6040SSD-13` `C154876` with `INA240A1PWR` `C93965` sense) driving the headlamp/DRL power feed, tail/stop feed,
    left/right turn indicator feeds, horn (`12 V 3 A`), and seat-release solenoid (`12 V 4 A` pulse), plus Park Assist
    (`5 km/h` forward / `3 km/h` reverse per `DESIGN.md` D11) and AutoHold state machine support.
