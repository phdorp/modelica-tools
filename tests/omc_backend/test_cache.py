"""Integration tests of the build cache, the work directory and cleanup, against real OMC."""

from __future__ import annotations

import logging
import multiprocessing
import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from mtools.errors import SimulationError
from mtools.internal.omc import cache
from mtools.internal.omc.build import build
from mtools.internal.omc.config import (BuildConfig, Library, RunSettings,
                                        Target)

MODEL = "model {name} parameter Real k = {k}; Real x(start=0, fixed=true); equation der(x) = k; end {name};\n"
FAILING = (
    "model Failing Real x(start=0, fixed=true); equation der(x) = 1; "
    'assert(time < 0.5, "boom", AssertionLevel.error); end Failing;\n'
)


@pytest.fixture(autouse=True)
def work_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "work"
    monkeypatch.setenv("MTOOLS_WORK_DIR", str(directory))
    monkeypatch.delenv("MTOOLS_NO_CACHE", raising=False)
    monkeypatch.delenv("MTOOLS_KEEP_RUNS", raising=False)
    return directory


def _single(tmp_path: Path, k: int = 1, target: Target = "C") -> BuildConfig:
    source = tmp_path / "A.mo"
    source.write_text(MODEL.format(name="A", k=k))
    return BuildConfig(model_path=source, model_name="A", target=target)


def _package(root: Path, name: str, k: int = 1) -> Path:
    """Write package ``name`` with model ``M``; return the model file."""
    (root / name / "Resources").mkdir(parents=True, exist_ok=True)
    (root / name / "package.mo").write_text(f"within; package {name} end {name};\n")
    model = root / name / "M.mo"
    model.write_text(f"within {name};\n" + MODEL.format(name="M", k=k))
    return model


def _messages(caplog: pytest.LogCaptureFixture, word: str) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith(word)]


@pytest.mark.parametrize("in_package", [False, True], ids=["single-file", "package"])
def test_an_identical_model_at_another_path_reuses_the_build(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, in_package: bool
):
    """Two checkouts of one project (worktrees, a clone and CI) share one build."""
    caplog.set_level(logging.INFO)
    if in_package:
        first, second = (_package(tmp_path / checkout, "Pkg") for checkout in ("a", "b"))
        configs = [BuildConfig(model_path=model, model_name="Pkg.M") for model in (first, second)]
    else:
        for checkout in ("a", "b"):
            (tmp_path / checkout).mkdir()
        configs = [_single(tmp_path / checkout) for checkout in ("a", "b")]

    for config in [*configs, configs[0]]:
        build(config).simulate(RunSettings())

    assert len(_messages(caplog, "Built")) == 1
    assert len(_messages(caplog, "Reused")) == 2


def test_unchanged_build_is_reused_without_compiling(tmp_path: Path, caplog: pytest.LogCaptureFixture, target: Target):
    caplog.set_level(logging.INFO)
    config = _single(tmp_path, target=target)

    first = build(config)
    second = build(config)

    assert len(_messages(caplog, "Built")) == 1
    assert len(_messages(caplog, "Reused")) == 1
    assert second.directory == first.directory
    assert second.experiment == first.experiment
    assert second.loaded_libraries == first.loaded_libraries
    assert second.simulate(RunSettings()).iloc[-1]["x"] == pytest.approx(1.0)


def test_editing_the_model_file_rebuilds(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO)
    build(_single(tmp_path, k=1))

    changed = build(_single(tmp_path, k=2))

    assert len(_messages(caplog, "Built")) == 2
    assert changed.simulate(RunSettings()).iloc[-1]["x"] == pytest.approx(2.0)


def test_editing_a_file_in_the_model_package_rebuilds(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO)
    model = _package(tmp_path, "Pkg")
    config = BuildConfig(model_path=model.parent / "package.mo", model_name="Pkg.M")
    build(config)
    build(config)
    assert len(_messages(caplog, "Reused")) == 1

    (model.parent / "Resources" / "data.txt").write_text("changed")
    build(config)

    assert len(_messages(caplog, "Built")) == 2


def test_editing_an_extra_sources_package_rebuilds(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO)
    extra = _package(tmp_path, "Extra")
    main = _single(tmp_path)
    config = BuildConfig(model_path=main.model_path, model_name="A", extra_sources=(extra.parent / "package.mo",))
    build(config)
    build(config)
    assert len(_messages(caplog, "Reused")) == 1

    (extra.parent / "Resources" / "data.txt").write_text("changed")
    build(config)

    assert len(_messages(caplog, "Built")) == 2


def test_editing_a_directory_library_rebuilds(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO)
    libs = tmp_path / "libs"
    library = _package(libs, "Lib")
    main = tmp_path / "B.mo"
    main.write_text("model B Lib.M m; end B;\n")
    config = BuildConfig(model_path=main, model_name="B", libraries=(Library("Lib", directory=libs),))
    build(config)
    build(config)
    assert len(_messages(caplog, "Reused")) == 1

    library.write_text("within Lib;\n" + MODEL.format(name="M", k=5))
    build(config)

    assert len(_messages(caplog, "Built")) == 2


def _library(directory: Path, form: str, k: int) -> Path:
    """Write library ``Lib`` with model ``M`` as a library path holds it; return the model's file."""
    if form == "package":
        return _package(directory, "Lib", k)
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / ("Lib 1.0.mo" if form == "versioned-file" else "Lib.mo")
    version = ' annotation(version="1.0");' if form == "versioned-file" else ""
    file.write_text("package Lib\n" + MODEL.format(name="M", k=k) + version + "end Lib;\n")
    return file


def _uses_the_library(directory: Path) -> BuildConfig:
    """A model using ``Lib``, which the config names without a ``directory``."""
    main = directory / "B.mo"
    main.write_text("model B Lib.M m; end B;\n")
    return BuildConfig(model_path=main, model_name="B", libraries=(Library("Lib"),))


@pytest.mark.parametrize("form", ["file", "versioned-file", "package"])
def test_editing_a_library_found_on_the_library_path_rebuilds(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, form: str
):
    caplog.set_level(logging.INFO)
    libs = tmp_path / "libs"
    _library(libs, form, k=1)
    monkeypatch.setenv("OPENMODELICALIBRARY", str(libs))
    config = _uses_the_library(tmp_path)
    build(config)
    (libs / "Other.mo").write_text("package Other end Other;\n")  # a neighbour, not loaded
    build(config)
    assert len(_messages(caplog, "Reused")) == 1

    _library(libs, form, k=5)
    changed = build(config)

    assert len(_messages(caplog, "Built")) == 2
    assert changed.simulate(RunSettings()).iloc[-1]["m.x"] == pytest.approx(5.0)


def test_editing_a_library_file_next_to_the_model_file_rebuilds(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    caplog.set_level(logging.INFO)
    _library(tmp_path, "file", k=1)
    monkeypatch.setenv("OPENMODELICALIBRARY", str(tmp_path))
    config = _uses_the_library(tmp_path)
    build(config)

    _library(tmp_path, "file", k=5)
    build(config)

    assert len(_messages(caplog, "Built")) == 2


@pytest.fixture
def fresh_omc_info() -> Iterator[None]:
    """Ask OMC about itself again, for a test that changes what it answers."""
    cache.omc_info.cache_clear()
    yield
    cache.omc_info.cache_clear()


def test_an_installed_library_is_identified_without_hashing_its_files(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, fresh_omc_info: None
):
    caplog.set_level(logging.INFO)
    installed = tmp_path / ".openmodelica" / "libraries"  # where OMC's package manager installs
    _library(installed, "package", k=1)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OPENMODELICALIBRARY", str(installed))
    config = _uses_the_library(tmp_path)
    build(config)

    _library(installed, "package", k=5)
    build(config)

    assert len(_messages(caplog, "Built")) == 1
    assert len(_messages(caplog, "Reused")) == 1


def _write_auto_library(directory: Path, y: int) -> None:
    """Write ``LibX``, which OMC loads by itself for a model that names it, without ``uses``."""
    (directory / "LibX").mkdir(parents=True, exist_ok=True)
    (directory / "LibX" / "package.mo").write_text(f"package LibX\n  model A Real y = {y}; end A;\nend LibX;\n")


@pytest.mark.parametrize("chosen", [False, True], ids=["referenced", "chosen"])
def test_editing_a_library_that_translating_loads_rebuilds(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, target: Target, chosen: bool
):
    caplog.set_level(logging.INFO)
    libs = tmp_path / "libs"
    _write_auto_library(libs, y=1)
    monkeypatch.setenv("OPENMODELICALIBRARY", str(libs))
    main = tmp_path / "H.mo"
    if chosen:
        main.write_text("package H model D Real y = 0; end D; model Top replaceable D d; end Top; end H;\n")
        config = BuildConfig(model_path=main, model_name="H.Top", target=target, class_choices={"d": "LibX.A"})
    else:
        main.write_text("model H LibX.A d; end H;\n")
        config = BuildConfig(model_path=main, model_name="H", target=target)
    build(config)
    build(config)
    assert len(_messages(caplog, "Reused")) == 1

    _write_auto_library(libs, y=2)
    changed = build(config)

    assert len(_messages(caplog, "Built")) == 2
    assert changed.simulate(RunSettings()).iloc[-1]["d.y"] == pytest.approx(2.0)


@pytest.mark.parametrize("class_name", ["Foo", "Bar"], ids=["first-class", "second-class"])
def test_a_source_file_named_unlike_its_class_is_the_only_file_hashed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, class_name: str
):
    caplog.set_level(logging.INFO)
    source = tmp_path / "models.mo"
    source.write_text(MODEL.format(name="Foo", k=1) + MODEL.format(name="Bar", k=1))
    config = BuildConfig(model_path=source, model_name=class_name)
    build(config)
    (tmp_path / "result.csv").write_text("unrelated output")
    build(config)
    assert len(_messages(caplog, "Reused")) == 1

    source.write_text(MODEL.format(name="Foo", k=2) + MODEL.format(name="Bar", k=2))
    changed = build(config)

    assert len(_messages(caplog, "Built")) == 2
    assert changed.simulate(RunSettings()).iloc[-1]["x"] == pytest.approx(2.0)


def _build_in_process(model: str, work: str, results: "multiprocessing.Queue[tuple[str, str]]") -> None:
    os.environ["MTOOLS_WORK_DIR"] = work
    results.put((str(build(BuildConfig(model_path=Path(model), model_name="A")).directory), "ok"))


def test_two_processes_building_the_same_key_both_succeed_and_share_one_build(tmp_path: Path, work_dir: Path):
    config = _single(tmp_path)
    context = multiprocessing.get_context("spawn")
    results: multiprocessing.Queue[tuple[str, str]] = context.Queue()
    processes = [
        context.Process(target=_build_in_process, args=(str(config.model_path), str(work_dir), results))
        for _ in range(2)
    ]

    for process in processes:
        process.start()
    outcomes = [results.get(timeout=300) for _ in processes]
    for process in processes:
        process.join()

    assert [process.exitcode for process in processes] == [0, 0]
    assert len({directory for directory, _ in outcomes}) == 1
    assert len(list((work_dir / "builds").iterdir())) == 1
    assert list((work_dir / "tmp").iterdir()) == []


def test_c_and_cpp_builds_of_one_model_are_cached_separately(tmp_path: Path, work_dir: Path):
    c_build = build(_single(tmp_path, target="C"))
    cpp_build = build(_single(tmp_path, target="Cpp"))

    assert c_build.directory != cpp_build.directory
    assert len(list((work_dir / "builds").iterdir())) == 2
    assert build(_single(tmp_path, target="Cpp")).directory == cpp_build.directory
    assert cpp_build.simulate(RunSettings()).iloc[-1]["x"] == pytest.approx(1.0)


def test_run_directories_are_deleted_after_success_and_failure(tmp_path: Path, work_dir: Path, target: Target):
    failing = tmp_path / "Failing.mo"
    failing.write_text(FAILING)
    good = build(_single(tmp_path, target=target))
    bad = build(BuildConfig(model_path=failing, model_name="Failing", target=target))

    good.simulate(RunSettings())
    with pytest.raises(SimulationError) as error:
        bad.simulate(RunSettings())

    assert list((work_dir / "runs").iterdir()) == []
    assert "Run directory:" not in str(error.value)


def test_keep_runs_keeps_run_directories_logs_them_and_names_them_in_failures(
    tmp_path: Path, work_dir: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, target: Target
):
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("MTOOLS_KEEP_RUNS", "1")
    failing = tmp_path / "Failing.mo"
    failing.write_text(FAILING)
    bad = build(BuildConfig(model_path=failing, model_name="Failing", target=target))
    _single(tmp_path)

    with pytest.raises(SimulationError) as error:
        bad.simulate(RunSettings())

    kept = list((work_dir / "runs").iterdir())
    assert len(kept) == 1
    assert str(error.value).rstrip().endswith(f"Run directory: {kept[0]}")
    assert any(str(kept[0]) in message for message in _messages(caplog, "Keeping"))


def test_no_cache_builds_into_runs_and_close_deletes_the_build(tmp_path: Path, work_dir: Path, monkeypatch):
    monkeypatch.setenv("MTOOLS_NO_CACHE", "1")
    config = _single(tmp_path)

    with build(config) as uncached:
        assert uncached.directory.parent == work_dir / "runs"
        assert uncached.simulate(RunSettings()).iloc[-1]["x"] == pytest.approx(1.0)
    assert not uncached.directory.exists()

    assert not (work_dir / "builds").exists()
    assert list((work_dir / "runs").iterdir()) == []


def test_closing_a_cached_build_keeps_it(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO)
    config = _single(tmp_path)

    with build(config) as first:
        pass
    build(config)

    assert first.directory.exists()
    assert len(_messages(caplog, "Reused")) == 1


def test_failed_builds_leave_nothing_behind(tmp_path: Path, work_dir: Path):
    from mtools.errors import TranslationError

    source = tmp_path / "Bad.mo"
    source.write_text("model Bad Real x; equation x = y; end Bad;\n")

    with pytest.raises(TranslationError):
        build(BuildConfig(model_path=source, model_name="Bad"))

    assert list((work_dir / "builds").iterdir()) == []
    assert list((work_dir / "tmp").iterdir()) == []


def test_the_key_uses_the_compilers_omc_reports(monkeypatch: pytest.MonkeyPatch):
    """OMC takes its C compiler from ``CC``; the key must follow what OMC reports."""
    monkeypatch.setenv("CC", "my-cc")
    cache.omc_info.cache_clear()
    try:
        info = cache.omc_info()
    finally:
        cache.omc_info.cache_clear()

    assert info.version.startswith("OpenModelica")
    assert info.c_compiler == "my-cc"
    assert info.cxx_compiler
