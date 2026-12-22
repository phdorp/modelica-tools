import hashlib
import logging
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from mtools.internal.fmu import cvode_guard, indicator_guard, status_logging
from mtools.internal.omc import build, workdir
from mtools.internal.omc.config import BuildConfig, FmuExportConfig
from tests.fmu.fmu_models import MODEL_PATH


@pytest.fixture(scope="module", autouse=True)
def work_dir(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Keep run directories under pytest's temporary directory, one work directory per test file."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv(workdir.WORK_DIR_VARIABLE, str(tmp_path_factory.mktemp("work")))
        yield


@pytest.fixture(scope="module")
def exported_fmu(tmp_path_factory: pytest.TempPathFactory, work_dir: None) -> Callable[..., Path]:
    """Return ``export(model, fmu_type="me", **build) -> Path``, which exports ``model`` of
    ``FmuTests.mo`` through the build cache and returns a copy of its ``model.fmu``."""
    directory = tmp_path_factory.mktemp("exported")

    def export(model: str, fmu_type: str = "me", **build_fields: Any) -> Path:
        config = BuildConfig(model_path=MODEL_PATH, model_name=model, fmu=FmuExportConfig(fmu_type), **build_fields)
        # One file per config: two calls that differ only in build fields don't overwrite each other.
        key = hashlib.sha256(repr(config).encode()).hexdigest()[:12]
        with build.build(config) as built:
            copy = Path(shutil.copy(built.fmu_path, directory / f"{model}-{fmu_type}-{key}.fmu"))
        return copy

    return export


@pytest.fixture
def fresh_work_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """An empty work directory (no cached builds) for this test alone; INFO logs captured."""
    monkeypatch.setenv(workdir.WORK_DIR_VARIABLE, str(tmp_path / "work"))
    caplog.set_level(logging.INFO)


def unwrap_fmpy(patch: pytest.MonkeyPatch) -> None:
    """Strip mtools' wrappers from FMPy and empty the status-logging lists, through ``patch``.

    Undoing ``patch`` puts back exactly what was found.
    """
    import fmpy.fmi2
    import fmpy.fmi3
    import fmpy.sundials

    marks = (indicator_guard._INSTALLED_MARK, status_logging._INSTALLED_MARK, cvode_guard._INSTALLED_MARK)
    for owner, name in (
        (fmpy.fmi2.FMU2Model, "getEventIndicators"),
        (fmpy.fmi3.FMU3Model, "getEventIndicators"),
        (fmpy.fmi2._FMU2, "instantiate"),
        (fmpy.sundials.CVodeSolver, "step"),
    ):
        method = getattr(owner, name)
        while any(getattr(method, mark, False) for mark in marks):
            method = method.__wrapped__
        patch.setattr(owner, name, method)
    patch.setattr(status_logging, "_selected", [])
    patch.setattr(status_logging, "_reporter", [])


@pytest.fixture
def unwrapped_fmpy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo the wrappers an in-process ``child.main`` installs on FMPy, and restore them at teardown.

    The child installs its guards and status logging process-wide and never removes them, so
    without this fixture one in-process child would leave them on for every later test on the
    worker, and a test of an unguarded run would silently be guarded.
    """
    unwrap_fmpy(monkeypatch)
