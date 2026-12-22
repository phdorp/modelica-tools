"""The map from a slot path to its Hydra group, which the stale class choice hint names."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import hydra_zen
import pytest
from hydra.core.config_store import ConfigStore

from mtools.errors import ConfigError
from mtools.hydra_registry import HydraZenRegistry, SlotOption, SlotRef
from mtools.internal import hydra_state, sim_tools

MODEL = Path(__file__).parents[1] / "omc_backend" / "models" / "Composition.mo"


@dataclasses.dataclass
class NoParameters:
    """Parameter dataclass without any parameter."""

    c: Any = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class TwoParams:
    """Parameters of the option ``two``."""

    k: float = 1.0


def _store_slot(group: str, path: str, option: str = "one") -> None:
    ConfigStore.instance().store(name=option, node={path: "Composition.One"}, group=f"build/slot/{group}")


def test_a_run_without_class_choices_does_not_read_the_store(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> dict[str, str]:
        raise AssertionError("the slot groups were read")

    monkeypatch.setattr(sim_tools, "_slot_groups", fail)
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": NoParameters()}, default="default")
    registry.create_run(model_name="Composition.Holder", model_path=MODEL, name="holder")
    with registry.activated():
        result = sim_tools.simulate_run(registry.compose("holder", []))
    assert result["Composition.Holder"].iloc[-1]["cy"] == 1.0


def test_each_slot_path_maps_to_its_group() -> None:
    with hydra_state.config_store_scope():
        _store_slot("c", "c")
        _store_slot("filter", "c.filter")
        assert sim_tools._slot_groups() == {"c": "build/slot/c", "c.filter": "build/slot/filter"}


@pytest.mark.parametrize("build", ["x", 3, None, ["slot"]])
def test_a_build_entry_that_is_not_a_group_has_no_slots(build: Any) -> None:
    with hydra_state.config_store_scope():
        ConfigStore.instance().repo["build"] = build
        assert sim_tools._slot_groups() == {}


@pytest.mark.parametrize("slot", ["x", 3, None, ["c"]])
def test_a_slot_entry_that_is_not_a_group_has_no_slots(slot: Any) -> None:
    with hydra_state.config_store_scope():
        ConfigStore.instance().repo["build"] = {"slot": slot}
        assert sim_tools._slot_groups() == {}


@pytest.mark.parametrize("node", ["abc", 3, ["c"], None])
def test_an_option_node_that_is_not_a_mapping_is_skipped_and_the_rest_is_read(node: Any) -> None:
    with hydra_state.config_store_scope():
        _store_slot("c", "c")
        ConfigStore.instance().repo["build"]["slot"]["odd"] = {"odd.yaml": SimpleNamespace(node=node, group="build/slot/odd")}
        assert sim_tools._slot_groups() == {"c": "build/slot/c"}


def test_a_path_with_two_slot_groups_is_left_out() -> None:
    with hydra_state.config_store_scope():
        _store_slot("c", "c")
        _store_slot("other", "c")
        _store_slot("filter", "c.filter")
        assert sim_tools._slot_groups() == {"c.filter": "build/slot/filter"}


def test_a_path_with_two_slot_groups_gets_the_plain_hint() -> None:
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": NoParameters()}, default="default")
    registry.register_slot("c", {"two": "Composition.Two"})
    registry.register_slot("c.filter", {"five": "Composition.FilterFive"}, name="filter")
    registry.register_slot("c.filter", {"five": "Composition.FilterFive"}, name="filter2")
    registry.create_run(model_name="Composition.Holder", model_path=MODEL, name="holder")
    with registry.activated():
        cfg = registry.compose("holder", ["build/slot/c=two", "build/slot/filter=five"])
        with pytest.raises(ConfigError) as exc:
            sim_tools.simulate_run(cfg)
    assert exc.value.diagnostics.endswith("remove 'c.filter' from build.class_choices")


def test_the_hint_map_finds_the_path_of_a_parameter_option() -> None:
    @dataclasses.dataclass
    class Params:
        c: TwoParams = dataclasses.field(default_factory=TwoParams)

    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": Params()}, default="default")
    registry.register_slot(
        SlotRef("c", TwoParams), {"two": SlotOption("Composition.Two", TwoParams()), "one": "Composition.One"}
    )
    with registry.activated():
        assert sim_tools._slot_groups() == {"c": "build/slot/c"}


def test_a_plain_slot_whose_path_is_build_is_read() -> None:
    with hydra_state.config_store_scope():
        _store_slot("build", "build")
        assert sim_tools._slot_groups() == {"build": "build/slot/build"}


def test_an_option_node_with_build_but_no_class_choices_is_skipped_and_the_next_option_read() -> None:
    with hydra_state.config_store_scope():
        ConfigStore.instance().store(
            name="a", node={"build": {"other": 1}, "settings": {}}, group="build/slot/c"
        )
        _store_slot("c", "c", option="b")
        assert sim_tools._slot_groups() == {"c": "build/slot/c"}
