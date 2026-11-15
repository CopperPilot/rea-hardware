"""Moved to :mod:`rea_hardware.machine.gearing.iso6336` (shared by the vehicle and the robot).

This module is an alias of the shared one (the same module object), so existing imports, attribute access and
monkeypatching keep working.
"""

import sys

from ...machine.gearing import iso6336 as _shared

sys.modules[__name__] = _shared
