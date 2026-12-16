"""Validate a public run config and turn it into the backend's build config and run settings.

Hydra composes the public dataclasses of :mod:`mtools.session_config`; this module
instantiates them into config objects, checks every value that can be checked without
building, and maps them onto the backend's own frozen config types.
"""

from __future__ import annotations

import dataclasses
import inspect
import numbers
import os
import re
import shutil
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import hydra_zen
from hydra.errors import InstantiationException
from hydra.utils import get_object
from omegaconf import DictConfig, ListConfig, OmegaConf
from omegaconf.errors import OmegaConfBaseException

import mtools.internal.omc.config as backend
import mtools.session_config as session_config
from mtools.errors import ConfigError
from mtools.internal import result_files
from mtools.internal.fmu.config import FmuFileConfig
from mtools.internal.fmu.description import FMU_TYPES, read_file, require_fmpy
from mtools.internal.omc import run_cpp

TARGETS = ("C", "Cpp")

_INDEX_SEGMENT = re.compile(r"\[[^\]]*\]")
_DOTTED_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")

#: The keys Hydra reads itself in a config node without ``_target_``.
_HYDRA_KEYS = frozenset({"_args_", "_convert_", "_partial_", "_recursive_"})

#: Full keys whose content is not checked for unknown keys: ``hydra`` is Hydra's own config.
_UNCHECKED = frozenset({"hydra"})

_UNEXPECTED_KEYWORD = re.compile(r"got an unexpected keyword argument '([^']+)'")

_CMAKE_MISSING = (
    "build.fmu: no 'cmake' on PATH, which OMC's FMU export needs;"
    " run under 'uv run' or activate the venv that has modelica-tools[fmu]"
)


def instantiate(config: session_config.SimulationRun | DictConfig) -> session_config.SimulationRun:
    """Return ``config`` as config objects; a composed Hydra config is instantiated.

    Raises:
        ConfigError: A value is missing or does not fit its field's type, or a composed
            config has a key that its config type does not declare or its ``_target_``
            does not take.
    """
    if isinstance(config, session_config.SimulationRun):
        return config
    try:
        run: session_config.SimulationRun = hydra_zen.instantiate(config, _convert_="object")
    except OmegaConfBaseException as error:
        model_name = OmegaConf.select(config, "build.model_name", default="", throw_on_missing=False)
        raise ConfigError(
            backend.INVALID_CONFIG_HEADER.format(model_name),
            model_name=str(model_name),
            diagnostics=f"{error.full_key}: {error.msg}",  # type: ignore[attr-defined]
        ) from None
    except InstantiationException as error:
        if not isinstance(config, DictConfig) or (key := _rejected_key(config, error)) is None:
            raise
        model_name = _fmu_model_name(
            OmegaConf.select(config, "build.model_name", throw_on_missing=False),
            OmegaConf.select(config, "build.fmu_path", throw_on_missing=False),
        )
        raise ConfigError(
            backend.INVALID_CONFIG_HEADER.format(model_name),
            model_name=model_name,
            diagnostics=f"{key}: the _target_ takes no such argument",
        ) from None
    # A hydra-zen config class or instance has no keys beyond its fields.
    if isinstance(config, DictConfig):
        _reject_unknown_keys(config, getattr(run, "build", None))
    return run


def _reject_unknown_keys(config: DictConfig, build: Any) -> None:
    """Instantiating a composed config node without a ``_target_`` drops the keys that its
    config type has no field for, so a run would silently ignore them
    (``+settings.stoptime=2``). A ``_target_`` receives every key, and fails on a stray one
    itself.

    Args:
        config: The composed run config.
        build: What ``config``'s ``build`` node was instantiated to.

    Raises:
        ConfigError: Listing every such key.
    """
    problems = [f"{key}: {owner} has no such key" for key, owner in _unknown_keys(config, "")]
    if not problems:
        return
    if isinstance(build, session_config.FmuFile):
        model_name = _fmu_model_name(build.model_name, build.fmu_path)
    else:
        model_name = str(getattr(build, "model_name", ""))
    raise ConfigError(backend.INVALID_CONFIG_HEADER.format(model_name), model_name=model_name, diagnostics="\n".join(problems))


def _rejected_key(config: DictConfig, error: InstantiationException) -> str | None:
    """The full key in ``config`` that a ``_target_`` rejected as a keyword argument, if
    that is what ``error`` reports.

    A ``TypeError`` raised inside the target can report the same, so the key must also be
    one that the node passes on (not a ``zen_meta`` key) and the target's signature cannot
    take.
    """
    cause = error.__cause__
    match = _UNEXPECTED_KEYWORD.search(str(cause)) if isinstance(cause, TypeError) else None
    # Hydra reports the failing node only in the message; the top level has no full key.
    path = str(error).partition("\nfull_key: ")[2]
    node = OmegaConf.select(config, path) if path else config
    if match is None or not isinstance(node, DictConfig) or match[1] not in node:
        return None
    # hydra-zen keeps ``zen_meta`` keys in the node but never passes them to the target.
    if match[1] in (node.get("_zen_exclude") or ()):
        return None
    try:
        # With ``zen_meta`` or ``zen_wrappers``, ``_target_`` is hydra-zen's own function.
        target = get_object(node.get("_zen_target", node.get("_target_")))
        parameters = inspect.signature(target).parameters.values()
    except (ImportError, TypeError, ValueError):
        return None
    for parameter in parameters:
        if parameter.kind is parameter.VAR_KEYWORD:
            return None
        if parameter.name == match[1] and parameter.kind is not parameter.POSITIONAL_ONLY:
            return None
    return f"{path}.{match[1]}" if path else match[1]


def _unknown_keys(node: Any, path: str) -> Iterator[tuple[str, str]]:
    """Yield the full key of every undeclared key in the config under ``node``, the node at
    ``path``, with the name of the config type that lacks it.

    A key is declared if it is a field of the node's own config type, which for a
    ``make_config`` class includes its helper fields; the object the node is instantiated
    to does not matter. A node without a config type (a mapping such as
    ``build.omc_flags`` or mapping parameters) holds data, so any key is allowed in it.
    """
    children: list[tuple[Any, str]]
    if isinstance(node, ListConfig):
        children = [(index, f"{path}[{index}]") for index in range(len(node))]
    elif isinstance(node, DictConfig):
        children = [(key, f"{path}.{key!s}" if path else str(key)) for key in node]
        config_type = OmegaConf.get_type(node)
        # A dataclass that derives from ``Dict`` is a typed mapping.
        if "_target_" not in node and dataclasses.is_dataclass(config_type) and not issubclass(config_type, dict):
            declared = {field.name for field in dataclasses.fields(config_type)} | _HYDRA_KEYS
            owner = next(
                (base.__name__ for base in config_type.__mro__ if base.__module__ == session_config.__name__),
                config_type.__name__,
            )
            is_run_config = not path
            yield from (
                (name, owner)
                for key, name in children
                if key not in declared
                and name not in _UNCHECKED
                and not (is_run_config and _is_config_group(node, key))
            )
    else:
        return
    for key, name in children:
        # An interpolated node is checked where it is defined.
        if name not in _UNCHECKED and not OmegaConf.is_interpolation(node, key) and not OmegaConf.is_missing(node, key):
            yield from _unknown_keys(node[key], name)


def _is_config_group(root: DictConfig, key: Any) -> bool:
    """Whether ``root.key`` is a config group's option rather than a stray key.

    Only a config group in the defaults list puts a node with a config type at the top
    level of a composed run config without a field for it, typically as a source for
    interpolations. A key added by an override has no config type. The group's own keys are
    checked against its config type, but not if the group is a ``_target_`` node, which
    nothing instantiates here.
    """
    if OmegaConf.is_interpolation(root, key) or OmegaConf.is_missing(root, key):
        return False
    node = root[key]
    if not isinstance(node, DictConfig):
        return False
    config_type = OmegaConf.get_type(node)
    return dataclasses.is_dataclass(config_type) and not issubclass(config_type, dict)


def validate(run: session_config.SimulationRun) -> tuple[backend.BuildConfig, backend.RunSettings]:
    """Check ``run`` and map it onto the backend's build config and run settings.

    Checks what needs no build: types, that files and directories exist, the target,
    the output format, no ``--simCodeTarget`` in ``build.omc_flags``, an exported
    FMU's ``fmu_type``, and an explicitly requested Cpp solver. Checks that need the
    build (parameter names, a solver from the annotation) happen when the build runs.
    A build that exports an FMU needs FMPy, checked first, and a ``cmake`` on ``PATH``,
    which OMC's export calls; its ``settings.solver`` is FMPy's, so it skips the Cpp
    solver check and is checked when the FMU run resolves.

    Raises:
        ImportError: The build exports an FMU and FMPy isn't installed.
        ConfigError: Listing every invalid value by its config path.
    """
    build, settings = run.build, run.settings
    if not isinstance(build, session_config.Build):
        raise TypeError(f"validate takes a run of a Build, got {type(build).__name__}")
    if build.fmu is not None:
        require_fmpy()
    model_name = build.model_name if isinstance(build.model_name, str) else str(build.model_name)
    problems = [*_build_problems(build), *_settings_problems(settings)]
    if (format_problem := result_files.output_format_problem(run.output_format)) is not None:
        problems.append(format_problem)
    if problems:
        raise ConfigError(backend.INVALID_CONFIG_HEADER.format(model_name), model_name=model_name, diagnostics="\n".join(problems))
    build_config = backend.BuildConfig(
        model_path=Path(build.model_path),
        model_name=build.model_name,
        target=build.target,
        extra_sources=tuple(Path(source) for source in build.extra_sources),
        libraries=tuple(
            backend.Library(
                name=library.name,
                version=library.version,
                directory=None if library.directory is None else Path(library.directory),
            )
            for library in build.libraries
        ),
        omc_flags=dict(build.omc_flags),
        class_choices=dict(build.class_choices),
        fmu=(
            None
            if build.fmu is None
            else backend.FmuExportConfig(fmu_type=build.fmu.fmu_type, emit_protected=settings.emit_protected)
        ),
    )
    run_settings = _run_settings(settings)
    if build.fmu is None:  # an exported FMU runs in FMPy, whose solvers the FMU resolution checks
        run_cpp.validate_settings(build_config, run_settings)
    return build_config, run_settings


def validate_fmu_file(run: session_config.SimulationRun) -> tuple[FmuFileConfig, backend.RunSettings]:
    """Check a run of a given FMU and map it onto its FMU config and the run settings.

    Checks that FMPy is installed, that the FMU file can be run (an archive with a
    readable model description and a Linux binary), that ``build.class_choices`` is
    empty, the run settings and the output format. Checks against the model
    description happen when the run starts, with the description read here, which the
    FMU config carries.

    Raises:
        ImportError: FMPy isn't installed.
        ConfigError: Listing every invalid value by its config path.
    """
    require_fmpy()
    build, settings = run.build, run.settings
    if not isinstance(build, session_config.FmuFile):
        raise TypeError(f"validate_fmu_file takes a run of an FmuFile, got {type(build).__name__}")
    if isinstance(build.fmu_path, (str, os.PathLike)):
        model_name = _fmu_model_name(build.model_name, build.fmu_path)
        description, problems = read_file(Path(build.fmu_path))
    else:
        model_name = _fmu_model_name(build.model_name, build.fmu_path)
        description, problems = None, [f"build.fmu_path: expected a path, got {build.fmu_path!r}"]
    problems.extend(_settings_problems(settings))
    if build.fmu_type is not None and build.fmu_type not in FMU_TYPES:
        expected = ", ".join(map(repr, FMU_TYPES))
        problems.append(f"build.fmu_type: expected {expected} or null, got {build.fmu_type!r}")
    if not isinstance(build.name_map, Mapping) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in build.name_map.items()
    ):
        problems.append(f"build.name_map: expected a mapping of experiment names to FMU names, got {build.name_map!r}")
    if build.class_choices:
        problems.append(
            "build.class_choices: a given FMU is already built, so no class choice can be applied;"
            f" got {build.class_choices!r}"
        )
    if (format_problem := result_files.output_format_problem(run.output_format)) is not None:
        problems.append(format_problem)
    if problems:
        raise ConfigError(backend.INVALID_CONFIG_HEADER.format(model_name), model_name=model_name, diagnostics="\n".join(problems))
    assert description is not None  # read_file returns it when the file has no problems
    fmu_config = FmuFileConfig(
        fmu_path=Path(build.fmu_path),
        model_name=build.model_name,
        fmu_type=build.fmu_type,
        name_map=dict(build.name_map),
        description=description,
    )
    return fmu_config, _run_settings(settings)


def _fmu_model_name(model_name: Any, fmu_path: Any) -> str:
    """The name that errors about a given FMU's config go by: ``model_name`` if set,
    otherwise the FMU file's stem. ``fmu_path`` need not be valid yet."""
    if model_name:
        return str(model_name)
    return Path(fmu_path).stem if isinstance(fmu_path, (str, os.PathLike)) else ""


def _run_settings(settings: session_config.RunSettings) -> backend.RunSettings:
    return backend.RunSettings(
        parameters=settings.parameters,
        start_time=settings.start_time,
        stop_time=settings.stop_time,
        interval=settings.interval,
        tolerance=settings.tolerance,
        solver=settings.solver,
        variable_filter=settings.variable_filter,
        emit_protected=settings.emit_protected,
        timeout=settings.timeout,
        abort_on_chattering=settings.abort_on_chattering,
    )


def _build_problems(build: session_config.Build) -> Iterator[str]:
    if not isinstance(build.model_name, str) or not build.model_name:
        yield f"build.model_name: expected the model's class name, got {build.model_name!r}"
    yield from _existing("build.model_path", build.model_path, Path.is_file, "file")
    if build.target not in TARGETS:
        yield f"build.target: expected one of {', '.join(map(repr, TARGETS))}, got {build.target!r}"
    if not isinstance(build.extra_sources, (list, tuple)):
        yield f"build.extra_sources: expected a list of files, got {build.extra_sources!r}"
    else:
        for index, source in enumerate(build.extra_sources):
            yield from _existing(f"build.extra_sources[{index}]", source, Path.is_file, "file")
    yield from _library_problems(build.libraries)
    yield from _flag_problems(build.omc_flags, exported=build.fmu is not None)
    yield from _class_choice_problems(build.class_choices)
    if build.fmu is not None and shutil.which("cmake") is None:
        yield _CMAKE_MISSING
    if build.fmu is not None and build.fmu.fmu_type not in FMU_TYPES:
        yield f"build.fmu.fmu_type: expected {' or '.join(map(repr, FMU_TYPES))}, got {build.fmu.fmu_type!r}"
    elif build.fmu is not None and build.fmu.fmu_type == "cs" and build.target == "Cpp":
        yield "build.fmu.fmu_type: Co-Simulation export isn't supported on the Cpp target"


def _library_problems(libraries: Any) -> Iterator[str]:
    if not isinstance(libraries, (list, tuple)):
        yield f"build.libraries: expected a list of Library, got {libraries!r}"
        return
    for index, library in enumerate(libraries):
        path = f"build.libraries[{index}]"
        if not isinstance(library, session_config.Library):
            yield f"{path}: expected a Library, got {library!r}"
            continue
        if not isinstance(library.name, str) or not library.name:
            yield f"{path}.name: expected a library name, got {library.name!r}"
        yield from _optional(f"{path}.version", library.version, str, "a version string")
        if library.directory is not None:
            yield from _existing(f"{path}.directory", library.directory, Path.is_dir, "directory")


def _flag_problems(omc_flags: Any, *, exported: bool) -> Iterator[str]:
    if not isinstance(omc_flags, Mapping):
        yield f"build.omc_flags: expected a mapping of flag to value, got {omc_flags!r}"
        return
    for flag, value in omc_flags.items():
        if not isinstance(flag, str) or not (value is None or isinstance(value, str)):
            yield f"build.omc_flags: expected string flags with string or null values, got {flag!r}: {value!r}"
            continue
        name = flag.lstrip("-+").split("=")[0]
        if name == "simCodeTarget":
            yield f"build.omc_flags: '{flag}' is not allowed; set the simulation target with build.target"
        elif exported and name == "fmiFilter":
            yield f"build.omc_flags: '{flag}' is not allowed for an exported FMU; set settings.emit_protected"


def _class_choice_problems(class_choices: Any) -> Iterator[str]:
    if not isinstance(class_choices, Mapping):
        yield f"build.class_choices: expected a mapping of slot path to class name, got {class_choices!r}"
        return
    for path, class_name in class_choices.items():
        if isinstance(path, str) and _INDEX_SEGMENT.search(path):
            yield f"build.class_choices.{path}: a class cannot be chosen per array element"
        elif not _is_dotted_name(path):
            yield f"build.class_choices.{path}: expected a slot path such as 'a.b', got {path!r}"
        if not _is_dotted_name(class_name):
            yield f"build.class_choices.{path}: expected a fully qualified class name, got {class_name!r}"


def _is_dotted_name(value: Any) -> bool:
    # Both sides are written into the build script, so nothing else may pass.
    return isinstance(value, str) and _DOTTED_NAME.fullmatch(value) is not None


def _settings_problems(settings: session_config.RunSettings) -> Iterator[str]:
    parameters = settings.parameters
    if not (dataclasses.is_dataclass(parameters) and not isinstance(parameters, type)) and not isinstance(
        parameters, Mapping
    ):
        yield f"settings.parameters: expected a parameter dataclass instance, got {parameters!r}"
    for name in ("start_time", "stop_time", "interval", "tolerance", "timeout"):
        yield from _optional(f"settings.{name}", getattr(settings, name), _is_number, "a number")
    yield from _optional("settings.solver", settings.solver, str, "a solver name")
    if not isinstance(settings.variable_filter, str):
        yield f"settings.variable_filter: expected a regular expression, got {settings.variable_filter!r}"
    for name in ("emit_protected", "abort_on_chattering"):
        if not isinstance(getattr(settings, name), bool):
            yield f"settings.{name}: expected true or false, got {getattr(settings, name)!r}"


def _is_number(value: Any) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, bool)


def _optional(path: str, value: Any, check: type | Callable[[Any], bool], expected: str) -> Iterator[str]:
    valid = isinstance(value, check) if isinstance(check, type) else check(value)
    if value is not None and not valid:
        yield f"{path}: expected {expected} or null, got {value!r}"


def _existing(path: str, value: Any, check: Callable[[Path], bool], kind: str) -> Iterator[str]:
    if not isinstance(value, (str, os.PathLike)):
        yield f"{path}: expected a path, got {value!r}"
    elif not check(Path(value)):
        yield f"{path}: no such {kind} '{Path(value).absolute()}'"
