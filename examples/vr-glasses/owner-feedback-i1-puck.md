Owner changes for vr-glasses i1 (12 Nov). They override earlier decisions. Keep everything the earlier owner lists
asked for unless this list changes it.

**Puck module: make it look like the reference.** The judge passed the puck at 8/10, but the build is a squared-off
black box with a recessed window on top; the reference (inputs, the photo with the glasses above the puck) is a
rounded pill.
1. **Shape:** a rounded pill/stadium body in plan view with fully rounded ends and softly rounded top and bottom
   edges, like the reference, not a box with small corner fillets. Keep the battery and boards inside it.
2. **Clip plate:** a raised, thin rounded-rectangle clip plate standing proud of the top face, centred, as in the
   reference (a separate part on short standoffs or a spring clip, not a recessed window).
3. **Speaker grille:** a perforated grille that wraps one rounded end, with the speaker behind it.
4. **SIM tray:** a flush pin-eject SIM tray on the long side, with its eject pinhole, using a bought tray-type SIM
   connector with a published drawing and STEP model.
5. **Ports:** no board edge or green PCB may show through any port opening; each port shows only the connector's
   mouth, flush with a closed opening.
6. **Cable:** the tether leaves from the end opposite the grille, as in the reference.

**Glasses module: close the judge's findings (fidelity 3/10).**
1. **R4, display bridges:** the glasses receive DisplayPort/eDP and drive MIPI-DSI panels. Use the Lontium
   LT7911UXC (DP/eDP to MIPI-DSI) that the spec requires. The SN65DSI86 bridges convert the other way
   (DSI to eDP) and must go.
2. **R8, tether connector:** use the 60-pin I-PEX CABLINE-CA II PLUS 20790-060E-02 micro-coax receptacle the spec
   names (not the 25-pin FH35C), with its mouth facing out the rear tip of the arm.
3. **R3, IPD:** separate left and right eyepiece carriages that slide on a rail for IPD adjustment; not one fused
   face-surround part.
4. **Hand-tracking camera (F3):** under the nose bridge, pointing down and forward, as in the spec.
5. **Volume buttons (F7, F8):** each button cap sits on its switch's plunger axis (SW501, SW502) and touches it.
6. **Film:** the cable-connector blocks that appear in mid-air outside the right wall at 32-33 s, and the cables
   through the shell, must go: animate connectors with their boards, cables routed inside.
7. **Look:** the visor is a curved, wraparound dark lens like the reference, not a flat rectangular box; arms are
   slim and curved; no circuit board is visible from outside.
