"""Resolve ``build.class_choices`` against OMC's instance trees and write them as redeclarations."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# The type names the instance trees use for builtins, which have no class to inspect
# (getModelInstance of Real, Integer, Boolean, String or Clock never returns in OMC 1.27.2).
BUILTIN_TYPES = frozenset({"Real", "Integer", "Boolean", "String", "Clock", "enumeration"})
#: Starts a request for the instance of a class that the model names relative to where it is written.
LOOKUP = "qualifyPath("

#: A modification of an element, as the instance trees record it, and the class it is written in.
Modification = tuple[Mapping[str, Any], str]


@dataclass(frozen=True)
class ResolvedSlot:
    """A replaceable element and the class chosen for it.

    Attributes:
        path: Dotted element names from the model to the slot.
        class_name: Fully qualified name of the chosen class.
        restriction: ``None`` for a component slot; the class restriction (``"model"``,
            ``"package"``, ...) for a class slot.
    """

    path: str
    class_name: str
    restriction: str | None


@dataclass(frozen=True)
class Resolution:
    """How far the slot paths could be resolved.

    Attributes:
        slots: The resolved slots by path.
        problems: One line per choice that names no slot or no class.
        needed: The classes whose instances are needed too. While any are, ``slots``
            and ``problems`` are incomplete: add those instances and resolve again.
    """

    slots: Mapping[str, ResolvedSlot]
    problems: Sequence[str]
    needed: Sequence[str]


def resolve_slots(
    model_name: str, class_choices: Mapping[str, str], instances: Mapping[str, Mapping[str, Any] | None]
) -> Resolution:
    """Find the element each slot path names.

    Args:
        model_name: The model the paths start at.
        class_choices: Class name by slot path.
        instances: ``getModelInstance()`` by class name of the model, of each chosen class
            and of the classes asked for by an earlier call; ``None`` for a class that doesn't exist.
            The class of a redeclaration is asked for as ``qualifyPath(<scope>, <name>)``.
    """
    slots: dict[str, ResolvedSlot] = {}
    problems: list[str] = []
    needed: dict[str, None] = {}  # an ordered set
    for path in sorted(class_choices, key=_segments):
        slot = _resolve_path(path, instances[model_name], class_choices, instances, problems, needed)
        if slot is not None:
            slots[path] = slot
    return Resolution(slots, problems, list(needed))


def _resolve_path(
    path: str,
    node: Any,
    class_choices: Mapping[str, str],
    instances: Mapping[str, Mapping[str, Any] | None],
    problems: list[str],
    needed: dict[str, None],
) -> ResolvedSlot | None:
    """Walk ``path`` down from the model's instance ``node``.

    Returns the slot it names. Returns ``None`` after adding a line to ``problems`` or a
    class to ``needed``, and for a path below a choice whose class doesn't exist.
    """
    segments = _segments(path)
    modifications: list[Modification] = []  # of the elements of node, the outermost first
    restriction = None
    for depth, segment in enumerate(segments, start=1):
        # Where OMC only names the class, its elements are in the class's own instance.
        if isinstance(node, str) and node not in BUILTIN_TYPES:
            if node not in instances:
                needed[node] = None
                return None
            node = instances[node] or node
        found = _elements(node).get(segment)
        if found is None:
            problems.append(f"build.class_choices.{path}: '{_class_name(node)}' has no element '{segment}'")
            return None
        element, inherited, declared = found
        restriction = None if element["$kind"] == "component" else element["restriction"]
        prefix = ".".join(segments[:depth])
        if prefix in class_choices:
            modifications = declared  # OMC drops the outer modifications of what is redeclared
            node = instances[class_choices[prefix]]
            if node is None:
                if prefix == path:  # paths below it are skipped: this line covers them
                    problems.append(f"build.class_choices.{path}: class '{class_choices[path]}' not found")
                return None
        else:
            modifications = [*_of_element(modifications, segment), *inherited, *declared]
            node = _element_class(element, modifications, instances)
        modifications = _with_redeclaring(modifications)
    return ResolvedSlot(path, class_choices[path], restriction)


def _element_class(
    element: Mapping[str, Any],
    modifications: list[Modification],
    instances: Mapping[str, Mapping[str, Any] | None],
) -> Any:
    """The instance node of an element that keeps its class: the tree, or what to ask for it by."""
    # OMC's tree shows a redeclared component, but a redeclared class as it was declared.
    if element["$kind"] != "component":
        lookup = _redeclared(modifications)
        if lookup is not None and instances.get(lookup, {}) is not None:  # else left to the build
            return lookup
        return element["baseClass"]
    # An enumeration literal is a component without a type, and has no elements.
    node = element.get("type", element)
    if element.get("condition") is False:  # OMC cuts a disabled component's tree short
        return _class_name(node)
    return node


def redeclare_modifier(slots: Mapping[str, ResolvedSlot]) -> str:
    """Return the modifiers that redeclare ``slots``, without the outer parentheses.

    Each chosen class is written with a leading dot: OMC would look it up in the model first.
    """
    return _modifiers(slots, [])


def _modifiers(slots: Mapping[str, ResolvedSlot], prefix: list[str]) -> str:
    """The modifiers of the element at ``prefix``, one per child that holds or leads to a slot."""
    depth = len(prefix)
    paths = map(_segments, slots)
    names = sorted({path[depth] for path in paths if len(path) > depth and path[:depth] == prefix})
    modifiers = []
    for name in names:
        children = _modifiers(slots, [*prefix, name])
        arguments = f"({children})" if children else ""
        slot = slots.get(".".join([*prefix, name]))
        if slot is None:
            modifiers.append(f"{name}{arguments}")
        elif slot.restriction is None:
            modifiers.append(f"redeclare .{slot.class_name} {name}{arguments}")
        else:
            modifiers.append(f"redeclare {slot.restriction} {name} = .{slot.class_name}{arguments}")
    return ", ".join(modifiers)


def _segments(path: str) -> list[str]:
    return path.split(".")


def _of_element(modifications: list[Modification], name: str) -> list[Modification]:
    """The parts of ``modifications`` that modify the element ``name``."""
    return [part for tree, scope in modifications for part in _modification(tree.get(name), scope)]


def _modification(tree: Any, scope: str) -> list[Modification]:
    """``tree`` as a modification written in ``scope``; a plain value modifies no element."""
    return [(tree, scope)] if isinstance(tree, Mapping) else []


def _with_redeclaring(modifications: list[Modification]) -> list[Modification]:
    """``modifications`` with those that their redeclarations bring along (``= C(<these>)``)."""
    parts: list[Modification] = []
    for tree, scope in modifications:
        parts.append((tree, scope))
        if isinstance(value := tree.get("$value"), Mapping):
            parts += _modification(value.get("modifiers"), scope)
    return parts


def _redeclared(modifications: list[Modification]) -> str | None:
    """What to ask for to get the class of the outermost redeclaration in ``modifications``."""
    for tree, scope in modifications:
        value = tree.get("$value")
        if isinstance(value, Mapping) and value.get("$kind") == "class" and "baseClass" in value:
            name = value["baseClass"]  # as written in the source
            builtin = name.lstrip(".")
            return builtin if builtin in BUILTIN_TYPES else f"{LOOKUP}{scope}, {name})"
    return None


def _scope(node: Mapping[str, Any]) -> str:
    """The class to look the names in the modifications of ``node`` up from."""
    name: str = node["name"]
    prefixes = node.get("prefixes", {})
    if "replaceable" in prefixes or "redeclare" in prefixes:
        # The tree of a short class (``model N = M(...)``), written in the class around it.
        return name.rpartition(".")[0] or name
    return name


def _class_name(node: Any) -> str:
    """The class of an instance node, which OMC prints as a tree or only as its name."""
    return node if isinstance(node, str) else node["name"]


def _elements(node: Any) -> dict[str, tuple[Mapping[str, Any], list[Modification], list[Modification]]]:
    """The elements of an instance node by name, inherited ones included.

    Each comes with its modifications by the ``extends`` clauses it is inherited through,
    the outermost first, and those of its declaration.
    """
    elements: dict[str, tuple[Mapping[str, Any], list[Modification], list[Modification]]] = {}
    if isinstance(node, Mapping):
        for element in node.get("elements", ()):
            if element["$kind"] == "extends":
                for name, (inherited, outer, declared) in _elements(element["baseClass"]).items():
                    extends = _modification(element.get("modifiers", {}).get(name), _scope(node))
                    elements[name] = (inherited, [*extends, *outer], declared)
            elif "name" in element:
                if element["$kind"] == "class" and "baseClass" not in element:  # defined in place
                    element = {**element, "baseClass": f"{node['name']}.{element['name']}"}
                declared = _modification(element.get("modifiers"), _scope(node))
                elements[element["name"]] = (element, [], declared)
    return elements
