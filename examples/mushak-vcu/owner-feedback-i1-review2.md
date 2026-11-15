Owner changes for mushak-vcu i1 (15 Nov, second review list). The datasheet review (build/rea/review-main.json) has
5 P0 and 7 P1. Fix them one at a time and save after each.

P0 (throttle cut and input safety first):
1. The 3.3 V BSPD latch drives 5 V Schmitt inverters U25/U26 without guaranteed V_IH margin: a BSPD trip must always
   cut the throttle (a translator with guaranteed thresholds at 3.3 V in on a 5 V supply).
2. APPS_FAULT_N only reaches MCU PA5: it must also gate the hardware throttle path and INV_EN.
3. Series Schottky D25 on +5V_APPS drops the sensor rail and moves the APPS1 high-window threshold into the normal
   range: keep +5V_APPS regulated and derive the window thresholds from the same reference.
4. THROTTLE_DAC_OUT clamps Q2/D31/D32 sit outboard of R63 across J1.13: the series resistor goes between connector
   and clamps.
5. +12V_DCDC_IN is unfused and the unidirectional TVS D1 upstream of the ideal diode shorts reverse polarity: block or
   fuse reverse polarity before anything can short it; keep load-dump clamping.

P1:
6. BAT54S rail clamps on J2.13, J3.9 and the 12 V sense inputs dump fault current into the non-sinking +3V3 LDO.
7. BRAKE_OR divider under-drives U14 below 11.4 V; add the specified Schmitt buffer; size for 9-16 V.
8. Remove the duplicate 10 mΩ shunt R87.
9. IMD_PWM: pull-up for the IR155 open-collector output; filter so the duty cycle reads correctly.
10. J1.7 SHUTDOWN_TO_BMS: R65 (0603, 100 Ω) sees 2.56 W on a 16 V harness short; protect or resize.
11. Safe-default pull-downs on DAC1_OUT1 (PA4), INV_EN (PA7), OBC_EN (PC5).
12. ESD/TVS on J3.1-J3.6; flyback diodes D38/D39 next to J3.

The board mounts bare inside the scooter (no enclosure). Keep everything else.
