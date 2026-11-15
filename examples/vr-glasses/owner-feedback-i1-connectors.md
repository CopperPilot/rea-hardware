Owner changes for vr-glasses i1 (15 Nov). Both modules finished at the final gates with these still open. Work one
item at a time and save after each.

Glasses (modules/glasses):
1. Tether (spec R8): the left arm's rear tether J401 must be the 60-pin I-PEX CABLINE-CA II PLUS 20790-060E-02
   micro-coax receptacle (not the 25-pin FH35C), mouth out of the arm's rear tip, carrying DP/eDP lanes with AUX and
   HPD, I2C, USB 3 and power with ground returns; match J402 and every mating connector to it.
2. Display connectors (R2): J1/J2 on the main board were cut from 81-pin to 51-pin and are missing from the PCB;
   restore the panels' specified connectors and place them.
3. Left arm: the I2S bus is shorted between J401 and J402 (multi-driver, unbuffered 1 m stub); fix the topology.
4. Then the remaining P0/P1 in the glasses' review files, board by board.

Puck (modules/puck):
5. The 1.8 V Nano-SIM (J_SIM) signals go straight to 3.3 V J_HAT GPIOs: add level translation.
6. The 3V3_PUCK buck (U7) is tied to the Tachyon's own 3.3 V OUT pins (J_HAT.1, J_HAT.17): one source per rail.
7. 5V_SYS is hard-wired to USB-C VBUS: no VBUS until a sink is detected (cold socket), within the Tachyon's power rules.

The mechanical items (IPD slide carriages, film pass-throughs) come in a later round. Keep everything else.
