"""Registry setup for the ``Composition`` model, whose slots take interchangeable classes."""

import dataclasses
from pathlib import Path

import hydra_zen

from mtools.hydra_registry import HydraZenRegistry

MODEL = Path(__file__).parents[2] / "omc_backend" / "models" / "Composition.mo"
CLASSES = {"one": "Composition.One", "two": "Composition.Two"}


@dataclasses.dataclass
class NoParameters:
    """Parameter dataclass without any parameter."""


def composition_registry(*slots: str) -> HydraZenRegistry:
    """Return a registry in which each of ``slots`` offers the options ``one`` (default) and ``two``."""
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": NoParameters()}, default="default")
    for slot in slots:
        registry.register_slot(slot, CLASSES, default="one")
    return registry
