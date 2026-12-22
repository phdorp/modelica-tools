# mypy: warn_unused_ignores=True
"""Typed slot registrations through the public registry interface."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, make_dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from hydra import compose, initialize
from hydra.core.config_store import ConfigStore
from hydra.errors import ConfigCompositionException
from hydra_zen import MISSING, ZenStore
from omegaconf import OmegaConf

from mtools.hydra_registry import HydraZenRegistry, SlotOption, SlotRef
from mtools.session_config import Build, RunSettings, SimulationRun


@dataclass
class VehicleParameters:
    k: float = 1.0


@dataclass
class LagParameters(VehicleParameters):
    tau: float = 2.0


@dataclass
class OtherVehicleParameters(VehicleParameters):
    factor: float = 3.0


@dataclass
class UnrelatedParameters:
    k: float = 1.0


@dataclass
class Wrapper:
    vehicle: VehicleParameters = field(default_factory=VehicleParameters)


@dataclass
class UntypedWrapper:
    vehicle: Any = field(default_factory=VehicleParameters)


@dataclass
class FactorySettings(RunSettings):
    parameters: Any = field(default_factory=Wrapper)


if TYPE_CHECKING:
    def _check_registration_types(registry: HydraZenRegistry) -> None:
        ref = SlotRef("vehicle", VehicleParameters)
        lag = SlotOption("Lib.Lag", LagParameters())
        plain = SlotOption("Lib.Plain")
        plain_none = SlotOption("Lib.Plain", None)
        registry.register_slot(ref, {
            "string": "Lib.Plain",
            "plain": plain,
            "plain_none": plain_none,
            "lag": lag,
            "other": SlotOption("Lib.Other", OtherVehicleParameters()),
            "base": SlotOption("Lib.Base", VehicleParameters()),
            "empty": SlotOption("Lib.Plain"),
        })
        registry.register_slot("vehicle", {"unrelated": SlotOption("Lib.Other", UnrelatedParameters())})
        registry.register_slot(ref, {"bad": SlotOption("Lib.Other", UnrelatedParameters())})  # type: ignore[misc]
        registry.register_slot(  # type: ignore[misc]
            SlotRef("vehicle", VehicleParameters),
            {"bad": SlotOption("Lib.Other", UnrelatedParameters())},
        )


@pytest.mark.parametrize("payload", [UnrelatedParameters(), LagParameters, {}])
def test_typed_slot_checks_payloads_before_storing_options(payload: Any) -> None:
    registry = HydraZenRegistry(ZenStore())
    ref = SlotRef("vehicle", VehicleParameters)
    with pytest.raises(ValueError) as error:
        registry.register_slot(ref, {"plain": "Lib.Plain", "lag": SlotOption("Lib.Lag", payload)})
    for detail in ("settings.parameters.vehicle", "lag", "VehicleParameters"):
        assert detail in str(error.value)
    assert registry.register_slot(ref, {"lag": SlotOption("Lib.Lag", LagParameters())}) == "build/slot/vehicle"


@pytest.mark.parametrize("parameter_type", [VehicleParameters(), str])
def test_typed_slot_requires_a_dataclass_class(parameter_type: Any) -> None:
    registry = HydraZenRegistry(ZenStore())
    with pytest.raises(ValueError, match=r"settings\.parameters\.vehicle.*dataclass"):
        registry.register_slot(SlotRef("vehicle", parameter_type), {"plain": "Lib.Plain"})
    assert registry.register_slot("vehicle", {"plain": "Lib.Plain"}) == "build/slot/vehicle"


def _register_vehicle(registry: HydraZenRegistry, *, path: str = "vehicle") -> str:
    return registry.register_slot(
        SlotRef(path, VehicleParameters),
        {
            "plain": "Lib.Plain",
            "lag": SlotOption("Lib.Lag", LagParameters()),
            "other": SlotOption("Lib.Other", OtherVehicleParameters()),
        },
        default="lag",
    )


def _run(registry: HydraZenRegistry, **kwargs: Any) -> type[SimulationRun]:
    return registry.create_run(model_name="M", model_path=Path("M.mo"), **kwargs)


def _publish(registry: HydraZenRegistry, entry: str) -> None:
    if entry == "global":
        registry.add_to_hydra_store()
    else:
        with registry.activated():
            pass


@pytest.mark.parametrize("source", ["inline", "inline factory", "settings", "settings/parameters"])
def test_typed_slot_composes_siblings_and_keeps_plain_defaults(source: str) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry)
    settings = RunSettings(parameters=Wrapper())
    if source == "inline factory":
        registry.build_run_config(
            base=SimulationRun,
            build=Build(model_name="M", model_path=Path("M.mo")),
            settings=FactorySettings,
            name="m",
        )
    elif source == "inline":
        _run(registry, name="m", settings=settings)
    else:
        config = settings if source == "settings" else Wrapper()
        registry.register_group_option(source, "base", config, default=True)
        _run(registry, name="m")

    lag = registry.compose("m", ["settings.parameters.vehicle.tau=4.5"])
    assert lag.build.class_choices["vehicle"] == "Lib.Lag"
    assert lag.settings.parameters.vehicle.tau == 4.5

    other = registry.compose("m", ["build/slot/vehicle=other"])
    assert other.build.class_choices["vehicle"] == "Lib.Other"
    assert other.settings.parameters.vehicle.factor == 3.0
    assert "tau" not in other.settings.parameters.vehicle

    plain = registry.compose("m", ["build/slot/vehicle=plain"])
    assert plain.build.class_choices["vehicle"] == "Lib.Plain"
    assert OmegaConf.to_container(plain.settings.parameters.vehicle) == {"k": 1.0}
    dropped = registry.compose("m", ["~build/slot/vehicle"])
    assert "vehicle" not in dropped.build.class_choices
    assert OmegaConf.to_container(dropped.settings.parameters.vehicle) == {"k": 1.0}

    with pytest.raises(ConfigCompositionException, match=r"settings\.parameters\.vehicle\.tau"):
        registry.compose("m", ["settings.parameters.vehicle.tau=bad"])
    with pytest.raises(ConfigCompositionException, match=r"settings\.parameters\.vehicle\.tau"):
        registry.compose("m", ["build/slot/vehicle=plain", "settings.parameters.vehicle.tau=4.5"])


@pytest.mark.parametrize("entry", ["activated", "global"])
@pytest.mark.parametrize("parameters", [
    UnrelatedParameters(),
    UntypedWrapper(),
    make_dataclass("AnnotatedAsSubclass", [("vehicle", LagParameters, field(default_factory=LagParameters))])(),
    make_dataclass("SubclassFactory", [("vehicle", VehicleParameters, field(default_factory=LagParameters))])(),
    make_dataclass("NoneDefault", [("vehicle", VehicleParameters, field(default=None))])(),
    make_dataclass("MissingDefault", [("vehicle", VehicleParameters, field(default=MISSING))])(),
    Wrapper(LagParameters()),
])
def test_receiving_field_requires_exact_annotation_and_default(entry: str, parameters: Any) -> None:
    registry = HydraZenRegistry(ZenStore())
    registry.register_slot(SlotRef("vehicle", VehicleParameters), {"plain": "Lib.Plain"})
    registry.register_group_option("settings/parameters", "invalid", parameters, default=True)
    _run(registry, name="m")

    with pytest.raises(ValueError) as error:
        _publish(registry, entry)
    for detail in ("settings.parameters.vehicle", "VehicleParameters", "invalid"):
        assert detail in str(error.value)


@pytest.mark.parametrize("entry", ["activated", "global"])
@pytest.mark.parametrize("source", ["parameters option", "settings option", "experiment", "constructor config"])
def test_each_eligible_settings_choice_is_checked(entry: str, source: str) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry)
    registry.register_group_option("settings/parameters", "base", Wrapper(), default=True)
    registry.register_group_option("settings", "base", RunSettings(parameters=MISSING), default=True)
    run = _run(registry, name="m", include_experiment_group=True)

    if source == "experiment":
        registry.register_experiment(
            name="invalid", base_run_config=run, overrides={"settings/parameters": UntypedWrapper()}
        )
    elif source == "settings option":
        registry.register_group_option("settings", "invalid", RunSettings(parameters=UntypedWrapper()))
    else:
        config: Any = Wrapper if source == "constructor config" else UntypedWrapper()
        registry.register_group_option("settings/parameters", "invalid", config)

    with pytest.raises(ValueError) as error:
        _publish(registry, entry)
    for detail in ("settings.parameters.vehicle", "VehicleParameters", "invalid"):
        assert detail in str(error.value)


def test_experiment_schema_cannot_supply_the_base_run_receiver() -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry)
    registry.register_group_name("settings/parameters")
    run = _run(registry, name="m", include_experiment_group=True, selections={"settings/parameters": None})
    registry.register_experiment(name="only", base_run_config=run, overrides={"settings/parameters": Wrapper()})
    with pytest.raises(ValueError, match=r"run config 'm'.*settings\.parameters\.vehicle.*VehicleParameters"):
        registry.compose("m")


def test_unrelated_run_does_not_supply_or_invalidate_the_receiver() -> None:
    registry = HydraZenRegistry(ZenStore())
    _run(registry, name="unrelated", settings=RunSettings(parameters=UntypedWrapper()))
    _register_vehicle(registry)
    _run(registry, name="m", settings=RunSettings(parameters=Wrapper()))
    assert registry.compose("m").settings.parameters.vehicle.tau == 2.0

    registry = HydraZenRegistry(ZenStore())
    _run(registry, name="unrelated", settings=RunSettings(parameters=Wrapper()))
    _register_vehicle(registry)
    _run(registry, name="m")
    with pytest.raises(ValueError, match=r"run config 'm'.*settings\.parameters\.vehicle"):
        registry.compose("m")


@dataclass
class WithUnit:
    unit: Any = field(default_factory=Wrapper)


@dataclass
class WithoutFallback:
    unit: Any = field(default_factory=dict)


@dataclass
class WithStructuredUnit:
    unit: Wrapper = field(default_factory=Wrapper)


@pytest.mark.parametrize("parent", ["payload", "plain"])
def test_nested_receiver_uses_a_parent_option_or_settings_fallback(parent: str) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry, path="unit.vehicle")
    registry.register_slot("unit", {
        "payload": SlotOption("Lib.Unit", Wrapper()),
        "plain": "Lib.PlainUnit",
    }, default="payload")
    _run(registry, name="m", settings=RunSettings(parameters=WithUnit()))
    assert registry.compose("m", [f"build/slot/unit={parent}"]).settings.parameters.unit.vehicle.tau == 2.0


@pytest.mark.parametrize("bad_parent", [UnrelatedParameters(), Wrapper(LagParameters())])
def test_non_default_parent_payload_must_supply_a_valid_child_field(bad_parent: Any) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry, path="unit.vehicle")
    registry.register_slot("unit", {
        "payload": SlotOption("Lib.Unit", Wrapper()),
        "invalid": SlotOption("Lib.Invalid", bad_parent),
    }, default="payload")
    _run(registry, name="m", settings=RunSettings(parameters=WithUnit()))
    with pytest.raises(ValueError, match=r"build/slot/unit.*invalid.*settings\.parameters\.unit\.vehicle"):
        registry.compose("m")


@pytest.mark.parametrize("plain_parent", [False, True])
def test_nested_receiver_needs_fallback_when_a_parent_option_is_plain(plain_parent: bool) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry, path="unit.vehicle")
    options: dict[str, str | SlotOption] = {"payload": SlotOption("Lib.Unit", Wrapper())}
    if plain_parent:
        options["plain"] = "Lib.PlainUnit"
    registry.register_slot("unit", options, default="payload")
    _run(registry, name="m", settings=RunSettings(parameters=WithoutFallback()))
    if plain_parent:
        with pytest.raises(ValueError, match=r"build/slot/unit.*plain.*settings\.parameters\.unit\.vehicle"):
            registry.compose("m")
    else:
        assert registry.compose("m").settings.parameters.unit.vehicle.tau == 2.0


def test_typed_path_can_traverse_a_regular_dataclass() -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry, path="unit.vehicle")
    _run(registry, name="m", settings=RunSettings(parameters=WithStructuredUnit()))
    assert registry.compose("m").settings.parameters.unit.vehicle.tau == 2.0


@pytest.mark.parametrize("duplicate_path", ["vehicle", "unit"])
def test_typed_receiver_has_one_group_per_slot_path(duplicate_path: str) -> None:
    registry = HydraZenRegistry(ZenStore())
    path = "vehicle" if duplicate_path == "vehicle" else "unit.vehicle"
    _register_vehicle(registry, path=path)
    if duplicate_path == "unit":
        registry.register_slot("unit", {"plain": "Lib.Unit"})
    registry.register_slot(duplicate_path, {"other": "Lib.Other"}, name="duplicate")
    _run(registry, name="m")
    with pytest.raises(ValueError) as error:
        registry.compose("m")
    for detail in (f"build/slot/{duplicate_path}", "build/slot/duplicate", f"settings.parameters.{path}"):
        assert detail in str(error.value)


@pytest.mark.parametrize("entry", ["activated", "global"])
def test_typed_preflight_does_not_publish_a_failed_registry(entry: str) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry)
    registry.register_group_name("settings/parameters")
    _run(registry, name="m", selections={"settings/parameters": "default"})
    before = deepcopy(ConfigStore.instance().repo)
    with pytest.raises(ValueError, match=r"settings\.parameters\.vehicle"):
        _publish(registry, entry)
    assert ConfigStore.instance().repo == before

    registry.register_group_option("settings/parameters", "default", Wrapper())
    if entry == "global":
        registry.add_to_hydra_store()
        with initialize(version_base=None, config_path=None):
            cfg = compose("m")
    else:
        cfg = registry.compose("m")
    assert cfg.settings.parameters.vehicle.tau == 2.0


@pytest.mark.parametrize("parameters", [Wrapper(), UntypedWrapper()])
def test_unnamed_generated_run_counts_as_a_receiver(parameters: Any) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry)
    run = _run(registry, settings=RunSettings(parameters=parameters))
    if isinstance(parameters, Wrapper):
        _publish(registry, "activated")
    else:
        with pytest.raises(ValueError, match=r"settings\.parameters\.vehicle.*VehicleParameters"):
            _publish(registry, "activated")
    assert run is not None
