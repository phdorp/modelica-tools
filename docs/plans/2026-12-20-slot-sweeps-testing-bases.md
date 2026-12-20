# Slot Sweeps in the Testing Bases Implementation Plan

**Goal:** The `mtools.testing` sweep bases sweep slot options next to parameters (`sweep_slots`), and `sim_tools.SweepResult` carries each job's Hydra group choices (`choices`) so the bases match jobs to slot options ([#137](https://github.com/phdorp/modelica-tools/issues/137)).

**Architecture:** `simulate` fills `SweepResult.choices` from each job's `hydra.runtime.choices`, without the `hydra/*` groups. `_SweepPlan` (in `mtools/internal/testing.py`) gains the slot axes: they add `build/slot/<name>=a,b` overrides, extend the cartesian product in front of the parameter values, and attribute a job to its slot options through `job.choices` and to its parameter values through the job config, as today. The reference sweep needs no extra code: it already builds its overrides from the same plan, with a different base run config. The `Registry` Protocol is untouched.

**Tech Stack:** Python 3.11, Hydra/hydra-zen, pytest, mypy. Task 1 needs OpenModelica; Tasks 2 and 3 do not.

**Spec:** [#137](https://github.com/phdorp/modelica-tools/issues/137) (child of [#130](https://github.com/phdorp/modelica-tools/issues/130)), ADR 0007 (`docs/adr/0007-slot-sweeps-in-the-experiment-test-bases.md`). The `kinematic_vehicle` example is #138; this plan does not touch `examples/`. ADR 0007's `None` selection in run configs already exists (`selections: Mapping[str, str | None]` in `hydra_registry.py`) and needs no work.

## Global Constraints

- `sweep_slots: ClassVar[dict[str, list[str]]]`: slot group name (the `<name>` of `build/slot/<name>`) mapped to the option names swept; it becomes the overrides `build/slot/<name>=a,b`.
- `sweep_params` defaults to `{}`; a sweep with neither `sweep_slots` nor `sweep_params` raises `ValueError`.
- A result key lists the option names in `sweep_slots` order, then the parameter values in `sweep_params` order. A sweep without `sweep_slots` keeps today's keys.
- `sim_tools.SweepResult` gains `choices: dict[str, str]`: the job's `hydra.runtime.choices` without the `hydra/*` groups. The bases match jobs to slot options by it, so two options that fill the same class stay distinct.
- A reference sweep applies the same slot overrides to the reference run config.
- The `Registry` Protocol is unchanged; existing `Registry` doubles and existing sweep tests pass unchanged.
- `mtools.testing`'s module docstring documents `sweep_slots` and the key order.
- Checks: `uv run pytest tests -m "not cpp"` while iterating, the full `uv run pytest tests` at the end, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Conventional commits.

## Review Focus

1. A sweep without `sweep_slots` never reads `job.choices`: the existing test doubles (`FakeJob` has no `choices`) keep working. Task 2.
2. Two options of one slot that fill the same class (and so leave identical `build.class_choices`) are attributed to the right result, whatever order the jobs come back in. Task 2.
3. A job whose `choices` lacks a swept slot's group, or holds an option that was not swept, fails with a `ValueError` naming the group, not a `KeyError`. Task 2.
4. A slot with no options, or with the same option twice, fails up front with a `ValueError` naming the slot, like an empty `sweep_params` entry does today. Task 2.
5. `SweepResult(config=..., solutions=...)` without `choices` still constructs. Task 1.
6. A job in which a group was dropped (`~build/slot/<name>`, so it has no choice) does not put `None` into `choices`. Task 1.

## File Structure

- `src/mtools/sim_tools.py` - `SweepResult.choices`; `simulate` fills it.
- `src/mtools/internal/sim_tools.py` - `job_choices(job)`: the job's Hydra group choices without `hydra/*`.
- `src/mtools/internal/testing.py` - `_SweepPlan` handles slot axes: validation, overrides, product, attribution.
- `src/mtools/testing.py` - `sweep_slots`, `sweep_params = {}`, passing both to the plan, docstrings.
- `tests/session_tools/test_slot_sweeps.py` - real multirun fills `choices`.
- `tests/session_tools/test_testing.py` - the testing-bases seam (`FakeRegistry`, monkeypatched `simulate`).
- `docs/hydra-registry.md` - `SweepResult` and the sweep bases mention slots.

## Task 1: `SweepResult.choices`

**Files:**
- Modify: `src/mtools/sim_tools.py`, `src/mtools/internal/sim_tools.py`
- Test: `tests/session_tools/test_slot_sweeps.py`

**Interfaces:**
- Produces: `SweepResult.choices: dict[str, str]` with a `default_factory=dict`; `mtools.internal.sim_tools.job_choices(job: JobReturn) -> dict[str, str]`.

- [ ] Write `test_a_multirun_fills_choices_with_the_slot_options` (OMC, no `cpp` mark) next to `test_multirun_over_two_slots_runs_every_combination`, with the same registry and run. Assert, for the four results of `build/slot/c=one,two` and `build/slot/m=one,two`, that the set of `(result.choices["build/slot/c"], result.choices["build/slot/m"])` is every combination of `one`/`two`, and that no key of any `choices` starts with `hydra/`. Also assert `result.choices["build/slot/c"]` matches the option whose class is `result.config.build.class_choices["c"]`.
- [ ] Run it: `uv run pytest tests/session_tools/test_slot_sweeps.py -n0 -k fills_choices`. Expected: FAIL (`SweepResult` has no `choices`).
- [ ] Add `choices` to `SweepResult` and fill it in `simulate` from `_internal.job_choices(job)`. `job_choices` reads `job.hydra_cfg.hydra.runtime.choices` (a `DictConfig`; `hydra_zen.launch` returns Hydra's `JobReturn`, which carries `hydra_cfg`), converts it with `OmegaConf.to_container`, drops keys starting with `hydra/` and values that are not `str`. Document the field and the helper. If `hydra_cfg` is missing or unset on a job, find out why before working around it (`systematic-debugging`).
- [ ] Add a second assertion to the same test file: `SweepResult(config=<DictConfig>, solutions={})` has `choices == {}` (`test_a_sweep_result_without_choices_constructs`).
- [ ] Run `uv run pytest tests/session_tools/test_slot_sweeps.py tests/session_tools/test_sim_tools.py -n0`, `uv run mypy src tests`. Expected: pass.
- [ ] Commit: `feat: carry each job's Hydra choices on sweep results`.

## Task 2: `sweep_slots` in the sweep bases

**Files:**
- Modify: `src/mtools/internal/testing.py` (`_SweepPlan`), `src/mtools/testing.py` (`ExperimentSweepT.run_single_sweep`, class variables)
- Test: `tests/session_tools/test_testing.py` (append at the end; reuse `FakeRegistry`, `_frame`, `_run_config` and the `FakeJob` pattern of the neighbouring sweep tests, giving the new `FakeJob` an optional `choices`)

**Interfaces:**
- Consumes: `SweepResult.choices` (Task 1).
- Produces: `ExperimentSweepT.sweep_slots: ClassVar[dict[str, list[str]]] = {}`; `ExperimentSweepT.sweep_params: ClassVar[dict[str, list[SweepValue]]] = {}`; `_SweepPlan.__init__(self, sweep_params, prefix, experiment, registry, run_config=None, *, sweep_slots: dict[str, list[str]] | None = None)`. `_SweepPlan.build_overrides()` returns `experiment=<name>`, then one `build/slot/<name>=a,b` per slot in `sweep_slots` order, then the parameter overrides. `_SweepPlan.combos` and every key hold the option names first, then the parameter values.

- [ ] Write the failing tests (names and assertions; each defines `T(testing.ExperimentSweep)` with `name = "turn_left"`, a monkeypatched `sim_tools.simulate` returning `FakeJob`s whose config holds `build.model_name` and, for parameters, `settings.parameters.phi`, whose `choices` is `{"build/slot/guidance": <option>}`, and whose table is `_frame(<tag>)`):
  - `test_slot_sweep_overrides_and_keys_follow_sweep_slots_then_params`: `sweep_slots = {"guidance": ["pn", "pp"]}`, `sweep_params = {"phi": [0.1, 0.2]}`. The captured overrides equal `["experiment=turn_left", "build/slot/guidance=pn,pp", "settings.parameters.phi=0.1,0.2"]`; `set(T.results) == {("pn", 0.1), ("pn", 0.2), ("pp", 0.1), ("pp", 0.2)}`; each table's tag is the one its job carried.
  - `test_slot_only_sweep_has_option_name_keys`: `sweep_slots` alone (no `sweep_params` on the class); overrides `["experiment=turn_left", "build/slot/guidance=pn,pp"]`; keys `{("pn",), ("pp",)}`.
  - `test_slot_keys_follow_sweep_slots_order_with_two_slots`: `sweep_slots = {"guidance": ["pn", "pp"], "law": ["a", "b"]}`; override order is `guidance` then `law`; keys are `(guidance, law)` tuples whatever order the jobs' `choices` dicts list them in.
  - `test_jobs_are_matched_by_choices_not_by_class`: two options, `sweep_slots = {"guidance": ["pn", "pp"]}`, both jobs with an identical `build.class_choices` in their config; return the `pp` job first; each table lands under its own option key.
  - `test_a_sweep_with_neither_slots_nor_params_raises`: `pytest.raises(ValueError, match="sweep_slots")` from `fetch_sweep`.
  - `test_a_slot_without_options_or_with_a_repeated_option_raises`: `sweep_slots = {"guidance": []}` and `{"guidance": ["pn", "pn"]}` each raise `ValueError` mentioning `'guidance'`.
  - `test_a_job_without_the_swept_slot_choice_raises`: a job whose `choices` is `{}` raises `ValueError` mentioning `build/slot/guidance`; so does a job whose choice is `"zz"` (not swept).
  - `test_a_sweep_without_slots_ignores_job_choices`: an existing-style sweep over `sweep_params` only with jobs that have no `choices` attribute works and keeps its parameter-only keys.
  - `test_reference_sweep_applies_the_slot_overrides_to_the_reference_run_config`: an `ExperimentSweepReference` subclass with `sweep_slots = {"guidance": ["pn", "pp"]}` and `sweep_params`; both captured `simulate` calls (candidate with the registry's run config, reference with `reference_run_config`) carry the `build/slot/guidance=pn,pp` override; `results` and `reference_results` have the same keys. Follow the existing reference-sweep test in this file for the fixtures.
- [ ] Run `uv run pytest tests/session_tools/test_testing.py -n0 -k "slot or choices"`. Expected: FAIL (no `sweep_slots`).
- [ ] Implement in `_SweepPlan`. Validation first: with neither slots nor params, raise `ValueError` that says to set `sweep_slots` or `sweep_params`; an empty option list or a repeated option raises `ValueError` naming the slot (the existing empty-params message is the model). Build the cartesian product over slot option lists followed by parameter values; the raw keys, duplicate checks and the normalized-to-raw map keep working on the tuples, slot options included as plain strings. Override strings as in Interfaces. `key_of` reads the slot options from `job.choices[f"build/slot/{name}"]` (only when the plan has slots; a missing group or an option that was not swept raises `ValueError` naming the group) and the parameter values from the job config as before, then looks the tuple up. Pass `cls.sweep_slots` from `run_single_sweep`; give both class variables the `{}` default and update the `Raises` sections.
- [ ] Run `uv run pytest tests/session_tools/test_testing.py tests/session_tools/test_testing_fixtures.py -n0`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass, including every existing sweep test unchanged.
- [ ] Commit: `feat: sweep slot options in the experiment test bases`.

## Task 3: Documentation, and the final run

**Files:**
- Modify: `src/mtools/testing.py` (module docstring and the `ExperimentSweepT` docstring), `docs/hydra-registry.md`

- [ ] In the `mtools.testing` module docstring and the `ExperimentSweepT` class docstring document `sweep_slots` (slot group name to option names, swept as `build/slot/<name>=a,b`), `sweep_params` as optional, the key order (option names in `sweep_slots` order, then parameter values), and that jobs are matched to options by `SweepResult.choices`. Keep the existing example style; add one short snippet with `sweep_slots = {"guidance": ["pn", "pp"]}`.
- [ ] In `docs/hydra-registry.md` change the `SweepResult(config, solutions)` sentence to include `choices` (the job's Hydra group choices, e.g. `build/slot/guidance` to the chosen option), and add one sentence beside the `mtools.testing` mention that the sweep bases sweep slot options with `sweep_slots`. Check every name against the tests of Tasks 1 and 2.
- [ ] Run the full suite `uv run pytest tests`, then `uv run mypy src tests` and `uv run isort --check-only src tests examples`. Expected: all pass. The `examples` workspace is unaffected (no change under `examples/`); run its tests only if `git diff --stat` shows a file there.
- [ ] Commit: `docs: document slot sweeps in the test bases`.

## Self-review

Spec coverage: slot overrides, slots-only and mixed keys, matching by `choices` with equal classes, the neither-swept `ValueError`, and the reference sweep (Task 2); `Registry` doubles and existing sweep tests unchanged (Task 2 run); a real multirun fills `choices` (Task 1); the module docstring (Task 3); full suite, mypy, isort (Task 3). Types agree: `choices` is `dict[str, str]` everywhere; `sweep_slots` is read as `cls.sweep_slots` in one place and passed as `sweep_slots=` to `_SweepPlan`. Proportion: tests and signatures only; the plan gives no function bodies.
