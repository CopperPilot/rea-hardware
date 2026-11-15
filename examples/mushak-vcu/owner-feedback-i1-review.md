Owner changes for mushak-vcu i1 (15 Nov). The build passed every gate and the judge (8/10) except the datasheet review:
3 P0 and 4 P1 are still open in `build/rea/review-main.json`. Fix all seven, then re-run the review.

**P0 (throttle and shutdown safety first)**
1. **BSPD level shift (U25, SN74LVC1G14):** at 3.3 V in, its 5 V threshold (VT+ max) is not guaranteed, so the BSPD may
   fail to open the analog throttle switches U11/U12. Use a translator whose thresholds are guaranteed for a 3.3 V
   input on a 5 V supply, so a BSPD trip always cuts the throttle.
2. **APPS supply (D25):** the series diode drops +5V_APPS out of regulation and moves the U9 window comparator's
   VREF_HIGH_4V65 into the normal APPS1 range. Keep +5V_APPS regulated, and derive the plausibility windows from the same
   reference as the sensors, so a normal pedal never trips and an open or short always does.
3. **Input protection (D1, Q1):** a unidirectional TVS upstream of the ideal diode Q1 conducts on reverse polarity
   with no fuse. Arrange the input so reverse polarity is blocked (or fused) before anything can short it, and the TVS
   still clamps load dump.

**P1**
4. **BRAKE_OR divider:** it under-drives U14's V_IH(min) at a 10.1 V supply. Size it for the full 9-16 V range. The
   200 Hz IMD_PWM RC filter distorts the IMD duty cycle: filter so the Bender IR155 duty cycle reads correctly.
5. **Connector protection:** add fault and transient protection on J1.7, J1.13, J2.13 and J3.1-J3.9, so harness
   overvoltage and inductive kicks cannot reach D31, Q2, R65 or +3V3_RAIL.
6. **Current shunt:** remove the duplicate 10 mΩ R87 in parallel with R_SHUNT (it halves the gain and adds an
   uncalibrated 68 mm current path); one Kelvin-sensed shunt.
7. **Safe defaults:** add pull-downs on DAC1_OUT1, INV_EN and OBC_EN so the inverter, throttle buffer and charger stay
   off while the MCU is in reset or booting.

Keep everything else (board size, connectors, parts already chosen, the throttle architecture: CAN torque plus the
BSPD-gated 0.8-4.2 V analog output to the Fardriver).


**Mounting (owner, 15 Nov):** this board mounts inside the scooter, not as a product of its own: no plastic
enclosure. Model it as the bare board, conformally coated, on metal standoffs at its mounting holes (as it will sit
in the vehicle), with the harness connectors free to mate. It is judged on fit in the rev-7 scooter model, not against
the scooter photos.
