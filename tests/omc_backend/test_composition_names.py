"""The error headers of a composed build name its class choices: integration tests against OMC."""

from __future__ import annotations

import dataclasses
import logging
import re
import shutil
from pathlib import Path

import pytest

from mtools.errors import (CompileError, ConfigError, SimulationError,
                           TranslationError)
from mtools.internal.omc import build as build_module
from mtools.internal.omc import config as config_module
from mtools.internal.omc import run, run_cpp, variants
from mtools.internal.omc.build import Build, build
from mtools.internal.omc.config import (BuildConfig, FmuExportConfig,
                                        RunSettings)
from mtools.internal.omc.init_xml import Variable
from mtools.internal.omc.process import ProcessResult
from mtools.internal.omc.script import Stage

MODEL = Path(__file__).parent / "models" / "Composition.mo"
TOP = "Composition.Top"


@pytest.fixture(scope="module")
def shared_work_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("composition-names-work")


@pytest.fixture(autouse=True)
def work_dir(shared_work_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """One work directory for the module: each composition is built once."""
    monkeypatch.setenv("MTOOLS_WORK_DIR", str(shared_work_dir))
    monkeypatch.delenv("MTOOLS_NO_CACHE", raising=False)
    monkeypatch.delenv("MTOOLS_KEEP_RUNS", raising=False)
    return shared_work_dir


def _config(choices: dict[str, str], model_name: str = TOP) -> BuildConfig:
    return BuildConfig(model_path=MODEL, model_name=model_name, class_choices=choices)


def _header(error: BaseException) -> str:
    """The first line of the message: the header, before the diagnostics."""
    return str(error.args[0]).splitlines()[0]


def _composed(choices: dict[str, str], model_name: str = TOP) -> Build:
    return build(_config(choices, model_name))


def test_describe_model_lists_all_choices_in_path_order() -> None:
    described = config_module.describe_model("Composition.Top", {"h.c": "Composition.Two", "h.M": "Composition.One"})
    assert described == "'Composition.Top' with class choices h.M=Composition.One, h.c=Composition.Two"
    assert config_module.describe_model("Composition.Top", {}) == "'Composition.Top'"


def test_a_translation_failure_of_a_composed_build_names_the_choices() -> None:
    with pytest.raises(TranslationError) as raised:
        _composed({"h.c": "Composition.Singular"})
    assert _header(raised.value).startswith(
        "Modelica translation failed for 'Composition.Top' with class choices h.c=Composition.Singular ("
    )
    assert raised.value.model_name == TOP


def test_a_failed_run_of_a_composed_build_names_the_choices() -> None:
    composed = _composed({"h.c": "Composition.Failing"})
    with pytest.raises(SimulationError) as raised:
        composed.simulate(RunSettings())
    assert _header(raised.value).startswith(
        "Simulation of 'Composition.Top' with class choices h.c=Composition.Failing failed:"
    )
    assert raised.value.model_name == TOP


def test_an_unknown_parameter_of_a_composed_build_names_the_choices() -> None:
    composed = _composed({"h.c": "Composition.Two"})
    with pytest.raises(ConfigError) as raised:
        composed.simulate(RunSettings(parameters={"nope": 1}))
    assert _header(raised.value) == "Invalid run settings for 'Composition.Top' with class choices h.c=Composition.Two:"
    assert "settings.parameters.nope: 'Composition.Top' has no parameter 'nope'" in raised.value.diagnostics
    assert raised.value.model_name == TOP


def test_a_protected_parameter_of_a_composed_build_names_the_choices() -> None:
    # No composed model has a protected parameter, so split_parameters is called directly.
    variables = {"hidden": Variable("hidden", "Real", "parameter", "parameter", False, True)}
    with pytest.raises(ConfigError) as raised:
        variants.split_parameters({"hidden": 1}, variables, TOP, described="'Composition.Top' with class choices a=B")
    assert _header(raised.value) == "Invalid run settings for 'Composition.Top' with class choices a=B:"
    assert "settings.parameters.hidden: 'Composition.Top' parameter 'hidden' is protected" in raised.value.diagnostics


def test_a_bad_build_time_value_of_a_composed_build_names_the_choices() -> None:
    composed = _composed({"h.c": "Composition.Three"})
    with pytest.raises(ConfigError) as raised:
        composed.simulate(RunSettings(parameters={"h.c.n": "x"}))
    assert _header(raised.value) == "Invalid run settings for 'Composition.Top' with class choices h.c=Composition.Three:"


def test_the_headers_of_a_build_without_choices_are_unchanged(tmp_path: Path) -> None:
    broken = tmp_path / "Bad.mo"
    broken.write_text("model Bad\n  Integer t = 1.5;\nend Bad;\n")
    with pytest.raises(TranslationError) as translation:
        build(BuildConfig(model_path=broken, model_name="Bad"))
    assert _header(translation.value).startswith("Modelica translation failed for 'Bad' (")

    failing = tmp_path / "Fails.mo"
    failing.write_text("model Fails\n  Real x(start = 0, fixed = true);\nequation\n  der(x) = 1;\n  assert(x < 0.5, \"x\");\nend Fails;\n")
    plain = build(BuildConfig(model_path=failing, model_name="Fails"))
    with pytest.raises(SimulationError) as run:
        plain.simulate(RunSettings())
    assert _header(run.value) == "Simulation of 'Fails' failed:"
    with pytest.raises(ConfigError) as settings:
        plain.simulate(RunSettings(parameters={"nope": 1}))
    assert _header(settings.value) == "Invalid run settings for 'Fails':"


def test_the_choices_of_an_inspection_that_cannot_load_are_named() -> None:
    with pytest.raises(TranslationError) as raised:
        _composed({"h.c": "Composition.Two"}, model_name="Composition.Missing")
    assert _header(raised.value).startswith(
        "Modelica translation failed for 'Composition.Missing' with class choices h.c=Composition.Two ("
    )
    assert raised.value.model_name == "Composition.Missing"


def test_the_choice_problem_header_is_unchanged() -> None:
    with pytest.raises(ConfigError) as raised:
        _composed({"h.nope": "Composition.Two"})
    assert _header(raised.value) == "Invalid config for 'Composition.Top':"


CPP_HEADER = "Invalid run settings for 'Composition.Top' with class choices h.c=Composition.Two:"


def _cpp(solver: str = "euler") -> Build:
    """A composed build as a Cpp build, made by hand: no Cpp build runs."""
    composed = _composed({"h.c": "Composition.Two"})
    config = dataclasses.replace(composed.config, target="Cpp")
    return dataclasses.replace(composed, config=config, experiment=dataclasses.replace(composed.experiment, solver=solver))


def test_a_cpp_solver_of_a_composed_build_names_the_choices_before_building() -> None:
    config = dataclasses.replace(_config({"h.c": "Composition.Two"}), target="Cpp")
    with pytest.raises(ConfigError) as raised:
        run_cpp.validate_settings(config, RunSettings(solver="rk4"))
    assert _header(raised.value) == CPP_HEADER
    assert raised.value.model_name == TOP


@pytest.mark.parametrize("settings", [RunSettings(), RunSettings(solver="rk4")], ids=["annotation", "settings"])
def test_a_cpp_solver_of_a_composed_build_names_the_choices_after_building(settings: RunSettings) -> None:
    with pytest.raises(ConfigError) as raised:
        run_cpp.validate_build(_cpp(), settings)
    assert _header(raised.value) == CPP_HEADER
    assert raised.value.model_name == TOP


def test_a_timed_out_run_of_a_composed_build_names_the_choices(tmp_path: Path) -> None:
    error = run._simulation_error(
        _composed({"h.c": "Composition.Two"}), RunSettings(timeout=2), ProcessResult(-9, "", True), None, tmp_path
    )
    assert _header(error) == "Simulation of 'Composition.Top' with class choices h.c=Composition.Two timed out after 2 s:"
    assert error.model_name == TOP


def test_a_crashed_run_of_a_composed_cpp_build_names_the_choices(tmp_path: Path) -> None:
    error = run._simulation_error(_cpp("dassl"), RunSettings(), ProcessResult(-11, "", False), None, tmp_path)
    assert _header(error) == "Simulation of 'Composition.Top' with class choices h.c=Composition.Two crashed with SIGSEGV:"
    assert error.model_name == TOP


# The log lines of a composed build.

HEX = "[0-9a-f]{12}"


def _messages(caplog: pytest.LogCaptureFixture, level: int = logging.DEBUG) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == level]


def _one(messages: list[str], prefix: str) -> str:
    found = [m for m in messages if m.startswith(prefix)]
    assert len(found) == 1, (prefix, messages)
    return found[0]


def test_a_cache_miss_logs_one_built_line_naming_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="mtools"):
        _composed({"h.M": "Composition.Three"})
    messages = [r.getMessage() for r in caplog.records]
    built = _one(messages, "Built ")
    assert re.fullmatch(rf"Built 'Composition\.Top' with class choices h\.M=Composition\.Three \(cache key {HEX}\)", built)
    assert not [m for m in messages if m.startswith("Inspecting ")]


def test_a_cache_hit_logs_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    _composed({"h.c": "Composition.Two"})
    with caplog.at_level(logging.INFO, logger="mtools"):
        _composed({"h.c": "Composition.Two"})
    reused = _one(_messages(caplog, logging.INFO), "Reused cached build of ")
    assert re.fullmatch(
        rf"Reused cached build of 'Composition\.Top' with class choices h\.c=Composition\.Two \(cache key {HEX}\)", reused
    )


def test_a_build_without_the_cache_logs_the_choices(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MTOOLS_NO_CACHE", "1")
    with caplog.at_level(logging.INFO, logger="mtools"):
        with _composed({"h.c": "Composition.Two"}):
            pass
    built = _one(_messages(caplog, logging.INFO), "Built ")
    assert re.fullmatch(r"Built 'Composition\.Top' with class choices h\.c=Composition\.Two without cache in .+", built)


def test_a_variant_of_a_composition_names_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    composed = _composed({"h.c": "Composition.Three"})
    with caplog.at_level(logging.INFO, logger="mtools"):
        composed.simulate(RunSettings(parameters={"h.c.n": 3}))
    messages = _messages(caplog, logging.INFO)
    assert (
        "Building a variant of 'Composition.Top' with class choices h.c=Composition.Three "
        "because 'h.c.n' is fixed at build time"
    ) in messages
    assert re.fullmatch(
        rf"Built 'Composition\.Top' with class choices h\.c=Composition\.Three \(cache key {HEX}\)", _one(messages, "Built ")
    )


def test_the_debug_lines_of_a_composed_build_name_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    described = "'Composition.Top' with class choices h.M=Composition.Two"
    with caplog.at_level(logging.DEBUG, logger="mtools"):
        _composed({"h.M": "Composition.Two"})
    messages = _messages(caplog)
    _one(messages, f"Building {described} in ")
    _one(messages, f"Inspecting class choices of {described} and the classes ")
    assert any(m.startswith(f"omc exited with 0 while inspecting {described}.\nstdout:") for m in messages)
    assert any(m.startswith("omc exited with 0.\nstdout:") for m in messages)  # the build itself


def test_the_warnings_of_a_composed_build_name_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger="mtools"):
        _composed({"h.c": "Composition.Warns"})
    warning = _one(_messages(caplog, logging.WARNING), "Modelica translation of ")
    assert warning.startswith(
        "Modelica translation of 'Composition.Top' with class choices h.c=Composition.Warns reported warnings:\n"
    )


def test_the_notifications_of_a_composed_build_name_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger="mtools"):
        _composed({"h.c": "Composition.Noted"})
    note = _one(_messages(caplog), "OMC notifications for ")
    assert note.startswith("OMC notifications for 'Composition.Top' with class choices h.c=Composition.Noted:\n")


def test_the_simulation_warnings_of_a_composed_build_name_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    composed = _composed({"h.c": "Composition.Capped"})
    with caplog.at_level(logging.INFO, logger="mtools"):
        composed.simulate(RunSettings())
    warning = _one(_messages(caplog, logging.WARNING), "Simulation of ")
    assert warning.startswith(
        "Simulation of 'Composition.Top' with class choices h.c=Composition.Capped reported warnings:\n"
    )


def test_the_cpp_grid_warning_of_a_composed_build_names_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="mtools"):
        run_cpp.warn_if_grid_is_ignored(_cpp("dassl"), RunSettings(interval=0.1))
    assert _messages(caplog, logging.WARNING) == [
        "Simulation of 'Composition.Top' with class choices h.c=Composition.Two: "
        "the Cpp solver dassl ignores the output interval and writes every internal step"
    ]


def test_the_cpp_fmu_warning_of_a_composed_build_names_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    config = dataclasses.replace(_config({"h.c": "Composition.Two"}), target="Cpp", fmu=FmuExportConfig())
    with caplog.at_level(logging.WARNING, logger="mtools"):
        with pytest.raises(TranslationError):  # the model is missing: only the warning matters
            build_module.build(dataclasses.replace(config, model_name="Composition.Missing"))
    warning = _one(_messages(caplog, logging.WARNING), "")
    assert warning.startswith("Exporting 'Composition.Missing' with class choices h.c=Composition.Two from the Cpp target:")


def test_the_lines_of_a_build_without_choices_are_unchanged(caplog: pytest.LogCaptureFixture, tmp_path: Path) -> None:
    model = tmp_path / "Composition.mo"  # a copy of its own: this build is a cache miss
    model.write_text(MODEL.read_text() + "\n// plain\n")
    config = BuildConfig(model_path=model, model_name=TOP)
    with caplog.at_level(logging.DEBUG, logger="mtools"):
        build(config)
        build(config)
    messages = _messages(caplog, logging.INFO) + _messages(caplog)
    assert any(re.fullmatch(rf"Built 'Composition\.Top' \(cache key {HEX}\)", m) for m in messages)
    assert any(re.fullmatch(rf"Reused cached build of 'Composition\.Top' \(cache key {HEX}\)", m) for m in messages)
    assert any(m.startswith("Building 'Composition.Top' in ") for m in messages)
    assert any(m.startswith("omc exited with 0.\nstdout:") for m in messages)
    assert not [m for m in messages if "class choices" in m]


def test_a_compile_failure_of_a_composed_build_names_the_choices() -> None:
    with pytest.raises(CompileError) as raised:
        _composed({"h.c": "Composition.Unlinked"})
    assert _header(raised.value).startswith(
        "Modelica build failed for 'Composition.Top' with class choices h.c=Composition.Unlinked ("
    )
    assert raised.value.model_name == TOP


def test_a_model_without_an_instance_tree_names_the_choices(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # No model is known to do this, so stand in an omc whose inspection prints nothing for it.
    omc = tmp_path / "omc"
    edit = 's/print(getModelInstance(Composition.Top));/print("");/'
    omc.write_text(f'#!/bin/sh\n[ "$1" = inspect.mos ] && sed -i \'{edit}\' inspect.mos\nexec {shutil.which("omc")} "$@"\n')
    omc.chmod(0o755)
    monkeypatch.setenv("MTOOLS_WORK_DIR", str(tmp_path))
    monkeypatch.setattr(build_module, "OMC", str(omc))
    with pytest.raises(TranslationError) as raised:
        _composed({"h.c": "Composition.Two"})
    assert _header(raised.value).startswith(
        "Modelica translation failed for 'Composition.Top' with class choices h.c=Composition.Two ("
    )
    assert raised.value.model_name == TOP


def test_an_unreadable_fmu_of_a_composed_cpp_export_names_the_choices(tmp_path: Path) -> None:
    config = dataclasses.replace(_config({"h.c": "Composition.Two"}), target="Cpp", fmu=FmuExportConfig())
    with pytest.raises(CompileError) as raised:
        build_module._extract_init_xml(config, tmp_path)  # no FMU in the directory
    assert _header(raised.value).startswith("Modelica build failed for 'Composition.Top' with class choices h.c=Composition.Two (")
    assert raised.value.model_name == TOP


def test_the_compiler_warnings_of_a_composed_build_name_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    # No chosen class makes the C compiler warn, so the diagnostics are logged directly.
    with caplog.at_level(logging.DEBUG, logger="mtools"):
        build_module._log_build_diagnostics(_config({"h.c": "Composition.Two"}).described, "a.c:1:1: warning: unused\n")
    assert _one(_messages(caplog), "C compiler warnings for ") == (
        "C compiler warnings for 'Composition.Top' with class choices h.c=Composition.Two:\na.c:1:1: warning: unused"
    )
