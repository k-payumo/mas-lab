"""mas.runtime.plugins.memory — compatibility shim.

Implementations have moved to ``mas.library.standard.plugins.memory``.
Install ``mas-library-standard`` and import from the new location.
"""

# Backward-compatibility re-export — do not add new code here.
from mas.library.standard.plugins.memory import *  # noqa: F401, F403
from mas.library.standard.plugins.memory import __all__  # noqa: F401

