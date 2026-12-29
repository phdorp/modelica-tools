"""Group options that fill a nested ``default_factory`` field."""

import dataclasses
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional, cast

import hydra
import hydra_zen
import pytest
from hydra.core.config_store import ConfigStore
from hydra.errors import ConfigCompositionException
from hydra_zen import MISSING

from mtools.errors import ConfigError
from mtools.hydra_registry import HydraZenRegistry, SlotOption, SlotRef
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


def test_experiment_override_fills_default_factory_field(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    run_config = _experiment_run(registry)
    registry.register_experiment(
        name="filled", base_run_config=run_config, overrides={"settings/parameters/inner": Inner(x=3.0)}
    )

    cfg = registry.compose_experiment("filled")

    assert cfg.settings.parameters.inner.x == 3.0
    assert registry.compose("run").settings.parameters.inner.x == 1.0


def test_experiment_selects_an_option_of_an_unlisted_group(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    registry.register_group_options("settings/parameters/inner", {"two": Inner(x=2.0), "four": Inner(x=4.0)})
    run_config = _experiment_run(registry)
    registry.register_experiment(
        name="two", base_run_config=run_config, selections={"settings/parameters/inner": "two"}
    )

    selected = registry.compose_experiment("two")
    overridden = registry.compose_experiment("two", overrides=["settings/parameters/inner=four"])

    assert selected.settings.parameters.inner.x == 2.0
    assert overridden.settings.parameters.inner.x == 4.0


def test_experiment_selection_wins_over_an_override_of_an_unlisted_group(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    registry.register_group_option("settings/parameters/inner", "two", Inner(x=2.0))
    registry.register_experiment(
        name="both", base_run_config=_experiment_run(registry),
        selections={"settings/parameters/inner": "two"}, overrides={"settings/parameters/inner": Inner(x=3.0)},
    )

    assert registry.compose_experiment("both").settings.parameters.inner.x == 2.0


def test_experiment_override_of_a_listed_group_replaces_its_option(registry):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    registry.register_group_option("settings/parameters/inner", "sub", Sub(x=2.0), default=True)
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/inner": Inner(x=3.0)},
    )

    assert registry.compose_experiment("filled").settings.parameters.inner == {"x": 3.0}


def test_experiment_applies_the_deeper_of_two_unlisted_groups_last(registry):
    registry.register_group_option("settings/parameters", "root", BlockOuter(), default=True)
    registry.register_experiment(
        name="both", base_run_config=_experiment_run(registry),
        overrides={
            "settings/parameters/unit/leaf": Inner(x=5.0),
            "settings/parameters/unit": Block(leaf=Inner(x=9.0), k=6.0),
        },
    )

    unit = registry.compose_experiment("both").settings.parameters.unit

    assert (unit.leaf.x, unit.k) == (5.0, 6.0)


def test_experiment_does_not_append_a_block_over_a_listed_group_inside_it(registry):
    registry.register_group_option("settings/parameters", "root", BlockOuter(), default=True)
    registry.register_group_option("settings/parameters/unit/leaf", "five", Inner(x=5.0), default=True)
    registry.register_experiment(
        name="unit", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/unit": Block(leaf=Inner(x=9.0))},
    )

    with pytest.raises(ConfigCompositionException, match="No match in the defaults list"):
        registry.compose_experiment("unit")


def test_experiment_does_not_append_over_slot_parameters(registry):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    registry.register_slot(SlotRef("inner", Inner), {"lib": SlotOption("Lib.A", Inner(x=5.0))}, default="lib")
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/inner": Inner(x=3.0)},
    )

    with pytest.raises(ConfigCompositionException, match="No match in the defaults list"):
        registry.compose_experiment("filled")


@pytest.mark.parametrize("listed_first", [False, True])
def test_experiment_overrides_the_group_when_one_run_config_lists_it(registry, listed_first):
    registry.register_group_option("settings/parameters", "outer", Outer, default=True)
    group = "settings/parameters/inner"
    registry.register_group_option(group, "sub", Sub(x=2.0))
    runs = {"unlisted": None, "listed": {group: "sub"}}
    names = sorted(runs, reverse=not listed_first)
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry, names[0], runs[names[0]]),
        overrides={group: Inner(x=3.0)},
    )
    _experiment_run(registry, names[1], runs[names[1]])

    assert registry.compose_experiment("filled", run_config="listed").settings.parameters.inner == {"x": 3.0}
    with pytest.raises(ConfigCompositionException, match="No match in the defaults list"):
        registry.compose_experiment("filled", run_config="unlisted")


def test_experiment_overrides_a_group_that_an_option_lists(registry):
    outer = hydra_zen.make_config(inner=Inner(), hydra_defaults=["_self_", {"inner": "two"}])
    registry.register_group_option("settings/parameters", "outer", outer, default=True)
    registry.register_group_option("settings/parameters/inner", "two", Inner(x=2.0))
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/inner": Inner(x=3.0)},
    )

    assert registry.compose_experiment("filled").settings.parameters.inner.x == 3.0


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


def test_unchanged_options_are_not_queued_again(registry):
    registry.register_group_option("settings/parameters", "outer", Outer)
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
    # The fallback does not recompute `init=False` values.
    exact = type(leaf) is Inner and type(block) is not SubStage
    assert unit.d == (4.0 if exact else 2.0)
    assert unit.k == (0.0 if block is None else 1.0)
    assert type(unit) is (Stage if block is None else type(block))


@pytest.mark.parametrize("to_hydra_store", [False, True], ids=["compose", "hydra_store"])
def test_a_later_subclass_option_moves_the_group_to_the_fallback(registry, to_hydra_store):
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
            registry.add_to_hydra_store(overwrite_ok=True)

        for name, option in {"exact": Inner(x=2.0), "sub": Sub(x=3.0)}.items():
            override = [f"settings/parameters/inner={name}"]
            if to_hydra_store:
                with hydra.initialize(version_base=None, config_path=None):
                    cfg = hydra.compose("run", overrides=override)
            else:
                cfg = registry.compose("run", overrides=override)
            assert instantiate(cfg).settings.parameters == Outer(inner=option)


@pytest.mark.parametrize("listed", [False, True], ids=["unlisted", "listed"])
def test_experiment_override_recomputes_a_derived_block(registry, listed):
    registry.register_group_option("settings/parameters", "outer", DerivedOuter, default=True)
    if listed:
        registry.register_group_option("settings/parameters/block", "two", Derived(x=2.0), default=True)
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/block": Derived(x=3.0)},
    )

    cfg = registry.compose_experiment("filled")

    assert instantiate(cfg).settings.parameters.block.d == 6.0


def test_unchanged_bare_options_are_not_queued_again(registry):
    registry.register_group_option("settings/parameters", "outer", Outer)
    registry.register_group_option("settings/parameters/inner", "plain", Inner())
    with config_store_scope():
        registry.add_to_hydra_store()
        registry.register_group_option("settings/parameters/unrelated", "plain", Inner())

        registry.add_to_hydra_store()


def _select_other_with_two(registry: HydraZenRegistry, package: str) -> dict[str, str]:
    registry.register_group_option(package, "two", Inner(x=2.0))
    return {"settings/parameters": "other", package: "two"}


def test_outer_mapping_option_takes_the_plain_option(registry):
    registry.register_group_option("settings/parameters", "typed", Outer, default=True)
    registry.register_group_option("settings/parameters", "other", {"_target_": f"{__name__}.Outer"})
    selections = _select_other_with_two(registry, "settings/parameters/inner")

    cfg = _compose(registry, selections=selections)

    assert instantiate(cfg).settings.parameters == Outer(inner=Inner(x=2.0))


def test_outer_builds_option_of_another_type_rejects_the_plain_option(registry):
    registry.register_group_option("settings/parameters", "typed", Outer, default=True)
    outer = hydra_zen.builds(Outer, inner=Sub(), populate_full_signature=True)
    registry.register_group_option("settings/parameters", "other", outer)
    selections = _select_other_with_two(registry, "settings/parameters/inner")

    with pytest.raises(ConfigCompositionException, match="Merge error"):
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
    # The expanded plain node never computes `d`, with or without bare values.
    with pytest.raises(ConfigError, match="unit.d"):
        instantiate(cfg)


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


def test_option_does_not_lose_derived_values_in_an_unregistered_run_config(registry):
    outer = dataclasses.make_dataclass("OuterDerivedMissing", [("block", Derived, MISSING)])
    registry.register_group_option("settings/parameters", "outer", DerivedOuter)
    registry.register_group_option("settings/parameters/block", "plain", Derived(x=2.0))
    run_config = registry.build_run_config(
        base=SimulationRun, build=Build(model_path=Path("M.mo"), model_name="M"),
        settings=RunSettings(parameters=outer()), selections={"settings/parameters/block": "plain"},
    )

    with registry.activated(run_config=run_config), pytest.raises(ConfigCompositionException):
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


@dataclasses.dataclass
class Unresolved:
    inner: Inner = dataclasses.field(default_factory=Inner)
    note: "Optional[Unresolvable]" = None  # type: ignore[name-defined]


def test_a_failed_new_form_keeps_the_stored_option(registry):
    registry.register_group_option("settings/parameters", "outer", Unresolved, default=True)
    registry.register_group_option("settings/parameters/inner", "exact", Inner(x=2.0))

    # A subclass moves the group to the fallback, which needs the annotations of the outer option.
    with pytest.raises(NameError):
        registry.register_group_option("settings/parameters/inner", "sub", Sub())

    assert registry.store["settings/parameters", "outer"] is not None


@pytest.mark.parametrize("late", [False, True], ids=["before_the_experiment", "after_the_experiment"])
def test_an_option_with_its_own_defaults_can_follow_an_experiment(registry, late):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    registry.register_group_option("settings/parameters/inner", "two", Inner(x=2.0))
    listing = hydra_zen.make_config(inner=Inner(), hydra_defaults=["_self_", {"inner": "two"}])

    def register_listing():
        registry.register_group_option("settings/parameters", "listing", listing)

    if not late:
        register_listing()
    registry.register_experiment(
        name="filled", base_run_config=_experiment_run(registry),
        overrides={"settings/parameters/inner": Inner(x=3.0)},
    )
    if late:
        register_listing()

    cfg = registry.compose_experiment("filled", overrides=["settings/parameters=listing"])

    assert cfg.settings.parameters.inner.x == 3.0


def test_experiment_does_not_add_a_global_group(registry):
    registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
    registry.register_group_option("settings/parameters/inner", "two", Inner(x=2.0), default=True)
    registry.register_group_name("_global_", "scenario")
    registry.register_group_option("scenario", "s", {"settings": {"parameters": {"inner": {"x": 9.0}}}})
    registry.register_experiment(
        name="global", base_run_config=_experiment_run(registry), selections={"scenario": "s"}
    )

    with pytest.raises(ConfigCompositionException, match="No match in the defaults list"):
        registry.compose_experiment("global")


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


@pytest.mark.parametrize(
    ("group", "option"),
    [
        ("settings/parameters", NoInitOuter()),
        ("settings", RunSettings(parameters=cast(Any, {"block": Derived(x=5.0)}))),
    ],
    ids=["init_false_field", "mapping"],
)
def test_instance_option_holds_the_block_in_another_way(registry, group, option):
    registry.register_group_option("settings/parameters", "typed", DerivedOuter)
    registry.register_group_option(group, "instance", option, default=True)
    registry.register_group_option("settings/parameters/block", "plain", Derived(x=2.0))

    cfg = _compose(registry, selections={"settings/parameters/block": "plain"})

    assert cfg.settings.parameters.block.d == 4.0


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
