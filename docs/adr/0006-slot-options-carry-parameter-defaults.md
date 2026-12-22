# 6. Slot options carry parameter defaults

## Status

accepted 2026-12-13

The [typed slot parameters specification](../specs/2026-12-22-typed-slot-parameters-spec.md) supersedes this ADR's `Any` field rule. Parameter payloads require a typed `SlotRef`. String paths register plain class choices.

## Context

ADR 0003 makes each slot a Hydra group whose options fill one entry of `build.class_choices`. A parameter that exists only in a chosen class has no field in the parameter dataclass, so it can be set only with `++` and has no typed default ([#127](https://github.com/phdorp/modelica-tools/issues/127)). In a sweep over slots, each job should show the chosen class's parameters and accept overrides without `++`. Hydra 1.3 merges a dataclass into a field typed `Any` and type-checks overrides against it, but rejects keys the parameter dataclass does not declare and fails to merge an unrelated dataclass onto a typed default. One parameter dataclass per composition was rejected: it grows with every combination and must be kept in step with the class choices by hand.

## Decision

We will let a slot option carry a parameter dataclass instance next to its class name, `SlotOption(class_name, parameters)`. Selecting the option fills both `build.class_choices[<path>]` and `settings.parameters.<path>`. The model author declares the slot's field in the parameter dataclass as `Any`, defaulting to `{}` or to the parameters of the model's own class, which each option's dataclass then subclasses. mtools reports a slot option whose path has no such field, naming the slot and the field, before Hydra composes.

## Consequences

- A sweep over slot options gives each job the chosen class's parameters, typed and overridable without `++`.
- The registry orders the defaults list so that slot options merge after the `settings/parameters` group, and parent slots before nested slots.
- A raw `++build.class_choices` choice carries no parameters; its parameters still need `++`.
- Parameter dataclasses hold `Any` fields at slots, so static type checkers see less of them.
- ADR 0003's slot options now fill `settings.parameters` as well as `build.class_choices`. ADR 0003's decision otherwise stands.

## Links

Extends ADR-0003
Implemented by #136
