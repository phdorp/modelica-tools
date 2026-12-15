# 3. Class choices in the run config

## Status

accepted 2026-12-13

## Context

A model with replaceable components or classes should serve every combination of classes from one run config, without run-time `if` dispatch or one hand-written model per combination ([#119](https://github.com/phdorp/modelica-tools/issues/119)). Class choices decide what gets built, so they belong in the build config. Hydra 1.3 splits every dotted override key into nesting, so Modelica paths can only be dict keys, and two dict overrides of one field collapse into one sweep dimension in a multirun ([#123](https://github.com/phdorp/modelica-tools/issues/123)). A saved config must re-run on its own, and `simulate` takes only a run config. Storing short option names was rejected because `simulate` would then need the registry. A nested `slots:` mapping was rejected because it cannot hold a slot and a slot inside that slot's chosen class at the same time.

## Decision

We will add `build.class_choices: dict[str, str]` to `Build`. It maps a slot path, relative to the model and dotted through the chosen classes, to the fully qualified name of the chosen class. Model authors register named options per slot with `HydraZenRegistry.register_slot`. Each slot is a Hydra group `build/slot/<name>` whose options fill one entry of `build.class_choices`. Every slot is in the defaults list, `null` when it has no default. Short option names exist only in Hydra; the composed config always holds class names.

## Consequences

- Users pick, remove and sweep choices with group overrides (`build/slot/guidance=pn`, `~build/slot/guidance`, `-m build/slot/guidance=pn,pure_pursuit`). An unregistered class needs `'++build.class_choices={path:Class}'`, and the docs warn that two such dict sweeps in one multirun collapse into one.
- A saved config names the classes it built and re-runs without the registry, and cache keys and diagnostics can name real classes.
- `HydraZenRegistry` must allow several groups to fill one package.
- A nested choice whose parent's chosen class lacks the slot is kept, fails at translation, and mtools must name it in the error.
- Parameters that exist only in a chosen class have no typed place in the parameter dataclass yet.
- ADR 0001 is unaffected: build-time parameters still make variants, on top of the composed model.

## Links

Extended by ADR-0006
Extended by ADR-0007
