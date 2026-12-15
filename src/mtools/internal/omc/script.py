"""Generate the ``.mos`` build script and parse what it prints.

The script runs every build stage in order. After each stage it prints a marked
section with ``getErrorString()`` and, when the stage failed, calls ``exit`` with the
stage's code, because an OMC script otherwise exits 0. Values the build records (the
loaded libraries and the experiment annotation) are echoed into marked data sections.

A composed build (one with class choices) and a build variant extend the model in a
generated wrapper, which repeats the model's compiler options. A variant of the model itself
reads them in its build script. A composed build first runs the inspection script, which loads
the same libraries and sources and prints those options and the instance trees the choices
are resolved against. It runs again for the classes those trees only name, when a choice's
path leads there, and for the composition made so far, when a path is rejected although a
class slot is chosen. A model named through inheritance, which OMC 1.27.2 can't translate under that
name, is built the same way as a composed build without choices.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import Any

from mtools.internal.omc import composition
from mtools.internal.omc.composition import ResolvedSlot
from mtools.internal.omc.config import BuildConfig, FmuExportConfig, Library
from mtools.internal.omc.packages import package_root


class Stage(IntEnum):
    """Build-script stages; each value is the script's exit code when the stage fails."""

    OPTIONS = 11
    LIBRARY_PATH = 12
    LOAD_LIBRARIES = 13
    LOAD_SOURCES = 14
    LOADED_LIBRARIES = 15
    SIMULATION_OPTIONS = 16
    TRANSLATE = 17
    COMPILE = 18


DEFAULT_SOLVER = "dassl"
#: The FMI version of every FMU export.
FMI_VERSION = "2.0"
# Read the error string into a variable first: printing a concatenation that calls
# getErrorString() directly prints nothing after a failed buildModel (OMC 1.27.2).
_READ_ERRORS = "mtoolsErrors := getErrorString();"


@dataclass(frozen=True)
class Experiment:
    """The model's experiment settings, as OMC reads them from its annotations."""

    start_time: float
    stop_time: float
    interval: float
    tolerance: float
    solver: str
    #: Whether it is read from the class that declares a model named through inheritance:
    #: OMC's translation then drops it, so an exported FMU doesn't have it.
    from_declaring_class: bool = False


@dataclass(frozen=True)
class LoadedLibrary:
    """A top-level class loaded during the build and where it came from.

    Attributes:
        name: The class name.
        path: The directory OMC loaded it from.
        file: The file that holds it, for a library of one file; ``None`` for one that is
            the whole directory, with a ``package.mo``.
    """

    name: str
    path: Path
    file: Path | None = None


@dataclass(frozen=True)
class ScriptOutput:
    """What a build script printed.

    Attributes:
        diagnostics: ``getErrorString()`` output per stage that ran, joined in order
            when a stage ran more than once (one call per library or source).
        loaded_libraries: Result of ``getLoadedLibraries()``; empty if not reached.
        experiment: The experiment annotation; ``None`` if not reached.
        instances: ``getModelInstance()`` by class name, ``None`` for a class that doesn't
            exist; a class the script didn't reach is absent.
        instance_failures: What OMC said about the classes it was asked for that exist
            but have no instance tree.
        command_line_options: The Modelica expression of the model's
            ``__OpenModelica_commandLineOptions`` annotation; ``None`` if it has none or
            the script didn't ask.
    """

    diagnostics: Mapping[Stage, str]
    loaded_libraries: tuple[LoadedLibrary, ...]
    experiment: Experiment | None
    instances: Mapping[str, Mapping[str, Any] | None] = field(default_factory=dict)
    command_line_options: str | None = None
    instance_failures: str = ""


_BEGIN = "@@mtools:begin"
_END = "@@mtools:end"
_INSTANCE = "instance:"
_INSTANCE_ERRORS = "instance-errors:"
_OPTIONS = "__OpenModelica_commandLineOptions"
_FLAGS = "__OpenModelica_simulationFlags"
#: Starts the annotation of a wrapper that repeats the model's compiler options.
_OPTIONS_ANNOTATION = " annotation(__OpenModelica_commandLineOptions="


def wrapper_class_name(model_name: str, kind: str) -> str:
    """Return the class name of the wrapper of ``model_name``: its ``"composition"`` or ``"variant"``."""
    # A model name may hold dots and, quoted, any character; a wrapper's is a plain identifier.
    return re.sub(r"[^A-Za-z0-9_]", "_", model_name) + f"_mtools_{kind}"


def inspection_script(
    config: BuildConfig, class_names: Iterable[str], slots: Mapping[str, ResolvedSlot] | None = None
) -> str:
    """Return the ``.mos`` script that prints the instance trees of ``class_names``.

    It loads what a build of ``config`` loads; each tree goes into an ``instance:<class>``
    data section, and the model's compiler-options annotation into two others. With ``slots``
    it first defines the composition wrapper, which ``class_names`` may then name.
    """
    lines = _load_lines(config)
    if slots:
        wrapper = wrapper_class_name(config.model_name, "composition")
        lines += _derived_model(wrapper, config.model_name, composition.redeclare_modifier(slots), None)
    lines += _data(
        "command_line_options", f"getNamedAnnotation({config.model_name}, __OpenModelica_commandLineOptions);"
    )
    # Of a model named through inheritance (G.B.M where B extends A) that returns nothing; this finds it.
    lines += _data("instance_annotation", _print_instance_annotation(config.model_name, _OPTIONS))
    for name in class_names:
        # A failed getModelInstance aborts the script from inside an ``if``, but not as a statement
        # of its own. No existClass guard: it is false for a class reached through inheritance.
        call = 'print("");' if name in composition.BUILTIN_TYPES else f"print(getModelInstance({name}));"
        lines += _data(_INSTANCE + name, call)
        lines += [_READ_ERRORS, *_data(_INSTANCE_ERRORS + name, "print(mtoolsErrors);")]  # the read echoes its value
    return "\n".join(lines) + "\n"


def build_script(
    config: BuildConfig,
    file_name_prefix: str,
    build_values: Mapping[str, str] | None = None,
    slots: Mapping[str, ResolvedSlot] | None = None,
    command_line_options: str | None = None,
    declaring_class: str | None = None,
) -> str:
    """Return the ``.mos`` script that builds ``config`` in the current directory.

    Args:
        config: The build config.
        file_name_prefix: Name of the generated executable and its files.
        build_values: Modifier text by parameter name (``{"n": "3", "y0": "{7,8}"}``). When
            given, the script defines ``model <variant> extends <model>(<modifiers>)`` after
            loading the sources and builds that class instead of the model.
        slots: The resolved class choices. When given, even if empty, the script defines
            ``model <composition> extends <model>(<redeclarations>)`` after loading the sources
            and builds that class instead of the model; a variant then extends the composition.
            An empty one is the build of a model named through inheritance, which OMC can't translate
            under that name.
        command_line_options: The model's ``__OpenModelica_commandLineOptions`` expression,
            given with ``slots``; the added models are annotated with it. Without ``slots`` the
            script reads it for a variant itself.
        declaring_class: The name of the class that declares the model, given with ``slots``
            where the model is named through inheritance; the experiment is read from it.
    """
    lines = _load_lines(config)
    model = config.model_name

    if slots is not None:
        base, model = model, wrapper_class_name(config.model_name, "composition")
        lines += _derived_model(model, base, composition.redeclare_modifier(slots), command_line_options)

    if build_values:
        modifiers = ", ".join(f"{name}={value}" for name, value in sorted(build_values.items()))
        base, model = model, wrapper_class_name(config.model_name, "variant")
        if slots is not None:
            lines += _derived_model(model, base, modifiers, command_line_options)
        else:
            lines += _variant_of_model(model, base, modifiers)

    # Of a class that extends a model named through inheritance OMC knows no experiment.
    lines += _data("simulation_options", f"getSimulationOptions({declaring_class or model});")
    # Read from the model: a wrapper's extends passes on experiment, but not this annotation.
    lines += _data("solver", f'getAnnotationModifierValue({config.model_name}, "{_FLAGS}", "s");')
    # As for the compiler options: of a model named through inheritance only this finds it.
    lines += _data("instance_solver", _print_instance_annotation(config.model_name, _FLAGS))
    lines += [_errors(Stage.SIMULATION_OPTIONS)]

    if config.fmu is not None:
        lines += _export_fmu(model, config.fmu, file_name_prefix)
    else:
        lines += _build_model(model, file_name_prefix)
    # Only now: translating loads the libraries that the model names without a ``uses``.
    lines += _data("loaded_libraries", "getLoadedLibraries();")
    # That only gives directories; the source files tell what in one of them is the library.
    # Each line names its library, so that a library without a file leaves the others in place.
    lines += ["mtoolsLibraries := getLoadedLibraries();"]
    lines += _data(
        "library_files",
        "for mtoolsIndex in 1:size(mtoolsLibraries, 1) loop"
        ' print(mtoolsLibraries[mtoolsIndex, 1] + "\\t"'
        ' + getSourceFile(stringTypeName(mtoolsLibraries[mtoolsIndex, 1])) + "\\n"); end for;',
    )
    lines += [_errors(Stage.LOADED_LIBRARIES)]
    return "\n".join(lines) + "\n"


def _build_model(model: str, file_name_prefix: str) -> list[str]:
    """Return the statements that translate ``model`` and compile it."""
    return [
        f"result := buildModel({model}, fileNamePrefix={_string(file_name_prefix)});",
        _errors(Stage.TRANSLATE),
        # buildModel reports translation and make failures alike; a makefile means
        # translation succeeded and make failed.
        f'if result[1] == "" then'
        f" if regularFileExists({_string(file_name_prefix + '.makefile')}) then exit({int(Stage.COMPILE)});"
        f" else exit({int(Stage.TRANSLATE)}); end if; end if;",
    ]


def _load_lines(config: BuildConfig) -> list[str]:
    """The stages that set the options and load the libraries and sources."""
    fmi_filter = ["--fmiFilter=internal"] if config.fmu is not None and config.fmu.emit_protected else []
    flags = " ".join([f"--simCodeTarget={config.target}", "-q", *fmi_filter, *map(_flag, config.omc_flags.items())])
    lines = _checked(f"ok := setCommandLineOptions({_string(flags)});", Stage.OPTIONS)

    directories = [str(library.directory) for library in config.libraries if library.directory is not None]
    if directories:
        prefix = _string(":".join(directories) + ":")
        lines += _checked(f"ok := setModelicaPath({prefix} + getModelicaPath());", Stage.LIBRARY_PATH)

    for library in config.libraries:
        lines += _checked(f"ok := {_load_model(library)};", Stage.LOAD_LIBRARIES)

    for source in [*config.extra_sources, config.model_path]:
        root = package_root(Path(source))
        load = root / "package.mo" if root.is_dir() else root
        lines += _checked(f"ok := loadFile({_string(str(load))});", Stage.LOAD_SOURCES)
    return lines


def parse_output(stdout: str) -> ScriptOutput:
    """Parse the marked sections a build script printed to stdout."""
    errors: dict[Stage, str] = {}
    data: dict[str, str] = {}
    section: tuple[str, str] | None = None
    content: list[str] = []
    for line in stdout.splitlines():
        if section is None and line.startswith(_BEGIN):
            kind, name = line[len(_BEGIN) :].split(maxsplit=1)  # a quoted class name has spaces
            section, content = (kind, name), []
        elif section is not None and line == _END:
            kind, name = section
            text = "\n".join(content).strip()
            if kind == "errors":
                stage = Stage(int(name))
                errors[stage] = "\n".join(filter(None, [errors.get(stage, ""), text]))
            else:
                data[name] = text
            section = None
        elif section is not None:
            content.append(line)

    instances = {
        name[len(_INSTANCE) :]: json.loads(text) if text else None
        for name, text in data.items()
        if name.startswith(_INSTANCE)
    }
    failures = [
        said
        for name, instance in instances.items()
        if instance is None and (said := data.get(_INSTANCE_ERRORS + name, "")) and not _names_no_class(name, said)
        # A redeclaration that can't be looked up only limits the check of the paths past it.
        and not name.startswith(composition.LOOKUP)
    ]

    return ScriptOutput(
        diagnostics=errors,
        loaded_libraries=_loaded_libraries(data.get("loaded_libraries", ""), data.get("library_files", "")),
        experiment=_experiment(data) if "simulation_options" in data else None,
        instances=instances,
        instance_failures="\n".join(failures),
        command_line_options=_command_line_options(data),
    )


def _print_instance_annotation(model_name: str, annotation: str) -> str:
    return f'print(getModelInstanceAnnotation({model_name}, {{"{annotation}"}}));'


def _instance_annotation(data: Mapping[str, str], section: str, annotation: str) -> Any:
    """The value of ``annotation`` in the ``getModelInstanceAnnotation`` output of ``section``."""
    if not (text := data.get(section, "")):
        return None
    # A string comes with its Modelica escapes, and with any control characters as they are.
    return json.loads(text, strict=False).get("annotation", {}).get(annotation)


def _command_line_options(data: Mapping[str, str]) -> str | None:
    """The Modelica expression of the model's compiler-options annotation, if it has one."""
    # Printed as "{<expression>}", or "{}" without the annotation.
    if expression := data.get("command_line_options", "")[1:-1]:
        return expression
    value = _instance_annotation(data, "instance_annotation", _OPTIONS)
    return f'"{value}"' if isinstance(value, str) else None


def _names_no_class(name: str, errors: str) -> bool:
    """Whether ``errors`` say that ``name`` is no class, rather than one OMC can't instantiate."""
    messages = (
        f"Class {name} not found in scope",
        f"Expected {name} to be a class",
        f"Class name '{name}' was found via a component",
    )
    return any(message in errors for message in messages)


def output_after_sections(stdout: str) -> str:
    """Return what a script printed after its last section marker: where an aborted one says why."""
    lines = stdout.splitlines()
    markers = [number for number, line in enumerate(lines) if line.startswith((_BEGIN, _END))]
    return "\n".join(lines[markers[-1] + 1 :] if markers else lines)


def _checked(statement: str, stage: Stage) -> list[str]:
    return [statement, _errors(stage), f"if not ok then exit({int(stage)}); end if;"]


def _export_fmu(model: str, fmu: FmuExportConfig, file_name_prefix: str) -> list[str]:
    """Return the statements that translate ``model`` and export it as an FMU.

    ``translateModel`` writes ``<prefix>_init.xml``, which the build's variables come
    from. ``buildModelFMU`` translates again and reports the same warnings, so the
    first translation's error string is printed only when it fails.
    """
    prefix = _string(file_name_prefix)
    return [
        f"ok := translateModel({model}, fileNamePrefix={prefix});",
        _READ_ERRORS,
        f"if not ok then {_print_errors(Stage.TRANSLATE)} exit({int(Stage.TRANSLATE)}); end if;",
        f"result := buildModelFMU({model}, version={_string(FMI_VERSION)}, fmuType={_string(fmu.fmu_type)},"
        f" fileNamePrefix={prefix});",
        _errors(Stage.TRANSLATE),
        # As for buildModel, the makefile tells a failed make from a failed translation.
        f'if result == "" then'
        f" if regularFileExists({_string(file_name_prefix + '_FMU.makefile')}) then exit({int(Stage.COMPILE)});"
        f" else exit({int(Stage.TRANSLATE)}); end if; end if;",
    ]


def _errors(stage: Stage) -> str:
    return f"{_READ_ERRORS}\n{_print_errors(stage)}"


def _print_errors(stage: Stage) -> str:
    """Print the error string read last into stage ``stage``'s marked section."""
    return f'print("{_BEGIN} errors {int(stage)}\\n" + mtoolsErrors + "\\n{_END}\\n");'


def _derived_model(name: str, base: str, modifiers: str, command_line_options: str | None) -> list[str]:
    """Load a model ``name`` that extends ``base`` with ``modifiers``.

    ``extends`` doesn't pass on the compiler-options annotation, so it is written again.
    """
    annotation = "" if command_line_options is None else f"{_OPTIONS_ANNOTATION}{command_line_options});"
    model = f"{_extends(name, base, modifiers)}{annotation} end {name};"
    return _checked(f"ok := loadString({_string(model)});", Stage.LOAD_SOURCES)


def _variant_of_model(name: str, model_name: str, modifiers: str) -> list[str]:
    """Load a model ``name`` that extends the model ``model_name`` with ``modifiers``.

    As ``_derived_model``, but the script reads the compiler-options annotation itself, so
    that a variant takes no OMC process besides its build. Like a build of the model, this
    ignores an annotation the model only inherits.
    """
    # typeNameString gives "{<expression>}", or "{}" without the annotation. OMC's scripting has
    # no substring, so a group of the regex takes what is between the braces, whatever it holds.
    split = '(mtoolsMatches, mtoolsGroups) := regex(typeNameString(mtoolsOptions), "^[{](.*)[}]$", 2);'
    annotation = f'{_string(_OPTIONS_ANNOTATION)} + mtoolsAnnotation + ");"'
    model = f'{_string(_extends(name, model_name, modifiers))} + mtoolsAnnotation + {_string(f" end {name};")}'
    return [
        f"mtoolsOptions := getNamedAnnotation({model_name}, __OpenModelica_commandLineOptions);",
        split,
        "mtoolsAnnotation := mtoolsGroups[2];",
        f'if mtoolsAnnotation <> "" then mtoolsAnnotation := {annotation}; end if;',
        *_checked(f"ok := loadString({model});", Stage.LOAD_SOURCES),
    ]


def _extends(name: str, base: str, modifiers: str) -> str:
    """The head of a model ``name`` that extends ``base`` with ``modifiers``."""
    # A leading dot: OMC would look ``base`` up in the model itself first.
    return f"model {name} extends .{base.lstrip('.')}({modifiers});"


def _data(name: str, call: str) -> list[str]:
    """Echo the result of ``call`` into a data section."""
    return [f'print("{_BEGIN} data {name}\\n");', call, f'print("{_END}\\n");']


def _flag(item: tuple[str, str | None]) -> str:
    name, value = item
    return name if value is None else f"{name}={value}"


def _load_model(library: Library) -> str:
    if library.version is None:
        return f"loadModel({library.name})"
    return f"loadModel({library.name}, {{{_string(library.version)}}}, requireExactVersion=true)"


def _string(value: str) -> str:
    """Quote ``value`` as a Modelica string literal."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _unquote(literal: str) -> str:
    return re.sub(r"\\(.)", r"\1", literal)


def _loaded_libraries(text: str, files: str) -> tuple[LoadedLibrary, ...]:
    """The libraries of ``getLoadedLibraries()`` output ``text``, with the source file that each
    ``<library>\\t<file>`` line of ``files`` gives."""
    strings = [_unquote(match) for match in _QUOTED.findall(text)]
    sources = {name: file for name, _tab, file in (line.partition("\t") for line in files.splitlines())}
    libraries = []
    for name, path in zip(strings[::2], strings[1::2]):
        source = Path(sources[name]) if sources.get(name) else None
        single = None if source is None or source.name in ("package.mo", "package.moc") else source
        libraries.append(LoadedLibrary(name, Path(path), single))
    return tuple(libraries)


def _experiment(data: Mapping[str, str]) -> Experiment:
    start, stop, tolerance, _intervals, interval = data["simulation_options"].strip("()").split(",")
    return Experiment(
        start_time=float(start),
        stop_time=float(stop),
        interval=float(interval),
        tolerance=float(tolerance),
        solver=_solver(data) or DEFAULT_SOLVER,
    )


def _solver(data: Mapping[str, str]) -> str | None:
    """The solver that the model's simulation-flags annotation names, if it does."""
    if (solvers := _QUOTED.findall(data.get("solver", ""))) and solvers[0]:
        return _unquote(solvers[0])
    flags = _instance_annotation(data, "instance_solver", _FLAGS)
    solver = flags.get("s") if isinstance(flags, Mapping) else None
    return _unquote(solver) if isinstance(solver, str) else None


string_literal = _string
