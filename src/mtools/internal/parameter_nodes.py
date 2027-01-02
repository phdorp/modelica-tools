"""Separate Hydra schemas from runtime parameters and settings (ADR 0010)."""

from __future__ import annotations

import dataclasses
import inspect
import sys
from copy import copy
from enum import Enum
from functools import partial
from pathlib import Path
from types import UnionType
from typing import Any, Optional, Union, get_args, get_origin, get_type_hints

from hydra_zen import MISSING, ZenField

from mtools.session_config import RunSettings


def _check_importable(cls: type) -> None:
    """Require Hydra to be able to resolve the class by its qualified name."""
    obj: Any = sys.modules.get(cls.__module__)
    for name in cls.__qualname__.split("."):
        obj = getattr(obj, name, None)
    if obj is not cls:
        raise ValueError(
            f"Hydra cannot import {cls.__module__}.{cls.__qualname__}. "
            "Define the class at module scope and keep its name bound to it."
        )


def _plain_schema(cls: type) -> bool:
    # make_config uses the synthetic module "types". On Python 3.11
    # make_dataclass does too, so exclude classes that compute their own
    # values. Hydra's composition and conversion fields use init=False.
    return (
        cls.__module__ == "types"
        and dataclasses.is_dataclass(cls)
        and not hasattr(cls, "_target_")
        and not hasattr(cls, "__post_init__")
        and all(f.init or f.name in {"defaults", "_convert_", "_recursive_"} for f in dataclasses.fields(cls))
    )


def _parameter_type(cls: Any) -> bool:
    if not isinstance(cls, type) or not dataclasses.is_dataclass(cls) or hasattr(cls, "_target_"):
        return False
    if _plain_schema(cls):
        return False
    _check_importable(cls)
    return True


def _check_schema_values(value: Any) -> None:
    """Check concrete values inside a plain schema without rewriting its field types."""
    if isinstance(value, dict):
        for item in value.values():
            _check_schema_values(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_schema_values(item)
    elif dataclasses.is_dataclass(value) and not hasattr(value, "_target_"):
        cls = value if isinstance(value, type) else type(value)
        if not _plain_schema(cls):
            _check_importable(cls)
        if not isinstance(value, type):
            for field in dataclasses.fields(value):
                if field.init:
                    _check_schema_values(getattr(value, field.name))


def _target_schema(cls: type, bases: tuple[type, ...], fields: list[Any]) -> type:
    """Keep the original type on the schema, outside the configurable fields."""
    path = f"{cls.__module__}.{cls.__qualname__}"
    target = ("_target_", str, dataclasses.field(default=path, init=False))
    return dataclasses.make_dataclass(
        f"{cls.__name__}Config", [target, *fields], bases=bases, kw_only=True,
        namespace={"__mtools_source__": cls},
    )


def schema_source(schema: type) -> type:
    """Return the runtime class behind a generated schema, or the original type."""
    return vars(schema).get("__mtools_source__", schema)


def _check_constructor(cls: type, bases: tuple[type, ...]) -> None:
    # OmegaConf keeps inherited keys when merging a subclass. A narrowed
    # constructor could never accept the merged config.
    inherited = {f.name for base in bases for f in dataclasses.fields(base) if f.init}
    arguments = {f.name for f in dataclasses.fields(cls) if f.init}
    removed = inherited - arguments
    if removed:
        raise ValueError(f"{cls.__qualname__} removes inherited constructor fields: {', '.join(sorted(removed))}")
    try:
        inspect.signature(cls).bind(**dict.fromkeys(arguments))
    except TypeError as exc:
        raise ValueError(f"{cls.__qualname__} cannot be built from its dataclass fields: {exc}") from exc


def dataclass_value(config: object, name: str) -> object:
    """Read an instance field or materialize the default on a dataclass type."""
    if not dataclasses.is_dataclass(config):
        raise ValueError(f"{name!r} must come from a dataclass")
    for field in dataclasses.fields(config):
        if field.name != name:
            continue
        if not isinstance(config, type):
            return getattr(config, name)
        if field.default is not dataclasses.MISSING:
            return field.default
        if field.default_factory is not dataclasses.MISSING:
            return field.default_factory()
        break
    return MISSING


class ParameterNodes:
    """Share a node class per parameter type within one registry.

    OmegaConf compares class identities on merge. Both the receiving field and
    its options need the same class, even when registered in different orders.
    """

    def __init__(self) -> None:
        self._nodes: dict[type, type] = {}
        # SimulationRun.settings requires this structured base. Its descendants
        # are schemas with the same inheritance graph as the runtime classes.
        self._settings: dict[type, type] = {RunSettings: RunSettings}

    def _annotation(self, hint: Any) -> Any:
        if _parameter_type(hint):
            return self._node_type(hint)
        origin = get_origin(hint)
        args = get_args(hint)
        if origin in (Union, UnionType):
            if type(None) in args and len(args) == 2:
                return Optional[self._annotation(next(arg for arg in args if arg is not type(None)))]
            # ZenField widens these unions to Any. OmegaConf can check them.
            if all(arg in (int, float, bool, str, bytes, type(None))
                   or (isinstance(arg, type) and issubclass(arg, (Enum, Path))) for arg in args):
                return hint
        if origin in (list, tuple, dict) and args:
            return origin[tuple(self._annotation(arg) for arg in args)]
        return ZenField(hint=hint).hint

    def _node_type(self, cls: type) -> type:
        if cls in self._nodes:
            return self._nodes[cls]
        bases = tuple(self._node_type(base) for base in cls.__bases__ if _parameter_type(base))
        _check_constructor(cls, bases)
        # builds(populate_full_signature=True) evaluates factories even for
        # explicit instances. ZenField normalizes hints without reading defaults.
        hints = get_type_hints(cls)
        fields: list[tuple[str, Any, Any]] = []
        for field in dataclasses.fields(cls):
            if field.init:
                hint = self._annotation(hints[field.name])
                default = dataclasses.field(default_factory=partial(self._default, cls, field.name))
                fields.append((field.name, hint, default))
        node = _target_schema(cls, bases, fields)
        self._nodes[cls] = node
        return node

    def _default(self, cls: type, name: str) -> Any:
        return self.convert(dataclass_value(cls, name))

    def option(self, value: Any) -> Any:
        """Only a class registered directly as an option supplies its defaults."""
        if _parameter_type(value):
            return self._node_type(value)()
        if isinstance(value, type) and _plain_schema(value):
            # Store the snapshot we validate so factories run only once.
            value = value(**{f.name: dataclass_value(value, f.name) for f in dataclasses.fields(value) if f.init})
        return self.convert(value)

    def _explicit_target(self, cls: type) -> type:
        """Adapt typed missing parents without changing the caller's field options."""
        if getattr(cls, "__dataclass_params__").frozen:
            return cls
        missing = [f for f in dataclasses.fields(cls) if isinstance(f.default, str) and f.default == MISSING]
        if not missing:
            return cls
        hints = get_type_hints(cls)
        fields = [
            (f.name, self._annotation(hints[f.name]), copy(f))
            for f in missing if _parameter_type(hints[f.name])
        ]
        return dataclasses.make_dataclass(cls.__name__, fields, bases=(cls,)) if fields else cls

    def convert(self, value: Any) -> Any:
        """Convert constructor inputs only, so post-init runs after all overrides."""
        if isinstance(value, type):
            if _parameter_type(value):
                return self._node_type(value)
            if dataclasses.is_dataclass(value) and hasattr(value, "_target_"):
                return self._explicit_target(value)
            return value
        if _parameter_type(type(value)):
            return self._node_type(type(value))(**{
                f.name: self.convert(getattr(value, f.name)) for f in dataclasses.fields(value) if f.init
            })
        if _plain_schema(type(value)):
            _check_schema_values(value)
        if isinstance(value, (list, tuple)):
            return [self.convert(item) for item in value]
        if isinstance(value, dict):
            return {key: self.convert(item) for key, item in value.items()}
        return value

    def _settings_type(self, cls: type[RunSettings]) -> type:
        if _plain_schema(cls) or hasattr(cls, "_target_"):
            return cls
        _check_importable(cls)
        if cls in self._settings:
            return self._settings[cls]
        # hydra_zen.make_config creates a structured schema in the synthetic
        # types module. There is no importable settings target to call.
        if cls.__module__ == "types" and not _parameter_type(cls):
            return cls
        bases = tuple(self._settings_type(base) for base in cls.__bases__ if issubclass(base, RunSettings))
        _check_constructor(cls, bases)
        hints = get_type_hints(cls)
        hints["parameters"] = self._annotation(hints["parameters"])
        fields = [(f.name, hints[f.name]) for f in dataclasses.fields(cls) if f.init]
        node = _target_schema(cls, bases, fields)
        self._settings[cls] = node
        return node

    def settings(self, settings: Any) -> Any:
        """Snapshot constructor inputs without invoking a user's settings class."""
        cls = settings if isinstance(settings, type) else type(settings)
        if not issubclass(cls, RunSettings) or hasattr(cls, "_target_"):
            return settings
        schema = self._settings_type(cls)
        # A settings class can leave required fields for Hydra overrides.
        values = {f.name: dataclass_value(settings, f.name) for f in dataclasses.fields(settings) if f.init}
        values["parameters"] = self.convert(values["parameters"])
        return schema(**values)
