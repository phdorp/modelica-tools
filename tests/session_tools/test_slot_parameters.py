"""A slot option with parameters: a parameter only the chosen class has reaches the result."""

from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import hydra_zen

from mtools.hydra_registry import HydraZenRegistry, SlotOption, SlotRef
from mtools.internal.sim_tools import simulate_run
from mtools.session_config import SimulationRun
from mtools.sim_tools import simulate

MODEL = Path(__file__).parents[1] / "omc_backend" / "models" / "Composition.mo"


@dataclass
class ComponentParams:
    """Parameters shared by the options for slot ``c``."""


@dataclass
class TwoParams(ComponentParams):
    """Parameters only ``Composition.Two`` has."""

    onlyTwo: float = 7.0


@dataclass
class Params:
    c: ComponentParams = field(default_factory=ComponentParams)


@cache
def _registry_and_run() -> tuple[HydraZenRegistry, type[SimulationRun]]:
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": Params()}, default="default")
    registry.register_slot(
        SlotRef("c", ComponentParams),
        {"one": "Composition.One", "two": SlotOption("Composition.Two", TwoParams())},
        default="two",
    )
    run = registry.create_run(model_name="Composition.Holder", model_path=MODEL, name="holder")
    return registry, run


def _last_cy(overrides: list[str]) -> float:
    registry, _ = _registry_and_run()
    with registry.activated():
        result = simulate_run(registry.compose("holder", overrides))
    return float(result["Composition.Holder"].iloc[-1]["cy"])


def test_a_chosen_class_only_parameter_reaches_the_result() -> None:
    assert _last_cy([]) == 7.0
    assert _last_cy(["settings.parameters.c.onlyTwo=3.0"]) == 3.0


def test_selecting_the_plain_option_runs_without_parameters() -> None:
    assert _last_cy(["build/slot/c=one"]) == 1.0


def test_a_multirun_over_the_options_gives_each_job_its_parameters(tmp_path: Path) -> None:
    registry, run = _registry_and_run()

    results = simulate(
        run,
        overrides=["build/slot/c=one,two"],
        multirun=True,
        registry=registry,
        sweep_dir=str(tmp_path),
    )

    assert len(results) == 2
    by_class = {dict(r.config.build.class_choices)["c"]: r for r in results}
    two = by_class["Composition.Two"]
    one = by_class["Composition.One"]
    assert two.solutions["Composition.Holder"].iloc[-1]["cy"] == 7.0
    assert two.config.settings.parameters.c.onlyTwo == 7.0
    assert one.solutions["Composition.Holder"].iloc[-1]["cy"] == 1.0
    assert hydra_zen.instantiate(one.config.settings.parameters.c) == ComponentParams()
