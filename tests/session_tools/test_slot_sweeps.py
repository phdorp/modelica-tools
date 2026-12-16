"""A multirun over slots: each job builds and runs the class its slot options select."""

import dataclasses
import itertools
from pathlib import Path

import hydra_zen

from mtools.hydra_registry import HydraZenRegistry
from mtools.sim_tools import simulate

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
