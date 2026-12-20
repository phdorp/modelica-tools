# 7. Slot sweeps in the experiment test bases

## Status

accepted 2026-12-13

## Context

The sweep bases in `mtools.testing` sweep parameters with `settings.parameters.<p>=…` overrides and match each job to its values by reading those config paths from the job's own config ([#128](https://github.com/phdorp/modelica-tools/issues/128)). A slot is swept with a group override, `build/slot/<name>=…` (ADR 0003). The job's config holds only the chosen class, under a key that contains dots, and two slot options can fill the same class with different parameters (ADR 0006). The `Registry` Protocol is documented as three methods that test doubles implement. Slot defaults apply registry-wide, so they also reach a reference run config whose model has no such slot.

## Decision

We will add `sweep_slots`, mapping a slot group name to the option names swept, to the sweep bases, which sweep them with group overrides. A result key lists the slot option names in `sweep_slots` order, then the parameter values. `SweepResult` gains `choices`, each job's Hydra group choices, and the bases match jobs to slot options by it. The `Registry` Protocol stays unchanged. A reference sweep applies the same slot overrides to the reference run config. A run config's `selections` accept `None` to drop a slot's registry-wide default.

## Consequences

- Existing sweep tests keep their result keys, and existing `Registry` doubles keep working.
- Code that reads sweep results can see which slot options produced each job, not only the class names.
- `sim_tools` depends on Hydra filling `hydra.runtime.choices` for each job.
- A reference sweep over slots needs a reference model with the same slots.
- ADR 0003's defaults list now allows a `null` selection per run config. ADR 0003's decision otherwise stands.

## Links

Extends ADR-0003
Implemented by #137
