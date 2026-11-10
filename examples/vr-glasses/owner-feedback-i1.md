Owner changes for vr-glasses i1 (resumed on pipeline v135). They override earlier decisions.

**Glasses module: spec changes.**
1. **Accepted:**
   - the 4-layer eye-rim boards, for 100-ohm MIPI CSI-2 over an In1.Cu ground plane;
   - the 15-pin 0.3 mm FH35C-15S-0.3SHW(50) eye-camera connectors and cables;
   - local camera supplies and clock for the OVM6211 eye cameras.

   Keep them.
2. **Revert the `view` change** (view.up = [0,1,0], view.front = [0,0,1]) to the original axes, unless a gate needs it. If one does, write that gate and its message as the reason in `rea/spec_changes.yaml`.

**Glasses module: eye-rim boards are over-full. Move the support parts to the arms.**
- **Why:** each rim is 28 x 6.5 mm with 4 layers and now carries 42 parts. FreeRouting leaves nets unrouted on both rims. The left rim's PCB has not changed since 09:36 and the right rim's since 11:11.
- **Keep on each rim (left_rim U2xx, right_rim U3xx):**
  - the eye-camera FPC connector (J202/J302) and the link connector to the arm (J201/J301);
  - the IR LEDs and their driver MOSFET (Q201/Q301);
  - the eye-safety strobe limiter: the AND gate U207/U307 plus its RC parts;
  - the camera ESD and TVS parts next to J202/J302;
  - local 100 nF / 1 uF decoupling at the connector.
- **Move to the arm board on the same side** (left_arm for left_rim, right_arm for right_rim):
  - the LP5907 LDOs (U201/U202, U301/U302) and the TPS22919 load switch (U206/U306), with their capacitors and the RC delay parts;
  - the 24 MHz oscillator (Y201/Y301) and its series resistor;
  - the TCA9536 GPIO expander (U203/U303) and its pull-ups.
- **Re-wiring:**
  - Carry 2V8_AVDD, 1V8_DOVDD, 1V5_DVDD, XVCLK, XSHUTDN and STROBE to the rim over the rim-to-arm link cable. Add pins and grounds to that cable as needed, and update `cables[].pins` and both connectors.
  - XVCLK gets its source-series resistor at the arm end, with a ground next to it in the cable.
- **After the move:**
  - Re-place and re-route both rims. The router should finish them; draw the few leftovers by hand in KiCad.
  - Do not write your own router.

**Glasses module: other fixes.**
- Fix the left-arm GND / 12V_TETHER short.
- Re-route the internal cables for the new link cable pin counts.
- Fix every open review finding on every board.

**Puck module.**
- Finish the puck main-board layout: complete placement and routing, with DRC clean.
- Fix its open review findings.

**Working rules.**
- Work directly in `hardware/` and save after each fix batch. Only `hardware/` counts.
- The old scratch files in `.copperpilot/tmp` and `.copperpilot/notes` were archived: start from `hardware/`, the spec and the gate messages.
- kicad-cli is `/usr/bin/kicad-cli`.
- If a server tool fails, report the tool name and error verbatim, then carry on.

Keep everything else in the spec.
