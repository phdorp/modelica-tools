"""Group options that fill a nested ``default_factory`` field."""

import dataclasses
from collections.abc import Sequence
from pathlib import Path

import hydra_zen
import pytest

from mtools.hydra_registry import HydraZenRegistry
from mtools.internal.run_config import instantiate


@dataclasses.dataclass
class Inner:
    x: float = 1.0


@dataclasses.dataclass
class Outer:
    inner: Inner = dataclasses.field(default_factory=Inner)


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
