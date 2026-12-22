"""Zero the event-indicator buffer before FMPy asks an FMU for its event indicators.

OpenModelica 1.27.2's Cpp-target FMU export declares more event indicators than it writes:
``fmi2GetEventIndicators`` never sets the slot reserved for ``sample()`` and may negate it.
FMPy passes CVODE's root buffers, which start as uninitialised heap memory, so in some
processes CVODE sees a fake root on almost every step and the same FMU gives a different
output grid and accuracy from run to run.

FMI 2.0 requires ``fmi2GetEventIndicators`` to set all values, so zeroing the buffer first
changes nothing for a conforming FMU. FMI 3.0 Model Exchange FMUs get the same guard
(``fmi3GetEventIndicators``), so a given FMU that leaves an indicator unwritten runs
deterministically too. Drop this guard once OpenModelica fixes the export.
"""

from __future__ import annotations

import ctypes
import functools
from typing import Any

_INSTALLED_MARK = "_mtools_indicator_guard"


def install() -> None:
    """Wrap ``getEventIndicators`` of ``fmpy.fmi2.FMU2Model`` and ``fmpy.fmi3.FMU3Model`` to zero
    the buffer first; idempotent."""
    from fmpy.fmi2 import FMU2Model
    from fmpy.fmi3 import FMU3Model

    for model_class in (FMU2Model, FMU3Model):
        _wrap(model_class)


def _wrap(model_class: Any) -> None:
    """Wrap ``model_class.getEventIndicators(self, buffer, size)`` unless it is wrapped already."""
    original = model_class.getEventIndicators
    if getattr(original, _INSTALLED_MARK, False):
        return

    @functools.wraps(original)
    def get_event_indicators(self: Any, z: Any, nz: int) -> Any:
        ctypes.memset(z, 0, nz * ctypes.sizeof(ctypes.c_double))
        return original(self, z, nz)

    setattr(get_event_indicators, _INSTALLED_MARK, True)
    model_class.getEventIndicators = get_event_indicators
