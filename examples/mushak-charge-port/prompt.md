Build the rev A Charge Port & Inlet Interlock PCB (`mushak-charge-port`) for the `mushak-e-scooter`. Per `DESIGN.md`
section 11 (*"Charging: 450 W onboard, plus an optional 450 W offboard charger; IP67 AC inlet; no DC fast charging"*)
and `mass/items.yaml` (`[950, 0, 600] mm` near down-tube node `dtm = [1046.4, 0, 518.3] mm`), the board mounts in a
sealed pocket behind the IP67 charge inlet on the inner leg shield. Include a `300 mm` harness branch (`H9_CHARGE_PORT`)
so rev-7 down-tube/leg-shield adjustments require zero PCB changes. Fabricated and assembled at JLCPCB using live
in-stock LCSC parts.

**What it has (all decided; see `docs/vehicle/PCB-PHASE.md`):**
- **Form factor and stack-up:** `65 x 50 mm` 2-layer `1.6 mm` FR-4 with a central `R16.0 mm` circular cutout (or
  horseshoe U-cutout) that fits around the rear barrel of the IP67 charge receptacle so the status LED ring illuminates
  the translucent bezel around the inlet.
- **Hardware Plug-Present Drive-Inhibit Interlock (Gate `E6`):**
  - Monitors both a sealed micro-switch / Hall sensor on the inlet plug latch and the proximity/pilot pin.
  - Drives a normally-closed solid-state / hardware interlock loop (`CHG_PLUG_INTERLOCK_NC` via `KAQY212A` LCSC
    `C194713` / hardware gate `SN74LVC1G08DBVR` `C7666`) that physically interrupts the VCU traction-enable path
    whenever a charge cable is inserted—making it impossible in hardware to command wheel torque while plugged in.
- **Inlet Temperature Sensing & Charger Pilot Interface:**
  - Dual NTC thermistor channels (`B4B-PH-SM4-TB(LF)(SN)`, LCSC `C160354`) monitoring the live/neutral or DC+ / DC-
    inlet pins (`10 kOhm 1%` NTCs) plus an on-board reference NTC (`NCP18XH103F03RB`, LCSC `C13564`), tripping a
    hardware comparator (`LM393DR`, LCSC `C67470`) and CAN alert if inlet pin temperature exceeds `65 C`.
  - Pilot / enable conditioning between the offboard/onboard 450 W charger and `CAN_BODY`.
- **MCU, CAN_BODY, Flap Lock Solenoid & Status Ring:**
  - `STM32G431CBT6` (`LQFP-48`, LCSC `C529355`) or `STM32G473RCT6` (`LCSC C529361`) with `SIT1042AQT` (`LCSC C5382541`)
    / `SN65HVD230DR` (`LCSC C12084`) `CAN_BODY` transceiver + `PESD2CAN` (`LCSC C284078`), powered from `+12V_AUX`
    via `TPS54302DDCR` (`LCSC C311983`) and `AMS1117-3.3` (`LCSC C6186`).
  - Dual-MOSFET (`DMN6040SSD-13`, LCSC `C154876`) pulse driver (`J2`, `B2B-PH-SM4-TB(LF)(SN)` `C160352`) for the
    motorized/solenoid charge-flap release latch.
  - Circular ring of 8x `SMD2835` LEDs around the inlet barrel (`4 x XL-2835UGC-02` Green `C2843870` for SoC quadrant
    progress / charge complete, `2 x XL-2835UBC-02` Blue `C2843871` for handshake/standby, `2 x XL-2835SURC-02` Red
    `C2843869` for fault).
  - Main vehicle harness connector `J1` (`43045-10A`, LCSC `C22383215`) on the rear side.
