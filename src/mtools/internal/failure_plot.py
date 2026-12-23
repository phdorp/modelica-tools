"""One PNG per failing time-series comparison, named in the assertion message."""

from __future__ import annotations

import io
import itertools
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from numpy.typing import ArrayLike

PLOT_DIR_VARIABLE = "MTOOLS_PLOT_DIR"


@dataclass(frozen=True)
class SignalPlot:
    """What to draw for one failing comparison of ``signal``.

    ``targets`` maps ``"expected"``, ``"lower"``, ``"upper"`` or ``"reference"``
    to values aligned with ``actual``; either may be a masked array. Without
    ``time`` the x-axis is the row index. ``first`` is the position of the first
    violation. ``atol=None`` marks an exact comparison, which has no band.
    """

    signal: str
    actual: ArrayLike
    time: ArrayLike | None
    targets: Mapping[str, ArrayLike]
    first: int
    atol: float | None = None
    rtol: float = 0.0
    unit: str | None = None
    frame: str | None = None


def with_plot(message: str, build: Callable[[], SignalPlot]) -> str:
    """Save the plot ``build`` describes and return ``message`` naming the file."""
    configured = os.environ.get(PLOT_DIR_VARIABLE)
    if not configured:
        return message
    path = _write(Path(configured).absolute(), "plot", _render(build()))
    return f"{message}\nplot: {path}"


def _render(plot: SignalPlot) -> bytes:
    from matplotlib.figure import Figure

    figure = Figure()
    figure.subplots().plot(plot.actual)
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png")
    return buffer.getvalue()


def _write(directory: Path, stem: str, data: bytes) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{stem}.png"
    path.write_bytes(data)
    return path
