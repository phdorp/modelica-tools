# Testing Helpers Implementation Plan

**Goal:** `mtools.testing` offers the helpers that test definitions share, so a test module holds only its scenarios and acceptance conditions.

**Architecture:** Four public functions at the end of `src/mtools/testing.py`: `signal_values` and `vector_values` read a signal of a result table, optionally resampled onto another time grid (floating-point signals only, value after an event, no extrapolation); `replace_parameters` returns a copy of a dataclass parameter tree with fields replaced by dotted parameter path; `experiment_parameters` returns the parameters an experiment's composed run config sets, cached per registry, name, run config, slot options and swept values (composed as sweep overrides); each call returns a deep copy of the cached instance. The reference comparison with `interpolate` shares its end-of-span rule (`clamp_to_span` in `src/mtools/internal/testing.py`), which forgives rounding unless `time_slack` says otherwise.

**Tech Stack:** Python 3.11, numpy, pandas, omegaconf, pytest.

**Spec:** the Agent Brief on [phdorp/flight-physics#16](https://github.com/phdorp/flight-physics/issues/16) (general-purpose helpers go to `mtools.testing`, with unit tests here). The project-side plan is `docs/plans/2026-12-07-shared-test-helpers.md` in flight-physics.

**Left out:** the brief also lists a numerical derivative. flight-physics no longer has a caller for it, so it is not part of these helpers.

## Global Constraints

- PR #115 (`Repeated`, `assert_solutions_identical`) is merged into this branch; both change `src/mtools/testing.py` and `src/mtools/internal/testing.py`.
- No simulation in the unit tests.
- Checks: `uv run pytest tests` (and `examples`), `uv run mypy src tests`, `uv run isort --check-only src tests examples`.

## Review Focus

- A sweep case with several axes gets every axis: `test_replace_parameters_applies_every_path`.
- Sibling fields of a replaced nested field keep their values: `test_replace_parameters_keeps_unnamed_fields`.
- The input tree is never modified: `test_replace_parameters_leaves_input_unchanged`.
- Runs on different time grids are compared after resampling: `test_signal_values_resamples_onto_time`, `test_vector_values_resamples_onto_time`.
- The cache keys on every argument, keeping value types and the order of `values`: `test_experiment_parameters_composes_with_run_config`, `test_experiment_parameters_composes_once_per_name`, `test_experiment_parameters_composes_once_per_slot_choice`, `test_experiment_parameters_composes_equal_values_of_distinct_types_apart`, `test_experiment_parameters_applies_overlapping_values_in_the_given_order`.
- A sweep case composes to the parameters of its job, from raw values or its result key: `test_experiment_parameters_matches_the_sweep_job`.

## Task 1: Helpers and their unit tests

**Files:** Modify `src/mtools/testing.py`, `src/mtools/internal/testing.py`, `tests/conftest.py`, `README.md`, `docs/`, `examples/tests/test_kinematic_vehicle.py`; `tests/session_tools/test_testing.py`; Create `tests/session_tools/test_testing_helpers.py`.

**Produces:**
- `signal_values(results: pd.DataFrame, name: str, *, time: ArrayLike | None = None, time_slack: float | None = None) -> np.ndarray`
- `vector_values(results: pd.DataFrame, name: str, size: int, *, time: ArrayLike | None = None, time_slack: float | None = None) -> np.ndarray`, shape `(n, size)` from `name[1]..name[size]`
- `replace_parameters(params: T, values: Mapping[str, Any]) -> T`
- `experiment_parameters(registry: Registry, name: str, *, run_config: RunConfig | str | None = None, slots: Mapping[str, str] | None = None, values: Mapping[str, SweepValue] | None = None, prefix: str = "settings.parameters") -> Any`

- [ ] **Step 1:** One slice per function: write its tests, run `uv run pytest tests/session_tools/test_testing_helpers.py -n0 -q` and see them fail with `AttributeError`, implement, see them pass.
- [ ] **Step 2:** Run the checks in Global Constraints. Expected: all pass.
- [ ] **Step 3:** Commit `feat(testing): add signal, parameter-path and experiment-parameter helpers`.
