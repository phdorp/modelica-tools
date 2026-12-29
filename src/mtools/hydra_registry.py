from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import (TYPE_CHECKING, Any, Generic, Optional, TypeAlias, TypeVar,
                    cast, overload)

import hydra
import hydra_zen
from hydra.core.global_hydra import GlobalHydra
from hydra_zen import MISSING, ZenStore
from hydra_zen.typing._implementations import DefaultsList
from omegaconf import DictConfig

import mtools.internal.hydra_state as hydra_state
import mtools.session_config as session_config
from mtools.internal.nested_options import (Memo, bare_packages, bare_values,
                                            is_plain_dataclass, overlap,
                                            plain_fields, with_plain_fields)
from mtools.internal.typed_slot_parameters import (GroupSelection,
                                                   check_receiving_field,
                                                   dataclass_value,
                                                   group_selections)

if TYPE_CHECKING:
    from hydra_zen.typing._implementations import DataClass
    from typing_extensions import TypeVar as TypeVarWithDefault

    P_co = TypeVarWithDefault("P_co", covariant=True, default=Any)
else:
    P_co = TypeVar("P_co", covariant=True)

P = TypeVar("P")

#: Hydra group under which experiments are registered.
EXPERIMENT_GROUP = "experiment"

#: A run config: the Hydra config *type* created by :meth:`HydraZenRegistry.create_run`,
#: :meth:`HydraZenRegistry.build_run_config`, or an equivalent ``hydra_zen.make_config`` call.
RunConfig: TypeAlias = type[session_config.SimulationRun]


def _run_config_defaults(run_config: object) -> list | None:
    """Best-effort extraction of the Hydra defaults list from a run config.

    Args:
        run_config: Run config type or instance to inspect.

    Returns:
        The defaults list, or ``None`` when the config shape is not
        introspectable (non-dataclass or no ``defaults`` field).
    """
    try:
        if isinstance(run_config, type) and dataclasses.is_dataclass(run_config):
            field = run_config.__dataclass_fields__.get("defaults")
            if field is None:
                return None
            if field.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
                return list(field.default_factory())  # type: ignore[operator]
            if isinstance(field.default, list):
                return list(field.default)
            return None
        if dataclasses.is_dataclass(run_config) and not isinstance(run_config, type):
            defaults = getattr(run_config, "defaults", None)
            return list(defaults) if isinstance(defaults, list) else None
    except Exception:
        return None
    return None


def _defaults_include_group(defaults: list, group: str) -> bool:
    """Check whether a Hydra defaults list references ``group``.

    Handles plain entries (``{"experiment": None}``, ``"experiment"``) and
    override entries (``{"override /experiment": ...}``).

    Args:
        defaults: Hydra defaults list to inspect.
        group: Group name to look for (e.g. ``"experiment"``).

    Returns:
        Whether any entry references the group.
    """
    candidates = {group, group.replace(".", "/")}
    for entry in defaults:
        if isinstance(entry, dict):
            keys = {key.removeprefix("override /") for key in entry}
            normalized = {key.replace(".", "/") for key in keys} | keys
            if candidates & normalized:
                return True
        elif isinstance(entry, str) and entry != "_self_":
            if entry in candidates or entry.replace(".", "/") in candidates:
                return True
    return False


def _has_defaults(config: object) -> bool:
    """Whether a group option brings a Hydra defaults list of its own."""
    return "defaults" in (config if isinstance(config, Mapping) else getattr(config, "__dataclass_fields__", {}))


@dataclasses.dataclass(frozen=True)
class ExperimentSpec:
    """Declarative definition of one experiment.

    A spec can be registered against any number of registries via
    :meth:`HydraZenRegistry.register_experiments`, so the same experiment set
    can be replayed for a candidate model and a reference model.

    Attributes:
        name: Experiment name registered under the ``experiment`` group.
        overrides: Mapping of hierarchy path to config instance, replacing the
            selected group's default.
        selections: Mapping of hierarchy path to group option name; ``None``
            drops the group's default for this experiment only.
    """

    #: Experiment name registered under the ``experiment`` group.
    name: str
    #: Mapping of hierarchy path to config instance.
    overrides: Mapping[str, DataClass] | None = None
    #: Mapping of hierarchy path to group option name; ``None`` drops the group's default.
    selections: Mapping[str, str | None] | None = None


@dataclasses.dataclass(frozen=True)
class SlotRef(Generic[P]):
    """A dotted slot path and the exact dataclass type of its receiving field."""

    dotted_path: str
    parameter_dataclass_type: type[P]


@dataclasses.dataclass(frozen=True)
class SlotOption(Generic[P_co]):
    """One option of a slot: a class, optionally with the parameters it brings.

    Passed as a value of ``options`` in :meth:`HydraZenRegistry.register_slot`.
    It validates nothing itself; ``register_slot`` checks ``parameters``.

    Attributes:
        class_name: Fully qualified name of the class the option selects.
        parameters: Dataclass instance filling ``settings.parameters.<slot path>`` while
            the option is selected; ``None`` for an option without parameters.
    """

    #: Fully qualified name of the class the option selects.
    class_name: str
    #: Dataclass instance placed at the slot path in ``settings.parameters``, or ``None``.
    parameters: P_co | None = None


class HydraZenRegistry:
    """Registry for hierarchical Hydra configuration and experiment definitions.

    This class wraps a ``hydra_zen.ZenStore`` and provides helpers for:

    1. Registering config options under hierarchical group paths.
    2. Building Hydra defaults lists from selected group options.
    3. Creating and registering run and experiment configurations.
    """

    def __init__(self, store: ZenStore | None = None):
        """Initialize the registry.

        Args:
            store: Optional pre-configured ``ZenStore``. If omitted, a new
                ``hydra_zen.ZenStore`` instance is created.
        """
        self._store = store or hydra_zen.ZenStore()
        self._group_stores: dict[str, hydra_zen.ZenStore] = {}
        # Map from Hydra group identifier -> normalized package path. This
        # enables detecting when the same Hydra group name is attempted to
        # be reused for a different package, which would cause collisions in
        # Hydra's config store. We enforce uniqueness of group identifiers
        # across packages below in `register_group_option`.
        self._group_names: dict[str, str] = {}
        # Map from normalized package path -> Hydra group identifier. This
        # must be populated in advance via `register_group_name` so that
        # options can later be attached to the package using the registered
        # group identifier as an alias.
        self._package_to_group: dict[str, str] = {}
        self._hydra_defaults: dict[str, str | None] = {}
        # Map from slot group (``build/slot/<name>``) to the slot's class path,
        # in registration order. Slots fill ``build.class_choices``.
        self._slots: dict[str, str] = {}
        # Map from slot group to its options by name, every option a ``SlotOption``.
        self._slot_options: dict[str, dict[str, SlotOption[Any]]] = {}
        self._typed_slots: dict[str, SlotRef[Any]] = {}
        # Map from normalized package path -> option name -> registered config, so
        # the slot parameter check can inspect the options of ``settings`` groups.
        self._group_configs: dict[str, dict[str, Any]] = {}
        # Map from (package path, option name) -> the form of the stored option (see
        # `_stored_form`), to store it again when a registration changes it.
        self._stored_forms: dict[tuple[str, str], tuple[frozenset[str], bool]] = {}
        # What `bare_packages` has read from option values, so it reads them once.
        self._memo: Memo = {}
        # Map from registered run config name to the run config type, so
        # callers (e.g. multirun sweeps) can retrieve it without keeping
        # their own reference.
        self._run_configs: dict[str, RunConfig] = {}
        # Map from experiment name to the tuple of run configs it binds to
        # (every registered run config whose defaults include the experiment
        # group). Immutable tuples so callers cannot mutate the binding.
        self._experiment_bases: dict[str, tuple[RunConfig, ...]] = {}
        # Default run config per experiment, used when compose_experiment /
        # get_experiment_run_config are called without an explicit run config.
        self._experiment_default_run_config: dict[str, RunConfig] = {}
        # Pre-built Hydra defaults list per experiment, adapted to the run configs on every rebind.
        self._experiment_defaults: dict[str, list] = {}

    @property
    def store(self) -> ZenStore:
        """Return the underlying ``ZenStore`` instance.

        Returns:
            The wrapped ``ZenStore``.
        """
        return self._store

    @staticmethod
    def _normalize_path(hierarchy_path: str) -> str:
        """Normalize a hierarchy path to dot notation.

        Slashes are converted to dots, surrounding dots and whitespace are
        removed, and empty segments are discarded.

        Args:
            hierarchy_path: Hierarchy path to normalize.

        Returns:
            The normalized dot-delimited path.

        Raises:
            ValueError: If the input does not contain any non-empty segments.
        """
        normalized = hierarchy_path.strip().replace("/", ".").strip(".")
        parts = [part for part in normalized.split(".") if part]
        if not parts:
            raise ValueError("hierarchy_path must contain at least one non-empty segment")
        return ".".join(parts)

    def _group_name(self, hierarchy_path: str) -> str:
        """Convert a hierarchy path to Hydra group notation.

        Args:
            hierarchy_path: Hierarchy path in slash or dot notation.

        Returns:
            The normalized group path using slash separators.
        """
        return self._normalize_path(hierarchy_path).replace(".", "/")

    def register_group_name(self, package: str, group_name: Optional[str] = None) -> str:
        """Register an explicit Hydra group identifier for a package.

        This method binds a normalized `package` path to a single Hydra
        group identifier. The mapping must be created before registering
        options for that package via `register_group_option`.

        Args:
            package: Package path in slash or dot notation to register.
            group_name: Optional explicit Hydra group identifier to use. If
                omitted, the normalized package path is used as the group
                identifier.

        Returns:
            The normalized group identifier that was registered.

        Raises:
            ValueError: If the chosen `group_name` is already registered to a
                different package or is the group of a registered slot, or if
                the `package` is already registered to a different group
                identifier.
        """
        normalized_path = self._normalize_path(package)
        group_id = group_name or self._group_name(normalized_path)

        # Check for conflicts: group_id -> package and package -> group_id
        if group_id in self._group_names or group_id in self._slots:
            raise ValueError(f"Hydra group name '{group_id}' is already registered")

        if normalized_path in self._package_to_group:
            raise ValueError(f"Hydra package name '{package}' is already registered")

        # Record the two-way mapping.
        self._group_names[group_id] = normalized_path
        self._package_to_group[normalized_path] = group_id
        return group_id


    def register_group_option(
        self, group_id: str, name: str, config: DataClass | type[DataClass], default: bool = False
    ):
        """Register a named option under a hierarchical config group.

        The ``group_id`` argument may be either:
        - a previously-registered Hydra group identifier (as returned by
          ``register_group_name``), or
        - a package path (slash or dot notation) that was previously bound
          to a group identifier via ``register_group_name``.

        The method resolves ``group_id`` to the normalized package path and
        the canonical group identifier. If the provided ``group_id`` cannot
        be resolved to a registered mapping, ``ValueError`` is raised and
        the caller should first call ``register_group_name``.

        Args:
            group_id: Either the Hydra group identifier or the package path
                corresponding to a previously-registered group.
            name: Name of the option to register within the group.
            config: Config object or factory to register in the group's
                ``ZenStore``. To fill a nested parameter block of another
                option, register a plain dataclass instance, not a
                ``hydra_zen.builds`` node. Do not change it afterwards.
            default: Adds option to the hydra default list.

        Raises:
            ValueError: If ``group_id`` is the group of a registered slot
                (``build/slot/<name>``), which only ``register_slot`` fills.
        """

        # Prefer interpreting `group_id` as an explicit registered group
        # identifier. If present, look up the associated package path.
        if group_id in self._group_names:
            normalized_path = self._group_names[group_id]
            canonical_group = group_id
        else:
            normalized_path = self._normalize_path(group_id)
            if normalized_path not in self._package_to_group:
                self.register_group_name(package=normalized_path, group_name=self._group_name(normalized_path))
            canonical_group = self._package_to_group[normalized_path]

        # Reuse or create the ZenStore for this package's normalized path.
        if normalized_path not in self._group_stores:
            self._group_stores[normalized_path] = self._store(group=canonical_group, package=normalized_path)

        options = {**self._group_configs.get(normalized_path, {}), name: config}
        group_configs = {**self._group_configs, normalized_path: options}
        bare = bare_packages(group_configs, self._run_configs.values(), self._memo)
        # Stored first: the store rejects a repeated name before anything is recorded.
        self._store_option(normalized_path, name, config, self._stored_form(normalized_path, config, group_configs, bare))
        self._group_configs = group_configs
        self._store_changed_options(bare)
        if _has_defaults(config):
            # An experiment adds no group while an option may list it.
            for experiment in list(self._experiment_defaults):
                self._rebind_experiment(experiment)

        if default:
            if canonical_group in self._hydra_defaults:
                raise ValueError(f"The `group_id` {canonical_group} is already present in the defaults list.")
            else:
                self._hydra_defaults[canonical_group] = name

    def _store_option(
        self, package: str, name: str, config: Any, form: tuple[frozenset[str], bool], *, replace: bool = False
    ) -> None:
        """Store a group option in the ``form`` that :meth:`_stored_form` returns."""
        plain, bare = form
        # Built first: a failure leaves the old entry in place.
        stored = bare_values(config) if bare else with_plain_fields(config, plain)
        if replace:
            self._group_stores[package].delete_entry(self._package_to_group[package], name)
        self._group_stores[package](stored, name=name)
        self._stored_forms[package, name] = form

    def _stored_form(
        self, package: str, config: Any, group_configs: Mapping[str, Mapping[str, Any]], bare: frozenset[str]
    ) -> tuple[frozenset[str], bool]:
        """Return the fields an option keeps plain and whether it is stored as bare values."""
        prefix = f"{package}."
        nested = [
            other[len(prefix):] for other, options in group_configs.items()
            if other.startswith(prefix) and other not in bare and any(map(is_plain_dataclass, options.values()))
        ]
        return plain_fields(config, nested), package in bare and is_plain_dataclass(config)

    def _store_changed_options(self, bare: frozenset[str]) -> None:
        """Store again the options whose form a registration changed, given the ``bare`` packages."""
        # Only those: an entry stored again is queued again for Hydra's global store.
        for (package, name), stored_form in list(self._stored_forms.items()):
            config = self._group_configs[package][name]
            form = self._stored_form(package, config, self._group_configs, bare)
            if form != stored_form:
                self._store_option(package, name, config, form, replace=True)

    def register_group_options(
        self,
        group_id: str,
        options: Mapping[str, DataClass | type[DataClass]],
        default: Optional[str] = None,
    ) -> None:
        """Register several named options under one hierarchical group.

        This is a batch convenience wrapper around ``register_group_option``
        for the common case where a package exposes a set of interchangeable
        options and one of them is the default.

        Args:
            group_id: Either the Hydra group identifier or the package path
                corresponding to a previously-registered group.
            options: Mapping of option name to config object or factory.
            default: Name of the option to add to the Hydra defaults list.
                When ``None`` (the default), no option is selected.

        Raises:
            ValueError: If ``default`` is not one of the provided ``options``.
        """
        if default is not None and default not in options:
            raise ValueError(
                f"default option {default!r} is not among the registered options {sorted(options)}"
            )

        for name, config in options.items():
            self.register_group_option(group_id, name=name, config=config, default=(name == default))

    @overload
    def register_slot(
        self,
        path: SlotRef[P],
        options: Mapping[str, str | SlotOption[P]],
        *,
        default: str | None = None,
        name: str | None = None,
    ) -> str: ...

    @overload
    def register_slot(
        self,
        path: str,
        options: Mapping[str, str | SlotOption[None]],
        *,
        default: str | None = None,
        name: str | None = None,
    ) -> str: ...

    def register_slot(
        self,
        path: str | SlotRef[Any],
        options: Mapping[str, str | SlotOption[Any]],
        *,
        default: str | None = None,
        name: str | None = None,
    ) -> str:
        """Register a slot: a choice among class names that fills ``build.class_choices``.

        Each option is stored in the group ``build/slot/<name>``; selecting an
        option sets ``build.class_choices[path]`` to its class name and, for a
        :class:`SlotOption` with ``parameters``, places those parameters at ``path`` in
        ``settings.parameters``. Every slot is in the defaults list (``None`` without
        a ``default``), after every other group and after the slots it contains.

        Args:
            path: Dotted path of the slot in the model, the key in ``class_choices``,
                or a :class:`SlotRef` binding the path to its parameter dataclass.
            options: Mapping of option name to the fully qualified class name or to a
                :class:`SlotOption`. Options with parameters require a :class:`SlotRef`.
            default: Name of the option selected by default; ``None`` selects none.
            name: Group name of the slot. Defaults to the lower-cased last
                segment of ``path``. An explicit name is used verbatim; only a
                derived name is lower-cased, so ``name="Law"`` and a slot ``law``
                are distinct groups.

        Returns:
            The slot's Hydra group, ``build/slot/<name>``.

        Raises:
            ValueError: If ``path`` or ``options`` is empty, the name is not a group name
                (letters, digits and underscores, not starting with a digit),
                the group is already registered, ``default`` is not one of
                the ``options``, or the ``parameters`` of an option are not a dataclass
                instance (nor ``None``). Options with parameters require a typed reference
                and a payload in the referenced dataclass family. Nothing is registered then.
        """
        ref = path if isinstance(path, SlotRef) else None
        path = (path.dotted_path if isinstance(path, SlotRef) else path).strip()
        if not path:
            raise ValueError("slot path must not be empty")
        if not options:
            raise ValueError("a slot needs at least one option, but `options` is empty")
        slot_name = name if name is not None else path.split(".")[-1].lower()
        if not (slot_name.isascii() and slot_name.isidentifier()):
            raise ValueError(
                f"slot name {slot_name!r} is not a Hydra group name (letters, digits and "
                "underscores, not starting with a digit); pass a valid one as `name=`"
            )
        group = f"build/slot/{slot_name}"
        if group in self._slots or group in self._group_names:
            raise ValueError(f"Hydra group name '{group}' is already registered")
        if default is not None and default not in options:
            raise ValueError(
                f"default option {default!r} is not among the registered options {sorted(options)}"
            )
        expected = ref.parameter_dataclass_type if ref is not None else None
        if ref is not None and not (isinstance(expected, type) and dataclasses.is_dataclass(expected)):
            raise ValueError(f"{group}: settings.parameters.{path} requires a dataclass type in SlotRef")

        slot_options = {
            option_name: option if isinstance(option, SlotOption) else SlotOption(option)
            for option_name, option in options.items()
        }
        for option_name, option in slot_options.items():
            parameters = option.parameters
            if parameters is None:
                continue
            if expected is None:
                raise ValueError(
                    f"{group}: option {option_name!r} at settings.parameters.{path} has parameters; "
                    "register it with a SlotRef"
                )
            if (
                not dataclasses.is_dataclass(parameters)
                or isinstance(parameters, type)
                or not isinstance(parameters, expected)
            ):
                raise ValueError(
                    f"{group}: option {option_name!r} at settings.parameters.{path} "
                    f"must provide a {expected.__qualname__} dataclass instance or None, "
                    f"got {parameters!r}"
                )

        group_store = self._store(group=group, package="build.class_choices")
        parameter_store = self._store(group=group, package="_global_", to_config=lambda node: node)
        for option_name, option in slot_options.items():
            if option.parameters is None:
                group_store({path: option.class_name}, name=option_name)
                continue
            nested: Any = option.parameters
            for segment in reversed(path.split(".")):
                nested = {segment: nested}
            parameter_store(
                {
                    "build": {"class_choices": {path: option.class_name}},
                    "settings": {"parameters": nested},
                },
                name=option_name,
            )
        self._slots[group] = path
        self._slot_options[group] = slot_options
        if ref is not None:
            self._typed_slots[group] = ref
        self._hydra_defaults[group] = default
        return group

    def _typed_slot_runs(
        self, run_config: RunConfig | None
    ) -> Iterator[tuple[str, RunConfig | None, dict[str, GroupSelection]]]:
        """Yield the registered defaults that can supply typed slot receivers."""
        if not self._run_configs and run_config is None:
            defaults = self._build_hydra_defaults(self._hydra_defaults)
            yield "registry defaults", None, group_selections(defaults, self._group_names)
            return
        if run_config is not None and self._find_run_config_name(run_config) is None:
            defaults = _run_config_defaults(run_config) or []
            yield "unnamed run config", run_config, group_selections(defaults, self._group_names)
        for name, run in self._run_configs.items():
            source = f"run config {name!r}"
            defaults = _run_config_defaults(run) or []
            selections = group_selections(defaults, self._group_names)
            yield source, run, selections
            if _defaults_include_group(defaults, EXPERIMENT_GROUP):
                for experiment, experiment_defaults in self._experiment_defaults.items():
                    overrides = group_selections(experiment_defaults, self._group_names)
                    yield f"{source}, experiment {experiment!r}", run, {
                        group: overrides.get(group, selection) if selection.selectable else selection
                        for group, selection in selections.items()
                    }

    def _check_typed_slot_parameters(self, run_config: RunConfig | None = None) -> None:
        if not self._typed_slots:
            return
        for source, run, selections in self._typed_slot_runs(run_config):
            groups_by_path: dict[str, list[str]] = {}
            for group in selections:
                if group in self._slots:
                    groups_by_path.setdefault(self._slots[group], []).append(group)
            for group, ref in self._typed_slots.items():
                if group in selections:
                    self._check_typed_slot_receivers(
                        source, run, selections, groups_by_path, self._slots[group], ref.parameter_dataclass_type
                    )

    def _check_typed_slot_receivers(
        self,
        source: str,
        run: RunConfig | None,
        selections: Mapping[str, GroupSelection],
        groups_by_path: Mapping[str, list[str]],
        dotted_path: str,
        expected: type,
    ) -> None:
        segments = dotted_path.split(".")
        path = f"settings.parameters.{dotted_path}"
        ancestors = []
        for depth in range(len(segments), 0, -1):
            groups = groups_by_path.get(".".join(segments[:depth]), [])
            if len(groups) > 1:
                raise ValueError(
                    f"{source}: {path} expects {expected.__qualname__} and has multiple slot groups "
                    f"at {'.'.join(segments[:depth])!r}: {', '.join(groups)}"
                )
            if groups and depth < len(segments):
                ancestors.append((depth, groups[0]))

        covered = self._check_specific_parameter_groups(source, selections, path, expected)

        # A payload on the nearest ancestor supplies the receiver. A plain or
        # unselected ancestor leaves the next earlier source in place.
        for depth, group in ancestors:
            selection = selections[group]
            options = selection.options(self._slot_options[group])
            plain = []
            for name, option in options.items():
                if option.parameters is None:
                    plain.append(repr(name))
                else:
                    check_receiving_field(
                        option.parameters, segments[depth:], expected,
                        source=f"{source}, {group} option {name!r}", path=path,
                    )
            if not plain and selection.has_default(options):
                return
            if plain:
                source += f", fallback for {group} option(s) {', '.join(plain)}"
            else:
                source += f", fallback for unselected {group}"
        settings_cover = self._check_typed_slot_settings(source, run, selections, segments, path, expected)
        if not (covered or settings_cover):
            raise ValueError(f"{source}: no receiving dataclass for {path} with an exact {expected.__qualname__} default")

    def _check_specific_parameter_groups(
        self, source: str, selections: Mapping[str, GroupSelection], path: str, expected: type
    ) -> bool:
        """Check overlays on the receiving field and whether an enclosing overlay supplies it."""
        covered = False
        for group, selection in selections.items():
            package = self._group_names.get(group, "")
            if not package.startswith("settings.parameters."):
                continue
            options = selection.options(self._group_configs.get(package, {}))
            for name, config in options.items():
                label = f"{source}, {group} option {name!r}"
                if path == package and type(config) is not expected:
                    raise ValueError(
                        f"{label}: {path} requires an exact {expected.__qualname__} default, "
                        f"got {type(config).__qualname__}"
                    )
                if path.startswith(package + "."):
                    rest = path[len(package) + 1:].split(".")
                    check_receiving_field(config, rest, expected, source=label, path=path)
            if path.startswith(package + ".") and selection.has_default(options):
                covered = True
        return covered

    def _check_typed_slot_settings(
        self,
        source: str,
        run: RunConfig | None,
        selections: Mapping[str, GroupSelection],
        segments: Sequence[str],
        path: str,
        expected: type,
    ) -> bool:
        def check(config: object, label: str, *, is_settings: bool, inline: bool = False) -> bool:
            try:
                if inline:
                    config = dataclass_value(config, "settings")
                if is_settings and not (isinstance(config, str) and config == MISSING):
                    if not inline and isinstance(config, type):
                        raise ValueError("register a settings dataclass instance")
                    config = dataclass_value(config, "parameters")
            except Exception as exc:
                raise ValueError(f"{label}: cannot check {path} as {expected.__qualname__}: {exc}") from exc
            if isinstance(config, str) and config == MISSING:
                return False
            check_receiving_field(config, segments, expected, source=label, path=path)
            return True

        covered = run is not None and check(run, f"{source}, inline settings", is_settings=True, inline=True)
        for package in ("settings", "settings.parameters"):
            group = self._package_to_group.get(package)
            if group is None or group not in selections:
                continue
            selection = selections[group]
            options = selection.options(self._group_configs.get(package, {}))
            receivers = {
                name for name, config in options.items()
                if check(config, f"{source}, {group} option {name!r}", is_settings=package == "settings")
            }
            if selection.has_default(receivers) and receivers == options.keys():
                covered = True
        return covered

    def _build_hydra_defaults(
        self, selections: Mapping[str, str | None] | None = None, include_self: bool = True, override: bool = False
    ) -> DefaultsList:
        """Build a Hydra defaults list from group selections.

        Args:
            selections: Mapping from hierarchy path to selected option name.
                ``None`` selects no option for the group.
            include_self: Whether to prepend ``"_self_"`` to defaults.
            override: Whether each selection should use Hydra override syntax.

        Returns:
            A Hydra defaults list containing ``"_self_"`` (optional) and
            selection mappings.
        """
        defaults: DefaultsList = ["_self_"] if include_self else []
        if not selections:
            return defaults

        # Sort group names for packages so parameter overrides are not caused by order of group option registration.
        # Group options with packages deeper in the hierarchy could be overridden by options higher in hierarchiy otherwise.
        sorted_groups = dict(sorted(self._group_names.items(), key=lambda x: str(x[1])))

        for hierarchy_path in sorted_groups.keys():
            group = self._group_name(hierarchy_path)
            key = f"override /{group}" if override else group
            if hierarchy_path in selections:
                defaults.append({key: selections[hierarchy_path]})

        # Slots follow every other group; a parent slot sorts before its nested slots so
        # the nested choice is composed last.
        for group in sorted(self._slots, key=lambda group: tuple(self._slots[group].split("."))):
            if group in selections:
                defaults.append({f"override /{group}" if override else group: selections[group]})
        return defaults

    def build_run_config(
        self,
        *,
        base: type[DataClass],
        build: session_config.BuildSpec | type[DataClass],
        settings: session_config.RunSettings | type[DataClass],
        selections: Mapping[str, str | None] | None = None,
        include_experiment_group: bool = False,
        name: Optional[str] = None,
    ) -> RunConfig:
        """Create a run config type with Hydra defaults.

        Args:
            base: Base config class to inherit from, usually
                :class:`mtools.session_config.SimulationRun`.
            build: Build config for the generated config.
            settings: Run settings for the generated config; a group default for
                ``settings`` or ``settings/parameters`` replaces the parts it sets.
            selections: Optional mapping of hierarchy path to selected option; ``None``
                drops the group's registry-wide default for this run config only.
            include_experiment_group: Whether to include ``{"experiment": None}``
                in defaults to allow experiment overrides.
            name: Optional name to register the created run config under the
                root store. If provided, the config is registered via
                ``register_run_config`` before being returned.

        Returns:
            A config type created by ``hydra_zen.make_config``.
        """
        selected_defaults: dict[str, str | None] = dict(self._hydra_defaults)
        if selections:
            selected_defaults.update(selections)
        default = self._build_hydra_defaults(selections=selected_defaults)

        if include_experiment_group:
            default.append({"experiment": None})

        run_config = hydra_zen.make_config(
            bases=(base,),
            build=build,
            settings=settings,
            hydra_defaults=default,
        )

        # ``hydra_zen.make_config`` is typed as returning ``type[DataClass]`` although
        # it derives from ``bases``; narrow it back to the run config type it builds.
        run_config_type = cast(RunConfig, run_config)

        # If a name is provided, register the created run config in the
        # root store so callers can create-and-register in one call.
        if name is not None:
            self.register_run_config(name=name, run_config=run_config_type)

        return run_config_type

    def create_run(
        self,
        *,
        model_name: str,
        model_path: Path,
        target: session_config.Target = "C",
        extra_sources: Sequence[Path] = (),
        libraries: Sequence[session_config.Library] = (),
        omc_flags: Mapping[str, str | None] | None = None,
        class_choices: Mapping[str, str] | None = None,
        settings: session_config.RunSettings | None = None,
        selections: Mapping[str, str | None] | None = None,
        include_experiment_group: bool = False,
        name: Optional[str] = None,
        fmu: session_config.FmuExport | None = None,
    ) -> RunConfig:
        """Create and register a run config from the build fields and run settings.

        This is a convenience wrapper around ``build_run_config`` that assembles the
        :class:`~mtools.session_config.Build` config from individual inputs.

        Args:
            model_name: Fully qualified name of the model class; results are keyed by it.
            model_path: Modelica source file holding the model.
            target: Simulation target, ``"C"`` or ``"Cpp"``.
            extra_sources: Source files or packages loaded before ``model_path``.
            libraries: Libraries loaded before the sources.
            omc_flags: Extra OMC flags; the target is set with ``target`` only.
            class_choices: Fixes the class of each slot path; a path it fixes drops that slot's
                registry-wide default for this run config, and a group override on the command
                line still wins.
            settings: Run settings. Defaults to settings whose parameters come from the
                ``settings/parameters`` group and whose other values come from the
                model's experiment annotation; a ``settings`` group default replaces it.
            selections: Optional mapping of hierarchy path to selected option; ``None``
                drops the group's registry-wide default for this run config only.
            include_experiment_group: Whether to include ``{"experiment": None}``
                in defaults to allow experiment overrides.
            name: Optional name to register the created run config under the
                root store. If provided, the config is registered via
                ``register_run_config`` before being returned.
            fmu: Export the model as an FMU and run that; ``None`` runs the native
                executable.

        Returns:
            A config type created by ``hydra_zen.make_config``.
        """
        choices = dict(class_choices or {})
        build = session_config.Build(
            model_path=model_path,
            model_name=model_name,
            target=target,
            extra_sources=list(extra_sources),
            libraries=list(libraries),
            omc_flags=dict(omc_flags or {}),
            class_choices=choices,
            fmu=fmu,
        )
        run_selections: dict[str, str | None] = dict(selections or {})
        for group, slot_path in self._slots.items():
            if slot_path in choices:
                run_selections.setdefault(group, None)
        return self.build_run_config(
            base=session_config.SimulationRun,
            build=build,
            settings=settings if settings is not None else session_config.RunSettings(parameters=MISSING),
            selections=run_selections,
            include_experiment_group=include_experiment_group,
            name=name,
        )

    def create_fmu_run(
        self,
        *,
        fmu_path: Path,
        model_name: str | None = None,
        fmu_type: str | None = None,
        name_map: Mapping[str, str] | None = None,
        settings: session_config.RunSettings | None = None,
        selections: Mapping[str, str | None] | None = None,
        include_experiment_group: bool = False,
        name: Optional[str] = None,
    ) -> RunConfig:
        """Create and register a run config that runs a given FMU.

        The FMU-file counterpart of ``create_run``: it assembles a
        :class:`~mtools.session_config.FmuFile` build config and passes the other
        arguments on to ``build_run_config``.

        Args:
            fmu_path: The ``.fmu`` file to run.
            model_name: Name the results are keyed by; ``None`` takes the FMU's ``modelName``.
            fmu_type: ``"me"``, ``"cs"`` or ``None`` (Model Exchange when the FMU offers it).
            name_map: Experiment name to FMU variable name.
            settings: Run settings. Defaults to settings whose parameters come from the
                ``settings/parameters`` group and whose other values come from the
                FMU's default experiment; a ``settings`` group default replaces it.
            selections: Optional mapping of hierarchy path to selected option; ``None``
                drops the group's registry-wide default for this run config only.
            include_experiment_group: Whether to include ``{"experiment": None}``
                in defaults to allow experiment overrides.
            name: Optional name to register the created run config under the
                root store. If provided, the config is registered via
                ``register_run_config`` before being returned.

        Returns:
            A config type created by ``hydra_zen.make_config``.
        """
        build = session_config.FmuFile(
            fmu_path=fmu_path,
            model_name=model_name,
            fmu_type=fmu_type,
            name_map=dict(name_map or {}),
        )
        return self.build_run_config(
            base=session_config.SimulationRun,
            build=build,
            settings=settings if settings is not None else session_config.RunSettings(parameters=MISSING),
            selections=selections,
            include_experiment_group=include_experiment_group,
            name=name,
        )

    def register_run_config(self, name: str, run_config: RunConfig):
        """Register a run config in the root store.

        Args:
            name: Registered config name.
            run_config: Run config type to register.
        """
        self._store(run_config, name=name)
        self._run_configs[name] = run_config
        self._store_changed_options(bare_packages(self._group_configs, self._run_configs.values(), self._memo))
        defaults = _run_config_defaults(run_config)
        if defaults is not None and _defaults_include_group(defaults, EXPERIMENT_GROUP):
            for experiment_name in list(self._experiment_defaults):
                self._rebind_experiment(experiment_name)

    def get_run_config(self, name: str) -> RunConfig:
        """Return the run config registered under ``name``.

        Args:
            name: Registered config name.

        Returns:
            The run config type registered via ``register_run_config`` (also
            called implicitly by ``build_run_config``/``create_run`` when
            ``name`` is given).

        Raises:
            KeyError: If no run config is registered under ``name``.
        """
        try:
            return self._run_configs[name]
        except KeyError:
            raise KeyError(f"unknown run config '{name}'") from None

    def _find_run_config_name(self, run_config: object) -> str | None:
        """Return the registered name for a run config type, if any.

        Args:
            run_config: Object to look up by identity.

        Returns:
            The registered name, or ``None`` if the config is not registered.
        """
        return next((name for name, registered in self._run_configs.items() if registered is run_config), None)

    def _resolve_run_config_name(self, run_config: RunConfig | str) -> str:
        """Resolve a run config name or type to its registered name.

        Args:
            run_config: Registered run config name or run config type.

        Returns:
            The registered name of the run config.

        Raises:
            KeyError: If ``run_config`` is a name that is not registered.
            ValueError: If ``run_config`` is an object that is not registered.
        """
        if isinstance(run_config, str):
            if run_config not in self._run_configs:
                raise KeyError(f"unknown run config '{run_config}'")
            return run_config
        name = self._find_run_config_name(run_config)
        if name is None:
            raise ValueError(
                "run config is not a registered run config; register it with a name first via "
                "'register_run_config' or 'create_run'."
            )
        return name

    def _experiment_targets(self) -> list[RunConfig]:
        """Run configs whose defaults include the experiment group, in registration order."""
        targets: list[RunConfig] = []
        for run_config in self._run_configs.values():
            defaults = _run_config_defaults(run_config)
            if defaults is not None and _defaults_include_group(defaults, EXPERIMENT_GROUP):
                targets.append(run_config)
        return targets

    def _bound_experiment_defaults(self, name: str, targets: Sequence[RunConfig]) -> DefaultsList:
        """Return the defaults of experiment ``name``, adding the groups no target lists.

        Hydra overrides only a group that the run config lists, and adds only one that
        it does not list, so one entry cannot serve targets that differ.
        """
        overrides: DefaultsList = []
        added: dict[str, tuple[str, Any]] = {}
        for entry in self._experiment_defaults[name]:
            if isinstance(entry, dict):
                key, option = next(iter(entry.items()))
                group = key.removeprefix("override /")
                package = self._group_names.get(group)
                if package is not None and all(self._can_add_group(group, package, run) for run in targets):
                    # The first entry of a group wins, as it does among overrides.
                    added.setdefault(group, (package, option))
                    continue
            overrides.append(entry)
        # A nested group follows the groups around it, as in a run config.
        return overrides + [
            {f"/{group}": option} for group, (_, option) in sorted(added.items(), key=lambda item: item[1][0])
        ]

    def _can_add_group(self, group: str, package: str, run_config: RunConfig) -> bool:
        """Whether an experiment can add ``group`` after everything ``run_config`` lists."""
        if package.partition(".")[0] == "_global_":
            return False  # it would overwrite the listed groups without an error
        defaults = _run_config_defaults(run_config) or []
        last = defaults[-1] if defaults else None
        if not (isinstance(last, dict) and EXPERIMENT_GROUP in last):
            return False  # later entries would overwrite the added group
        if any(_has_defaults(config) for options in self._group_configs.values() for config in options.values()):
            return False  # an option may list the group itself
        for listed in group_selections(defaults, self._group_names):
            if listed == group:
                return False
            if listed in self._slots:
                # A slot is composed after every other group.
                target = f"settings.parameters.{self._slots[listed]}"
                if any(overlap(package, slot_package) for slot_package in ("build.class_choices", target)):
                    return False
            elif self._group_names.get(listed, listed.replace("/", ".")).startswith(f"{package}."):
                return False
        return True

    def _rebind_experiment(self, name: str) -> None:
        """Re-register experiment ``name`` as a subclass of every experiment target."""
        bases = tuple(self._experiment_targets())
        try:
            del self._store[(EXPERIMENT_GROUP, name)]
        except KeyError:
            pass
        self._experiment_bases[name] = bases
        self._store(group=EXPERIMENT_GROUP, package="_global_")(
            hydra_zen.make_config(
                bases=bases,
                build=MISSING,
                settings=MISSING,
                hydra_defaults=self._bound_experiment_defaults(name, bases),
            ),
            name=name,
        )

    def get_experiment_run_config(
        self, name: str, run_config: RunConfig | str | None = None
    ) -> RunConfig:
        """Return the base run config used to sweep experiment ``name``.

        Args:
            name: Experiment name registered via ``register_experiment``.
            run_config: Registered run config name or run config type.
                Optional; when omitted the run config the experiment was
                registered with is returned.

        Returns:
            The run config type, suitable as multirun base for sweeps over
            this experiment.

        Raises:
            KeyError: If no experiment is registered under ``name``, or if
                ``run_config`` names an unknown run config.
            ValueError: If ``run_config`` is not bound to this experiment.
        """
        try:
            bases = self._experiment_bases[name]
        except KeyError:
            raise KeyError(f"unknown experiment '{name}'") from None

        if run_config is None:
            return self._experiment_default_run_config[name]

        requested = self._resolve_run_config_name(run_config)
        for base in bases:
            if self._find_run_config_name(base) == requested:
                return base
        raise ValueError(
            f"run config '{requested}' is not one of the run configs bound to experiment '{name}'"
        )

    def compose_experiment(
        self,
        name: str,
        run_config: RunConfig | str | None = None,
        overrides: list[str] | None = None,
    ) -> DictConfig:
        """Compose the config for experiment ``name``.

        Args:
            name: Experiment name registered via ``register_experiment``.
            run_config: Registered run config name or run config type.
                Optional; defaults to the run config the experiment was
                registered with.
            overrides: Optional additional Hydra override strings.

        Returns:
            The composed configuration as a DictConfig.

        Raises:
            KeyError: If no experiment is registered under ``name``.
            ValueError: If the target run config is not registered or not bound.
        """
        base_run_config = self.get_experiment_run_config(name, run_config)
        primary = self._find_run_config_name(base_run_config)
        if primary is None:
            raise ValueError(
                f"base run config for experiment '{name}' is not a registered run config; "
                "register it with a name first via 'register_run_config' or 'create_run'."
            )
        return self.compose(primary, overrides=[f"{EXPERIMENT_GROUP}={name}", *(overrides or [])])

    def _get_default_groups(self, hydra_defaults: DefaultsList) -> set[str]:
        """Extract group paths that already have entries in ``hydra_defaults``.

        Scans each entry in the defaults list and collects the normalized
        hierarchy path for both plain string entries (e.g. ``"group/subgroup"``)
        and dict-style override entries (e.g. ``{"override /group/subgroup": "name"}``).

        Args:
            hydra_defaults: A Hydra defaults list to inspect.

        Returns:
            A set of normalized dot-delimited group paths found in the list.
        """
        existing_groups = set()
        for entry in hydra_defaults:
            if isinstance(entry, dict):
                key = next(iter(entry.keys()))
                if key.startswith("override /"):
                    existing_groups.add(self._normalize_path(key[len("override /"):]))
            else:
                existing_groups.add(self._normalize_path(str(entry)))

        return existing_groups

    def _register_overrides(
        self, name: str, overrides: Mapping[str, DataClass], hydra_defaults: DefaultsList
    ) -> None:
        """Register override configs as group options and append to defaults.

        Args:
            name: Experiment name used to derive internal option names.
            overrides: Mapping of hierarchy path to config instances.
            hydra_defaults: Defaults list to append override entries to.

        Note:
            If a hierarchy path in ``overrides`` already has an entry in
            ``hydra_defaults``, the existing defaults entry takes precedence
            and no duplicate is added. The override config is still registered
            under its group so it can be selected by other defaults entries.
        """
        existing_groups = self._get_default_groups(hydra_defaults)

        for hierarchy_path, config_instance in overrides.items():
            canonical_group = self._normalize_path(hierarchy_path).replace(".", "/")
            internal_name = f"_{name}_{self._normalize_path(hierarchy_path).replace('.', '_')}"
            self.register_group_option(
                group_id=hierarchy_path,
                name=internal_name,
                config=config_instance,
            )
            if canonical_group not in existing_groups:
                existing_groups.add(canonical_group)
                hydra_defaults.append({f"override /{canonical_group}": internal_name})

    def register_experiment(
        self,
        *,
        name: str,
        base_run_config: RunConfig,
        selections: Mapping[str, str | None] | None = None,
        overrides: Mapping[str, DataClass] | None = None,
    ) -> None:
        """Register an experiment config under the ``experiment`` group.

        The experiment config derives from ``base_run_config`` and overrides
        selected groups using Hydra's ``override /group`` defaults syntax.
        The experiment is automatically bound to every run config currently
        registered that includes the ``experiment`` group, and to any such run
        config registered later. One experiment definition can be reused
        across multiple registries by partially applying the unbound method,
        e.g. ``partial(HydraZenRegistry.register_experiment, name="standstill")``;
        calling the result as ``register_experiment(registry, base_run_config=...)``
        binds ``self`` as the first positional argument.

        A group that no bound run config lists in its defaults is added by the
        experiment. If only some of them list it, composing the experiment
        for the others fails; list it there with ``selections={group: None}``.

        Args:
            name: Experiment name to register.
            base_run_config: Base run config type to extend. Must be a run config
                previously registered with a name (via ``register_run_config``
                or ``create_run`` with ``name``), so the experiment stays
                connected to it. It defaults for ``compose_experiment`` /
                ``get_experiment_run_config`` when no run config is given.
            selections: Mapping of hierarchy path to selected option names;
                ``None`` drops the group's registry-wide default for this
                experiment only.
            overrides: Mapping of hierarchy path to dataclass config instances
                to use as override targets.

        Raises:
            ValueError: If ``base_run_config`` is not a registered run config,
                or if it does not include the ``experiment`` group (create it
                with ``include_experiment_group=True``).
        """
        targets = self._experiment_targets()
        if self._find_run_config_name(base_run_config) is None:
            raise ValueError(
                f"base_run_config for experiment '{name}' is not a registered run config; "
                "register it with a name first via 'register_run_config' or 'create_run'."
            )
        if not any(target is base_run_config for target in targets):
            raise ValueError(
                f"base_run_config for experiment '{name}' does not include the "
                f"'{EXPERIMENT_GROUP}' group; create it with "
                "'include_experiment_group=True' so 'compose_experiment' and sweeps can select the experiment."
            )
        hydra_defaults = self._build_hydra_defaults(selections=selections, override=True)
        if overrides:
            self._register_overrides(name, overrides, hydra_defaults)
        self._experiment_defaults[name] = hydra_defaults
        self._experiment_default_run_config[name] = base_run_config
        self._rebind_experiment(name)

    def register_experiments(
        self, experiments: Iterable[ExperimentSpec], *, base_run_config: RunConfig
    ) -> None:
        """Register several experiments defined as ``ExperimentSpec`` values.

        This is a batch convenience wrapper around the
        ``register_experiment`` method, allowing one experiment set to be
        applied to multiple registries (for example a candidate and a
        reference model) with a single call per registry. Each experiment is
        automatically bound to every run config in the registry that includes
        the ``experiment`` group, now and in the future.

        Args:
            experiments: Experiment specs to register.
            base_run_config: Base run config type the experiments derive from.
                It must already be registered in this registry and include the
                ``experiment`` group. It is the default run config for
                ``compose_experiment`` / ``get_experiment_run_config`` when no
                run config is given.
        """
        for experiment in experiments:
            self.register_experiment(
                name=experiment.name,
                base_run_config=base_run_config,
                selections=experiment.selections,
                overrides=experiment.overrides,
            )

    def add_to_hydra_store(self, overwrite_ok: bool | None = None):
        """Add all registered entries to Hydra's global config store.

        Use this for command-line entry points (``hydra.main``), which read
        the global store. Runs started from Python use :meth:`activated` and
        need no call to this method.

        When ``overwrite_ok`` is True, re-enqueues every registered entry first
        so the same registry can be activated repeatedly. This lets multiple
        registries that reuse config and experiment names overwrite each other
        immediately before composing or launching their own runs. Without
        ``overwrite_ok``, a repeated call is a no-op after the first add.
        Registering an option or a run config after the first call can change
        how other options are stored (see "Config groups" in
        ``docs/hydra-registry.md``), so the next call then needs
        ``overwrite_ok=True``.

        Args:
            overwrite_ok: If True, existing entries in Hydra's config store
                may be overwritten. Defaults to the store's setting.
        """
        self._check_typed_slot_parameters()
        if overwrite_ok:
            self._store.enqueue_all()
        self._store.add_to_hydra_store(overwrite_ok=overwrite_ok)

    @contextmanager
    def activated(self, *, run_config: RunConfig | None = None) -> Iterator[None]:
        """Let Hydra see exactly this registry's configs inside the block.

        Hydra composes and launches from a store that holds only its own
        entries and this registry's. When the block ends, Hydra's global
        config store is as it was before, and this registry is unchanged.

        Args:
            run_config: A config used directly by the caller. Include it in the typed
                slot check even if it has no registered name.

        Raises:
            ValueError: If the registry's typed slots fail their receiving field checks.
        """
        self._check_typed_slot_parameters(run_config)
        with hydra_state.store_scope(self._store):
            yield

    def _activated_for_sweep(self, run_config: RunConfig) -> AbstractContextManager[None]:
        if self._typed_slots:
            return self.activated(run_config=run_config)
        return self.activated()

    def compose(
        self, config_name: str, overrides: list[str] | None = None
    ) -> DictConfig:
        """Compose a config from the local store using Hydra's compose.

        Hydra composes from this registry's entries only: configs that other
        registries or other code added to Hydra's global config store are not
        visible, and the store is left as it was when the call returns.

        Args:
            config_name: Name of the primary config to compose.
            overrides: Optional list of Hydra override strings.

        Returns:
            The composed configuration as a DictConfig.
        """
        with self.activated():
            GlobalHydra.instance().clear()
            with hydra.initialize(version_base=None, config_path=None):
                return hydra.compose(config_name=config_name, overrides=overrides)
