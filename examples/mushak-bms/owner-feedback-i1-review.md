Owner changes for mushak-bms i1 (15 Nov). The build passed every gate and the judge (7/10) except the datasheet review:
3 P0 and 4 P1 are still open in `build/rea/review-main.json`. The review loop stopped after several turns that did not
change the design, so this list states what each finding needs. Fix all seven, then re-run the review.

**P0 (safety: these must be right before anything else)**
1. **ALERT fault polarity.** The BQ76952 ALERT output, through isolator U6 and comparator U13, ends up inverted, and U6
   does not fail low. The result must be: any AFE fault, or loss of power on either side of the barrier, opens the
   contactor drive (the shutdown loop fails safe). Check U6's default output state in its datasheet, and pick a part or
   an inversion that makes the failure state "contactors open".
2. **HVIL_RET / IMD_OK / IMD_PWM inputs.** The 39k/10k dividers with the BZT52C3V3 clamps do not reach the MCU's minimum
   high-level input voltage over the 9-12 V input range. Size each input so that it meets the receiving pin's V_IH(min)
   at 9 V and stays within its absolute maximum at 16 V, with the clamp current inside the pin's limits.
3. **Optical SSRs U4/U5 on the AFE pins.** When they are off, the DDSG and CFETOFF pins of U1 see up to 67.2 V. Nothing
   on the BQ76952's low-voltage pins may ever see stack voltage: move the pack-voltage switching so those pins are only
   ever driven inside their datasheet ratings.

**P1**
4. **Redundant current sense (U2, INA240):** its own input filter, not the 100 Ω resistors shared with U1, and its own
   path to the MCU U8, so a fault in one chain cannot hide in the other.
5. **BMS supply vs contactor coils:** the BMS logic must not share J6.1 and the PTC F1 with the unprotected external
   contactor coils. Give the coils their own protected feed, and add an unswitched +12 V on J4 for the TSAL fault lamp.
6. **Thermistors:** the mux U3 must include T2, T4 and T6. The external +1V8_HV rail (U17) must not corrupt U1's
   thermistor bias, and must not back-power anything when the LV side is off.
7. **U1 BAT pin:** feed it properly (the 0603 4.7 kΩ R80 starves it), and do not put it on J5.10 right next to GND_HV on
   J5.9: keep stack voltage away from ground pins on every connector.

Keep everything else (board size, connectors, isolation keep-out, parts already chosen). Re-run the gates after each
group of fixes, and keep the isolation barrier's creepage at 3.0 mm or more.
