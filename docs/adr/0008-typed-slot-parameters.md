# 8. Require typed references for slot parameters

## Status

accepted 2026-12-22

## Context

[ADR 0006](0006-slot-options-carry-parameter-defaults.md) lets a slot option carry a parameter dataclass and requires the receiving field to use `Any`. This lets model authors register payloads from unrelated parameter families without a mypy error. A concrete subclass default in the receiving field also prevents Hydra from merging a sibling payload, even when the field's annotation names their common base.

## Decision

We will require `SlotRef(path, ParameterType)` to register slot options with parameter payloads. Each eligible receiving field must declare that exact dataclass type and default to an instance of the exact type. An option can supply an instance of the base type or a subclass. The registry checks eligible receiving fields in settings, experiments and parent slot options before exposing them to Hydra. String paths register class choices without payloads.

## Consequences

- Mypy can identify unrelated payloads at registration. Hydra can compose sibling options over a base default, with concrete defaults supplied by the selected option.
- Model authors who registered payloads with string paths must provide a `SlotRef` and an exact base annotation and default.
- Typed slots use ADR 0003's Hydra group conventions and ADR 0007's sweep semantics. Their payloads merge after settings, with parent slots before child slots.

## Links

Partly supersedes ADR-0006: the slot parameter receiving-field rule
