"""Unit tests of the ``mtools.testing.Repeated`` mixin: a second, freshly built run or sweep."""

import dataclasses
import itertools
import logging
import os
import types
from pathlib import Path
from typing import ClassVar

import hydra_zen
import numpy as np
import pandas as pd
import pytest
from models.kinematic_vehicle import build_default, settings_default

from mtools.hydra_registry import HydraZenRegistry
from mtools.internal.omc.workdir import NO_CACHE_VARIABLE, WORK_DIR_VARIABLE
from mtools.session_config import SimulationRun
from mtools.testing import (Experiment, ExperimentReference, ExperimentSweep,
                            ExperimentSweepReference, Repeated)


def _table(scale: float) -> pd.DataFrame:
    return pd.DataFrame({"time": [0.0, 1.0], "x": np.array([1.0, 2.0]) * scale})


class _StubBase(Experiment):
    """An ``Experiment``/``Experiments`` that records the cache variable and simulates nothing."""

    name = "stub"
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
    stub.fetch_repeat(None, None)
    assert stub.seen == [None, "1"]


def test_cache_variable_unset_after_repeat():
    """The cache variable is unset again after the repeat."""
    stub = _stub()
    stub.fetch_experiment(None)
    stub.fetch_repeat(None, None)
    assert NO_CACHE_VARIABLE not in os.environ


def test_cache_variable_restored_after_repeat(monkeypatch):
    """A cache variable set before the repeat keeps its value afterwards."""
    monkeypatch.setenv(NO_CACHE_VARIABLE, "0")
    stub = _stub()
    stub.fetch_experiment(None)
    stub.fetch_repeat(None, None)
    assert stub.seen == ["0", "1"]
    assert os.environ[NO_CACHE_VARIABLE] == "0"


def test_results_keep_first_run():
    """After the repeat, ``results`` still holds the first run and ``repeat_results`` the second."""
    stub = _stub()
    stub.fetch_experiment(None)
    first = stub.results
    stub.fetch_repeat(None, None)
    assert stub.results is first
    assert stub.repeat_results["x"].tolist() == [2.0, 4.0]


def test_results_kept_when_repeat_fails():
    """A repeat that raises leaves ``results`` holding the first run and the cache variable unset."""

    class Failing(_stub()):  # type: ignore[misc]
        @classmethod
        def fetch_experiment(cls, registry):
            if cls.calls:
                raise RuntimeError("repeat failed")
            super().fetch_experiment(registry)

    Failing.fetch_experiment(None)
    first = Failing.results
    with pytest.raises(RuntimeError, match="repeat failed"):
        Failing.fetch_repeat(None, None)
    assert Failing.results is first
    assert NO_CACHE_VARIABLE not in os.environ


def test_repeat_without_rebuild_keeps_cache():
    """With ``rebuild_repeat = False`` the repeat leaves the cache variable alone."""
    stub = _stub(rebuild_repeat=False)
    stub.fetch_experiment(None)
    stub.fetch_repeat(None, None)
    assert stub.seen == [None, None]


def test_assert_matches_repeat_fails_on_difference():
    """``assert_matches_repeat`` fails when the repeat differs and names the test class and experiment."""
    stub = _stub()
    stub.fetch_experiment(None)
    stub.fetch_repeat(None, None)  # the stub scales its table per call, so the runs differ
    with pytest.raises(AssertionError, match=r"Stub\(name='stub'\)"):
        stub().assert_matches_repeat()


def test_assert_matches_repeat_names_differing_experiment():
    """For several experiments, the failure names the experiment whose repeat differs."""
    stub = _stub(name=["a", "b"])
    stub.fetch_experiment(None)
    stub.fetch_repeat(None, None)
    with pytest.raises(AssertionError, match=r"\['b'\]"):
        stub().assert_matches_repeat()


class _Registry:
    """Registry double composing the kinematic vehicle's default run."""

    def compose_experiment(self, name, run_config=None, overrides=None):
        return SimulationRun(build=build_default, settings=settings_default)


def test_repeat_rebuilds_the_model(tmp_path, tmp_path_factory, monkeypatch, caplog):
    """A real repeat builds the model again, bypassing the build cache, and reproduces the first run."""
    monkeypatch.setenv(WORK_DIR_VARIABLE, str(tmp_path / "work"))

    class TestVehicle(Repeated, Experiment):
        name = "default"

    registry = _Registry()
    TestVehicle.fetch_experiment(registry)
    with caplog.at_level(logging.INFO, logger="mtools"):
        TestVehicle.fetch_repeat(registry, tmp_path_factory)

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


class _RecordingRegistry(_Registry):
    """Records the run config each composition asked for; ``None`` is the candidate's."""

    def __init__(self):
        self.composed = []

    def compose_experiment(self, name, run_config=None, overrides=None):
        self.composed.append(run_config)
        return super().compose_experiment(name, run_config, overrides)


class TestRepeatReferenceFixture(Repeated, ExperimentReference):
    """With a reference base, ``run_repeat`` runs after both models and repeats only the candidate."""

    name = "default"

    @pytest.fixture(scope="class")
    def registry(self):
        return _RecordingRegistry()

    @pytest.fixture(scope="class")
    def reference_run_config(self):
        return "reference"

    def test_only_the_candidate_runs_again(self, registry):
        """The candidate runs, then the reference, then the candidate again."""
        assert registry.composed == [None, "reference", None]
        self.assert_matches_repeat()


class _SweepStub:
    """Replaces the simulated sweep of a sweep base: one table per combination, no simulation.

    From the second candidate sweep of experiment ``"b"`` on, the table of ``phi = 0.2`` differs.
    """

    name: ClassVar[str | list[str]] = "b"
    sweep_params = {"phi": [0.1, 0.2]}
    seen: ClassVar[list[tuple[str, str | None, str | None]]]

    @classmethod
    def run_single_sweep(cls, name, registry, tmp_path_factory, run_config=None):
        repeated = any(earlier[:2] == (name, run_config) for earlier in cls.seen)
        cls.seen.append((name, run_config, os.environ.get(NO_CACHE_VARIABLE)))
        differs = repeated and name == "b"
        return {
            (phi,): _table(2.0 if differs and phi == 0.2 else 1.0)
            for (phi,) in itertools.product(*cls.sweep_params.values())
        }

    @classmethod
    def run_single_reference_sweep(cls, name, registry, reference_run_config, tmp_path_factory):
        return cls.run_single_sweep(name, registry, tmp_path_factory, run_config=reference_run_config)


def _sweep_stub(base: type = ExperimentSweep, **attributes) -> type:
    # The bases are generic aliases, which ``type()`` can't resolve.
    return types.new_class(
        "Stub", (Repeated, _SweepStub, base), exec_body=lambda namespace: namespace.update(seen=[], **attributes)
    )


def test_sweep_repeat_names_the_differing_combination():
    """A sweep is swept again without build cache, and a failure names the combination that differs."""
    stub = _sweep_stub()
    stub.fetch_sweep(None, None)
    first = stub.results
    stub.fetch_repeat(None, None)
    assert stub.results is first
    assert stub.seen == [("b", None, None), ("b", None, "1")]
    with pytest.raises(AssertionError, match=r"Stub\(name='b'\)\[\(0\.2,\)\]"):
        stub().assert_matches_repeat()


def test_several_sweeps_repeat_names_experiment_and_combination():
    """For several sweeps, a failure names the experiment and the combination that differ."""
    stub = _sweep_stub(name=["a", "b"])
    stub.fetch_sweep(None, None)
    stub.fetch_repeat(None, None)
    with pytest.raises(AssertionError, match=r"\['b'\]\[\(0\.2,\)\]"):
        stub().assert_matches_repeat()


def test_reference_sweep_repeats_only_the_candidate():
    """A reference sweep repeats the candidate; the reference is not swept again."""
    stub = _sweep_stub(ExperimentSweepReference)
    stub.fetch_reference_sweep(None, "reference", None)
    reference = stub.reference_results
    stub.fetch_repeat(None, None)
    assert [run_config for _, run_config, _ in stub.seen] == [None, "reference", None]
    assert stub.reference_results is reference


@dataclasses.dataclass
class _NoParameters:
    """Parameter dataclass without any parameter."""


def _slot_registry() -> HydraZenRegistry:
    """Registry of a model whose slot ``c`` has two options, each its own build."""
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": _NoParameters()}, default="default")
    registry.register_slot("c", {"one": "Composition.One", "two": "Composition.Two"}, default="one")
    run = registry.create_run(
        model_name="Composition.Holder",
        model_path=Path(__file__).parents[1] / "omc_backend" / "models" / "Composition.mo",
        name="holder",
        include_experiment_group=True,
    )
    registry.register_experiment(name="default", base_run_config=run)
    registry.add_to_hydra_store()
    return registry


def test_sweep_repeat_rebuilds_every_slot_option(tmp_path, tmp_path_factory, monkeypatch, caplog):
    """A real slot sweep builds each option's model again and reproduces the first sweep."""
    monkeypatch.setenv(WORK_DIR_VARIABLE, str(tmp_path / "work"))

    class TestSlots(Repeated, ExperimentSweep):
        name = "default"
        sweep_slots = {"c": ["one", "two"]}

    registry = _slot_registry()
    TestSlots.fetch_sweep(registry, tmp_path_factory)
    with caplog.at_level(logging.INFO, logger="mtools"):
        TestSlots.fetch_repeat(registry, tmp_path_factory)

    built = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Built 'Composition.Holder'")]
    assert len(built) == 2 and all("without cache" in message for message in built)
    assert set(TestSlots.repeat_results) == {("one",), ("two",)}
    TestSlots().assert_matches_repeat()


class TestRepeatSweepFixture(Repeated, ExperimentSweep):
    """The class-scoped ``run_repeat`` fixture fills ``repeat_results`` after ``run_sweep``."""

    name = "default"
    sweep_slots = {"c": ["one", "two"]}

    @pytest.fixture(scope="class")
    def registry(self):
        return _slot_registry()

    def test_repeat_results_hold_a_second_sweep(self):
        """``repeat_results`` is a second sweep, identical to ``results`` in every bit."""
        assert self.repeat_results is not self.results
        self.assert_matches_repeat()
