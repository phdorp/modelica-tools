"""A failed FMU run returns the rows recorded before it failed, shaped like a full result."""

import subprocess
import time
from pathlib import Path
from typing import cast

import numpy as np
import pytest

from mtools.errors import SimulationError, SimulationTimeout
from mtools.internal.fmu import child, runner
from mtools.internal.fmu.resolve import Column, ResolvedRun
from mtools.internal.omc.config import RunSettings
from mtools.internal.omc.process import ProcessResult
from tests.fmu.helpers import simulate_exported, simulate_given


def test_partial_result_after_an_fmu_error():
    with pytest.raises(SimulationError) as error:
        simulate_exported("FmuTests.AssertFails")
    partial = error.value.partial_result
    full = simulate_exported("FmuTests.Decay")["FmuTests.Decay"]  # AssertFails extends Decay
    assert partial is not None and 0.4 <= partial["time"].iloc[-1] <= 0.5
    assert list(partial.columns) == list(full.columns) and (partial.dtypes == full.dtypes).all()


def _expire_the_time_limit_at_the_hang(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Expire the time limit of an FMU run once its model starts to hang, not after wall time.

    The limit also covers the child's startup, which on a loaded machine can take longer
    than any short limit. ``Hang`` and ``SlowThenHang`` create the file ``spinning`` in the
    run directory before they loop forever. Return the list the run's limit is added to.
    """
    communicate = subprocess.Popen.communicate
    limits: list[float] = []

    def expiring(
        process: subprocess.Popen[str], input: str | None = None, timeout: float | None = None
    ) -> tuple[str, str]:
        command = cast(list[str], process.args)
        if timeout is not None and child.__name__ in command:
            limits.append(timeout)
            spinning = Path(command[-1]) / "spinning"
            give_up = time.monotonic() + 120  # a model that never hangs fails the test, not hangs it
            while not spinning.exists() and process.poll() is None and time.monotonic() < give_up:
                time.sleep(0.05)
            timeout = 0
        return communicate(process, input, timeout)

    monkeypatch.setattr(subprocess.Popen, "communicate", expiring)
    return limits


def test_partial_result_after_a_timeout(monkeypatch):
    # `SlowThenHang` sleeps 1.5 s in all before it hangs, more than the `save_every` interval, so the
    # child has saved rows by then.
    simulate_exported("FmuTests.SlowThenHang", stop_time=0.105)  # export first, outside the timed run
    limits = _expire_the_time_limit_at_the_hang(monkeypatch)
    with pytest.raises(SimulationTimeout, match=r"timed out after 6 s") as error:
        simulate_exported("FmuTests.SlowThenHang", timeout=6)
    assert limits == [6]
    partial = error.value.partial_result
    assert partial is not None and partial["time"].iloc[-1] <= 0.51


def test_no_partial_result_when_a_hang_is_killed_before_the_first_save(monkeypatch):
    # `Hang` runs its fast steps well inside one `save_every` interval and then loops forever, so the
    # killed child saved nothing. The saver only saves from the step callback, which the hang never
    # reaches, so no timeout, however long, could make it save during the hang. The unit tests below
    # catch regressions of the saver and of `runner._run`; this test covers the integration path through
    # a real child. Before looping, `Hang` creates the file `spinning` in the run directory; finding it
    # shows the child was past its startup (imports, extraction) and inside the simulation when killed,
    # not killed early for a reason the test would not notice.
    monkeypatch.setenv("MTOOLS_KEEP_RUNS", "1")
    simulate_exported("FmuTests.Hang", stop_time=0.1)  # export first, outside the timed run
    limits = _expire_the_time_limit_at_the_hang(monkeypatch)
    with pytest.raises(SimulationTimeout, match=r"^Simulation of 'FmuTests.Hang' timed out after 3 s") as error:
        simulate_exported("FmuTests.Hang", timeout=3)
    assert limits == [3]
    directory = Path(error.value.diagnostics.splitlines()[-1].removeprefix("Run directory: "))
    assert (directory / "spinning").exists()
    assert not (directory / child.PARTIAL_FILE_NAME).exists()
    assert error.value.partial_result is None


class _Recorder:
    """Stands in for FMPy's ``Recorder``: its ``result()`` holds one row."""

    def result(self) -> np.ndarray:
        return np.zeros(1, dtype=[("time", "f8"), ("x", "f8")])


def test_saver_saves_nothing_before_the_second_step(tmp_path):
    saver = child._PartialSaver(tmp_path, save_every=0)
    saver.save()  # no step finished yet
    assert not (tmp_path / child.PARTIAL_FILE_NAME).exists()
    saver(0.0, _Recorder())  # the first step only starts the counting
    assert not (tmp_path / child.PARTIAL_FILE_NAME).exists()
    saver(0.1, _Recorder())  # `save_every` has passed
    assert (tmp_path / child.PARTIAL_FILE_NAME).exists()


def test_partial_result_is_none_when_the_child_failed_before_saving(monkeypatch):
    def failed_run(command: object, directory: Path, timeout: float | None) -> ProcessResult:
        return ProcessResult(returncode=1, output="", timed_out=False)

    monkeypatch.setattr(runner, "execute", failed_run)
    with pytest.raises(SimulationError) as error:
        runner._run(Path("model.fmu"), RUN, RunSettings())
    assert error.value.partial_result is None


def test_partial_result_uses_the_name_map(exported_fmu):
    with pytest.raises(SimulationError) as error:
        simulate_given(exported_fmu("FmuTests.AssertFails"), name_map={"state": "x"})
    partial = error.value.partial_result
    assert partial is not None and "state" in partial.columns and "x" not in partial.columns


RUN = ResolvedRun(
    model_name="M",
    fmu_type="me",
    start_time=0.0,
    stop_time=1.0,
    interval=0.1,
    tolerance=1e-6,
    solver="CVode",
    start_values={},
    columns={"x": Column("x", "Real")},
    cvode_guard=True,
    build_values={},
    described="'M'",
)


@pytest.mark.parametrize(
    "content", [None, b"", b"\x93NUMPY cut off"], ids=["missing", "empty", "cut-off"]
)
def test_unreadable_partial_result_is_none(tmp_path, content):
    if content is not None:
        (tmp_path / child.PARTIAL_FILE_NAME).write_bytes(content)
    assert runner._read_partial(tmp_path, RUN) is None


def test_partial_result_without_rows_is_none(tmp_path):
    np.save(tmp_path / child.PARTIAL_FILE_NAME, np.zeros(0, dtype=[("time", "f8"), ("x", "f8")]), allow_pickle=False)
    assert runner._read_partial(tmp_path, RUN) is None


def test_non_structured_partial_result_keeps_the_run_error(monkeypatch):
    def failed_run(command: object, directory: Path, timeout: float | None) -> ProcessResult:
        np.save(directory / child.PARTIAL_FILE_NAME, np.zeros(3), allow_pickle=False)
        return ProcessResult(returncode=1, output="", timed_out=False)

    monkeypatch.setattr(runner, "execute", failed_run)
    with pytest.raises(SimulationError, match="^Simulation of 'M' failed:") as error:
        runner._run(Path("model.fmu"), RUN, RunSettings())
    assert error.value.partial_result is None


def test_partial_result_conversion_bug_is_not_hidden(tmp_path, monkeypatch):
    rows = np.zeros(2, dtype=[("time", "f8"), ("x", "f8")])
    np.save(tmp_path / child.PARTIAL_FILE_NAME, rows, allow_pickle=False)

    def broken(array: np.ndarray, run: ResolvedRun) -> None:
        raise TypeError("a bug in to_frame")

    monkeypatch.setattr(runner, "to_frame", broken)
    with pytest.raises(TypeError, match="a bug in to_frame"):
        runner._read_partial(tmp_path, RUN)
