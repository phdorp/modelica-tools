# Nested parameter options for issue #163

The [issue](https://github.com/phdorp/modelica-tools/issues/163) and [ADR 0010](../adr/0010-parameter-config-types.md) define the change. This revision replaces both earlier storage strategies. Experiment support for unlisted groups is a separate change.

## Acceptance criteria

- Both group registration methods accept a plain dataclass instance for a nested parameter. A factory supplies its default without selection. A typed `MISSING` field accepts the same option. Outer options may be types or instances.
- For an explicit target config class, adapt a `MISSING` field annotated directly with an importable parameter dataclass so a group can fill it or a field below it. Preserve filled fields. Test that an independently generated default can reject a plain option even when both use the same parameter dataclass.
- Selecting a subclass over a base default preserves the subclass and its fields. Validate constructor keyword compatibility at registration, naming the argument if a subclass removes it. A failed slot payload conversion must allow a corrected registration to retry. A CLI override reaches the selected object and its computed values. Without a selection the same override reaches the default, even with an unused subclass or a different outer option with a missing field.
- Registration order, earlier composition and publication to Hydra do not change these results. Adding another option must not queue existing options for publication again.
- Nested groups compose from outer to inner. Test frozen and derived values, sequences, containers of dataclasses, optional parents, inline settings and experiments overriding listed groups. Typed slots check the registered snapshot, including parent slot payloads. They retain the exact annotation and default checks in [ADR 0008](../adr/0008-typed-slot-parameters.md).
- Settings classes and instances with a post-init hook receive instantiated parameters after overrides, whether supplied inline or through a settings group. The hook can compute its own and inherited `init=False` fields with or without defaults. Apply the same constructor keyword checks to settings and parameters. Required constructor fields on a settings class stay missing until supplied by an override.
- Composed parameter nodes expose `_target_`. Checks of user parameter values should use the instantiated dataclass. Overrides of unknown arguments still raise a config error naming the path.

## Scope and verification

Restrict conversion to registry-managed parameters. Use importable dataclasses with constructor fields for configurable blocks. Arbitrary external Hydra schemas, recursive schemas, and replacing a subclass default with a sibling are outside this change. Preserve explicit target mappings. Exercise registration, composition, instantiation, Hydra publication and slot sweeps through their public interfaces. Run both pytest suites, mypy and isort, then review the branch against these requirements and the original issue.
