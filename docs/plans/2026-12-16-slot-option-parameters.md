# Slot Option Parameters Implementation Plan

**Goal:** A slot option carries a parameter dataclass next to its class name, `SlotOption(class_name, parameters)`: selecting it fills `build.class_choices[path]` and `settings.parameters.<path>`, typed and overridable without `++`, and a registry reports an option whose path has no `Any` field before Hydra composes ([#136](https://github.com/phdorp/modelica-tools/issues/136)).

**Architecture:** An option with parameters is stored in its slot group with package `_global_` and an identity `to_config`, as the node `{"build": {"class_choices": {path: class}}, "settings": {"parameters": <path as nested dicts ending in the dataclass instance>}}`; a plain option keeps today's node `{path: class}`. Slots already merge after every other group, parents first, so the option's dataclass lands in the `Any` field of the parameter dataclass and a nested option's lands inside its parent's. A new registry check, run by `activated()` and `add_to_hydra_store()`, walks the dataclass types the registry knows and raises one `ValueError` for every option that has no `Any` field at its path. A spike (Hydra 1.3) already composed this shape: a typed override (`...tau=2.0`) works, a wrong type or unknown key fails with `ConfigCompositionException`, a nested option merges inside its parent's dataclass, and an experiment override of `settings/parameters` keeps the slot's parameters.

**Tech Stack:** Python 3.11, hydra-zen/Hydra, pytest, mypy, OpenModelica (Task 3 only).

**Spec:** [#130](https://github.com/phdorp/modelica-tools/issues/130), ADR 0006 (`docs/adr/0006-slot-options-carry-parameter-defaults.md`). Ticket: #136. `sweep_slots` and `SweepResult.choices` (#137) and the `kinematic_vehicle` example (#138) are other tickets; this plan builds neither.

## Global Constraints

- `SlotOption(class_name: str, parameters: <dataclass instance> | None = None)`, importable from `mtools.hydra_registry`; `register_slot(path, options: Mapping[str, str | SlotOption], *, default=None, name=None) -> str`; a plain string option is `SlotOption(string)`.
- Selecting an option with parameters fills `build.class_choices[path]` and `settings.parameters.<path>`; the parameters are typed and overridable without `++`; a wrong type or unknown key fails at composition.
- Slot options merge after `settings/parameters`, parents before nested slots, so a nested option's parameters land inside the parent option's.
- `activated()` and `add_to_hydra_store()` check every slot option that carries parameters before Hydra sees the store. If no parameter dataclass the registry knows declares an `Any` field at its path, they raise `ValueError` naming the slot group, the option and `settings.parameters.<path>`.
- The dataclasses the registry knows are the `settings/parameters` options, the parameters of `settings` options, those of registered run configs, and for a nested slot the parent slot option's dataclass.
- The check is independent of registration order and mutates nothing.
- A raw `++build.class_choices` choice carries no parameters (documented, no code).
- Checks: `uv run pytest tests -m "not cpp"` while iterating, the full `uv run pytest tests` before the end, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Conventional commits.
- The registry stays free of OMC: Tasks 1, 2 and 4 run without OpenModelica.

## Review Focus

1. Options without parameters (a string or `SlotOption(str)`) behave exactly as before: same node shape, no `settings.parameters` entry. Task 1.
2. A stale-hint map (`sim_tools._slot_groups`) still finds a slot's path when the group's first option carries parameters. Task 1.
3. `~build/slot/<name>` and a `create_run(class_choices=...)` drop of a slot's default drop its parameters too (the `Any` field stays `{}`). Task 1.
4. A failed activation leaves the registry unchanged: registering the missing dataclass afterwards makes the same registry activate. Task 2.
5. A field typed `float` (or any non-`Any` type), or a missing field, does not count; an `Any` field reached through typed nested dataclass fields does. Task 2.
6. `parameters=` that is a dataclass type, not an instance, fails at `register_slot` and registers nothing. Task 1.

## File Structure

- `src/mtools/hydra_registry.py`: `SlotOption`, option storage in `register_slot`, option bookkeeping, `_check_slot_parameters`, calls in `activated()` and `add_to_hydra_store()`.
- `src/mtools/internal/sim_tools.py`: `_slot_groups` reads the path from both option node shapes.
- `tests/session_tools/test_hydra_registry.py`: `TestSlotOptionParameters` and `TestSlotParameterCheck`, no OMC.
- `tests/session_tools/test_slot_groups.py`: the hint map with a parameter option.
- `tests/session_tools/test_slot_parameters.py` (new): the real run on `Composition.mo`.
- `docs/hydra-registry.md`: `SlotOption` and the `Any` field rule.

## Task 1: SlotOption composes class choice and parameters

**Files:** Modify `src/mtools/hydra_registry.py`, `src/mtools/internal/sim_tools.py`, `tests/session_tools/test_hydra_registry.py`, `tests/session_tools/test_slot_groups.py`.

**Produces:** `SlotOption` (frozen dataclass, `class_name: str`, `parameters: Any = None`); `register_slot(..., options: Mapping[str, str | SlotOption], ...)`; `HydraZenRegistry._slot_options: dict[str, dict[str, SlotOption]]` (slot group to option name to option, every option normalised to a `SlotOption`, registration order).

- [ ] Add `class TestSlotOptionParameters` to `test_hydra_registry.py`, with the fixture and helpers of `TestRegisterSlot` (copy them, or extract a shared base). Module-level dataclasses: `Params` (`k: float = 1.0`, `vehicle: Any = field(default_factory=dict)`, `unit: Any = field(default_factory=dict)`), `LagParams` (`tau: float = 0.5`), `UnitParams` (`guidance: Any = field(default_factory=dict)`, `gain: float = 1.0`). Each test registers `settings/parameters` with `{"default": Params()}` as default, then the slots, then `self._run(registry)`; `registry.compose("m", overrides)` gives `cfg`. The slot `vehicle` has `{"kin": "Lib.Kin", "lag": SlotOption("Lib.Lag", LagParams())}`. Tests:
  - `test_a_plain_option_leaves_the_parameters_alone`: default `kin` composes `build.class_choices == {"vehicle": "Lib.Kin"}` and `dict(cfg.settings.parameters.vehicle) == {}`; `SlotOption("Lib.Kin")` as option behaves the same.
  - `test_an_option_with_parameters_fills_both_places`: `build/slot/vehicle=lag` gives class choices `{"vehicle": "Lib.Lag"}` and `dict(cfg.settings.parameters.vehicle) == {"tau": 0.5}`, `cfg.settings.parameters.k == 1.0`.
  - `test_a_parameter_of_the_option_overrides_without_plus`: add `settings.parameters.vehicle.tau=2.0` gives `2.0`.
  - `test_a_wrong_type_or_an_unknown_key_fails_at_composition`: `settings.parameters.vehicle.tau=abc` and `settings.parameters.vehicle.bad=1` each raise `ConfigCompositionException` (already imported).
  - `test_dropping_the_slot_drops_its_parameters`: with default `lag`, `~build/slot/vehicle` gives `{}` class choices and `dict(cfg.settings.parameters.vehicle) == {}`; `create_run(class_choices={"vehicle": "Lib.Mine"})` does the same for that run config.
  - `test_a_nested_option_composes_inside_the_parent_option`: slots `unit` (`{"u": SlotOption("Lib.U", UnitParams())}`) and `unit.guidance` (`{"l": SlotOption("Lib.L", LagParams())}`, `name="guidance"`); `build/slot/unit=u build/slot/guidance=l` gives class choices `{"unit": "Lib.U", "unit.guidance": "Lib.L"}` and `cfg.settings.parameters.unit` equal to `{"guidance": {"tau": 0.5}, "gain": 1.0}`; the override `settings.parameters.unit.guidance.tau=3.0` and `settings.parameters.unit.gain=2.0` work. Run it twice, registering the nested slot before and after its parent; the result is the same.
  - `test_an_experiment_that_overrides_the_parameters_keeps_the_slot_parameters`: `register_experiment(name="e", base_run_config=run, overrides={"settings/parameters": Params(k=5.0)}, selections={"build/slot/vehicle": "lag"})`; `registry.compose_experiment("e")` gives `k == 5.0` and `vehicle.tau == 0.5`, class choices `{"vehicle": "Lib.Lag"}`.
  - `test_an_option_with_parameters_survives_add_to_hydra_store`: after `registry.add_to_hydra_store()`, plain `hydra.compose("m", overrides=["build/slot/vehicle=lag"])` inside `initialize(version_base=None, config_path=None)` gives the same two entries (copy the pattern of the existing `add_to_hydra_store` test for slots).
  - `test_parameters_must_be_a_dataclass_instance`: `SlotOption("Lib.Lag", LagParams)` (the type) and `SlotOption("Lib.Lag", {"tau": 1})` each make `register_slot` raise `ValueError` matching the option name; afterwards the slot name is free (a second `register_slot` with the same name works).
- [ ] In `tests/session_tools/test_slot_groups.py` add `test_the_hint_map_finds_the_path_of_a_parameter_option`: a registry whose slot `c` has `{"two": SlotOption("Composition.Two", TwoParams()), "one": "Composition.One"}` (a first option with parameters), then `with registry.activated(): sim_tools._slot_groups() == {"c": "build/slot/c"}`. Use the file's `NoParameters`-style dataclass, extended with `c: Any = field(default_factory=dict)`.
- [ ] Run them. Expected: `ImportError: cannot import name 'SlotOption'` in the registry tests; `NameError`/`ImportError` for the hint test.
- [ ] Implement in `hydra_registry.py`: `SlotOption` (documented; it validates nothing itself). In `register_slot`, normalise every option to a `SlotOption`, validate `parameters` (a dataclass instance or `None`, else `ValueError` naming the option) before registering anything, then store plain options as today and each option with parameters in a second group store `self._store(group=group, package="_global_", to_config=lambda node: node)` as `{"build": {"class_choices": {path: class}}, "settings": {"parameters": <nested>}}`, where `<nested>` turns `a.b` into `{"a": {"b": parameters}}`. The identity `to_config` is required: the default one turns the dataclass instance into a `_target_` node. Record `self._slot_options[group]`. Keep the existing documentation of `register_slot` in step (`options: Mapping[str, str | SlotOption]`, the new `ValueError` case).
- [ ] In `internal/sim_tools.py` `_slot_groups`, read an option node's paths from the keys of `node["build"]["class_choices"]` when the node has a `build` key, and from the node's own keys otherwise. Update its docstring.
- [ ] Run `uv run pytest tests/session_tools/test_hydra_registry.py tests/session_tools/test_slot_groups.py -n0`, then `uv run mypy src tests` and `uv run isort --check-only src tests examples`. Expected: all pass.
- [ ] Commit: `feat: add SlotOption with parameters to register_slot`.

## Task 2: Check that every slot option has an Any field

**Files:** Modify `src/mtools/hydra_registry.py`, `tests/session_tools/test_hydra_registry.py`.

**Consumes:** Task 1's `SlotOption`, `_slot_options`, `_slots`.
**Produces:** `HydraZenRegistry._check_slot_parameters() -> None`, called first in `activated()` (before Hydra's store is touched) and in `add_to_hydra_store()`; it raises `ValueError`.

- [ ] Add `class TestSlotParameterCheck` (no OMC, `_reset_global_hydra` fixture, same helpers). The parameter dataclasses are those of Task 1 plus `TypedParams` (`vehicle: float = 0.0`). Each test registers the slot `vehicle` with `{"lag": SlotOption("Lib.Lag", LagParams())}` unless it says otherwise. Tests, each run for both entry points (`with registry.activated(): pass` and `registry.add_to_hydra_store()`) via `pytest.mark.parametrize`:
  - `test_no_parameter_dataclass_declares_the_field`: `Params` without a `vehicle` field as the only `settings/parameters` option raises `ValueError` matching `build/slot/vehicle`, `lag` and `settings.parameters.vehicle`; so does a `TypedParams` (field typed `float`); so does a registry with no `settings/parameters` group at all.
  - `test_any_field_in_a_settings_parameters_option_passes`: `Params` passes; so does a registry where only the second of two options declares the field.
  - `test_any_field_in_the_parameters_of_a_settings_option_passes`: no `settings/parameters` group; `register_group_options("settings", {"default": RunSettings(parameters=Params())})` passes; the same with a `RunSettings(parameters=MISSING)` option raises.
  - `test_any_field_in_the_parameters_of_a_run_config_passes`: no groups; `create_run(..., settings=RunSettings(parameters=Params()), name="m")` passes.
  - `test_the_check_does_not_depend_on_the_registration_order`: the slot registered before the `settings/parameters` group, and after it, give the same result (pass with `Params`, raise with `TypedParams`); a run config created before the slot or after it too.
  - `test_an_any_field_behind_typed_nested_dataclasses_passes`: path `unit.guidance` with a `Params` whose `unit: UnitParams` (typed) and `UnitParams.guidance: Any` passes.
  - `test_a_nested_slot_needs_the_parent_option_to_declare_its_field`: slots `unit` (`SlotOption("Lib.U", UnitParams())`) and `unit.guidance` (`SlotOption("Lib.L", LagParams())`, `name="guidance"`) with `Params` (`unit: Any`) pass; replacing `unit`'s option by a plain string, or `UnitParams` by one without `guidance`, raises naming `build/slot/guidance` and `settings.parameters.unit.guidance`.
  - `test_plain_options_need_no_field`: a slot of plain strings with no `settings/parameters` group passes.
  - `test_every_offending_option_is_reported`: two slots each with an offending option raise one `ValueError` that names both.
  - `test_a_failed_activation_changes_nothing`: after the `ValueError`, `registry.register_group_options("settings/parameters", {"default": Params()}, default="default")` and a second `activated()` pass.
- [ ] Run them. Expected: failures `DID NOT RAISE ValueError` for the raising cases.
- [ ] Implement `_check_slot_parameters` and the bookkeeping it needs: record the config of every option registered through `register_group_option` (group to option name to config), so the `settings/parameters` options, the `settings` options and the experiment overrides of those groups are known (find a group by its package, `settings.parameters` or `settings`, through `_group_names`). A registered run config's parameters come from its `settings` field (a `default_factory` that builds a `RunSettings`), an option's from its `parameters` attribute or field default. Anything that is not a dataclass type or instance (`MISSING`, a `hydra_zen.builds` node, a string) is skipped. A slot path is checked for every prefix `Q` of its segments (including the empty prefix): for the empty prefix the candidate dataclass types are the three sources above, for a longer prefix that is the path of a registered slot they are the types of that slot's options that carry parameters; the path is declared if any candidate has the remaining segments as dataclass fields, every field before the last typed as a dataclass and the last typed `Any` (resolve annotations with `typing.get_type_hints`, falling back to the raw field type when a forward reference cannot be resolved). The `ValueError` has one line per offending option, in slot then option order, each naming `build/slot/<name>`, the option name and `settings.parameters.<path>`, and ends with how to fix it: declare the field as `Any` with the default `{}` or with the model's own class's parameters.
- [ ] Call it at the top of `activated()` and of `add_to_hydra_store()`, before anything is enqueued or stored.
- [ ] Run `uv run pytest tests/session_tools/test_hydra_registry.py -n0`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass (the other registry tests have no parameter options and still pass).
- [ ] Commit: `feat: reject slot options without an Any field`.

## Task 3: A chosen-class-only parameter reaches the result

**Files:** Create `tests/session_tools/test_slot_parameters.py`.

**Consumes:** Tasks 1 and 2 (no new code expected).

- [ ] Write the OMC tests (no `cpp` mark), with the model and the registry helper of `test_slot_sweeps.py` (`MODEL`, `Composition.Holder`). Dataclasses: `Params` with `c: Any = field(default_factory=dict)` and `TwoParams(onlyTwo: float = 7.0)`; the registry registers `settings/parameters` with `{"default": Params()}` and the slot `c` with `{"one": "Composition.One", "two": SlotOption("Composition.Two", TwoParams())}`, default `two`, and `create_run(model_name="Composition.Holder", model_path=MODEL, name="holder")`. `Composition.Two.onlyTwo` exists only in `Two`; the default experiment stops at 1 s and `cy = c.y`, so the last `cy` is `onlyTwo`. Tests:
  - `test_a_chosen_class_only_parameter_reaches_the_result`: `with registry.activated(): simulate_run(registry.compose("holder", []))["Composition.Holder"].iloc[-1]["cy"] == 7.0`; with the override `settings.parameters.c.onlyTwo=3.0` it is `3.0`.
  - `test_selecting_the_plain_option_runs_without_parameters`: `build/slot/c=one` gives `1.0`.
  - `test_a_multirun_over_the_options_gives_each_job_its_parameters`: `simulate(run, overrides=["build/slot/c=one,two"], multirun=True, registry=registry, sweep_dir=str(tmp_path))` returns two results; the one with class choice `Composition.Two` has `cy == 7.0` and `result.config.settings.parameters.c.onlyTwo == 7.0`, the other `cy == 1.0`.
- [ ] Run `uv run pytest tests/session_tools/test_slot_parameters.py -n0`. Expected: pass (the behaviour exists after Tasks 1 and 2; the test pins it). If it fails, find the cause with `systematic-debugging`.
- [ ] Run `uv run pytest tests -m "not cpp"`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass.
- [ ] Commit: `test: run a slot option with parameters end to end`.

## Task 4: Docs

**Files:** Modify `docs/hydra-registry.md`.

- [ ] In the "Slots" section document `SlotOption(class_name, parameters)` and `options: Mapping[str, str | SlotOption]` (a plain string is `SlotOption(string)`): selecting an option fills `build.class_choices[path]` and, with parameters, `settings.parameters.<path>`, typed and overridable without `++` (`settings.parameters.vehicle.tau=2.0`); a wrong type or unknown key fails at composition; `~build/slot/<name>` drops both; slot options merge after `settings/parameters`, parents before nested slots, so a nested option's parameters land inside the parent's; an experiment that overrides `settings/parameters` keeps them; a raw `++build.class_choices` choice carries no parameters, its parameters still need `++`. Add the `Any` field rule: the parameter dataclass declares the slot's field typed `Any`, with a default of `{}` or the model's own class's parameters with each option's dataclass subclassing them (one short code example); `activated()` and `add_to_hydra_store()` raise a `ValueError` naming the slot group, the option and `settings.parameters.<path>` otherwise; list which dataclasses count (the four sources of the Global Constraints). Fix the sentence "options fill that one entry" and the `register_slot` signature line that now differ.
- [ ] Check every name and command in the new text against the tests of Tasks 1 to 3.
- [ ] Commit: `docs: document slot options with parameters`.

## Self-review

Spec coverage: registry seam, typed override, composition failure (Task 1); nested option and experiment (Task 1); the `ValueError` from both entry points, order independence (Task 2); end to end on `Composition.mo` (Task 3); docs bullet (Task 4); full suite, mypy, isort (Tasks 1 to 4 and the final run). Types agree: `SlotOption.parameters` is a dataclass instance or `None`; `_slot_options` holds `SlotOption` for every option; `_check_slot_parameters` is the only name Task 2 adds. Proportion: tests dominate by design; code steps give signatures and storage shape only.
