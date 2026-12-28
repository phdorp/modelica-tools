"""One PNG per failing time-series comparison, named in the assertion message."""

from __future__ import annotations

import io
import itertools
import os
import re
import textwrap
import warnings
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray

from mtools.internal import pytest_plugin
from mtools.internal.omc import workdir

if TYPE_CHECKING:
    from matplotlib.axes import Axes

PLOT_DIR_VARIABLE = "MTOOLS_PLOT_DIR"
NO_PLOTS_VARIABLE = "MTOOLS_NO_PLOTS"

#: Signals up to this length also show their samples as points.
_MAX_POINTS = 200
#: Longer signals are thinned to a few real samples per bin, see ``_drawn_rows``.
#: ``_BINS`` is the number of steps in rows and, on top, in x.
_MAX_ROWS = 10_000
_BINS = 1_000
#: A plot that fails with values beyond this is reported as too large to draw.
#: Matplotlib fails from about 7e307, depending on the spread of the values.
_LARGE = 1e307
#: Longer reasons in a ``no plot:`` note are cut.
_MAX_REASON = 200
#: A title wraps after this many characters and is cut after this many lines.
_TITLE_WIDTH = 45
_TITLE_LINES = 8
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
    """Save the plot ``build`` describes and return ``message`` naming the file.

    With ``MTOOLS_NO_PLOTS`` or without a location, ``message`` is returned as
    is and ``build`` is not called. An exception from ``build``, drawing or
    saving becomes a ``no plot:`` note, so it never replaces the failure.
    """
    try:
        directory = _directory()
        if directory is None:
            return message
        plot = build()
        path = _write(directory / _module(), _stem(plot.signal), _render(plot))
    except Exception as error:
        reason = " ".join(f"{type(error).__name__}: {error}".split())
        return f"{message}\nno plot: {reason[:_MAX_REASON]}"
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
    """Draw ``plot`` as PNG, independent of the user's rcParams and warning filters."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from matplotlib import style
        from matplotlib.figure import Figure

        with style.context("default"):
            figure = Figure(figsize=(8, 4.5), layout="constrained")
            buffer = io.BytesIO()
            try:
                _draw(figure.subplots(), plot)
                figure.savefig(buffer, format="png")
            except (ArithmeticError, ValueError) as error:
                if _is_large(plot):
                    raise ValueError(f"values beyond {_LARGE:g} in magnitude are too large to draw") from error
                raise
    return buffer.getvalue()


def _is_large(plot: SignalPlot) -> bool:
    """Whether a value, a time or a band edge of ``plot`` lies beyond ``_LARGE``."""
    edges = [_floats("actual", plot.actual)]
    if plot.time is not None:
        edges.append(_floats("time", plot.time))
    for name, values in plot.targets.items():
        target = _floats(name, values)
        edges.append(np.abs(target) + (0 if plot.atol is None else _margin(plot, target)))
    return any(bool((np.abs(values) > _LARGE).any()) for values in edges)


def _margin(plot: SignalPlot, target: NDArray[np.float64]) -> NDArray[np.float64]:
    """The half width of the tolerance band of ``plot`` around ``target``."""
    assert plot.atol is not None, "exact comparisons have no band"
    return float(plot.atol) + float(plot.rtol) * np.abs(target)


def _draw(axes: Axes, plot: SignalPlot) -> None:
    actual = _floats("actual", plot.actual)
    rows = np.arange(actual.size, dtype=float)
    time = None if plot.time is None else _floats("time", plot.time)
    if time is not None and not np.isfinite(time[plot.first]):
        time = None
    x = rows if time is None else time
    targets = {name: _floats(name, values) for name, values in plot.targets.items()}
    if not any(np.isfinite(values).any() for values in (actual, *targets.values())):
        raise ValueError("no finite value to draw")
    points = "." if actual.size <= _MAX_POINTS else "None"
    bands = _bands(plot, x, targets)
    first = plot.first
    if actual.size > _MAX_ROWS:
        kept = _drawn_rows((x, actual, *targets.values()), first)
        x, actual = x[kept], actual[kept]
        targets = {name: values[kept] for name, values in targets.items()}
        bands = {name: (low[kept], high[kept], lone[kept]) for name, (low, high, lone) in bands.items()}
        first = int(np.searchsorted(kept, first))

    axes.plot(x, actual, label="actual", color=_COLORS["actual"], marker=points)
    for name, target in targets.items():
        color = _COLORS[name]
        axes.plot(x, target, label=name, color=color, marker=points, linestyle="--")
        if name in bands:
            low, high, lone = bands[name]
            axes.fill_between(x, low, high, label=f"{name} tolerance", color=color, alpha=0.2, linewidth=0)
            if lone.any():
                axes.vlines(x[lone], low[lone], high[lone], color=color, alpha=0.4, linewidth=6, capstyle="butt")
    label = "first difference" if plot.atol is None else "first violation"
    candidates = [values[first] for values in (actual, *targets.values())]
    y = next((value for value in candidates if np.isfinite(value)), np.nan)
    axes.axvline(x[first], color=_MARKER_COLOR, linewidth=1, linestyle=":")
    axes.plot([x[first]], [y], "X", label=label, color=_MARKER_COLOR, markersize=10)

    axes.set_title(_title(plot), parse_math=False, fontsize="small")
    axes.set_xlabel("row index" if time is None else "time")
    axes.grid(alpha=0.3)
    axes.legend(loc="upper left", bbox_to_anchor=(1, 1))


def _bands(
    plot: SignalPlot, x: NDArray[np.float64], targets: Mapping[str, NDArray[np.float64]]
) -> dict[str, tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.bool_]]]:
    """``(low, high, lone)`` of the tolerance band of each target; none if exact."""
    if plot.atol is None:
        return {}
    bands = {}
    for name, target in targets.items():
        margin = _margin(plot, target)
        low = target if name == "upper" else target - margin
        high = target if name == "lower" else target + margin
        # Judged on every row: thinning leaves samples without neighbours.
        bands[name] = (low, high, _lone_samples(x, low, high))
    return bands


def _title(plot: SignalPlot) -> str:
    """The signal with its unit and frame, wrapped to stay inside the figure."""
    title = plot.signal
    if plot.unit is not None:
        title += f" [{plot.unit}]"
    if plot.frame is not None:
        title += f", frame {plot.frame}"
    return textwrap.fill(title, _TITLE_WIDTH, max_lines=_TITLE_LINES, placeholder=" ...")


def _drawn_rows(series: tuple[NDArray[np.float64], ...], first: int) -> NDArray[np.intp]:
    """The sorted rows to draw of a long signal; ``series`` are x and the values.

    Bins end at equal steps of rows and, unless x goes back, at equal steps of
    x, so that a part with few rows on a long stretch of x keeps its shape.
    Of each bin: its first and last row and, per series, the rows of the minimum,
    of the maximum and of one gap. Also the first violation and its neighbours.
    """
    size = series[0].size
    kept = [np.array([first - 1, first, first + 1]).clip(0, size - 1)]
    edges = np.linspace(0, size, _BINS + 1, dtype=np.intp)
    x = series[0]
    finite = np.flatnonzero(np.isfinite(x))
    if finite.size and (np.diff(x[finite]) >= 0).all():
        steps = np.linspace(x[finite[0]], x[finite[-1]], _BINS + 1)
        # Clipped: the steps of a span that overflows are not numbers.
        edges = np.concatenate([edges, finite[np.searchsorted(x[finite], steps).clip(0, finite.size - 1)]])
    for start, stop in itertools.pairwise(np.unique(edges)):
        rows = [start, stop - 1]
        for values in series:
            part = values[start:stop]
            gaps = np.isnan(part)
            if gaps.any():
                rows.append(start + np.argmax(gaps))
            if not gaps.all():
                rows += [start + np.nanargmin(part), start + np.nanargmax(part)]
        kept.append(np.array(rows))
    return np.unique(np.concatenate(kept))


def _lone_samples(
    x: NDArray[np.float64], low: NDArray[np.float64], high: NDArray[np.float64]
) -> NDArray[np.bool_]:
    """The rows where the band has no width: no neighbouring band sample at another x.

    That includes each value strictly between the first and last of three or
    more values at one instant, whose tolerance would otherwise be invisible.
    """
    # A repeated row, such as OpenModelica's final one, adds nothing to the band.
    rows = np.column_stack((x, low, high))
    kept = np.ones(len(rows), dtype=bool)
    kept[1:] = (rows[1:] != rows[:-1]).any(axis=1)
    x, low, high = rows[kept].T
    drawable = np.isfinite(x) & np.isfinite(low) & np.isfinite(high)
    joined = drawable[:-1] & drawable[1:] & (x[:-1] != x[1:])
    lone = drawable.copy()
    lone[:-1] &= ~joined
    lone[1:] &= ~joined
    result = np.zeros(len(rows), dtype=bool)
    result[np.flatnonzero(kept)[lone]] = True
    return result


def _floats(label: str, values: ArrayLike) -> NDArray[np.float64]:
    """``values`` as floats, with NaN wherever there is nothing to draw.

    Raises for data that is not one-dimensional or not real numbers.
    """
    data = np.asarray(np.ma.getdata(values))
    if data.ndim != 1:
        raise ValueError(f"{label} is not one-dimensional")
    masked = np.ma.getmaskarray(np.ma.asanyarray(values))
    if data.dtype.kind == "O":
        # A masked slot can hold anything, so it isn't converted.
        result = np.array(
            [np.nan if hidden else _float(label, value) for value, hidden in zip(data, masked, strict=True)],
            dtype=float,
        )
    elif data.dtype.kind in "biuf":
        result = data.astype(float)
    else:
        raise TypeError(f"{label} is not real numbers but {data.dtype}")
    result[masked | ~np.isfinite(result)] = np.nan
    return result


def _float(label: str, value: Any) -> float:
    """One element of an object array; NaN when it is missing."""
    if value is None or value is pd.NA or value is pd.NaT:
        return np.nan
    # float() would parse text and accept NumPy's complex numbers.
    if isinstance(value, (str, bytes, complex, np.complexfloating, np.datetime64, np.timedelta64)):
        raise TypeError(f"{label} holds {type(value).__name__} values, not real numbers")
    return float(value)


def _stem(signal: str) -> str:
    """``<test>-<signal>``, or ``<signal>`` outside a test, safe as a file name."""
    node = _current_test()
    parts = [node.split("::", 1)[-1], signal] if node else [signal]
    return "-".join(map(_safe, parts))


def _module() -> str:
    """The test file's name without its suffix, or ``""`` outside a test."""
    return _safe(Path(_current_test().split("::", 1)[0]).stem)


def _current_test() -> str:
    """``<file>::<test>`` of the running pytest test, or ``""``."""
    # pytest sets "<file>::<test> (<phase>)".
    return os.environ.get("PYTEST_CURRENT_TEST", "").rsplit(" ", 1)[0]


def _safe(name: str) -> str:
    """``name`` as part of a file name."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:100]


def _write(directory: Path, stem: str, data: bytes) -> Path:
    """Create a new file for ``data``; a taken name gets ``-2``, ``-3``, ...

    Plain creation keeps the usual permissions, unlike ``mkstemp``'s 0600, so
    another user (e.g. a CI upload) can read the file.
    """
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{stem}.png"
    for number in itertools.count(2):
        try:
            file = path.open("xb")
            break
        except FileExistsError:
            path = directory / f"{stem}-{number}.png"
    try:
        with file:
            file.write(data)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path
