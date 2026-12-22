"""A given FMU runs through ``sim_tools.simulate`` like a native build."""

import sys
import xml.etree.ElementTree as ET
from typing import Any

import hydra_zen
import numpy as np
import pytest
from omegaconf import OmegaConf
from omegaconf.errors import ConfigKeyError

from mtools import sim_tools
from mtools.errors import ConfigError
from mtools.hydra_registry import HydraZenRegistry
from mtools.internal import run_config
from mtools.internal.fmu import child
from mtools.internal.fmu.request import RunRequest
from mtools.internal.omc.workdir import KEEP_RUNS_VARIABLE, WORK_DIR_VARIABLE
from mtools.session_config import FmuFile, RunSettings, SimulationRun
from tests.fmu.helpers import (capture_request, count_description_reads,
                               edited_fmu, hide_cmake, reference_fmu,
                               simulate_given, write, zip_without)


def test_dahlquist_runs_with_its_default_experiment():
    results = simulate_given(reference_fmu("Dahlquist"))

    result = results["Dahlquist"]  # model_name from modelName
    assert result["time"].iloc[0] == 0.0 and result["time"].iloc[-1] == pytest.approx(10.0)
    assert len(result) == 101  # stepSize 0.1, no events
    # CVODE's absolute tolerance is nominal (1) x tolerance (1e-6), so near zero the
    # relative error exceeds 1e-4: atol keeps the comparison to what the solver promises.
    np.testing.assert_allclose(result["x"], np.exp(-result["time"]), rtol=1e-4, atol=1e-6)


def test_result_columns_follow_the_model_description():
    result = simulate_given(reference_fmu("BouncingBall"))["BouncingBall"]

    assert list(result.columns) == ["time", "h", "der(h)", "v", "der(v)"]  # g, e, v_min dropped
    assert all(result.dtypes == "float64")


def test_a_run_reads_the_model_description_once(monkeypatch):
    reads = count_description_reads(monkeypatch)

    simulate_given(reference_fmu("Dahlquist"))

    assert len(reads) == 1


def test_the_child_reads_the_model_description_once(unwrapped_fmpy, tmp_path, monkeypatch):
    RunRequest(
        fmu_path=str(reference_fmu("Dahlquist")),
        unzip_dir=str(tmp_path / "fmu"),
        fmi_type="ModelExchange",
        start_time=0.0,
        stop_time=1.0,
        interval=0.1,
        tolerance=1e-6,
        solver="CVode",
        start_values={},
        output=["x"],
        cvode_guard=False,
    ).write(tmp_path)
    reads = count_description_reads(monkeypatch)

    assert child.main([str(tmp_path)]) == 0
    assert len(reads) == 1


def test_unset_tolerance_takes_omc_default(monkeypatch):  # Dahlquist has no tolerance attribute
    captured = capture_request(monkeypatch, reference_fmu("Dahlquist"))

    assert captured.tolerance == 1e-6 and captured.solver == "CVode" and captured.interval == 0.1


_NOTHING_TO_CHOOSE = (
    "build.class_choices: a given FMU is already built, so no class choice can be applied; got {'c': 'Lib.X'}"
)


def test_class_choices_on_a_given_fmu_are_a_config_error():
    build = FmuFile(fmu_path=reference_fmu("Dahlquist"), class_choices={"c": "Lib.X"})

    with pytest.raises(ConfigError, match="^Invalid config for 'Dahlquist':\n") as raised:
        sim_tools.simulate(SimulationRun(build=build, settings=RunSettings(parameters={})))

    assert raised.value.diagnostics == _NOTHING_TO_CHOOSE


@pytest.mark.parametrize("override", ["+build.class_choices={c:Lib.X}", "+build.class_choices.c=Lib.X"])
def test_a_class_choice_override_on_a_given_fmu_run_is_a_config_error(override):
    registry = HydraZenRegistry()
    registry.create_fmu_run(fmu_path=reference_fmu("Dahlquist"), settings=RunSettings(parameters={}), name="given")

    with pytest.raises(ConfigError) as raised:
        sim_tools.simulate(registry.compose("given", overrides=[override]))

    assert raised.value.diagnostics == _NOTHING_TO_CHOOSE


def test_model_name_overrides_the_result_key():
    assert list(simulate_given(reference_fmu("Dahlquist"), model_name="ref")) == ["ref"]


@pytest.mark.parametrize(
    "make, phrase",
    [
        pytest.param(lambda d: d / "missing.fmu", "no such file", id="missing"),
        pytest.param(lambda d: write(d / "x.fmu", b"not a zip"), "not an FMU archive", id="not-a-zip"),
        pytest.param(
            lambda d: zip_without(reference_fmu("Dahlquist"), d, "modelDescription.xml"),
            "modelDescription.xml",
            id="no-model-description",
        ),
        pytest.param(
            lambda d: zip_without(reference_fmu("Dahlquist"), d, "binaries/linux64/"),
            "no linux64 binary",
            id="no-binary",
        ),
        pytest.param(
            lambda d: zip_without(reference_fmu("Dahlquist", "3.0"), d, "binaries/x86_64-linux/"),
            "no x86_64-linux binary",
            id="no-fmi3-binary",
        ),
    ],
)
def test_unusable_fmu_file_is_a_config_error(tmp_path, make, phrase):
    with pytest.raises(ConfigError, match="build.fmu_path") as error:
        simulate_given(make(tmp_path))

    assert phrase in error.value.diagnostics


def test_fmu_path_that_is_no_path_is_a_config_error():
    run = SimulationRun(build=FmuFile(fmu_path=3), settings=RunSettings(parameters={}))  # type: ignore[arg-type]

    with pytest.raises(ConfigError) as error:
        sim_tools.simulate(run)

    assert "build.fmu_path: expected a path, got 3" in error.value.diagnostics


def test_build_validation_rejects_a_given_fmu_run():
    run = SimulationRun(build=FmuFile(fmu_path=reference_fmu("Dahlquist")), settings=RunSettings(parameters={}))

    with pytest.raises(TypeError, match="FmuFile"):
        run_config.validate(run)


def test_missing_fmpy_raises_import_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "fmpy", None)

    with pytest.raises(ImportError, match=r"install modelica-tools\[fmu\]"):
        simulate_given(reference_fmu("Dahlquist"))


def test_given_fmu_runs_without_cmake(monkeypatch):
    hide_cmake(monkeypatch)

    result = simulate_given(reference_fmu("Dahlquist"))["Dahlquist"]

    assert len(result) == 101


def test_fmu_file_composes_and_accepts_overrides():
    run = HydraZenRegistry().create_fmu_run(fmu_path=reference_fmu("Dahlquist"), settings=RunSettings(parameters={}))

    composed = hydra_zen.instantiate(
        OmegaConf.merge(OmegaConf.structured(run), OmegaConf.from_dotlist(["build.fmu_type=cs"])), _convert_="object"
    )
    assert isinstance(composed.build, FmuFile) and composed.build.fmu_type == "cs"
    with pytest.raises(ConfigKeyError):
        OmegaConf.merge(OmegaConf.structured(run), OmegaConf.from_dotlist(["build.target=C"]))


@pytest.mark.parametrize("key", ["target", "nonsense"])
def test_an_unknown_build_key_of_a_given_fmu_is_a_config_error(key):
    registry = HydraZenRegistry()
    registry.create_fmu_run(fmu_path=reference_fmu("Dahlquist"), settings=RunSettings(parameters={}), name="fmu")
    composed = registry.compose("fmu", overrides=[f"+build.{key}=Cpp"])

    with pytest.raises(ConfigError, match="^Invalid config for 'Dahlquist':\n") as raised:
        sim_tools.simulate(composed)

    assert raised.value.diagnostics == f"build.{key}: FmuFile has no such key"


def _fmu_file() -> FmuFile:
    return FmuFile(fmu_path=reference_fmu("Dahlquist"))


def _no_parameters() -> RunSettings:
    return RunSettings(parameters={})  # type: ignore[arg-type]


def _run_config(build: Any) -> Any:
    return hydra_zen.make_config(build=build, settings=_no_parameters(), output_format="mat")


@pytest.mark.parametrize(
    "make",
    [
        lambda: _run_config(_fmu_file()),
        lambda: _run_config(_fmu_file())(),
        lambda: _run_config(hydra_zen.builds(FmuFile, fmu_path=reference_fmu("Dahlquist"))),
        lambda: _run_config(
            hydra_zen.builds(
                FmuFile,
                fmu_path="${.root}/Dahlquist.fmu",
                zen_meta={"root": str(reference_fmu("Dahlquist").parent)},
            )
        )(),
    ],
    ids=["class", "instance", "builds", "zen_meta"],
)
def test_a_given_fmu_run_accepts_hydra_zen_configs(make):
    results = sim_tools.simulate(make())

    assert len(results["Dahlquist"]) == 101


def _dahlquist_run(name: str) -> SimulationRun:
    return SimulationRun(build=_fmu_file(), settings=_no_parameters(), output_format="mat")


def test_a_given_fmu_run_accepts_a_composed_factory_without_a_build_key():
    config = OmegaConf.structured(hydra_zen.builds(_dahlquist_run, name="fmu"))

    results = sim_tools.simulate(config)

    assert len(results["Dahlquist"]) == 101


def test_an_underscored_unknown_build_key_of_a_given_fmu_is_a_config_error():
    registry = HydraZenRegistry()
    registry.create_fmu_run(fmu_path=reference_fmu("Dahlquist"), settings=RunSettings(parameters={}), name="fmu")

    with pytest.raises(ConfigError) as raised:
        sim_tools.simulate(registry.compose("fmu", overrides=["+build._target=Cpp"]))

    assert raised.value.diagnostics == "build._target: FmuFile has no such key"


def test_a_stray_key_of_a_built_fmu_file_is_a_config_error():
    config = OmegaConf.structured(_run_config(hydra_zen.builds(FmuFile, fmu_path=reference_fmu("Dahlquist"))))
    OmegaConf.update(config, "build.target", "Cpp", force_add=True)

    with pytest.raises(ConfigError, match="^Invalid config for 'Dahlquist':\n") as raised:
        sim_tools.simulate(config)

    assert raised.value.diagnostics == "build.target: the _target_ takes no such argument"


def test_run_directory_is_removed_and_kept_with_keep_runs(monkeypatch, tmp_path):
    monkeypatch.setenv(WORK_DIR_VARIABLE, str(tmp_path))

    simulate_given(reference_fmu("Dahlquist"))
    assert list((tmp_path / "runs").iterdir()) == []

    monkeypatch.setenv(KEEP_RUNS_VARIABLE, "1")
    simulate_given(reference_fmu("Dahlquist"))
    [kept] = (tmp_path / "runs").iterdir()
    assert any(kept.rglob("modelDescription.xml"))  # the extracted FMU


def test_invalid_output_format_is_a_config_error():
    run = HydraZenRegistry().create_fmu_run(fmu_path=reference_fmu("Dahlquist"), settings=RunSettings(parameters={}))
    config = OmegaConf.merge(OmegaConf.structured(run), OmegaConf.from_dotlist(["output_format=xlsx"]))

    with pytest.raises(ConfigError) as error:
        sim_tools.simulate(config)  # type: ignore[arg-type]

    assert "output_format" in error.value.diagnostics


def _rename_time_to_t(root: ET.Element) -> None:
    """Rename the independent variable of a model description from ``time`` to ``t``."""
    [variable] = [element for element in root.iter("ScalarVariable") if element.get("name") == "time"]
    variable.set("name", "t")


def test_independent_variable_of_any_name_becomes_the_time_column(tmp_path):
    fmu = edited_fmu(reference_fmu("Dahlquist"), tmp_path, _rename_time_to_t)

    result = simulate_given(fmu)["Dahlquist"]

    assert list(result.columns) == ["time", "x", "der(x)"]  # no column for 't'


def test_fmu_whose_description_fails_the_schema_runs(tmp_path):
    # FMPy parses the description but its XSD check rejects the unknown root attribute.
    fmu = edited_fmu(reference_fmu("Dahlquist"), tmp_path, lambda root: root.set("vendorExtra", "1"))

    result = simulate_given(fmu)["Dahlquist"]

    assert list(result.columns) == ["time", "x", "der(x)"]
