# Simulink FMUs in OpenModelica 1.27.2: stuck outputs, delayed Boolean events, and better FMU tooling

Date: 2026-11-08
Sources: OpenModelica source at tag [`v1.27.2`](https://github.com/OpenModelica/OpenModelica/tree/v1.27.2) (FMU import templates, runtime, User's Guide
`doc/UsersGuide/source/fmitlm.rst`), OMSimulator at the submodule commit that 1.27.2 ships
([`81bd489`](https://github.com/OpenModelica/OMSimulator/tree/81bd489c4cd190397182b8c4892cc3f02f9353d4), identical to `maintenance/v2.1`),
FMI specification sources [`v2.0.4`](https://github.com/modelica/fmi-standard/tree/v2.0.4/docs) and [`v3.0.2`](https://github.com/modelica/fmi-standard/tree/v3.0.2/docs),
FMI Kit for Simulink at [`7bf6e69`](https://github.com/CATIA-Systems/FMIKit-Simulink/tree/7bf6e69b4a16226d4e1fd14ec5caf461b93eedad),
MathWorks FMU Builder / Simulink Compiler documentation (pages labelled R2026b), GitHub issue trackers of OpenModelica and OMSimulator.
Observed with OpenModelica 1.27.2 (`omc`), FMPy 0.3.32 (`uv run --no-project --with fmpy`), Reference FMUs v0.0.42 and v0.0.29. OMSimulator is not installed here.

## Question

A user imports an FMU exported from Simulink into OpenModelica 1.27.2 with OMEdit's FMU import. The FMU has Boolean inputs.

- Unmodified wrapper: the output starts at 0, jumps to an expected value, stays constant, and jumps again at the end.
- Hand-modified wrapper: time-varying outputs work, but an event from a Boolean input arrives one major time step late.

Why does this happen, and which packages or tools give better FMU interfacing with OpenModelica?

The FMI version, the FMU kind (Model Exchange or Co-Simulation), the exporter, and the user's wrapper edits are all unknown.
This note covers the plausible cases and says which symptoms point to which case.

## Method

1. Read the FMU import code paths in OpenModelica `v1.27.2`: the dispatch and wrapper templates in
   `OMCompiler/Compiler/Template/CodegenFMU.tpl`, the compile-time reader `OMCompiler/Compiler/runtime/FMIImpl.c`, and the
   runtime called by the wrapper, `OMCompiler/SimulationRuntime/c/fmi/FMI2ModelExchange.c` and `FMI1CoSimulation.c`.
   Compared the FMI 2.0 Model Exchange wrapper with the same template on `master`.
2. Read the FMI 2.0.4 Model Exchange state machine, the importer pseudocode, and the Co-Simulation master description.
   Read the FMI 3.0.2 Co-Simulation event-mode text.
3. Read the FMI Kit for Simulink export targets (`rtwsfcnfmi`, `grtfmi`) and the MathWorks export documentation.
4. Read the OMSimulator sources and docs at the commit shipped with 1.27.2. Checked the status of FMPy, the Reference FMUs, FMI Library, fmi4c, PyFMI, and FMI.jl on GitHub.
5. Searched the OpenModelica and OMSimulator issue trackers.
6. **Reproduction.** I could not reproduce the problem with a real Simulink FMU. No public Simulink-exported FMU with a `linux64` binary was found (see [Reproduction](#reproduction)).
   Instead, I verified OpenModelica's side of each mechanism with non-Simulink test FMUs (Reference FMUs) and one plain Modelica model.
   I did not run anything in Simulink or MATLAB.

Claims marked **(verified)** come from source code, the spec, or a run done here.
Claims marked **(inference)** are my reasoning from verified pieces. The user's FMU has not confirmed them.

## Short answer

- OpenModelica 1.27.2 has two FMU paths. They behave very differently:
  - **`importFMU` / OMEdit *File > Import > FMU*.** This generates a Modelica wrapper. The User's Guide calls it
    "still somewhat experimental and not guaranteed to work in all cases". It relies on a non-standard `reinit()`-in-algorithm construct
    ([fmitlm.rst, "FMI Import - Non-Standard Modelica Model"](https://github.com/OpenModelica/OpenModelica/blob/v1.27.2/doc/UsersGuide/source/fmitlm.rst#L216-L244)).
    The guide does **not** use the word "deprecated". It does say that "the recommended tool" for simulating FMUs is OMSimulator
    ([same file, L208-L214](https://github.com/OpenModelica/OpenModelica/blob/v1.27.2/doc/UsersGuide/source/fmitlm.rst#L208-L214)).
  - **OMSimulator** (FMI/SSP co-simulation, also used by OMEdit's SSP editor).
- The wrapper accepts only FMI 1.0 ME, FMI 1.0 CS, and FMI 2.0 **Model Exchange**. FMI 2.0 Co-Simulation-only FMUs are rejected, and FMI 3.0 is rejected **(verified)**.
  So if the user got a wrapper at all, their FMU is FMI 2.0 ME (or ME+CS, which is imported as ME) or FMI 1.0.
- The FMI 2.0 ME wrapper does not follow the FMI 2.0 importer sequence in four ways that matter here **(verified)**:
  - It handles the FMU's time events as zero-crossings (`pre(nextEventTime) < time`), so they land about 1e-8 s **after** the requested instant.
  - It never runs the initial event iteration.
  - It ignores `nextEventTimeDefined` and `newDiscreteStatesNeeded`.
  - A change of a Boolean input does **not** put the FMU into Event Mode.
- Symptom A (stuck output) is the expected result when such a wrapper drives a Simulink FMU that recognises sample hits only at **exact** times.
  The FMI Kit S-function target does this (tolerance 2e-13).
  The wrapper's late time event is never a sample hit, so the FMU's next event time never advances. The when-clause then has no new edge until `terminal()` **(inference from verified pieces)**.
- Symptom B (one-step delay) has three verified candidate causes. Which one applies depends on the user's edit and the FMU kind:
  1. In OpenModelica, `sample(0, 0.1)` produces the instant "1.0" as `0.9999999999999999`. So a `BooleanStep(startTime = 1.0)` is seen one sample later **(verified here)**.
  2. The wrapper passes discrete inputs to the FMU only at the FMU's own events, so the FMU sees an input change at its next sample hit **(verified in source)**.
  3. Co-Simulation FMUs from Simulink have a documented one-communication-step delay.
     MathWorks offers FMI 3.0 event mode as the fix, but only for models made of direct-feedthrough blocks **(verified in MathWorks docs and FMI Kit source)**.
- Best tools to use:
  - **FMPy**: an independent reference run with Boolean input signals, plus `fmpy validate`.
  - **OMSimulator**: standalone, or with the Modelica side also exported as an FMU, in an SSP.
  - **Reference FMUs**: known-good test cases.

  Only use the `importFMU` wrapper when you need the FMU inside a Modelica model, and patch the wrapper's event logic if you do (see [Recommended next steps](#recommended-next-steps-ranked)).

## Which FMU does the user have? What OpenModelica 1.27.2 does with it

| FMU | `importFMU` in OM 1.27.2 | Source |
|---|---|---|
| FMI 1.0 ME | `importFMU1ModelExchange` wrapper | [CodegenFMU.tpl L1743-L1755](https://github.com/OpenModelica/OpenModelica/blob/v1.27.2/OMCompiler/Compiler/Template/CodegenFMU.tpl#L1743-L1755) |
| FMI 1.0 CS | `importFMU1CoSimulationStandAlone` wrapper. `fmi1DoStep(time, communicationStepSize)` is called from an *equation*, with `communicationStepSize = (stopTime-startTime)/numberOfSteps`, `numberOfSteps = 500` | [L2604-L2605, L2627](https://github.com/OpenModelica/OpenModelica/blob/v1.27.2/OMCompiler/Compiler/Template/CodegenFMU.tpl#L2604-L2627) |
| FMI 2.0 ME, or ME+CS | `importFMU2ModelExchange` wrapper. ME+CS is forced to ME | [FMIImpl.c L608-L618](https://github.com/OpenModelica/OpenModelica/blob/v1.27.2/OMCompiler/Compiler/runtime/FMIImpl.c#L608-L618) |
| FMI 2.0 CS only | **Rejected**: "Unsupported FMU type. Only FMI 2.0 ModelExchange is supported." | [FMIImpl.c L857-L865](https://github.com/OpenModelica/OpenModelica/blob/v1.27.2/OMCompiler/Compiler/runtime/FMIImpl.c#L857-L865) |
| FMI 3.0 (any) | **Rejected**: `Error: The FMU version is unknown. Unknown/Unsupported FMU version.` (run here with Reference FMU `3.0/Stair.fmu`). FMI 3.0 ME import landed on `master` after 1.27 ([#16268](https://github.com/OpenModelica/OpenModelica/pull/16268), merged 2026-08-14; FMI Library upgrade [#16173](https://github.com/OpenModelica/OpenModelica/issues/16173), milestone 1.28.0) | run here |

`importFMU` options in 1.27.2 are `workdir`, `loglevel`, `fullPath`, `debugLogging`, `generateInputConnectors`, `generateOutputConnectors`, and `modelName`.
There is no `fmuType` option and no step-size option
([ModelicaBuiltin.mo L2667-L2685](https://github.com/OpenModelica/OpenModelica/blob/v1.27.2/OMCompiler/Compiler/FrontEnd/ModelicaBuiltin.mo#L2667-L2685)).
The generated wrapper copies only `StartTime`, `StopTime`, and `Tolerance` into its `experiment` annotation. The FMU's `DefaultExperiment stepSize` is dropped
([CodegenFMU.tpl L2304](https://github.com/OpenModelica/OpenModelica/blob/v1.27.2/OMCompiler/Compiler/Template/CodegenFMU.tpl#L2304)) **(verified)**.

**What Simulink exporters produce:**

- **MathWorks (Simulink Compiler / FMU Builder).**
  - `exportToFMU` was introduced in R2023b. "The model solver type must be `fixed-step` solver for a co-simulation FMU".
  - Model Exchange export for **FMI 3.0** was added in R2025a ([exportToFMU reference, Version History](https://www.mathworks.com/help/fmuexport/ref/exporttofmu.html)).
  - The R2026b overview page lists "Model exchange FMU compatible with FMI version 2.0 and 3.0"
    ([Export Simulink Models to FMUs](https://www.mathworks.com/help/fmuexport/ug/export-simulink-models-to-functional-mock-up-units.html)).
    I could not find the release that added FMI **2.0** ME export, so this depends on the user's MATLAB release.
  - The same page says that when a standalone FMU runs elsewhere, the "communication step-size must be an integral multiple of the fundamental sample time".
- **FMI Kit for Simulink (Dassault, BSD-2).**
  - `grtfmi.tlc` exports Co-Simulation only and needs a fixed-step solver.
  - `rtwsfcnfmi.tlc` exports ME or CS
    ([docs/fmu_export.md](https://github.com/CATIA-Systems/FMIKit-Simulink/blob/7bf6e69b4a16226d4e1fd14ec5caf461b93eedad/docs/fmu_export.md)).
  - The repository is **archived**. Its README says: "Import and export of FMUs is now natively supported by MATLAB/Simulink. Therefore, this project will no longer be continued."
  - Real-world FMI Kit ME FMUs have been imported into OpenModelica with `importFMU`.
    [OpenModelica#13457](https://github.com/OpenModelica/OpenModelica/issues/13457) attaches two FMUs with
    `generationTool="Simulink 9.9 (R2023a) 19-Nov-2022 with FMI Kit 3.1 (rtwsfcnfmi.tlc)"`, `<ModelExchange .../>`,
    `numberOfEventIndicators="0"`, and `DefaultExperiment stepSize="0.0014285714285714286"` (inspected here; `win64` binaries only).

**(inference)** Because the user got a wrapper, their FMU is most likely either an FMI Kit `rtwsfcnfmi` ME FMU or a MathWorks FMI 2.0 ME FMU from a recent release.
If it were a MathWorks FMI 2.0 CS FMU, `importFMU` would have refused it.

## How the FMI 2.0 ME wrapper drives the FMU

All line numbers refer to [`CodegenFMU.tpl` at v1.27.2](https://github.com/OpenModelica/OpenModelica/blob/v1.27.2/OMCompiler/Compiler/Template/CodegenFMU.tpl)
and [`FMI2ModelExchange.c` at v1.27.2](https://github.com/OpenModelica/OpenModelica/blob/v1.27.2/OMCompiler/SimulationRuntime/c/fmi/FMI2ModelExchange.c).

| Wrapper behaviour (verified) | Where | What FMI 2.0.4 expects |
|---|---|---|
| `initial algorithm` calls SetupExperiment, EnterInitializationMode, and ExitInitializationMode, **then** sets parameters | tpl L2236-L2245 | Parameters are set before or in Initialization Mode. After `fmi2ExitInitializationMode` the importer runs an event iteration (`initialEventMode`) before continuous time ([ME API L398-L457](https://github.com/modelica/fmi-standard/blob/v2.0.4/docs/3_2_model_exchange_api.adoc#L398-L457)) |
| Every continuous evaluation calls `fmi2SetBoolean` / `fmi2SetInteger` for **all** discrete inputs | tpl L2251-L2257 | Not allowed in Continuous-Time Mode. Footnote 5 allows `fmi2SetReal` only for continuous inputs, and Boolean/Integer setters are blank in that column ([ME API L238, L304-L360](https://github.com/modelica/fmi-standard/blob/v2.0.4/docs/3_2_model_exchange_api.adoc#L228-L360)) |
| Event trigger is `when {change(event indicators), triggerDSSEvent > flowStatesInputs, pre(nextEventTime) < time, terminal()}` | tpl L2281 / L2285 | A time event happens **at** `nextEventTime`. The pseudocode limits the step to `h = min(dt, tNext-time)` and sets `timeEvent = time >= tNext` ([L470, L485](https://github.com/modelica/fmi-standard/blob/v2.0.4/docs/3_2_model_exchange_api.adoc#L470-L485)) |
| A change of a discrete input is **not** an event trigger. Discrete inputs reach the FMU in Event Mode only inside that when-clause | tpl L2286-L2291 | A discrete input change is an *external event*. The importer should call `fmi2EnterEventMode` ([ME math L110-L120](https://github.com/modelica/fmi-standard/blob/v2.0.4/docs/3_1_model_exchange_math.adoc#L110-L120)) |
| `fmi2EndEventUpdate_OMC` calls `fmi2NewDiscreteStates` **once**, then `fmi2EnterContinuousTimeMode` | .c L258-L277 | Loop `while newDiscreteStatesNeeded` ([L426](https://github.com/modelica/fmi-standard/blob/v2.0.4/docs/3_2_model_exchange_api.adoc#L426)) |
| `nextEventTime := fmi2nextEventTime(...)` returns `eventInfo->nextEventTime` and ignores `nextEventTimeDefined`. `eventInfo` is `malloc`'d. `nextEventTime` starts at 0 | .c L102, L282-L286; tpl L2229, L2294 | Use `nextEventTime` only if `nextEventTimeDefined` ([L454-L458](https://github.com/modelica/fmi-standard/blob/v2.0.4/docs/3_2_model_exchange_api.adoc#L454-L458)) |

The same logic is still in the FMI 2.0 ME template on `master` (checked 2026-11-08; the when-clause is at `master` L2133/L2137). The newer fixes went into FMI 3.0 import, not into this wrapper.

**Measured (verified).** I imported Reference FMU `2.0/Stair.fmu` (a counter driven by FMU time events every 1 s) with `importFMU` and simulated it with `-lv=LOG_EVENTS`.
The wrapper's events are logged as **state events**:

```
state event at time=1.00000761449e-08
state event at time=1.00000002
state event at time=2.00000003
...
state event at time=9.0000001
```

FMPy 0.3.32 on the same FMU (ME and CS) switches the counter at exactly `1.0`, `2.0`, ... The Reference FMU tolerates the late event. A Simulink FMU may not (next section).

## Symptom A: output at 0, one jump, constant, jump at the end

**FMI Kit `rtwsfcnfmi` ME FMU, purely discrete Simulink model (verified source facts):**

- `fmi2ExitInitializationMode` only sets Event Mode for an ME FMU. The model is evaluated at t=0 only for CS
  ([fmi2Functions.c L227-L249](https://github.com/CATIA-Systems/FMIKit-Simulink/blob/7bf6e69b4a16226d4e1fd14ec5caf461b93eedad/rtwsfcnfmi/fmi2Functions.c#L227-L249)).
- `fmi2GetReal` recomputes outputs only `if (!model->isCoSim && !model->isDiscrete)`. For a purely discrete model, outputs change **only** in `fmi2NewDiscreteStates`
  ([fmi2Functions.c L286-L305](https://github.com/CATIA-Systems/FMIKit-Simulink/blob/7bf6e69b4a16226d4e1fd14ec5caf461b93eedad/rtwsfcnfmi/fmi2Functions.c#L286-L305)).
- `NewDiscreteStates` treats the call as a sample hit only if `isEqual(ssGetT(S), nextHit)`. That comparison passes only when `|a-b| <= (1+max(|a|,|b|))*2e-13` (`SFCN_FMI_EPS`).
  On a hit it calls `mdlOutputs` and `mdlUpdate` and advances `numSampleHits`. The next event time is `offset + numSampleHits*Ts`
  ([sfunction.c L28-L40, L796-L880](https://github.com/CATIA-Systems/FMIKit-Simulink/blob/7bf6e69b4a16226d4e1fd14ec5caf461b93eedad/rtwsfcnfmi/sfunction.c#L796-L880);
  [sfunction.h L11](https://github.com/CATIA-Systems/FMIKit-Simulink/blob/7bf6e69b4a16226d4e1fd14ec5caf461b93eedad/rtwsfcnfmi/sfunction.h#L11)).
- `fmi2SetBoolean` writes the value with no mode check
  ([fmi2Functions.c L496-L519](https://github.com/CATIA-Systems/FMIKit-Simulink/blob/7bf6e69b4a16226d4e1fd14ec5caf461b93eedad/rtwsfcnfmi/fmi2Functions.c#L496-L519)).
  So the wrapper's non-compliant continuous-mode set is accepted silently.

**Mechanism (inference from the verified pieces above).**

1. The wrapper's first event comes about 1e-8 s after start. It is triggered by `pre(nextEventTime) = 0 < time`.
2. That time is not within 2e-13 of the scheduled hit, so the FMU does not count it as a sample hit.
   `numSampleHits` stays the same, and the FMU returns the same, already-past `nextEventTime`.
3. `pre(nextEventTime) < time` now stays `true`. A Modelica `when` fires only on a false-to-true edge, so the time-event trigger never fires again.
4. From then on the only remaining trigger is `terminal()`. It calls `fmi2EnterEventMode` and `fmi2NewDiscreteStates` once more at stop time.
5. The output therefore holds whatever value it had after the first evaluation, and can change once more at the end.

This matches the reported shape: 0, one jump, constant, a jump at the end.
I could not determine which call produces the first jump without the FMU. It may be the initialization-mode `mdlOutputs` call or the first event.

**Other FMUs (inference).** Any FMU with `nextEventTimeDefined = false`, or whose returned `nextEventTime` is not after the current time, also leaves `pre(nextEventTime) < time` true.
The wrapper then gets stuck the same way, because it ignores `nextEventTimeDefined`.

**FMI 1.0 CS FMU (verified, Reference FMU `1.0/cs/Stair.fmu` from v0.0.29).**

- The FMU's internal time and output timing depend on how often OpenModelica evaluates the equation that calls `fmi1DoStep`. They do not follow simulation time.
- Run with `numberOfIntervals=20`, the counter steps at t=1.5, 2.5, ... instead of 1, 2, .... The FMU's own `time` output is 9.4 at t=10.
- Run with `numberOfIntervals=1000`, the counter steps at 0.99 and the FMU's `time` is 9.8 at the end.
- An FMI 1.0 CS Simulink FMU would show output timing that depends on the output interval.

## Symptom B: Boolean-input event one major step late

Three mechanisms can each produce a delay of exactly one step. They can also stack.

**B1. OpenModelica's `sample()` grid accumulates floating-point error (verified here, no FMU involved).**
In a plain Modelica model, a `when sample(0, Ts)` clause reads `Modelica.Blocks.Sources.BooleanStep`. I recorded the first sample instant at which the clause sees `true`:

| `Ts` | `BooleanStep.startTime` | First sample that sees `true` |
|---|---|---|
| 0.1 | 1.0 | `1.0999999999999999` (one sample late) |
| 0.125 | 1.0 | `1.0` |
| 0.1 | 0.95 | `0.9999999999999999` |
| 0.1 | 1.05 | `1.0999999999999999` |

With `Ts = 0.1`, the tenth sample instant is `0.9999999999999999`, so `time >= 1.0` is still false there.
If the user's wrapper edit replaced the time-event trigger with `sample(0, Ts)`, and the Boolean stimulus switches at a "round" time on the grid, the FMU sees the new value one sample late.
In Simulink, a Step block at t=1 with a 0.1 s base rate is seen at the t=1 hit.
`Ts = 0.125` is exactly representable in binary, so it shows no delay. **(The table is verified. That this is the user's case is inference.)**

**B2. Discrete inputs reach the FMU only at the FMU's own events (verified in source).**
- The wrapper sets Boolean inputs in Event Mode only inside the FMU-event when-clause (tpl L2286-L2291), and an input change is not a trigger.
- For an FMI Kit purely discrete FMU, the new value is processed at the next sample hit.
- [OpenModelica#10985](https://github.com/OpenModelica/OpenModelica/issues/10985) ("fmi2 | Incomplete call sequence in event mode", closed 2026-10-09) describes this design.
  The reporter's FMU needed periodic time events (every 0.1 s) for Boolean and Integer inputs to propagate at all.
  The fix, [PR #10974](https://github.com/OpenModelica/OpenModelica/pull/10974) (merged 2023-07-22), added the Event-Mode setters. It did not add an input-change trigger.
- The FMU therefore lags by up to one FMU event period.
- Strict FMUs reject the continuous-mode setter outright. I imported Reference FMU `2.0/Feedthrough.fmu` and drove it with a `BooleanStep`. The FMU returned
  `Variable Float64_discrete_input can only be set after instantiation, in initialization mode or event mode.` and the simulation aborted at t ≈ 1e-10 **(verified)**.

**B3. Co-Simulation semantics of Simulink FMUs (verified in MathWorks docs and FMI Kit source). Relevant if the FMU is CS, or if the user moves to OMSimulator or FMPy with a CS FMU.**
- FMI 2.0 CS: the classic master freezes inputs at `u(tc_i)` over `[tc_i, tc_i+1)`
  ([CS math L42-L49](https://github.com/modelica/fmi-standard/blob/v2.0.4/docs/4_1_co-simulation_math.adoc#L42-L49)).
  FMI 3.0: "`Discrete` inputs keep their values between communication points", and discrete changes are handled in Event Mode only if both sides use it
  ([FMI 3.0 CS math L5-L14](https://github.com/modelica/fmi-standard/blob/v3.0.2/docs/4_1_co-simulation_math.adoc#L5-L14);
  `hasEventMode`/`eventModeUsed`, [CS schema L48-L52](https://github.com/modelica/fmi-standard/blob/v3.0.2/docs/4_4_co-simulation_schema.adoc#L48-L52)).
- FMI Kit GRT `fmi2DoStep` runs `MODEL_STEP` while `t < tc + h + eps`. The model already took one step at initialization, so the outputs returned at `tc+h` are computed with the inputs set at `tc`.
  A direct-feedthrough Boolean therefore shows up one fixed step late
  ([grtfmi/fmi2Functions.c L726-L748, L254](https://github.com/CATIA-Systems/FMIKit-Simulink/blob/7bf6e69b4a16226d4e1fd14ec5caf461b93eedad/grtfmi/fmi2Functions.c#L726-L748)) **(the source is verified; the timing is my reading of the loop)**.
- MathWorks confirms that "An FMU exhibits a single step delay of output in Simulink when it is used in co-simulation mode, due to communication delay between the local FMU solver and Simulink solver".
  Their remedy is an FMI 3.0 CS FMU with *Enable Event Mode* on the importer side, which "works for FMUs ... [that] contain only direct feedthrough blocks"
  ([Eliminate Single Step Delay Using Event Mode](https://www.mathworks.com/help/fmuexport/ug/Eliminate-Single-Step-Delay-Using-Event-Mode.html)).

**Not a bug:** if the Boolean drives a Unit Delay, a discrete state, or a block with sample-time offsets in the Simulink model, a one-step delay is correct model behaviour.
Compare against the Simulink trajectory before changing anything.

## Reproduction

**Simulink FMUs found (none runnable here):**

- [modelica/fmi-cross-check](https://github.com/modelica/fmi-cross-check) (archived 2022) has Simulink FMUs only under `win64`: `DS_FMU_Export_from_Simulink` 2.1 to 2.3.0, ME and CS.
  I downloaded `TestModel1_sf`, `TestModel2_sf`, and `TriggeredSubsystems_sf` (2.0/me, 2.3.0) and inspected them. They contain no sources, and the ReadMe lists "Available Platforms: win32, win64".
  The repository's GitHub license field is `NOASSERTION`.
- The [OpenModelica#13457](https://github.com/OpenModelica/OpenModelica/issues/13457) attachment holds two FMI Kit 3.1 ME FMUs, `win64` only.
- FMI Kit for Simulink ships no prebuilt FMUs.

I found no Simulink-exported FMU with a Linux binary, so the Simulink-specific steps above remain **inference**.
I ran the OpenModelica-side checks with:

- [Reference FMUs](https://github.com/modelica/Reference-FMUs) v0.0.42 and v0.0.29 (BSD-2-Clause, per `LICENSE.txt`)
- one plain Modelica model

All downloads were kept outside the repo under `/tmp/fmu-repro/download-*`. The harness under `/tmp/fmu-repro` was not kept, so the commands below record the method but cannot be re-run from this repository.

| Check | Command (in `/tmp/fmu-repro/work/...`) | Result |
|---|---|---|
| FMI 2.0 ME time events in wrapper | `importFMU("…/2.0/Stair.fmu")`, then `simulate(Stair_me_FMU, stopTime=10)` with `--allowNonStandardModelica=reinitInAlgorithms`, then `./Stair_me_FMU -lv=LOG_EVENTS` | Events at 1.00000761e-8, 1.00000002, 2.00000003, …, 9.0000001 (state events) |
| Reference run | `simulate_fmu(…/2.0/Stair.fmu, fmi_type=ModelExchange/CoSimulation, record_events=True)` with FMPy 0.3.32 | Counter changes at exactly 1.0, 2.0, … |
| Discrete input in Continuous-Time Mode | `importFMU("…/2.0/Feedthrough.fmu")` + `BooleanStep(startTime=0.5)` harness | FMU error "can only be set after instantiation, in initialization mode or event mode", abort at t = 1.004e-10 |
| FMI 1.0 CS wrapper | `importFMU("…/v0.0.29/1.0/cs/Stair.fmu")`, `simulate(..., numberOfIntervals=20 / 1000)` | Counter switches at 1.5 / 0.99, FMU time at end 9.4 / 9.8 |
| FMI 3.0 | `importFMU("…/3.0/Stair.fmu")` | `The FMU version is unknown. Unknown/Unsupported FMU version.` |
| `sample()` vs `BooleanStep` | `Order.mo` (table in B1) | One-sample delay for `Ts=0.1`, none for `Ts=0.125` |

**Wrapper defects hit along the way (verified, and they affect Simulink FMUs too):**

- An FMU variable named `time` (the FMI `independent` variable) becomes `Real time` in the wrapper and shadows the built-in `time`.
  This froze simulated time at 0 in the FMI 1.0 CS wrapper ([#13014](https://github.com/OpenModelica/OpenModelica/issues/13014), open). I renamed it by hand to continue.
- Parameters are written after `fmi2ExitInitializationMode` ([#12893](https://github.com/OpenModelica/OpenModelica/issues/12893), open). Feedthrough rejected this: "Variable Float64_fixed_parameter can only be set after instantiation or in initialization mode."
- Enumeration literals with spaces (`Option 1`) are emitted unquoted, which is a parse error (related: [#10993](https://github.com/OpenModelica/OpenModelica/issues/10993), open).
- `FMI2XML` logs "Start attribute is required for this causality, variability and initial combination" for the Reference FMUs.

I did not run OMSimulator because it is not installed here and the task did not allow installing it.

## Tools and packages

| Tool | What it helps with | OM integration | FMI versions | Maintenance (checked 2026-11-08) | Link |
|---|---|---|---|---|---|
| **OMSimulator** | Simulating the FMU standalone or in an SSP with other FMUs. CS with a fixed communication step (`oms_setFixedStepSize`, "communication step size of co-simulation systems"), master algorithms `wc_ma` (fixed), `wc_mav`, `wc_mav2` (adaptive), ME through CVODE or Euler. CLI `--mode cs/me`, `--stepSize`, `--tolerance`, `--intervals`, `--maxEventIteration` ([Flags.h L197-L237](https://github.com/OpenModelica/OMSimulator/blob/81bd489c4cd190397182b8c4892cc3f02f9353d4/src/OMSimulatorLib/Flags.h#L197-L237)). In SC systems, time events are hit exactly (`event_time == tnext`, honours `nextEventTimeDefined`), and discrete connections update at events ([SystemSC.cpp L589-L745](https://github.com/OpenModelica/OMSimulator/blob/81bd489c4cd190397182b8c4892cc3f02f9353d4/src/OMSimulatorLib/SystemSC.cpp#L589-L745)) | Bundled with OM 1.27.2 and used by OMEdit's SSP editor. Also `pip install OMSimulator` | **OM 1.27.2 bundle (`maintenance/v2.1`): FMI 2.0 ME/CS only.** `master` has `ComponentFMU3ME/CS` (since 2026-01-28) and FMI 3.0 CS event mode ([OMSimulator#1670](https://github.com/OpenModelica/OMSimulator/pull/1670), merged 2026-10-12). PyPI `3.0.0.post198` was uploaded 2026-10-07 (whether it includes #1670 is not verified) | Active, last push 2026-11-03 | [repo](https://github.com/OpenModelica/OMSimulator), [User's Guide](https://openmodelica.org/doc/OMSimulator/master/OMSimulator/UsersGuide/html/) |
| **FMPy** | An independent reference simulation and validation. `fmpy info`, `fmpy validate`, `simulate --fmi-type`, `--step-size`, `--output-interval`, `--input-file` (CSV input, including Boolean). Input events: ME enters Event Mode at input change times. CS shortens the communication step to input event times. `use_event_mode` for FMI 3.0 CS ([simulation.py](https://github.com/CATIA-Systems/FMPy/blob/v0.3.32/src/fmpy/simulation.py), `nextEvent`, `simulateCS`) | None. Use it to tell FMU problems apart from wrapper problems | 1.0, 2.0, 3.0; ME and CS | Active, v0.3.32 (2026-09-09) | [repo](https://github.com/CATIA-Systems/FMPy) |
| **Reference FMUs** | Known-good FMUs (`Stair`: time events; `Feedthrough`: Boolean I/O; `Clocks`: FMI 3.0) to test an importer before blaming the Simulink FMU | Ran here with `importFMU` | 2.0, 3.0 (1.0 up to about v0.0.29) | Active, v0.0.42 (2026-10-23), BSD-2 | [repo](https://github.com/modelica/Reference-FMUs) |
| **FMI Library (FMIL)** | The C library used by `omc` to read and load FMUs | Vendored in OM as **FMIL 2.0.3 (2017)**, FMI 1.0/2.0 only, per [#16173](https://github.com/OpenModelica/OpenModelica/issues/16173). Upgrade to 3.0.4 is on the 1.28 milestone ([#16251](https://github.com/OpenModelica/OpenModelica/pull/16251)) | Upstream: 1.0, 2.0, 3.0 | Upstream 3.0.4 (2025-06-25), last push 2026-07-03 | [repo](https://github.com/modelon-community/fmi-library) |
| **fmi4c** | The FMU loader that OMSimulator `master` moved to for all FMI versions (per #16173) | Indirect, through OMSimulator | 1.0, 2.0, 3.0 | Active, v1.2 (2026-06-03), MIT | [repo](https://github.com/robbr48/fmi4c) |
| **MathWorks FMU export (Simulink Compiler + FMU Builder support package)** | Exporter choices that remove the delay: FMI 3.0 CS + event mode (direct feedthrough only), `ConstantPeriodicClock` (FMI 3.0, fixed-step CS), ME export (3.0 since R2025a; 2.0 per the R2026b overview) | None | 2.0, 3.0 | Commercial | [exportToFMU](https://www.mathworks.com/help/fmuexport/ref/exporttofmu.html) |
| **FMI Kit for Simulink** | Older exporter (`rtwsfcnfmi` ME/CS, `grtfmi` CS with sources) | None | 1.0, 2.0, 3.0 | **Archived**; README recommends MATLAB's native FMI support | [repo](https://github.com/CATIA-Systems/FMIKit-Simulink) |
| PyFMI | Alternative Python FMU driver (Modelon) | None | 1.0, 2.0, 3.0 (not checked in detail) | Active, 2.23.0 (2026-09-09), LGPL-3.0 | [repo](https://github.com/modelon-community/PyFMI) |
| FMI.jl | Julia FMU import and simulation | None | 2.0, 3.0 (not checked in detail) | Active, v1.0.0 (2026-11-06), MIT | [repo](https://github.com/ThummeTo/FMI.jl) |

I did not find an open-source Modelica library that replaces OpenModelica's built-in wrapper.
OpenModelica maintainers say a standard way to import an FMU-ME into a Modelica model is "being discussed within the Modelica Association" ([#13457 comment](https://github.com/OpenModelica/OpenModelica/issues/13457), [#10985 comment](https://github.com/OpenModelica/OpenModelica/issues/10985)).
I did not verify the state of that work.

## Recommended next steps (ranked)

1. **Identify the FMU.** Run `fmpy info model.fmu`, or open `modelDescription.xml` inside the FMU zip. See [what to check](#open-questions--what-to-check-in-the-fmu). The kind and exporter decide which mechanism applies.
2. **Get a reference trajectory outside OpenModelica.**
   - Run `fmpy validate model.fmu`.
   - Then run `fmpy simulate model.fmu --input-file u.csv --output-interval <Ts> --step-size <Ts>` with the Boolean column in the CSV. For CS, also try `--fmi-type CoSimulation`.
   - Compare with the native Simulink run.
   - If FMPy also shows the one-step delay, the cause is the FMU or Simulink semantics (B3 or a model delay), not OpenModelica.
3. **Simulate the FMU in OMSimulator instead of the Modelica wrapper.**
   - For CS, set the fixed step to the Simulink fixed step (`DefaultExperiment stepSize`), or to an integer multiple of it as MathWorks requires.
   - If the rest of the system is Modelica, export it with `buildModelFMU(..., version="2.0", fmuType="me" | "cs")` and connect both FMUs in an SSP in OMEdit.
   - The OMSimulator bundled with 1.27.2 has no FMI 3.0. FMI 3.0 event mode needs an OMSimulator `master` build or FMPy.
4. **If the FMU must stay inside a Modelica model, patch the generated wrapper deliberately.** This is untested with a Simulink FMU.
   - Replace the trigger `pre(nextEventTime) < time` with `sample(t0, Ts)` at the Simulink base rate.
     Choose a `Ts` that is exactly representable in binary, or make the stimuli change slightly *before* grid instants, to avoid B1.
   - Add `change(<each Boolean/Integer input>)` to the when-condition, so that input changes enter Event Mode at the same instant (fixes B2).
   - Rename an FMU variable called `time`.
   - Delete the non-compliant continuous-mode `fmi2SetBoolean`/`fmi2SetInteger` lines if the FMU rejects them.
5. **On the Simulink side**, if the Boolean event delay matters and the model is direct feedthrough:
   - Export FMI 3.0 CS and run it with event mode in an importer that supports it (FMPy `use_event_mode=True`, OMSimulator `master`).
   - Or export ME, if the release supports it.
   - Make Boolean inputs change only on the communication grid.
6. **Track OpenModelica 1.28.** It adds FMI 3.0 ME import (#16268) and upgrades FMIL (#16173).
   The FMI 2.0 ME wrapper's event logic is unchanged on `master` as of 2026-11-08, so do not expect it to fix symptoms A and B for FMI 2.0 FMUs.

## Known issues

| Issue | Status | Relevance |
|---|---|---|
| [OpenModelica#10985](https://github.com/OpenModelica/OpenModelica/issues/10985) fmi2: incomplete call sequence in event mode | Closed 2026-10-09 | Discrete inputs are set only in Event Mode. Propagation depends on the FMU having periodic events (B2) |
| [OpenModelica PR #10974](https://github.com/OpenModelica/OpenModelica/pull/10974) Calling fmi2SetXXX in event mode | Merged 2023-07-22 | Source of the `booleanEventInputVariables` setters |
| [OpenModelica#13457](https://github.com/OpenModelica/OpenModelica/issues/13457) Inconsistent outputs of equivalent FMUs (Simulink R2023a + FMI Kit 3.1 ME) | Open | Real Simulink ME FMUs misbehave in the wrapper. Maintainer: "not really possible to import a generic FMU-ME into a Modelica model" |
| [OpenModelica#12893](https://github.com/OpenModelica/OpenModelica/issues/12893) Fixed parameters written after `fmi2ExitInitializationMode` | Open | Reproduced here with Feedthrough |
| [OpenModelica#13014](https://github.com/OpenModelica/OpenModelica/issues/13014) FMU import with `time` variable causes name conflict | Open | Reproduced here. Simulated time froze at 0 in the FMI 1.0 CS wrapper |
| [OpenModelica#10993](https://github.com/OpenModelica/OpenModelica/issues/10993) FMU import enumeration type | Open | Related to the unquoted enumeration literals seen with Feedthrough |
| [OpenModelica#5113](https://github.com/OpenModelica/OpenModelica/issues/5113) Fix issues with input/output String/Boolean in FMUs | Open (Trac migration, no body) | Boolean I/O |
| [OpenModelica#3406](https://github.com/OpenModelica/OpenModelica/issues/3406) Problem with initial values / parameters in FMU generation from Simulink | Open (Trac migration, no body) | Simulink FMUs |
| [OpenModelica#16268](https://github.com/OpenModelica/OpenModelica/pull/16268) / [#16173](https://github.com/OpenModelica/OpenModelica/issues/16173) FMI 3.0 import / FMIL upgrade | Merged / closed, milestone 1.28.0 | Not in 1.27.2 |
| [OMSimulator#1670](https://github.com/OpenModelica/OMSimulator/pull/1670) fmi3_cs: report events from `fmi3DoStep` | Merged 2026-10-12 (master) | FMI 3.0 CS event mode in OMSimulator |
| [OMSimulator#889](https://github.com/OpenModelica/OMSimulator/issues/889) Cannot setBoolean after initialization for ME FMUs | Closed as stale (not fixed) | Setting Booleans by API in Continuous-Time Mode is rejected by strict FMUs |
| [OMSimulator#1392](https://github.com/OpenModelica/OMSimulator/issues/1392) Verification failures not matched by FMPy | Open | FMPy passes more Buildings FMU verifications than OMSimulator, which supports using FMPy as the reference |

No OpenModelica or OMSimulator issue reports a Boolean-input delay with a Simulink FMU specifically. Searches for "Simulink", "boolean input", "event delay", "time event", and "discrete input" found none.

## Open questions / what to check in the FMU

Read these from `modelDescription.xml`, or with `fmpy info`:

- `fmiVersion`, and whether `<ModelExchange>` and/or `<CoSimulation>` are present. Decides the wrapper path, or rejection.
- `generationTool`. MathWorks FMU Builder vs. `FMI Kit … (rtwsfcnfmi.tlc | grtfmi.tlc)` decides whether the exact-sample-hit logic above applies.
- `<DefaultExperiment stepSize=…>`. This is the Simulink fixed step. Use it for the OMSimulator/FMPy step and for any `sample()` period.
- `numberOfEventIndicators` (0 for purely discrete Simulink models), and whether outputs have `variability="discrete"`.
- `causality="input"` Booleans: `variability` and `start`. A missing `start` triggers the FMIL warning seen here.
- CS only: `canHandleVariableCommunicationStepSize`, `canInterpolateInputs`, `maxOutputDerivativeOrder`. FMI 3.0: `hasEventMode`, and clocks (`ConstantPeriodicClock` export).
- `<ModelStructure><Outputs>` dependencies. Does the delayed output depend directly on the Boolean input (direct feedthrough), or through a state?
- A variable named `time` (wrapper name clash).
- Which wrapper edit the user made. If it introduced `sample(0, Ts)` with a non-binary `Ts` such as 0.1 or 0.01, B1 is the first suspect.
- MATLAB release. It decides whether ME 2.0 / ME 3.0 / CS 3.0 event-mode export is available. I could not determine which release added FMI 2.0 ME export.
