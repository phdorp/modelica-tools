# mypy: warn_unused_ignores=True
"""Typed slot registrations through the public registry interface."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from hydra import compose, initialize
from hydra.core.config_store import ConfigStore
from hydra.errors import ConfigCompositionException
from hydra_zen import MISSING, ZenStore, instantiate, make_config

from mtools.hydra_registry import (HydraZenRegistry, RunConfig, SlotOption,
                                   SlotRef)
from mtools.session_config import Build, RunSettings, SimulationRun
from mtools.sim_tools import simulate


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
class UnitParameters:
    pass


@dataclass
class Wrapper(UnitParameters):
    vehicle: VehicleParameters = field(default_factory=VehicleParameters)


@dataclass
class UntypedWrapper:
    vehicle: Any = field(default_factory=VehicleParameters)


@dataclass
class AnnotatedAsSubclass:
    vehicle: LagParameters = field(default_factory=LagParameters)


@dataclass
class SubclassFactory:
    vehicle: VehicleParameters = field(default_factory=LagParameters)


@dataclass
class NoneDefault:
    vehicle: VehicleParameters = cast(Any, None)


@dataclass
class MissingDefault:
    vehicle: VehicleParameters = MISSING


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
        registry.register_slot("vehicle", {"string": "Lib.Plain", "plain": plain, "plain_none": plain_none})
        registry.register_slot("vehicle", {"lag": lag})  # type: ignore[dict-item]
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


def test_string_slot_requires_slot_ref_for_parameter_payloads() -> None:
    registry = HydraZenRegistry(ZenStore())
    options: Any = {"plain": "Lib.Plain", "lag": SlotOption("Lib.Lag", LagParameters())}
    with pytest.raises(ValueError, match=r"lag.*settings\.parameters\.vehicle.*SlotRef"):
        registry.register_slot("vehicle", options)

    registry.register_slot("vehicle", {"plain": SlotOption("Lib.Plain")}, default="plain")
    _run(registry, name="m")
    assert dict(registry.compose("m").build.class_choices) == {"vehicle": "Lib.Plain"}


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
    assert instantiate(plain.settings.parameters.vehicle) == VehicleParameters()
    dropped = registry.compose("m", ["~build/slot/vehicle"])
    assert "vehicle" not in dropped.build.class_choices
    assert instantiate(dropped.settings.parameters.vehicle) == VehicleParameters()

    with pytest.raises(ConfigCompositionException, match=r"settings\.parameters\.vehicle\.tau"):
        registry.compose("m", ["settings.parameters.vehicle.tau=bad"])
    with pytest.raises(ConfigCompositionException, match=r"settings\.parameters\.vehicle\.tau"):
        registry.compose("m", ["build/slot/vehicle=plain", "settings.parameters.vehicle.tau=4.5"])


@dataclass
class NumericVehicle(VehicleParameters):
    speed: int | float = 1.0
    gains: list[int | float] = field(default_factory=lambda: [1.0])


@pytest.mark.parametrize("key", ["speed", "gains.0"])
def test_slot_payload_keeps_numeric_union_checks_during_composition(key: str) -> None:
    registry = HydraZenRegistry(ZenStore())
    registry.register_slot(
        SlotRef("vehicle", VehicleParameters), {"numeric": SlotOption("Lib.Numeric", NumericVehicle())}, default="numeric",
    )
    _run(registry, name="m", settings=RunSettings(parameters=Wrapper()))

    with pytest.raises(ConfigCompositionException, match=r"settings\.parameters\.vehicle"):
        registry.compose("m", [f"settings.parameters.vehicle.{key}=bad"])


@pytest.mark.parametrize("entry", ["activated", "global"])
@pytest.mark.parametrize("parameters", [
    UnrelatedParameters(),
    UntypedWrapper(),
    AnnotatedAsSubclass(),
    SubclassFactory(),
    NoneDefault(),
    MissingDefault(),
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


@pytest.mark.parametrize("slot_default", [
    {"build/slot/vehicle": ["lag"]},
    {"build/slot/vehicle@_global_": "lag"},
])
def test_registered_run_recognizes_hydra_slot_defaults(slot_default: Any) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry)
    config = make_config(
        bases=(SimulationRun,),
        build=Build(model_name="M", model_path=Path("M.mo")),
        settings=RunSettings(parameters=UntypedWrapper()),
        hydra_defaults=["_self_", slot_default],
    )
    registry.register_run_config("m", cast(RunConfig, config))
    with pytest.raises(ValueError, match=r"settings\.parameters\.vehicle.*VehicleParameters"):
        _publish(registry, "activated")


@pytest.mark.parametrize("parameter_default", [
    "settings/parameters/good",
    {"settings/parameters": ["good"]},
])
def test_registered_run_recognizes_hydra_parameter_defaults(parameter_default: Any) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry)
    registry.register_group_option("settings/parameters", "good", Wrapper())
    if isinstance(parameter_default, str):
        # A fixed config entry cannot select other options from its group.
        registry.register_group_option("settings/parameters", "unused", UntypedWrapper())
    config = make_config(
        bases=(SimulationRun,),
        build=Build(model_name="M", model_path=Path("M.mo")),
        settings=RunSettings(parameters=MISSING),
        hydra_defaults=["_self_", parameter_default, {"build/slot/vehicle": "lag"}],
    )
    registry.register_run_config("m", cast(RunConfig, config))
    assert registry.compose("m").settings.parameters.vehicle.tau == 2.0


@pytest.mark.parametrize("nested", [False, True])
def test_more_specific_settings_group_cannot_replace_the_base_default(nested: bool) -> None:
    registry = HydraZenRegistry(ZenStore())
    path = "unit.vehicle" if nested else "vehicle"
    group = "settings/parameters/unit" if nested else "settings/parameters/vehicle"
    params = WithStructuredUnit() if nested else Wrapper()
    registry.register_group_option("settings/parameters", "base", params, default=True)
    registry.register_group_option(group, "base", Wrapper() if nested else VehicleParameters(), default=True)
    _register_vehicle(registry, path=path)
    _run(registry, name="m")
    cfg = registry.compose("m", ["build/slot/vehicle=other"])
    receiver = cfg.settings.parameters.unit.vehicle if nested else cfg.settings.parameters.vehicle
    assert receiver.factor == 3.0

    registry.register_group_option(group, "invalid", Wrapper(LagParameters()) if nested else LagParameters())
    with pytest.raises(ValueError) as error:
        registry.compose("m")
    for detail in (group, "invalid", f"settings.parameters.{path}", "VehicleParameters"):
        assert detail in str(error.value)


def test_group_at_enclosing_field_can_supply_the_receiving_declaration() -> None:
    registry = HydraZenRegistry(ZenStore())
    registry.register_group_option("settings/parameters/unit", "base", Wrapper(), default=True)
    _register_vehicle(registry, path="unit.vehicle")
    _run(registry, name="m")
    assert registry.compose("m").settings.parameters.unit.vehicle.tau == 2.0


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
class WithoutFallback:
    unit: UnitParameters = field(default_factory=UnitParameters)


@dataclass
class WithStructuredUnit:
    unit: Wrapper = field(default_factory=Wrapper)


@pytest.mark.parametrize("parent", ["payload", "plain"])
def test_nested_receiver_uses_a_parent_option_or_settings_fallback(parent: str) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry, path="unit.vehicle")
    registry.register_slot(SlotRef("unit", Wrapper), {
        "payload": SlotOption("Lib.Unit", Wrapper()),
        "plain": "Lib.PlainUnit",
    }, default="payload")
    _run(registry, name="m", settings=RunSettings(parameters=WithStructuredUnit()))
    assert registry.compose("m", [f"build/slot/unit={parent}"]).settings.parameters.unit.vehicle.tau == 2.0


@pytest.mark.parametrize("bad_parent", [UnitParameters(), Wrapper(LagParameters())])
def test_non_default_parent_payload_must_supply_a_valid_child_field(bad_parent: UnitParameters) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry, path="unit.vehicle")
    registry.register_slot(SlotRef("unit", UnitParameters), {
        "payload": SlotOption("Lib.Unit", Wrapper()),
        "invalid": SlotOption("Lib.Invalid", bad_parent),
    }, default="payload")
    _run(registry, name="m", settings=RunSettings(parameters=WithoutFallback()))
    with pytest.raises(ValueError, match=r"build/slot/unit.*invalid.*settings\.parameters\.unit\.vehicle"):
        registry.compose("m")


@pytest.mark.parametrize("plain_parent", [False, True])
def test_nested_receiver_needs_fallback_when_a_parent_option_is_plain(plain_parent: bool) -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry, path="unit.vehicle")
    options: dict[str, str | SlotOption[UnitParameters]] = {"payload": SlotOption("Lib.Unit", Wrapper())}
    if plain_parent:
        options["plain"] = "Lib.PlainUnit"
    registry.register_slot(SlotRef("unit", UnitParameters), options, default="payload")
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


def test_unnamed_generated_run_is_validated_when_used() -> None:
    registry = HydraZenRegistry(ZenStore())
    _register_vehicle(registry)
    valid = _run(registry, settings=RunSettings(parameters=Wrapper()))
    invalid = _run(registry, settings=RunSettings(parameters=UntypedWrapper()))
    _run(registry, name="m", settings=RunSettings(parameters=Wrapper()))
    assert registry.compose("m").settings.parameters.vehicle.tau == 2.0

    with registry.activated(run_config=valid):
        pass
    with pytest.raises(ValueError, match=r"settings\.parameters\.vehicle.*VehicleParameters"):
        simulate(invalid, overrides=["build/slot/vehicle=lag,other"], multirun=True, registry=registry)


@dataclass
class DerivedReceiver:
    vehicle: VehicleParameters = field(init=False, default_factory=VehicleParameters)


@pytest.mark.parametrize("source", ["group", "settings", "parent", "derived"])
def test_validation_checks_the_receiver_hydra_will_merge(source: str) -> None:
    registry = HydraZenRegistry(ZenStore())
    wrapper = Wrapper(vehicle=LagParameters())
    if source == "parent":
        _register_vehicle(registry, path="unit.vehicle")
        registry.register_slot(SlotRef("unit", UnitParameters), {"u": SlotOption("Lib.U", wrapper)}, default="u")
    else:
        _register_vehicle(registry)
        if source == "settings":
            registry.register_group_option("settings", "base", RunSettings(parameters=wrapper), default=True)
        else:
            registry.register_group_option(
                "settings/parameters", "base", DerivedReceiver() if source == "derived" else wrapper, default=True
            )
    wrapper.vehicle = VehicleParameters()
    _run(registry, name="m", settings=RunSettings(parameters=WithoutFallback()) if source == "parent" else None)

    with pytest.raises(ValueError, match=r"settings\.parameters\..*vehicle.*VehicleParameters"):
        registry.add_to_hydra_store()


@dataclass
class FixedVehicle(VehicleParameters):
    k: float = field(init=False, default=3.0)


def test_failed_payload_conversion_leaves_slot_available_for_retry() -> None:
    registry = HydraZenRegistry(ZenStore())
    ref = SlotRef("vehicle", VehicleParameters)
    with pytest.raises(ValueError, match="FixedVehicle"):
        registry.register_slot(ref, {"plain": "Lib.A", "fixed": SlotOption("Lib.B", FixedVehicle())})

    assert registry.register_slot(ref, {"plain": "Lib.A"}) == "build/slot/vehicle"


@pytest.mark.parametrize("parent", [False, True])
def test_class_as_a_default_cannot_supply_a_slot_receiver(parent: bool) -> None:
    registry = HydraZenRegistry(ZenStore())
    wrapper = Wrapper(vehicle=cast(Any, VehicleParameters))
    if parent:
        _register_vehicle(registry, path="unit.vehicle")
        registry.register_slot(SlotRef("unit", UnitParameters), {"u": SlotOption("Lib.U", wrapper)}, default="u")
        _run(registry, name="m", settings=RunSettings(parameters=WithoutFallback()))
    else:
        _register_vehicle(registry)
        _run(registry, name="m", settings=RunSettings(parameters=wrapper))

    with pytest.raises(ValueError, match=r"settings\.parameters\..*vehicle.*VehicleParameters"):
        registry.add_to_hydra_store()


def test_slot_payload_rejects_a_function_local_subclass_before_storing_options() -> None:
    @dataclass
    class LocalVehicle(VehicleParameters):
        pass

    registry = HydraZenRegistry(ZenStore())
    ref = SlotRef("vehicle", VehicleParameters)
    with pytest.raises(ValueError, match="LocalVehicle.*module scope"):
        registry.register_slot(ref, {"local": SlotOption("Lib.Local", LocalVehicle())})

    registry.register_slot(ref, {"lag": SlotOption("Lib.Lag", LagParameters())})
