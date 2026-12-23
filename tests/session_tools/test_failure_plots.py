"""Failure plots of the time-series assertions, observed through the public assertions."""

from pathlib import Path

import pytest

from mtools import testing


@pytest.fixture(autouse=True)
def plots_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo the suite-wide switch, and keep an inherited plot directory out."""
    monkeypatch.delenv("MTOOLS_NO_PLOTS", raising=False)
    monkeypatch.delenv("MTOOLS_PLOT_DIR", raising=False)


@pytest.fixture
def plot_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "plots"
    monkeypatch.setenv("MTOOLS_PLOT_DIR", str(directory))
    return directory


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
