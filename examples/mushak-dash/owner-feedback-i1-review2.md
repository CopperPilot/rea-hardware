Owner changes for mushak-dash i1, second review round (17 Nov). The datasheet review in `build/rea/review-main.json` has
3 P0 and 5 P1 open, and the look-alike judge still fails. Fix them one at a time and commit after each, so a timeout
never loses work. Don't re-read the whole PCB; work from the review findings.

**P0**
1. **ESP32-S3 strapping (U1):** IO45 sets the VDD_SPI voltage at boot and IO3 floats. With 1.8 V octal PSRAM/flash,
   keep IO45 at its correct boot level (don't share it with the TFT inputs J2.10/J3.10) and give IO3 a defined level.
2. **TFT bias (AT070TN92):** the resistor/divider networks can't make V_AVDD 10.4 V, VGH, VGL or a buffered VCOM. Use a
   proper regulated TFT bias IC (e.g. TPS65150, as the spec and owner decisions already say).
3. **Service USB-C (J5 -> D12 -> V_5V):** a 4.75 V USB source minus the diode drop starves the AMS1117-3.3s, and it
   back-feeds the main rail without current limiting. Power-path it properly (ideal-diode/load switch with current
   limit, or a service-only supply) so the 3.3 V rails stay in regulation from either source.

**P1**
4. **LDO stability:** the AMS1117 ESR networks are bypassed by parallel low-ESR MLCCs. Use an LDO that is stable with
   MLCCs, or arrange the output caps so the ESR network works.
5. **12 V input protection:** coordinate the TVS, fuse and buck ratings for automotive transients and a 24 V jump
   start (a higher-VRWM TVS needs every part behind it rated for its clamp voltage).
6. **Backlight open-LED clamp (D16):** let the TPS61165's own OVP handle open LEDs; remove or re-rate the 30 V Zener
   so it can't overheat.
7. **Reset/boot:** ESP32 EN to the 1 uF guideline with a discharge path; fix the U2 NRST capacitor the same way.
8. **CAN2 (J1.8/J1.9, U4):** add ESD protection and the 120 Ohm termination (or a jumper), and use an
   automotive-rated transceiver like CAN1.

Then re-check the look against the scooter photos (the judge's open points). Keep everything else.
