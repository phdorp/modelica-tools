"""Inspect receiving dataclasses before Hydra merges typed slot options."""

import dataclasses
from collections.abc import Sequence
from typing import get_type_hints

from omegaconf import MISSING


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


def check_receiving_field(
    parameters: object, segments: Sequence[str], expected: type, *, source: str, path: str
) -> None:
    """Require the terminal field's annotation and default to match `expected`."""
    prefix = f"{source}: {path} requires annotation {expected.__qualname__} and an exact base instance as default"
    owner = parameters
    for index, name in enumerate(segments):
        if isinstance(owner, type) or not dataclasses.is_dataclass(owner):
            raise ValueError(f"{prefix}; {'.'.join(segments[:index]) or 'parameters'} is not a dataclass instance")
        field = next((f for f in dataclasses.fields(owner) if f.name == name), None)
        if field is None:
            raise ValueError(f"{prefix}; no dataclass field {'.'.join(segments[:index + 1])!r}")
        value = getattr(owner, name, MISSING)
        if index == len(segments) - 1:
            try:
                hint = get_type_hints(type(owner), include_extras=True)[name]
            except Exception as exc:
                raise ValueError(f"{prefix}; could not resolve the field annotation: {exc}") from exc
            if hint is not expected:
                raise ValueError(f"{prefix}; found annotation {hint!r}")
            if type(value) is not expected:
                raise ValueError(f"{prefix}; found default {value!r} of type {type(value).__qualname__}")
        owner = value
