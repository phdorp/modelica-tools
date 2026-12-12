# Modifiers that carry over to a redeclared element

Date: 2026-12-12
Source: [Modelica Language Specification 3.6, chapter 7](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html)
(section anchors linked below). Cross-checked against the current development draft
([master](https://specification.modelica.org/master/inheritance-modification-and-redeclaration.html)).
Observed with OpenModelica 1.27.2 (`omc --version`), new frontend (default) and old frontend (`-d=-newInst`).
Ticket: [#122](https://github.com/phdorp/modelica-tools/issues/122). Origin: [#119](https://github.com/phdorp/modelica-tools/issues/119). Map: [#120](https://github.com/phdorp/modelica-tools/issues/120).

## Question

Which modifiers of a `replaceable` declaration does the spec carry over to a later redeclaration:
the modifiers on the declaration itself, or those on its `constrainedby` clause, with and without a
constraining clause? Does OMC 1.27.2 conform on the #119 reproducer?

## Answer

- **With a `constrainedby` clause**, only the modifiers on the constraining clause carry over to a
  redeclaration. Modifiers written on the declaration (`replaceable KinBase kinematics(vel_min = vel_min) constrainedby KinBase`)
  configure the default class only. A redeclaration replaces the declaration, and its modifiers go with it.
- **Without a `constrainedby` clause**, the declaration's type becomes the constraining type, and its
  modifiers become the constraining-type modifiers. They therefore carry over to every redeclaration.
- **Verdict: OMC 1.27.2's new frontend conforms.** Dropping `kinematics(vel_min = vel_min)` once a
  `constrainedby` clause is present is what the spec requires. The old frontend (`-d=-newInst`)
  keeps the declaration modifier, which **does not conform**. On a clash it even lets the declaration
  modifier beat the constraining-clause modifier after a redeclare (case B below).
- **Where to write a binding that must survive a class choice:** on the `constrainedby` clause, for
  example `replaceable KinBase kinematics constrainedby KinBase(vel_min = vel_min);`.

## Specification text

### 7.3.2 Constraining Type: the rule

[§7.3.2](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html#constraining-type):

> In a replaceable declaration the optional constraining-clause defines a constraining type.
> Any modifications following the constraining type name are applied both for the purpose of defining
> the actual constraining type and they are automatically applied in the declaration and in any
> subsequent redeclaration.
> The precedence order is that declaration modifiers override constraining type modifiers.
>
> If the constraining-clause is not present in the original declaration (i.e., the non-redeclared declaration):
>
> - The type of the declaration is also used as a constraining type.
> - The modifiers for subsequent redeclarations and constraining type are the modifiers on the
>   component or short-class-definition if that is used in the original declaration, otherwise empty.

Further down in the same section:

> In an element-redeclaration of a replaceable element the modifiers of the replaced constraining type
> are merged to both the new declaration and to the new constraining type, using the normal rules where
> outer modifiers override inner modifiers.

So the modifiers that reach a redeclaration are *the modifiers of the constraining type*:

| Original declaration | Constraining-type modifiers (carried to every redeclaration) | Declaration modifiers (default class only) |
|---|---|---|
| `replaceable A a(m1) constrainedby C(m2)` | `m2` | `m1`, overriding `m2` while `A` is in use |
| `replaceable A a(m1)` | `m1` (the constraining type is `A`) | — (they *are* the constraining-type modifiers) |

The spec states the "declaration modifiers" carry-over only for the second row. For the first row it
names only the constraining clause's modifiers. Nothing in §7.3.2 carries `m1` into a redeclaration.

The development draft rewords the no-clause bullet without changing its meaning:
"If modifiers are present in the original declaration, they also become modifiers on the constraining type."
([master §7.3.2](https://specification.modelica.org/master/inheritance-modification-and-redeclaration.html#constraining-type)).
Together with the element-redeclaration sentence above, this gives the same result.

### 7.3.2 examples

The spec's own examples cover both rows
([§7.3.2](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html#constraining-type)):

- Without a constraining clause, `class C replaceable A a(x = 1); end C;` with
  `extends C(redeclare B a(y = 2))` "is equivalent to defining D as `B a(x = 1, y = 2);`". The declaration
  modifier `x = 1` survives.
- With a constraining clause, `replaceable SineSource source constrainedby MO(final n=5);` redeclared
  as `redeclare Trapezoidal source` gives `// source.n=5`. The constraining-clause modifier survives.
- `Circuit3` shows that a modifier written in an intermediate redeclaration (`ThermoResistor(T0 = 300)`)
  is not inherited by the next redeclaration: "The T0 modification is not applied because it did not
  appear in the original declaration".

### 7.3 Redeclaration: what is inherited from the original declaration

[§7.3](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html#redeclaration)
lists the parts of the original declaration that a redeclaration inherits:

> In redeclarations some parts of the original declaration is automatically inherited by the new declaration. […]
> The inheritance only applies to the declaration itself and not to elements of the declaration.
>
> The general rule is that if no prefix within one of the following groups is present in the new
> declaration the old prefixes of that kind are preserved.

The groups are `public`/`protected`, `inner`/`outer`, "constraining type according to rules in section 7.3.2",
and for components `flow`/`stream`, variability, causality and array dimensions. Modifiers on the declaration
are not in the list. They reach the new declaration only as constraining-type modifiers, and the rules in §7.3.2
decide which those are. The opening sentence of §7.3 frames this: a redeclare "replaces the declaration of a
local class or component with another declaration."

### 7.2 Modifications: precedence when they merge

[§7.2.3](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html#merging-of-modifications):
"Merging of modifiers means that outer modifiers override inner modifiers." When modifiers merge into the
redeclared element, a modifier written on the redeclare clause (outer) overrides an inherited constraining-type
modifier (inner), unless that one is `final` ([§7.2.6](https://specification.modelica.org/maint/3.6/inheritance-modification-and-redeclaration.html#final-element-modification-prevention)).

## OMC 1.27.2 observations

Models: the #119 reproducer plus variants. `KinBase` is `partial` in `Repro` and non-partial in `Repro2`, so the
un-redeclared default can be instantiated too. Each was checked with
`loadFile(...); print(instantiateModel(...)); print(getErrorString());`, run as
`omc run.mos` and `omc -d=-newInst run.mos`. The modification on the outer component is always `v(vel_min = 7, …)`.

| Case | Declaration in vehicle | Use | Spec expects `kinematics.vel_min` | New frontend | `-d=-newInst` |
|---|---|---|---|---|---|
| C (#119) | `replaceable KinBase kinematics(vel_min = vel_min) constrainedby KinBase` | `redeclare KinFlat kinematics` | `0` (declaration modifier not carried) | `0.0` ✅ | `v.vel_min` ❌ |
| C0 | same, `KinBase` non-partial | no redeclare | `v.vel_min` | `v.vel_min` ✅ | `v.vel_min` ✅ |
| E | same, via `extends VehicleC(vel_min = 7, redeclare KinFlat kinematics)` | redeclare in extends | `0` | `0.0` ✅ | `vel_min` ❌ |
| U | `replaceable KinBase kinematics(vel_min = vel_min)` | `redeclare KinFlat kinematics` | `v.vel_min` | `v.vel_min` ✅ | `v.vel_min` ✅ |
| K | `replaceable KinBase kinematics constrainedby KinBase(vel_min = vel_min)` | `redeclare KinFlat kinematics` | `v.vel_min` | `v.vel_min` ✅ | `v.vel_min` ✅ |
| B0 | `replaceable KinBase kinematics(vel_min = 1) constrainedby KinBase(vel_min = 2)` | no redeclare | `1` (declaration overrides constraint) | `1.0` ✅ | `1.0` ✅ |
| B | same | `redeclare KinFlat kinematics` | `2` | `2.0` ✅ | `1.0` ❌ |
| R | as C | `redeclare KinFlat kinematics(vel_min = v.vel_min)` | `v.vel_min` | `v.vel_min` ✅ | `7.0` ✅ (prints "Unhandled element redeclare (we keep it as it is!)") |

Class redeclarations (`replaceable model K = KinBase(vel_min = vel_min) constrainedby KinBase; K k;`, and the
no-clause and on-clause variants, used as `v(vel_min = 7, redeclare model K = KinFlat)`) behave the same way on the new
frontend: `v.k.vel_min = 0.0` with the binding on the declaration, `v.k.vel_min = v.vel_min` without a clause or with
the binding on the clause. The old frontend flattens all three to the self-referential `v.k.vel_min = v.k.vel_min`.

The new frontend matches the spec in every case. The old frontend treats declaration modifiers as if they
always belonged to the constraining type. That is right without a clause (U) and wrong with one (C, E, B).

## Related OpenModelica reports

- [OpenModelica#7457](https://github.com/OpenModelica/OpenModelica/issues/7457) "Porting constrainedby modifiers
  from the original definition through the redeclare chain does not work" (closed 2021-12-07). A commenter
  (ThermoFluidStream) reports that constraining-clause modifiers did not reach a redeclared model. They also
  expected modifiers "from the original model (not the constraining model)" to be handed down. The OMC developers
  answered only the TransiEnt flattening part and did not endorse that second expectation.
- [OpenModelica PR #8249](https://github.com/OpenModelica/OpenModelica/pull/8249) "Redeclare improvements"
  (merged 2021-11-30): "Improve the handling of constraining class modifiers for both components and classes",
  fixing [#8092](https://github.com/OpenModelica/OpenModelica/issues/8092) (Buildings: short-class modifier without
  a constraining clause not carried to the redeclared class, the spec's no-clause case). This appears to be where the
  new frontend's current behaviour comes from (inferred from the PR text; NF source not read).
- [OpenModelica#8293](https://github.com/OpenModelica/OpenModelica/issues/8293) (closed): merge order of redeclare
  modifiers on derived classes after #8249, fixed in #8298.
- [OpenModelica#12957](https://github.com/OpenModelica/OpenModelica/issues/12957) "The NF accepts subtyping
  violations" (open): the separate interface-conformance gap from #119, not modifier carry-over.

No open OpenModelica issue reports the new frontend's handling of declaration modifiers under `constrainedby` as a bug.
GitHub issue searches for "constrainedby modifier", "redeclare modifier" and "constrainedby" found none.

## Guidance for model authors

1. **A binding every class choice must receive goes on the `constrainedby` clause:**
   `replaceable KinBase kinematics constrainedby KinBase(vel_min = vel_min);`. It applies to the default class
   and to every redeclaration (case K). The parameter must exist in the constraining type.
2. **Declaration modifiers on a constrained declaration configure the default class only** (case C0). Use them
   for settings that only make sense for that class (for example, parameters that only the default class has).
   Expect them to disappear when another class is chosen.
3. **Without `constrainedby`, declaration modifiers do carry over** (case U), but the declared type becomes the
   constraint. Every choice must then be a subtype of the default class. This suits a partial base as the default.
4. **A redeclaration may override a carried binding** by writing its own modifier (outer beats inner, §7.2.3),
   unless the constraining-clause modifier is `final`. Add `final` when a choice must not change the binding.
5. **A parameter that exists only in the chosen class** cannot go on the constraining clause. It has to be set on
   the redeclare (case R) or on the composed model's instance afterwards. For mtools ([#120](https://github.com/phdorp/modelica-tools/issues/120)),
   which never puts parameters on the redeclare clause, that means bindings shared by all choices belong on
   `constrainedby` in the model. Child-only parameters are set as ordinary parameters of the composed build.
6. **Do not rely on `-d=-newInst`** to keep declaration modifiers. That behaviour does not conform to the spec
   and differs from the default frontend.

## Not checked

- The OMC new-frontend source (`NFInst`/`NFModifier`) was not read. The conformance verdict rests on spec text and
  observed flattening, not on the implementation.
- Other tools (Dymola, OpenModelica 1.28) were not run.

## Appendix: models

Component cases (C, U, K, R; `KinBase` partial as in #119; B uses the same pattern):

```modelica
package Repro
  partial model KinBase
    parameter Real vel_min = 0;
    Real x;
  end KinBase;
  model KinFlat
    extends KinBase;
  equation
    der(x) = -vel_min;
  end KinFlat;
  model VehicleC parameter Real vel_min = 3;
    replaceable KinBase kinematics(vel_min = vel_min) constrainedby KinBase; end VehicleC;
  model VehicleU parameter Real vel_min = 3;
    replaceable KinBase kinematics(vel_min = vel_min); end VehicleU;
  model VehicleK parameter Real vel_min = 3;
    replaceable KinBase kinematics constrainedby KinBase(vel_min = vel_min); end VehicleK;
  model VehicleB
    replaceable KinBase kinematics(vel_min = 1) constrainedby KinBase(vel_min = 2); end VehicleB;
  model ProbeC VehicleC v(vel_min = 7, redeclare KinFlat kinematics); end ProbeC;
  model ProbeU VehicleU v(vel_min = 7, redeclare KinFlat kinematics); end ProbeU;
  model ProbeK VehicleK v(vel_min = 7, redeclare KinFlat kinematics); end ProbeK;
  model ProbeB VehicleB v(redeclare KinFlat kinematics); end ProbeB;
  model ProbeR VehicleC v(vel_min = 7, redeclare KinFlat kinematics(vel_min = v.vel_min)); end ProbeR;
end Repro;
```

C0, B0 and E use a non-partial `model KinBase parameter Real vel_min = 0; end KinBase;` with
`VehicleC v(vel_min = 7)`, `VehicleB v` and `extends VehicleC(vel_min = 7, redeclare KinFlat kinematics)`.
