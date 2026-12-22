# Typed slot parameters specification

Status — Agreed for local review

Source — [Typed slot parameters design](2026-12-22-typed-slot-parameters-design.md)

## Problem statement

Model authors can give each slot option its own parameter dataclass. In the vehicle example the wrapper declares `vehicle` as `Any`. Mypy accepts a parameter dataclass from an unrelated slot family, and a registry with several settings choices can pass its preflight check based on a declaration in a different schema. [PR #155](https://github.com/phdorp/modelica-tools/pull/155) and [issue #138](https://github.com/phdorp/modelica-tools/issues/138) show the original vehicle example.

## Solution

A model author uses `SlotRef("vehicle", VehicleParameters)` when registering options with parameter payloads. The wrapper's `vehicle` field has annotation `VehicleParameters` and an exact `VehicleParameters` instance as its default. Options can carry `SteeringLagParameters` or another subclass, or leave the base default in place. The registry checks the contract for eligible settings schemas before exposing them to Hydra. Slots that select classes alone can use a string path.

## User stories

1. As a model author, I want mypy to accept a mix of plain options and subclasses in one inline registration, so that I can declare the slot in one place.
2. As a model author, I want mypy to reject an unrelated dataclass at registration, so that I find an incorrect payload before running the model.
3. As a Python caller without static checking, I want an invalid payload to raise an error naming the path, option and expected type, so that I can correct it and retry registration.
4. As a model author, I want the registry to report a missing field, a wrong annotation or a wrong default in each eligible settings schema, so that a non-default choice or experiment cannot introduce a latent mismatch.
5. As a model author, I want the same check for dotted child slots, including the parent options that can supply their receiving field, so that the child can be selected independently of the parent option.
6. As a simulation user, I want to switch between sibling subclasses and override the selected option's parameters, so that one run config works for each supported composition.
7. As a simulation user, I want a plain option or a dropped slot choice to leave the receiving defaults in place, so that I can return to the base settings.
8. As a model author, I want to register plain class choices with a string path, so that slots without parameter payloads need no receiving field.
9. As a CLI or sweep user, I want the same group names, defaults order and override syntax, so that my commands and experiments still work.

## Implementation decisions

- `SlotRef` binds a dotted path to a dataclass type. Its type parameter is invariant. `SlotOption` is covariant in its payload type and continues to accept `None`. Standalone plain options still type-check without an explicit annotation. The string overload accepts class names and options without a payload. A payload on a string path raises `ValueError` before storing any options.
- At registration, a typed reference requires a dataclass class. An option payload must be a dataclass instance in the declared family, or `None`. Invalid registrations raise `ValueError` before any of the slot's options are stored. A bad payload diagnostic identifies the parameter path, option and expected type.
- A receiving declaration is a dataclass field at the end of the dotted path. Resolve postponed annotations and require the annotation to be the exact reference type. Require `type(default_value)` to be that same type, including when a dataclass factory supplies the default. Check the value actually supplied by a registered instance. A subclass, mapping, interpolation, `None` or a missing value at the terminal field fails the default check. Apply the contract even when every typed option is plain.
- Validate eligible settings sources before `activated()` or `add_to_hydra_store()` exposes the registry. Eligibility follows the run's registered defaults and selectable group options, including the settings inside inline run configs, `settings` and `settings/parameters` options, and experiment choices and override configs. A null slot choice still permits selecting the group. A run whose defaults omit the slot group is outside that slot's check. A settings layer with the entire parameters value marked missing contributes no receiver. Each supported defaults choice must have a receiver. A declaration under a different run, group or experiment cannot supply it.
- Read class-backed inline settings through the run config's dataclass field default or factory. Use structured dataclass instances for receiving settings group options. Reject group entries that Hydra-zen converts to constructor configs, because those entries do not expose the receiving dataclass fields during the merge.
- A registry group at the typed parameter path must supply an exact base instance. A group at an enclosing parameter path can supply the receiving declaration. For unnamed run configs, sweeps pass the concrete run to preflight at launch.
- For a child slot, an earlier parent option with a payload can supply the receiving declaration for the remaining path. Each selectable parent option must give the child a valid receiver in its payload or, for a plain parent option, through the earlier settings or ancestor payload that remains in place. Apply the same fallback when registered defaults leave the parent unselected. A malformed parent alternative fails even when the default parent works. Report the full child path, expected type and the settings source or parent option at fault.
- A participating run must have one slot group per typed path and per registered ancestor path. Reject duplicate writer groups on those paths during typed preflight so an earlier group cannot overwrite the base expected by a later one. Existing string-only paths retain their current rules.
- Hydra still merges the existing option nodes in the current order. A payload option replaces the base type with its option type for that composition. Sibling options compose in separate selections, a plain option leaves defaults in place, and Hydra checks override values and their availability.

## Global constraints

- Python 3.11 or later. No new dependencies.
- Verify on Hydra 1.3.8, hydra-zen 0.17.2, OmegaConf 2.3.0 and mypy 1.20.2.
- Preserve plain string registrations, Hydra group names, defaults order and override syntax.

## Testing decisions

- Test the public `register_slot` call with mypy and runtime payload errors. Cover a mixed inline mapping, an unrelated inline payload, a prebuilt subclass option and rejection of payloads on the string overload.
- Exercise the public registry composition and store entry points for the receiving contract. Look at composed parameters and class choices, error messages, and the ability to retry after an invalid registration or preflight failure.
- Use the vehicle example's existing slot and parameter sweeps to verify that the typed configuration reaches the simulation. The composition cases need no OpenModelica build.

## Out of scope

- Dataclass unions, field selectors, field metadata and static analysis of CLI strings.
- Discovering receiving schemas in external Hydra search paths, raw store entries or ad hoc CLI changes that remove the receiving schema or add a slot to defaults that did not declare it. Use registered alternatives to switch settings schemas under the typed contract.
- Changes to Modelica, the simulation backend, sweep result keys or the stored class-choice format.

## Further notes

- A read-only mypy 1.20.2 probe accepted the mixed inline mapping and a prebuilt subclass option with the invariant reference and covariant option. It rejected unrelated dataclasses with both inline and previously constructed references. The `Any` default for the option's type parameter restored inference for standalone plain options while retaining the inferred type of a supplied payload.
- Read-only Hydra probes used the existing registry with the legacy `Any` check bypassed in process. All three settings sources composed sibling option payloads, and the plain option retained its base. Hydra rejected a sibling over a concrete subclass default and rejected invalid or unavailable `tau` overrides. It accepted a payload over `Any` or a missing terminal default, including when an invalid settings option or experiment could be selected beside a valid one. Removing the sole settings group also let Hydra create the parameter path from the slot payload alone.
- The nested probe composed the child when the parent payload declared the field. A parent without the child field failed to merge a parameterized child. The specification makes parent alternatives part of preflight so an unused valid parent cannot satisfy an invalid alternative.
- A class-backed inline `RunSettings` composed with a factory-backed parameters field. Direct registration of the equivalent settings class or wrapper class as a group option produced a Hydra-zen constructor config and failed the typed merge.
- The typed registration replaces [ADR 0006](../adr/0006-slot-options-carry-parameter-defaults.md)'s receiving field rule for parameter payloads.
