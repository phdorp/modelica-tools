"""Group options that fill a nested ``default_factory`` field."""

import dataclasses
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

import hydra
import hydra_zen
import pytest
from hydra.errors import ConfigCompositionException
from hydra_zen import MISSING
from omegaconf import OmegaConf

from mtools.hydra_registry import HydraZenRegistry
from mtools.internal.hydra_state import config_store_scope
from mtools.internal.run_config import instantiate
from mtools.session_config import Build, RunSettings, SimulationRun


@dataclasses.dataclass
class Inner:
    x: float = 1.0


@dataclasses.dataclass
class Outer:
    inner: Inner = dataclasses.field(default_factory=Inner)


@dataclasses.dataclass
class OuterMissing:
    inner: Inner = MISSING


@dataclasses.dataclass
class Root:
    unit: Outer = dataclasses.field(default_factory=Outer)


@dataclasses.dataclass
class Sub(Inner):
    y: float = 5.0


@dataclasses.dataclass(frozen=True)
class Frozen:
    x: float = 1.0


@dataclasses.dataclass
class Derived:
    x: float = 1.0
    d: float = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        self.d = 2 * self.x


@dataclasses.dataclass
class Series:
    values: Sequence[float] = (1.0, 2.0)


@dataclasses.dataclass
class Siblings:
    inner: Inner = dataclasses.field(default_factory=Inner)
    # `frozen` and `name` are also options of `builds` and of the store.
    frozen: Frozen = dataclasses.field(default_factory=Frozen)
    name: float = 1.0
    derived: Derived = dataclasses.field(default_factory=Derived)
    series: Series = dataclasses.field(default_factory=Series)


@dataclasses.dataclass
class Unit:
    leaf: Inner = dataclasses.field(default_factory=Inner)
    der: Derived = dataclasses.field(default_factory=Derived)
    series: Series = dataclasses.field(default_factory=Series)
    k: float = 0.0
    d: float = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        self.d = 2 * self.leaf.x


@dataclasses.dataclass
class UnitOuter:
    unit: Unit = dataclasses.field(default_factory=Unit)


@dataclasses.dataclass
class UnitWithValues:
    unit: Unit = dataclasses.field(default_factory=lambda: Unit(leaf=Inner(x=3.0), k=7.0))


@pytest.fixture
def registry() -> HydraZenRegistry:
    return HydraZenRegistry(store=hydra_zen.ZenStore())


def _compose(registry: HydraZenRegistry, *overrides: str, selections: dict | None = None, name: str = "run"):
    registry.create_run(model_name="M", model_path=Path("M.mo"), name=name, selections=selections)
    return registry.compose(name, overrides=list(overrides))


def test_registration_order_does_not_matter(registry):
    registry.register_group_option("settings/parameters/inner", "plain", Inner(x=2.0))
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)

    cfg = _compose(registry, selections={"settings/parameters/inner": "plain"})

    assert cfg.settings.parameters.inner.x == 2.0


def test_plain_option_fills_default_factory_field(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    registry.register_group_option("settings/parameters/inner", "plain", Inner(x=2.0))

    cfg = _compose(registry, selections={"settings/parameters/inner": "plain"})

    assert cfg.settings.parameters.inner.x == 2.0
    assert instantiate(cfg).settings.parameters == Outer(inner=Inner(x=2.0))


def test_sibling_defaults_keep_their_conversion(registry):
    registry.register_group_option("settings/parameters", "siblings", Siblings, default=True)
    registry.register_group_option("settings/parameters/inner", "plain", Inner(x=2.0))

    cfg = _compose(
        registry,
        "settings.parameters.frozen.x=4",
        "settings.parameters.derived.x=4",
        selections={"settings/parameters/inner": "plain"},
    )
    parameters = instantiate(cfg).settings.parameters

    assert parameters.inner == Inner(x=2.0)
    assert parameters.frozen == Frozen(x=4.0)
    assert parameters.name == 1.0
    assert parameters.derived.d == 8.0
    assert parameters.series.values == [1.0, 2.0]


@pytest.mark.parametrize("as_instance", [False, True], ids=["type", "instance"])
@pytest.mark.parametrize("outer", [OuterMissing, Outer], ids=["missing", "default_factory"])
def test_missing_and_default_factory_fields_accept_the_same_option(registry, outer, as_instance):
    option = outer() if as_instance else outer
    registry.register_group_option("settings/parameters", "outer", option, default=True)
    registry.register_group_option("settings/parameters/inner", "plain", Inner(x=2.0))

    cfg = _compose(registry, selections={"settings/parameters/inner": "plain"})

    assert cfg.settings.parameters.inner.x == 2.0


def test_default_applies_without_a_selection(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    registry.register_group_option("settings/parameters/inner", "plain", Inner(x=2.0))

    unselected = _compose(registry)
    overridden = registry.compose("run", overrides=["settings.parameters.inner.x=4"])

    assert unselected.settings.parameters.inner.x == 1.0
    assert overridden.settings.parameters.inner.x == 4.0


def test_nested_group_registered_after_composing(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    _compose(registry, name="before")
    registry.register_group_option("settings/parameters/inner", "plain", Inner(x=2.0))

    cfg = _compose(registry, selections={"settings/parameters/inner": "plain"}, name="after")

    assert cfg.settings.parameters.inner.x == 2.0


@dataclasses.dataclass
class Block:
    leaf: Inner = dataclasses.field(default_factory=Inner)
    k: float = 0.0


@dataclasses.dataclass
class BlockOuter:
    unit: Block = dataclasses.field(default_factory=Block)


def _experiment_run(registry: HydraZenRegistry, name: str = "run", selections: dict | None = None):
    return registry.create_run(
        model_name="M", model_path=Path("M.mo"), name=name, include_experiment_group=True, selections=selections
    )


def test_option_two_levels_down(registry):
    registry.register_group_option("settings/parameters", "root", Root, default=True)
    registry.register_group_option("settings/parameters/unit/inner", "plain", Inner(x=2.0))

    cfg = _compose(registry, selections={"settings/parameters/unit/inner": "plain"})

    assert cfg.settings.parameters.unit.inner.x == 2.0


def test_subclass_option_adds_its_fields(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    registry.register_group_option("settings/parameters/inner", "sub", Sub())

    cfg = _compose(registry, selections={"settings/parameters/inner": "sub"})

    assert cfg.settings.parameters.inner.y == 5.0


def test_nested_group_elsewhere_leaves_the_option_alone(registry):
    registry.register_group_option("settings/parameters", "siblings", Siblings, default=True)
    registry.register_group_option("other/inner", "plain", Inner(x=2.0))

    cfg = _compose(registry, "settings.parameters.frozen.x=4", "settings.parameters.derived.x=4")
    parameters = instantiate(cfg).settings.parameters

    assert parameters.frozen == Frozen(x=4.0)
    assert parameters.derived.d == 8.0


@pytest.mark.parametrize("nested", [False, True])
def test_unchanged_options_are_not_queued_again(registry, nested):
    registry.register_group_option("settings/parameters", "outer", Outer)
    if nested:
        registry.register_group_option("settings/parameters/inner", "plain", Inner())
    with config_store_scope():
        registry.add_to_hydra_store()
        registry.register_group_option("settings/parameters/unrelated", "plain", Inner())

        registry.add_to_hydra_store()


def test_target_mapping_option_still_fills_the_field(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    mapping: Any = {"_target_": f"{__name__}.Inner", "x": 2.0}
    registry.register_group_option("settings/parameters/inner", "mapping", mapping)

    cfg = _compose(registry, selections={"settings/parameters/inner": "mapping"})

    assert instantiate(cfg).settings.parameters == Outer(inner=Inner(x=2.0))


def scaled_inner(x: float, scale: float = 1.0) -> Inner:
    return Inner(x=x * scale)


def test_explicit_target_replacing_a_generated_default_accepts_its_own_arguments(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    mapping: Any = {"_target_": f"{__name__}.scaled_inner", "x": 2.0}
    registry.register_group_option("settings/parameters/inner", "scaled", mapping)

    cfg = _compose(registry, "+settings.parameters.inner.scale=4", selections={"settings/parameters/inner": "scaled"})

    assert instantiate(cfg).settings.parameters.inner == Inner(x=8.0)


def test_block_between_keeps_its_default_values(registry):
    registry.register_group_option("settings/parameters", "outer", UnitWithValues, default=True)
    registry.register_group_option("settings/parameters/unit/leaf", "plain", Inner(x=2.0))

    unit = instantiate(_compose(registry)).settings.parameters.unit

    assert unit.leaf == Inner(x=3.0)
    assert unit.k == 7.0


@pytest.mark.parametrize(
    ("overrides", "selected", "own_d", "sibling_d"),
    [
        (["settings.parameters.unit.der.x=4"], False, 2.0, 8.0),
        (["settings.parameters.unit.leaf.x=4"], False, 8.0, 2.0),
        ([], True, 4.0, 2.0),
    ],
    ids=["sibling_override", "leaf_override", "leaf_option"],
)
def test_block_between_keeps_its_conversion(registry, overrides, selected, own_d, sibling_d):
    registry.register_group_option("settings/parameters", "outer", UnitOuter, default=True)
    registry.register_group_option("settings/parameters/unit/leaf", "plain", Inner(x=2.0))
    selections = {"settings/parameters/unit/leaf": "plain"} if selected else None

    unit = instantiate(_compose(registry, *overrides, selections=selections)).settings.parameters.unit

    assert unit.d == own_d
    assert unit.der.d == sibling_d
    assert unit.series.values == [1.0, 2.0]


def test_groups_on_a_block_and_inside_it(registry):
    registry.register_group_option("settings/parameters", "root", Root, default=True)
    registry.register_group_option("settings/parameters/unit", "block", Outer(inner=Inner(x=5.0)))
    registry.register_group_option("settings/parameters/unit/inner", "plain", Inner(x=2.0))
    block = {"settings/parameters/unit": "block"}
    both = {**block, "settings/parameters/unit/inner": "plain"}

    block_only = instantiate(_compose(registry, selections=block, name="block")).settings.parameters
    cfg = _compose(registry, selections=both, name="both")

    assert block_only == Root(unit=Outer(inner=Inner(x=5.0)))
    assert instantiate(cfg).settings.parameters == Root(unit=Outer(inner=Inner(x=2.0)))


@dataclasses.dataclass
class FrozenOuter:
    block: Frozen = dataclasses.field(default_factory=Frozen)


@dataclasses.dataclass
class DerivedOuter:
    block: Derived = dataclasses.field(default_factory=Derived)


@dataclasses.dataclass
class SeriesOuter:
    block: Series = dataclasses.field(default_factory=Series)


def _block(
    registry: HydraZenRegistry, *overrides: str, selected: str | None = None, name: str = "run"
) -> Any:
    """Instantiate ``settings.parameters.block``, with ``selected`` picked for it."""
    selections = {"settings/parameters/block": selected} if selected else None
    cfg = _compose(registry, *overrides, selections=selections, name=name)
    parameters: Any = instantiate(cfg).settings.parameters
    return parameters.block


@pytest.mark.parametrize(
    ("overrides", "selected", "x"),
    [
        ([], "two", 2.0),
        (["settings.parameters.block.x=4"], "two", 4.0),
        (["settings.parameters.block.x=4"], None, 4.0),
    ],
    ids=["selected", "selected_override", "unselected_override"],
)
@pytest.mark.parametrize(("outer", "block"), [(FrozenOuter, Frozen), (DerivedOuter, Derived)])
def test_block_stays_generated_under_a_plain_option(registry, outer, block, overrides, selected, x):
    registry.register_group_option("settings/parameters", "outer", outer, default=True)
    registry.register_group_option("settings/parameters/block", "two", block(x=2.0))

    result = _block(registry, *overrides, selected=selected)

    assert result == block(x=x)
    if block is Derived:
        assert result.d == 2 * x


def test_plain_option_fills_a_block_with_an_abstract_sequence(registry):
    registry.register_group_option("settings/parameters", "outer", SeriesOuter, default=True)
    registry.register_group_option("settings/parameters/block", "three", Series(values=(3.0, 4.0)))

    assert _block(registry, selected="three").values == [3.0, 4.0]


@pytest.mark.parametrize(("selected", "x"), [("plain", 2.0), ("mapping", 7.0)])
def test_plain_option_and_target_mapping_share_a_group(registry, selected, x):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    mapping: Any = {"_target_": f"{__name__}.Inner", "x": 7.0}
    registry.register_group_options("settings/parameters/inner", {"plain": Inner(x=2.0), "mapping": mapping})

    cfg = _compose(registry, selections={"settings/parameters/inner": selected})

    assert instantiate(cfg).settings.parameters == Outer(inner=Inner(x=x))


@pytest.mark.parametrize("sub_first", [False, True], ids=["exact_first", "sub_first"])
def test_subclass_option_next_to_an_exact_option(registry, sub_first):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    options = {"exact": Inner(x=2.0), "sub": Sub(x=3.0, y=6.0)}
    for name in sorted(options, reverse=sub_first):
        registry.register_group_option("settings/parameters/inner", name, options[name])

    for name, option in options.items():
        cfg = _compose(registry, selections={"settings/parameters/inner": name}, name=name)
        assert instantiate(cfg).settings.parameters == Outer(inner=option)


@dataclasses.dataclass
class Nested:
    inner: Inner = dataclasses.field(default_factory=Inner)
    items: list[Inner] = dataclasses.field(default_factory=list)
    maybe: Optional[Inner] = None


@dataclasses.dataclass
class NestedOuter:
    block: Nested = dataclasses.field(default_factory=Nested)


@pytest.mark.parametrize(
    "option",
    [Nested(inner=Sub(x=2.0)), Nested(items=[Inner(x=2.0)]), Nested(maybe=Inner(x=2.0))],
    ids=["subclass_value", "list_of_dataclasses", "default_none"],
)
def test_option_that_the_default_does_not_match(registry, option):
    registry.register_group_option("settings/parameters", "outer", NestedOuter, default=True)
    registry.register_group_option("settings/parameters/block", "other", option)

    assert _block(registry, selected="other") == option


@dataclasses.dataclass
class DerivedMissing:
    block: Derived = MISSING


@pytest.mark.parametrize("typed_outer", [False, True], ids=["alone", "next_to_a_type"])
@pytest.mark.parametrize("outer", [DerivedMissing(block=Derived()), DerivedMissing], ids=["instance", "missing"])
def test_missing_field_or_instance_outer_keeps_derived_values(registry, outer, typed_outer):
    registry.register_group_option("settings/parameters", "outer", outer, default=True)
    if typed_outer:
        registry.register_group_option("settings/parameters", "typed", DerivedOuter)
    registry.register_group_option("settings/parameters/block", "two", Derived(x=2.0))

    assert _block(registry, selected="two").d == 4.0


@pytest.mark.parametrize(
    "parameters", [DerivedMissing(), DerivedOuter()], ids=["missing", "instance"]
)
def test_inline_settings_of_a_run_config_keep_derived_values(registry, parameters):
    registry.register_group_option("settings/parameters", "outer", DerivedOuter, default=True)
    registry.register_group_option("settings/parameters/block", "two", Derived(x=2.0))
    registry.create_run(
        model_name="M", model_path=Path("M.mo"), name="inline", settings=RunSettings(parameters=parameters),
        selections={"settings/parameters": None, "settings/parameters/block": "two"},
    )

    assert instantiate(registry.compose("inline")).settings.parameters.block.d == 4.0


@dataclasses.dataclass
class Stage:
    leaf: Inner = dataclasses.field(default_factory=Inner)
    k: float = 0.0
    d: float = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        self.d = 2 * self.leaf.x


@dataclasses.dataclass
class SubStage(Stage):
    extra: float = 1.0


@dataclasses.dataclass
class StageOuter:
    unit: Stage = dataclasses.field(default_factory=Stage)


@pytest.mark.parametrize(
    ("block", "leaf"),
    [(None, Inner(x=2.0)), (Stage(k=1.0), Inner(x=2.0)), (Stage(k=1.0), Sub(x=2.0)), (SubStage(k=1.0), Inner(x=2.0))],
    ids=["leaf_only", "both", "subclass_leaf", "subclass_block"],
)
def test_groups_two_levels_down_recompute_derived_values(registry, block, leaf):
    registry.register_group_option("settings/parameters", "outer", StageOuter, default=True)
    registry.register_group_option("settings/parameters/unit/leaf", "two", leaf)
    selections = {"settings/parameters/unit/leaf": "two"}
    if block is not None:
        registry.register_group_option("settings/parameters/unit", "block", block)
        selections["settings/parameters/unit"] = "block"

    cfg = _compose(registry, selections=selections)
    unit = instantiate(cfg).settings.parameters.unit

    assert unit.leaf == leaf
    assert unit.d == 4.0
    assert unit.k == (0.0 if block is None else 1.0)
    assert type(unit) is (Stage if block is None else type(block))


@pytest.mark.parametrize("to_hydra_store", [False, True], ids=["compose", "hydra_store"])
def test_a_later_subclass_option_keeps_published_options(registry, to_hydra_store):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    registry.register_group_option("settings/parameters/inner", "exact", Inner(x=2.0), default=True)
    registry.create_run(model_name="M", model_path=Path("M.mo"), name="run")
    with config_store_scope():
        if to_hydra_store:
            registry.add_to_hydra_store()
        else:
            registry.compose("run", overrides=["settings/parameters/inner=exact"])
        registry.register_group_option("settings/parameters/inner", "sub", Sub(x=3.0))
        if to_hydra_store:
            registry.add_to_hydra_store()

        for name, option in {"exact": Inner(x=2.0), "sub": Sub(x=3.0)}.items():
            override = [f"settings/parameters/inner={name}"]
            if to_hydra_store:
                with hydra.initialize(version_base=None, config_path=None):
                    cfg = hydra.compose("run", overrides=override)
            else:
                cfg = registry.compose("run", overrides=override)
            assert instantiate(cfg).settings.parameters == Outer(inner=option)


def test_experiment_override_recomputes_a_derived_block(registry):
    registry.register_group_option("settings/parameters", "outer", DerivedOuter, default=True)
    registry.register_group_option("settings/parameters/block", "two", Derived(x=2.0), default=True)
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/block": Derived(x=3.0)},
    )

    cfg = registry.compose_experiment("filled")

    assert instantiate(cfg).settings.parameters.block.d == 6.0


def _select_other_with_two(registry: HydraZenRegistry, package: str) -> dict[str, str]:
    registry.register_group_option(package, "two", Inner(x=2.0))
    return {"settings/parameters": "other", package: "two"}


def test_outer_mapping_option_takes_the_plain_option(registry):
    registry.register_group_option("settings/parameters", "typed", Outer, default=True)
    registry.register_group_option("settings/parameters", "other", {"_target_": f"{__name__}.Outer"})
    selections = _select_other_with_two(registry, "settings/parameters/inner")

    cfg = _compose(registry, selections=selections)

    assert instantiate(cfg).settings.parameters == Outer(inner=Inner(x=2.0))


def test_unused_frozen_target_with_missing_inner_preserves_the_default(registry):
    registry.register_group_option("settings/parameters", "typed", Outer, default=True)
    frozen = hydra_zen.builds(Outer, inner=MISSING, populate_full_signature=True, zen_dataclass={"frozen": True})
    registry.register_group_option("settings/parameters", "frozen", frozen)

    assert instantiate(_compose(registry)).settings.parameters == Outer()


@dataclasses.dataclass
class ExplicitOuterTarget:
    _target_: str = f"{__name__}.Outer"
    inner: "Inner" = MISSING


@dataclasses.dataclass
class OuterWithValue:
    inner: Inner
    x: float


@dataclasses.dataclass
class KeywordOnlyTarget:
    _target_: str = dataclasses.field(default=f"{__name__}.OuterWithValue", init=False)
    inner: Inner = dataclasses.field(default=MISSING, kw_only=True)
    x: float


def test_missing_field_adaptation_keeps_keyword_only_inputs(registry):
    registry.register_group_option("settings/parameters", "typed", Outer, default=True)
    registry.register_group_option("settings/parameters", "other", KeywordOnlyTarget)
    selections = _select_other_with_two(registry, "settings/parameters/inner")

    cfg = _compose(registry, "settings.parameters.x=3", selections=selections)

    assert instantiate(cfg).settings.parameters == OuterWithValue(inner=Inner(x=2.0), x=3.0)


@pytest.mark.parametrize("outer", [
    hydra_zen.builds(Outer, inner=MISSING, populate_full_signature=True),
    ExplicitOuterTarget,
], ids=["builds", "forward_reference"])
def test_explicit_target_with_missing_inner_accepts_the_plain_option(registry, outer):
    registry.register_group_option("settings/parameters", "typed", Outer, default=True)
    registry.register_group_option("settings/parameters", "other", outer)
    selections = _select_other_with_two(registry, "settings/parameters/inner")

    cfg = _compose(registry, selections=selections)

    assert instantiate(cfg).settings.parameters == Outer(inner=Inner(x=2.0))


@pytest.mark.parametrize("default", [Inner(), Sub()], ids=["same_type", "subclass"])
def test_outer_builds_option_with_filled_inner_rejects_the_plain_option(registry, default):
    registry.register_group_option("settings/parameters", "typed", Outer, default=True)
    outer = hydra_zen.builds(Outer, inner=default, populate_full_signature=True)
    registry.register_group_option("settings/parameters", "other", outer)
    selections = _select_other_with_two(registry, "settings/parameters/inner")

    with pytest.raises(ConfigCompositionException, match=r"settings/parameters/inner/two[\s\S]*Merge error"):
        _compose(registry, selections=selections)


@pytest.mark.parametrize("kind", [Inner, Sub], ids=["exact_type", "subclass_type"])
def test_dataclass_type_option_next_to_a_plain_option(registry, kind):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    registry.register_group_options("settings/parameters/inner", {"plain": Inner(x=2.0), "type": kind})

    for name, option in {"plain": Inner(x=2.0), "type": kind()}.items():
        cfg = _compose(registry, selections={"settings/parameters/inner": name}, name=name)
        assert instantiate(cfg).settings.parameters == Outer(inner=option)


def test_dataclass_type_option_inside_a_block_with_a_plain_option(registry):
    registry.register_group_option("settings/parameters", "outer", StageOuter, default=True)
    registry.register_group_option("settings/parameters/unit", "block", Stage(k=1.0))
    registry.register_group_option("settings/parameters/unit/leaf", "type", Sub)
    selections = {"settings/parameters/unit": "block", "settings/parameters/unit/leaf": "type"}

    cfg = _compose(registry, selections=selections)

    assert instantiate(cfg).settings.parameters.unit.leaf == Sub()


@dataclasses.dataclass
class StageNode:
    unit: Any = hydra_zen.builds(Stage, leaf=Sub(), populate_full_signature=True)


@dataclasses.dataclass
class StageNone:
    unit: Optional[Stage] = None


def test_generated_node_between_rejects_the_plain_option(registry):
    registry.register_group_option("settings/parameters", "typed", StageOuter, default=True)
    registry.register_group_option("settings/parameters", "other", StageNode)
    selections = _select_other_with_two(registry, "settings/parameters/unit/leaf")

    with pytest.raises(ConfigCompositionException, match="Merge error"):
        _compose(registry, selections=selections)


def test_none_between_takes_the_plain_option(registry):
    registry.register_group_option("settings/parameters", "typed", StageOuter, default=True)
    registry.register_group_option("settings/parameters", "other", StageNone)
    selections = _select_other_with_two(registry, "settings/parameters/unit/leaf")

    cfg = _compose(registry, selections=selections)

    assert cfg.settings.parameters.unit.leaf.x == 2.0
    assert instantiate(cfg).settings.parameters.unit.d == 4.0


def test_inline_generated_node_of_another_type_rejects_the_plain_option(registry):
    registry.register_group_option("settings/parameters", "typed", StageOuter, default=True)
    registry.register_group_option("settings/parameters/unit/leaf", "two", Inner(x=2.0))
    registry.create_run(
        model_name="M", model_path=Path("M.mo"), name="inline", settings=RunSettings(parameters=StageNode()),
        selections={"settings/parameters": None, "settings/parameters/unit/leaf": "two"},
    )

    with pytest.raises(ConfigCompositionException, match="Merge error"):
        registry.compose("inline")


def test_option_builds_its_type_without_an_outer_option(registry):
    registry.register_group_option("settings/parameters", "outer", DerivedOuter)
    registry.register_group_option("settings/parameters/block", "plain", Derived(x=2.0))

    cfg = _compose(registry, selections={"settings/parameters/block": "plain"})

    assert instantiate(cfg).settings.parameters["block"].d == 4.0


def test_incompatible_external_schema_fails_in_an_unregistered_run_config(registry):
    outer = hydra_zen.make_config(block=hydra_zen.ZenField(hint=Derived, default=MISSING))
    registry.register_group_option("settings/parameters", "outer", DerivedOuter)
    registry.register_group_option("settings/parameters/block", "plain", Derived(x=2.0))
    run_config = registry.build_run_config(
        base=SimulationRun, build=Build(model_path=Path("M.mo"), model_name="M"),
        settings=RunSettings(parameters=outer()), selections={"settings/parameters/block": "plain"},
    )

    with registry.activated(run_config=run_config), pytest.raises(ConfigCompositionException, match="settings/parameters/block"):
        hydra_zen.launch(run_config, lambda cfg: cfg, version_base=None)


def test_settings_options_without_parameters_leave_the_blocks_alone(registry):
    registry.register_group_option("settings/parameters", "outer", DerivedOuter, default=True)
    registry.register_group_option("settings/parameters/block", "two", Derived(x=2.0), default=True)
    registry.register_group_option("settings", "fast", RunSettings(parameters=MISSING, stop_time=3.0))
    run_config = _experiment_run(registry)

    before = _block(registry, "settings.parameters.block.x=4", name="before")
    registry.register_experiment(
        name="long", base_run_config=run_config,
        overrides={"settings": RunSettings(parameters=MISSING, stop_time=100.0)},
    )
    after = _block(registry, "settings.parameters.block.x=4", name="after")

    assert (before.d, after.d) == (8.0, 8.0)


def test_frozen_block_next_to_an_unselected_settings_option(registry):
    registry.register_group_option("settings/parameters", "outer", FrozenOuter, default=True)
    registry.register_group_option("settings/parameters/block", "two", Frozen(x=2.0))
    registry.register_group_option("settings", "fast", RunSettings(parameters=MISSING, stop_time=3.0))

    assert _block(registry, selected="two") == Frozen(x=2.0)


@dataclasses.dataclass
class Loose:
    k: float = 0.0
    leaf: Any = MISSING
    d: float = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        self.d = 2 * self.k


@dataclasses.dataclass
class LooseOuter:
    block: Loose = dataclasses.field(default_factory=Loose)


def test_group_inside_a_block_that_no_option_reaches(registry):
    registry.register_group_option("settings/parameters", "outer", LooseOuter, default=True)
    registry.register_group_option("settings/parameters/block", "one", Loose(k=1.0))
    registry.register_group_option("settings/parameters/block/leaf", "two", Inner(x=2.0))

    block = _block(registry, "settings.parameters.block.k=4", "settings.parameters.block.leaf={}")

    assert block.d == 8.0


@dataclasses.dataclass
class StageMissing:
    unit: Stage = MISSING


@dataclasses.dataclass
class StageOptional:
    unit: Optional[Stage] = MISSING


@dataclasses.dataclass
class DerivedUnit:
    leaf: Derived = dataclasses.field(default_factory=Derived)


@dataclasses.dataclass
class DerivedUnitOuter:
    unit: DerivedUnit = dataclasses.field(default_factory=DerivedUnit)


@dataclasses.dataclass
class DerivedUnitMissing:
    unit: DerivedUnit = MISSING


@dataclasses.dataclass
class DerivedUnitOptional:
    unit: Optional[DerivedUnit] = MISSING


@dataclasses.dataclass
class TypedSettings(RunSettings):
    parameters: DerivedUnitOuter = MISSING


@pytest.mark.parametrize("missing", [DerivedUnitMissing, DerivedUnitOptional])
def test_typed_missing_parent_in_an_outer_option(registry, missing):
    registry.register_group_option("settings/parameters", "full", DerivedUnitOuter, default=True)
    registry.register_group_option("settings/parameters", "missing", missing)
    registry.register_group_option("settings/parameters/unit/leaf", "two", Derived(x=2.0))
    selections = {"settings/parameters": "missing", "settings/parameters/unit/leaf": "two"}

    cfg = _compose(registry, selections=selections)

    assert instantiate(cfg).settings.parameters.unit.leaf.d == 4.0


#: Typed `Any`, as `RunSettings.parameters` is for a type checker a dataclass.
_DERIVED_NODE: Any = hydra_zen.builds(DerivedUnitOuter, unit=MISSING, populate_full_signature=True)


@pytest.mark.parametrize(
    "settings",
    [
        TypedSettings(),
        RunSettings(parameters=_DERIVED_NODE),
    ],
    ids=["settings_subclass", "generated_node"],
)
def test_typed_missing_parent_in_inline_settings(registry, settings):
    registry.register_group_option("settings/parameters", "full", DerivedUnitOuter)
    registry.register_group_option("settings/parameters/unit/leaf", "two", Derived(x=2.0))
    registry.create_run(
        model_name="M", model_path=Path("M.mo"), name="inline", settings=settings,
        selections={"settings/parameters/unit/leaf": "two"},
    )

    assert instantiate(registry.compose("inline")).settings.parameters.unit.leaf.d == 4.0


class CountingList(list):
    """A list that counts how often it is walked."""

    walks = 0

    def __iter__(self):
        self.walks += 1
        return super().__iter__()


@dataclasses.dataclass
class Table:
    values: list = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class TableOuter:
    block: Table = dataclasses.field(default_factory=Table)


def test_later_registrations_do_not_inspect_an_option_again(registry):
    registry.register_group_option("settings/parameters", "outer", TableOuter)
    values = CountingList([1.0])
    registry.register_group_option("settings/parameters/block", "first", Table(values=values))
    walks = values.walks

    for name in ("second", "third"):
        registry.register_group_option("settings/parameters/block", name, Table(values=[2.0]))

    assert values.walks == walks


@dataclasses.dataclass
class BlockNone:
    unit: Optional[Block] = None


def test_typed_none_parent_in_an_outer_option(registry):
    registry.register_group_option("settings/parameters", "full", BlockOuter, default=True)
    registry.register_group_option("settings/parameters", "none", BlockNone)
    registry.register_group_option("settings/parameters/unit/leaf", "two", Inner(x=2.0))
    selections = {"settings/parameters": "none", "settings/parameters/unit/leaf": "two"}

    cfg = _compose(registry, selections=selections)

    assert instantiate(cfg).settings.parameters.unit.leaf == Inner(x=2.0)


@dataclasses.dataclass
class InnerWithLeaf(Inner):
    leaf: Derived = dataclasses.field(default_factory=Derived)


@dataclasses.dataclass
class InnerWithLeafOuter:
    unit: Inner = dataclasses.field(default_factory=InnerWithLeaf)


def test_block_option_without_the_inner_block(registry):
    registry.register_group_option("settings/parameters", "outer", InnerWithLeafOuter, default=True)
    registry.register_group_option("settings/parameters/unit", "other", Sub(y=1.0))
    registry.register_group_option("settings/parameters/unit/leaf", "plain", Derived(x=2.0))

    cfg = _compose(registry, selections={"settings/parameters/unit/leaf": "plain"})

    assert instantiate(cfg).settings.parameters.unit.leaf.d == 4.0


@dataclasses.dataclass
class NoInitOuter:
    block: Derived = dataclasses.field(init=False, default_factory=Derived)


def test_derived_field_cannot_be_set_as_a_constructor_argument(registry):
    registry.register_group_option("settings/parameters", "instance", NoInitOuter(), default=True)
    registry.register_group_option("settings/parameters/block", "plain", Derived(x=2.0))

    with pytest.raises(ConfigCompositionException, match="block"):
        _compose(registry, selections={"settings/parameters/block": "plain"})


def test_inline_mapping_holds_the_block(registry):
    parameters: Any = {"block": Derived(x=5.0)}
    registry.register_group_option("settings/parameters", "typed", DerivedOuter)
    registry.register_group_option("settings/parameters/block", "plain", Derived(x=2.0))
    registry.create_run(
        model_name="M", model_path=Path("M.mo"), name="run",
        settings=RunSettings(parameters=parameters),
        selections={"settings/parameters/block": "plain"},
    )

    assert instantiate(registry.compose("run")).settings.parameters["block"].d == 4.0


@dataclasses.dataclass
class DerivedSub(Derived):
    extra: int = 3


@pytest.mark.parametrize("other", ["missing", "subclass", "selected_subclass"])
def test_other_options_never_freeze_computed_defaults(registry, other):
    registry.register_group_option("settings/parameters", "outer", DerivedOuter, default=True)
    registry.register_group_option("settings/parameters/block", "two", Derived(x=2.0))
    if other == "missing":
        registry.register_group_option("settings/parameters", "missing", DerivedMissing)
    else:
        registry.register_group_option("settings/parameters/block", "sub", DerivedSub(x=2.0))

    selection = "sub" if other == "selected_subclass" else None
    result = _block(registry, "settings.parameters.block.x=4", selected=selection)

    assert result.d == 8.0
    assert type(result) is (DerivedSub if selection else Derived)


def _no_default() -> Inner:
    raise AssertionError("an explicit value must bypass its default factory")


@dataclasses.dataclass
class ExplicitOuter:
    inner: Inner = dataclasses.field(default_factory=_no_default)


def test_an_explicit_instance_does_not_run_its_factory(registry):
    registry.register_group_option("settings/parameters", "outer", ExplicitOuter(Inner(x=9.0)), default=True)
    assert instantiate(_compose(registry)).settings.parameters.inner == Inner(x=9.0)


@dataclasses.dataclass
class OptionalUnit:
    unit: DerivedUnit | None = None


def test_child_group_creates_a_parent_annotated_with_pipe_none(registry):
    registry.register_group_option("settings/parameters", "outer", OptionalUnit, default=True)
    registry.register_group_option("settings/parameters/unit/leaf", "two", Derived(x=2.0), default=True)

    result = instantiate(_compose(registry)).settings.parameters

    assert result == OptionalUnit(unit=DerivedUnit(leaf=Derived(x=2.0)))


def test_typed_settings_group_merges_over_inline_settings_of_same_type(registry):
    registry.register_group_option("settings", "full", TypedSettings(parameters=DerivedUnitOuter()), default=True)
    registry.create_run(model_name="M", model_path=Path("M.mo"), name="run", settings=TypedSettings())

    cfg = registry.compose("run", overrides=["settings.parameters.unit.leaf.x=4"])

    assert instantiate(cfg).settings.parameters.unit.leaf.d == 8.0


@dataclasses.dataclass
class FixedInner(Inner):
    x: float = dataclasses.field(init=False, default=2.0)


def test_subclass_that_removes_a_constructor_argument_is_rejected_at_registration(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    with pytest.raises(ValueError, match="FixedInner.*x"):
        registry.register_group_option("settings/parameters/inner", "fixed", FixedInner())
    assert instantiate(_compose(registry)).settings.parameters == Outer()


@dataclasses.dataclass
class CustomInner(Inner):
    def __init__(self) -> None:
        super().__init__(x=3.0)


def test_inherited_field_must_still_be_a_keyword_argument(registry):
    with pytest.raises(ValueError, match="CustomInner.*x"):
        registry.register_group_option("settings/parameters/inner", "custom", CustomInner())


@dataclasses.dataclass
class CheckedSettings(RunSettings):
    def __post_init__(self) -> None:
        if not isinstance(self.parameters, DerivedOuter):
            raise TypeError("expected real parameters")


@dataclasses.dataclass
class CheckedTypedSettings(CheckedSettings):
    parameters: DerivedOuter


@pytest.mark.parametrize("kind", [CheckedSettings, CheckedTypedSettings])
def test_settings_constructor_receives_instantiated_parameters(registry, kind):
    settings = kind(parameters=DerivedOuter())
    registry.create_run(model_name="M", model_path=Path("M.mo"), name="checked", settings=settings)

    cfg = registry.compose("checked", overrides=["settings.parameters.block.x=4"])

    assert instantiate(cfg).settings.parameters.block.d == 8.0


@dataclasses.dataclass
class FactoryCheckedSettings(CheckedSettings):
    parameters: Any = dataclasses.field(default_factory=DerivedOuter)

    def __post_init__(self) -> None:
        super().__post_init__()
        self.stop_time = self.parameters.block.d


@dataclasses.dataclass
class DerivedSettings(FactoryCheckedSettings):
    doubled: float = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        super().__post_init__()
        self.doubled = 2 * self.parameters.block.d


@dataclasses.dataclass
class DefaultedDerivedSettings(DerivedSettings):
    doubled: float = dataclasses.field(init=False, default=0.0)


@dataclasses.dataclass
class SettingsWithDefault(RunSettings):
    parameters: Any = dataclasses.field(default_factory=DerivedOuter)
    doubled: float = dataclasses.field(init=False, default=0.0)


@dataclasses.dataclass
class InheritedDerivedSettings(SettingsWithDefault):
    def __post_init__(self) -> None:
        self.doubled = 2 * self.parameters.block.d


def _register_settings(registry, source, settings):
    if source == "group":
        registry.register_group_option("settings", "checked", settings, default=True)
        registry.create_run(model_name="M", model_path=Path("M.mo"), name="checked")
    else:
        registry.build_run_config(
            base=SimulationRun,
            build=Build(model_name="M", model_path=Path("M.mo")),
            settings=settings,
            name="checked",
        )


@dataclasses.dataclass
class ConstructorSettings(RunSettings):
    parameters: Any = dataclasses.field(default_factory=Outer)

    def __init__(self, parameters, **kwargs):
        if not isinstance(parameters, Outer):
            raise TypeError("expected instantiated parameters")
        super().__init__(parameters, **kwargs)
        self.stop_time = 2 * parameters.inner.x


@pytest.mark.parametrize("source", ["inline", "group"])
def test_custom_settings_constructor_sees_only_final_parameters(registry, source):
    _register_settings(registry, source, ConstructorSettings)
    cfg = registry.compose("checked", overrides=["settings.parameters.inner.x=5"])

    assert cfg.settings.stop_time is None
    assert instantiate(cfg).settings.stop_time == 10.0


@dataclasses.dataclass
class WiderSettings(TypedSettings):
    parameters: Any = dataclasses.field(default_factory=DerivedUnitOuter)


def test_settings_subclass_widening_parameters_merges_over_typed_base(registry):
    registry.register_group_option("settings", "wide", WiderSettings, default=True)
    _register_settings(registry, "inline", TypedSettings)

    cfg = registry.compose("checked", overrides=["settings.parameters.unit.leaf.x=5"])

    assert cfg.settings._target_ == f"{__name__}.WiderSettings"
    settings = instantiate(cfg).settings
    assert type(settings) is WiderSettings
    assert settings.parameters.unit.leaf.d == 10.0


def test_plain_settings_remain_structured(registry):
    _register_settings(registry, "inline", RunSettings(parameters=Outer()))
    cfg = registry.compose("checked")

    assert "_target_" not in cfg.settings
    assert OmegaConf.get_type(cfg.settings) is RunSettings
    assert instantiate(cfg).settings == RunSettings(parameters=Outer())


def test_plain_hydra_settings_schema_is_not_a_runtime_target(registry):
    schema = hydra_zen.make_config(bases=(RunSettings,), parameters=MISSING)
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    _register_settings(registry, "inline", schema)

    cfg = registry.compose("checked")

    assert "_target_" not in cfg.settings
    assert instantiate(cfg).settings.parameters == Outer()


@dataclasses.dataclass
class ConditionalSettings(RunSettings):
    parameters: Any = dataclasses.field(default_factory=Outer)

    def __post_init__(self):
        if self.stop_time is None:
            self.stop_time = 2 * self.parameters.inner.x


@pytest.mark.parametrize(("settings", "expected"), [(ConditionalSettings, 10.0), (ConditionalSettings(), 2.0)])
def test_precomputed_constructor_inputs_are_preserved_on_instances(registry, settings, expected):
    _register_settings(registry, "inline", settings)
    cfg = registry.compose("checked", overrides=["settings.parameters.inner.x=5"])

    assert instantiate(cfg).settings.stop_time == expected


@pytest.mark.parametrize("source", ["inline", "group"])
def test_settings_class_hook_runs_on_overridden_parameters(registry, source):
    _register_settings(registry, source, FactoryCheckedSettings)

    cfg = registry.compose("checked", overrides=["settings.parameters.block.x=4"])
    settings = instantiate(cfg).settings

    assert type(settings) is FactoryCheckedSettings
    assert settings.stop_time == 8.0


@pytest.mark.parametrize("source", ["inline", "group"])
@pytest.mark.parametrize("as_instance", [False, True], ids=["type", "instance"])
@pytest.mark.parametrize("kind", [DerivedSettings, DefaultedDerivedSettings, InheritedDerivedSettings])
def test_settings_compute_derived_fields_after_overrides(registry, source, as_instance, kind):
    _register_settings(registry, source, kind() if as_instance else kind)

    cfg = registry.compose("checked", overrides=["settings.parameters.block.x=4"])

    assert instantiate(cfg).settings.doubled == 16.0


@dataclasses.dataclass(kw_only=True)
class RequiredSettings(RunSettings):
    parameters: Any = dataclasses.field(default_factory=DerivedOuter)
    gain: float


@pytest.mark.parametrize("source", ["inline", "group"])
def test_settings_class_leaves_required_fields_for_overrides(registry, source):
    _register_settings(registry, source, RequiredSettings)

    assert OmegaConf.is_missing(registry.compose("checked").settings, "gain")
    cfg = registry.compose("checked", overrides=["settings.gain=3", "settings.parameters.block.x=4"])

    assert instantiate(cfg).settings == RequiredSettings(gain=3.0, parameters=DerivedOuter(block=Derived(x=4.0)))


@dataclasses.dataclass
class WithGain(RequiredSettings):
    def __post_init__(self) -> None:
        self.stop_time = self.gain * self.parameters.block.d


def test_settings_group_with_hook_merges_over_plain_inline_base(registry):
    registry.register_group_option("settings", "scaled", WithGain(gain=3.0), default=True)
    _register_settings(registry, "inline", RequiredSettings)

    cfg = registry.compose("checked", overrides=["settings.parameters.block.x=4"])

    assert instantiate(cfg).settings.stop_time == 24.0


@dataclasses.dataclass
class ComputedStopTime(RunSettings):
    parameters: Any = dataclasses.field(default_factory=DerivedOuter)
    stop_time: float | None = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        self.stop_time = self.parameters.block.d


@pytest.mark.parametrize("source", ["inline", "group"])
@pytest.mark.parametrize("settings", [ComputedStopTime, ComputedStopTime()], ids=["type", "instance"])
def test_settings_cannot_remove_an_inherited_constructor_field(registry, source, settings):
    with pytest.raises(ValueError, match="ComputedStopTime.*stop_time"):
        _register_settings(registry, source, settings)


@dataclasses.dataclass
class PositionalSettings(RunSettings):
    def __init__(self, parameters: Any, /, **kwargs: Any) -> None:
        super().__init__(parameters=parameters, **kwargs)


def test_settings_constructor_must_accept_field_keywords(registry):
    with pytest.raises(ValueError, match="PositionalSettings.*parameters"):
        registry.register_group_option("settings", "positional", PositionalSettings(DerivedOuter()))


@pytest.mark.parametrize("as_instance", [False, True], ids=["type", "instance"])
@pytest.mark.parametrize("group", ["settings/parameters", "settings/parameters/inner"])
def test_parameter_option_rejects_function_local_dataclasses(registry, group, as_instance):
    @dataclasses.dataclass
    class LocalInner(Inner):
        y: float = 2.0

    with pytest.raises(ValueError, match="LocalInner.*module scope"):
        registry.register_group_option(group, "local", LocalInner() if as_instance else LocalInner)


@pytest.mark.parametrize("source", ["inline", "group"])
@pytest.mark.parametrize("as_instance", [False, True], ids=["type", "instance"])
def test_settings_reject_function_local_subclasses(registry, source, as_instance):
    @dataclasses.dataclass
    class LocalSettings(RunSettings):
        def __post_init__(self) -> None:
            self.stop_time = 3.0

    settings = LocalSettings(parameters=Inner()) if as_instance else LocalSettings
    with pytest.raises(ValueError, match="LocalSettings.*module scope"):
        _register_settings(registry, source, settings)


def test_reused_settings_class_must_still_resolve_to_the_same_class(registry, monkeypatch):
    original = FactoryCheckedSettings
    registry.register_group_option("settings", "original", original)
    monkeypatch.setitem(globals(), "FactoryCheckedSettings", RunSettings)

    with pytest.raises(ValueError, match="FactoryCheckedSettings.*module scope"):
        registry.register_group_option("settings", "stale", original)


def test_inline_parameters_reject_a_nested_function_local_instance(registry):
    @dataclasses.dataclass
    class LocalInner(Inner):
        pass

    settings = RunSettings(parameters=Outer(inner=LocalInner()))
    with pytest.raises(ValueError, match="LocalInner.*module scope"):
        registry.create_run(model_name="M", model_path=Path("M.mo"), settings=settings)


@pytest.mark.parametrize("parameters", [
    hydra_zen.make_config(x=1.0),
    hydra_zen.make_config(x=1.0, hydra_convert="object", hydra_recursive=True),
    hydra_zen.builds(dict, x=1.0),
])
def test_generated_configs_remain_usable_as_settings_and_parameters(registry, parameters):
    registry.register_group_option("settings/parameters", "generated", parameters, default=True)
    _register_settings(registry, "inline", hydra_zen.make_config(bases=(RunSettings,), parameters=MISSING))

    cfg = registry.compose("checked", overrides=["settings.parameters.x=3"])
    assert hydra_zen.instantiate(cfg.settings).parameters["x"] == 3.0


def test_anonymous_dataclass_with_derived_values_cannot_pass_as_a_hydra_schema(registry):
    dynamic = dataclasses.make_dataclass("DynamicDrive", [], bases=(Derived,))

    with pytest.raises(ValueError, match="DynamicDrive.*module scope"):
        registry.register_group_option("settings/parameters", "dynamic", dynamic(x=2.0))


@pytest.mark.parametrize("as_instance", [False, True], ids=["type", "instance"])
def test_plain_schema_cannot_hide_a_function_local_parameter(registry, as_instance):
    @dataclasses.dataclass
    class LocalDerived(Derived):
        pass

    schema = hydra_zen.make_config(inner=LocalDerived())
    with pytest.raises(ValueError, match="LocalDerived.*module scope"):
        registry.register_group_option("settings/parameters", "wrapped", schema() if as_instance else schema)


def test_generated_settings_keep_hydra_conversion_flags_through_instantiation(registry):
    settings = hydra_zen.make_config(
        bases=(RunSettings,), parameters={"x": 1}, hydra_convert="object", hydra_recursive=True,
    )
    _register_settings(registry, "inline", settings)

    cfg = registry.compose("checked", overrides=["settings.parameters.x=3"])
    assert hydra_zen.instantiate(cfg.settings).parameters["x"] == 3
