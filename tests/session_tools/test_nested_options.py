"""Group options that fill a nested ``default_factory`` field."""

import dataclasses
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
