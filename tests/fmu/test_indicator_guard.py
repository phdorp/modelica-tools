"""The event-indicator guard zeroes the buffer before FMPy's ``getEventIndicators`` of FMI 2.0
and FMI 3.0 Model Exchange FMUs, and wraps each method once."""

import ctypes
import functools
import inspect
from pathlib import Path
from typing import Any

import fmpy
import fmpy.fmi2
import fmpy.fmi3
import numpy as np
import pytest

from mtools.internal.fmu import child, indicator_guard
from mtools.internal.fmu.request import RunRequest
from tests.fmu.helpers import reference_fmu

SENTINEL = object()

MODEL_CLASSES = [
    pytest.param(fmpy.fmi2.FMU2Model, id="fmi2"),
    pytest.param(fmpy.fmi3.FMU3Model, id="fmi3"),
]


def test_fmi2_get_event_indicators_signature_is_unchanged():
    method = getattr(fmpy.fmi2.FMU2Model, "getEventIndicators")
    assert list(inspect.signature(method).parameters) == ["self", "z", "nz"]


def test_fmi3_get_event_indicators_signature_is_unchanged():
    method = getattr(fmpy.fmi3.FMU3Model, "getEventIndicators")
    assert list(inspect.signature(method).parameters) == ["self", "eventIndicators", "nEventIndicators"]


@pytest.fixture(params=MODEL_CLASSES)
def model_class(request: pytest.FixtureRequest, unwrapped_fmpy: None) -> Any:
    """An FMPy Model Exchange class. ``install`` wraps both classes, and ``unwrapped_fmpy``
    restores both at teardown."""
    return request.param


@pytest.fixture
def seen(model_class: Any, monkeypatch: pytest.MonkeyPatch) -> list[tuple[object, list[float], int]]:
    """Replace the method with a recording stub; monkeypatch restores the real one at teardown."""
    calls: list[tuple[object, list[float], int]] = []

    def stub(self: Any, z: Any, nz: int) -> object:
        calls.append((z, list(z), nz))
        return SENTINEL

    monkeypatch.setattr(model_class, "getEventIndicators", stub)
    return calls


def test_the_guard_zeroes_the_buffer_and_forwards_the_call(model_class, seen):
    indicator_guard.install()
    z = (ctypes.c_double * 3)(1.5, -2.5, 3.5)

    returned = model_class.getEventIndicators(object(), z, 3)

    assert returned is SENTINEL
    assert seen == [(z, [0.0, 0.0, 0.0], 3)]


def test_a_slot_the_fmu_leaves_unwritten_reads_zero(model_class, monkeypatch):
    def writes_all_but_the_last(self: Any, z: Any, nz: int) -> int:
        for index in range(nz - 1):
            z[index] = 10.0 + index
        return 0

    monkeypatch.setattr(model_class, "getEventIndicators", writes_all_but_the_last)
    indicator_guard.install()
    z = (ctypes.c_double * 3)(7.0, 7.0, 7.0)  # stale values from an earlier call

    model_class.getEventIndicators(object(), z, 3)

    assert list(z) == [10.0, 11.0, 0.0]


def test_install_is_idempotent(model_class, seen):
    indicator_guard.install()
    first = model_class.getEventIndicators
    indicator_guard.install()
    assert model_class.getEventIndicators is first


def _bouncing_ball_request(directory: Path, solver: str) -> RunRequest:
    """A Model Exchange request for the FMI 3.0 BouncingBall Reference-FMU, which has one event indicator."""
    directory.mkdir()
    request = RunRequest(
        fmu_path=str(reference_fmu("BouncingBall", "3.0")),
        unzip_dir=str(directory / "fmu"),
        fmi_type="ModelExchange",
        start_time=0.0,
        stop_time=3.0,
        interval=0.01,
        tolerance=1e-6,
        solver=solver,
        start_values={},
        output=["h", "v"],
        cvode_guard=False,
    )
    request.write(directory)
    return request


def _unguarded_result(request: RunRequest) -> Any:
    """Run ``request`` with FMPy directly, without the child and its guards."""
    return fmpy.simulate_fmu(
        request.fmu_path,
        fmi_type=request.fmi_type,
        start_time=request.start_time,
        stop_time=request.stop_time,
        step_size=request.interval,
        output_interval=request.interval,
        relative_tolerance=request.tolerance,
        solver=request.solver,
        output=request.output,
        record_events=True,
        validate=False,
    )


@pytest.fixture
def indicators_reaching_the_fmu(monkeypatch: pytest.MonkeyPatch) -> list[list[float]]:
    """Record the indicator buffer as each ``fmi3GetEventIndicators`` call hands it to the FMU."""
    real = fmpy.fmi3._FMU3.fmi3GetEventIndicators
    buffers: list[list[float]] = []

    @functools.wraps(real)  # FMPy derives the C argument types from the method's annotations
    def recording(self: Any, instance: Any, z: Any, nz: int) -> Any:
        buffers.append([z[index] for index in range(nz)])
        return real(self, instance, z, nz)

    monkeypatch.setattr(fmpy.fmi3._FMU3, "fmi3GetEventIndicators", recording)
    return buffers


@pytest.mark.parametrize("solver", ["CVode", "Euler"])
def test_fmi3_model_exchange_run_is_guarded_and_unchanged(
    unwrapped_fmpy: None, indicators_reaching_the_fmu: list[list[float]], tmp_path: Path, solver: str
) -> None:
    expected = _unguarded_result(_bouncing_ball_request(tmp_path / "unguarded", solver))
    # Both solvers hand earlier indicator values back in, so a zero-only baseline would mean it was guarded.
    assert any(buffer != [0.0] for buffer in indicators_reaching_the_fmu), "the baseline run was guarded"
    indicators_reaching_the_fmu.clear()
    directory = tmp_path / "guarded"
    _bouncing_ball_request(directory, solver)

    assert child.main([str(directory)]) == 0

    assert indicators_reaching_the_fmu and all(buffer == [0.0] for buffer in indicators_reaching_the_fmu)
    result = np.load(directory / child.RESULT_FILE_NAME)
    for name in ("time", "h", "v"):
        np.testing.assert_array_equal(result[name], expected[name])
