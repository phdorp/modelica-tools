"""Unit tests of the ``mtools.testing.Repeated`` mixin: a second, freshly built run."""

import logging
import os
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest
from models.kinematic_vehicle import build_default, settings_default

from mtools.internal.omc.workdir import NO_CACHE_VARIABLE, WORK_DIR_VARIABLE
from mtools.session_config import SimulationRun
from mtools.testing import Experiment, Repeated


def _table(scale: float) -> pd.DataFrame:
    return pd.DataFrame({"time": [0.0, 1.0], "x": np.array([1.0, 2.0]) * scale})


class _StubBase:
    """Minimal stand-in for ``Experiment``/``Experiments``: records the cache variable, no simulation."""

    name: ClassVar[str | list[str]] = "stub"
    results: object
    seen: ClassVar[list[str | None]]
    calls: ClassVar[int]

    @classmethod
    def fetch_experiment(cls, registry):
        cls.seen.append(os.environ.get(NO_CACHE_VARIABLE))
        cls.calls += 1
        if isinstance(cls.name, str):
            cls.results = _table(cls.calls)
        else:
            cls.results = {name: _table(cls.calls if name == "b" else 1) for name in cls.name}


def _stub(**attributes) -> type:
    namespace = {"seen": [], "calls": 0, **attributes}
    return type("Stub", (Repeated, _StubBase), namespace)


@pytest.fixture(autouse=True)
def _no_cache_unset(monkeypatch):
    monkeypatch.delenv(NO_CACHE_VARIABLE, raising=False)


def test_repeat_runs_without_build_cache():
    """The repeat fetch runs with the build cache disabled; the first fetch does not."""
    stub = _stub()
    stub.fetch_experiment(None)
    stub.fetch_repeat(None)
    assert stub.seen == [None, "1"]


def test_cache_variable_unset_after_repeat():
    """The cache variable is unset again after the repeat."""
    stub = _stub()
    stub.fetch_experiment(None)
    stub.fetch_repeat(None)
    assert NO_CACHE_VARIABLE not in os.environ


def test_cache_variable_restored_after_repeat(monkeypatch):
    """A cache variable set before the repeat keeps its value afterwards."""
    monkeypatch.setenv(NO_CACHE_VARIABLE, "0")
    stub = _stub()
    stub.fetch_experiment(None)
    stub.fetch_repeat(None)
    assert stub.seen == ["0", "1"]
    assert os.environ[NO_CACHE_VARIABLE] == "0"


def test_results_keep_first_run():
    """After the repeat, ``results`` still holds the first run and ``repeat_results`` the second."""
    stub = _stub()
    stub.fetch_experiment(None)
    first = stub.results
    stub.fetch_repeat(None)
    assert stub.results is first
    assert stub.repeat_results["x"].tolist() == [2.0, 4.0]


def test_results_kept_when_repeat_fails():
    """A repeat that raises leaves ``results`` holding the first run."""

    class Failing(_stub()):  # type: ignore[misc]
        @classmethod
        def fetch_experiment(cls, registry):
            if cls.calls:
                raise RuntimeError("repeat failed")
            super().fetch_experiment(registry)

    Failing.fetch_experiment(None)
    first = Failing.results
    with pytest.raises(RuntimeError, match="repeat failed"):
        Failing.fetch_repeat(None)
    assert Failing.results is first


def test_repeat_without_rebuild_keeps_cache():
    """With ``rebuild_repeat = False`` the repeat leaves the cache variable alone."""
    stub = _stub(rebuild_repeat=False)
    stub.fetch_experiment(None)
    stub.fetch_repeat(None)
    assert stub.seen == [None, None]


def test_assert_matches_repeat_fails_on_difference():
    """``assert_matches_repeat`` fails when the repeat differs and names the test class and experiment."""
    stub = _stub()
    stub.fetch_experiment(None)
    stub.fetch_repeat(None)  # the stub scales its table per call, so the runs differ
    with pytest.raises(AssertionError, match=r"Stub\(name='stub'\)"):
        stub().assert_matches_repeat()


def test_assert_matches_repeat_names_differing_experiment():
    """For several experiments, the failure names the experiment whose repeat differs."""
    stub = _stub(name=["a", "b"])
    stub.fetch_experiment(None)
    stub.fetch_repeat(None)
    with pytest.raises(AssertionError, match=r"\['b'\]"):
        stub().assert_matches_repeat()


class _Registry:
    """Registry double composing the kinematic vehicle's default run."""

    def compose_experiment(self, name, run_config=None, overrides=None):
        return SimulationRun(build=build_default, settings=settings_default)


def test_repeat_rebuilds_the_model(tmp_path, monkeypatch, caplog):
    """A real repeat builds the model again, bypassing the build cache, and reproduces the first run."""
    monkeypatch.setenv(WORK_DIR_VARIABLE, str(tmp_path / "work"))

    class TestVehicle(Repeated, Experiment):
        name = "default"

    registry = _Registry()
    TestVehicle.fetch_experiment(registry)
    with caplog.at_level(logging.INFO, logger="mtools"):
        TestVehicle.fetch_repeat(registry)

    built = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Built 'KinematicVehicle'")]
    assert len(built) == 1 and "without cache" in built[0]
    TestVehicle().assert_matches_repeat()


@pytest.fixture(scope="module")
def registry():
    return _Registry()


class TestRepeatFixture(Repeated, Experiment):
    """The class-scoped ``run_repeat`` fixture fills ``repeat_results`` after ``run_experiment``."""

    name = "default"

    def test_repeat_results_hold_a_second_run(self):
        """``repeat_results`` is a second solution table, identical to ``results`` in every bit."""
        assert self.repeat_results is not self.results
        self.assert_matches_repeat()
