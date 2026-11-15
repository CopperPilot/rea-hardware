Build the rev A joint-bus and I/O board for humanoid-oss, an open-source 26-DOF humanoid. Spec:
~/Projects/humanoid-oss/SPEC.md, sections 7 (comms) and 8 (sensors), and the "Owner decisions" table.
Do not copy any Unitree design.

What it does:
- Four CAN FD channels for the 26 actuators (SPEC §7 bus plan: left leg 6, right leg 6, left arm + waist 7, right arm +
  head 7), 1 kHz control loop target. Use CAN FD transceivers rated for the 12S environment, with ESD protection,
  switchable 120 ohm termination and per-channel connectors matching the power board's limb outputs.
- A real-time MCU (or an interface to a compute module) that runs the 1 kHz joint loop: >= 4 CAN FD controllers,
  Ethernet to the main compute. Pick the part with the CAN FD count and real-time headroom in mind and explain it.
- Two IMUs (pelvis on this board; a connector for the torso IMU), with a clean mechanical reference (mounting holes
  defining the IMU frame).
- E-stop: input from the power board's loop; the board commands damping on every joint immediately (owner decision:
  damp, then the power board cuts after a fixed delay).
- Foot sensors: a bus to two foot boards (3+ load cells per foot), powered and read from here.
- Power: 12 V and 5 V from the power board.

It mounts bare inside the robot (conformal coat, standoffs). JLCPCB fab and assembly with in-stock LCSC parts.
