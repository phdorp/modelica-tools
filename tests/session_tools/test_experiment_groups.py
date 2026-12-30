"""Experiments that supply groups omitted by a run config."""

import dataclasses
from pathlib import Path

import hydra_zen
import pytest
from hydra.errors import ConfigCompositionException

from mtools.hydra_registry import HydraZenRegistry, SlotOption, SlotRef
from mtools.session_config import Build, RunSettings, SimulationRun


@dataclasses.dataclass
class Inner:
    x: float = 1.0


@dataclasses.dataclass
class Outer:
    inner: Inner = dataclasses.field(default_factory=Inner)


@dataclasses.dataclass
class Sub(Inner):
    y: float = 5.0


@pytest.fixture
def registry() -> HydraZenRegistry:
    return HydraZenRegistry(store=hydra_zen.ZenStore())


@dataclasses.dataclass
class Block:
    leaf: Inner = dataclasses.field(default_factory=Inner)
    k: float = 0.0


@dataclasses.dataclass
class BlockOuter:
    unit: Block = dataclasses.field(default_factory=Block)


def _experiment_run(registry: HydraZenRegistry, name: str = "run", selections: dict | None = None):
    return registry.create_run(
        model_name="M", model_path=Path("M.mo"), name=name, include_experiment_group=True, selections=selections
    )


def test_experiment_override_fills_default_factory_field(registry):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    run_config = _experiment_run(registry)
    registry.register_experiment(
        name="filled", base_run_config=run_config, overrides={"settings/parameters/inner": Inner(x=3.0)}
    )

    cfg = registry.compose_experiment("filled")

    assert cfg.settings.parameters.inner.x == 3.0
    assert registry.compose("run").settings.parameters.inner.x == 1.0


def test_experiment_selects_an_option_of_an_unlisted_group(registry):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    registry.register_group_options("settings/parameters/inner", {"two": Inner(x=2.0), "four": Inner(x=4.0)})
    run_config = _experiment_run(registry)
    registry.register_experiment(
        name="two", base_run_config=run_config, selections={"settings/parameters/inner": "two"}
    )

    selected = registry.compose_experiment("two")
    overridden = registry.compose_experiment("two", overrides=["settings/parameters/inner=four"])

    assert selected.settings.parameters.inner.x == 2.0
    assert overridden.settings.parameters.inner.x == 4.0


def test_experiment_selection_wins_over_an_override_of_an_unlisted_group(registry):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    registry.register_group_option("settings/parameters/inner", "two", Inner(x=2.0))
    registry.register_experiment(
        name="both", base_run_config=_experiment_run(registry),
        selections={"settings/parameters/inner": "two"}, overrides={"settings/parameters/inner": Inner(x=3.0)},
    )

    assert registry.compose_experiment("both").settings.parameters.inner.x == 2.0


def test_experiment_override_of_a_listed_group_replaces_its_option(registry):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    registry.register_group_option("settings/parameters/inner", "sub", Sub(x=2.0), default=True)
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/inner": Inner(x=3.0)},
    )

    assert registry.compose_experiment("filled").settings.parameters.inner.x == 3.0


def test_experiment_applies_the_deeper_of_two_unlisted_groups_last(registry):
    registry.register_group_option("settings/parameters", "root", BlockOuter(), default=True)
    registry.register_experiment(
        name="both", base_run_config=_experiment_run(registry),
        overrides={
            "settings/parameters/unit/leaf": Inner(x=5.0),
            "settings/parameters/unit": Block(leaf=Inner(x=9.0), k=6.0),
        },
    )

    unit = registry.compose_experiment("both").settings.parameters.unit

    assert (unit.leaf.x, unit.k) == (5.0, 6.0)


def test_experiment_does_not_append_a_block_over_a_listed_group_inside_it(registry):
    registry.register_group_option("settings/parameters", "root", BlockOuter(), default=True)
    registry.register_group_option("settings/parameters/unit/leaf", "five", Inner(x=5.0), default=True)
    registry.register_experiment(
        name="unit", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/unit": Block(leaf=Inner(x=9.0))},
    )

    with pytest.raises(ConfigCompositionException, match="No match in the defaults list"):
        registry.compose_experiment("unit")


def test_experiment_does_not_append_over_slot_parameters(registry):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    registry.register_slot(SlotRef("inner", Inner), {"lib": SlotOption("Lib.A", Inner(x=5.0))}, default="lib")
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/inner": Inner(x=3.0)},
    )

    with pytest.raises(ConfigCompositionException, match="No match in the defaults list"):
        registry.compose_experiment("filled")


@pytest.mark.parametrize("listed_first", [False, True])
def test_experiment_overrides_the_group_when_one_run_config_lists_it(registry, listed_first):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    group = "settings/parameters/inner"
    registry.register_group_option(group, "sub", Sub(x=2.0))
    runs = {"unlisted": None, "listed": {group: "sub"}}
    names = sorted(runs, reverse=not listed_first)
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry, names[0], runs[names[0]]),
        overrides={group: Inner(x=3.0)},
    )
    _experiment_run(registry, names[1], runs[names[1]])

    assert registry.compose_experiment("filled", run_config="listed").settings.parameters.inner.x == 3.0
    with pytest.raises(ConfigCompositionException, match="No match in the defaults list"):
        registry.compose_experiment("filled", run_config="unlisted")


def test_experiment_overrides_a_group_that_an_option_lists(registry):
    outer = hydra_zen.make_config(inner={"x": 1.0}, hydra_defaults=["_self_", {"inner": "two"}])
    registry.register_group_option("settings/parameters", "outer", outer, default=True)
    registry.register_group_option("settings/parameters/inner", "two", Inner(x=2.0))
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/inner": Inner(x=3.0)},
    )

    assert registry.compose_experiment("filled").settings.parameters.inner.x == 3.0


@pytest.mark.parametrize("late", [False, True], ids=["before_the_experiment", "after_the_experiment"])
def test_an_option_with_its_own_defaults_can_follow_an_experiment(registry, late):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    registry.register_group_option("settings/parameters/inner", "two", Inner(x=2.0))
    listing = hydra_zen.make_config(inner={"x": 1.0}, hydra_defaults=["_self_", {"inner": "two"}])

    def register_listing():
        registry.register_group_option("settings/parameters", "listing", listing)

    if not late:
        register_listing()
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/inner": Inner(x=3.0)},
    )
    if late:
        register_listing()

    cfg = registry.compose_experiment("filled", overrides=["settings/parameters=listing"])

    assert cfg.settings.parameters.inner.x == 3.0


def test_experiment_does_not_add_a_global_group(registry):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    registry.register_group_option("settings/parameters/inner", "two", Inner(x=2.0), default=True)
    registry.register_group_name("_global_", "scenario")
    registry.register_group_option("scenario", "s", {"settings": {"parameters": {"inner": {"x": 9.0}}}})
    registry.register_experiment(
        name="global", base_run_config=_experiment_run(registry), selections={"scenario": "s"}
    )

    with pytest.raises(ConfigCompositionException, match="No match in the defaults list"):
        registry.compose_experiment("global")


def test_experiment_overrides_a_listed_parent_and_adds_its_child(registry):
    registry.register_group_options("settings/parameters", {"base": Outer(), "other": Outer(Inner(4))}, default="base")
    registry.register_experiment(
        name="mixed", base_run_config=_experiment_run(registry),
        selections={"settings/parameters": "other"}, overrides={"settings/parameters/inner": Inner(x=3.0)},
    )

    assert registry.compose_experiment("mixed").settings.parameters.inner.x == 3.0


@pytest.mark.parametrize(("group", "option"), [
    ("other", hydra_zen.make_config(hydra_defaults=["_self_"])),
    ("settings/parameters", {"defaults": ["_self_"]}),
    ("settings/parameters", {"defaults": []}),
])
def test_unrelated_defaults_leave_a_published_experiment_alone(registry, group, option):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/inner": Inner(x=3.0)},
    )
    registry.add_to_hydra_store()
    registry.register_group_option(group, "unused", option)
    registry.add_to_hydra_store()

    assert registry.compose_experiment("filled").settings.parameters.inner.x == 3.0


def test_relocated_option_can_list_the_experiment_group_to_override(registry):
    group = "settings/parameters/inner"
    registry.register_group_option("settings/parameters", "outer", Outer())
    registry.register_group_option("scenario", "base", {"defaults": ["_self_", {f"/{group}": "two"}]})
    registry.register_group_option(group, "two", Inner(x=2.0))
    run = hydra_zen.make_config(
        bases=(SimulationRun,),
        build=Build(model_name="M", model_path=Path("M.mo")),
        settings=RunSettings(parameters=hydra_zen.MISSING),
        hydra_defaults=["_self_", {"settings/parameters": "outer"}, {"scenario@_global_": "base"}, {"experiment": None}],
    )
    registry.register_run_config("run", run)
    registry.register_experiment(name="filled", base_run_config=run, overrides={group: Inner(x=3.0)})

    assert registry.compose("run").settings.parameters.inner.x == 2.0
    assert registry.compose_experiment("filled").settings.parameters.inner.x == 3.0


@pytest.mark.parametrize("entry", [
    {"scenario@settings.parameters.unit.leaf": "five"},
    "scenario/five@_global_.settings.parameters.unit.leaf",
])
def test_experiment_does_not_append_over_a_relocated_leaf(registry, entry):
    registry.register_group_option("settings/parameters", "root", BlockOuter())
    registry.register_group_option("scenario", "five", {"x": 5.0})
    run = hydra_zen.make_config(
        bases=(SimulationRun,),
        build=Build(model_name="M", model_path=Path("M.mo")),
        settings=RunSettings(parameters=hydra_zen.MISSING),
        hydra_defaults=["_self_", {"settings/parameters": "root"}, entry, {"experiment": None}],
    )
    registry.register_run_config("run", run)
    registry.register_experiment(
        name="unit", base_run_config=run, overrides={"settings/parameters/unit": Block(leaf=Inner(x=9.0))},
    )

    assert registry.compose("run").settings.parameters.unit.leaf.x == 5.0
    with pytest.raises(ConfigCompositionException, match="No match in the defaults list"):
        registry.compose_experiment("unit")

    registry.register_group_option("build/omc_flags", "flags", {"flag": "present"})
    registry.register_experiment(name="other", base_run_config=run, selections={"build/omc_flags": "flags"})

    assert registry.compose_experiment("other").build.omc_flags.flag == "present"
