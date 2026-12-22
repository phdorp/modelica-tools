# Class Choice Names Implementation Plan

**Goal:** Every error header and build log line of a composed build names its class choices, in full and in path order ([#135](https://github.com/phdorp/modelica-tools/issues/135)).

**Architecture:** One function in `src/mtools/internal/omc/config.py` formats `'M' with class choices a=Lib.X, b.c=Lib.Y` for a model and its choices (`'M'` alone without choices). `BuildConfig` and `Build` expose it, and every header and log line in `internal/omc/` that today writes `'<model name>'` uses it. Exceptions keep `model_name` as the user's model; OMC's text and the cache key do not change.

**Tech Stack:** Python 3.11, pytest, mypy, OpenModelica.

**Spec:** [#130](https://github.com/phdorp/modelica-tools/issues/130), ADR 0005 (`docs/adr/0005-class-choices-checked-in-the-inspection.md`), [#129](https://github.com/phdorp/modelica-tools/issues/129). Ticket: #135. Out of scope (other tickets): `SlotOption` with parameters (#136), `sweep_slots` and `SweepResult.choices` (#137), the `kinematic_vehicle` example (#138). Class choice validation (#134) is done.

## Global Constraints

- The format is `'M' with class choices a=Lib.X, b.c=Lib.Y`: all choices, in path order (sorted by path), never shortened. Without choices it is `'M'`, and every header and line reads exactly as today.
- Headers covered: `TranslationError`, `CompileError`, `SimulationError`/`SimulationTimeout` and the `Invalid run settings for …` `ConfigError` (unknown, protected or bad build-time parameter; also the Cpp solver check).
- Log lines covered: INFO `Built …`, `Reused cached build of …`, `Built … without cache in …`, `Building a variant of …`; WARNING translation and simulation warnings; DEBUG `Building … in …`, OMC notifications, compiler warnings, `Inspecting class choices of …` plus OMC's exit code and output.
- Exceptions keep `model_name` as the user's model (`Composition.Top`), `Build.model_name` and result keys too. OMC's diagnostic text stays unchanged.
- At INFO a cache miss is still a single `Built …` line; the inspection logs at DEBUG only.
- The format is not part of the cache key; the cache key and generated scripts do not change.
- Checks: `uv run pytest tests -m "not cpp"` while iterating, the full `uv run pytest tests` before the end, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Conventional commits.

## Review Focus

1. A build without class choices keeps every header and line byte for byte (existing tests of `test_errors.py`, `test_build_diagnostics.py`, `test_backend.py` stay green unchanged). Tasks 1, 2.
2. A variant of a composition (built through `Build.simulate`) names the choices in its own `Built …` line and in `Building a variant of …`, and a cached variant in `Reused cached build of …`. Task 2.
3. Choices given in any order read in path order. Task 1.
4. The choices of an inspection that fails to load (`TranslationError` before any composition exists) are named in its header. Task 1.
5. The pre-build `Invalid config for 'M':` header of the choice problems keeps today's text (its lines already name each choice). Task 1.
6. A choice's class name or path is printed as given, with no quoting added, even when it holds characters like `.`. Task 1.

## File Structure

- `src/mtools/internal/omc/config.py`: the formatting function.
- `src/mtools/internal/omc/build.py`: headers and lines of the build and the inspection; `Build` gets a `described` property.
- `src/mtools/internal/omc/run.py`, `run_cpp.py`, `parameters.py`, `variants.py`: run-side headers and lines.
- `tests/omc_backend/test_composition_names.py` (new): backend seam, real OMC on `Composition.mo` (add fixture models there only if needed).
- `docs/omc-backend.md`: "Errors and logging".

## Task 1: Error headers name the class choices

**Files:** Modify `src/mtools/internal/omc/config.py`, `build.py`, `run.py`, `run_cpp.py`, `parameters.py`, `variants.py`; create `tests/omc_backend/test_composition_names.py`; `tests/omc_backend/models/Composition.mo` only if a fixture is missing.

**Produces:**
- `config.describe_model(model_name: str, class_choices: Mapping[str, str]) -> str`: `"'M'"` for no choices, else `"'M' with class choices a=Lib.X, b.c=Lib.Y"` (choices sorted by path).
- `BuildConfig.described` (property, `str`) and `Build.described` (property, `str`, from its config): `describe_model(model_name, class_choices)`.
- `resolve_parameters` and `split_parameters` take an optional keyword `described: str | None = None` (default `f"'{model_name}'"`) that their `Invalid run settings for …` header uses; the per-line text `settings.parameters.<key>: '<model_name>' has no parameter 'x'` keeps the plain model name. `run_cpp._check_solver` takes the same and `validate_settings`/`validate_build` pass the config's/build's `described`.

The existing headers are `Modelica translation failed for '{name}' ({source}):`, `Modelica build failed for '{name}' ({source}):`, `Simulation of '{name}' failed:` / `crashed with …:` / `timed out after …:`, `Invalid run settings for '{name}':`. Each becomes the same text with `{described}` (which carries its own quotes) in place of `'{name}'`. `INVALID_CONFIG_HEADER` (`Invalid config for 'M':`, the choice problems themselves) is unchanged.

- [ ] Write `tests/omc_backend/test_composition_names.py` with tests that build with real OMC (use the module-scoped work-dir fixtures of `test_composition.py`: copy its `shared_work_dir`/`work_dir` fixtures and `MODEL`, and its imports; do not import from another test module):
  - `test_describe_model_lists_all_choices_in_path_order`: unit test of `config.describe_model("Composition.Top", {"h.c": "Composition.Two", "h.M": "Composition.One"})` equals `"'Composition.Top' with class choices h.M=Composition.One, h.c=Composition.Two"`; with `{}` it equals `"'Composition.Top'"`.
  - `test_a_translation_failure_of_a_composed_build_names_the_choices`: a chosen class that instantiates but fails translation (add one fixture model to `Composition.mo`, e.g. `model Singular extends Base; equation y = time; y = 2 * time; end Singular;` and check what OMC does; if OMC fails in the inspection instead, that is a `TranslationError` too and is the right case) with `{"h.c": "Composition.Singular"}` raises `TranslationError`; `str(error.args[0])`/header starts `Modelica translation failed for 'Composition.Top' with class choices h.c=Composition.Singular (` and `error.model_name == "Composition.Top"`.
  - `test_a_compile_failure_of_a_composed_build_names_the_choices`: the header of a `CompileError`. Find an existing way to force one in `tests/omc_backend` (`grep -rn CompileError tests/omc_backend`); if it needs a model that cannot be a chosen class, build it as a choice for a slot of a new fixture model; if no composed `CompileError` can be provoked, test `build._build_error` directly with a composed `BuildConfig` and `Stage.COMPILE` as the return code, and say so in the report.
  - `test_a_failed_run_of_a_composed_build_names_the_choices`: a chosen class that fails when run (add e.g. `model Failing extends Base; equation y = time; assert(time < 0.5, "too late"); end Failing;`) with `{"h.c": "Composition.Failing"}`; `Build.simulate(RunSettings())` raises `SimulationError` whose header starts `Simulation of 'Composition.Top' with class choices h.c=Composition.Failing failed:`; `model_name == "Composition.Top"`. Also a `SimulationTimeout` header (`... timed out after`) if a short `timeout` setting can provoke one cheaply (an `h.c` class with a long loop is not needed; skip with a stated reason if it is not cheap).
  - `test_an_unknown_parameter_of_a_composed_build_names_the_choices`: `RunSettings(parameters={"nope": 1})` on `_composed({"h.c": "Composition.Two"})` raises `ConfigError` with header `Invalid run settings for 'Composition.Top' with class choices h.c=Composition.Two:` and the line `settings.parameters.nope: 'Composition.Top' has no parameter 'nope'`. Same header for a protected parameter and for a bad build-time value (`variants.split_parameters`; find a protected or bad-value case in `tests/omc_backend/test_variants.py`'s fixtures and use a composed equivalent, or call `split_parameters(..., described=...)` directly if no composed model has one).
  - `test_the_headers_of_a_build_without_choices_are_unchanged`: a failing plain build and run give today's headers (`Modelica translation failed for 'X' (` …, `Simulation of 'X' failed:`, `Invalid run settings for 'X':`); the existing tests of `test_errors.py` and `test_build_diagnostics.py` pin this too and must stay green unchanged.
  - `test_the_choices_of_an_inspection_that_cannot_load_are_named`: a composed config whose model does not exist (`test_a_missing_model_with_class_choices_is_the_builds_translation_error` shows the setup) has the choices in the `TranslationError` header.
  - `test_the_choice_problem_header_is_unchanged`: a bad choice still raises `ConfigError` with header `Invalid config for 'Composition.Top':`.
- [ ] Run `uv run pytest tests/omc_backend/test_composition_names.py -n0 -m "not cpp"`. Expected: each test other than the unchanged-header ones fails (header lacks `with class choices`; `describe_model` missing).
- [ ] Implement `describe_model`, `BuildConfig.described`, `Build.described`; use them in `_build_error`, `_fail_without_instance`, `_extract_init_xml` (build.py), `_simulation_error` (run.py), `resolve_parameters`/`split_parameters` callers (`run.simulate`, `Build.simulate`), and `run_cpp._check_solver`. Keep `model_name=` of every exception the user's model.
- [ ] Run `uv run pytest tests/omc_backend -n0 -m "not cpp"`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass.
- [ ] Commit: `feat: name the class choices in the error headers of a composed build`.

## Task 2: Log lines name the class choices

**Files:** Modify `src/mtools/internal/omc/build.py`, `run.py`, `run_cpp.py`; add tests to `tests/omc_backend/test_composition_names.py`.

**Consumes:** Task 1's `BuildConfig.described`, `Build.described`.
**Produces:** `build.log_variant(config_or_described, names)` keeps its message `Building a variant of <described> because …`; every other line below reads with `<described>` where it wrote `'<model name>'`. The inspection line is `Inspecting class choices of <described> and the classes <names> in <dir>` for a config with choices (plain builds keep `Inspecting '%s' and the classes …`; both start with `Inspecting `). `_run_script` logs `omc exited with %d while inspecting <described>.` plus stdout/stderr for an inspection of a config with choices, and today's `omc exited with %d.` otherwise.

- [ ] Add tests with `caplog` (`caplog.set_level(logging.DEBUG, logger="mtools")`); a module-scoped fixture or distinct choices per test so every test sees a cache miss where it needs one (use `MTOOLS_NO_CACHE=1` via `monkeypatch` for miss tests, as `omc_runs` does):
  - `test_a_cache_miss_logs_one_built_line_naming_the_choices`: at INFO, exactly one message starting `Built ` and it equals `Built 'Composition.Top' with class choices h.c=Composition.Two (cache key <12 hex>)`-shaped (regex on the format); no `Inspecting` message at INFO.
  - `test_a_cache_hit_logs_the_choices`: second build of the same choices logs `Reused cached build of 'Composition.Top' with class choices h.c=Composition.Two (cache key …)`.
  - `test_a_build_without_the_cache_logs_the_choices`: `Built 'Composition.Top' with class choices … without cache in <dir>`.
  - `test_a_variant_of_a_composition_names_the_choices`: build `{"h.c": "Composition.Three"}` and `simulate(RunSettings(parameters={"h.c.n": 3}))` (see `test_a_build_time_parameter_of_a_chosen_class_builds_a_variant_of_the_composition`): the INFO lines `Building a variant of 'Composition.Top' with class choices h.c=Composition.Three because 'h.c.n' is fixed at build time` and a `Built 'Composition.Top' with class choices h.c=Composition.Three (cache key …)` for the variant.
  - `test_the_debug_lines_of_a_composed_build_name_the_choices`: at DEBUG, `Building 'Composition.Top' with class choices … in <dir>`, `Inspecting class choices of 'Composition.Top' with class choices …`, and `omc exited with 0 while inspecting 'Composition.Top' with class choices …`.
  - `test_warnings_of_a_composed_build_name_the_choices`: a chosen class whose translation warns (reuse the warning model of `test_build_diagnostics.py::test_model_with_warnings_builds_and_logs_them_at_warning`, as a fixture model in `Composition.mo`) gives a WARNING `Modelica translation of 'Composition.Top' with class choices … reported warnings:`; a chosen class whose run warns (look in `test_run_failures.py`/`test_backend.py` for a simulation warning model) gives `Simulation of 'Composition.Top' with class choices …`. If a notification or compiler-warning (DEBUG) is provoked cheaply, assert it too; otherwise state in the report that those two lines are covered by the shared `described` path.
  - `test_the_lines_of_a_build_without_choices_are_unchanged`: `Built 'Composition.Top' (cache key`, `Reused cached build of 'Composition.Top' (cache key`, `Building 'Composition.Top' in `, `omc exited with 0.`.
- [ ] Run `uv run pytest tests/omc_backend/test_composition_names.py -n0 -m "not cpp"`. Expected: the composed-line tests fail on the missing `with class choices`; the unchanged-line test passes.
- [ ] Implement in `build.py`: the INFO lines of `build()` and `Build.simulate` (`log_variant`), `_log_build_diagnostics` (takes `described` instead of `model_name`), the `Building … in` line, the DEBUG lines of `_inspection`, `_wrapper_of_inherited`, `_resolve_composed`, `_make_or_wrap` that name the config's model, the Cpp FMU warning, and `_run_script`; in `run.py` the `Simulation of … reported warnings` line; in `run_cpp.warn_if_grid_is_ignored` its warning. Lines that name a class that is not the model (`Can't inspect '%s'` with a class name from `_unreplaceable`) stay.
- [ ] Run the full suite `uv run pytest tests`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass.
- [ ] Commit: `feat: name the class choices in the build log lines`.

## Task 3: Docs

**Files:** Modify `docs/omc-backend.md`.

- [ ] In "Errors and logging", after the exception tree, document the header form with an example (`Modelica translation failed for 'Lib.M' with class choices a=Lib.X, b.c=Lib.Y (/path/to/Lib.mo):`), the rule (every choice, path order, never shortened; `'M'` alone without choices; `.model_name` stays the user's model; OMC's text may name `M_mtools_composition`), the headers it covers, the one that stays (`Invalid config for 'M':`), and the log lines it covers by level. Adjust "How a run works" step 2/3 only if a sentence there contradicts this.
- [ ] Check every quoted message against the tests of Tasks 1 and 2.
- [ ] Commit: `docs: document the class choices in error headers and log lines`.

## Self-review

Spec coverage: helper and `'M'` alone → Task 1; the four header kinds → Task 1; INFO/WARNING/DEBUG lines including the inspection → Task 2; single `Built` line at INFO and no inspection at INFO → Task 2; docs → Task 3; unchanged builds without choices → both tasks. Names agree: `describe_model`, `described`. Gaps ruled in advance: the per-line `has no parameter` text and `Invalid config for 'M':` keep the plain model name; the Cpp solver `Invalid run settings` header and the Cpp FMU / grid warnings use the helper.
