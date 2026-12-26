# FMU runs

mtools runs an experiment against an FMU through [FMPy](https://github.com/CATIA-Systems/FMPy), in the same test classes and with the same parameters and run settings as a native run. This page describes the two kinds of FMU, which run settings apply, what a result holds, how a run is isolated and what its diagnostics list, how exported FMUs are cached, how to compare results, and the known limits. For native runs, see [The OMC backend](omc-backend.md); to define run configs, see [The Hydra registry](hydra-registry.md).

Install FMPy with the optional `fmu` extra (the package isn't on PyPI yet, so install it from GitHub as described in the [README](../README.md#install-the-package)):

```bash
uv add "modelica-tools[fmu] @ git+https://github.com/phdorp/modelica-tools.git"
```

Without FMPy, mtools and native runs work as before. An FMU run raises `ImportError` before anything is built or exported.

An exported FMU also needs a `cmake` on `PATH`, because OMC's export calls the first one it finds. FMPy depends on the `cmake` package, so the `fmu` extra puts one in the venv's `bin/`, which is on `PATH` under `uv run` or in an activated venv. Without one, an exported-FMU run raises `ConfigError` (`build.fmu: no 'cmake' on PATH, which OMC's FMU export needs; ...`) before the export. Native and given-FMU runs don't need CMake.

## Given and exported FMUs

The kind of model is chosen only in the run config's `build`. Experiments, run settings and test classes don't change when a run config switches from a native build to an FMU.

| Kind | Config | What runs |
|---|---|---|
| Native | `create_run(...)` | The OMC simulation binary. |
| Exported FMU | `create_run(..., fmu=FmuExport())` | A Modelica model that mtools exports with OMC's `buildModelFMU`. |
| Given FMU | `create_fmu_run(fmu_path=...)` | An FMU file you supply, for example one exported from another tool. |

### Exported FMUs

`FmuExport` (in `mtools.session_config`) has one field, `fmu_type`: `"me"` for Model Exchange (the default) or `"cs"` for Co-Simulation. Sources, libraries, `omc_flags`, `class_choices` and the build cache apply as for a native build: with `class_choices`, the FMU is exported from the [composition](omc-backend.md#how-a-run-works). mtools exports FMI 2.0 only, because OMC 1.27.2 rejects 3.0.

```python
run_fmu = registry.create_run(
    model_name="my_simulation.MyModel",
    model_path=(Path(__file__).parent / "package.mo").resolve(),
    target="C",
    fmu=session_config.FmuExport(),
    include_experiment_group=True,
    name="fmu",
)
```

`settings.emit_protected=true` exports with `--fmiFilter=internal`, so protected variables become result columns. OMC then writes `$` in names as `_D_`, and lists protected parameters as calculated parameters, which aren't result columns. It is the only source of `--fmiFilter`: a `--fmiFilter` in `build.omc_flags` is a `ConfigError`. Other FMU flags, such as `--fmiFlags=s:cvode`, stay allowed.

Parameters follow [ADR 0001](adr/0001-automatic-build-variants.md). A sweep over a build-time parameter exports one cached variant FMU per value. A build-time parameter is one OMC fixed while translating: the FMU lists it as a `calculatedParameter`, or leaves it out while the export's `model_init.xml` lists it as a parameter a run can't change. When a run needs a variant, its other parameters' values are type-checked against the plain export's `modelDescription.xml` first, and every type problem of a name the plain export lists (a wrong type or enumeration value, an array for a scalar, an empty array) is reported in one `ConfigError` before the variant is exported. A name only the variant lists, such as an array element a build-time parameter adds, is type-checked against the variant. Whether a name exists and whether a run can set it are checked against the variant's `modelDescription.xml` instead, because a build-time value may add a name (an array element, a conditional component) or make a variable settable (a `fixed` attribute), so an unknown name or a variable fixed in the FMU is reported after the variant is exported. A protected parameter is a `ConfigError`, also with `emit_protected=true`. A `final` parameter raises `TranslationError`.

An export from `target="Cpp"` logs one WARNING naming its risks, listed under [Known limits](#known-limits). `fmu_type="cs"` on Cpp is a `ConfigError`.

### Given FMUs

`create_fmu_run` takes the path of the `.fmu` file and an optional `name_map`:

```python
run_ctrl = registry.create_fmu_run(
    fmu_path=Path("controller.fmu"),
    name_map={"ctrl.k": "Kp"},
    include_experiment_group=True,
    name="ctrl",
)
```

Its other arguments are `model_name`, `fmu_type`, `settings`, `selections`, `include_experiment_group` and `name`, as for `create_run`.

- `fmu_path` must exist and hold a readable `modelDescription.xml` and a Linux binary (`binaries/linux64` for FMI 2.0, `binaries/x86_64-linux` for FMI 3.0); otherwise `simulate` raises a `ConfigError` naming `build.fmu_path`.
- `fmu_type=None` runs Model Exchange when the FMU offers it, otherwise Co-Simulation. Requesting a type the FMU lacks is a `ConfigError`.
- The result is keyed by `model_name`, or by the FMU's `modelName` when `model_name` is unset. The test classes handle both, so a given FMU without `model_name` works as candidate or reference unchanged.
- A key under `build` that `FmuFile` has no field for, such as `+build.target=Cpp`, is a `ConfigError`, as is [any unknown key of a run config](hydra-registry.md#the-run-config).
- FMI 2.0 and 3.0 FMUs run. Given FMUs are not cached: each run extracts the file into its own run directory.
- A given FMU is already built, so `class_choices` must stay empty; any entry is a `ConfigError` naming `build.class_choices`.

### Name map

A third-party FMU names its variables its own way. `name_map` maps `{experiment name: FMU name}` for parameters and result columns alike, so tests, saved results, plots and comparisons see the experiment's names. For a parameter, the experiment sets `ctrl.k=2.0` and mtools sets `Kp=2.0` in the FMU. Parameters aren't result columns, so the map matters there only for setting. For a signal, `{"vehicle.px": "px"}` renames the FMU's result column `px` to `vehicle.px`, which `variable_filter` and the comparison then see.

- Keys and values are exact, fully flattened and expanded names (`"y0[1]": "Y0_1"`). There are no prefixes or patterns.
- The map is one-to-one and lives only on the given FMU's build config: candidate and reference carry their own, and sweeps and settings overrides never touch it.
- Each of these is a `ConfigError`: an FMU name that isn't in `modelDescription.xml`, two keys pointing at the same FMU name, `time` as a key or value, and a key that is also the name of another FMU variable that isn't itself renamed. A swap (`{"a": "b", "b": "a"}`) is legal.
- Set `name_map` in Python or YAML. A dotted key on the command line (`build.name_map.ctrl.k=Kp`) isn't supported.
- Diagnostics from the FMU keep the FMU's names.

## Run settings

Time range, interval, tolerance, solver, variable filter and timeout mean what they mean for native runs, with these differences. Every value is checked before the run, and a `ConfigError` names the config path.

- **Defaults.** Unset `start_time`, `stop_time`, `interval` and `tolerance` come from the FMU's `DefaultExperiment`. A missing field takes OMC's default: start 0, stop 1, interval (stop - start)/500, tolerance 1e-6. `interval` must be greater than 0. One exception: the FMU exported for a model named through inheritance (`B.M` where `package B extends A`), with or without `build.class_choices`, has only OMC's defaults in its `DefaultExperiment`, so mtools takes these four values from the model's `experiment` annotation instead.
- **Solver, Model Exchange.** `"cvode"` (the default) or `"euler"`, in lower case. Any other name is a `ConfigError`. For an exported FMU, `settings.solver` is the FMPy solver on both targets, and the model's `__OpenModelica_simulationFlags` isn't consulted. Euler steps once per output interval.
- **Solver, Co-Simulation.** The FMU's built-in solver runs. An explicit `solver` is ignored with a WARNING. `tolerance` is passed to the FMU, which OMC's Co-Simulation FMUs ignore.
- **Interval, Co-Simulation.** If the interval doesn't divide `stop_time - start_time` and the FMU can't vary its communication step (`canHandleVariableCommunicationStepSize`), it's a `ConfigError`.
- **`variable_filter`.** A Python regular expression (`re`) that must match the whole name, matched against the experiment's names (after the name map); `time` is always kept. An invalid regex is a `ConfigError`.
- **`emit_protected`.** For an exported FMU, applied at export and part of the cache key. For a given FMU, no effect, with a WARNING when `true`.
- **`abort_on_chattering`.** No effect, as on Cpp.
- **`timeout`.** See [Isolation and timeouts](#isolation-and-timeouts).

### Parameters

`settings.parameters` is flattened as for native runs (dotted names, 1-based indexes), translated through the name map and set in the FMU once, before initialization. Names and values are checked against `modelDescription.xml` for FMI 2.0 and 3.0 before the run; for an exported FMU, right after the export. Problems are reported together in one `ConfigError`, naming `settings.parameters.<key>`, with the FMU name for a mapped name (`settings.parameters.ctrl.k (FMU name 'Kp'): ...`).

- A name is settable if the FMU declares it with `causality="parameter"` and variability `fixed` or `tunable` (or `initial="exact"`). Constants and inputs aren't settable. A given FMU can't be rebuilt, so a calculated parameter is a `ConfigError`; an unknown name is one too.
- Real takes int or float. Integer takes integral values only (`2.7` is rejected, not truncated). Boolean takes `bool` and String takes `str`. Enumeration takes the item's integer or a qualified literal such as `"Mode.high"`.

### Results

A result is a DataFrame as described in [Results](omc-backend.md#results): `time` first, then the columns `variable_filter` keeps, in `modelDescription.xml` order. Parameter, calculated-parameter and constant columns are dropped. Real columns are `float64`, Integer and enumeration columns are `int64`, Boolean columns are `bool`; String and Binary variables are left out. A `UInt64` value above the `int64` range raises `SimulationError` naming the column. Model Exchange repeats rows at events, Co-Simulation has no event rows. `save_solutions`, `load_solution` and the plotting tool work unchanged.

## Isolation and timeouts

Every FMU run is a fresh child Python process, so a crashing FMU raises `SimulationError` ("crashed with SIG...") instead of killing your test process. This costs about 165 ms per run.

- Each run extracts its FMU into a run directory under `runs/` and deletes it when the run ends. `MTOOLS_KEEP_RUNS=1` keeps it, logs its path and adds `Run directory: <path>` to failure diagnostics.
- `settings.timeout` covers the whole child: interpreter start, `import fmpy`, extraction and the simulation. It does not cover the export of an exported FMU, which is a build. On expiry the process group is killed and `SimulationTimeout` is raised. Ctrl-C kills the child too.
- The child saves the rows recorded so far about once per second, so a timeout or crash gives `SimulationError.partial_result` up to the last save, or `None` before the first.
- mtools has no chattering guard. A chattering Model Exchange FMU, or a Co-Simulation FMU that keeps returning `Discard`, runs until `timeout` or forever without one. Set a `timeout` on FMU tests.

### Diagnostics

A `SimulationError` lists, in order of occurrence:

1. messages the FMU logged through the FMI logger with status warning or worse;
2. `LOG_*` entries an OMC-exported FMU printed;
3. the first failed FMI call, for example `fmi2GetDerivatives failed with status 3 (error)`;
4. the exception that ended the run.

The failed call can appear twice, once on its own line and once inside the final exception. For FMI 2.0 FMUs, mtools switches on the `logStatusWarning`, `logStatusDiscard`, `logStatusError`, `logStatusFatal` and `logStatusPending` debug-logging categories that the FMU declares, so OMC FMUs report their warnings. If the FMU refuses `setDebugLogging`, the run continues with logging off and the child prints one `FMI | note | setDebugLogging | ...` line naming the categories and the error; a failed run lists it in the diagnostics, a successful run does not warn about it. FMI 3.0 logging is left as FMPy sets it. A successful run logs one WARNING with the FMU's warning-level messages and the `LOG_ASSERT`, warning and error entries an OMC-exported FMU printed.

## Caching

An exported FMU is a build: `builds/<key>/` holds `model.fmu` and the build record. Hits, misses, `MTOOLS_NO_CACHE=1` and ADR 0001 variants behave as in the [build cache](omc-backend.md#build-cache).

The key of an exported FMU is the native key plus the FMI version (`2.0`), `fmu_type`, `emit_protected`, the `cmake --version` output of the `cmake` on `PATH` and a version of the export's build-script template. OMC calls the first `cmake` on `PATH` (the run config check fails early when there is none), so a CMake with another version rebuilds; only the version output is keyed, not the path, so the same CMake version installed elsewhere reuses the build. `me` and `cs` exports of one model are separate entries. None of these fields is part of a native build's key. The Co-Simulation solver and tolerance need no field of their own: they come from the model's `experiment` annotation or from `--fmiFlags` in `omc_flags`, both already in the key.

## Comparing results

`assert_matches_reference()` compares two runs under one set of rules, and `rtol` and `interpolate` apply to native reference tests too. A reference test pairs two FMU runs or two native runs; comparing a native OMC run against an FMU is not supported and not guarded, so no error stops it. Both sides must have exactly the same columns; narrow them with each side's `variable_filter`. Five class variables, set on the test class, control the comparison (documented on `ExperimentBase` in `mtools.testing`):

| Variable | Default | Meaning |
|---|---|---|
| `eps` | machine epsilon | Absolute tolerance on every compared column. |
| `rtol` | `0.0` | Relative tolerance on every compared column. |
| `interpolate` | `False` | Align the two time grids before comparing. |
| `time_slack` | `None` | With `interpolate`, seconds a reference time may lie outside the candidate's span; `None` forgives rounding only. |
| `event_slack` | `None` | With `interpolate`, seconds an event of the two runs may be apart and count as one; `None` forgives rounding only. |

By default the tables need the same number of rows, and every column including `time` is compared row by row. With `interpolate = True`, where a time repeats in the reference only the last row (the value after an event) is compared. The candidate keeps all its rows, so a jump stays a step. It is interpolated onto the reference's time points, linearly for Real and by the last value at or before the time point for Boolean and Integer, and every signal is compared at every reference row. A reference time a rounding error before a candidate time counts as that time.

Solvers locate a state event only within their tolerance, so two runs can place the same jump at slightly different times, and no value tolerance absorbs the jump. An event is a time that repeats: a candidate event within `event_slack` of a reference event counts as at the reference's time. Co-Simulation results have no repeated rows, so `event_slack` does not apply to them.

A reference time point outside the candidate's span fails; nothing is extrapolated. A time point that lies outside by no more than `time_slack` counts as the span's end. `signal_values` and `vector_values` take the same `time_slack`.

```python
class TestTurnLeftFmuReference(ExperimentReference):
    name = "turn_left"
    rtol = 1e-6
    interpolate = True

    def test_matches_reference(self):
        self.assert_matches_reference()
```

Model Exchange and Co-Simulation results compare under the same rules, but a Co-Simulation result shows an event only at the next communication point and may use another embedded solver. OMC's Co-Simulation FMUs embed fixed-step Euler by default: for `FmuTests.Decay` at interval 0.01 the error was about 2% relative. A Model Exchange vs. Co-Simulation test therefore needs `interpolate`, a tolerance and/or a fine interval.

The kinematic vehicle example compares two exported FMUs; see [`examples/README.md`](../examples/README.md).

## Known limits

- **Co-Simulation CVODE "tout too close"** ([FMPy #882](https://github.com/CATIA-Systems/FMPy/issues/882)). A `sample()` event within one float step of the communication grid can fail inside the FMU's own CVODE. When a failed Co-Simulation run's diagnostics show it, mtools adds a hint line naming the fixes: `fmu_type="me"`, an export without `--fmiFlags=s:cvode` (Euler), or another interval. It applies to given FMUs too.
- **Two workarounds for FMPy and OMC defects.** On Model Exchange runs with `solver="cvode"`, mtools skips the steps CVODE would refuse (FMPy #882, again). On every Model Exchange run, FMI 2.0 or 3.0, it zeroes the event-indicator buffer before each call: OMC 1.27.2's Cpp export declares more event indicators than it writes, so unwritten values made results nondeterministic, and a given FMU that leaves one unwritten gets the same protection. FMUs that set every indicator are unaffected. Both are dropped once fixed upstream.
- **Cpp FMUs.** Model Exchange only. Time events (`when sample(...)`) don't fire under FMPy. Resources and shared libraries aren't copied.
- **Linux FMUs only**, see [Given FMUs](#given-fmus).
- **No FMU inputs.**
- **No native-vs-FMU reference tests**, see [Comparing results](#comparing-results).
