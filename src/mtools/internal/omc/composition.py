"""Resolve ``build.class_choices`` against OMC's instance trees and write them as redeclarations."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

# The type names the instance trees use for builtins, which have no class to inspect
# (getModelInstance of Real, Integer, Boolean, String or Clock never returns in OMC 1.27.2).
BUILTIN_TYPES = frozenset({"Real", "Integer", "Boolean", "String", "Clock", "enumeration"})
#: Starts a request for the instance of a class that the model names relative to where it is written.
LOOKUP = "qualifyPath("

#: A modification of an element, as the instance trees record it, and the class it is written in.
Modification = tuple[Mapping[str, Any], str]
#: The references being followed: the path of the instance they start at and the name.
_Followed = frozenset[tuple[tuple[str, ...], str]]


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
        problems: By path, one line per choice that names no slot or no class.
        needed: The classes whose instances are needed too. While any are, ``slots``
            and ``problems`` are incomplete: add those instances and resolve again.
        missing: For a path whose last element its class lacks in OMC's tree, the name of the
            class the element would be. OMC leaves out a class that isn't replaceable, so the
            instance of that name tells (``not_replaceable``); a path in ``problems`` too.
    """

    slots: Mapping[str, ResolvedSlot]
    problems: Mapping[str, str]
    needed: Sequence[str]
    missing: Mapping[str, str] = field(default_factory=dict)


def resolve_slots(
    model_name: str,
    class_choices: Mapping[str, str],
    instances: Mapping[str, Mapping[str, Any] | None],
    composed: str | None = None,
    slot_groups: Mapping[str, str] | None = None,
) -> Resolution:
    """Find the element each slot path names.

    Args:
        model_name: The model the paths start at.
        class_choices: Class name by slot path.
        instances: ``getModelInstance()`` by class name of the model, of each chosen class
            and of the classes asked for by an earlier call; ``None`` for a class that doesn't exist.
            The class of a redeclaration is asked for as ``qualifyPath(<scope>, <name>)``.
        composed: The wrapper that redeclares the choices resolved already, if ``model_name``
            is it. Its tree shows the redeclared components, and its classes are asked for as
            ``<wrapper>.<path>``, so ``class_choices`` holds only the paths to resolve.
        slot_groups: The Hydra group that sets each slot path, to name in the fix for a stale choice.
    """
    slots: dict[str, ResolvedSlot] = {}
    problems: dict[str, str] = {}
    needed: dict[str, None] = {}  # an ordered set
    missing: dict[str, str] = {}
    walk = _Walk(class_choices, instances, composed, slot_groups or {})
    for path in sorted(class_choices, key=_segments):
        try:
            slot = _resolve_path(path, instances[model_name], walk, problems, missing)
        except _Needed as request:
            needed[request.class_name] = None
        else:
            if slot is not None:
                slots[path] = slot
    return Resolution(slots, problems, list(needed), missing)


def not_replaceable(path: str) -> str:
    """The problem line of a choice for an element that isn't replaceable: a class, or a component
    declared without ``replaceable``."""
    return f"build.class_choices.{path}: '{_segments(path)[-1]}' is not replaceable"


def final_element(path: str) -> str:
    """The problem line of a choice for an element that is final."""
    return f"build.class_choices.{path}: '{_segments(path)[-1]}' is final"


def _resolve_path(
    path: str, node: Any, walk: _Walk, problems: dict[str, str], missing: dict[str, str]
) -> ResolvedSlot | None:
    """Walk ``path`` down from the model's instance ``node``.

    Returns the slot it names. Returns ``None`` after adding a line to ``problems``: for a path
    that names no element, a class that doesn't exist, a last element that isn't replaceable
    (a class OMC leaves out, a component or class declared without ``replaceable``, or one that
    a redeclaration in an ``extends`` clause or a modifier makes non-replaceable) and one that
    is ``final``; and silently for a path below a choice whose class doesn't exist. A last
    element that is missing is also added to ``missing``.

    Raises:
        _Needed: The instance of a class on the way hasn't been asked for.
    """
    segments = _segments(path)
    instance = _Instance(node)
    for depth, segment in enumerate(segments, start=1):
        instance = walk.expanded(instance)
        child = walk.child(instance, segment)
        if child is None:
            owner = _class_name(instance.node)
            parent = ".".join(segments[: depth - 1])
            if parent and parent in walk.class_choices:  # the class chosen for the parent lacks the element
                problems[path] = (
                    f"build.class_choices.{path}: '{parent}' is '{walk.class_choices[parent]}', "
                    f"which has no replaceable element '{segment}'; {walk.removal(path)}"
                )
            else:
                problems[path] = f"build.class_choices.{path}: '{owner}' has no element '{segment}'"
            # Only the slot itself: a path through a class that isn't replaceable can't be followed.
            if depth == len(segments) and _has_elements(instance.node):
                missing[path] = f"{owner}.{segment}"
            return None
        instance = child
        if instance.node is None:  # a choice names no class: paths below it are skipped, its line covers them
            if depth == len(segments):
                problems[path] = f"build.class_choices.{path}: class '{walk.class_choices[path]}' not found"
            return None
    if not instance.element:  # a short class that isn't replaceable
        problems[path] = not_replaceable(path)
        return None
    prefixes = instance.element.get("prefixes", {})
    if "replaceable" not in prefixes:
        problems[path] = not_replaceable(path)
        return None
    if prefixes.get("final") or instance.final:
        problems[path] = final_element(path)
        return None
    if instance.fixed:  # a redeclaration without ``replaceable`` that isn't final
        problems[path] = not_replaceable(path)
        return None
    restriction = None if instance.element["$kind"] == "component" else instance.element["restriction"]
    return ResolvedSlot(path, walk.class_choices[path], restriction)


@dataclass(frozen=True)
class _Instance:
    """An instance on the way down a path.

    Attributes:
        node: Its tree, or the name to ask for it by; ``None`` if it is chosen to be a class
            that doesn't exist.
        modifications: Of its elements, the outermost first.
        path: Element names from the model to it.
        element: The element it is an instance of; empty for the model.
        outer: The instance it is an element of; ``None`` for the model.
        final: Whether a redeclaration made the element ``final``, as ``redeclare final M = C``
            does for the element ``M`` declared without ``final``.
        fixed: Whether the outermost redeclaration of the element lacks ``replaceable``, as
            ``redeclare model M = C`` does: the element is no longer replaceable.
    """

    node: Any
    modifications: Sequence[Modification] = ()
    path: tuple[str, ...] = ()
    element: Mapping[str, Any] = field(default_factory=dict)
    outer: _Instance | None = None
    final: bool = False
    fixed: bool = False


class _Needed(Exception):
    """The instance of ``class_name`` is needed to walk on."""

    def __init__(self, class_name: str) -> None:
        super().__init__(class_name)
        self.class_name = class_name


@dataclass(frozen=True)
class _Walk:
    """Steps from instance to instance, with the classes chosen and redeclared on the way."""

    class_choices: Mapping[str, str]
    instances: Mapping[str, Mapping[str, Any] | None]
    composed: str | None = None
    slot_groups: Mapping[str, str] = field(default_factory=dict)

    def removal(self, path: str) -> str:
        """How to drop the choice at ``path``: by its group where it has one."""
        if (group := self.slot_groups.get(path)) is not None:
            return f"remove it with ~{group}"
        return f"remove '{path}' from build.class_choices"

    def expanded(self, instance: _Instance) -> _Instance:
        """``instance`` with its tree: where OMC only names the class, its elements are in the
        class's own instance.

        Raises:
            _Needed: That instance hasn't been asked for.
        """
        node = instance.node
        if not isinstance(node, str) or node in BUILTIN_TYPES:
            return instance
        if node not in self.instances:
            raise _Needed(node)
        return replace(instance, node=self.instances[node] or node)

    def child(self, instance: _Instance, name: str, followed: _Followed = frozenset()) -> _Instance | None:
        """The instance of the element ``name`` of the expanded ``instance``, or ``None``.

        ``followed`` are the references being resolved, which a redeclaration can't use again.
        """
        found = _elements(instance.node).get(name)
        path = (*instance.path, name)
        prefix = ".".join(path)
        # What the wrapper makes of a class, which OMC only says when asked for it by name.
        in_wrapper = None
        if self.composed is not None and (found is None or found[0]["$kind"] != "component"):
            in_wrapper = self._class_in_wrapper(prefix)
        if found is None:  # OMC's tree leaves out a short class that isn't replaceable
            return None if in_wrapper is None else _Instance(in_wrapper, path=path, outer=instance)
        element, inherited, declared = found
        outer = [*_of_element(instance.modifications, name), *inherited]
        final, fixed = _final_redeclaration(outer), _fixed_redeclaration(outer)
        brought: Sequence[Modification] = ()
        node: Any
        if in_wrapper is not None:
            modifications, node = declared, in_wrapper
        elif self.composed is None and prefix in self.class_choices:
            modifications = declared  # OMC drops the outer modifications of what is redeclared
            node = self.instances[self.class_choices[prefix]]
        else:
            modifications = [*_of_element(instance.modifications, name), *inherited, *declared]
            node, brought = self._element_class(element, modifications, instance, followed)
        return _Instance(node, [*_with_redeclaring(modifications), *brought], path, element, instance, final, fixed)

    def _class_in_wrapper(self, prefix: str) -> str | None:
        """The name to ask for the class at ``prefix`` of the wrapper by; ``None`` if there is
        none, as under a component, whose classes OMC doesn't look up.

        Raises:
            _Needed: Its instance hasn't been asked for.
        """
        name = f"{self.composed}.{prefix}"
        if name not in self.instances:
            raise _Needed(name)
        return None if self.instances[name] is None else name

    def _element_class(
        self,
        element: Mapping[str, Any],
        modifications: list[Modification],
        outer: _Instance,
        followed: _Followed,
    ) -> tuple[Any, Sequence[Modification]]:
        """The instance node of an element of ``outer`` that keeps its class (the tree, or what to
        ask for it by) and the modifications that come with a class passed on to it."""
        # OMC's tree shows a redeclared component, but a redeclared class as it was declared.
        if element["$kind"] != "component":
            if (redeclaration := _redeclared(modifications)) is None:
                return element["baseClass"], ()
            scope, name = redeclaration
            # A name of an element on the way here stands for the class in effect there, which
            # looking the name up from outside (qualifyPath) doesn't see.
            if (passed_on := self._referenced(outer, scope, name, followed)) is not None:
                return passed_on.node, passed_on.modifications
            builtin = name.lstrip(".")
            lookup = builtin if builtin in BUILTIN_TYPES else f"{LOOKUP}{scope}, {name})"
            if self.instances.get(lookup, {}) is None:  # left to the build
                return element["baseClass"], ()
            return lookup, ()
        # An enumeration literal is a component without a type, and has no elements.
        node = element.get("type", element)
        if element.get("condition") is False:  # OMC cuts a disabled component's tree short
            return _class_name(node), ()
        return node, ()

    def _referenced(self, instance: _Instance, scope: str, name: str, followed: _Followed) -> _Instance | None:
        """The instance that ``name``, written in ``scope``, stands for if it starts with a class
        element that ``scope`` has, in ``instance`` or in one around it; else ``None``. So too for a
        reference among those already ``followed`` (a class redeclared as itself), or one that
        leads nowhere. A class that extends ``scope`` may redeclare that element, but an element
        of its own with that name isn't the one meant."""
        segments = _segments(name)
        while scope:  # names are looked up in the class they are written in, then in those around it
            enclosing: _Instance | None = instance
            while enclosing is not None:
                if _is_class(_class_node(enclosing.node, scope), segments[0]):
                    reference = (enclosing.path, name)
                    if reference in followed:
                        return None
                    return self._follow(enclosing, segments, followed | {reference})
                enclosing = enclosing.outer
            scope = scope.rpartition(".")[0]
        return None

    def _follow(self, instance: _Instance, segments: list[str], followed: _Followed) -> _Instance | None:
        """The instance at ``segments`` below the expanded ``instance``, or ``None``."""
        for segment in segments:
            if instance.node is None:  # a choice names no class
                break
            child = self.child(self.expanded(instance), segment, followed)
            if child is None:
                return None
            instance = child
        return instance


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


def _of_element(modifications: Sequence[Modification], name: str) -> list[Modification]:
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


def _final_redeclaration(modifications: Sequence[Modification]) -> bool:
    """Whether one of ``modifications`` redeclares its element with ``final``."""
    for tree, _ in modifications:
        value = tree.get("$value")
        if isinstance(value, Mapping) and value.get("prefixes", {}).get("final"):
            return True
    return False


def _fixed_redeclaration(modifications: Sequence[Modification]) -> bool:
    """Whether the outermost redeclaration in ``modifications`` is without ``replaceable``."""
    for tree, _ in modifications:
        value = tree.get("$value")
        if isinstance(value, Mapping) and "redeclare" in value.get("prefixes", {}):
            return "replaceable" not in value["prefixes"]
    return False


def _redeclared(modifications: list[Modification]) -> tuple[str, str] | None:
    """The scope and the class name, as written in the source, of the outermost redeclaration in
    ``modifications``."""
    for tree, scope in modifications:
        value = tree.get("$value")
        if isinstance(value, Mapping) and value.get("$kind") == "class" and "baseClass" in value:
            return scope, value["baseClass"]
    return None


def _scope(node: Mapping[str, Any]) -> str:
    """The class to look the names in the modifications of ``node`` up from."""
    name: str = node["name"]
    prefixes = node.get("prefixes", {})
    if "replaceable" in prefixes or "redeclare" in prefixes:
        # The tree of a short class (``model N = M(...)``), written in the class around it.
        return name.rpartition(".")[0] or name
    return name


def _class_node(node: Any, name: str) -> Any:
    """The part of an instance node that holds the elements of the class ``name``: the node
    itself or one of those it extends; ``None`` if it holds none."""
    if not isinstance(node, Mapping):
        return None
    if node["name"] == name:
        return node
    bases = (element["baseClass"] for element in node.get("elements", ()) if element["$kind"] == "extends")
    return next(filter(None, (_class_node(base, name) for base in bases)), None)


def _is_class(node: Any, name: str) -> bool:
    """Whether an instance node has a class element ``name``."""
    found = _elements(node).get(name)
    return found is not None and found[0]["$kind"] == "class"


def _has_elements(node: Any) -> bool:
    """Whether an instance node is a class (not a builtin type or an enumeration literal)."""
    if isinstance(node, str):
        return node not in BUILTIN_TYPES
    return isinstance(node, Mapping) and "restriction" in node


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
