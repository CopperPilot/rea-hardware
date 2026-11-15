Build the rev A power distribution board for humanoid-oss, an open-source 26-DOF humanoid (about 1.23 m, <= 31 kg).
The robot's spec is ~/Projects/humanoid-oss/SPEC.md; section 5 (power tree) and the "Owner decisions" table apply.
Do not copy any Unitree design; the reference images only show the class of robot.

What it does:
- Input from a 12S Li-ion pack: 44.4 V nominal, 50.4 V full, 36 V empty. Main fuse, main contactor (or high-side
  switch) with precharge, sized for about 210 A short-duration peaks (SPEC 5.1 design value; peak duration is still
  open, so state the assumption you use) and 5-6 A average.
- Regen bus clamp: clamp onset about 52 V, bus never above 55 V (actuators: RobStride, 60 V max). Brake chopper with an
  external resistor connector is the default.
- Four per-limb outputs (left leg, right leg, left arm + waist, right arm + head), each with an eFuse or fuse and
  current sensing, on connectors that carry actuator power and the CAN FD pair together.
- E-stop: a hardwired loop (onboard button + external connector). Sequence (owner decision): on e-stop, signal the
  motion computer to damp every joint at once, then open the main contactor after a fixed delay set by hardware
  (1-2 s, adjustable by a resistor), so the cut happens even if software hangs.
- Rails: 24 V (>= 72 W accessory port plus Jetson-class compute), 12 V (motion computer, cameras, Ethernet switch, fans),
  5 V (IMU, logic, USB). Size from SPEC §8/§9 where known; leave headroom where the loads are still open.
- BMS: connector for an external 12S BMS with telemetry (CAN or UART) to the motion computer; pack voltage and current
  sensing on board.
- Telemetry to the motion computer over CAN FD: bus voltage, per-limb currents, temperatures, e-stop state.

It mounts bare inside the torso (conformal coat, standoffs, no enclosure). Fabricated and assembled at JLCPCB with
in-stock LCSC parts where possible; high-current parts (contactor, fuse, bus bars, connectors) may be bought
separately if they have datasheets and STEP models.
