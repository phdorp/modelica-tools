"""Resolve ``build.class_choices`` against OMC's instance trees and write them as redeclarations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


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


def composition_class_name(model_name: str) -> str:
    """Return the class name of the composed build of ``model_name``."""
    return model_name.replace(".", "_") + "_mtools_composition"


def resolve_slots(
    model_name: str, class_choices: Mapping[str, str], instances: Mapping[str, Mapping[str, Any] | None]
) -> tuple[dict[str, ResolvedSlot], list[str]]:
    """Find the element each slot path names.

    Args:
        model_name: The model the paths start at.
        class_choices: Class name by slot path.
        instances: ``getModelInstance()`` of the model and of each chosen class by class
            name; ``None`` for a class that doesn't exist.

    Returns:
        The slots by path, and one problem line per choice that names none.
    """
    slots: dict[str, ResolvedSlot] = {}
    problems: list[str] = []
    for path in sorted(class_choices, key=_segments):
        segments = _segments(path)
        node: Any = instances[model_name]
        for depth, segment in enumerate(segments, start=1):
            element = _elements(node).get(segment)
            if element is None:
                name = node if isinstance(node, str) else node["name"]
                problems.append(f"build.class_choices.{path}: '{name}' has no element '{segment}'")
                break
            restriction = None if element["$kind"] == "component" else element["restriction"]
            prefix = ".".join(segments[:depth])
            if prefix in class_choices:
                node = instances[class_choices[prefix]]
                if node is None:
                    if prefix == path:  # paths below it are skipped: this line covers them
                        problems.append(f"build.class_choices.{path}: class '{class_choices[path]}' not found")
                    break
            else:
                # A class defined in place has no baseClass: nothing to look into.
                node = element.get("type" if element["$kind"] == "component" else "baseClass", segment)
        else:
            slots[path] = ResolvedSlot(path, class_choices[path], restriction)
    return slots, problems


def redeclare_modifier(slots: Mapping[str, ResolvedSlot]) -> str:
    """Return the modifiers that redeclare ``slots``, without the outer parentheses."""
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
            modifiers.append(f"redeclare {slot.class_name} {name}{arguments}")
        else:
            modifiers.append(f"redeclare {slot.restriction} {name} = {slot.class_name}{arguments}")
    return ", ".join(modifiers)


def _segments(path: str) -> list[str]:
    return path.split(".")


def _elements(node: Any) -> dict[str, Mapping[str, Any]]:
    """The elements of an instance node by name, inherited ones included."""
    elements: dict[str, Mapping[str, Any]] = {}
    if isinstance(node, Mapping):
        for element in node.get("elements", ()):
            if element["$kind"] == "extends":
                elements.update(_elements(element["baseClass"]))
            elif "name" in element:
                elements[element["name"]] = element
    return elements
