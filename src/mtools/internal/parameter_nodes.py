"""Translate parameter dataclasses into compatible Hydra target configs (ADR 0010)."""

from __future__ import annotations

import dataclasses
import inspect
import sys
from copy import copy
from functools import partial
from types import UnionType
from typing import Any, Optional, Union, get_args, get_origin, get_type_hints

from hydra_zen import MISSING, ZenField

from mtools.internal.typed_slot_parameters import dataclass_value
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


def _target_field(cls: type) -> tuple[str, type, Any]:
    path = f"{cls.__module__}.{cls.__qualname__}"
    return "_target_", str, dataclasses.field(default=path, init=False)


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


class ParameterNodes:
    """Share a node class per parameter type within one registry.

    OmegaConf compares class identities on merge. Both the receiving field and
    its options need the same class, even when registered in different orders.
    """

    def __init__(self) -> None:
        self._nodes: dict[type, type] = {}
        self.sources: dict[type, type] = {}
        self._settings: dict[type, type] = {}

    def _annotation(self, hint: Any) -> Any:
        if _parameter_type(hint):
            return self._node_type(hint)
        origin = get_origin(hint)
        args = get_args(hint)
        if origin in (Union, UnionType) and type(None) in args and len(args) == 2:
            return Optional[self._annotation(next(arg for arg in args if arg is not type(None)))]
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
        fields: list[tuple[str, Any, Any]] = [_target_field(cls)]
        for field in dataclasses.fields(cls):
            if field.init:
                hint = self._annotation(hints[field.name])
                default = dataclasses.field(default_factory=partial(self._default, cls, field.name))
                fields.append((field.name, hint, default))
        node = dataclasses.make_dataclass(f"{cls.__name__}Config", fields, bases=bases, kw_only=True)
        self._nodes[cls] = node
        self.sources[node] = cls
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

    def convert(self, value: Any) -> Any:
        """Convert constructor inputs only, so post-init runs after all overrides."""
        if isinstance(value, type):
            if _parameter_type(value):
                return self._node_type(value)
            # Explicit target configs can have a typed, missing parent which
            # OmegaConf expands when a group fills a field below it.
            if dataclasses.is_dataclass(value) and hasattr(value, "_target_"):
                missing = [
                    (f.name, self._annotation(f.type), MISSING)
                    for f in dataclasses.fields(value)
                    if isinstance(f.default, str) and f.default == MISSING and _parameter_type(f.type)
                ]
                if missing:
                    return dataclasses.make_dataclass(value.__name__, missing, bases=(value,))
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
        bases = tuple(self._settings_type(base) for base in cls.__bases__ if issubclass(base, RunSettings))
        _check_constructor(cls, bases)
        hints = get_type_hints(cls)
        annotation = self._annotation(hints["parameters"])
        node: type = cls
        has_derived_fields = any(not field.init for field in dataclasses.fields(cls))
        if annotation != hints["parameters"] or hasattr(cls, "__post_init__") or has_derived_fields:
            # Mirror the settings hierarchy for OmegaConf merges. The user's
            # hook and derived fields belong only to the instantiated target.
            hints["parameters"] = annotation
            fields = [(f.name, hints[f.name]) for f in dataclasses.fields(cls) if f.init]
            node = dataclasses.make_dataclass(
                cls.__name__, [_target_field(cls), *fields], bases=bases, kw_only=True,
            )
        self._settings[cls] = node
        return node

    def settings(self, settings: Any) -> Any:
        """Keep RunSettings structured and convert just its parameters."""
        cls = settings if isinstance(settings, type) else type(settings)
        if not issubclass(cls, RunSettings):
            return settings
        cls = self._settings_type(cls)
        if cls is type(settings):
            result: Any = copy(settings)
            result.parameters = self.convert(result.parameters)
            return result
        # A settings class can leave required fields for Hydra overrides.
        values = {f.name: dataclass_value(settings, f.name) for f in dataclasses.fields(settings) if f.init}
        values["parameters"] = self.convert(values["parameters"])
        return cls(**values)
