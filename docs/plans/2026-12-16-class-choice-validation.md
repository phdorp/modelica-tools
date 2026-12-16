# Class Choice Validation Implementation Plan

**Goal:** Bad class choices fail before translation, all at once, by config path, with a stale nested choice naming the fix ([#134](https://github.com/phdorp/modelica-tools/issues/134)).

**Architecture:** The inspection of #132 (`src/mtools/internal/omc/composition.py`, driven by `build._inspect`) already reports a missing path, a missing class and a non-replaceable class in one `ConfigError`. This plan adds the rest of ADR 0005's checks to `composition._resolve_path`: a non-replaceable component and a `final` element, which OMC 1.27.2 accepts. It gives a stale nested choice its own line, whose fix names the slot's Hydra group. The group comes from a path → group mapping that `build(...)` takes as a keyword argument and that stays out of `BuildConfig` and the cache key. The run layer (`internal/sim_tools.simulate_run`) builds the mapping from the `build/slot/*` groups of Hydra's active config store. Run-config validation rejects an indexed path segment.

**Tech Stack:** Python 3.11, pytest, mypy, OpenModelica (Tasks 1, 2, 4), hydra-zen/Hydra.

**Spec:** [#130](https://github.com/phdorp/modelica-tools/issues/130), ADR 0005 (`docs/adr/0005-class-choices-checked-in-the-inspection.md`). Ticket: #134. Out of scope (other tickets): `SlotOption` with parameters (#136), `sweep_slots` and `SweepResult.choices` (#137), error headers and log lines naming the choices (#135).

## Global Constraints

- All failing choices go into one `ConfigError` under `Invalid config for 'M':`, one line per choice in path order, each starting `build.class_choices.<path>: `.
- A stale nested choice reads `build.class_choices.<path>: '<parent>' is '<Class>', which has no replaceable element '<name>'; remove it with ~build/slot/<group>`. Without a group for that path the fix reads `remove '<path>' from build.class_choices`.
- The backend stays Hydra-free. The path → group mapping is not part of the cache key, and a cache hit never inspects.
- A load failure in the inspection raises the same `TranslationError` the build would (already so; do not change it).
- `sim_tools.simulate` rejects an indexed segment by config path: `build.class_choices.wheels[2]: a class cannot be chosen per array element`.
- Checks: `uv run pytest tests -m "not cpp"` while iterating, the full `uv run pytest tests` before the end, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Conventional commits.

## Review Focus

1. A `final` or non-replaceable element reached through an inherited or redeclared class is judged by the element in effect, and a valid choice of a replaceable element (every test of `test_composition.py` that builds) still builds. Task 1.
2. Several bad choices of different kinds, some found only by the later inspection passes, still come out in one error in path order. Task 1.
3. A stale nested choice whose parent is not itself a chosen slot (a plain missing element) keeps its `has no element` line. Task 2.
4. The mapping never reaches the cache key: two builds that differ only in the mapping share one cache entry. Task 2.
5. `wheels[2]` is reported once, as the indexed-segment problem, not also as "expected a slot path". Task 3.
6. A run without an active store, or with a store that has no slots, builds with an empty mapping and behaves as today. Task 4.

## File Structure

- `src/mtools/internal/omc/composition.py`: the replaceable and `final` checks, the stale line.
- `src/mtools/internal/omc/build.py`: `build(..., slot_groups=...)` handed to `_inspect` and `composition.resolve_slots`.
- `src/mtools/internal/run_config.py`: the indexed-segment problem.
- `src/mtools/internal/sim_tools.py`: reads the slot groups of the active store, passes them to `build`.
- `tests/omc_backend/test_composition.py`, `tests/omc_backend/test_cache_key.py` (or `test_cache.py`): backend seam, real OMC on `Composition.mo`.
- `tests/session_tools/test_config_validation.py`, `tests/session_tools/test_sim_tools.py`: run layer.
- `docs/omc-backend.md`: checks, error, limitation.

## Task 1: Replaceable and final checks

**Files:** Modify `src/mtools/internal/omc/composition.py`, `tests/omc_backend/test_composition.py`; `tests/omc_backend/models/Composition.mo` only if a fixture is missing.

**Produces:** problem lines `build.class_choices.<path>: '<name>' is not replaceable` (existing `composition.not_replaceable(path)`, now also for a component) and `build.class_choices.<path>: '<name>' is final` (new `composition.final_element(path)`), with `<name>` the last path segment.

OMC's instance tree gives each element a `prefixes` mapping: `{"replaceable": ...}` for a replaceable element and `{"final": True, "replaceable": True}` for a `final replaceable` one (`Composition.Holder`: `c`, `M`, `wheels`, `fixedC` are replaceable, `fixedC` is also final, the component `m` has no `prefixes` key).

- [ ] Add tests to `test_composition.py`, using `_composed(choices, model_name=...)` and the `ConfigError` pattern of `test_a_missing_slot_path_and_a_missing_class_are_config_errors_before_translation`:
  - `test_a_component_that_is_not_replaceable_is_reported_as_such`: `{"h.m": "Composition.Two"}` on `Composition.Top` raises with diagnostics `build.class_choices.h.m: 'm' is not replaceable`; a class element is not involved (`h.M` is the replaceable class).
  - `test_a_final_element_is_reported_as_such`: `{"h.fixedC": "Composition.Two"}` gives `build.class_choices.h.fixedC: 'fixedC' is final`.
  - `test_every_kind_of_bad_choice_is_reported_in_one_error_in_path_order`: `{"h.nope": Two, "h.m": Two, "h.fixedC": Two, "h.c": "Composition.Nope"}` on `Composition.Top` gives exactly four lines, sorted by path (`h.c`, `h.fixedC`, `h.m`, `h.nope`; `h.c`: `class 'Composition.Nope' not found`), the header `Invalid config for 'Composition.Top':`, and `not list((tmp_path / "runs").glob("*"))` style no-build evidence as `test_a_failed_inspection_without_the_cache_leaves_no_run_directory` uses.
  - `test_a_replaceable_component_and_class_are_still_chosen`: `{"h.c": Two, "h.M": Two}` builds (`ALL_KINDS`' paths already do this; keep the existing tests green).
- [ ] Run them. Expected: the first two fail (`build` succeeds, no `ConfigError`, because OMC accepts the choice), the third fails on the missing lines.
- [ ] Implement in `_resolve_path`, after the path resolved to an element (`instance.element` non-empty): a problem for the path when `"replaceable" not in element.get("prefixes", {})` (`not_replaceable`), else when `element["prefixes"].get("final")` (`final_element`). Check `final` first only if both hold in a way that needs it: a `final` element that is not replaceable reads `is not replaceable`. Keep the existing short-class rule (`not instance.element`).
- [ ] Run `uv run pytest tests/omc_backend/test_composition.py -n0 -m "not cpp"`. Expected: all pass. If an existing test fails because a legitimately replaceable element lacks the `replaceable` prefix (a redeclared element, an element reached through `extends` modifications), find the cause with `systematic-debugging` and rule on the smallest fix; ledger it.
- [ ] Run `uv run mypy src tests` and `uv run isort --check-only src tests examples`. Expected: no errors.
- [ ] Commit: `feat: reject class choices for final and non-replaceable elements`.

## Task 2: The stale nested choice

**Files:** Modify `src/mtools/internal/omc/composition.py`, `src/mtools/internal/omc/build.py`, `tests/omc_backend/test_composition.py`, `tests/omc_backend/test_cache_key.py`.

**Consumes:** Task 1's lines.
**Produces:** `build(config, build_values=None, named_through_inheritance=False, slot_groups: Mapping[str, str] | None = None) -> Build` (`slot_groups`: slot path → Hydra group, e.g. `{"h.c.filter": "build/slot/filter"}`); `composition.resolve_slots(..., slot_groups: Mapping[str, str] | None = None)`.

A choice is stale when a segment of its path is missing in a class that a shorter prefix of the same path chose (the prefix is a key of `class_choices`). `Composition.Holder` with `h.c: Composition.Two` and `h.c.filter: Composition.FilterFive` is the fixture: `Two` has no `filter` (`WithFilter` has one).

- [ ] Add tests to `test_composition.py`:
  - `test_a_stale_nested_choice_names_the_chosen_class_and_the_fix_without_a_group`: `{"h.c": "Composition.Two", "h.c.filter": "Composition.FilterFive"}` on `Composition.Top` gives `build.class_choices.h.c.filter: 'h.c' is 'Composition.Two', which has no replaceable element 'filter'; remove 'h.c.filter' from build.class_choices`.
  - `test_a_stale_nested_choice_names_the_slot_group`: the same with `slot_groups={"h.c.filter": "build/slot/filter"}` ends `; remove it with ~build/slot/filter`; a mapping that has other paths only keeps the without-group hint.
  - `test_a_missing_element_below_a_path_that_is_not_a_choice_keeps_its_line`: `{"h.nope": Two}` keeps `'Composition.Holder' has no element 'nope'` (also with a `slot_groups` mapping that names `h.nope`).
  - `test_stale_and_other_bad_choices_come_in_one_error`: the stale choice, `h.nope` and `h.c2: Composition.Nope`-style missing class together give all lines in path order.
- [ ] In `test_cache_key.py` (follow its helpers) add `test_the_slot_group_mapping_is_not_part_of_the_cache_key`: two builds of one composition, the second with `slot_groups={"h.c": "build/slot/c"}`, share one cache entry (second logs `Reused cached build` or `omc_runs` shows no build script; use whichever pattern `test_a_repeated_composition_is_reused_without_an_inspection` uses).
- [ ] Run them. Expected: `TypeError: ... unexpected keyword argument 'slot_groups'` for those that pass it; the stale line test fails on the line text.
- [ ] Implement: `build()` and `_inspect()` take `slot_groups` and give it to every `composition.resolve_slots` call. In `_resolve_path`, when a segment is missing and the path before it (`".".join(segments[:depth-1])`, non-empty) is a key of `walk.class_choices`, the problem reads `build.class_choices.<path>: '<prefix>' is '<chosen class>', which has no replaceable element '<segment>'; <fix>`, `<fix>` as in Global Constraints. The `missing`/`not_replaceable` flow of `_unreplaceable` stays: a last element that exists as a class that isn't replaceable still reads `is not replaceable`, stale or not. `BuildConfig`, `cache.cache_key` and `Build.simulate`'s variant builds are not changed.
- [ ] Run `uv run pytest tests/omc_backend -n0 -m "not cpp"`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass.
- [ ] Commit: `feat: name the fix for a stale nested class choice`.

## Task 3: Indexed segments in the run config

**Files:** Modify `src/mtools/internal/run_config.py`, `tests/session_tools/test_config_validation.py`.

**Produces:** the problem `build.class_choices.<path>: a class cannot be chosen per array element` for a path with a segment ending in `[<anything>]`.

- [ ] Add to the parametrized cases of `test_config_validation.py` (follow `class_choices-path`): `{"class_choices": {"wheels[2]": "Lib.X"}}` and `{"class_choices": {"h.wheels[1].k": "Lib.X"}}` each raise `ConfigError` whose diagnostics have exactly one line, `build.class_choices.<path>: a class cannot be chosen per array element`. Add a case that an indexed path and another bad value give both lines. Cover with `test_a_non_indexed_path_with_a_bad_name_keeps_its_message` that `{"h c": "Lib.X"}` still gives the `expected a slot path` line.
- [ ] Run them. Expected: they fail with the `expected a slot path such as 'a.b'` line.
- [ ] Implement in `_class_choice_problems`: for a string path with an index segment (`re.search(r"\[[^\]]*\]", segment)` in any dot-separated segment), yield the indexed message instead of the `expected a slot path` line.
- [ ] Run `uv run pytest tests/session_tools/test_config_validation.py -n0`, mypy and isort. Expected: all pass.
- [ ] Commit: `feat: reject a class choice per array element in the run config`.

## Task 4: The run layer passes the slot groups

**Files:** Modify `src/mtools/internal/sim_tools.py`, `tests/session_tools/test_sim_tools.py` (or `test_slot_sweeps.py`).

**Consumes:** Task 2's `build(..., slot_groups=...)`; `HydraZenRegistry.register_slot` and `activated()` from #133; `mtools.internal.hydra_state` for how the global store is handled.
**Produces:** `simulate_run` passes `slot_groups` (path → group) to `omc_build.build`; a private helper in `internal/sim_tools.py` reads it from `hydra.core.config_store.ConfigStore.instance().repo`'s `build/slot/*` groups. Each option of a slot group is a node `{<path>: <class>}`, so a group's path is the key of any of its options. An empty or missing `build/slot` gives `{}`.

- [ ] Add tests (OMC needed, no `cpp` mark), using `Composition.mo` and the registry pattern of `tests/session_tools/test_slot_sweeps.py`:
  - `test_a_stale_nested_choice_through_a_registry_names_the_slot_group`: registry with `settings/parameters` group as in `test_slot_sweeps.py`, `register_slot("c", {"two": "Composition.Two", "filtered": "Composition.WithFilter"})` and `register_slot("c.filter", {"five": "Composition.FilterFive"}, name="filter")`; `run = registry.create_run(model_name="Composition.Holder", ..., name="holder")`; inside `with registry.activated():` compose via `hydra.compose` as `registry.compose` does (or use `registry.compose("holder", ["build/slot/c=two", "build/slot/filter=five"])` and call `simulate(cfg)` while the registry is activated). Expect `ConfigError` whose diagnostics equal `build.class_choices.c.filter: 'c' is 'Composition.Two', which has no replaceable element 'filter'; remove it with ~build/slot/filter`.
  - `test_the_hint_falls_back_without_an_active_store`: `simulate` of a `SimulationRun` with the same two choices and no registry active gives the `remove 'c.filter' from build.class_choices` fix.
  - `test_a_valid_composition_through_a_registry_still_runs`: `build/slot/c=filtered build/slot/filter=five` runs (result of `cy` is the `WithFilter` output, `100 + 5` at t=1).
- [ ] Run them. Expected: the first fails with the without-group fix text.
- [ ] Implement the helper and pass its result as `slot_groups=`. Do not add anything to `BuildConfig`. Keep it free of OMC knowledge.
- [ ] Run the full suite `uv run pytest tests`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass.
- [ ] Commit: `feat: name the registered slot group in the stale class choice hint`.

## Task 5: Docs

**Files:** Modify `docs/omc-backend.md`.

- [ ] In "How a run works" step 2 (Compose), list the checks (path resolves; element replaceable and not `final`; chosen class exists), the one `ConfigError` under `Invalid config for 'M':` with one line per choice in path order, and the stale-nested line with its two fixes (`~build/slot/<name>` when the active Hydra store registers the slot, otherwise remove the key). Mention in step 1 that an indexed path segment (`wheels[2]`) is rejected by config path.
- [ ] In "Known limitations → Class choices", replace the claim that mtools doesn't check `final` (and the `#134` reference): mtools checks that a slot is replaceable and not `final`, because OMC accepts a `final` element and a non-replaceable class; the kind of a chosen class and `constrainedby` fit remain unchecked (OMC 1.27.2).
- [ ] Check every message in the text against the tests of Tasks 1 to 4.
- [ ] Commit: `docs: document the class choice checks`.

## Self-review

Spec coverage: missing path / missing class (existing, pinned by the Task 1 one-error test), non-replaceable component, `final`, non-replaceable class (existing) → Task 1; several bad choices in one error → Task 1; stale hint with and without mapping, mapping out of the cache key → Task 2; indexed segment → Task 3; end to end through a registry → Task 4; docs → Task 5; the load-failure `TranslationError` exists and is not touched. Names agree across tasks: `slot_groups`, `final_element`, `not_replaceable`. The plan gives signatures, messages and test names; bodies are left to the implementer.
