# Run Config Selections Accept None Implementation Plan

**Goal:** A run config's `selections` accept `None` to drop a registry-wide group default for that run config alone, and `create_run`/`build_run_config` (and `create_fmu_run`) say so in their types and docstrings ([#131](https://github.com/phdorp/modelica-tools/issues/131)).

**Architecture:** `build_run_config` already copies the registry defaults before merging a run config's `selections` (the leak the ticket describes is fixed and covered by `test_selections_apply_to_one_run_config_only`). Hydra already treats `{group: None}` in a defaults list as "no option for this group", so `None` composes today; what is missing is the type, the docstrings, the docs and a test that pins the behaviour.

**Tech Stack:** Python 3.11, hydra-zen/Hydra, pytest, mypy.

**Spec:** [#130](https://github.com/phdorp/modelica-tools/issues/130), ADR 0007 (`docs/adr/0007-slot-sweeps-in-the-experiment-test-bases.md`). Ticket: #131.

## Global Constraints

- `selections: Mapping[str, str | None] | None` on `build_run_config`, `create_run`, `create_fmu_run` and `_build_hydra_defaults`. `ExperimentSpec.selections` stays `Mapping[str, str]`.
- A `None` selection drops the group's default for that run config only; the registry's defaults and every other run config are unchanged.
- Checks: `uv run pytest tests -m "not cpp"`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Conventional commits.

## Review Focus

1. The registry's `_hydra_defaults` and a second run config from the same registry still get the dropped group's default (test in Task 1).
2. A `None` selection for a group with no registered default is harmless (test in Task 1).
3. The caller's `selections` mapping is not mutated.

## File Structure

- `src/mtools/hydra_registry.py`: widen the `selections` type, update the three docstrings.
- `docs/hydra-registry.md`: the `selections` row of the `create_run` table.
- `tests/session_tools/test_hydra_registry.py`: tests next to `test_selections_apply_to_one_run_config_only`.

## Task 1: None selections

**Files:** Modify `src/mtools/hydra_registry.py`, `docs/hydra-registry.md`, `tests/session_tools/test_hydra_registry.py`.

**Produces:** `selections: Mapping[str, str | None] | None` on `_build_hydra_defaults`, `build_run_config`, `create_run`, `create_fmu_run`.

- [ ] Add tests in the class holding `test_selections_apply_to_one_run_config_only`, reusing its registry setup (`parameters/state_0` with `zero_state` and `front_position`, default `front_position`; settings with `State(px=7.0)` as the in-config value):
  - `test_none_selection_drops_default_for_one_run_config_only`: `create_run(..., selections={"parameters/state_0": None}, name="dropped")` and `create_run(..., name="kept")`; composing `dropped` gives `settings.parameters.state_0.px == 7.0`, composing `kept` gives `1.0`; `registry._hydra_defaults` still equals `{"parameters/state_0": "front_position"}`.
  - `test_none_selection_for_group_without_default_is_harmless`: a group with no default and `selections={group: None}` composes without error.
  - `test_selections_mapping_is_not_mutated`: the mapping passed to `create_run` equals its original after the call.
- [ ] Run them. Expected: `mypy` is not involved yet; the tests probably pass at runtime already (Hydra accepts `None`). Say so in the ledger; they pin the behaviour.
- [ ] Widen the `selections` annotations (signatures listed above, and the `selected_defaults` dict in `build_run_config` to `dict[str, str | None]`); write the `None` form in the three `selections` docstrings: "``None`` drops the group's registry-wide default for this run config only."
- [ ] In `docs/hydra-registry.md`, the `selections` table row: add "`None` as the option drops the group's registry-wide default for this run config only."
- [ ] Run `uv run pytest tests/session_tools/test_hydra_registry.py -n0`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass.
- [ ] Commit: `feat: let a run config's selections drop a group default with None`.

## Self-review

Spec coverage: the ticket's three behaviours (no leak, `None`, docs) map to existing test, Task 1 tests, and Task 1 doc steps. Types are consistent across the four signatures.
