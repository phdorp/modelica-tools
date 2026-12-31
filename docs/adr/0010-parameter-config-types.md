# 10. Share a Hydra config type for each parameter dataclass

## Status

accepted 2026-12-31

## Context

[Issue #163](https://github.com/phdorp/modelica-tools/issues/163) requires the same plain option to work with a nested factory default and a missing field. OmegaConf checks the identity and inheritance of structured config types. Two independent calls to `builds(Inner)` produce incompatible classes. An earlier design used mappings for exact matches and plain structured configs for subclasses. Registering an unused subclass could then change how existing runs computed derived values and force the registry to replace published options.

## Decision

We will give each importable parameter dataclass one target config class per registry. Subclasses inherit their base classes' config types. Defaults, group options, inline parameters and slot payloads use these same types. Only constructor fields enter the config, so instantiation computes derived values after overrides. We will use the public `ZenField` API to normalize annotations and Python dataclasses to define targets without evaluating factories during class generation.

## Consequences

The registry can add an option without inspecting or rewriting earlier ones. This preserves subclass selection and avoids a per-group mode flag or an error triggered by an unrelated option. Composed parameter nodes expose `_target_`, including for empty parameter blocks. Consumers that need parameter values should instantiate the config. A separately generated structured config can still be incompatible. A concrete subclass default still restricts what can replace it. A subclass must accept the inherited constructor fields because OmegaConf keeps those keys on merge.

## Links

Implemented by #163
