"""The build cache: content-hash keys, validating a hit, and publishing a build.

A key is a hash of everything that determines a build's content, never of timestamps.
A hit must also pass validation: every package on the build's input list
(``getLoadedLibraries()``) must still hash to the value recorded when it was built.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from mtools.internal.omc import workdir
from mtools.internal.omc.composition import ResolvedSlot
from mtools.internal.omc.config import (BuildConfig, FmuExportConfig, Library,
                                        Target)
from mtools.internal.omc.packages import package_root
from mtools.internal.omc.script import (FMI_VERSION, Experiment, LoadedLibrary,
                                        build_script)

logger = logging.getLogger(__name__)

# Bump when a change to the backend alters builds without altering the build script.
BACKEND_REVISION = "2"
RECORD_NAME = "mtools-build.json"
_TOOLS_SCRIPT = (
    "getVersion();\ngetCompiler();\ngetCXXCompiler();\ngetInstallationDirectoryPath();\ngetHomeDirectoryPath();\n"
)
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
#: A config using every part of the build-script template, to hash the template by.
_SAMPLE = BuildConfig(
    model_path=Path("model.mo"),
    model_name="Model",
    target="Cpp",
    extra_sources=(Path("extra.mo"),),
    libraries=(Library("Lib", "1.0", Path("libs")), Library("Other")),
    omc_flags={"-d": "nogen", "--flag": None},
    class_choices={"a": "Lib.A", "a.M": "Lib.B"},
)
#: The class choices of ``_SAMPLE`` resolved, one slot per kind the template writes differently.
_SAMPLE_SLOTS = {"a": ResolvedSlot("a", "Lib.A", None), "a.M": ResolvedSlot("a.M", "Lib.B", "model")}


@dataclass(frozen=True)
class OmcInfo:
    """What OMC reports about itself.

    Attributes:
        version: ``getVersion()``.
        c_compiler: ``getCompiler()``, the C compiler command OMC builds with.
        cxx_compiler: ``getCXXCompiler()``, the C++ compiler command of Cpp builds.
        library_directories: Where installed libraries are: OMC's own and the package
            manager's.
    """

    version: str
    c_compiler: str
    cxx_compiler: str
    library_directories: tuple[Path, ...] = ()


@dataclass(frozen=True)
class BuildRecord:
    """What a cached build stores next to its files.

    Attributes:
        experiment: The model's experiment annotation.
        loaded_libraries: The build's input list, ``getLoadedLibraries()``.
        hashes: Input hash per entry of ``loaded_libraries``, in the same order.
        roots: The tracked source and library roots the build was made from, so a hit
            for the same sources at another path (another checkout) can be validated
            there.
    """

    experiment: Experiment
    loaded_libraries: tuple[LoadedLibrary, ...]
    hashes: tuple[str, ...]
    roots: tuple[Path, ...] = ()


def hash_path(path: Path) -> str:
    """Return a content hash of a file, or of a directory's relative names and contents."""
    digest = hashlib.sha256()
    path = Path(path)
    if path.is_dir():
        for file in sorted(path.rglob("*")):
            if file.is_file():
                digest.update(file.relative_to(path).as_posix().encode() + b"\0")
                digest.update(_file_hash(file).encode())
    elif path.is_file():
        digest.update(_file_hash(path).encode())
    else:
        digest.update(b"missing")
    return digest.hexdigest()


def cache_key(config: BuildConfig, build_values: Mapping[str, str] | None = None) -> str:
    """Return the cache key of ``config``.

    Args:
        config: The build config.
        build_values: Parameter values fixed at build time (build variants), by name.
            Different values give different keys.
    """
    sources = [
        {"root": hash_path(root), "file": _relative(Path(source), root)}
        for source in [*config.extra_sources, config.model_path]
        for root in [package_root(Path(source))]
    ]
    libraries = [
        {"name": library.name, "version": library.version, "directory": _directory_hash(library)}
        for library in config.libraries
    ]
    description = {
        "model": config.model_name,
        "sources": sources,
        "libraries": libraries,
        "target": config.target,
        "omc_flags": sorted((name, value) for name, value in config.omc_flags.items()),
        "class_choices": sorted(config.class_choices.items()),
        "build_values": sorted((build_values or {}).items()),
        "omc": omc_info().version,
        "compilers": compiler_versions(config.target),
        "backend": backend_version(),
    }
    if config.fmu is not None:
        description["fmu"] = {
            "kind": "fmu",
            "fmi_version": FMI_VERSION,
            "fmu_type": config.fmu.fmu_type,
            "emit_protected": config.fmu.emit_protected,
            "cmake": cmake_version(),
            "script": fmu_script_version(),
        }
    return hashlib.sha256(json.dumps(description, sort_keys=True).encode()).hexdigest()


@functools.cache
def omc_info() -> OmcInfo:
    """Ask OMC for its version, compilers and library directories, once per process."""
    with tempfile.TemporaryDirectory() as directory:
        (Path(directory) / "tools.mos").write_text(_TOOLS_SCRIPT)
        output = _tool_output(["omc", "tools.mos"], cwd=directory)
    strings = [re.sub(r"\\(.)", r"\1", literal) for literal in _QUOTED.findall(output)]
    if len(strings) != 5:
        return OmcInfo(output or "unknown", "unknown", "unknown")
    version, c_compiler, cxx_compiler, installation, home = strings
    directories = (Path(installation) / "lib" / "omlibrary", Path(home) / ".openmodelica" / "libraries")
    return OmcInfo(version, c_compiler, cxx_compiler, directories)


def compiler_versions(target: Target) -> dict[str, str]:
    """Return the command and ``--version`` output of each compiler OMC uses for ``target``."""
    info = omc_info()
    commands = {"c": info.c_compiler}
    if target == "Cpp":
        commands["cxx"] = info.cxx_compiler
    return {kind: f"{command}\n{tool_version(command)}" for kind, command in commands.items()}


@functools.cache
def tool_version(command: str) -> str:
    """Return the ``--version`` output of a compiler command such as ``clang++ -std=c++17``."""
    return _tool_output([*shlex.split(command), "--version"])


@functools.cache
def cmake_version() -> str:
    """Return the ``--version`` output of the ``cmake`` on ``PATH``, which OMC's FMU export
    calls, once per process. Only the output is keyed, not the path, so the same CMake
    installed elsewhere keeps the cached exports."""
    return _tool_output([shutil.which("cmake") or "cmake", "--version"])


@functools.cache
def backend_version() -> str:
    """Return a version that changes whenever the build-script template changes."""
    return f"{BACKEND_REVISION}-{_template_hash(_SAMPLE)}"


@functools.cache
def fmu_script_version() -> str:
    """Return a version that changes whenever the FMU export's build-script template changes."""
    return _template_hash(replace(_SAMPLE, fmu=FmuExportConfig()))


def _template_hash(sample: BuildConfig) -> str:
    """Return a short hash of the build script written for ``sample``."""
    # Plain, a variant, and a variant of a composition: they differ by more than the added models.
    scripts = "".join(
        build_script(sample, "model", build_values, slots, options)
        for build_values, slots, options in [(None, None, None), ({"n": "1"}, None, None), ({"n": "1"}, _SAMPLE_SLOTS, '"-d"')]
    )
    return hashlib.sha256(scripts.encode()).hexdigest()[:16]


def library_hashes(config: BuildConfig, loaded: Iterable[LoadedLibrary]) -> tuple[str, ...]:
    """Return the input hash of each loaded library.

    A library installed in OMC's own library directory or the package manager's is
    identified by name and path, which carries its version, so that a lookup stays cheap.
    Any other is hashed by content: the model's, an ``extra_sources`` entry's or a
    ``directory`` library's files, or else the library's own package directory or files.
    """
    roots = _tracked_roots(config)
    installed = [directory.resolve() for directory in omc_info().library_directories]
    hashes = []
    for library in loaded:
        path = library.path.absolute()
        files = [root for root in roots if root == path or root in path.parents or path in root.parents]
        # A root that only lies below ``path`` (a single source file) need not be this library.
        tracked = any(root == path or root in path.parents for root in files)
        if not tracked and not any(_is_within(path.resolve(), directory) for directory in installed):
            files += [file for file in _library_files(path, library.name) if file not in files]
        if files:
            hashes.append("content:" + ",".join(hash_path(file) for file in files))
        else:
            hashes.append(f"installed:{library.name}:{path}")
    return tuple(hashes)


def new_record(config: BuildConfig, experiment: Experiment, loaded: Iterable[LoadedLibrary]) -> BuildRecord:
    """Return the record of a build of ``config`` that loaded ``loaded``."""
    loaded = tuple(loaded)
    return BuildRecord(experiment, loaded, library_hashes(config, loaded), tuple(_tracked_roots(config)))


def save_record(directory: Path, record: BuildRecord) -> None:
    (directory / RECORD_NAME).write_text(json.dumps(asdict(record), default=str))


def load_record(directory: Path) -> BuildRecord | None:
    """Read a build's record; ``None`` if missing or unreadable."""
    try:
        data = json.loads((directory / RECORD_NAME).read_text())
        return BuildRecord(
            experiment=Experiment(**data["experiment"]),
            loaded_libraries=tuple(LoadedLibrary(item["name"], Path(item["path"])) for item in data["loaded_libraries"]),
            hashes=tuple(data["hashes"]),
            roots=tuple(Path(root) for root in data.get("roots", ())),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def lookup(key: str, config: BuildConfig) -> tuple[Path, BuildRecord] | None:
    """Return the valid cached build for ``key``, or ``None``.

    A stale entry (a package changed since it was built) is removed. The same key
    means the same sources, so a build made from another checkout is validated
    against the packages in this one.
    """
    directory = workdir.builds_dir() / key
    if not directory.is_dir():
        return None
    record = load_record(directory)
    if record is not None:
        loaded = _relocate(record.loaded_libraries, record.roots, _tracked_roots(config))
        if library_hashes(config, loaded) == record.hashes:
            return directory, record
    logger.debug("Discarding stale cached build %s", directory)
    _remove(directory)
    return None


def publish(directory: Path, key: str) -> tuple[Path, bool]:
    """Move the finished build ``directory`` into the cache in one step.

    Returns:
        The cached directory and whether this call published it. ``False`` means
        another process published ``key`` first; ``directory`` is deleted and the
        cached copy is the one to use.
    """
    target = workdir.builds_dir() / key
    try:
        os.rename(directory, target)
    except OSError:
        if not target.is_dir():
            raise
        shutil.rmtree(directory, ignore_errors=True)
        return target, False
    return target, True


def _remove(directory: Path) -> None:
    """Delete a cache entry; moved away first so a concurrent reader never sees half of it."""
    trash = workdir.tmp_dir() / f"stale-{os.getpid()}-{directory.name}"
    try:
        os.rename(directory, trash)
    except OSError:
        return  # another process removed or replaced it
    shutil.rmtree(trash, ignore_errors=True)


def _library_files(path: Path, name: str) -> list[Path]:
    """What holds the library ``name`` that OMC loaded from the directory ``path``: a package's
    own directory, or the files named after it in a directory of libraries."""
    if (path / "package.mo").is_file():
        return [path]
    files = [file for file in path.glob("*.mo") if file.stem == name or file.stem.startswith(f"{name} ")]
    return sorted(files) or [path]


def _is_within(path: Path, directory: Path) -> bool:
    return path == directory or directory in path.parents


def _tracked_roots(config: BuildConfig) -> list[Path]:
    roots = [package_root(Path(source)) for source in [*config.extra_sources, config.model_path]]
    roots += [library.directory.absolute() for library in config.libraries if library.directory is not None]
    return roots


def _relocate(
    loaded: Iterable[LoadedLibrary], built_roots: Sequence[Path], roots: Sequence[Path]
) -> list[LoadedLibrary]:
    """Move each loaded library under (or above) a root the build was made from onto
    the same place relative to the matching root of the current config.

    Roots match by position; equal keys give equal source and library lists. A record
    without roots (or with another number of them) is left unchanged.
    """
    if len(built_roots) != len(roots):
        return list(loaded)
    relocated = []
    for library in loaded:
        path = library.path.absolute()
        for built_root, root in zip(built_roots, roots):
            if path == built_root or built_root in path.parents:
                path = root / path.relative_to(built_root)
                break
            if path in built_root.parents:
                path = root.parents[built_root.parents.index(path)]
                break
        relocated.append(LoadedLibrary(library.name, path))
    return relocated


def _directory_hash(library: Library) -> str | None:
    return None if library.directory is None else hash_path(library.directory)


def _relative(path: Path, root: Path) -> str:
    path = path.absolute()
    return "" if path == root else path.relative_to(root).as_posix()


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tool_output(command: list[str], cwd: str | None = None) -> str:
    try:
        completed = subprocess.run(command, cwd=cwd, capture_output=True, text=True, errors="replace", check=False)
    except OSError:
        return "unknown"
    return (completed.stdout + completed.stderr).strip()
