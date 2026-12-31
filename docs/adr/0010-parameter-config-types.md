# 10. Share Hydra config types for parameters and run settings

## Status

proposed

## Context

[Issue #163](https://github.com/phdorp/modelica-tools/issues/163) requires the same plain option to work with a nested factory default and a missing field. OmegaConf checks the identity and inheritance of structured config types. Two independent calls to `builds(Inner)` produce incompatible classes. An earlier design switched a whole group between mappings and plain structured configs. Registering an unused subclass could then change computed values in existing runs and force the registry to replace published options.

A settings constructor may validate its parameters or compute a stop time from a speed. Calling it while composing the config exposes unfinished inputs. Generating settings schemas only for some subclasses can also break inheritance. For example, a subclass that widens a typed `parameters` field to `Any` may cease to be a subtype of its parent's generated schema.

## Decision

We will separate the schemas Hydra composes from the dataclasses it instantiates. Users keep their dataclasses and the existing registry API.

Each registry shares one target schema per importable parameter dataclass across group options, factory defaults, inline parameters and slot payloads. We normalize annotations with the public `ZenField` API and define schemas with Python dataclasses. Creating the schema does not evaluate default factories. Registering a class can still call factories to obtain its defaults.

Plain `RunSettings` remains the structured base required by `SimulationRun.settings`. Each registry generates one shared target schema for every user-defined settings subclass it manages, including subclasses without hooks. The schemas mirror both inheritance hierarchies. Widening `parameters` to `Any` preserves that relationship. A populated parameter block still constrains replacements to compatible types.

Only dataclass fields with `init=True` supply configurable inputs. The registry checks keyword compatibility by binding the constructor signature without calling the constructor. Required values can remain missing until composition supplies them.

After composition, mtools checks keys against the schema before instantiating the run. An undeclared field raises `ConfigError` with its full path, including list indices, even if the constructor accepts `**kwargs`. Hydra then instantiates parameters before calling settings constructors and post-init hooks with the final values. Explicit Hydra targets retain their own argument handling. When a mapping replaces a generated target with another factory, that factory owns the arguments. A mapping that keeps the same target on the generated schema keeps its field checks.

We will preserve [ADR 0008's typed slot rules](0008-typed-slot-parameters.md). For `SlotRef(path, T)`, the receiving field must declare exactly `T` and default to an instance of exactly `T`. A payload may be an instance of `T` or a subclass. The registry checks the snapshot it gives Hydra, mapping generated config classes back to the original dataclasses for these checks.

For a mutable explicit target config class such as one returned by `hydra_zen.builds`, we adapt only fields with a `MISSING` default and a direct annotation naming an importable parameter dataclass. The registry creates a subclass that keeps the field missing and uses the shared schema as its annotation. This lets OmegaConf expand a missing parent when a group fills a nested field. Filled fields keep the caller's defaults and target types. Frozen explicit schemas stay read-only and pass through unchanged.

We will require registry-managed parameter and settings classes to resolve to the original class by module and qualified name. The follow-up to #165 will enforce this at registration or when building a run, before Hydra tries to compose it. This requirement excludes explicit targets and plain generated Hydra schemas themselves.

## Consequences

- Adding an option leaves earlier registrations intact. A concrete subclass default restricts replacements to its own type or subclasses.
- A filled field in an independently generated schema can reject an option even when both represent the same parameter dataclass. For example, `builds(Outer, inner=Inner(), populate_full_signature=True)` generates its own config type for `Inner`. Register `Outer()` directly to share the registry's type and keep the default.
- Hydra resolves targets by module and qualified name. Define parameter dataclasses and settings subclasses at module scope. Function-local classes have no stable target path. Without the early check, plain local instances can fail to merge or retain stale values, and local settings targets can fail at instantiation.
- Generated parameter blocks and settings subclasses expose `_target_`. This changes raw comparisons and serialization, and even an empty parameter block is truthy. Read computed fields from instantiated objects.
- An instance has already run its constructor. The registry preserves its current constructor fields and cannot tell whether the caller or a hook set them. A hook that fills only unset inputs may retain an earlier calculation. Use a class for fresh defaults or compute derived fields unconditionally.
- Parameter and settings constructors must accept their fields by keyword without extra required inputs. A subclass must retain inherited constructor fields because OmegaConf keeps those keys on merge. The registry rejects incompatible constructors at registration.

## Links

Implemented by #163
