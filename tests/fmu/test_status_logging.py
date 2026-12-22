"""The child switches on FMI logging for the status categories an FMU declares, and no others."""

import inspect
from collections.abc import Callable
from typing import Any

import pytest

from mtools.errors import SimulationError
from mtools.internal.fmu import child, status_logging
from mtools.internal.fmu.status_logging import status_categories
from tests.fmu.helpers import reference_fmu, simulate_exported, simulate_given


def test_only_declared_status_categories_are_selected():
    declared = ["logAll", "logStatusFatal", "logFmi2Call", "logStatusWarning", "logEvents", "logStatusError"]
    assert status_categories(declared) == ["logStatusFatal", "logStatusWarning", "logStatusError"]


def test_no_status_category_leaves_logging_unchanged():
    assert status_categories(["logAll", "logEvents"]) == []
    assert status_categories([]) == []


def _ignore(*_: Any) -> None:
    """A report callback for tests that don't expect a refusal."""


def _stub_fmu(monkeypatch: pytest.MonkeyPatch, set_debug_logging: Callable[..., Any]) -> list:
    """Stub FMPy's FMI 2.0 ``instantiate`` and ``setDebugLogging``; return the list ``instantiate`` records into."""
    from fmpy.fmi2 import _FMU2

    calls: list = []
    monkeypatch.setattr(_FMU2, "instantiate", lambda self, *a, **k: calls.append("instantiate"))
    monkeypatch.setattr(_FMU2, "setDebugLogging", set_debug_logging, raising=False)
    monkeypatch.setattr(status_logging, "_selected", [])
    return calls


def test_install_sets_debug_logging_after_instantiate_and_is_idempotent(monkeypatch: pytest.MonkeyPatch):
    from fmpy.fmi2 import _FMU2

    calls = _stub_fmu(monkeypatch, lambda self, on, cats: calls.append((on, list(cats))))
    status_logging.install(["logAll", "logStatusFatal"], _ignore)
    status_logging.install(["logStatusFatal", "logStatusError"], _ignore)
    _FMU2.instantiate(_FMU2.__new__(_FMU2))
    assert calls == ["instantiate", (True, ["logStatusFatal", "logStatusError"])]


def test_fmpy_still_has_the_calls_the_wrapper_makes():
    from fmpy.fmi2 import _FMU2

    assert callable(_FMU2.instantiate)
    assert list(inspect.signature(_FMU2.setDebugLogging).parameters) == ["self", "loggingOn", "categories"]


def test_no_status_category_never_calls_set_debug_logging(monkeypatch: pytest.MonkeyPatch):
    from fmpy.fmi2 import _FMU2

    calls = _stub_fmu(monkeypatch, lambda self, on, cats: calls.append("setDebugLogging"))
    status_logging.install(["logAll"], _ignore)
    _FMU2.instantiate(_FMU2.__new__(_FMU2))
    assert calls == ["instantiate"]


def _refused_note(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[list, str]:
    from fmpy.fmi1 import FMICallException
    from fmpy.fmi2 import _FMU2

    def refuse(self: Any, on: bool, cats: list) -> None:
        raise FMICallException("fmi2SetDebugLogging", 3)

    calls = _stub_fmu(monkeypatch, refuse)
    status_logging.install(["logStatusFatal", "logStatusError"], child.report_refused_logging)
    _FMU2.instantiate(_FMU2.__new__(_FMU2))
    return calls, capsys.readouterr().out


def test_failing_set_debug_logging_leaves_the_run_going_and_prints_one_note(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    calls, out = _refused_note(monkeypatch, capsys)
    assert calls == ["instantiate"]
    lines = out.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("FMI | note | setDebugLogging | ")
    assert "logStatusFatal, logStatusError" in lines[0]
    assert "fmi2SetDebugLogging failed with status 3" in lines[0]


def test_refusal_note_is_in_failure_diagnostics_but_not_in_warnings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    from mtools.internal.fmu.diagnostics import (failure_diagnostics,
                                                 warning_entries)

    _, out = _refused_note(monkeypatch, capsys)
    output = out + "mtools-fmu-exception | RuntimeError: boom\n"
    assert out.strip() in failure_diagnostics(output).splitlines()
    assert warning_entries(out) == []


@pytest.mark.parametrize("fmi_version, name", [("2.0", "Dahlquist"), ("3.0", "Dahlquist"), ("2.0", "BouncingBall")])
def test_reference_fmus_still_run(fmi_version: str, name: str):
    result = simulate_given(reference_fmu(name, fmi_version))
    assert len(next(iter(result.values()))) > 1


def test_model_exchange_run_of_an_omc_fmu_reports_its_status_messages():
    # An OMC FMU logs this model error only with its logStatusWarning category switched on.
    with pytest.raises(SimulationError) as error:
        simulate_exported("FmuTests.SqrtFails", fmu_type="me")
    prefix = "FMI | warning | logStatusWarning | The following assertion has been violated at time"
    assert any(line.startswith(prefix) for line in error.value.diagnostics.splitlines())


def test_refusal_note_is_not_taken_for_the_failed_fmi_call(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    from mtools.internal.fmu.diagnostics import failure_diagnostics

    _, note = _refused_note(monkeypatch, capsys)
    real = "fmi2GetDerivatives failed with status 3 (error)"
    lines = failure_diagnostics(f"{note}{real}\nmtools-fmu-exception | FMICallException: {real}.\n").splitlines()
    assert note.strip() in lines
    assert real in lines
