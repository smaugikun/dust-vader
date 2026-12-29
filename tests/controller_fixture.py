"""Load controller types for offline tests without SDL taking over the process."""

import sys
from unittest.mock import Mock

# Restore only the two affected modules. Restoring all of sys.modules forces
# NumPy and other native extensions to initialize twice in some test orders.
_previous = {key: sys.modules.get(key) for key in ("sdl3", "drive")}
try:
    sys.modules["sdl3"] = Mock()
    import drive  # noqa: F401
    from drive import HUNT, STATUS_IDLE, STATUSES_GOING_HOME, Driver  # noqa: F401
finally:
    for key, module in _previous.items():
        if module is None:
            sys.modules.pop(key, None)
        else:
            sys.modules[key] = module
