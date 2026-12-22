# Slots in the Registry Implementation Plan

**Goal:** A model author registers a slot with `HydraZenRegistry.register_slot`, and users pick, drop and sweep its options with Hydra group overrides (`build/slot/<name>=opt`, `~build/slot/<name>`, `-m build/slot/a=x,y build/slot/b=u,v`) ([#133](https://github.com/phdorp/modelica-tools/issues/133)).

**Architecture:** A slot is a Hydra group `build/slot/<name>` stored with package `build.class_choices`; each option is a one-entry dict `{path: class_name}` that merges into `Build.class_choices`. The registry keeps its slots apart from the one-package-per-group bookkeeping of `register_group_name`, because several groups fill one package. `_build_hydra_defaults` appends every slot group after all other groups, parents before nested slots. `create_run(class_choices=...)` fixes entries in the run config and drops the default of every slot it fixes. A spike (Hydra 1.3, plain dict options in a `ZenStore` group with `package="build.class_choices"`) already composes `{}` after `~build/slot/a`, a nested slot as the extra key `a.b`, and a `null` default that `build/slot/b=u` fills and `~build/slot/b` removes.

**Tech Stack:** Python 3.11, hydra-zen/Hydra, pytest, mypy, OpenModelica (Task 3 only).

**Spec:** [#130](https://github.com/phdorp/modelica-tools/issues/130), ADR 0003 (`docs/adr/0003-class-choices-in-the-run-config.md`). Ticket: #133. `SlotOption` with parameters, the missing-`Any`-field check, sweep bases and the stale-nested hint are other tickets (#134, #136, #137); this plan builds none of them.

## Global Constraints

- `register_slot(path, options: Mapping[str, str], *, default=None, name=None) -> str`; it returns the group `build/slot/<name>`.
- `name` defaults to the path's last segment, lower-cased; a clash raises `ValueError`.
- Every slot is in the defaults list, `null` without a default, placed after every other group, parents before nested slots.
- Experiment `selections` take slot groups.
- `create_run(class_choices=...)` fixes a composition; a path it fixes drops that slot's registry-wide default for that run config; a command-line group override still wins.
- `'++build.class_choices={path:Class}'` keeps working for unregistered slots (no code; documented).
- Checks: `uv run pytest tests -m "not cpp"` while iterating, the full `uv run pytest tests`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Conventional commits.
- The registry stays free of OMC: Tasks 1 and 2 run without OpenModelica.

## Review Focus

1. A failed `register_slot` (name clash, default not among the options, bad name) registers nothing: no group, no defaults entry. Tests in Task 1.
2. Two names that differ only in case, or a name equal to a group registered with `register_group_name`, clash. Task 1.
3. A nested slot registered before its parent still puts the parent first in the defaults list. Task 1.
4. `create_run(class_choices=...)` neither mutates the caller's mapping nor drops the default for another run config of the registry; a fixed path without a registered slot, and a slot without a default, are harmless. Task 2.
5. An explicit `selections` entry for a slot group wins over the drop that `class_choices` implies. Task 2.

## File Structure

- `src/mtools/hydra_registry.py`: `register_slot`, the slot bookkeeping, `_build_hydra_defaults` appends slots, `create_run(class_choices=...)`.
- `tests/session_tools/test_hydra_registry.py`: `TestRegisterSlot` and `TestCreateRunClassChoices`, both without OMC.
- `tests/session_tools/test_slot_sweeps.py` (new): the real multirun on `Composition.mo`.
- `docs/hydra-registry.md`: the slots section.

## Task 1: register_slot

**Files:** Modify `src/mtools/hydra_registry.py`, `tests/session_tools/test_hydra_registry.py`.

**Produces:** `HydraZenRegistry.register_slot(path: str, options: Mapping[str, str], *, default: str | None = None, name: str | None = None) -> str`; `HydraZenRegistry._slots: dict[str, str]` (group `build/slot/<name>` to slot path, registration order); `_hydra_defaults["build/slot/<name>"]` holds the default option or `None`.

- [ ] Add `class TestRegisterSlot` to `test_hydra_registry.py`, with the `_reset_global_hydra` autouse fixture of `TestCreateRun`. A helper builds `HydraZenRegistry(store=hydra_zen.ZenStore())` and a run config with `registry.create_run(model_name="M", model_path=Path("M.mo"), include_experiment_group=True, name="m")` after the slots are registered; `registry.compose("m", overrides)` returns the config. Tests, each asserting `dict(cfg.build.class_choices)`:
  - `test_register_slot_returns_the_group_and_fills_class_choices`: `register_slot("guidance", {"pn": "Lib.PN", "pp": "Lib.PP"}, default="pn")` returns `"build/slot/guidance"`; no override gives `{"guidance": "Lib.PN"}`, `build/slot/guidance=pp` gives `{"guidance": "Lib.PP"}`, `~build/slot/guidance` gives `{}`.
  - `test_slot_without_default_is_null_until_selected`: no default gives `{}`; `build/slot/guidance=pp` gives `{"guidance": "Lib.PP"}`; `~build/slot/guidance` composes too (gives `{}`).
  - `test_two_slots_fill_separate_entries`: slots `a` (default `x`) and `b` (default `u`) give `{"a": "Lib.X", "b": "Lib.U"}`; `build/slot/a=y` changes only `a`.
  - `test_nested_slot_composes_next_to_its_parent`: `register_slot("unit.guidance", {"pn": "Lib.PN"})` and `register_slot("unit", {"simple": "Lib.Simple"}, default="simple")` give `{"unit": "Lib.Simple"}`, and with `build/slot/guidance=pn` give `{"unit": "Lib.Simple", "unit.guidance": "Lib.PN"}`.
  - `test_slot_name_defaults_to_the_lower_cased_last_segment`: `register_slot("unit.Guidance", {...})` returns `"build/slot/guidance"`; `name="law"` returns `"build/slot/law"`.
  - `test_slot_name_clash_raises_and_registers_nothing`: a second slot with the same name, with names differing only in case (`a.Law` after `b.law`), and a name equal to a group of `register_group_name("build/slot/law")` each raise `ValueError` matching `"build/slot/law"`; afterwards the registry still composes as before and the failed slot's options do not exist (`build/slot/<other name>=...` of the failed call is rejected by Hydra).
  - `test_register_slot_rejects_a_default_outside_the_options`: `ValueError` matching `"default option"` and `"pp"`; nothing registered (a later `register_slot` with the same name succeeds).
  - `test_register_slot_rejects_a_name_that_is_not_a_group_name`: `register_slot("'My Slot'", {...})` raises `ValueError` telling the caller to pass `name=`; the same path with `name="my_slot"` works. A group name is a non-empty string of letters, digits and underscores that does not start with a digit.
  - `test_slot_defaults_follow_every_other_group_with_parents_first`: with the group `settings/parameters` registered (any option, default), slots registered child-first (`unit.guidance`, then `unit`, then `engine`); the run config's defaults list (`mtools.hydra_registry._run_config_defaults`) lists `build/slot/unit` before `build/slot/guidance`, and every `build/slot/*` entry after `settings/parameters`; the `unit`/`guidance` order holds although `guidance` was registered first.
  - `test_experiment_selections_take_slot_groups`: `register_experiment(name="pp", base_run_config=run, selections={"build/slot/guidance": "pp"})`, then `registry.compose_experiment("pp")` gives the `pp` class; an experiment selecting `{"build/slot/guidance": None}` gives `{}`; `compose("m")` without the experiment still gives the default.
  - `test_slots_survive_add_to_hydra_store`: after `registry.add_to_hydra_store()` plain `hydra.compose("m", overrides=["build/slot/guidance=pp"])` inside `initialize(version_base=None, config_path=None)` gives the `pp` class (the command-line path).
- [ ] Run them. Expected: all fail with `AttributeError: ... 'register_slot'`.
- [ ] Implement in `hydra_registry.py`: `self._slots: dict[str, str] = {}` in `__init__`; `register_slot` as signed above. It validates everything first and registers last (so a failure registers nothing): non-empty `path`; the name rule above; the group `build/slot/<name>` not in `self._slots` and not in `self._group_names`; `default in options` when given. It then stores each option as the dict `{path: class_name}` with `self._store(group=group, package="build.class_choices")(option_dict, name=option_name)`, records `self._slots[group] = path` and `self._hydra_defaults[group] = default`. Do not call `register_group_name`: several slot groups fill the package `build.class_choices`, which that bookkeeping forbids.
- [ ] In `_build_hydra_defaults`, after the loop over `_group_names`, loop over `self._slots` sorted by the path's dot-separated segments as a tuple (a parent sorts before its nested slots) and append `{key: selections[group]}` for each slot group present in `selections`, with the same `override /` handling. Keep the early return for empty `selections`.
- [ ] Run `uv run pytest tests/session_tools/test_hydra_registry.py -n0`. Expected: all pass.
- [ ] Run `uv run mypy src tests` and `uv run isort --check-only src tests examples`. Expected: no errors.
- [ ] Commit: `feat: register slots as build/slot groups in the registry`.

## Task 2: create_run class_choices

**Files:** Modify `src/mtools/hydra_registry.py`, `tests/session_tools/test_hydra_registry.py`.

**Consumes:** Task 1's `register_slot`, `_slots`, `_hydra_defaults`.
**Produces:** `create_run(..., class_choices: Mapping[str, str] | None = None, ...)` (keyword-only, after `omc_flags`).

- [ ] Add `class TestCreateRunClassChoices` (same helpers as Task 1) with a slot `guidance` (options `pn`, `pp`, default `pn`) and a slot `unit` (no default). Tests:
  - `test_class_choices_fill_the_run_config`: `create_run(..., class_choices={"x": "Lib.X"})` composes `{"x": "Lib.X", "guidance": "Lib.PN"}` (the default of an unfixed slot stays).
  - `test_class_choices_beat_a_slot_default`: `class_choices={"guidance": "Lib.Mine"}` composes `{"guidance": "Lib.Mine"}`, not `Lib.PN`.
  - `test_command_line_override_beats_class_choices`: the same run config with `build/slot/guidance=pp` composes `{"guidance": "Lib.PP"}`.
  - `test_fixing_a_path_drops_the_default_for_that_run_config_only`: a second run config from the same registry without `class_choices` still composes `{"guidance": "Lib.PN"}`; `registry._hydra_defaults["build/slot/guidance"] == "pn"` afterwards.
  - `test_selection_none_drops_a_slot_default_for_one_run_config`: `selections={"build/slot/guidance": None}` composes `{}` for that run config and `{"guidance": "Lib.PN"}` for another.
  - `test_explicit_selection_wins_over_the_class_choices_drop`: `class_choices={"guidance": "Lib.Mine"}` with `selections={"build/slot/guidance": "pp"}` composes `{"guidance": "Lib.PP"}`.
  - `test_class_choices_without_a_slot_or_default_are_harmless`: a fixed path with no registered slot, and a fixed path of the default-less slot `unit`, compose exactly the given choices; the caller's mapping equals its original afterwards.
- [ ] Run them. Expected: `TypeError: ... unexpected keyword argument 'class_choices'` for those that pass it; `test_selection_none_drops_a_slot_default_for_one_run_config` passes already.
- [ ] Implement: `create_run` takes `class_choices`, sets `Build(class_choices=dict(class_choices or {}))`, and passes `build_run_config` a copy of `selections` extended with `{group: None}` for every registered slot whose path is a key of `class_choices` and whose group is not already in `selections`. Never mutate the caller's mappings. Write the argument in the docstring: "Fixes the class of each slot path; a path it fixes drops that slot's registry-wide default for this run config, and a group override on the command line still wins."
- [ ] Run `uv run pytest tests/session_tools/test_hydra_registry.py -n0`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass.
- [ ] Commit: `feat: add class_choices to create_run`.

## Task 3: A real multirun over two slots

**Files:** Create `tests/session_tools/test_slot_sweeps.py`.

**Consumes:** Tasks 1 and 2 (no new code expected).

- [ ] Write `test_multirun_over_two_slots_runs_every_combination` (OMC needed, no `cpp` mark): a registry with the group `settings/parameters` (an empty parameter dataclass as default, as other `session_tools` tests do), slots `register_slot("c", {"one": "Composition.One", "two": "Composition.Two"}, default="one")` and `register_slot("M", {"one": "Composition.One", "two": "Composition.Two"}, default="one")` (group names `c` and `m`), and `create_run(model_name="Composition.Holder", model_path=<tests/omc_backend/models/Composition.mo, resolved from __file__>, name="holder")`. `sim_tools.simulate(run, overrides=["build/slot/c=one,two", "build/slot/m=one,two"], multirun=True, registry=registry, sweep_dir=str(tmp_path))` returns 4 `SweepResult`s. Assert every job's `config.build.class_choices` is a distinct one of the four combinations, and its solution's last `cy` and `my` are `1.0` for `Composition.One` and `20.0` for `Composition.Two` (`One` has `k = 1`, `Two` has `onlyTwo = 20`; the default experiment stops at 1 s), so a result proves which class ran. If `Composition.Holder` needs more than this to build, follow `tests/omc_backend/test_composition.py`.
- [ ] Run `uv run pytest tests/session_tools/test_slot_sweeps.py -n0`. Expected: pass (the behaviour exists after Tasks 1 and 2; the test pins it). If it fails, find the cause with `systematic-debugging`.
- [ ] Run `uv run pytest tests -m "not cpp"`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass.
- [ ] Commit: `test: sweep two slots in a real multirun`.

## Task 4: Docs

**Files:** Modify `docs/hydra-registry.md`.

- [ ] Add the rows `build.class_choices` to the override table and the tree of "The run config", and a section "Slots" after "Config groups" covering, briefly: `register_slot(path, options, default=None, name=None)` and the group it returns; a slot is a group `build/slot/<name>` whose options fill `build.class_choices[path]`; the name default and `ValueError` on a clash; every slot is in the defaults list (`null` without a default), so register slots before creating run configs; the command-line forms `build/slot/guidance=pn`, `~build/slot/guidance`, `-m build/slot/a=x,y build/slot/b=u,v`; experiment `selections` with slot groups; `create_run(class_choices=...)` (beats a slot default, loses to a command-line override; add `class_choices` to the `create_run` argument table); the `++` escape hatch `'++build.class_choices={path:Class}'` for an unregistered slot, with the warning that two dict sweeps of `build.class_choices` in one multirun collapse into one dimension (Hydra cannot tell them apart); and the advice to register a slot without a default when several models share a registry, otherwise its default reaches a run config whose model has no such slot (drop it there with `selections={"build/slot/<name>": None}`).
- [ ] Check every command and name in the new text against the tests of Tasks 1 to 3.
- [ ] Commit: `docs: document slots in the registry`.

## Self-review

Spec coverage: `register_slot` and naming (Task 1), defaults placement and `null` default (Task 1), experiment selections (Task 1), `create_run(class_choices)` precedence (Task 2), `selections={...: None}` for one run config (Task 2), real multirun (Task 3), docs bullets (Task 4), `++` unchanged (documented; `Build.class_choices` is already a plain dict field). Types agree: `Mapping[str, str]` options, `dict[str, str]` in `_slots`/`_hydra_defaults` values `str | None`. Proportion: tests dominate by design; code steps give signatures only.
