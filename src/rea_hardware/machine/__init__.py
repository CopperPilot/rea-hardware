"""rea_hardware.machine: pieces every simulated machine needs, shared by vehicle/ (the e-scooter) and robot/
(humanoid-oss). See docs/machine-core.md for what moved here and what stays machine-specific.

    mass.py        mass-budget items (mass, range, CoM, inertia), inertia primitives, roll-ups
    gearing/       ISO 6336 gear load capacity, ISO 281 bearing life
    actuator.py    bought-in actuator torque-speed envelope on a DC bus
    metrics.py     metrics.json writing and time-series helpers
    scorecard.py   score rows, pass criteria, trial statistics, test results, scorecards
    runlog.py      one run-log format (sim and hardware) + log schemas
    scenario.py    YAML test scenarios (the same file drives sim and hardware runs)
"""
