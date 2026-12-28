"""Failure plots of the time-series assertions, observed through the public assertions.

Some tests call ``with_plot`` directly, for inputs the assertions don't pass on.
"""

import ast
import os
import subprocess
import sys
import textwrap
import types
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np
import pandas as pd
import pytest
from _pytest.config import _iter_rewritable_modules
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure

from mtools import testing
from mtools.internal.failure_plot import SignalPlot, with_plot

pytest_plugins = ["pytester"]


@pytest.fixture(autouse=True)
def plots_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo the suite-wide switch, and keep an inherited plot directory out."""
    monkeypatch.delenv("MTOOLS_NO_PLOTS", raising=False)
    monkeypatch.delenv("MTOOLS_PLOT_DIR", raising=False)


@pytest.fixture
def plot_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Where this module's tests save their plots."""
    monkeypatch.setenv("MTOOLS_PLOT_DIR", str(tmp_path / "plots"))
    return tmp_path / "plots" / "test_failure_plots"


@pytest.fixture
def drawn(monkeypatch: pytest.MonkeyPatch) -> list[Figure]:
    """Record every figure that gets saved."""
    figures: list[Figure] = []
    savefig = Figure.savefig

    def record(figure: Figure, *args: Any, **kwargs: Any) -> None:
        figures.append(figure)
        savefig(figure, *args, **kwargs)

    monkeypatch.setattr(Figure, "savefig", record)
    return figures


def _lines(axes: Axes) -> dict[str, tuple[list[float], list[float]]]:
    """The labelled lines of ``axes`` as ``label: (x, y)``."""
    return {
        str(line.get_label()): (
            np.asarray(line.get_xdata(), dtype=float).tolist(),
            np.asarray(line.get_ydata(), dtype=float).tolist(),
        )
        for line in axes.lines
        if not str(line.get_label()).startswith("_")
    }


def _bands(axes: Axes) -> dict[str, tuple[list[float], list[float]]]:
    """The tolerance bands of ``axes`` as ``label: (lower edge, upper edge)`` per x."""
    bands = {}
    for collection in axes.collections:
        if isinstance(collection, LineCollection):  # the bar of a lone sample
            continue
        vertices = np.concatenate([np.asarray(path.vertices) for path in collection.get_paths()])
        edges = [vertices[vertices[:, 0] == x, 1] for x in np.unique(vertices[:, 0])]
        bands[str(collection.get_label())] = (
            [float(edge.min()) for edge in edges],
            [float(edge.max()) for edge in edges],
        )
    return bands


def _vertical_lines(axes: Axes) -> list[list[float]]:
    return [
        np.asarray(line.get_xdata(), dtype=float).tolist()
        for line in axes.lines
        if str(line.get_label()).startswith("_")
    ]


def _fail(signal: str = "x", actual=(0.0, 2.0, 3.0), time=(0.0, 0.5, 1.0), **kwargs) -> str:
    """Run a failing ``assert_signal`` and return its message."""
    if not kwargs.keys() & {"expected", "lower", "upper"}:
        kwargs["expected"] = 0.0
    arguments = {"atol": 0.1, "rtol": 0.0, "tolerance_level": "solver-limited", **kwargs}
    with pytest.raises(AssertionError) as error:
        testing.assert_signal(signal, actual, time, **arguments)
    return str(error.value)


_OLD_MESSAGE = "'x' failed at time=0.5, actual=2.0, expected=0.0, tolerance_level=solver-limited"


def test_failure_saves_one_png_and_names_it_in_the_message(plot_dir: Path) -> None:
    message = _fail()
    [png] = plot_dir.iterdir()
    assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert png.read_bytes().endswith(b"IEND\xaeB`\x82")
    assert message == f"{_OLD_MESSAGE}\nplot: {png}"


_LOW = [-11.5, -22.5, -33.5]
_ARRAY = [-10.0, -20.0, -30.0]


@pytest.mark.parametrize(
    "actual, targets, lines, bands",
    [
        pytest.param(
            [-10.0, -13.0, -10.0],
            {"expected": -10.0},
            {"expected": [-10.0] * 3},
            {"expected tolerance": ([-11.5] * 3, [-8.5] * 3)},
            id="expected-scalar",
        ),
        pytest.param(
            [-10.0, -25.0, -30.0],
            {"expected": _ARRAY},
            {"expected": _ARRAY},
            {"expected tolerance": (_LOW, [-8.5, -17.5, -26.5])},
            id="expected-array",
        ),
        pytest.param(
            [0.0, -13.0, 0.0],
            {"lower": -10.0},
            {"lower": [-10.0] * 3},
            {"lower tolerance": ([-11.5] * 3, [-10.0] * 3)},
            id="lower-scalar",
        ),
        pytest.param(
            [0.0, -25.0, 0.0],
            {"lower": _ARRAY},
            {"lower": _ARRAY},
            {"lower tolerance": (_LOW, _ARRAY)},
            id="lower-array",
        ),
        pytest.param(
            [-20.0, -5.0, -20.0],
            {"upper": -10.0},
            {"upper": [-10.0] * 3},
            {"upper tolerance": ([-10.0] * 3, [-8.5] * 3)},
            id="upper-scalar",
        ),
        pytest.param(
            [0.0, 25.0, 0.0],
            {"upper": [10.0, 20.0, 30.0]},
            {"upper": [10.0, 20.0, 30.0]},
            {"upper tolerance": ([10.0, 20.0, 30.0], [11.5, 22.5, 33.5])},
            id="upper-array",
        ),
        pytest.param(
            [0.0, 30.0, 0.0],
            {"lower": -10.0, "upper": 20.0},
            {"lower": [-10.0] * 3, "upper": [20.0] * 3},
            {
                "lower tolerance": ([-11.5] * 3, [-10.0] * 3),
                "upper tolerance": ([20.0] * 3, [22.5] * 3),
            },
            id="both-scalar",
        ),
        pytest.param(
            [0.0, 25.0, 0.0],
            {"lower": _ARRAY, "upper": [10.0, 20.0, 30.0]},
            {"lower": _ARRAY, "upper": [10.0, 20.0, 30.0]},
            {
                "lower tolerance": (_LOW, _ARRAY),
                "upper tolerance": ([10.0, 20.0, 30.0], [11.5, 22.5, 33.5]),
            },
            id="both-array",
        ),
    ],
)
def test_plot_shows_signal_targets_bands_and_first_violation(
    plot_dir: Path,
    drawn: list[Figure],
    actual: list[float],
    targets: dict[str, Any],
    lines: dict[str, list[float]],
    bands: dict[str, tuple[list[float], list[float]]],
) -> None:
    time = [0.0, 1.0, 2.0]
    _fail("x", actual, time, atol=0.5, rtol=0.1, unit="m", frame="world", **targets)

    [axes] = drawn[0].axes
    assert _lines(axes) == {
        "actual": (time, actual),
        **{name: (time, values) for name, values in lines.items()},
        "first violation": ([1.0], [actual[1]]),
    }
    assert _bands(axes) == bands
    assert _vertical_lines(axes) == [[1.0, 1.0]]
    assert axes.get_title() == "x [m], frame world"
    assert axes.get_xlabel() == "time"
    assert axes.get_legend() is not None


def _pixels(figure: Figure) -> np.ndarray:
    canvas = FigureCanvasAgg(figure)
    canvas.draw()
    return np.array(canvas.buffer_rgba())


@pytest.mark.parametrize(
    "time, reference, sample",
    [
        pytest.param([0.0], [0.0], 0, id="one-sample"),
        pytest.param([1.0, 1.0], [0.0, 0.0], 1, id="equal-x"),
        pytest.param([0.0, 1.0, 2.0], [np.nan, 0.0, np.nan], 1, id="between-gaps"),
    ],
)
def test_the_band_of_a_sample_without_neighbours_is_visible(
    plot_dir: Path, drawn: list[Figure], time: list[float], reference: list[float], sample: int
) -> None:
    actual = [2.0] * len(time)
    with_plot("failed", lambda: SignalPlot("x", actual, time, {"reference": reference}, 0, atol=0.5))
    figure = drawn[0]
    [axes] = figure.axes

    shown = _pixels(figure)
    for collection in axes.collections:
        collection.set_visible(False)
    hidden = _pixels(figure)

    # Around a point of the band that no line or marker of the target covers.
    column, row = axes.transData.transform((time[sample], 0.35)).round().astype(int)
    window = (slice(shown.shape[0] - row - 3, shown.shape[0] - row + 3), slice(column - 3, column + 4))
    assert (shown[window] != hidden[window]).any()
    # The band ends at the tolerance, 0.5.
    top = shown.shape[0] - int(axes.transData.transform((time[sample], 0.5))[1])
    above = (slice(top - 8, top - 2), window[1])
    np.testing.assert_array_equal(shown[above], hidden[above])


def test_an_ordinary_band_is_visible_and_ends_at_the_tolerance(plot_dir: Path, drawn: list[Figure]) -> None:
    """An edge would widen it, so that a violation just past the limit looks inside."""
    _fail()
    figure = drawn[0]
    [axes] = figure.axes
    [band] = axes.collections
    assert np.asarray(band.get_linewidth()).tolist() == [0.0]
    shown = _pixels(figure)
    band.set_visible(False)
    # Inside the band, away from the lines of the signal and the target.
    column, row = axes.transData.transform((0.75, 0.05)).round().astype(int)
    assert (shown[shown.shape[0] - row, column] != _pixels(figure)[shown.shape[0] - row, column]).any()


def test_a_tolerance_of_zero_marks_the_first_violation(plot_dir: Path, drawn: list[Figure]) -> None:
    """Only the exact comparisons, which have no tolerance, mark a first difference."""
    _fail(atol=0)
    assert list(_lines(drawn[0].axes[0])) == ["actual", "expected", "first violation"]


def test_a_masked_time_or_target_is_missing_in_the_plot(plot_dir: Path, drawn: list[Figure]) -> None:
    time = np.ma.masked_array([0.0, 1.0, 2.0], mask=[False, False, True])
    expected = np.ma.masked_array([7.0, 1.0, 1.0], mask=[True, False, False])
    _fail(actual=[1.0, 9.0, 1.0], time=time, expected=expected)
    lines = _lines(drawn[0].axes[0])
    np.testing.assert_array_equal(lines["actual"][0], [0.0, 1.0, np.nan])
    np.testing.assert_array_equal(lines["expected"][1], [np.nan, 1.0, 1.0])


@pytest.mark.parametrize(
    "time, expected, bars",
    [
        # OpenModelica writes the final row of every result twice.
        pytest.param([0.0, 0.0, 1.0, 2.0, 2.0], [0.0] * 5, False, id="repeated-ends"),
        pytest.param([1.0, 1.0, 1.0], [0.0] * 3, True, id="only-identical-rows"),
        pytest.param([0.0, 1.0, 1.0, 2.0], [0.0, 0.0, 0.5, 0.5], False, id="event"),
    ],
)
def test_repeated_rows_alone_call_for_a_bar_only_without_other_samples(
    plot_dir: Path, drawn: list[Figure], time: list[float], expected: list[float], bars: bool
) -> None:
    _fail("x", [1.0] * len(time), time, expected=expected)
    collections = drawn[0].axes[0].collections
    assert any(isinstance(collection, LineCollection) for collection in collections) is bars


@pytest.mark.parametrize("count, marker", [(1, "."), (200, "."), (201, "None")])
def test_short_signals_show_their_samples_as_points(
    plot_dir: Path, drawn: list[Figure], count: int, marker: str
) -> None:
    _fail("x", [1.0] * count, list(range(count)))
    lines = {line.get_label(): line for line in drawn[0].axes[0].lines}
    assert [lines[name].get_marker() for name in ("actual", "expected")] == [marker, marker]


@pytest.mark.parametrize("count", [3, 1001])
def test_the_legend_lies_beside_the_axes_and_inside_the_figure(
    plot_dir: Path, drawn: list[Figure], count: int
) -> None:
    """Inside the axes it can cover the first violation."""
    _fail("x", [1.0] * count, list(range(count)), expected=None, lower=0.0, upper=0.5)
    figure = drawn[0]
    FigureCanvasAgg(figure).draw()
    [axes] = figure.axes
    legend: Any = axes.get_legend()

    box = legend.get_window_extent()
    assert not box.overlaps(axes.get_window_extent())
    assert figure.bbox.x0 <= box.x0 and box.x1 <= figure.bbox.x1
    assert figure.bbox.y0 <= box.y0 and box.y1 <= figure.bbox.y1


@pytest.mark.parametrize("configured", [True, False])
def test_no_plots_variable_leaves_the_message_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drawn: list[Figure], configured: bool
) -> None:
    monkeypatch.setenv("MTOOLS_NO_PLOTS", "1")
    if configured:
        monkeypatch.setenv("MTOOLS_PLOT_DIR", str(tmp_path / "plots"))
    assert _fail() == _OLD_MESSAGE
    assert not drawn
    assert not (tmp_path / "plots").exists()


_SCRIPT = textwrap.dedent(
    """\
    import os
    from mtools import testing

    os.makedirs("elsewhere", exist_ok=True)
    os.chdir("elsewhere")
    try:
        testing.assert_signal("x", [1.0], [0.0], expected=0.0, atol=0, rtol=0, tolerance_level="exact")
    except AssertionError as error:
        print(error)
    """
)


def _run_script(cwd: Path, environment: dict[str, str]) -> list[str]:
    """Run ``_SCRIPT`` outside pytest and return the lines of the failure message."""
    env = {key: value for key, value in os.environ.items() if key != "PYTEST_CURRENT_TEST"}
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=cwd, env=env | environment, capture_output=True, text=True, check=True,
    )
    return result.stdout.splitlines()


def test_relative_plot_dir_resolves_against_the_start_directory(tmp_path: Path) -> None:
    lines = _run_script(tmp_path, {"MTOOLS_PLOT_DIR": "plots"})
    [png] = (tmp_path / "plots").iterdir()
    assert lines[1] == f"plot: {png}"


def test_outside_pytest_nothing_is_saved_without_a_plot_dir(tmp_path: Path) -> None:
    lines = _run_script(tmp_path, {})
    assert lines == ["'x' failed at time=0.0, actual=1.0, expected=0.0, tolerance_level=exact"]
    assert not list(tmp_path.rglob("*.png"))


_FAILING_TEST = textwrap.dedent(
    """\
    import pytest
    from mtools import testing


    def test_fails():
        with pytest.raises(AssertionError, match="x"):
            testing.assert_signal("x", [1.0], [0.0], expected=0.0, atol=0, rtol=0, tolerance_level="exact")
    """
)


@pytest.mark.parametrize("workers, where", [((), ""), (("-n", "2"), "popen-gw*")])
def test_default_location_is_below_the_base_temporary_directory(
    pytester: pytest.Pytester, workers: tuple[str, ...], where: str
) -> None:
    pytester.makepyfile(_FAILING_TEST)
    base = pytester.path / "base"
    pytester.runpytest_subprocess(f"--basetemp={base}", *workers).assert_outcomes(passed=1)
    [png] = base.rglob("*.png")
    assert png.parent.parent.name == "mtools-plots"
    assert png.parent.parent.parent.match(str(base / where))


def test_a_pytest_session_takes_the_start_directory_before_its_conftest(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plugin imports ``workdir``, whose start directory a later ``chdir`` leaves alone."""
    monkeypatch.setenv("MTOOLS_PLOT_DIR", "plots")
    pytester.makeconftest("import os\n\nos.mkdir('elsewhere')\nos.chdir('elsewhere')\n\nimport mtools.testing\n")
    pytester.makepyfile(_FAILING_TEST)
    pytester.runpytest_subprocess().assert_outcomes(passed=1)
    [png] = pytester.path.rglob("*.png")
    assert png.parent.parent == pytester.path / "plots"


def test_a_session_without_tmpdir_still_runs(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(_FAILING_TEST)
    pytester.runpytest_subprocess("-p", "no:tmpdir").assert_outcomes(passed=1)


@pytest.mark.parametrize(
    "scope, body",
    [
        pytest.param("function", "return 1", id="narrower-scope"),
        pytest.param("session", "pytest.exit('stop', 3)", id="exits"),
        pytest.param("session", "yield 1; raise RuntimeError", id="raises-in-teardown"),
    ],
)
def test_an_unused_tmp_path_factory_override_does_not_run(
    pytester: pytest.Pytester, scope: str, body: str
) -> None:
    """The plots still go below pytest's own base temporary directory."""
    base = pytester.path / "base"
    override = f"\n\n@pytest.fixture(scope={scope!r})\ndef tmp_path_factory():\n    {body}\n"
    pytester.makepyfile(_FAILING_TEST + override)
    pytester.runpytest_subprocess(f"--basetemp={base}").assert_outcomes(passed=1)
    assert len(list((base / "mtools-plots").rglob("*.png"))) == 1


def test_an_abort_while_configuring_keeps_its_exit_status(pytester: pytest.Pytester) -> None:
    """A conftest configures before the plugin, which then has nothing to clean up."""
    pytester.makeconftest("import pytest\n\ndef pytest_configure():\n    pytest.exit('stop', 3)\n")
    result = pytester.runpytest_subprocess()
    assert result.ret == 3
    assert "Traceback" not in result.stderr.str()


def test_an_inner_session_keeps_to_its_own_directory_and_restores_the_outer(
    pytester: pytest.Pytester, tmp_path_factory: pytest.TempPathFactory
) -> None:
    outer = tmp_path_factory.getbasetemp() / "mtools-plots"
    inner = pytester.path / "base"
    pytester.makepyfile(_FAILING_TEST)

    before = Path(_fail().split("\nplot: ")[1])
    pytester.runpytest_inprocess(f"--basetemp={inner}", "-p", "no:dash").assert_outcomes(passed=1)
    after = Path(_fail().split("\nplot: ")[1])

    # The inner session unsets PYTEST_CURRENT_TEST, so ``after`` has no module directory.
    assert before.is_relative_to(outer) and after.is_relative_to(outer)
    [png] = inner.rglob("*.png")
    assert png.parent.parent == inner / "mtools-plots"


def test_file_name_holds_the_test_and_the_signal(plot_dir: Path) -> None:
    _fail("speed")
    [png] = plot_dir.iterdir()
    assert png.name == "test_file_name_holds_the_test_and_the_signal-speed.png"


@pytest.mark.parametrize("case", ["a/b c"])
def test_file_name_replaces_other_characters(plot_dir: Path, case: str) -> None:
    _fail(f"$ {case}")
    [png] = plot_dir.iterdir()
    assert png.name == "test_file_name_replaces_other_characters_a_b_c_-_a_b_c.png"


def test_each_test_module_gets_its_own_directory(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MTOOLS_PLOT_DIR", "plots")
    pytester.makepyfile(test_pendulum=_FAILING_TEST, test_spring=_FAILING_TEST)
    pytester.runpytest_subprocess().assert_outcomes(passed=2)
    plots = pytester.path / "plots"
    saved = sorted(png.relative_to(plots).as_posix() for png in plots.rglob("*.png"))
    assert saved == ["test_pendulum/test_fails-x.png", "test_spring/test_fails-x.png"]


def test_repeated_failures_of_one_signal_keep_both_plots(plot_dir: Path) -> None:
    paths = [_fail().split("\nplot: ")[1] for _ in range(3)]
    stem = "test_repeated_failures_of_one_signal_keep_both_plots-x"
    assert paths == [str(plot_dir / f"{stem}{suffix}.png") for suffix in ("", "-2", "-3")]
    assert len(list(plot_dir.iterdir())) == 3


@pytest.mark.parametrize(
    "signal, part",
    [("a$b$", "a_b_"), ("_hidden", "_hidden"), ("body/speed", "body_speed"), ("s" * 300, "s" * 100)],
    ids=["dollar", "underscore", "slash", "long"],
)
def test_awkward_signal_names_still_give_a_plot(
    plot_dir: Path, drawn: list[Figure], signal: str, part: str
) -> None:
    _fail(signal)
    [png] = plot_dir.iterdir()
    assert png.name.endswith(f"-{part}.png")
    assert drawn[0].axes[0].get_title().replace("\n", "") == signal


def test_outside_a_test_the_file_is_named_after_the_signal(tmp_path: Path) -> None:
    lines = _run_script(tmp_path, {"MTOOLS_PLOT_DIR": "plots"})
    assert lines[1] == f"plot: {tmp_path / 'plots' / 'x.png'}"


def _note(message: str) -> str:
    """The reason of the one-line note that ``message`` ends with."""
    old, note = message.split("\nno plot: ")
    assert old == _OLD_MESSAGE
    assert note and "\n" not in note
    return note


def test_missing_matplotlib_leaves_a_note(plot_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "matplotlib", None)
    assert "matplotlib" in _note(_fail())
    assert not plot_dir.exists()


def test_unusable_plot_directory_leaves_a_note(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "file").touch()
    monkeypatch.setenv("MTOOLS_PLOT_DIR", str(tmp_path / "file" / "plots"))
    assert "NotADirectoryError" in _note(_fail())


def test_a_partly_written_file_is_removed(plot_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    open_path = Path.open

    def open_full_disk(path: Path, *args: Any, **kwargs: Any) -> Any:
        file = open_path(path, *args, **kwargs)
        if path.suffix == ".png":
            monkeypatch.setattr(file, "write", _disk_full)
        return file

    monkeypatch.setattr(Path, "open", open_full_disk)
    assert "No space left" in _note(_fail())
    assert not list(plot_dir.iterdir())


def _disk_full(data: bytes) -> int:
    raise OSError("No space left on device")


@pytest.mark.parametrize(
    "actual, time, reason",
    [
        pytest.param([np.nan, np.inf], None, "ValueError: no finite value to draw", id="nothing"),
        pytest.param(["1", "2"], None, "TypeError: actual is not real numbers but <U1", id="text"),
        pytest.param(
            np.array(["1", 2.0], dtype=object),
            None,
            "TypeError: actual holds str values, not real numbers",
            id="text-object",
        ),
        pytest.param([1j, 2.0], None, "TypeError: actual is not real numbers but complex128", id="complex"),
        pytest.param(
            np.array([1j, 2.0], dtype=object),
            None,
            "TypeError: actual holds complex values, not real numbers",
            id="complex-object",
        ),
        pytest.param(
            np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[D]"),
            None,
            "TypeError: actual is not real numbers but datetime64[D]",
            id="datetime",
        ),
        pytest.param([1.0, 2.0], ["a", "b"], "TypeError: time is not real numbers but <U1", id="text-time"),
        pytest.param([[1.0], [2.0]], None, "ValueError: actual is not one-dimensional", id="two-dimensional"),
    ],
)
def test_data_that_cannot_be_drawn_leaves_a_note(
    plot_dir: Path, actual: Any, time: Any, reason: str
) -> None:
    reference = [np.nan, np.nan]
    message = with_plot("failed", lambda: SignalPlot("x", actual, time, {"reference": reference}, 0))
    assert message == f"failed\nno plot: {reason}"
    assert not plot_dir.exists()


def test_an_error_while_building_leaves_a_note(plot_dir: Path) -> None:
    def build() -> SignalPlot:
        raise KeyError("time")

    assert with_plot("failed", build) == "failed\nno plot: KeyError: 'time'"


def test_an_interrupt_is_not_swallowed(plot_dir: Path) -> None:
    def build() -> SignalPlot:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        with_plot("failed", build)


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param([1.0, np.nan, 1.0], id="nan"),
        pytest.param([1.0, np.inf, 1.0], id="infinite"),
        pytest.param(np.ma.masked_array([1.0, 7.0, 1.0], mask=[False, True, False]), id="masked"),
        pytest.param(pd.Series([1.0, pd.NA, 1.0], dtype="Float64"), id="pd.NA"),
        pytest.param(np.array([1.0, pd.NA, 1.0], dtype=object), id="pd.NA-object"),
        pytest.param(np.array([1.0, pd.NaT, 1.0], dtype=object), id="pd.NaT-object"),
    ],
)
def test_a_sample_without_a_value_is_a_gap_marked_at_the_target(
    plot_dir: Path, drawn: list[Figure], bad: Any
) -> None:
    message = _fail("x", bad, [0.0, 1.0, 2.0], expected=1.0)
    [png] = plot_dir.iterdir()
    assert message.endswith(f"\nplot: {png}")
    lines = _lines(drawn[0].axes[0])
    np.testing.assert_array_equal(lines["actual"][1], [1.0, np.nan, 1.0])
    assert lines["first violation"] == ([1.0], [1.0])


def test_a_violation_at_a_time_without_a_value_is_plotted_against_the_row_index(
    plot_dir: Path, drawn: list[Figure]
) -> None:
    _fail("x", [0.0, 0.0], [0.0, np.nan])
    [axes] = drawn[0].axes
    assert axes.get_xlabel() == "row index"
    assert _lines(axes)["actual"][0] == [0.0, 1.0]
    assert _vertical_lines(axes) == [[1.0, 1.0]]


@pytest.mark.filterwarnings("error")
def test_warnings_as_errors_do_not_lose_the_plot(plot_dir: Path) -> None:
    """Matplotlib warns about glyphs its font lacks."""
    message = _fail("\u4fe1\u53f7")
    [png] = plot_dir.iterdir()
    assert message.endswith(f"\nplot: {png}")


def test_user_rc_params_neither_break_the_plot_nor_change(plot_dir: Path, drawn: list[Figure]) -> None:
    with matplotlib.rc_context({"text.usetex": True, "lines.linewidth": 7.0}):
        before = dict(matplotlib.rcParams)
        message = _fail()
        assert dict(matplotlib.rcParams) == before
    assert "\nplot: " in message
    assert drawn[0].axes[0].lines[0].get_linewidth() == 1.5


def _modules_after(code: str, cwd: Path, names: list[str]) -> list[str]:
    """Which of ``names`` are imported after running ``code`` in a fresh process."""
    result = subprocess.run(
        [sys.executable, "-c", f"{code}\nimport sys\nprint([n for n in {names!r} if n in sys.modules])"],
        cwd=cwd,
        env=os.environ | {"MTOOLS_PLOT_DIR": "plots"},
        capture_output=True,
        text=True,
        check=True,
    )
    return ast.literal_eval(result.stdout.splitlines()[-1])


def test_matplotlib_is_not_imported_without_a_failure(tmp_path: Path) -> None:
    code = textwrap.dedent(
        """\
        from mtools import testing

        testing.assert_signal("x", [0.0], [0.0], expected=0.0, atol=0, rtol=0, tolerance_level="exact")
        try:
            testing.assert_signal("x", [1.0], [0.0], expected=0.0, atol=-1, rtol=0, tolerance_level="exact")
        except ValueError:
            pass
        """
    )
    assert _modules_after(code, tmp_path, ["matplotlib"]) == []
    assert not (tmp_path / "plots").exists()


def test_matplotlib_is_not_imported_by_comparisons_that_save_no_plot(tmp_path: Path) -> None:
    """Passing ones and failures that are not about values."""
    code = textwrap.dedent(
        """\
        import types

        import pandas as pd
        from mtools import testing

        table = pd.DataFrame({"time": [0.0, 1.0], "x": [1.0, 2.0]})

        def reference(results):
            namespace = {"name": "n", "results": results, "reference_results": table}
            bases = (testing.ExperimentReference,)
            test = types.new_class("Comparison", bases, exec_body=lambda body: body.update(namespace))
            test().assert_matches_reference()

        def exact(results):
            testing.assert_solutions_identical(results, table, context="runs")

        for compare in (reference, exact):
            compare(table)
            for results in (table[["time"]], table.iloc[:1]):
                try:
                    compare(results)
                except AssertionError:
                    pass
                else:
                    raise SystemExit("the comparison passed")
        """
    )
    assert _modules_after(code, tmp_path, ["matplotlib"]) == []
    assert not (tmp_path / "plots").exists()


def test_the_plugin_stays_light(tmp_path: Path) -> None:
    names = ["matplotlib", "hydra", "pandas", "numpy"]
    assert _modules_after("import mtools.internal.pytest_plugin", tmp_path, names) == []


def test_pytest_rewrites_the_plugins_package_not_its_modules_as_top_level_ones() -> None:
    """Without ``mtools/__init__.py``, pytest marks ``__main__`` and warns about it."""
    source = Path(__file__).parents[2] / "src"
    files = [path.relative_to(source).as_posix() for path in source.glob("mtools/**/*.py")]
    names = set(_iter_rewritable_modules(files))
    assert "mtools" in names and "__main__" not in names


def test_marking_the_imported_package_for_rewriting_does_not_warn(pytester: pytest.Pytester) -> None:
    """pytest does so at startup with a wheel, also after a script imported mtools."""
    pytester.makeconftest("import mtools, pytest\n\npytest.register_assert_rewrite('mtools')\n")
    pytester.makepyfile("def test_passes():\n    pass\n")
    pytester.runpytest_subprocess("-W", "error", "-p", "no:dash").assert_outcomes(passed=1)


def _failure(assertion: Callable[[], None]) -> str:
    """The message of the failing ``assertion``."""
    with pytest.raises(AssertionError) as error:
        assertion()
    return str(error.value)


def _unplotted(assertion: Callable[[], None], monkeypatch: pytest.MonkeyPatch) -> str:
    """The message of ``assertion`` as it reads with plots off."""
    with monkeypatch.context() as patch:
        patch.setenv("MTOOLS_NO_PLOTS", "1")
        return _failure(assertion)


def _comparison(
    results: Any, reference_results: Any, base: type = testing.ExperimentReference, **attributes: Any
) -> Callable[[], None]:
    """``assert_matches_reference`` of a test class holding these results."""
    namespace = {"name": "n", "results": results, "reference_results": reference_results, **attributes}
    test = types.new_class("Comparison", (base,), exec_body=lambda body: body.update(namespace))()
    return test.assert_matches_reference


@pytest.mark.parametrize("interpolate", [False, True], ids=["rows", "interpolate"])
@pytest.mark.parametrize("sweep", [False, True], ids=["single", "sweep"])
def test_reference_comparison_plots_the_first_differing_signal(
    plot_dir: Path,
    drawn: list[Figure],
    monkeypatch: pytest.MonkeyPatch,
    sweep: bool,
    interpolate: bool,
) -> None:
    reference: Any = pd.DataFrame({"time": [0.0, 1.0, 2.0], "x": [10.0, np.nan, 10.0], "y": [1.0, 1.0, 1.0]})
    if interpolate:  # interpolates to x = 13 at time 2
        results: Any = pd.DataFrame(
            {"time": [0.0, 1.0, 1.5, 2.5], "x": [10.0, np.nan, 12.0, 14.0], "y": [5.0] * 4}
        )
    else:
        results = pd.DataFrame({"time": [0.0, 1.0, 2.0], "x": [10.0, np.nan, 13.0], "y": [5.0, 1.0, 1.0]})
    base: type = testing.ExperimentReference
    if sweep:
        results = {(0.1,): reference, (0.5,): results}
        reference = {(0.1,): reference, (0.5,): reference}
        base = testing.ExperimentSweepReference
    assertion = _comparison(results, reference, base, eps=0.5, rtol=0.1, interpolate=interpolate)

    message = _failure(assertion)

    [png] = plot_dir.iterdir()
    assert png.name.endswith("-x.png")
    assert message == f"{_unplotted(assertion, monkeypatch)}\nplot: {png}"
    [axes] = drawn[0].axes
    lines = _lines(axes)
    assert list(lines) == ["actual", "reference", "first violation"]
    np.testing.assert_array_equal(lines["actual"], ([0.0, 1.0, 2.0], [10.0, np.nan, 13.0]))
    np.testing.assert_array_equal(lines["reference"], ([0.0, 1.0, 2.0], [10.0, np.nan, 10.0]))
    assert lines["first violation"] == ([2.0], [13.0])
    assert _bands(axes) == {"reference tolerance": ([8.5, 8.5], [11.5, 11.5])}
    assert (axes.get_title(), axes.get_xlabel()) == ("x", "time")


@pytest.mark.parametrize(
    "actual, reference",
    [
        pytest.param([1.0, 1.0, np.nan], [1.0, 1.0, 1.0], id="nan-only-in-results"),
        pytest.param([1.0, 1.0, 1.0], [1.0, 1.0, np.nan], id="nan-only-in-reference"),
        pytest.param([1.0, 1.0, np.inf], [1.0, 1.0, 1.0], id="inf-only-in-results"),
        pytest.param([1.0, 1.0, 1.0], [1.0, 1.0, np.inf], id="inf-only-in-reference"),
        pytest.param([1, 2, 9], [1, 2, 3], id="integer"),
        pytest.param([True, False, False], [True, False, True], id="boolean"),
    ],
)
def test_reference_plot_marks_the_first_violation_of_any_column_kind(
    plot_dir: Path, drawn: list[Figure], actual: list[Any], reference: list[Any]
) -> None:
    _failure(_comparison(pd.DataFrame({"x": actual}), pd.DataFrame({"x": reference})))
    assert _lines(drawn[0].axes[0])["first violation"][0] == [2.0]


@pytest.mark.parametrize(
    "columns",
    [
        pytest.param({"time": ([0.0, 0.5], [0.0, 1.0]), "x": ([1.0, 9.0], [1.0, 1.0])}, id="time-differs"),
        pytest.param({"x": ([1.0, 9.0], [1.0, 1.0])}, id="no-time-column"),
    ],
)
def test_reference_plot_uses_the_row_index_without_a_common_time(
    plot_dir: Path, drawn: list[Figure], columns: dict[str, tuple[list[float], list[float]]]
) -> None:
    results = pd.DataFrame({name: actual for name, (actual, _) in columns.items()})
    reference = pd.DataFrame({name: expected for name, (_, expected) in columns.items()})

    message = _failure(_comparison(results, reference))

    [png] = plot_dir.iterdir()
    assert message.endswith(f"\nplot: {png}")
    [axes] = drawn[0].axes
    first = next(iter(columns))
    assert axes.get_title() == first
    assert axes.get_xlabel() == "row index"
    assert _lines(axes)["actual"] == ([0.0, 1.0], columns[first][0])
    assert _lines(axes)["first violation"] == ([1.0], [columns[first][0][1]])


def test_reference_plot_takes_the_first_of_repeated_time_columns(
    plot_dir: Path, drawn: list[Figure]
) -> None:
    columns = ["x", "time", "time"]
    results = pd.DataFrame([[1.0, 0.0, 7.0], [9.0, 0.5, 8.0]], columns=columns)
    reference = pd.DataFrame([[1.0, 0.0, 7.0], [1.0, 0.5, 8.0]], columns=columns)

    _failure(_comparison(results, reference))

    [axes] = drawn[0].axes
    assert axes.get_xlabel() == "time"
    assert _lines(axes)["actual"] == ([0.0, 0.5], [1.0, 9.0])


def _solutions_identical(actual: Any, reference: Any) -> None:
    testing.assert_solutions_identical(actual, reference, context="runs")


def _matches_repeat(repeat: Any, first: Any) -> None:
    namespace = {"name": "n", "results": first, "repeat_results": repeat}
    bases = (testing.Repeated, testing.Experiment)
    types.new_class("Repeat", bases, exec_body=lambda body: body.update(namespace))().assert_matches_repeat()


_EXACT = [_solutions_identical, _matches_repeat]
_OTHER_NAN = np.frombuffer(np.uint64(0x7FF8000000000001).tobytes(), dtype=float)[0]


@pytest.mark.parametrize("compare", _EXACT)
@pytest.mark.parametrize(
    "actual, reference, first",
    [
        pytest.param([1.0, 1.5, 2.0], [1.0, 1.0, 1.0], 1, id="value"),
        pytest.param([1.0, 0.0, -0.0], [1.0, 0.0, 0.0], 2, id="negative-zero"),
        pytest.param([1.0, np.nan, _OTHER_NAN], [1.0, np.nan, np.nan], 2, id="nan-payload"),
        # The message names row 2, where the values are unequal too.
        pytest.param([1.0, -0.0, 2.0], [1.0, 0.0, 1.0], 1, id="first-bit-difference"),
        pytest.param([1, 2, 3], [1, 2, 4], 2, id="integer"),
        pytest.param([True, False, True], [True, True, True], 1, id="boolean"),
        pytest.param(
            pd.Series([1.0, pd.NA, 3.0], dtype="Float64"),
            pd.Series([1.0, pd.NA, 4.0], dtype="Float64"),
            2,
            id="extension",
        ),
        pytest.param(
            pd.Series([1.0, 2.0, 3.0], dtype=object),
            pd.Series([1.0, 2.0, 4.0], dtype=object),
            2,
            id="object",
        ),
    ],
)
def test_exact_comparison_plots_the_first_differing_signal(
    plot_dir: Path,
    drawn: list[Figure],
    monkeypatch: pytest.MonkeyPatch,
    compare: Callable[[Any, Any], None],
    actual: Any,
    reference: Any,
    first: int,
) -> None:
    time = [0.0, 0.5, 1.0]
    tables = [
        pd.DataFrame({"time": time, "x": values, "y": [offset] * 3})
        for values, offset in ((actual, 1.0), (reference, 2.0))
    ]
    assertion = partial(compare, *tables)

    message = _failure(assertion)

    [png] = plot_dir.iterdir()
    assert png.name.endswith("-x.png")
    assert message == f"{_unplotted(assertion, monkeypatch)}\nplot: {png}"
    [axes] = drawn[0].axes
    lines = _lines(axes)
    assert list(lines) == ["actual", "reference", "first difference"]
    for name, table in zip(("actual", "reference"), tables):
        np.testing.assert_array_equal(lines[name], (time, table["x"].to_numpy(dtype=float, na_value=np.nan)))
    assert lines["first difference"][0] == [time[first]]
    assert not axes.collections
    assert (axes.get_title(), axes.get_xlabel()) == ("x", "time")


@pytest.mark.parametrize("compare", _EXACT)
def test_exact_plot_picks_columns_by_position(
    plot_dir: Path, drawn: list[Figure], compare: Callable[[Any, Any], None]
) -> None:
    actual = pd.DataFrame([[0.0, 1.0, 5.0]], columns=["time", "x", "x"])
    reference = pd.DataFrame([[0.0, 1.0, 6.0]], columns=["time", "x", "x"])
    _failure(partial(compare, actual, reference))
    assert _lines(drawn[0].axes[0])["reference"] == ([0.0], [6.0])


@pytest.mark.parametrize("compare", _EXACT)
def test_exact_plot_of_time_itself_uses_the_row_index(
    plot_dir: Path, drawn: list[Figure], compare: Callable[[Any, Any], None]
) -> None:
    _failure(partial(compare, pd.DataFrame({"time": [0.0, 2.0]}), pd.DataFrame({"time": [0.0, 1.0]})))
    [axes] = drawn[0].axes
    assert (axes.get_title(), axes.get_xlabel()) == ("time", "row index")


@pytest.mark.parametrize("compare", _EXACT)
def test_exact_comparison_of_text_leaves_a_note(
    plot_dir: Path, monkeypatch: pytest.MonkeyPatch, compare: Callable[[Any, Any], None]
) -> None:
    assertion = partial(compare, pd.DataFrame({"tag": ["a"]}), pd.DataFrame({"tag": ["b"]}))
    old, note = _failure(assertion).split("\nno plot: ")
    assert old == _unplotted(assertion, monkeypatch)
    assert "tag" not in note and "not real numbers" in note


_TIMES = [0.0, 1.0]
_TABLE = pd.DataFrame({"time": _TIMES, "x": [1.0, 2.0], "y": [1.0, 2.0]})
_NOT_ABOUT_VALUES = {
    "missing-column": (_TABLE[["time", "x"]], _TABLE),
    "unexpected-column": (_TABLE, _TABLE[["time", "x"]]),
    "length": (_TABLE.iloc[:1], _TABLE),
    "result-keys": ({"a": _TABLE}, {"b": _TABLE}),
    # Both hold "x", but only one side twice, so the columns named "x" differ in shape.
    "repeated-column": (_TABLE[["time", "x", "x"]], _TABLE[["time", "x"]]),
}
_NOT_ABOUT_VALUES_EXACTLY = {
    "column-order": (_TABLE[["time", "y", "x"]], _TABLE),
    "dtype": (_TABLE.astype({"x": "float32"}), _TABLE),
    "row-index": (_TABLE.set_axis([0, 2]), _TABLE),
}


def _assert_no_plot_or_note(assertion: Callable[[], None], plot_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _failure(assertion) == _unplotted(assertion, monkeypatch)
    assert not plot_dir.exists()


@pytest.mark.parametrize("case", _NOT_ABOUT_VALUES)
def test_reference_comparison_without_a_differing_value_saves_nothing(
    plot_dir: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    _assert_no_plot_or_note(_comparison(*_NOT_ABOUT_VALUES[case]), plot_dir, monkeypatch)


def test_alignment_error_saves_nothing(plot_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assertion = _comparison(_TABLE.iloc[:1], _TABLE, interpolate=True)
    _assert_no_plot_or_note(assertion, plot_dir, monkeypatch)


@pytest.mark.parametrize("compare", _EXACT)
@pytest.mark.parametrize("case", [*_NOT_ABOUT_VALUES, *_NOT_ABOUT_VALUES_EXACTLY])
def test_exact_comparison_without_a_differing_value_saves_nothing(
    plot_dir: Path, monkeypatch: pytest.MonkeyPatch, compare: Callable[[Any, Any], None], case: str
) -> None:
    actual, reference = (_NOT_ABOUT_VALUES | _NOT_ABOUT_VALUES_EXACTLY)[case]
    _assert_no_plot_or_note(partial(compare, actual, reference), plot_dir, monkeypatch)


@pytest.mark.parametrize(
    "compare",
    [*_EXACT, pytest.param(lambda results, reference: _comparison(results, reference)(), id="_reference")],
)
def test_no_plots_variable_leaves_comparison_messages_unchanged(
    plot_dir: Path, monkeypatch: pytest.MonkeyPatch, compare: Callable[[Any, Any], None]
) -> None:
    monkeypatch.setenv("MTOOLS_NO_PLOTS", "1")
    message = _failure(partial(compare, _TABLE.assign(x=[1.0, 3.0]), _TABLE))
    assert "\nplot: " not in message and "\nno plot: " not in message
    assert not plot_dir.exists()


_LONG = 100_000


def test_a_long_signal_keeps_its_extremes_gaps_and_first_violation(
    plot_dir: Path, drawn: list[Figure]
) -> None:
    actual = np.zeros(_LONG)
    actual[10] = 2.0
    actual[54_321] = 7.0
    actual[77_777] = np.nan
    _fail("x", actual, np.arange(_LONG, dtype=float))
    x, y = (np.array(values) for values in _lines(drawn[0].axes[0])["actual"])

    drawn_at = dict(zip(x.tolist(), y.tolist()))
    assert drawn_at[54_321.0] == 7.0
    assert np.isnan(drawn_at[77_777.0])
    assert [drawn_at[row] for row in (9.0, 10.0, 11.0)] == [0.0, 2.0, 0.0]
    assert (x[0], x[-1]) == (0.0, _LONG - 1)
    assert (np.diff(x) > 0).all()
    assert x.size <= 12_000
    assert _lines(drawn[0].axes[0])["first violation"] == ([10.0], [2.0])
    assert _lines(drawn[0].axes[0])["expected"][0] == x.tolist()


@pytest.mark.parametrize("count, shown", [(10_000, 10_000), (10_001, None)])
def test_only_signals_above_the_length_limit_are_thinned(
    plot_dir: Path, drawn: list[Figure], count: int, shown: int | None
) -> None:
    _fail("x", np.ones(count), np.arange(count, dtype=float))
    size = len(_lines(drawn[0].axes[0])["actual"][0])
    assert size == shown if shown else size < count


def test_a_very_long_noisy_signal_gives_a_plot(plot_dir: Path) -> None:
    random = np.random.default_rng(0)
    actual, reference = random.uniform(-1, 1, (2, 1_000_000))
    message = _fail("x", actual, np.arange(reference.size, dtype=float), expected=reference)
    assert "\nplot: " in message


@pytest.mark.parametrize(
    "actual, arguments",
    [
        pytest.param([1e308, -1e308], {"expected": 0.0}, id="spread"),
        pytest.param(
            # One ulp off the target, so that the pair fails.
            [float(np.nextafter(9e307, 0)), 9e307],
            {"expected": 9e307, "atol": 0.0, "rtol": 0.0},
            id="constant",
        ),
        pytest.param([np.nan, 1e300], {"expected": 1e300, "rtol": 1e8}, id="band"),
    ],
)
def test_values_too_large_to_draw_leave_a_note_naming_the_cause(
    plot_dir: Path, actual: list[float], arguments: dict[str, float]
) -> None:
    message = _fail("x", actual, [0.0, 1.0], **arguments)
    note = message.split("\nno plot: ")[1]
    assert note == "ValueError: values beyond 1e+307 in magnitude are too large to draw"


@pytest.mark.parametrize(
    "actual, expected",
    [
        pytest.param([1e308, 5e307], 5e307, id="one-sided"),
        pytest.param([5e307, -5e307], 0.0, id="spread"),
    ],
)
def test_large_values_that_can_be_drawn_still_are(
    plot_dir: Path, actual: list[float], expected: float
) -> None:
    assert "\nplot: " in _fail("x", actual, [0.0, 1.0], expected=expected)


_LONG_NAMES = {
    "no-spaces": "s" * 300,
    "dotted": "Modelica.Mechanics.MultiBody." * 10 + "frame_a.r_0[1]",
    "capitals": "ABCDEFGH" * 37,
    "words": "a long name " * 25,
    "wide": "W" * 100,
    "cjk": "\u4fe1\u53f7" * 50,
}


def _extents(figure: Figure) -> tuple[Any, Any, Any]:
    """The rendered boxes of the figure, the axes and the title."""
    FigureCanvasAgg(figure).draw()
    [axes] = figure.axes
    return figure.bbox, axes.get_window_extent(), axes.title.get_window_extent()


@pytest.mark.filterwarnings("ignore:Glyph")  # the test draws again; the default font lacks CJK
@pytest.mark.parametrize("signal", _LONG_NAMES.values(), ids=list(_LONG_NAMES))
def test_a_long_title_is_wrapped_to_lie_inside_the_figure(
    plot_dir: Path, drawn: list[Figure], signal: str
) -> None:
    _fail(signal, unit="m/s", frame="world")

    figure, _, title = _extents(drawn[0])
    assert figure.x0 <= title.x0 and title.x1 <= figure.x1
    assert figure.y0 <= title.y0 and title.y1 <= figure.y1
    shown = drawn[0].axes[0].get_title()
    assert "".join(shown.split()) == "".join(f"{signal}[m/s],frameworld".split())


def test_an_absurdly_long_title_is_cut_to_a_few_lines(plot_dir: Path, drawn: list[Figure]) -> None:
    _fail("s" * 5000)

    figure, axes, title = _extents(drawn[0])
    lines = drawn[0].axes[0].get_title().split("\n")
    assert len(lines) <= 8 and lines[-1].endswith("...")
    assert title.y1 <= figure.y1
    assert axes.height > figure.height / 2


@pytest.mark.parametrize("hidden", ["n/a", 1j], ids=["text", "complex"])
def test_a_masked_slot_of_an_object_array_is_a_gap_whatever_it_holds(
    plot_dir: Path, drawn: list[Figure], hidden: Any
) -> None:
    actual = np.ma.masked_array(np.array([1.0, hidden, 1.0], dtype=object), mask=[False, True, False])
    message = with_plot("failed", lambda: SignalPlot("x", actual, None, {"reference": [2.0] * 3}, 0))
    assert message.startswith("failed\nplot: ")
    np.testing.assert_array_equal(_lines(drawn[0].axes[0])["actual"][1], [1.0, np.nan, 1.0])


def test_the_middle_of_three_values_at_one_instant_gets_a_bar(plot_dir: Path, drawn: list[Figure]) -> None:
    """Intended: the band has no width there, so that value's tolerance would be invisible."""
    _fail("x", [2.0] * 5, [0.0, 1.0, 1.0, 1.0, 2.0], expected=[0.0, 0.0, 0.5, 1.0, 1.0], atol=0.25)

    [bars] = [c for c in drawn[0].axes[0].collections if isinstance(c, LineCollection)]
    assert [segment.tolist() for segment in bars.get_segments()] == [[[1.0, 0.25], [1.0, 0.75]]]


@pytest.mark.parametrize("gaps_in_time", [False, True], ids=["finite-time", "nan-in-time"])
def test_a_dip_on_a_sparse_part_of_the_time_axis_is_drawn(
    plot_dir: Path, drawn: list[Figure], gaps_in_time: bool
) -> None:
    """Most rows lie in a short time span, so bins of rows alone would hide the rest."""
    time = np.concatenate([np.linspace(0, 0.01, 200_000), np.linspace(0.02, 10, 500)])
    if gaps_in_time:
        time[[100, 100_000, 200_100, -1]] = np.nan  # after the first violation
    actual = np.zeros(time.size)
    actual[10] = 2.0
    dip = -1 - np.arange(20) / 100
    actual[200_250:200_270] = dip

    _fail("x", actual, time)

    x, y = _lines(drawn[0].axes[0])["actual"]
    assert set(dip.tolist()) <= set(y)
    assert len(x) <= 16_000
    assert drawn[0].axes[0].get_xlabel() == "time"


def _bar_positions(axes: Axes) -> list[float]:
    """The x of every lone-sample bar."""
    return [
        float(segment[0][0])
        for collection in axes.collections
        if isinstance(collection, LineCollection)
        for segment in collection.get_segments()
    ]


def test_thinning_does_not_make_samples_look_lone(plot_dir: Path, drawn: list[Figure]) -> None:
    """Runs of finite samples have a band, however few of their rows are drawn."""
    reference = np.where(np.arange(_LONG) // 15 % 2, np.nan, 1.0)
    _fail("x", np.full(_LONG, 2.0), np.arange(_LONG, dtype=float), expected=reference)
    assert _bar_positions(drawn[0].axes[0]) == []


def test_a_lone_sample_of_a_long_signal_keeps_its_bar(plot_dir: Path, drawn: list[Figure]) -> None:
    reference = np.ones(_LONG)
    reference[49_990:50_011] = np.nan
    reference[50_000] = 3.0  # the maximum of its bin, so it is drawn
    _fail("x", np.full(_LONG, 2.0), np.arange(_LONG, dtype=float), expected=reference)
    assert _bar_positions(drawn[0].axes[0]) == [50_000.0]
