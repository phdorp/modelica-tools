# 11. Share one defaults list across an experiment’s run configs

## Status

accepted 2026-12-31

## Context

A run can use the model’s wind defaults until an experiment selects a gust profile ([#167](https://github.com/phdorp/modelica-tools/issues/167)). Hydra can only override a group already in the defaults list. Requiring an empty wind entry everywhere would spread experiment setup across base runs. Generating defaults per run would complicate sharing one named experiment with reference runs.

## Decision

We will keep one Hydra defaults list per experiment and recompute it when another run config binds. Both `selections` and `overrides` can supply a group, with an explicit selection taking precedence.

We will add a registered group only if every bound run omits it and lists `experiment` last. A late addition could overwrite a more specific choice, so we will keep Hydra overrides for `_global_` packages, packages that overlap a slot, and packages that a listed group fills directly or at a deeper path, including through `@package`. We will also keep overrides if a reachable option could load other defaults and hide such a conflict.

We will place additions before overrides as Hydra requires, with parent packages before children so the more specific choices win.

## Consequences

- The base run stays unchanged and command-line selections remain available. [ADR 0008](0008-typed-slot-parameters.md) still governs typed slot parameters and their merge order.
- If even one run requires an override, every run missing the group needs `selections={group: None}` to give Hydra an entry to override. This can become necessary when a reference run is registered later.

## Links

Implemented by #167
