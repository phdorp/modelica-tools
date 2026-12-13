# 5. Class choices checked in the inspection

## Status

accepted 2026-12-13

## Context

ADR 0004 adds an inspection that resolves every slot of a composition with `getModelInstance` before the build. OMC 1.27.2 reports a missing slot path, a non-replaceable component and a missing class only at translation, in messages that name the generated wrapper. It silently accepts redeclaring a `final` element or a non-replaceable class (against MLS §7.3.3), and a chosen class of the wrong kind, such as a package in a component slot ([#121](https://github.com/phdorp/modelica-tools/issues/121), [#126](https://github.com/phdorp/modelica-tools/issues/126)). In a sweep, many compositions of one model can fail, and the error must tell which one did.

## Decision

We will check every class choice in the inspection: the slot path resolves, the slot is replaceable and not `final`, and the chosen class exists. All failing choices are reported together in one `ConfigError`, each by its config path `build.class_choices.<path>`. A stale nested choice names the parent's chosen class and how to remove it, with the slot's `build/slot/<name>` group when the active Hydra store registers that path. We will not check whether a chosen class fits the slot's kind or `constrainedby` interface; the docs state this as an OMC limitation. Every error from a build with class choices names its class choices in the header. OMC's diagnostics are shown unchanged.

## Consequences

- A bad class choice fails before translation, by config path, including the cases OMC accepts.
- A partial chosen class and equation mismatches still fail at translation as a `TranslationError`.
- A chosen class of the wrong kind, or one that does not fit `constrainedby`, can build a wrong model without an error. The spec records it as a risk.
- Error headers of a composed build get longer. OMC's text can still name `<model>_mtools_composition`.
- ADR 0003's consequence that a stale nested choice "fails at translation" no longer holds: it fails in the inspection. ADR 0003's decision is unchanged.

## Links

Extends ADR-0004
