"""Inspect receiving dataclasses before Hydra merges typed slot options."""

import dataclasses
from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import TypeVar, get_type_hints

from omegaconf import MISSING

T = TypeVar("T")


@dataclasses.dataclass(frozen=True)
class GroupSelection:
    """Default option names and whether Hydra allows selecting other options."""

    names: tuple[str, ...]
    selectable: bool

    def options(self, registered: Mapping[str, T]) -> Mapping[str, T]:
        if self.selectable:
            return registered
        return {name: registered[name] for name in self.names if name in registered}

    def has_default(self, options: Collection[str]) -> bool:
        return bool(self.names) and all(name in options for name in self.names)


def group_entries(
    defaults: Sequence[object], packages: Mapping[str, str]
) -> Iterator[tuple[str, str, GroupSelection]]:
    """Yield each group, its effective package and its selection, including relocations."""
    def target(group: str, package: str) -> str:
        if not package:
            return packages.get(group, group.replace("/", "."))
        return group.replace("/", ".") if package == "_group_" else package.removeprefix("_global_.")

    for entry in defaults:
        if isinstance(entry, dict):
            for key, option in entry.items():
                group, _, package = key.removeprefix("override ").removeprefix("optional ").partition("@")
                if option is None:
                    names: tuple[str, ...] = ()
                elif isinstance(option, str):
                    names = (option,)
                elif isinstance(option, list) and all(isinstance(name, str) for name in option):
                    names = tuple(option)
                else:
                    continue
                group = group.lstrip("/")
                yield group, target(group, package), GroupSelection(names, selectable=True)
        elif isinstance(entry, str):
            config, _, package = entry.partition("@")
            group, slash, option = config.rpartition("/")
            if group and slash:
                group = group.lstrip("/")
                yield group, target(group, package), GroupSelection((option,), selectable=False)


def group_selections(
    defaults: Sequence[object], packages: Mapping[str, str]
) -> dict[str, GroupSelection]:
    """Read group defaults and fixed config entries at their registered packages."""
    selections: dict[str, GroupSelection] = {}
    for group, target, selection in group_entries(defaults, packages):
        if group in packages and target != packages[group]:
            continue
        previous = selections.get(group)
        if previous is not None:
            selection = GroupSelection(previous.names + selection.names, previous.selectable or selection.selectable)
        selections[group] = selection
    return selections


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
