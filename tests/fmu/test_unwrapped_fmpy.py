"""The ``unwrap_fmpy`` helper, which the ``unwrapped_fmpy`` fixture delegates to, strips mtools'
wrappers from FMPy while a test runs and puts back exactly what it found when its patch is undone."""

from typing import Any

import fmpy.fmi2
import fmpy.fmi3
import fmpy.sundials
import pytest

from mtools.internal.fmu import cvode_guard, indicator_guard, status_logging
from tests.fmu.conftest import unwrap_fmpy

PATCHED = (
    (fmpy.fmi2.FMU2Model, "getEventIndicators"),
    (fmpy.fmi3.FMU3Model, "getEventIndicators"),
    (fmpy.fmi2._FMU2, "instantiate"),
    (fmpy.sundials.CVodeSolver, "step"),
)


def test_teardown_restores_every_wrapper_and_status_logging_list(monkeypatch: pytest.MonkeyPatch):
    # Let this test's own monkeypatch put FMPy back as it found it, whatever the installs below do.
    for owner, name in PATCHED:
        monkeypatch.setattr(owner, name, getattr(owner, name))
    saved_lists = (list(status_logging._selected), list(status_logging._reporter))

    def report(categories: list[str], error: Exception) -> None:
        raise AssertionError("not called")

    try:
        indicator_guard.install()
        cvode_guard.install()
        status_logging.install(["logStatusWarning"], report)
        selected, reporter = status_logging._selected, status_logging._reporter
        selected[:] = ["logStatusWarning"]
        reporter[:] = [report]
        wrapped: list[Any] = [getattr(owner, name) for owner, name in PATCHED]

        with pytest.MonkeyPatch.context() as fixture_patch:
            unwrap_fmpy(fixture_patch)

            for (owner, name), before in zip(PATCHED, wrapped):
                assert getattr(owner, name) is not before, f"{owner.__name__}.{name} is still wrapped"
            assert status_logging._selected == [] and status_logging._reporter == []

        for (owner, name), before in zip(PATCHED, wrapped):
            assert getattr(owner, name) is before, f"{owner.__name__}.{name} is not restored"
        assert status_logging._selected is selected and selected == ["logStatusWarning"]
        assert status_logging._reporter is reporter and reporter == [report]
    finally:
        status_logging._selected[:] = saved_lists[0]
        status_logging._reporter[:] = saved_lists[1]
