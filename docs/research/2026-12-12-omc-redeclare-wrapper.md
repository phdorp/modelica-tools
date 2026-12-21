# OMC 1.27.2: redeclare modifiers in a generated build wrapper

> Status (2026-12-20): written before the feature landed. mtools now checks for final and non-replaceable slots itself ([#146](https://github.com/phdorp/modelica-tools/pull/146)), as the last bullet of "Consequences for the feature" advises.

Date: 2026-12-12
Ticket: [#121](https://github.com/phdorp/modelica-tools/issues/121) (map [#120](https://github.com/phdorp/modelica-tools/issues/120), origin [#119](https://github.com/phdorp/modelica-tools/issues/119))
Observed with: OpenModelica 1.27.2, default new frontend, C target, Linux.
Fixtures: [`2026-12-12-omc-redeclare-wrapper/`](2026-12-12-omc-redeclare-wrapper/):
`R.mo` (main fixture), `F.mo` (`final` cases), `probe.mos` (all 32 wrapper cases),
`runtime.mos` + `override.txt` (C build, `_init.xml`, `-overrideFile`).

## Question

What does OMC 1.27.2 do when the wrapper mtools generates for a build,
`model <variant> extends <model>(<modifiers>)`, carries redeclare modifiers?
What does the resulting `_init.xml` contain?

## Method

Every claim below comes from running `omc` on the fixtures, unless it is marked otherwise. Each case loads the sources,
then defines the wrapper with `loadString(...)` after them, as `build_script` does
(`src/mtools/internal/omc/script.py`). It then calls `instantiateModel`.
To find the stage of each error, the failing cases were also run through the same sequence as the build script:
`loadString`, `getSimulationOptions`, `buildModel`.
Reproduce with `cd 2026-12-12-omc-redeclare-wrapper && omc probe.mos`; the cases print in the order of the table numbers below.

Fixture outline (`R.mo`): `Top` has `A a`. `A` contains:

| Element in `A` | Purpose |
|---|---|
| `replaceable C1 c(k = kA) constrainedby CBase` | component slot with `constrainedby` and a declaration modifier |
| `replaceable C1 u(k = kA)` | the same, without `constrainedby` |
| `replaceable model M = C1 constrainedby CBase; M m;` | class slot |
| `replaceable package P = PA constrainedby PBase; Real z = P.factor;` | package slot (`Medium` style) |
| `C1 fixedC` | non-replaceable component |
| `model NR = C1; NR nr;` | non-replaceable class |
| `final replaceable C1 fin` | `final` component |

Choices: `C2` adds `parameter Real onlyC2` and a nested slot `replaceable FilterA filter constrainedby FilterBase`.
`FilterB` adds `parameter Real gain`. `C3` adds `parameter Integer n` used as an array size.
`F.mo` makes an element `final` in three ways: an outer `redeclare final`, a `final c` modifier, and a `final replaceable model`.

## Findings

### 1. Syntax: nested paths

| # | Wrapper modifiers | Result |
|---|---|---|
| 1 | `a(redeclare R.C2 c)` | OK: `a.c.onlyC2`, `a.c.filter.*` appear |
| 2 | `redeclare R.C2 a.c` | **Parse error** in `loadString`: `Error: Missing token: ')'` |
| 3 | `a(redeclare model M = R.C2)` | OK: `a.m.onlyC2` appears |
| 4 | `redeclare model a.M = R.C2` | **Parse error**: `Error: No viable alternative near token: =` |
| 5 | `a(redeclare package P = R.PB)` | OK: `a.z = 10.0` (was `1.0`) |
| 6 | `a(redeclare R.C2 c(redeclare R.FilterB filter))` | OK: nested slot, `a.c.filter.gain` appears |
| 7 | `a(redeclare model M = R.C2(redeclare R.FilterB filter(gain = 3)))` | OK: `a.m.filter.gain = 3.0` |

- A redeclare must be written as nested modifications: `a(redeclare …)`, `a(b(redeclare …))`. The dotted form
  `redeclare X a.c` is invalid Modelica syntax, so `loadString` rejects it. mtools would report this
  at `Stage.LOAD_SOURCES` (exit 14), not as a translation error. The modifier grammar allows a dotted
  `name` only on a plain modification, not after `redeclare`. (Not checked against the spec grammar; the parser behaviour was observed.)
- A redeclare in a nested slot is written inside the parent's redeclare clause. This works for component, `model` and
  `package` slots, and for a class choice that itself carries a nested component redeclare (case 7).
- Several slots in the same component combine in one modification without trouble:
  `a(redeclare R.C2 c, redeclare model M = R.C3, redeclare package P = R.PB)` builds (see `runtime.mos`).
- Two separate modifications of the same parent are merged without error: `a(redeclare R.C2 c), a(kA = 7)`
  flattens to `a.kA = 7.0` plus the redeclare. Section 2 explains why this differs from `a.c.k`.

### 2. Redeclare plus value modifiers on the same component

| # | Wrapper modifiers | Result |
|---|---|---|
| 9 | `a(redeclare R.C2 c(k = 3, onlyC2 = 9))` | OK: `a.c.k = 3.0`, `a.c.onlyC2 = 9.0` (`c` has `constrainedby`) |
| 10 | `a(redeclare R.C2 u(k = 3, onlyC2 = 9))` | OK: same values (`u` has no `constrainedby`) |
| 11 | `a(redeclare R.C2 c, c.k = 3)` | `Error: Duplicate modification of element c on extends R.Top.` |
| 12 | `a(redeclare R.C2 c, c(k = 3))` | same `Duplicate modification` error |
| 13 | `a(redeclare R.C2 c), a.c.k = 3` | `Error: Duplicate modification of element a.c on extends R.Top.` |
| 14 | `a.c.k = 3, a(redeclare R.C2 c)` | same error; the order does not matter |
| 15 | `a(redeclare R.C2 u), a.u.k = 3` | same error without `constrainedby` |
| 16 | `a(redeclare R.C2 c(redeclare R.FilterB filter, filter.T = 3))` | `Error: Duplicate modification of element filter on component c.` |
| 17 | `a(redeclare R.C2 c(redeclare R.FilterB filter(T = 3), k = 2))` | OK |
| 18 | `a(redeclare R.C2 c), a.kA = 7` | OK: the value targets a sibling of the redeclared element |
| 19 | `a(redeclare model M = R.C2), a.m.onlyC2 = 9` | OK: `a.m` is a component of type `M`, not the redeclared element |

- **A value modifier on a redeclared element, or on anything below it, must go inside that element's redeclare
  clause.** Any other modification of the same element in the same wrapper, dotted or nested, is a
  `Duplicate modification` error. The error is raised at translation (`buildModel` → `Stage.TRANSLATE`), not by
  `loadString`. mtools today writes build values as flat dotted `name=value` modifiers
  (`build_script`, `", ".join(f"{name}={value}" …)`). Mixing those with a redeclare of a prefix of `name` therefore fails.
  The error is preceded by a `[<interactive>:…] Notification: From here:` line that points at the other modification.
- **Neither form is dropped under `constrainedby`**: cases 9 and 10 give identical values. What `constrainedby` drops is
  the *declaration* modifier in the model, not a modifier in the wrapper.
  Case 1 flattens `a.c.k = 1.0`, losing `c(k = kA)` from `A`. Case 8, `a(redeclare R.C2 u)`, keeps `a.u.k = a.kA`.
  This is the #119 reproducer, confirmed in the wrapper setting. `-d=-newInst` was not re-run for it here; #119 reports that the old frontend keeps the modifier.
- **A two-level wrapper avoids the collision.** `model V0 extends R.Top(a(redeclare R.C2 c)); end V0;` followed by
  `model V extends V0(a.c.k = 3, a.c.onlyC2 = 9); end V;` flattens to `a.c.k = 3.0`, `a.c.onlyC2 = 9.0`, even
  though `c` has `constrainedby`. The same holds for nested slots: `V0` with `a(redeclare R.C2 c(redeclare R.FilterB filter))`
  and `V extends V0(a.c.filter.gain = 3, a.c.k = 3)` gives both values. The composed class can therefore be
  one generated class and the ADR 0001 variant a second `extends` on top of it, with dotted values unchanged.
  (Run with ad-hoc `loadString` calls; the same pattern is in `runtime.mos` as `V2`.)

### 3. `_init.xml` and run-time changes on the composed build

`runtime.mos` builds `V extends R.Top(a(redeclare R.C2 c(redeclare R.FilterB filter), redeclare model M = R.C3,
redeclare package P = R.PB))` for the C target. It also builds `V2 extends V(a.m.n = 4)`. Excerpt of `V_init.xml`:

| name | variability | causality | isValueChangeable | start |
|---|---|---|---|---|
| `a.c.onlyC2` | parameter | parameter | true | 5.0 |
| `a.c.filter.gain` | parameter | parameter | true | 2.0 |
| `a.c.filter.T` | parameter | parameter | true | 1.0 |
| `a.c.k` | parameter | parameter | true | 1.0 |
| `a.m.k` | parameter | parameter | true | 1.0 |
| `a.m.n` | parameter | calculatedParameter | **false** | 2 |

- Parameters that exist only in the chosen class, or only in a nested chosen class, appear under their
  instance path (`a.c.onlyC2`, `a.c.filter.gain`), as ordinary changeable parameters.
- `-overrideFile` with `a.c.onlyC2=9` and `a.c.filter.gain=3` takes effect. At t = 1 the run gives
  `a.c.filter.y = 1.8964` and `a.c.x = 6.8497`; the default run gives `1.2642` and `4.0570`. Both match the analytic
  solution `y = g(1−e⁻ᵗ)`, `x = e⁻ᵗ + c(1−e⁻ᵗ) + g(1−e⁻ᵗ−t·e⁻ᵗ)` for (c, g) = (9, 3) and (5, 2).
- The array size `n` in the chosen class `C3` is reported as fixed (`isValueChangeable="false"`,
  `causality="calculatedParameter"`). This is the same signal `variants.py` already uses
  (`variability == "parameter" and not changeable`). Overriding it at run time logs
  `It is not possible to override the following quantity: a.m.n` / `It seems to be structural, final, protected or
  evaluated or has a non-constant binding.` and the run still exits 0.
- The variant on top works: `V2_init.xml` has `a.m.n` start `4` and `a.m.v[1..4]`. ADR 0001's "plain build first,
  then a variant for fixed values" therefore carries over unchanged once the composed class is the base.

### 4. Errors

All the cases below pass `loadString` and `getSimulationOptions` without any error; `getSimulationOptions` returns its
defaults. The error surfaces in `buildModel`, so mtools reports it as `Stage.TRANSLATE` (exit 17).
Each message is prefixed with `[<interactive>:1:<col>-1:<col>:writable] Error:` and points into the wrapper string.

| # | Case | Wrapper modifiers | OMC message |
|---|---|---|---|
| 20 | path missing (leaf) | `a(redeclare R.C2 nope)` | `Modified element nope not found in class A.` |
| 21 | path missing (prefix) | `b(redeclare R.C2 c)` | `Modified element b not found in class Top.` |
| 22 | class slot missing | `a(redeclare model Nope = R.C2)` | `Modified element Nope not found in class A.` |
| 23 | component not replaceable | `a(redeclare R.C2 fixedC)` | `Redeclaration with a new type requires 'fixedC' to be replaceable.` |
| 32 | `final`, not replaceable | `F.TopF(b(redeclare R.C2 fc))` | same `requires 'fc' to be replaceable` message |
| 24 | class missing (component) | `a(redeclare R.Nope c)` | `Class R.Nope not found in scope V24.` |
| 25 | class missing (`model`) | `a(redeclare model M = R.Nope)` | `Base class R.Nope not found in scope V25.` |
| 26 | class missing (`package`) | `a(redeclare package P = R.Nope)` | `Base class R.Nope not found in scope V26.` plus a follow-on `[R.mo:62…] Error: Variable P.factor not found in scope A.` |
| 2, 4 | dotted redeclare path | see section 1 | parse error in `loadString` → `Stage.LOAD_SOURCES` |

**Accepted silently, with no error or warning, by both the new frontend and `-d=-newInst`:**

| # | Case | Wrapper modifiers | What OMC builds |
|---|---|---|---|
| 27 | non-replaceable class | `a(redeclare model NR = R.C2)` (`model NR = C1;`) | `a.nr` is a `C2` (`a.nr.onlyC2` present) |
| 28 | `final replaceable` component | `a(redeclare R.C2 fin)` | `a.fin` is a `C2`; the `final` prefix on its parameters is gone |
| 29 | made final by an outer `redeclare final` | `F.TopF(b(redeclare R.C2 c))` | `b.c` is a `C2` |
| 30 | made final by a `final c` modifier | `F.TopF2(b(redeclare R.C2 c))` | `b.c` is a `C2` |
| 31 | `final replaceable model` | `F.TopF(b(redeclare model FM = R.C2))` | `b.fm` is a `C2` |

`checkModel` also reports success for cases 27 and 28. The only `final` case OMC rejects is one that is not replaceable
(case 32), and then only because it is not replaceable. Case 27 also shows that OMC does not check whether a class is replaceable for
class redeclares at all, while it does for components (case 23). See [Spec reference](#spec-reference) for what the language says.

## Consequences for the feature (#120)

- Generate redeclares as nested modifications, grouping the choices by path prefix: `a(redeclare C2 c(redeclare FilterB filter), redeclare model M = C3)`.
  A config path such as `a.c.filter` must be turned into nesting. It cannot be emitted as `redeclare X a.c.filter`.
- Do not put value modifiers into the same wrapper as a redeclare of their prefix. Use two classes, the composition first and then
  `model <variant> extends <composition>(<values>)`. This keeps the flat `name=value` form in `build_script`, and
  "never carry parameters on the redeclare clause" costs nothing.
- Chosen-class parameters show up in `_init.xml` by instance path. They need no special handling for
  run-time overrides or for build variants.
- mtools cannot rely on OMC to reject redeclares of non-replaceable classes or of `final` elements.
  If those must fail, mtools has to check them itself, for example by reading `isReplaceable` / `isFinal`-style
  information from the OMC API. (That API was not investigated here.) Missing paths, missing classes and non-replaceable components fail at
  translation with clear messages.

## Spec reference

Source: [Modelica Language Specification 3.6, chapter 7](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html), read 2026-12-12.

- **Declaration modifier lost under `constrainedby` (finding 2): consistent with the spec.**
  [§7.3.2](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html#constraining-type)
  covers the case with no constraining clause: the constraining modifiers are "the modifiers on the component or short-class-definition if that is used in
  the original declaration". With a constraining clause, its own modifiers are "automatically applied in the declaration
  and in any subsequent redeclaration". The spec does not say outright that the declaration's own modifiers are lost
  then. That is an inference from these two rules, so OMC 1.27.2's new frontend matches the spec here,
  and the old frontend, which keeps `k = kA`, does not. The same section's `NonlinearResistor` example says a
  redeclare's own modifier "is not applied because it did not appear in the original declaration", so modifiers on
  a redeclare are not carried into later redeclares either.
- **Duplicate modification (finding 2): consistent with the spec.**
  [§7.2.4](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html#single-modification):
  "Two arguments of a modification shall not modify the same element", and "qualified names starting with the same
  identifier are merged into one modifier". By that merging, `a(redeclare C2 c), a.c.k = 3` becomes
  `a(redeclare C2 c, c.k = 3)`, which modifies `c` twice. The spec does not spell out this case; the reading is mine.
  The spec's own example `extends C(redeclare B a(y = 2))` puts the values inside the redeclare clause.
- **Non-replaceable class and `final` (finding 4): OMC is wrong.**
  [§7.3.3](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html#restrictions-on-redeclarations):
  "Only classes and components declared as replaceable can be redeclared with a new type" and "An element declared as
  final shall not be modified, and thus not redeclared". [§7.2.6](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html#final-element-modification-prevention)
  says a final element "cannot be modified by a modification or by a redeclaration".
  Cases 27–31 should therefore be errors. OMC 1.27.2 accepts them under both frontends.
- Dotted redeclare paths (cases 2, 4): the parser rejects them. I did not check the grammar in the spec's Appendix A
  (the `element-redeclaration` rule) directly.

## Not checked

- Cpp target and FMU export of a composed build (only C was built).
- Redeclares inside `extends` clauses of the user's model (`extends Base(redeclare …)`); only wrapper-level
  redeclares into components were tested.
- Arrays of components with a redeclare (`A a[2](redeclare C2 c)`), and `each`.
- OMC API calls that report replaceability or finality.
