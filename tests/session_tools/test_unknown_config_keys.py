"""A key that a composed run config's own config types don't declare is a ``ConfigError``."""

import dataclasses
from pathlib import Path

import hydra_zen
import pytest
from hydra_zen import MISSING
from models.kinematic_vehicle import (MODEL_PATH, build_default,
                                      settings_default, vehicle_default)
from omegaconf import DictConfig, OmegaConf

from mtools.errors import ConfigError
from mtools.hydra_registry import HydraZenRegistry
from mtools.internal import run_config
from mtools.session_config import (Build, FmuExport, Library, RunSettings,
                                   SimulationRun)
from mtools.sim_tools import simulate


def _registry(**create_run) -> HydraZenRegistry:
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_options("settings/parameters", {"default": vehicle_default}, default="default")
    registry.register_group_options(
        "settings",
        {
            "default": RunSettings(parameters=MISSING, stop_time=10.0),
            "short": RunSettings(parameters=MISSING, stop_time=1.0),
        },
        default="default",
    )
    registry.create_run(model_name="KinematicVehicle", model_path=MODEL_PATH, name="run", **create_run)
    return registry


@pytest.mark.parametrize(
    ("override", "key"),
    [
        ("+build.nonsense=1", "build.nonsense"),
        ("+build.fmu.nonsense=1", "build.fmu.nonsense"),
        ("+build.libraries.0.nonsense=1", "build.libraries[0].nonsense"),
        ("+settings.stoptime=2", "settings.stoptime"),
        ("+nonsense=1", "nonsense"),
    ],
)
def test_an_unknown_key_is_a_config_error_naming_it(override, key):
    registry = _registry(fmu=FmuExport(), libraries=[Library("Modelica")])

    with pytest.raises(ConfigError, match="^Invalid config for 'KinematicVehicle':\n") as raised:
        simulate(registry.compose("run", overrides=[override]))

    assert raised.value.diagnostics.startswith(f"{key}: ")
    assert raised.value.diagnostics.endswith(" has no such key")


def test_every_unknown_key_is_reported_at_once():
    composed = _registry().compose("run", overrides=["+build.nonsense=1", "+settings.stoptime=2", "+nonsense=1"])

    with pytest.raises(ConfigError) as raised:
        simulate(composed)

    assert raised.value.diagnostics.splitlines() == [
        "nonsense: SimulationRun has no such key",
        "build.nonsense: Build has no such key",
        "settings.stoptime: RunSettings has no such key",
    ]


def _helper_fields() -> DictConfig:
    """A config class with interpolation helpers that ``make_config`` declares."""
    return OmegaConf.structured(
        hydra_zen.make_config(
            bases=(SimulationRun,),
            build=dataclasses.replace(build_default, model_name="${model}"),
            settings=settings_default,
            model="KinematicVehicle",
            library=Library("Modelica"),
        )
    )


def _make_config_build() -> DictConfig:
    build = hydra_zen.make_config(bases=(Build,), stem="KinematicVehicle")
    return OmegaConf.structured(
        hydra_zen.make_config(
            build=build(model_path=MODEL_PATH, model_name="${.stem}"),
            settings=settings_default,
            output_format="mat",
        )
    )


def _targets_with_meta() -> DictConfig:
    return OmegaConf.structured(
        hydra_zen.make_config(
            build=hydra_zen.builds(
                Build, model_path=MODEL_PATH, model_name="${.stem}", zen_meta={"stem": "KinematicVehicle"}
            ),
            settings=hydra_zen.builds(RunSettings, parameters=vehicle_default, zen_meta={"helper": 1}),
            output_format="mat",
        )
    )


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(_helper_fields, id="helper-fields"),
        pytest.param(_make_config_build, id="make_config-build"),
        pytest.param(_targets_with_meta, id="builds-zen_meta"),
        pytest.param(lambda: _registry().compose("run", overrides=["settings=short"]), id="group-selection"),
        pytest.param(
            lambda: _registry().compose(
                "run",
                overrides=["+_convert_=object", "+build._recursive_=true", "+settings._partial_=false"],
            ),
            id="hydra-keys",
        ),
        pytest.param(
            lambda: _registry().compose("run", overrides=["+build.omc_flags.matchingAlgorithm=PFPlusExt"]), id="mapping-entry"
        ),
    ],
)
def test_legitimate_keys_are_accepted(make):
    run = run_config.instantiate(make())

    assert run.build.model_name == "KinematicVehicle"


def test_sweep_jobs_are_checked(tmp_path: Path):
    registry = _registry()

    with pytest.raises(ConfigError, match="settings.stoptime"):
        simulate(
            registry.get_run_config("run"),
            overrides=["+settings.stoptime=1,2"],
            multirun=True,
            sweep_dir=tmp_path,
            registry=registry,
        )
