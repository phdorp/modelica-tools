# Typed slot parameters implementation plan

**Goal** — Let model authors declare a slot's parameter family once and have mypy and the registry enforce it.

**Architecture** — Add an invariant generic `SlotRef` and give `register_slot` a typed overload. Validate eligible receiving dataclasses at the existing registry preflight and keep Hydra responsible for composing the stored options.

**Tech stack** — Python dataclasses and generics, mypy, Hydra, hydra-zen, OmegaConf and pytest.

**Spec** — [Typed slot parameters specification](../specs/2026-12-22-typed-slot-parameters-spec.md)

## Global constraints

- Python 3.11 or later. No new dependencies.
- Verify on Hydra 1.3.8, hydra-zen 0.17.2, OmegaConf 2.3.0 and mypy 1.20.2.
- Preserve plain string registrations, Hydra group names, defaults order and override syntax.

## Review focus

- A prebuilt subclass option needs to pass the same call as a plain string. A new covariant option type preserves this (task 1).
- A non-default settings option or experiment with a wrong field must fail at both registry entry points (task 1).
- A subclass value can sneak into a correctly annotated field through a default factory or an explicit instance value. Validate the value used by the source (task 1).
- A plain parent leaves the earlier child receiver in place. Detect a missing fallback and reject an incompatible selectable parent payload even if the default parent works (task 1).
- A run unrelated to the slot does not supply a receiver for a participating run, and a valid experiment alone cannot supply the receiver for the base run (task 1).

## File structure

- `src/mtools/hydra_registry.py` owns the overload, slot metadata and preflight entry point.
- `src/mtools/internal/typed_slot_parameters.py` walks structured parameter values and checks one receiving field.
- `tests/session_tools/test_typed_slot_parameters.py` exercises the typed overload and public registry behavior. The mypy fixture lives under `TYPE_CHECKING` in this file.
- `docs/hydra-registry.md` documents both registration forms and the typed receiving rules.
- `docs/adr/0006-slot-options-carry-parameter-defaults.md` records the opt-in extension and links the specification.
- `examples/src/kinematic_vehicle/kinematic_vehicle.py` uses the typed registration. `examples/README.md` shows it with the existing override commands.

## Task 1 — Register and compose a typed slot

**Files** — Create `src/mtools/internal/typed_slot_parameters.py` and `tests/session_tools/test_typed_slot_parameters.py`. Modify `src/mtools/hydra_registry.py`, `docs/hydra-registry.md` and `docs/adr/0006-slot-options-carry-parameter-defaults.md`.

**Consumes** — Existing `register_slot`, `_run_config_defaults`, `_group_configs`, `_experiment_defaults` and `_check_slot_parameters` in `HydraZenRegistry`'s module.

**Produces** — Public frozen dataclasses and overloads in `mtools.hydra_registry`, with the following interface. `P` is invariant and `P_co` is covariant with a type-checking default of `Any`.

```python
@dataclass(frozen=True)
class SlotRef(Generic[P]):
    dotted_path: str
    parameter_dataclass_type: type[P]

@dataclass(frozen=True)
class SlotOption(Generic[P_co]):
    class_name: str
    parameters: P_co | None = None

@overload
def register_slot(self, path: SlotRef[P], options: Mapping[str, str | SlotOption[P]],
                  *, default: str | None = None, name: str | None = None) -> str: ...
@overload
def register_slot(self, path: str, options: Mapping[str, str | SlotOption[None]],
                  *, default: str | None = None, name: str | None = None) -> str: ...
```

- [ ] Add the mypy fixture. Define module-level dataclasses `VehicleParameters` with `k: float = 1.0`, `LagParameters(VehicleParameters)` with `tau: float = 2.0`, `OtherVehicleParameters(VehicleParameters)` with `factor: float = 3.0`, and unrelated `UnrelatedParameters`. Under `TYPE_CHECKING` call the typed overload with a mix of a string, a prebuilt subclass option, an inline subclass option, an exact base option and an empty `SlotOption`. Assign `SlotOption("Lib.Plain")` and `SlotOption("Lib.Plain", None)` to local variables without annotations and include them in the options. Cover the string overload with plain options and a negative call with a payload. Add two negative typed calls with the unrelated dataclass, one with an inline reference and one with a prebuilt reference. Use file-local `# mypy: warn_unused_ignores=True` so widening either overload fails the main mypy run.
- [ ] Add the pytest cases below, using `ZenStore()` and `create_run(model_name="M", model_path=Path("M.mo"), name="m")`. Use the fixture dataclasses from the mypy cases. The receiving wrapper starts with `vehicle: VehicleParameters = field(default_factory=VehicleParameters)`.

  | Test | Inputs and assertions |
  | --- | --- |
  | `test_typed_slot_checks_payloads_before_storing_options` | Pass the unrelated instance, the class `LagParameters` and a dict via `Any`. Each raises `ValueError` containing `settings.parameters.vehicle`, `lag` and `VehicleParameters`. A reference made with a dataclass instance or with `str` also raises at registration. Reuse the same group name after each rejection and assert a successful registration returns `build/slot/vehicle`. |
  | `test_string_slot_requires_slot_ref_for_parameter_payloads` | Pass a mixed options mapping via `Any` to a string path. Expect a `ValueError` naming the option and requiring `SlotRef`. Reuse the path with a plain option and compose without a receiving field. |
  | `test_typed_slot_composes_siblings_and_keeps_plain_defaults` | Parametrize the source over inline settings, class-backed inline settings with `parameters=field(default_factory=Wrapper)`, a `settings` instance option, and a `settings/parameters` instance option. Assert the lag class and `tau == 4.5` after override. Switch to the sibling and assert its class, `factor == 3.0` and absence of `tau`. Compose a plain choice and removal separately. Both return only `{"k": 1.0}` under the field. The removed choice leaves no `vehicle` key in `build.class_choices`. Wrong value and unavailable `tau` overrides raise `ConfigCompositionException`. |
  | `test_receiving_field_requires_exact_annotation_and_default` | Parametrize both store entry points and use wrappers with the field missing, annotated `Any`, annotated as a subclass, or annotated correctly with a default of a subclass, `None` or `MISSING`. Include a factory returning a subclass and an explicitly substituted subclass instance. Assert `ValueError` contains the path, expected type and settings source, even with a plain-only typed slot. Use postponed annotations and a factory-backed settings config for positive coverage. |
  | `test_each_eligible_settings_choice_is_checked` | Use a valid default and an invalid non-default option or experiment override. Include a group option that registers the wrapper class instead of an instance. Assert both entry points raise `ValueError` naming the invalid source. Use a valid experiment with a base run missing its receiver and assert preflight identifies the base run. Use a different run without the slot in its defaults and verify it neither supplies nor invalidates the receiver. |
  | `test_nested_receiver_uses_a_parent_option_or_settings_fallback` | Use path `unit.vehicle`, with one parent payload declaring the child and one plain parent falling back to valid settings. Assert both compose with `tau == 2.0`. Add a non-default parent whose payload lacks the field or has a concrete child default, and assert preflight identifies the option and full path. In a separate case omit the settings fallback and assert preflight fails for the plain parent. Also compose through an ordinary intermediate dataclass with no parent slot. |
  | `test_typed_receiver_has_one_group_per_slot_path` | Register two distinct groups for `vehicle`, one typed and one using a string, and verify a run with both in its defaults fails with the two group names and `settings.parameters.vehicle`. Repeat for two groups writing `unit` above a typed child. |
  | `test_typed_preflight_does_not_publish_a_failed_registry` | For each entry point, register the parameter group name before creating the run with `selections={"settings/parameters": "default"}`. Omit the option at first. Assert the store snapshot is unchanged on failure. Register the valid `default` option in the same registry, retry and assert composition gives `tau == 2.0`. After the global-store entry point use direct Hydra composition. |
  | `test_unnamed_generated_run_is_validated_when_used` | Generate valid and invalid unnamed runs alongside a valid named run. Compose the named run and activate the valid unnamed run. Assert that sweeping the invalid unnamed run raises with the path and expected type. |

- [ ] Run `uv run mypy src tests` and `uv run pytest -n0 tests/session_tools/test_typed_slot_parameters.py`. Expect a missing `SlotRef` error before the interface exists, plus unused ignores if the negative calls become unchecked.
- [ ] Add the overloads and generic dataclasses. Use `SlotOption[None]` for the string overload and `SlotOption[Any]` internally. Reuse option normalization, group naming and Hydra node construction. Validate the reference type and all payloads before writing any option, then record the reference in `_typed_slots: dict[str, SlotRef[Any]]` keyed by the existing group ID. The implementation signature accepts `path: str | SlotRef[Any]` and `options: Mapping[str, str | SlotOption[Any]]` with the same keyword arguments and return type.
- [ ] Declare `P_co` with `typing_extensions.TypeVar("P_co", covariant=True, default=Any)` under `TYPE_CHECKING` and the standard-library `TypeVar("P_co", covariant=True)` at runtime. The locked toolchain already has `typing_extensions`. This preserves inference for plain options on Python 3.11 with the existing runtime dependencies.
- [ ] Implement `check_receiving_field(parameters: object, segments: Sequence[str], expected: type, *, source: str, path: str) -> None` in `src/mtools/internal/typed_slot_parameters.py`. Walk the dataclass instance and confirm each segment is a dataclass field. Read the terminal annotation with `get_type_hints(type(owner), include_extras=True)` and compare it by identity. Compare the terminal value's exact type by identity. Report an unresolvable annotation, missing field or mismatched default as `ValueError` with `source`, the full parameter `path` and `expected.__qualname__`. Read actual instance values so subclass fields in a parent option and explicit wrapper defaults are visible.
- [ ] Implement `HydraZenRegistry._check_typed_slot_parameters` at the current preflight seam and remove the old `Any` field check. Run typed preflight even for a typed group with only plain options.
- [ ] In typed preflight, use the existing defaults extraction and package-to-group mapping to scope each typed group to runs whose defaults mention it. Include the run config passed to a sweep when it has no registered name. For each experiment, apply its stored group selections to the defaults of runs that bind to it. An explicit `None` leaves a group available for a CLI choice while supplying no default. When publishing without a run, use the registry-wide defaults if there are no registered configs. Reject multiple participating groups targeting the typed path or an ancestor path and identify both group names.
- [ ] Resolve receiving candidates for each defaults choice. Start with the deepest eligible ancestor and validate the suffix in each of its option payloads. Stop walking back when the group has a non-null default and every selectable option has a payload. Otherwise continue to the next ancestor and, if needed, the settings sources. This avoids enumerating products of independent parent choices.
- [ ] At the settings layer check the inline parameters value and every concrete value from eligible settings group options. Read the stored run settings field default or factory in the inline case. Check group options as structured instances and raise on class-backed constructor configs. Skip a whole-parameters `MISSING` placeholder. Require an inline receiver or a selected settings group whose options all supply one. Perform this coverage check for the base run and for each experiment's defaults so a valid experiment cannot hide a missing base receiver. Report an eligible source whose settings or parameters factory fails with the source and path. Preflight inspects registrations without composing alternate Hydra configs.
- [ ] Update `docs/hydra-registry.md` with a typed example, the exact base annotation and default, eligible schema and parent fallback rules, and the division between registration errors and Hydra overrides. Update ADR 0006 to link the opt-in extension.
- [ ] Run `uv run pytest -n0 tests/session_tools/test_typed_slot_parameters.py tests/session_tools/test_hydra_registry.py tests/session_tools/test_slot_groups.py`, `uv run mypy src tests` and `uv run isort --check-only src tests examples`. Expect all to pass. Commit with subject `feat: support typed slot parameters`.

## Task 2 — Use the typed slot in the vehicle example

**Files** — Modify `examples/src/kinematic_vehicle/kinematic_vehicle.py` and `examples/README.md`. Verify with `examples/tests/test_kinematic_vehicle.py`, `examples/tests/test_entry_point.py` and the existing reference comparison tests.

**Consumes** — Task 1's `SlotRef("vehicle", VehicleParameters)` and typed `register_slot` overload.

**Produces** — A `VehicleParameters` base dataclass, `SteeringLagParameters(VehicleParameters)` with `tau: float = 1.0`, and `WrapperKinematicVehicle.vehicle: VehicleParameters` with `field(default_factory=VehicleParameters)`.

- [ ] Apply those declarations and replace the registration's string path with the typed reference. Keep the two existing option names, class names and default. Update the example's explanation of the parameter schema alongside its pick and sweep commands.
- [ ] Run `uv pip install -e 'examples[test]'` as in CI and, from `examples/`, run `uv run pytest tests`. Expect existing slot, sweep, CLI, export and reference tests to pass. From the root run `uv run pytest tests`, `uv run mypy src tests` and `uv run isort --check-only src tests examples`. Expect all to pass. Commit with subject `refactor: type the example vehicle slot`.

## Self-review

Task 1 covers the public type signatures, preflight behavior, sibling and plain compositions, class-only string registrations and the documented limits. The five review cases map to named tests. Task 2 covers the user-facing example and existing simulation coverage. Both tasks use the same public signatures and run the suites through the existing entry points.

## Execution handoff

Review the two-task plan before implementation. Sequential execution keeps the registry behavior and the example migration separately reviewable, with task 2 depending on task 1. The design is one implementation slice and needs no separate tracker tickets for these two steps.
