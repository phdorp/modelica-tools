"""One PNG per failing time-series comparison, named in the assertion message."""

from __future__ import annotations

import io
import itertools
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mtools.internal import pytest_plugin
from mtools.internal.omc import workdir

PLOT_DIR_VARIABLE = "MTOOLS_PLOT_DIR"
NO_PLOTS_VARIABLE = "MTOOLS_NO_PLOTS"

#: Signals up to this length also show their samples as points.
_MAX_POINTS = 200
_COLORS = {
    "actual": "#257de0",
    "expected": "#f47230",
    "reference": "#f47230",
    "lower": "#f47230",
    "upper": "#00b894",
}
_MARKER_COLOR = "#d03b3b"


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
    directory = _directory()
    if directory is None:
        return message
    plot = build()
    path = _write(directory, _stem(plot.signal), _render(plot))
    return f"{message}\nplot: {path}"


def _directory() -> Path | None:
    """Where to save plots, or ``None`` when they are off or have no location."""
    if workdir.enabled(NO_PLOTS_VARIABLE):
        return None
    configured = os.environ.get(PLOT_DIR_VARIABLE)
    if configured:
        return (workdir.START_DIR / configured).absolute()
    base = pytest_plugin.base_temp()
    return None if base is None else base / "mtools-plots"


def _render(plot: SignalPlot) -> bytes:
    import matplotlib.style
    from matplotlib.figure import Figure

    actual = _floats(plot.actual)
    rows = np.arange(actual.size, dtype=float)
    time = None if plot.time is None else _floats(plot.time)
    if time is not None and not np.isfinite(time[plot.first]):
        time = None
    x = rows if time is None else time
    targets = {name: _floats(values) for name, values in plot.targets.items()}
    points = "." if actual.size <= _MAX_POINTS else "None"

    with matplotlib.style.context("default"):
        figure = Figure(figsize=(8, 4.5), layout="constrained")
        axes = figure.subplots()
        axes.plot(x, actual, label="actual", color=_COLORS["actual"], marker=points)
        for name, target in targets.items():
            color = _COLORS[name]
            axes.plot(x, target, label=name, color=color, marker=points, linestyle="--")
            if plot.atol is not None:
                margin = float(plot.atol) + float(plot.rtol) * np.abs(target)
                low = target if name == "upper" else target - margin
                high = target if name == "lower" else target + margin
                axes.fill_between(x, low, high, label=f"{name} tolerance", color=color, alpha=0.2, linewidth=0)
        label = "first difference" if plot.atol is None else "first violation"
        candidates = [values[plot.first] for values in (actual, *targets.values())]
        y = next((value for value in candidates if np.isfinite(value)), np.nan)
        axes.axvline(x[plot.first], color=_MARKER_COLOR, linewidth=1, linestyle=":")
        axes.plot([x[plot.first]], [y], "X", label=label, color=_MARKER_COLOR, markersize=10)

        title = plot.signal
        if plot.unit is not None:
            title += f" [{plot.unit}]"
        if plot.frame is not None:
            title += f", frame {plot.frame}"
        axes.set_title(title, parse_math=False)
        axes.set_xlabel("row index" if time is None else "time")
        axes.grid(alpha=0.3)
        axes.legend()

        buffer = io.BytesIO()
        figure.savefig(buffer, format="png")
    return buffer.getvalue()


def _floats(values: ArrayLike) -> NDArray[np.float64]:
    """``values`` as floats, with NaN wherever there is nothing to draw."""
    result = np.array(np.ma.getdata(values), dtype=float)
    result[np.ma.getmaskarray(values) | ~np.isfinite(result)] = np.nan
    return result


def _stem(signal: str) -> str:
    """``<test>-<signal>``, or ``<signal>`` outside a test, safe as a file name."""
    parts = [signal]
    current = os.environ.get("PYTEST_CURRENT_TEST")
    if current:  # "<file>::<test> (<phase>)"
        parts.insert(0, current.rsplit(" ", 1)[0].split("::", 1)[-1])
    return "-".join(re.sub(r"[^A-Za-z0-9_.-]+", "_", part)[:100] for part in parts)


def _write(directory: Path, stem: str, data: bytes) -> Path:
    """Create a new file for ``data``; a taken name gets ``-2``, ``-3``, ...

    Plain creation keeps the usual permissions, unlike ``mkstemp``'s 0600, so
    another user (e.g. a CI upload) can read the file.
    """
    directory.mkdir(parents=True, exist_ok=True)
    for number in itertools.count(1):
        path = directory / f"{stem}{'' if number == 1 else f'-{number}'}.png"
        try:
            file = path.open("xb")
        except FileExistsError:
            continue
        try:
            with file:
                file.write(data)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path
    raise AssertionError("unreachable")
