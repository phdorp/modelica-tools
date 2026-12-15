"""A config with ``build.class_choices`` exports the composition as an FMU and runs that."""

import logging
from pathlib import Path
from typing import Any

import pytest

from mtools import sim_tools
from mtools.errors import ConfigError
from mtools.internal.omc import build
from mtools.internal.omc.config import BuildConfig, FmuExportConfig, Target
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
