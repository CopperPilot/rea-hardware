Owner changes for mushak-vcu i1 (16 Nov, third review list). The second list's P0s are closed; the review now has
2 P0 and 4 P1 in build/rea/review-main.json. Fix them one at a time and save after each.

P0:
1. The external +5V_APPS (J2.7) collapses the ratiometric APPS fault thresholds to 0 V on a ground short and
   back-feeds +5V_RAIL on a 12 V harness short: give the sensor supply its own protected, current-limited output, and
   keep the fault thresholds valid (a short must read as a fault, never as a valid pedal).
2. INV_EN (J1.12) and OBC_EN (J1.14) are unprotected and drive only 3.0 V logic: make them protected outputs that
   survive 12-16 V harness faults and drive the inverter/charger enable levels from their datasheets.

P1:
3. The +12 V input path (Q1, R_SHUNT, 0.5 mm traces, no plane) is thermally undersized for the 15 A fuse F1: size
   copper and parts for the fuse rating.
4. HSE crystal Y1: short OSC_IN with no vias and a reference plane, and load capacitors matched to its 12 pF.
5. The five 39k/10k 12 V status dividers (including the IR155 OKHS on J1.10) fail the STM32G473 V_IH over 9-16 V:
   size them for the full range.
6. Add bulk capacitance at U17-U21 and put matched load-dump TVS parts at the input.

The board mounts bare inside the scooter (no enclosure). Keep everything else.
