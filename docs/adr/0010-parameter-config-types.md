# 10. Share Hydra config types for parameters and run settings

## Status

proposed

## Context

[Issue #163](https://github.com/phdorp/modelica-tools/issues/163) requires the same plain option to work with a nested factory default and a missing field. OmegaConf checks the identity and inheritance of structured config types. Two independent calls to `builds(Inner)` produce incompatible classes. An earlier design switched a whole group between mappings and plain structured configs. Registering an unused subclass could then change computed values in existing runs and force the registry to replace published options.

Run settings can declare the parameter type, validate parameters or derive values from them in `__post_init__`. Calling that hook on a config during registration would expose unfinished inputs. For example, a hook computing a stop time from a speed must see the speed after command-line overrides.

## Decision

We will share one target config class per importable parameter dataclass within a registry. Group options, factory defaults, inline parameters and slot payloads use the same types. We will normalize annotations with the public `ZenField` API and define targets with Python dataclasses so generating a class does not evaluate default factories.

We will preserve [ADR 0008's typed slot rules](0008-typed-slot-parameters.md). For `SlotRef(path, T)`, the receiving field must declare exactly `T` and default to an instance of exactly `T`. A payload may be an instance of `T` or a subclass. The registry checks the snapshot it gives Hydra, mapping generated config classes back to the original dataclasses for these checks.

For an explicit target config class such as one returned by `hydra_zen.builds`, we will adapt only fields with a `MISSING` default and a direct annotation naming an importable parameter dataclass. The registry creates a subclass that keeps the field missing and uses the shared config type as its annotation. This lets OmegaConf expand a missing parent when a group fills a nested field. We leave filled fields alone to preserve the caller's chosen defaults and target types.

We will also generate a target for a `RunSettings` subclass when its parameter annotation needs conversion, it has a post-init hook, or it declares or inherits `init=False` fields. Otherwise we will keep the settings type. The config classes mirror both inheritance hierarchies so OmegaConf can merge a subclass over a base default.

Only constructor inputs enter a generated config. Required inputs can remain missing until composition supplies them. At instantiation Hydra builds parameter objects first, then calls the settings constructor with those objects. This lets hooks compute and validate derived values from the final inputs, even when the caller supplied an instance with values computed earlier.

We will require registry-managed parameter and settings classes to resolve to the original class by module and qualified name. The follow-up to #165 will enforce this at registration or when building a run, before Hydra tries to compose it. This requirement excludes explicit targets and plain generated Hydra schemas themselves.

## Consequences

- Adding an option leaves earlier registrations intact. A concrete subclass default restricts replacements to its own type or subclasses.
- A filled field in an independently generated schema can reject an option even when both represent the same parameter dataclass. For example, `builds(Outer, inner=Inner(), populate_full_signature=True)` generates its own config type for `Inner`. Register `Outer()` directly to share the registry's type and keep the default.
- Hydra resolves targets by module and qualified name. Define parameter dataclasses and settings subclasses at module scope. Function-local classes have no stable target path. Without the early check, plain local instances can fail to merge or retain stale values, and local settings targets can fail at instantiation.
- Generated blocks expose `_target_`, so even an empty parameter block is truthy. Read computed fields from instantiated objects. Unknown parameter keys can now produce an unexpected constructor argument diagnostic.
- Parameter and settings constructors must accept their fields by keyword without extra required inputs. A subclass must retain inherited constructor fields because OmegaConf keeps those keys on merge. The registry rejects incompatible constructors at registration.

## Links

Implemented by #163
