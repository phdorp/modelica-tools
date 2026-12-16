"""A config with ``build.class_choices`` exports the composition as an FMU and runs that."""

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from mtools import sim_tools
from mtools.errors import ConfigError, SimulationError
from mtools.internal.fmu import runner
from mtools.internal.fmu.resolve import Column, ResolvedRun
from mtools.internal.fmu.result import cast_column, to_frame
from mtools.internal.omc import build
from mtools.internal.omc.config import BuildConfig, FmuExportConfig
from mtools.internal.omc.config import RunSettings as OmcRunSettings
from mtools.internal.omc.config import Target
from mtools.internal.omc.process import ProcessResult
from mtools.session_config import Build, FmuExport, RunSettings, SimulationRun

MODEL = Path(__file__).parents[1] / "omc_backend" / "models" / "Composition.mo"


def _last_row(
    model_name: str, class_choices: dict[str, str], fmu_type: str = "me", parameters: Any = None
) -> dict[str, float]:
    """Export ``model_name`` with ``class_choices``, run it and return the result's last row."""
    values: Any = parameters or {}
    run = SimulationRun(
        build=Build(model_path=MODEL, model_name=model_name, class_choices=class_choices, fmu=FmuExport(fmu_type)),
        settings=RunSettings(parameters=values),
    )
    result = sim_tools.simulate(run)[model_name]
    return {str(name): float(value) for name, value in result.iloc[-1].items()}


@pytest.mark.parametrize("fmu_type", ["me", "cs"])
def test_an_exported_composition_runs_the_chosen_classes(fmu_type: str) -> None:
    choices = {
        "h.c": "Composition.Three",
        "h.M": "Composition.Two",
        "h.P": "Composition.Water",
        "h.wheels": "Composition.WithFilter",
        "h.wheels.filter": "Composition.FilterFive",
    }

    last = _last_row("Composition.Top", choices, fmu_type)

    assert last["time"] == pytest.approx(1.0)  # the model's experiment annotation
    # Without the choices: cy = 1, my = 1, rho = 1, wy = 2.
    assert [last[name] for name in ("h.cy", "h.my", "h.rho", "h.wy")] == pytest.approx([6.0, 20.0, 1000.0, 210.0])


def test_a_build_time_parameter_of_a_chosen_class_exports_a_variant_of_the_composition(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO):
        last = _last_row("Composition.Top", {"h.c": "Composition.Three"}, parameters={"h": {"c": {"n": 3}}})

    assert last["h.cy"] == pytest.approx(9.0)
    assert [r for r in caplog.records if r.getMessage().startswith("Building a variant of 'Composition.Top'")]


def test_an_exported_composition_records_the_models_solver_annotation() -> None:
    config = BuildConfig(
        model_path=MODEL,
        model_name="Composition.Euler",
        class_choices={"h.c": "Composition.Three"},
        fmu=FmuExportConfig(),
    )

    with build.build(config) as built:
        assert built.experiment.solver == "euler"


@pytest.mark.parametrize("parameters", [{}, {"h": {"c": {"n": 3}}}], ids=["plain", "variant"])
@pytest.mark.parametrize("model_name", ["Composition.Extras.Timed", "Composition.Derived.Timed"], ids=["own", "inherited"])
def test_an_exported_composition_runs_over_the_models_experiment(model_name: str, parameters: Any) -> None:
    run = SimulationRun(
        build=Build(model_path=MODEL, model_name=model_name, class_choices={"h.c": "Composition.Three"}, fmu=FmuExport()),
        settings=RunSettings(parameters=parameters),
    )
    times = sim_tools.simulate(run)[model_name]["time"]
    assert sorted(set(times.round(9))) == [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0]


def test_a_class_choice_that_names_no_slot_is_a_config_error_of_the_export() -> None:
    with pytest.raises(ConfigError) as raised:
        _last_row("Composition.Top", {"h.nope": "Composition.Two"})

    assert raised.value.diagnostics == "build.class_choices.h.nope: 'Composition.Holder' has no element 'nope'"


@pytest.mark.parametrize("target", ["C", "Cpp"])
@pytest.mark.parametrize("fmu_type", ["me", "cs"])
@pytest.mark.parametrize("parameters", [{}, {"p": 3.0}], ids=["plain", "variant"])
def test_an_exported_inherited_model_runs_over_the_models_experiment(
    target: Target, fmu_type: str, parameters: Any
) -> None:
    """A build of ``Derived.Tuned`` needs the wrapper; the FMU's DefaultExperiment is only OMC's defaults."""
    if target == "Cpp" and fmu_type == "cs":
        pytest.skip("Co-Simulation export isn't supported on the Cpp target")
    model_name = "Composition.Derived.Tuned"
    run = SimulationRun(
        build=Build(model_path=MODEL, model_name=model_name, target=target, fmu=FmuExport(fmu_type)),
        settings=RunSettings(parameters=parameters),
    )
    times = sim_tools.simulate(run)[model_name]["time"]
    assert sorted(set(times.round(9))) == [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0]


# The headers and log lines of the run of a composed export name its class choices.

CHOICES = {"h.c": "Composition.Failing"}
DESCRIBED = "'Composition.Top' with class choices h.c=Composition.Failing"


def _composed_run(choices: dict[str, str], parameters: Any = None) -> SimulationRun:
    values: Any = parameters or {}
    return SimulationRun(
        build=Build(model_path=MODEL, model_name="Composition.Top", class_choices=choices, fmu=FmuExport()),
        settings=RunSettings(parameters=values),
    )


def test_a_failed_run_of_a_composed_export_names_the_choices() -> None:
    with pytest.raises(SimulationError) as raised:
        sim_tools.simulate(_composed_run(CHOICES))
    assert str(raised.value).splitlines()[0] == f"Simulation of {DESCRIBED} failed:"
    assert raised.value.model_name == "Composition.Top"


def test_an_invalid_parameter_of_a_composed_export_names_the_choices() -> None:
    with pytest.raises(ConfigError) as raised:
        sim_tools.simulate(_composed_run({"h.c": "Composition.Two"}, {"nope": 1}))
    assert str(raised.value).splitlines()[0] == (
        "Invalid run settings for 'Composition.Top' with class choices h.c=Composition.Two:"
    )
    assert raised.value.model_name == "Composition.Top"


def _resolved(described: str) -> ResolvedRun:
    return ResolvedRun(
        model_name="Composition.Top",
        fmu_type="me",
        start_time=0.0,
        stop_time=1.0,
        interval=0.1,
        tolerance=1e-6,
        solver="CVode",
        start_values={},
        columns={},
        cvode_guard=False,
        build_values={},
        described=described,
    )


@pytest.mark.parametrize(
    ("result", "header"),
    [
        (ProcessResult(1, "", False), "failed:"),
        (ProcessResult(-11, "", False), "crashed with SIGSEGV:"),
        (ProcessResult(-9, "", True), "timed out after 2 s:"),
    ],
    ids=["failed", "crashed", "timed-out"],
)
def test_the_run_errors_of_a_composed_export_name_the_choices(tmp_path: Path, result: ProcessResult, header: str) -> None:
    run = _resolved(DESCRIBED)
    error = runner._simulation_error(run, OmcRunSettings(timeout=2), result, tmp_path, "", None)
    assert str(error).splitlines()[0] == f"Simulation of {DESCRIBED} {header}"
    assert error.model_name == "Composition.Top"
    plain = runner._simulation_error(_resolved("'Composition.Top'"), OmcRunSettings(timeout=2), result, tmp_path, "", None)
    assert str(plain).splitlines()[0] == f"Simulation of 'Composition.Top' {header}"


def test_a_column_out_of_range_of_a_composed_export_names_the_choices() -> None:
    values = np.array([2**63], np.uint64)
    with pytest.raises(SimulationError) as raised:
        cast_column("big", values, "UInt64", "Composition.Top", DESCRIBED)
    assert str(raised.value).splitlines()[0] == f"Simulation of {DESCRIBED} failed:"
    with pytest.raises(SimulationError) as plain:
        cast_column("big", values, "UInt64", "Composition.Top")
    assert str(plain.value).splitlines()[0] == "Simulation of 'Composition.Top' failed:"


def test_the_warnings_of_a_run_of_a_composed_export_name_the_choices(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(runner, "execute", lambda *args, **kwargs: ProcessResult(0, "LOG_STDOUT | warning | careful\n", False))
    monkeypatch.setattr(runner, "to_frame", lambda array, run: pd.DataFrame())
    monkeypatch.setattr(runner.np, "load", lambda *args, **kwargs: None)
    with caplog.at_level(logging.WARNING, logger="mtools"):
        runner._run(Path("model.fmu"), _resolved(DESCRIBED), OmcRunSettings())
    assert [r.getMessage().splitlines()[0] for r in caplog.records] == [f"Simulation of {DESCRIBED} reported warnings:"]


def test_the_frame_of_a_composed_export_names_the_choices() -> None:
    run = replace(_resolved(DESCRIBED), columns={"big": Column("big", "UInt64")})
    array = np.array([(0.0, 2**63)], dtype=[("time", "f8"), ("big", "u8")])
    with pytest.raises(SimulationError) as raised:
        to_frame(array, run)
    assert str(raised.value).splitlines()[0] == f"Simulation of {DESCRIBED} failed:"


def test_the_solver_warning_of_a_composed_cs_export_names_the_choices(caplog: pytest.LogCaptureFixture) -> None:
    values: Any = {}
    run = SimulationRun(
        build=Build(
            model_path=MODEL, model_name="Composition.Top", class_choices={"h.c": "Composition.Two"}, fmu=FmuExport("cs")
        ),
        settings=RunSettings(parameters=values, solver="euler"),
    )
    with caplog.at_level(logging.WARNING, logger="mtools"):
        sim_tools.simulate(run)
    assert [r.getMessage() for r in caplog.records] == [
        "Co-Simulation FMU 'Composition.Top' with class choices h.c=Composition.Two"
        " runs its built-in solver; settings.solver 'euler' is ignored"
    ]
