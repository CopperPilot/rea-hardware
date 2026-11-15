"""rea_hardware.robot: humanoid-oss model, simulation and Tier 0 test gates (docs/robot.md).

    data/humanoid_oss.yaml   robot description (SPEC numbers with C / P / I / U tags)
    description.py           YAML -> joints, links, actuators, mass items
    mjcf.py                  description -> MuJoCo MJCF
    controller.py            Controller protocol + JointCommand (MIT law), the interface scenarios call
    sim.py                   MuJoCo backend: actuator envelopes, ankle linkage, run log      (needs mujoco)
    stand.py                 quasi-static stand controller for tilt / push                   (needs mujoco)
    log.py                   run-log schema shared by sim and hardware
    metrics.py               metrics computed from a run log only
    data/scenarios/          Tier 0 scenario YAML (T0.1-T0.8; T0.3, T0.6-T0.8 stubs)
    tier0.py                 runners + scorecard                                             (needs mujoco)

    rea-hw robot tier0 [--variant rs03|rs04]   -> build/robot/scorecard.json + scorecard.md
"""
