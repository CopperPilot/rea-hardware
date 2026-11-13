Owner changes for vr-glasses i1 (13 Nov). The puck list of 12 Nov stands; this list is about the glasses module, which
has not moved in 32 hours: the judge scored it 3/10, and the main board's datasheet review is 9 P0 / 4 P1. The 12 Nov
items for the glasses are still open (the SN65DSI86 bridges and the 25-pin FH35C tether connector are still in the
schematic). Work in this order, because the later items depend on the earlier ones.

1. **Signal chain first (main board).** The puck sends DisplayPort/eDP over the tether; the glasses turn it into
   MIPI-DSI for the two panels.
   - Replace both SN65DSI86 (DSI to eDP, the wrong direction) with the Lontium LT7911UXC (DP/eDP to MIPI-DSI) that the
     spec names, wired from its datasheet, with its own configuration bus and a master on it.
   - Tether: the 60-pin I-PEX CABLINE-CA II PLUS 20790-060E-02 micro-coax receptacle on the left arm (J401), mouth
     facing out of the rear tip of the arm, carrying the DP lanes, AUX, HPD, USB 3 and power. Replace the FH35C on
     J401 and on the arm-to-main link (J402).
   - Then re-check every board-to-board pinout against its mate (one pin today shorts 3V3 to 1V8 between left_rim and
     left_arm).
2. **The datasheet review's P0s on the main board** (`build/rea/review-main.json`): I/O voltage levels into the
   1.8 V CYUSB3065, the Y-branch cables that short rails and drive clocks from two sides, CSI clock lanes landing on
   data inputs, the MIPI mux selects shorted to I2C, grounded camera clock/shutdown pins, USB 3 TX AC-coupling caps,
   power-up/reset sequencing, and the TUSB8041 strap/status nets. Fix each, then the P1s, then the arm and rim boards'
   findings.
3. **Look: it should read as the reference at a glance** (inputs: the glasses above the puck).
   - A curved, wraparound dark visor, a single smooth shell that curves around the face, not a flat plate.
   - Slim, curved arms that taper to the rear; no rectangular bars.
   - No circuit board or connector visible from outside anywhere, from any render angle.
   - Nose pads under the bridge.
4. **The judge's other items:**
   - R3, IPD: separate left and right eyepiece carriages that slide on a rail.
   - F3, hand-tracking camera: under the nose bridge, pointing down and forward.
   - F7/F8: each volume button cap sits on its switch's plunger axis (SW501/SW502) and touches it.
5. **Film:** connectors move with their boards and cables stay inside the shell; nothing floats outside the
   glasses at any frame.

Check with the compare renders and `render-ports` / `render-actuators` before calling it done. Keep everything else.
