"""A multirun over slots: each job builds and runs the class its slot options select."""

import dataclasses
import itertools
from pathlib import Path

import hydra_zen
import pytest
from omegaconf import OmegaConf

from mtools.errors import ConfigError
from mtools.hydra_registry import HydraZenRegistry
from mtools.internal.sim_tools import simulate_run
from mtools.sim_tools import SweepResult, simulate

MODEL = Path(__file__).parents[1] / "omc_backend" / "models" / "Composition.mo"
CLASSES = {"one": "Composition.One", "two": "Composition.Two"}
LAST_OUTPUT = {"one": 1.0, "two": 20.0}


@dataclasses.dataclass
class NoParameters:
    """Parameter dataclass without any parameter."""


def test_multirun_over_two_slots_runs_every_combination(tmp_path: Path) -> None:
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": NoParameters()}, default="default")
    registry.register_slot("c", CLASSES, default="one")
    registry.register_slot("M", CLASSES, default="one")
    run = registry.create_run(model_name="Composition.Holder", model_path=MODEL, name="holder")

    results = simulate(
        run,
        overrides=["build/slot/c=one,two", "build/slot/m=one,two"],
        multirun=True,
        registry=registry,
        sweep_dir=str(tmp_path),
    )

    assert len(results) == 4
    outputs: dict[tuple[str, str], tuple[float, float]] = {}
    for result in results:
        choices = dict(result.config.build.class_choices)
        last = result.solutions["Composition.Holder"].iloc[-1]
        outputs[(choices["c"], choices["M"])] = (last["cy"], last["my"])
    expected = {
        (CLASSES[c], CLASSES[m]): (LAST_OUTPUT[c], LAST_OUTPUT[m]) for c, m in itertools.product(CLASSES, repeat=2)
    }
    assert outputs == expected


def test_a_multirun_fills_choices_with_the_slot_options(tmp_path: Path) -> None:
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": NoParameters()}, default="default")
    registry.register_slot("c", CLASSES, default="one")
    registry.register_slot("M", CLASSES, default="one")
    run = registry.create_run(model_name="Composition.Holder", model_path=MODEL, name="holder")

    results = simulate(
        run,
        overrides=["build/slot/c=one,two", "build/slot/m=one,two"],
        multirun=True,
        registry=registry,
        sweep_dir=str(tmp_path),
    )

    assert len(results) == 4
    combinations = {(r.choices["build/slot/c"], r.choices["build/slot/m"]) for r in results}
    assert combinations == set(itertools.product(("one", "two"), repeat=2))
    for result in results:
        assert not any(key.startswith("hydra/") for key in result.choices)
        assert CLASSES[result.choices["build/slot/c"]] == result.config.build.class_choices["c"]


def test_a_sweep_result_without_choices_constructs() -> None:
    assert SweepResult(config=OmegaConf.create({}), solutions={}).choices == {}


FILTER ={"five": "Composition.FilterFive"}


def _nested_registry() -> HydraZenRegistry:
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": NoParameters()}, default="default")
    registry.register_slot("c", {"two": "Composition.Two", "filtered": "Composition.WithFilter"})
    registry.register_slot("c.filter", FILTER, name="filter")
    registry.create_run(model_name="Composition.Holder", model_path=MODEL, name="holder")
    return registry


def test_a_stale_nested_choice_through_a_registry_names_the_slot_group() -> None:
    registry = _nested_registry()
    with registry.activated():
        cfg = registry.compose("holder", ["build/slot/c=two", "build/slot/filter=five"])
        with pytest.raises(ConfigError) as exc:
            simulate_run(cfg)
    assert exc.value.diagnostics == (
        "build.class_choices.c.filter: 'c' is 'Composition.Two', which has no replaceable element 'filter'; "
        "remove it with ~build/slot/filter"
    )


def test_the_hint_falls_back_without_an_active_store() -> None:
    registry = _nested_registry()
    cfg = registry.compose("holder", ["build/slot/c=two", "build/slot/filter=five"])
    with pytest.raises(ConfigError) as exc:
        simulate_run(cfg)
    assert exc.value.diagnostics == (
        "build.class_choices.c.filter: 'c' is 'Composition.Two', which has no replaceable element 'filter'; "
        "remove 'c.filter' from build.class_choices"
    )


def test_a_valid_composition_through_a_registry_still_runs() -> None:
    registry = _nested_registry()
    with registry.activated():
        cfg = registry.compose("holder", ["build/slot/c=filtered", "build/slot/filter=five"])
        result = simulate_run(cfg)
    assert result["Composition.Holder"].iloc[-1]["cy"] == 105.0


def test_a_stale_choice_in_a_multirun_job_names_the_slot_group(tmp_path: Path) -> None:
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": NoParameters()}, default="default")
    registry.register_slot("c", {"two": "Composition.Two", "filtered": "Composition.WithFilter"})
    registry.register_slot("c.filter", FILTER, name="filter")
    run = registry.create_run(model_name="Composition.Holder", model_path=MODEL, name="holder")
    with pytest.raises(ConfigError) as exc:
        simulate(
            run,
            overrides=["build/slot/c=two,filtered", "build/slot/filter=five"],
            multirun=True,
            registry=registry,
            sweep_dir=str(tmp_path),
        )
    assert "remove it with ~build/slot/filter" in exc.value.diagnostics
