Owner changes for mushak-vcu i1, fourth review round (17 Nov). The board is internal (judged on fit), so what is left
is the datasheet review in `build/rea/review-main.json`: 2 P0 and 4 P1. Fix them one at a time and commit after each.
Don't re-read the whole PCB; work from the review findings.

**P0**
1. **+5V_APPS on J2.7:** a harness short on the external sensor supply collapses the APPS/BSPD fault-window references
   (U9, U23, U13). Feed the external pin through its own protected switch and keep the fault-window references on
   an internal rail, so a shorted sensor supply reads as a fault and the BSPD still trips.
2. **INV_EN (J1.12) and OBC_EN (J1.14):** the MCU drives them as weak 3 V logic straight onto the harness. Use proper
   protected outputs (high-side switch or a buffered driver sized to the inverter/charger input spec) that survive
   12-16 V and default off.

**P1**
3. **+12 V input and switched loads:** size Q1, the shunt, the traces and the vias for the full 15 A fuse rating
   (8-14 A concurrent loads), or split the loads across fused outputs.
4. **12 V status dividers (HVIL, IMD_OK, IGN, KEY, KILL):** size them to meet the STM32 V_IH across 9-16 V.
5. **HSE crystal Y1:** load caps to match its 12 pF CL; move it next to U1 with short guarded routing over ground.
6. **TVS pair D1/D23:** one coordinated load-dump clamp next to the input, plus bulk decoupling.
Keep everything else (the throttle architecture, connectors, board size).
