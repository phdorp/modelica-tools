# 4. Compositions in the build pipeline

## Status

accepted 2026-12-13

## Context

ADR 0003 puts class choices in `build.class_choices` as slot paths mapped to class names, without the slot's kind. To write a redeclare, mtools must know whether a slot is a component (`redeclare C x`) or a replaceable class (`redeclare model M = C`, `redeclare package P = C`), and a chosen model can fill either. OMC 1.27.2 accepts redeclares only as nested modifications, and a value at or below a redeclared element must go inside its clause or in a second wrapper layer ([#121](https://github.com/phdorp/modelica-tools/issues/121)). ADR 0001 builds variants on top of a plain build whose `_init.xml` tells which requested parameters are fixed. A composition is part of the build config, so two compositions must never share a build.

## Decision

We will build a composition as a generated wrapper, `model <model>_mtools_composition extends <model>(<redeclare tree>)`, with the choices grouped by path into one nested modifier. The composed build takes the place of ADR 0001's plain build. A variant is a second wrapper that extends the composition wrapper with the build-time modifiers, written in the same build script. On a cache miss, mtools first runs an inspection OMC process: it loads the sources, calls `getModelInstance` on the model and on each chosen class, and resolves each slot's kind and restriction from the result. `BuildConfig` carries `class_choices`, and the cache key includes them. A build without class choices is made as today.

## Consequences

- Two compositions never share a cache entry. A cache hit needs no inspection.
- A cache miss with class choices costs one extra OMC process (about 3 s for `Modelica.Fluid.Examples.HeatingSystem`: loading the MSL plus `getModelInstance`).
- The inspection is where mtools can check a choice before building (the path exists, the element is replaceable). [Who validates a class choice, and how is a bad one reported?](https://github.com/phdorp/modelica-tools/issues/126) decides what it checks and how it reports.
- The cache key gains a field, so every existing cache entry rebuilds once.
- Results, logs and errors keep naming the user's model, not the wrapper.
- ADR 0001 keeps its decision. Its plain build is now the composed build.

## Links

Extends ADR-0001
Extended by ADR-0005
Implemented by #132
Amended by #132 (2026-12-13): a path through a class OMC only names costs further inspection processes
Amended by #139 (2026-12-14): the build script of a variant without class choices now reads the compiler-options annotation of the model itself
Amended by #132 (2026-12-15): a plain build of a model named through inheritance, which OMC can't translate, is retried as the composition wrapper with no redeclarations
Amended by #132 (2026-12-15): a path whose last element is missing costs a further inspection process, which tells a class that isn't replaceable from no element at all
