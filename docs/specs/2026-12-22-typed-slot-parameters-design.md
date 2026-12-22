# Typed slot parameters

## Intent and goals

The vehicle example in [PR #155](https://github.com/phdorp/modelica-tools/pull/155) and [issue #138](https://github.com/phdorp/modelica-tools/issues/138) declares `WrapperKinematicVehicle.vehicle` as `Any`. Selecting the steering lag gives Hydra a typed `tau`, but mypy cannot check that an option belongs to the vehicle parameter family. Let model authors express that shared contract and catch an unrelated option where they register it.

## Scope and constraints

This is an opt-in extension to [ADR 0006](../adr/0006-slot-options-carry-parameter-defaults.md). String-path registrations keep their current behavior. A typed reference uses the same Hydra group, defaults order, and override syntax. Dataclass unions and static analysis of CLI strings are outside the design. Authors should be able to register options inline without a separately annotated mapping or a schema per composition.

The locked stack is Hydra 1.3.8, hydra-zen 0.17.2, and OmegaConf 2.3.0. With only the existing `Any` guard bypassed in memory, registry composition switched between sibling subclasses over a base default, preserved the base for a plain option, and rejected invalid or unavailable `tau` overrides. A concrete subclass default blocked a sibling override. Nested composition worked when the selected parent declared the child field. OmegaConf rejected a union of dataclasses during schema creation.

## Approach

Use a typed reference with a dotted path and dataclass type. An annotated options mapping also gives mypy a contract, but adds a declaration at registration. A field selector can infer the type and catch renames, but needs a way to extract a dotted path. Dataclass field metadata can bind the reference at the field, but adds discovery and ambiguity rules. The explicit reference keeps the path syntax familiar and the registration compact.

## Decisions

```python
@dataclass
class VehicleParameters:
    pass


@dataclass
class SteeringLagParameters(VehicleParameters):
    tau: float = 1.0


@dataclass
class WrapperKinematicVehicle:
    vehicle: VehicleParameters = field(default_factory=VehicleParameters)


vehicle_slot = SlotRef("vehicle", VehicleParameters)
registry.register_slot(
    vehicle_slot,
    {
        "kinematic": "kinematic_vehicle.KinematicVehicle",
        "steering_lag": SlotOption(
            "kinematic_vehicle.SteeringLagVehicle", SteeringLagParameters()
        ),
    },
    default="kinematic",
)
```

The agreed contract requires the field annotation and the instance supplying its default to have the exact base type named by the reference. An option can supply an instance of that base or a subclass. Put concrete defaults in the options. An option with no parameter payload leaves the receiving default in place.

Mypy checks Python option payloads against the reference type. The registry checks payloads at runtime and validates the field annotation and default at the dotted path. Report mismatches with the path and expected type, and include the option name for a bad payload. Hydra checks the selected composition and CLI override values at runtime.

## Left to the builder

Choose how to resolve the receiving declaration and validate defaults across settings sources and parent slot options. A matching declaration in an unrelated schema must not excuse a mismatch in the receiving field. Preserve Hydra's merge order and narrow the design again if satisfying the contract would require changing that order or existing string registrations.

The earlier mypy check used an explicitly annotated mapping. Verify the proposed reference API itself by checking that one inline registration accepts both a plain option and a subclass, and that another rejects an unrelated dataclass. Verify the registry contract and sibling overrides through normal composition on the locked stack.
