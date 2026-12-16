"""The error headers of a composed build name its class choices: integration tests against OMC."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from mtools.errors import (CompileError, ConfigError, SimulationError,
                           TranslationError)
from mtools.internal.omc import build as build_module
from mtools.internal.omc import config as config_module
from mtools.internal.omc import run, run_cpp, variants
from mtools.internal.omc.build import Build, build
from mtools.internal.omc.config import BuildConfig, RunSettings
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


def test_a_compile_failure_of_a_composed_build_names_the_choices(tmp_path: Path) -> None:
    # No chosen class can fail the C compiler, so the header function is tested directly.
    config = _config({"h.c": "Composition.Two"})
    error = build_module._build_error(config, Stage.COMPILE, "boom", "boom", tmp_path)
    assert isinstance(error, CompileError)
    assert _header(error).startswith("Modelica build failed for 'Composition.Top' with class choices h.c=Composition.Two (")
    assert error.model_name == TOP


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
