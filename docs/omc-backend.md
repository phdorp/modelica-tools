# The OMC backend

mtools builds and runs Modelica models with OpenModelica's compiler, `omc`, through an in-repo backend. It replaces Pydelica. This page describes what happens when you call `sim_tools.simulate`, what a result contains, how results are saved, and what configures the backend. To define run configs, see [The Hydra registry](hydra-registry.md).

The backend itself is internal (`mtools.internal.omc`). These are the public parts:

| Module | Content |
|---|---|
| `mtools.sim_tools` | `simulate`, `save_solutions`, `load_solution`, `SweepResult` |
| `mtools.session_config` | `SimulationRun`, `Build`, `Library`, `RunSettings` |
| `mtools.hydra_registry` | `HydraZenRegistry`, `ExperimentSpec` |
| `mtools.errors` | The exceptions under [Errors and logging](#errors-and-logging) |
| `mtools.testing` | pytest base classes for experiment and reference tests, and bit-for-bit comparison of solutions (`assert_solutions_identical`) and repeat runs (`Repeated`) |

## How a run works

`simulate(config)` takes one composed run config and goes through these steps:

1. **Validate.** It checks every value that can be checked without building: types, that the files and directories exist, `build.target`, `output_format`, `build.omc_flags`, `build.class_choices` and a solver requested on Cpp. All problems are reported together in one `ConfigError`, naming each config path, before anything is built. A class choice can't name an array element: a path with an index segment (`wheels[2]`) is rejected as `a class cannot be chosen per array element`.
2. **Compose.** With `build.class_choices`, a cache miss first runs one inspection `omc` process (`getModelInstance`), which resolves each slot's kind. Further inspection processes are needed for:
   - a path through a class OMC only names (a default or redeclared class slot);
   - a path rejected although a class slot is chosen, which is then looked up in the composition itself;
   - a path whose last element is missing: once the other lookups have failed, one asks whether the class has a class that isn't replaceable (OMC's tree leaves those out), to say so.

   Each choice is checked for a path that resolves, an element that is replaceable and not `final` (also by a redeclaration, `redeclare final M = C`), and a class that exists. Every bad choice is reported in one `ConfigError` under `Invalid config for 'M':`, one line per choice in path order:
   - `build.class_choices.h.m: 'm' is not replaceable`
   - `build.class_choices.h.fixedC: 'fixedC' is final`
   - `build.class_choices.h.nope: 'Composition.Holder' has no element 'nope'`
   - `build.class_choices.h.c: class 'Composition.Nope' not found`

   A choice below another choice whose class lacks the element is stale. Its line names the chosen class and the fix, in one of two variants:
   - with a registered slot of that path in the active Hydra store (the run layer reads the group mapping; the backend stays Hydra-free): `build.class_choices.c.filter: 'c' is 'Composition.Two', which has no replaceable element 'filter'; remove it with ~build/slot/filter`
   - otherwise, and when two slot groups set the path: `...; remove 'c.filter' from build.class_choices`

   A missing element under a path that is not itself a chosen slot keeps the plain `has no element` line.

   The build then translates the generated wrapper `<model>_mtools_composition`, which redeclares every chosen class; with `build.fmu`, the FMU is exported from that wrapper. Build variants extend the composition. The extra `omc` process on a cache miss takes about 3 s with the Modelica Standard Library loaded. See [ADR 0004](adr/0004-compositions-in-the-build-pipeline.md).
3. **Build, or reuse a cached build.** One `omc` process runs a generated `.mos` script. The script loads the libraries, the `extra_sources` and the model's package, then translates the model and compiles it for `build.target`. A failure raises `TranslationError` or `CompileError`. The finished build is published in the [build cache](#build-cache). A model named through inheritance (`B.M` where `package B extends A`) fails to translate under that name in OpenModelica 1.27.2 (`Internal error createModelInfo failed`). When a plain build fails with that error, one inspection process tells whether the name is inherited; if it is, the model is built a second time as the composition wrapper with no redeclarations, which takes the model's compiler options, solver and experiment over as for any composed build. A model that builds under its own name costs no extra process.
4. **Build variants.** If `settings.parameters` sets a parameter that OMC fixed while translating (an array size, a Boolean that selects an if-equation, an `Evaluate=true` parameter), mtools builds and caches a variant with that value fixed. Every other parameter changes per run. A variant keeps the model's solver and compiler-options annotations. A variant of a model named through inheritance is a wrapper of that wrapper, so it keeps them too. See [ADR 0001](adr/0001-automatic-build-variants.md).
5. **Run.** The simulation binary runs in its own run directory. Every setting is passed as an explicit flag, so nothing compiled into the binary applies by accident; unset time range, interval, tolerance and solver come from the model's `experiment` annotation. Parameters go to the C runtime in an `-overrideFile`, and to the Cpp runtime in a per-run copy of the build's `_init.xml`. A failure or timeout raises `SimulationError` or `SimulationTimeout`.
6. **Read the result.** The backend reads OMC's `.mat` result file and casts the column types from the build's `_init.xml`. It returns `{build.model_name: DataFrame}`.

A sweep (`simulate(run_config, overrides=[...], multirun=True)`) repeats these steps for each point, so all points share one build per distinct set of build-time values.

## Results

A result is a pandas DataFrame:

- `time` comes first, then one column per time-varying variable, named as OMC names them (`x`, `der(x)`, `body.v`, `y[1]`, `m[1,2]`). There are no parameter columns.
- `settings.variable_filter` (an OMC regular expression that must match the whole name) selects the columns; `time` is always kept. `settings.emit_protected=true` adds protected variables.
- Real columns are `float64`, Integer and enumeration columns are `int64`, and Boolean columns are `bool`.
- Rows are the output points, including the repeated time points OMC writes at the start, at events and at the stop time.

## Saving results

`save_solutions(solutions, output_path, output_format="mat")` writes each result to `<output_path>/<model name>.<output_format>`. A run config carries the format as `output_format`, so an entry point passes `config.output_format`, and the user picks the format on the command line:

```bash
uv run python -m my_simulation                    # <model name>.mat
uv run python -m my_simulation output_format=csv  # <model name>.csv
```

| Format | Content |
|---|---|
| `mat` (default) | OMC's MATLAB v4 result layout (`binTrans`), written from the returned DataFrame, so it has exactly the returned columns and rows at full double precision. The column types are stored alongside it. OpenModelica's `readSimulationResult` can open it. |
| `csv` | One header row, then one row per output point. Booleans are written as `True`/`False`. |

`load_solution(path)` reads either file back. A `.mat` file reads back unchanged, with `bool` and `int64` columns. A `.csv` file goes through pandas' type inference. `save_solutions` refuses to write a result with no rows as `.mat`. [ADR 0002](adr/0002-saved-result-format.md) records why `.mat` is the default.

The plotting tool (`uv run python -m mtools <directory>`) lists the `.csv` files under the directory and the `.mat` files in OMC's result layout, which includes OMC's own `_res.mat` files and skips other `.mat` files, such as MATLAB v5 files. It shows Boolean columns as 0/1 lines.

## Targets

`build.target` selects the OpenModelica simulation runtime. `C` is the default. `Cpp` is a deliberate alternative for installations without the C runtime libraries; mtools never picks it automatically. Config, result columns and rows, column types, errors, partial results and caching are the same on both targets: mtools drops the parameter aliases Cpp writes as columns and writes the repeated rows at the start, at events and at the stop time as C does. These differences remain on Cpp:

- Only the solvers `dassl`, `cvode` and `ida` run; any other solver, also from the model's annotation, raises `ConfigError`.
- `dassl` ignores `settings.interval` and logs a WARNING instead of resampling.
- When `settings.interval` does not divide the simulated time span, Cpp writes the grid at multiples of the interval plus the stop time, while C spreads a rounded number of intervals evenly (0 to 1 s with interval 0.3: Cpp writes 0, 0.3, 0.6, 0.9, 1; C writes 0, 0.333, 0.667, 1).
- An event at the start time that changes no discrete variable in the result gives one row at the start time instead of C's three.
- `abort_on_chattering` has no effect.
- Events are reported about 1e-6 late.
- With `dassl` or `cvode`, a division by zero in an initial or `when` equation, a `log` of zero or below, and a consistent singular linear system end with exit code 0 and no message, where C fails them. The first three leave wrong values (`x(0) = 1` for `x = 1/p`, `-nan` for the `log`); the singular system gets an arbitrary solution.
- A division by zero or a linear system that is singular for only an instant (`1/(1 - time)` at t = 1) does not fail on C, which warns and drops that row. On Cpp the outcome depends on the solver: `dassl` does not fail, and `cvode` can fail or write huge values.
- A division by zero in a parameter, a constant, an `if` branch or an Integer `/` fails on both targets; `div(k, 0)` ends Cpp with SIGFPE.
- A failed initialization gives a one-row partial result instead of `None`.

`--simCodeTarget` is rejected in `build.omc_flags`; use `build.target`.

## Environment variables

| Variable | Effect |
|---|---|
| `MTOOLS_WORK_DIR` | Work directory holding `builds/` (the cache) and `runs/`. Defaults to `<system temp dir>/mtools-<user>/`; a relative path resolves against the directory the process starts in. |
| `MTOOLS_NO_CACHE=1` | Build into a throwaway directory and skip the cache. A sweep passes it on to its jobs, also to worker processes that are already running. |
| `MTOOLS_KEEP_RUNS=1` | Keep run directories and uncached builds, log their paths at INFO, and add `Run directory: <path>` to failure diagnostics. |
| `MTOOLS_PLOT_DIR` | Directory for the failure plots of the time-series checks in [`mtools.testing`](../README.md#assert-a-sampled-signal). Defaults to `mtools-plots/` in the working directory at the first import of mtools; outside a running test no plot is saved without it. Each test file gets a subdirectory named after it. A relative path resolves against the directory the process starts in. |
| `MTOOLS_NO_PLOTS=1` | Save no failure plots, even with `MTOOLS_PLOT_DIR` set. |

Run directories and uncached builds are otherwise deleted when `simulate` ends. Hydra's output directory is never touched except by `save_solutions`.

## Build cache

The cache key is a content hash of the source packages (including `Resources/`), library specs, target, `omc_flags`, `build.class_choices`, build-time parameter values, and the OMC and C compiler versions. Editing a file in the package, in an `extra_sources` package or in a `directory` library rebuilds. The key does not depend on where the sources are, so two checkouts of the same project that share a work directory share their builds.

A library's files are part of the key itself only when `build.libraries` gives its `directory`. Editing any other library rebuilds too, including one OMC finds on the `MODELICAPATH` or loads by itself for the model or for a chosen class: a cached build records a content hash of each, and a hit checks it. The check reads the files the build was made from, so pointing the `MODELICAPATH` at another copy does not rebuild by itself. Installed libraries, those in OMC's own library directory (`<omc prefix>/lib/omlibrary`) or the package manager's (`~/.openmodelica/libraries`), are identified by name and path instead, which keeps lookups cheap, so editing one does not rebuild. List a library you edit there with its `directory`. For an installed library, set `version`: asking for another version then rebuilds.

There is no automatic eviction; delete `<work dir>/builds/` to clear it. C headers included by absolute path from outside any package are not part of the key, so changing one does not trigger a rebuild; use `MTOOLS_NO_CACHE=1` for those models.

Exported FMUs are cached under the same rules; their key adds the FMU settings and the CMake version (not its path), and a run without a `cmake` on `PATH` fails its config check before the export; see [FMU runs](fmu-runs.md#caching).

## Known limitations

- **Class choices.** mtools checks that a slot is replaceable and not `final`, because OMC accepts a `final` element and a non-replaceable class (OpenModelica 1.27.2), so the build would be of the wrong model, without an error. It doesn't check that a chosen class fits its slot's kind or `constrainedby` interface; OMC 1.27.2 checks neither. A path *through* a class that isn't replaceable (`t.N.extra` with `N = M` a non-replaceable short class) can't be followed and is rejected as having no element `N`. A class or component that a modification redeclares without `replaceable` (`extends M(redeclare model N = C)`, `h(redeclare model N = C)`) is no longer replaceable and is rejected as such, and so is a component that the model redeclares in its own body (`redeclare C c`). A class that the model redeclares in its own body (`redeclare model N = C` beside `extends M`) is still accepted: OMC's instance tree leaves that redeclaration out, so it shows the replaceable declaration of `M`. A non-replaceable short class that a redeclaration declares `replaceable` (`redeclare replaceable model N = C`) is an invalid model by the Modelica specification, although OMC accepts it; reading it as not replaceable is right. A slot that an inner `extends` redeclares without `replaceable` and a further outer one redeclares as `replaceable` is accepted: the outermost redeclaration decides, although the model is invalid and OMC builds it anyway.
- **Models named through inheritance** (`B.M` where `package B extends A`) build as a wrapper of the model, with its `experiment`, solver and compiler options. Its exported FMU carries OMC's default `DefaultExperiment`; mtools runs use the model's values. A model that extends such a model (`model Y extends B.M`, also with its own `experiment` annotation) gets OMC's default experiment values (start 0, stop 1, interval 0.002) from its build, without a warning: OMC drops the annotation. Set `settings` explicitly, or extend the declaring class (`A.M`).
- **Library hashes.** Data or include files beside a single-file library aren't hashed. A large `MODELICAPATH` library makes cache hits slower. The Windows library directories are untested.

## Errors and logging

All failures raise public exceptions from `mtools.errors`, with a header naming the model and stage, followed by OMC's filtered diagnostics:

```
MtoolsError
├── ConfigError (also ValueError)
├── BuildError
│   ├── TranslationError
│   └── CompileError
└── SimulationError                  .partial_result: DataFrame | None
    └── SimulationTimeout
```

A failed or timed-out run never returns data as a result; what was written before the failure is in `SimulationError.partial_result`. Every exception has `.model_name` and `.diagnostics`.

A header and a log line of a composed build (one with `build.class_choices`) name every choice, so a failure or a log line says which composition it belongs to:

```
Modelica translation failed for 'Lib.M' with class choices a=Lib.X, b.c=Lib.Y (/path/to/Lib.mo):
```

- The form is `'M' with class choices a=Lib.X, b.c=Lib.Y`: all choices, in path order, never shortened. Without choices it is `'M'` alone, and a build without choices reads as before.
- It is in the headers of `TranslationError`, `CompileError`, `SimulationError` and `SimulationTimeout` (also of an FMU run of a composed export), and of the `Invalid run settings for … :` `ConfigError`, for example `Invalid run settings for 'Lib.M' with class choices a=Lib.X:`. The timeout and crash headers read `Simulation of 'Lib.M' with class choices a=Lib.X timed out after 2 s:` and `… crashed with SIGSEGV:`.
- `.model_name` stays the user's model. The per-line texts, such as `settings.parameters.x: 'M' has no parameter 'y'`, and the `Invalid config for 'M':` header of the choice problems, which comes before any build, keep the plain model name. OMC's own text may name `M_mtools_composition`.
- Log lines, with `…` for the choices:
  - INFO: `Built 'M' with class choices … (cache key …)`, `Reused cached build of 'M' with class choices … (cache key …)`, `Built 'M' with class choices … without cache in …` and `Building a variant of 'M' with class choices … because 'x' is fixed at build time`.
  - WARNING: `Modelica translation of 'M' with class choices … reported warnings:`, `Simulation of 'M' with class choices … reported warnings:` and the Cpp warnings about the FMU export and the output interval. An FMU run of a composed export also names the choices in the Co-Simulation solver warning.
  - DEBUG: `Building 'M' with class choices … in …`, and OMC's notifications and the C compiler's warnings (`OMC notifications for 'M' with class choices …:`, `C compiler warnings for 'M' with class choices …:`). The inspection logs at DEBUG only: `Inspecting class choices of 'M' with class choices … and the classes …` and `omc exited with 0 while inspecting 'M' with class choices ….`.

mtools logs to the `mtools` logger (builds, cache hits, warnings from OMC and from the run). It attaches no handlers and sets no levels. That includes sweeps run from Python: mtools tells Hydra not to configure logging there, unless you pass a `hydra/job_logging` or `hydra/hydra_logging` option yourself.
