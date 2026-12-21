# OpenModelica defects found while building mtools

OpenModelica (`omc`) defects and surprising behaviour recorded in this project, collected on 2026-12-14. Everything here was observed with **OpenModelica 1.27.2** on Linux.

Sources: the repository (docs, code comments, test fixtures, research documents), GitHub issues, pull requests and discussions (#108, #111), and the work on #132.

**Status** of each entry:

- **reproduced**: re-run for this document with a minimal model.
- **recorded**: taken from an earlier investigation and not re-run; the source is named.

A short keyword search of the OpenModelica issue tracker for F1, F3, F5, F6, C1, P1 and E1 found no matching report. Upstream issues are linked where an earlier investigation found one.

## Tracking

For now the defects are documented only here; no GitHub issues or upstream reports are filed. This file is the catalogue: one entry per defect, with a stable ID, a minimal reproduction, the effect on mtools and the workaround.

- A new defect gets the next free number in its area and an entry here.
- Claims that do not reproduce go under "Investigated and not OMC defects".
- When a newer OpenModelica release fixes a defect, record the version in its entry and remove the workaround.

## Overview

| ID | Defect | Effect | Status |
|---|---|---|---|
| F1 | A model named through inheritance fails to build | build fails | reproduced |
| F2 | A wrapper around an inherited-name model loses its `experiment` annotation | **wrong result, no error** | reproduced |
| F3 | `final` and non-replaceable classes can be redeclared | **wrong model, no error** | reproduced |
| F4 | A redeclaration is not checked for class kind or `constrainedby` | **wrong model, no error** | reproduced |
| F5 | `getModelInstance` of a builtin type never returns | hang | reproduced |
| F6 | `__OpenModelica_commandLineOptions` is not applied through `extends` | **options dropped, no error** | reproduced |
| F7 | Annotation queries do not return inherited annotations | missing information | reproduced |
| F8 | `sample()` instants accumulate rounding error | **event one period late** | reproduced |
| C1 | `-overrideFile` drops a last line without a newline | **wrong result, no error** | reproduced |
| C2 | A `#` line in `-overrideFile` aborts with a `(null)` message | misleading error | reproduced |
| C3 | A failed nonlinear system mid-run still ends "successfully" | failure reported as success | reproduced |
| C4 | A run killed by `-alarm` leaves an unreadable result | partial result lost | reproduced |
| P1 | Fixed-step solvers segfault | crash | reproduced |
| P2 | `dassl` ignores the output interval | wrong output grid | reproduced |
| P3 | The `-A` time limit has no effect | no timeout | reproduced |
| P4 | Warning-level asserts produce no output | **warning lost** | reproduced |
| P5 | A singular linear system does not fail the run | **wrong result, no error** | reproduced |
| P6 | CSV results have 6 significant digits | precision lost | reproduced |
| P7 | A failed initialization still writes a result row | misleading output | reproduced |
| E1 | Cpp FMU leaves an event indicator unwritten | **nondeterministic results** | reproduced |
| E2 | Cpp FMU time events do not fire | **wrong result, no error** | reproduced |
| E3 | FMU with `sample()` events fails in CVODE ("tout too close") | run fails | reproduced (Model Exchange); recorded (Co-Simulation) |
| E4 | FMU export cannot link a shared library without SONAME | export fails | recorded |
| E5 | FMU export omits a resource named by a `String` parameter | fails after moving the FMU | recorded |
| I1–I5 | Defects of the FMU import wrapper | wrong results or errors | recorded |

F = front end and scripting, C = C runtime, P = Cpp runtime, E = FMU export, I = FMU import.

## 1. Front end and scripting

The snippets below use this file:

```modelica
package P
  package A
    model M
      Real y = time;
      annotation (experiment(StopTime = 2), __OpenModelica_simulationFlags(s = "euler"));
    end M;
  end A;
  package B
    extends A;
  end B;
  model One Real y = 1; end One;
  model Two Real y = 2; Real only2 = 2; end Two;
  model NR model Inner = One; Inner i; end NR;
  model Fin final replaceable One c; end Fin;
  model Slot replaceable One c constrainedby One; end Slot;
  package Pkg constant Real k = 3; end Pkg;
  model Unrelated Real zzz = 5; end Unrelated;
end P;
```

### F1. A model named through inheritance fails to build

`P.B.M` exists only because `B` extends `A`.

```modelica
checkModel(P.B.M);   // succeeds
buildModel(P.B.M);   // {"",""}
getErrorString();    // Internal error createModelInfo failed
                     // Internal error function createSimCode failed
```

`buildModelFMU(P.B.M)` fails the same way, and `existClass(P.B.M)` returns `false`. `P.A.M` builds.

**mtools:** retries a failed build of such a name as a wrapper of the model with no redeclarations ([the OMC backend](omc-backend.md), [ADR 0004](adr/0004-compositions-in-the-build-pipeline.md)), so the failure shows only in a raw `omc` run. A model that *extends* the inherited name is not covered (see F2).

### F2. A wrapper around an inherited-name model loses the `experiment` annotation

```modelica
loadString("model W extends .P.B.M(); end W;");
buildModel(W);             // succeeds
getSimulationOptions(W);   // (0.0, 1.0, ...) although P.A.M says StopTime = 2
```

`W_init.xml` also has `stopTime = "1"`.

**mtools:** wrappers built for inherited names and composed builds (`build.class_choices`) copy the model's `experiment`, solver and compiler options into the wrapper, so `B.M` runs with the values of `A.M`. A model that extends an inherited-name model (`model Y extends B.M`) still runs with OMC's defaults, with no warning ([the OMC backend](omc-backend.md)). Before #139 a composed build of `B.M` with `StopTime = 2, Interval = 0.5` and `s = "euler"` ran from 0 to 1 s with 502 rows instead of 6, using `dassl`. **Workaround:** name the model by its declaring package, or set every run setting explicitly.

### F3. `final` and non-replaceable classes can be redeclared

MLS 3.6 §7.3.3 forbids both.

```modelica
loadString("model W extends P.NR(redeclare model Inner = P.Two); end W;");
instantiateModel(W);   // i.only2 is present, no error
loadString("model V extends P.Fin(redeclare P.Two c); end V;");
instantiateModel(V);   // c is a Two, no error
```

A non-replaceable *component* is rejected correctly. More cases are in [`docs/research/2026-12-12-omc-redeclare-wrapper.md`](research/2026-12-12-omc-redeclare-wrapper.md).

**mtools:** [ADR 0005](adr/0005-class-choices-checked-in-the-inspection.md) decides that mtools checks these itself (#134).

### F4. A redeclaration is not checked for class kind or `constrainedby`

```modelica
loadString("model W extends P.Slot(redeclare P.Pkg c); end W;");        // a package as a component
instantiateModel(W);                                                    // constant Real c.k = 3.0
loadString("model V extends P.Slot(redeclare P.Unrelated c); end V;");  // does not fit One
instantiateModel(V);                                                    // Real c.zzz = 5.0
```

**mtools:** not checked. It only checks that a slot is replaceable and not `final` ([the OMC backend](omc-backend.md), class choices).

### F5. `getModelInstance` of a builtin type never returns

`getModelInstance(Real);` hangs, and so do `Integer`, `Boolean`, `String` and `Clock` (each killed after 20 s).

**mtools:** never asks for a builtin type (`BUILTIN_TYPES` in `composition.py`, checked in the inspection script in `script.py`).

### F6. `__OpenModelica_commandLineOptions` is not applied through `extends`

```modelica
model Base
  parameter Real p = 2;
  Real y = p*time;
  annotation (__OpenModelica_commandLineOptions = "-d=evaluateAllParameters");
end Base;
model Derived extends Base; end Derived;
```

In `Base_init.xml`, `p` has `isValueChangeable = "false"`; in `Derived_init.xml` it is `"true"`. `experiment` and `__OpenModelica_simulationFlags` *are* applied through `extends`, so the behaviour is inconsistent.

**mtools:** reads `__OpenModelica_commandLineOptions` from the model itself with `getNamedAnnotation` (`script.py`) and copies it into the wrapper. A model that only inherits the annotation therefore loses it in plain and in composed builds, with no warning, for the reason in F7 (read from the code, not run through mtools).

### F7. Annotation queries do not return inherited annotations

For `model Derived extends P.A.M; end Derived;`, `getAnnotationModifierValue(Derived, "__OpenModelica_simulationFlags", "s")` returns no value (`"euler"` for `P.A.M`): in `print(...)` the whole line comes out empty, and an assignment aborts the script, although the binary OMC builds for `Derived` runs with euler.

**mtools:** this has a visible effect. mtools reads the solver with such a query and passes it explicitly, so a model that only *inherits* `__OpenModelica_simulationFlags(s = "euler")` runs with `dassl`, in plain and in composed builds (reproduced for a plain build on `main`). **Workaround:** set `settings.solver`.

### F8. `sample()` instants accumulate rounding error

With `when sample(0, 0.1)`, the first instant at which `time >= 1.0` holds is `1.0999999999999999`: the eleventh instant is `0.9999999999999999`, not `1.0`. A period that is exact in binary, such as 0.125, is not affected. This is also the cause of E3.

### Smaller scripting quirks

- `setComponentModifierValue` on an **inherited** parameter returns `false` with an empty error string (reproduced). mtools builds wrapper classes instead.
- `r := getModelInstance(X);` for a missing class or a missing base class aborts the whole `.mos` script with exit code 1. `print(getModelInstance(X));` prints an empty string and goes on (reproduced).
- A script exits 0 when `loadFile` or `buildModel` fails, so the script must test the result itself (reproduced).
- `_init.xml` lists an enumeration parameter as `Integer`, without the type name (reproduced).
- Printing a concatenation that calls `getErrorString()` after a failed `buildModel` prints the error for a front-end failure (`x = y` with `y` undefined), but prints nothing for an internal failure such as F1. Reading the string once into a variable works in both cases (reproduced). #142 rewrote the comment in `script.py` as a style choice.

## 2. C runtime

### C1. `-overrideFile` drops a last line without a newline

`printf 'a=5\nb=7' > o.txt; ./M -overrideFile=o.txt` applies `a` and silently keeps the old `b`.

### C2. A `#` line in `-overrideFile`

A line starting with `#` aborts the run with `Invalid format for value of override flag: (null)`. Lines starting with `/` are skipped (recorded).

### C3. A failed nonlinear system mid-run still ends "successfully"

```modelica
model NL Real x(start = -0.5); equation x*exp(x) = -0.2 - time; end NL;
```

The log says `Solving non-linear system 8 failed at time=0.168`, then `The simulation finished successfully`, with exit code 0.

**mtools:** logs the assert lines of a successful run at WARNING.

### C4. A run killed by `-alarm` leaves an unreadable result

After `./M -alarm=1` the process dies by SIGALRM. The `.mat` file is large, but `readSimulationResultSize` returns 0.

### Behaviour that looks like a defect

`-override=stopTime=2` only warns `override variable name not found in model: stopTime` and is ignored. Since 1.26, experiment settings need their own flags (`-stopTime=`). Without `-abortSlowSimulation` a chattering model never ends.

## 3. Cpp runtime

[The OMC backend](omc-backend.md#targets) and discussion #111 list the user-visible differences from the C runtime, some of which are defects.

| ID | Reproduction | Observed | mtools |
|---|---|---|---|
| P1 | `./M.sh -I euler` (also `rk12`, `peer`, `RTEuler`) | exit 139 (SIGSEGV) | rejects every solver but `dassl`, `cvode`, `ida` |
| P2 | `./M.sh -H 0.1 -I dassl` | every internal step is written (from `1e-24`), not the 0.1 grid | logs a warning |
| P3 | `./M.sh -I dassl -A 1` (also `cvode`) on a long run (`der(x) = y; der(y) = -x;` with `StopTime = 1e9`, `Interval = 1e7`) | still running after 25 s (`cvode`) and 40 s (`dassl`), until killed from outside | enforces `settings.timeout` itself |
| P3 | `./M.sh -I ida -A 1` on the same run | runs to its end after 19 s, exit 0 | same |
| P4 | `assert(x < 1, "...", AssertionLevel.warning)` | exit 0, no output at all | cannot recover the warning |
| P5 | `x + a*y = 1; a*x + y = 0;` with `a` reaching 1 | exit 0, no message | documented limitation |
| P6 | `-P csv` | `0.1234567891234` is written as `0.123457` | reads `.mat` |
| P7 | `x*exp(x) = -1 - time` | exit 1, but the result has one row with `-nan` | raises `SimulationError` with a partial result |

The C runtime does enforce its time limit: `./M -alarm=1` on the same run ends after 1 s with SIGALRM (see C4).

Further quirks: an unknown command-line flag only warns and exits 0 (reproduced); `_init.xml` has no `DefaultExperiment`, so the experiment settings exist only in `M.sh` (reproduced); events are reported about 1e-6 s late (recorded, #52).

Which division-by-zero and singular-system cases fail on Cpp, and which exit 0 silently, is listed in [`docs/omc-backend.md`](omc-backend.md).

## 4. FMU export

### E1. Cpp FMU leaves an event indicator unwritten

```modelica
model Decay
  Real x(start = 1, fixed = true);
  Integer count(start = 0);
  Boolean positive;
equation
  der(x) = -x;
  positive = x > 0.5;
  when sample(0.25, 0.25) then count = pre(count) + 1; end when;
end Decay;
```

Exported with `--simCodeTarget=Cpp`, the FMU declares 2 event indicators (C target: 1) but writes only one. Under FMPy's CVODE it returns about 13 000 rows instead of 107, ends at `0.99999999928` instead of `1.0`, and the row count varies between runs. Full analysis: [discussion #108](https://github.com/phdorp/modelica-tools/discussions/108).

**mtools:** zeroes the indicator buffer before each call (`indicator_guard.py`).

### E2. Cpp FMU time events do not fire

For the same model, `count` ends at 0 under FMPy CVode and 3 under FMPy Euler; the C FMU gives 4.

**mtools:** logs a warning on every Cpp export.

### E3. "tout too close" with `sample()` events

Export `when sample(0.1, 0.1)` from the C target and run it with FMPy CVode in Model Exchange at output interval 0.02: `CVode error (code -27) ... tout too close to t0`. Intervals 0.1 and 0.05 work. The accumulated event time (F8) leaves a step smaller than CVODE accepts ([FMPy #882](https://github.com/CATIA-Systems/FMPy/issues/882) is the other half). Co-Simulation FMUs with embedded CVODE fail the same way (recorded). Details: [`docs/research/2026-11-11-cvode-tout-too-close.md`](research/2026-11-11-cvode-tout-too-close.md).

**mtools:** skips the refused steps in Model Exchange and adds a hint for Co-Simulation.

### E4 and E5. Libraries and resources (recorded)

From [`docs/research/2026-11-10-omc-fmu-export.md`](research/2026-11-10-omc-fmu-export.md):

- **E4:** a shared library in `Resources/Library` without a SONAME fails to link during export (`cannot find -llib...`), although `buildModel` works with it.
- **E5:** a data file whose URI is held in a `String` parameter is not copied into the FMU, with no warning. The FMU works until the package is moved.

The same research found that `fmuType` defaults to `me`, not `me_cs` as the User's Guide says. FMI 3.0 export is not supported (reproduced), and `fmuType="cs"` on Cpp yields a Model Exchange FMU with a warning (reproduced).

## 5. FMU import (`importFMU`, recorded)

From [`docs/research/2026-11-08-simulink-fmu-import-openmodelica.md`](research/2026-11-08-simulink-fmu-import-openmodelica.md), run on 2026-11-08. A quick re-run for this document stopped in initialization (`fmi2EnterInitializationMode: Illegal call sequence`), so none of these is re-verified, except that FMI 3.0 FMUs are still rejected. mtools does not use `importFMU`.

| ID | Defect | Upstream |
|---|---|---|
| I1 | An FMU variable named `time` shadows the built-in `time`; simulated time froze at 0 (FMI 1.0 CS) | [#13014](https://github.com/OpenModelica/OpenModelica/issues/13014) (closed 2026-11-14) |
| I2 | Parameters are written after `fmi2ExitInitializationMode` | [#12893](https://github.com/OpenModelica/OpenModelica/issues/12893) (closed 2026-11-15) |
| I3 | Enumeration literals with spaces are emitted unquoted, a parse error | related: [#10993](https://github.com/OpenModelica/OpenModelica/issues/10993) (closed 2026-11-10) |
| I4 | Discrete inputs are set in Continuous-Time Mode, which strict FMUs reject, and an input change triggers no event | related: [#10985](https://github.com/OpenModelica/OpenModelica/issues/10985) (closed 2026-10-09) |
| I5 | `nextEventTimeDefined` is ignored and FMU time events arrive late, as state events | related: [#13457](https://github.com/OpenModelica/OpenModelica/issues/13457) |

The upstream issues for I1 to I3 and I4's related issue were closed as completed after the research note was written. Which release carries the fixes, and whether 1.27.2 does, was not checked, so I1 to I4 may no longer apply to newer versions. #13457 is still open.

## Investigated and not OMC defects

- **Modifiers lost on redeclare under `constrainedby`** (#119, #122): conforms to MLS 3.6 §7.3.2. The old front end (`-d=-newInst`) is the one that deviates.
- **A local class shadows a chosen class of the same name:** correct name lookup; mtools writes names with a leading dot.
- **CVODE refusing a very small step in Model Exchange** ([FMPy #882](https://github.com/CATIA-Systems/FMPy/issues/882)): an FMPy defect, although F8 triggers it in E3.
