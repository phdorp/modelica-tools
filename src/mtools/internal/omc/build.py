"""Build a model with an OMC process running a generated ``.mos`` script; a composed build
first inspects the model with further ones."""

from __future__ import annotations

import logging
import subprocess
import zipfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, NoReturn

import pandas as pd

from mtools.errors import CompileError, ConfigError, TranslationError
from mtools.internal.omc import (cache, composition, diagnostics, run,
                                 variants, workdir)
from mtools.internal.omc.composition import ResolvedSlot
from mtools.internal.omc.config import (INVALID_CONFIG_HEADER, BuildConfig,
                                        RunSettings, Target)
from mtools.internal.omc.init_xml import Variable, read_variables
from mtools.internal.omc.script import (Experiment, LoadedLibrary,
                                        ScriptOutput, Stage, build_script,
                                        inspection_script,
                                        output_after_sections, parse_output,
                                        wrapper_class_name)

logger = logging.getLogger(__name__)

OMC = "omc"
FILE_NAME_PREFIX = "model"
SCRIPT_NAME = "build.mos"
INSPECTION_SCRIPT_NAME = "inspect.mos"

CPP_FMU_WARNING = (
    "Exporting {model} from the Cpp target: the FMU is Model Exchange only, time events"
    " (when sample(...)) broke silently under FMPy, and resources and shared libraries"
    " aren't copied into it."
)


@dataclass(frozen=True)
class Build:
    """One model compiled with one build config, ready to run any number of times.

    A build is never changed after it is made; runs write nothing into its directory.

    Attributes:
        config: The build config it was made from.
        directory: Directory holding the executable (or, for an FMU export, the FMU) and
            ``<prefix>_init.xml``.
        file_name_prefix: Name of the executable and its generated files.
        variables: Every variable of ``<prefix>_init.xml`` by name.
        experiment: The model's experiment annotation (OMC defaults where unset).
        loaded_libraries: The classes OMC had loaded (``getLoadedLibraries()``).
        owned: Whether the directory belongs to this build alone (``MTOOLS_NO_CACHE``)
            and is deleted by ``close()``; a cached build's directory never is.
        build_values: For a build variant, the modifier text of the parameters fixed in
            it, by name; empty for a plain build.
    """

    config: BuildConfig
    directory: Path
    file_name_prefix: str
    variables: Mapping[str, Variable]
    experiment: Experiment
    loaded_libraries: tuple[LoadedLibrary, ...]
    owned: bool = False
    build_values: Mapping[str, str] = field(default_factory=dict)

    def close(self) -> None:
        """Delete the build directory if this build owns it (uncached); else do nothing."""
        if self.owned:
            workdir.discard(self.directory)

    def __enter__(self) -> Build:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @property
    def model_name(self) -> str:
        return self.config.model_name

    @property
    def described(self) -> str:
        return self.config.described

    @property
    def target(self) -> Target:
        return self.config.target

    @property
    def fmu_path(self) -> Path:
        """The exported FMU of a build whose config sets ``fmu``."""
        return self.directory / f"{self.file_name_prefix}.fmu"

    @property
    def parameters(self) -> dict[str, Variable]:
        """The variables a run may name: parameters, and other variables whose start
        value a run can change (e.g. states)."""
        return {
            name: variable
            for name, variable in self.variables.items()
            if variable.variability == "parameter" or variable.changeable
        }

    def simulate(self, settings: RunSettings) -> pd.DataFrame:
        """Run the build with ``settings`` and return its result.

        The run directory is deleted when this returns or raises (``MTOOLS_KEEP_RUNS=1``
        keeps it).

        A requested parameter the plain build fixed (an array size, an if-equation
        selector, ``Evaluate=true``) is built into a variant first, which is cached like
        any build; the other parameters are set on the variant per run.
        """
        if not self.build_values:
            split = variants.split_parameters(
                settings.parameters, self.variables, self.model_name, described=self.described
            )
            if split.build_values:
                log_variant(self.described, split.build_values)
                with build(self.config, split.build_values, self.experiment.from_declaring_class) as variant:
                    return variant.simulate(replace(settings, parameters=dict(split.run_parameters)))
        return run.simulate(self, settings)


def log_variant(described: str, names: Iterable[str]) -> None:
    """Log at INFO that a variant of the model ``described`` is built because of the parameters ``names``."""
    quoted = [f"'{name}'" for name in names]
    logger.info(
        "Building a variant of %s because %s fixed at build time",
        described,
        ", ".join(quoted) + (" is" if len(quoted) == 1 else " are"),
    )


def build(
    config: BuildConfig,
    build_values: Mapping[str, str] | None = None,
    named_through_inheritance: bool = False,
    slot_groups: Mapping[str, str] | None = None,
) -> Build:
    """Build ``config``, or take it from the cache when nothing changed.

    With ``MTOOLS_NO_CACHE=1`` the build is made in a directory of its own under
    ``runs/``; call ``Build.close()`` (or use the build as a context manager) to delete it.

    Args:
        config: What to build.
        build_values: Modifier text by name of parameters to fix at build time; makes a
            variant (see ``Build.simulate``), cached under a key that includes them.
        named_through_inheritance: Whether an earlier build of ``config`` found the model to
            be named through inheritance (``Experiment.from_declaring_class``). A variant is then
            built as a wrapper of the model with its annotations, as that build was.
        slot_groups: The Hydra group that sets each slot path of ``config.class_choices``, to name
            in the error for a stale choice. Not part of the cache key.

    Raises:
        ConfigError: A ``config.class_choices`` path names no element, or its class doesn't exist.
        TranslationError: OMC failed to set options, load or translate the model.
        CompileError: Compiling or linking the generated code failed.
    """
    if _is_cpp_export(config):
        logger.warning(CPP_FMU_WARNING.format(model=config.described))
    if workdir.no_cache():
        # First: a failed inspection leaves no run directory.
        composed = _composition(config, named_through_inheritance, slot_groups)
        result = _make_or_wrap(config, lambda: workdir.new_run_directory("build-"), build_values, composed)
        directory = result.directory
        logger.info("Built %s without cache in %s", config.described, directory)
        return replace(result, owned=True)

    key = cache.cache_key(config, build_values)
    hit = cache.lookup(key, config)
    if hit is None:
        composed = _composition(config, named_through_inheritance, slot_groups)
        result = _make_or_wrap(config, workdir.new_tmp_directory, build_values, composed)
        directory, published = cache.publish(result.directory, key)
        if published:
            logger.info("Built %s (cache key %s)", config.described, key[:12])
            return replace(result, directory=directory)
        hit = cache.lookup(key, config)
        if hit is None:  # removed again meanwhile; keep this build's data uncached
            return _make_or_wrap(config, lambda: workdir.new_run_directory("build-"), build_values, composed)
    directory, record = hit
    logger.info("Reused cached build of %s (cache key %s)", config.described, key[:12])
    return Build(
        config=config,
        directory=directory,
        file_name_prefix=FILE_NAME_PREFIX,
        variables=read_variables(directory / f"{FILE_NAME_PREFIX}_init.xml"),
        experiment=record.experiment,
        loaded_libraries=record.loaded_libraries,
        build_values=dict(build_values or {}),
    )


@dataclass(frozen=True)
class _Composition:
    """What a build that extends the model in a wrapper needs from the inspection of the model;
    empty for a plain build.

    Attributes:
        slots: The resolved class choices; ``None`` for a build of the model itself. Empty for
            a wrapper that redeclares nothing, which builds a model named through inheritance.
        command_line_options: The model's compiler options, which the composed build repeats.
        declaring_class: The name of the class that declares the model, if it is named
            through inheritance.
    """

    slots: Mapping[str, ResolvedSlot] | None = None
    command_line_options: str | None = None
    declaring_class: str | None = None


def _composition(
    config: BuildConfig, named_through_inheritance: bool = False, slot_groups: Mapping[str, str] | None = None
) -> _Composition:
    """Inspect the model, only when ``config`` has class choices or the model is known to be
    named through inheritance."""
    if config.class_choices:
        return _inspect(config, slot_groups)
    return (_wrapper_of_inherited(config) if named_through_inheritance else None) or _Composition()


def _inspect(config: BuildConfig, slot_groups: Mapping[str, str] | None = None) -> _Composition:
    """Resolve ``config.class_choices`` against the instance trees OMC prints for them.

    One OMC process prints the trees of the model and the chosen classes. A further one
    runs while a path leads into a class those trees don't expand, printing the classes
    the last one showed to be missing. Paths still rejected are then looked up in the
    composition made so far (``_resolve_composed``).
    """
    instances: dict[str, Mapping[str, Any] | None] = {}
    needed = list(dict.fromkeys([config.model_name, *config.class_choices.values()]))
    while needed:
        output = _inspection(config, needed)
        instances.update(output.instances)
        if instances[config.model_name] is None:
            _fail_without_instance(config)
        resolution = composition.resolve_slots(
            config.model_name, config.class_choices, instances, slot_groups=slot_groups
        )
        needed = list(resolution.needed)
    slots, problems = dict(resolution.slots), dict(resolution.problems)
    while problems and (found := _resolve_composed(config, slots, problems, instances)):
        slots |= found
        problems = {path: line for path, line in problems.items() if path not in found}
    if problems:
        missing = {path: name for path, name in resolution.missing.items() if path in problems}
        problems |= _unreplaceable(config, missing)
        raise ConfigError(
            INVALID_CONFIG_HEADER.format(config.model_name),
            model_name=config.model_name,
            diagnostics="\n".join(problems.values()),
        )
    return _Composition(slots, output.command_line_options, _declaring_class(config, instances))


def _unreplaceable(config: BuildConfig, missing: Mapping[str, str]) -> dict[str, str]:
    """The problem line of each path whose last element is a class that isn't replaceable.

    ``missing`` holds the name of the class each path's last element would be. OMC's tree
    leaves such a class out, but it prints the class when asked for it by name; that costs a
    process, so it only runs once a path is rejected. A class OMC can't instantiate stays
    "has no element".
    """
    if not missing:
        return {}
    names = list(dict.fromkeys(missing.values()))
    try:
        found = _inspection(config, names).instances
    except TranslationError:  # one of them can't be instantiated: ask for each
        found = {}
        for name in names:
            try:
                found |= _inspection(config, [name]).instances
            except TranslationError as error:
                logger.debug("Can't inspect '%s':\n%s", name, error)
    return {path: composition.not_replaceable(path) for path, name in missing.items() if found.get(name) is not None}


def _declaring_class(config: BuildConfig, instances: Mapping[str, Mapping[str, Any] | None]) -> str | None:
    """The name of the class that declares the model if it is named through inheritance, else ``None``."""
    declared = str((instances[config.model_name] or {}).get("name", config.model_name))
    return None if declared == config.model_name.lstrip(".") else declared


def _wrapper_of_inherited(config: BuildConfig) -> _Composition | None:
    """The wrapper that builds the model with no redeclarations, if it is named through inheritance.

    OMC 1.27.2 can't translate such a model itself (``Internal error createModelInfo failed``), but
    a wrapper that extends it has a real name. One OMC process tells whether the model is named
    through inheritance; ``None`` if it isn't, or if that can't be told.
    """
    try:
        output = _inspection(config, [config.model_name])
    except (TranslationError, CompileError) as error:
        logger.debug("Can't inspect %s:\n%s", config.described, error)
        return None
    if (declaring_class := _declaring_class(config, output.instances)) is None:
        return None
    return _Composition({}, output.command_line_options, declaring_class)


def _resolve_composed(
    config: BuildConfig,
    slots: Mapping[str, ResolvedSlot],
    rejected: Iterable[str],
    instances: Mapping[str, Mapping[str, Any] | None],
) -> Mapping[str, ResolvedSlot]:
    """The slots among the ``rejected`` paths that only the composition of ``slots`` has.

    OMC's trees of the model show a class slot as declared also where a choice redeclares it,
    so that what is typed by it looks to have the elements of the declared class. Only the
    composition of a class slot differs in that; without one, or with no tree of it, there
    are none.
    """
    paths = {path: config.class_choices[path] for path in rejected}
    paths = {path: class_name for path, class_name in paths.items() if instances.get(class_name) is not None}
    if not paths or all(slot.restriction is None for slot in slots.values()):
        return {}
    wrapper = wrapper_class_name(config.model_name, "composition")
    trees = dict(instances)
    needed = [wrapper]
    while needed:
        try:
            trees.update(_inspection(config, needed, slots).instances)
        except TranslationError as error:  # the paths stay rejected
            logger.debug("Can't inspect the composition of %s:\n%s", config.described, error)
            return {}
        if trees[wrapper] is None:
            return {}
        resolution = composition.resolve_slots(wrapper, paths, trees, composed=wrapper)
        needed = list(resolution.needed)
    return resolution.slots


def _fail_without_instance(config: BuildConfig) -> NoReturn:
    """Raise for a model whose instance tree OMC doesn't print, against which no class choice
    can be resolved.

    Raises:
        TranslationError: The plain build's, as for a model that doesn't exist; its own when
            that build succeeds.
        CompileError: The plain build failed to compile.
    """
    directory = workdir.new_tmp_directory()
    _make(config, directory, None, _Composition())  # deletes the directory when it fails
    workdir.discard(directory)
    source = Path(config.model_path).absolute()
    raise TranslationError(
        f"Modelica translation failed for {config.described} ({source}):",
        model_name=config.model_name,
        diagnostics="build.class_choices can't be applied: OMC printed no instance tree of the model",
    )


def _inspection(
    config: BuildConfig, class_names: Sequence[str], slots: Mapping[str, ResolvedSlot] | None = None
) -> ScriptOutput:
    """What one OMC process prints about the model and ``getModelInstance()`` of ``class_names``,
    with the composition wrapper of ``slots`` defined if given."""
    directory = workdir.new_tmp_directory()
    try:
        (directory / INSPECTION_SCRIPT_NAME).write_text(inspection_script(config, class_names, slots))
        # The line says "class choices" only for a config that has some.
        inspected = config.described if config.class_choices else None
        if inspected:
            logger.debug("Inspecting class choices of %s and the classes %s in %s", inspected, list(class_names), directory)
        else:
            logger.debug("Inspecting '%s' and the classes %s in %s", config.model_name, list(class_names), directory)
        completed = _run_script(directory, INSPECTION_SCRIPT_NAME, inspected)
        output = parse_output(completed.stdout)
        printed = set(class_names) <= output.instances.keys()
        # An aborted script can exit 0; a class OMC can't instantiate no longer aborts it.
        if completed.returncode != 0 or not printed or output.instance_failures:
            # The sections hold whole instance trees, too much to report: keep what came after them.
            stdout = output_after_sections(completed.stdout)
            raise _script_error(config, completed, stdout, output, directory)
        return output
    finally:
        workdir.discard(directory)


#: What OMC 1.27.2 says when it can't translate a model that is named through inheritance.
_INTERNAL_ERROR = "Internal error createModelInfo failed"


def _make_or_wrap(
    config: BuildConfig,
    new_directory: Callable[[], Path],
    build_values: Mapping[str, str] | None,
    composed: _Composition,
) -> Build:
    """``_make`` in a new directory; for a build of the model itself that fails with OMC's internal
    error, once more as the wrapper of a model named through inheritance, if it is one."""
    try:
        return _make(config, new_directory(), build_values, composed)
    except TranslationError as error:
        if composed.slots is not None or _INTERNAL_ERROR not in error.diagnostics:
            raise
        if (wrapped := _wrapper_of_inherited(config)) is None:
            raise
        logger.debug("Building %s as a wrapper of the class %s", config.described, wrapped.declaring_class)
        return _make(config, new_directory(), build_values, wrapped)


def _make(
    config: BuildConfig,
    directory: Path,
    build_values: Mapping[str, str] | None,
    composed: _Composition,
) -> Build:
    """Run OMC in ``directory``; delete the directory if the build fails."""
    try:
        return _run_omc(config, directory, build_values, composed)
    except BaseException:
        workdir.discard(directory)
        raise


def _run_omc(
    config: BuildConfig,
    directory: Path,
    build_values: Mapping[str, str] | None,
    composed: _Composition,
) -> Build:
    script = directory / SCRIPT_NAME
    script.write_text(
        build_script(
            config,
            FILE_NAME_PREFIX,
            build_values,
            composed.slots,
            composed.command_line_options,
            composed.declaring_class,
        )
    )
    logger.debug("Building %s in %s", config.described, directory)

    completed = _run_script(directory, SCRIPT_NAME)
    output = parse_output(completed.stdout)
    if completed.returncode != 0 or output.experiment is None:
        raise _script_error(config, completed, completed.stdout, output, directory)
    experiment = replace(output.experiment, from_declaring_class=composed.declaring_class is not None)
    stage_text = _stage_text(output)
    _log_build_diagnostics(config.described, stage_text)

    if _is_cpp_export(config):
        _extract_init_xml(config, directory)
    cache.save_record(directory, cache.new_record(config, experiment, output.loaded_libraries))
    return Build(
        config=config,
        directory=directory,
        file_name_prefix=FILE_NAME_PREFIX,
        variables=read_variables(directory / f"{FILE_NAME_PREFIX}_init.xml"),
        experiment=experiment,
        loaded_libraries=output.loaded_libraries,
        build_values=dict(build_values or {}),
    )


def _run_script(directory: Path, script_name: str, inspected: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run OMC on the script ``script_name`` in ``directory``; ``inspected`` names the composed model
    that the script inspects, if any, for the log."""
    completed = subprocess.run(
        [OMC, script_name], cwd=directory, capture_output=True, text=True, errors="replace", check=False
    )
    what = f" while inspecting {inspected}" if inspected else ""
    logger.debug(
        "omc exited with %d%s.\nstdout:\n%s\nstderr:\n%s", completed.returncode, what, completed.stdout, completed.stderr
    )
    return completed


def _stage_text(output: ScriptOutput) -> str:
    return "\n".join(text for text in [*output.diagnostics.values(), output.instance_failures] if text)


def _script_error(
    config: BuildConfig, completed: subprocess.CompletedProcess[str], stdout: str, output: ScriptOutput, directory: Path
) -> TranslationError | CompileError:
    """The exception for a script that didn't get through; ``stdout`` is the part of its output to report."""
    raw_output = (stdout + completed.stderr).strip()
    return _build_error(config, completed.returncode, _stage_text(output), raw_output, directory)


def _is_cpp_export(config: BuildConfig) -> bool:
    """Whether ``config`` exports an FMU from the Cpp target."""
    return config.fmu is not None and config.target == "Cpp"


def _extract_init_xml(config: BuildConfig, directory: Path) -> None:
    """Copy ``<prefix>_init.xml`` out of the FMU that ``config`` exported into ``directory``:
    ``translateModel`` writes none for Cpp.

    Raises:
        CompileError: The FMU is no zip archive or holds no ``sources/<prefix>_init.xml``.
    """
    name = f"{FILE_NAME_PREFIX}_init.xml"
    fmu_path = directory / f"{FILE_NAME_PREFIX}.fmu"
    try:
        with zipfile.ZipFile(fmu_path) as archive:
            (directory / name).write_bytes(archive.read(f"sources/{name}"))
    except (OSError, KeyError, zipfile.BadZipFile) as error:
        raise CompileError(
            f"Modelica build failed for {config.described} ({Path(config.model_path).absolute()}):",
            model_name=config.model_name,
            diagnostics=f"can't read sources/{name} from the exported FMU {fmu_path}: {error}",
        ) from None


def _log_build_diagnostics(described: str, stage_text: str) -> None:
    """Log what OMC and the C compiler said about a build that succeeded."""
    if warnings := diagnostics.translation_warnings(stage_text):
        logger.warning("Modelica translation of %s reported warnings:\n%s", described, warnings)
    if notes := diagnostics.notifications(stage_text):
        logger.debug("OMC notifications for %s:\n%s", described, notes)
    if compiler := diagnostics.compiler_warnings(stage_text):
        logger.debug("C compiler warnings for %s:\n%s", described, compiler)


def _build_error(
    config: BuildConfig, returncode: int, stage_text: str, raw_output: str, directory: Path
) -> TranslationError | CompileError:
    """The exception for a failed build; ``stage_text`` is OMC's error strings, ``raw_output`` its raw output.

    Under ``MTOOLS_KEEP_RUNS=1`` the diagnostics end with the kept build directory.
    """
    source = Path(config.model_path).absolute()
    if returncode == Stage.COMPILE:
        return CompileError(
            f"Modelica build failed for {config.described} ({source}):",
            model_name=config.model_name,
            diagnostics=workdir.with_run_directory(diagnostics.filter_compile(stage_text or raw_output), directory),
        )
    return TranslationError(
        f"Modelica translation failed for {config.described} ({source}):",
        model_name=config.model_name,
        diagnostics=workdir.with_run_directory(
            diagnostics.filter_translation(stage_text) or diagnostics.filter_translation(raw_output) or raw_output,
            directory,
        ),
    )
