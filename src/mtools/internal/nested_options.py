"""Store config group options so that they fit the nested defaults they fill.

hydra-zen turns every nested dataclass default of an option registered as a type into
a generated ``Builds_*`` node, which OmegaConf does not merge a plain instance into.
Such an option is stored as a mapping of its values where they fit the node.
Otherwise the field that receives it stays plain.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from functools import partial
from types import UnionType
from typing import Any, Union, cast, get_args, get_origin, get_type_hints

from hydra_zen import builds, get_target
from hydra_zen.wrapper import default_to_config
from omegaconf import MISSING

from mtools.internal.typed_slot_parameters import dataclass_value

#: A path that ends before its last name.
_ABSENT = object()
#: A path over a ``MISSING`` or ``None`` field that OmegaConf expands to a plain node.
_EXPANDED = object()


def is_plain_dataclass(value: object) -> bool:
    """Whether ``value`` is a dataclass instance without ``_target_``."""
    return dataclasses.is_dataclass(value) and not isinstance(value, type) and not hasattr(value, "_target_")


#: What was read from a config's values, by its id and a path; holds the config itself.
Memo = dict[tuple[int, str], tuple[object, object]]


def bare_packages(
    group_configs: Mapping[str, Mapping[str, object]], run_configs: Iterable[object], memo: Memo
) -> frozenset[str]:
    """Return the packages whose plain options are stored as bare values.

    A package qualifies when every value that can receive its options is a generated
    node of their type. The decision covers all of a package's plain options. A
    package also does not qualify when a plain option of an enclosing package that does
    not qualify, or the default such an option replaces, reaches it, or when the same
    holds for its own plain options and such a package inside it.

    Args:
        group_configs: Registered options by dotted package and option name.
        run_configs: Registered run configs, whose inline values also receive options.
        memo: Kept between calls, so that each option's values are read only once.
    """
    plain = {package for package, options in group_configs.items() if any(map(is_plain_dataclass, options.values()))}
    run_configs = list(run_configs)
    bare = {
        package for package in plain
        if _allows_bare(package, group_configs, memo)
        and not any(_inline_rejects(run, package, group_configs[package].values()) for run in run_configs)
    }
    # A mapping of values would not fit around or inside a plain field.
    links = [
        (outer, inner) for outer in plain for inner in plain
        if inner.startswith(f"{outer}.") and (
            any(
                _reaches(option, inner[len(outer) + 1:])
                for option in group_configs[outer].values() if is_plain_dataclass(option)
            )
            # The field that `outer` fills is plain as a whole, its default included.
            or any(
                _reaches(config, inner[len(around) + 1:])
                for around, options in group_configs.items() if outer.startswith(f"{around}.")
                for config in options.values() if _is_user_type(config)
            )
        )
    ]
    while dropped := {
        package for link in links for package, other in (link, link[::-1]) if package in bare and other not in bare
    }:
        bare -= dropped
    return frozenset(bare)


def overlap(package: str, other: str) -> bool:
    """Whether one dotted package contains the other, or both are the same."""
    return f"{package}.".startswith(f"{other}.") or f"{other}.".startswith(f"{package}.")


def _allows_bare(package: str, group_configs: Mapping[str, Mapping[str, object]], memo: Memo) -> bool:
    # A generated node rejects a dataclass type or `builds` node, which a plain field takes.
    if any(
        dataclasses.is_dataclass(option) and not is_plain_dataclass(option)
        for other, options in group_configs.items()
        if f"{other}.".startswith(f"{package}.")
        for option in options.values()
    ):
        return False
    shapes = [
        _remembered(memo, option, "", partial(_shape, option))
        for option in group_configs[package].values() if is_plain_dataclass(option)
    ]
    reached = False
    for outer, options in group_configs.items():
        if not package.startswith(f"{outer}."):
            continue
        for config in options.values():
            # Plain instances are settled by their own package; other options are unknown.
            if is_plain_dataclass(config):
                continue
            if not _is_user_type(config):
                return False
            path = package[len(outer) + 1:]
            default = _remembered(memo, config, path, partial(_default_shape, config, path))
            if default is _ABSENT:
                continue
            if default is None or any(shape != default for shape in shapes):
                return False
            reached = True
    return reached


def _inline_rejects(run_config: object, path: str, options: Iterable[object]) -> bool:
    """Whether the inline value of ``run_config`` at ``path`` takes no bare values.

    Only a generated node of the type of every plain option does: hydra-zen generates
    none for ``MISSING``, a field below a typed ``MISSING`` or a plain dataclass
    instance. A path that ends earlier does not count.
    """
    value = _walk(run_config, path)
    if value is _ABSENT:
        return False
    return not all(_is_node_of(value, option) for option in options if is_plain_dataclass(option))


def _is_node_of(node: object, option: object) -> bool:
    """Whether ``node`` is generated for the type of ``option``, nested nodes included."""
    if not (dataclasses.is_dataclass(node) and hasattr(node, "_target_")):
        return False
    return get_target(cast(Any, node)) is type(option) and all(
        _is_node_of(dataclass_value(node, field.name), value)
        for field in dataclasses.fields(cast(Any, option))
        if field.init and _is_instance(value := getattr(option, field.name))
    )


def _walk(config: object, path: str) -> object:
    """Follow ``path`` through a dataclass type, instance or generated node.

    OmegaConf expands a ``MISSING`` or ``None`` field annotated with a dataclass to a
    plain node of that dataclass, so the walk continues into the type's defaults.

    Returns:
        The value or default at ``path``; ``_EXPANDED`` when the path leads over or to
        such a field, or over a mapping; ``_ABSENT`` when it ends earlier, at a missing
        field, at a value that is no dataclass or mapping, or at an ``init=False``
        field, which a generated node leaves out and a plain one keeps.
    """
    plain = is_plain_dataclass(config)
    expanded = False
    for name in path.split("."):
        if isinstance(config, Mapping):
            if name not in config:
                return _ABSENT
            config, expanded = config[name], True
            continue
        if not dataclasses.is_dataclass(config):
            return _ABSENT
        if not any(field.name == name and (field.init or plain or expanded) for field in dataclasses.fields(config)):
            return _ABSENT
        value = dataclass_value(config, name)
        if value is None or isinstance(value, str) and value == MISSING:
            if typed := _dataclass_annotation(config, name):
                value, expanded = typed, True
        config = value
    return _EXPANDED if expanded else config


def _dataclass_annotation(config: object, name: str) -> type | None:
    """Return the dataclass that field ``name`` is annotated with, ``Optional`` included."""
    owner: Any = config if isinstance(config, type) else type(config)
    if hasattr(config, "_target_"):  # A generated node: annotated as its target is.
        owner = get_target(cast(Any, config))
    hint = get_type_hints(owner).get(name)
    if get_origin(hint) in (Union, UnionType):
        arguments = [argument for argument in get_args(hint) if argument is not type(None)]
        hint = arguments[0] if len(arguments) == 1 else None
    return hint if isinstance(hint, type) and dataclasses.is_dataclass(hint) else None


def _reaches(option: object, path: str) -> bool:
    """Whether ``option``, a plain instance or a type, has a value at ``path``; ``MISSING`` is none."""
    value = _walk(option, path)
    return not (value is _ABSENT or isinstance(value, str) and value == MISSING)


def _remembered(memo: Memo, config: object, path: str, read: Callable[[], object]) -> object:
    entry = memo.get((id(config), path))
    if entry is None or entry[0] is not config:
        entry = memo[id(config), path] = config, read()
    return entry[1]


def _default_shape(config: object, path: str) -> object:
    """Return the shape of the default at ``path``, or ``_ABSENT`` when the path ends earlier."""
    default = _walk(config, path)
    return default if default is _ABSENT else _shape(default)


def _shape(value: object) -> tuple[object, ...] | None:
    """Return the types of a plain dataclass instance and of the instances nested in it.

    An option fits the node generated for a default of the same shape. ``None`` fits
    no node: ``value`` is no plain instance, or holds one that is no field's value.
    """
    if not is_plain_dataclass(value):
        return None
    shape: list[object] = [type(value)]
    for field in dataclasses.fields(cast(Any, value)):
        if not field.init:
            continue
        item = getattr(value, field.name)
        if _is_instance(item):
            nested = _shape(item)
            if nested is None:
                return None
            shape.append(nested)
        elif _holds_dataclass(item):
            return None
        else:
            shape.append(())
    return tuple(shape)


def _is_instance(value: object) -> bool:
    return dataclasses.is_dataclass(value) and not isinstance(value, type)


def _holds_dataclass(value: object) -> bool:
    """Whether ``value`` is a dataclass instance or a container with one."""
    if isinstance(value, (int, float, str, bytes, type(None))):  # Fast for long tables.
        return False
    if isinstance(value, Mapping):
        return any(map(_holds_dataclass, value.values()))
    if isinstance(value, (Sequence, Set)):
        return any(map(_holds_dataclass, value))
    return _is_instance(value)


def bare_values(option: object) -> dict[str, object]:
    """Return the ``init`` values of a dataclass instance and its type as ``_target_``.

    The generated node has the same ``_target_``. Without a node, as when no outer option
    is selected, it still builds the type, and a plain field rejects it.
    """
    values: dict[str, object] = {"_target_": cast(Any, builds(type(option)))._target_}
    for field in dataclasses.fields(cast(Any, option)):
        if field.init:
            value = getattr(option, field.name)
            values[field.name] = bare_values(value) if is_plain_dataclass(value) else value
    return values


def plain_fields(config: object, nested_paths: Iterable[str]) -> frozenset[str]:
    """Return the fields of ``config`` whose default must stay a plain dataclass.

    Args:
        config: A registered group option.
        nested_paths: Dotted paths, relative to the option's package, of the groups
            that hold a plain option not stored as bare values.

    Returns:
        The ``nested_paths`` that lead over ``init`` fields whose defaults are dataclass
        instances without ``_target_``, leaving out those inside another of them.
        Empty unless ``config`` is a dataclass type written by the user.
    """
    if not _is_user_type(config):
        return frozenset()
    plain: set[str] = set()
    for path in sorted(nested_paths, key=lambda path: path.count(".")):
        if not any(path.startswith(f"{outer}.") for outer in plain) and _leads_over_plain_defaults(config, path):
            plain.add(path)
    return frozenset(plain)


def _is_user_type(config: object) -> bool:
    """Whether ``config`` is a dataclass type written by the user."""
    # A type generated by hydra-zen lives in `types` or has a `_target_` field.
    if not (isinstance(config, type) and dataclasses.is_dataclass(config)) or config.__module__ == "types":
        return False
    return all(field.name != "_target_" for field in dataclasses.fields(config))


def _leads_over_plain_defaults(config: object, path: str) -> bool:
    for name in path.split("."):
        if not any(field.name == name and field.init for field in dataclasses.fields(cast(type, config))):
            return False
        config = dataclass_value(config, name)
        if not is_plain_dataclass(config):
            return False
    return True


def with_plain_fields(config: type, plain: frozenset[str]) -> type:
    """Return the config to store for ``config`` so that its ``plain`` fields stay plain.

    Args:
        config: A registered group option.
        plain: The result of :func:`plain_fields` for ``config``.

    Returns:
        ``config`` itself when ``plain`` is empty. Otherwise the config hydra-zen
        generates for it, in which the plain fields are redeclared as written.
    """
    if not plain:
        return config
    return _redeclared(cast(type, default_to_config(config)), config, plain)


def _redeclared(generated: type, source: object, plain: Iterable[str]) -> type:
    """Subclass ``generated``, the config hydra-zen made of ``source``, to make ``plain`` paths plain.

    Args:
        generated: The generated config type.
        source: The dataclass type or instance ``generated`` was made of.
        plain: Dotted paths into ``source``.

    Returns:
        A subclass that redeclares only the first field of each path: as written
        where the path ends there, else as a generated node treated the same way.
    """
    inner: dict[str, list[str]] = {}
    for path in plain:
        name, _, rest = path.partition(".")
        inner.setdefault(name, []).extend([rest] if rest else [])

    hints = get_type_hints(source if isinstance(source, type) else type(source))
    nodes = {field.name: field.default for field in dataclasses.fields(generated)}
    # Redeclared rather than passed to `builds`, whose options share names such as `frozen`.
    redeclared: list[tuple[str, Any, Any]] = []
    for name, deeper in inner.items():
        if deeper:
            node = _redeclared(cast(type, nodes[name]), dataclass_value(source, name), deeper)
            redeclared.append((name, Any, dataclasses.field(default=node)))
        else:
            default = dataclasses.field(default_factory=partial(dataclass_value, source, name))
            redeclared.append((name, hints[name], default))

    stored = dataclasses.make_dataclass(generated.__name__, redeclared, bases=(generated,))
    # The store keeps a type from `types` unchanged; Python 3.12 would name this module.
    stored.__module__ = "types"
    return stored
