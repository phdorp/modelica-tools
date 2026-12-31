"""A key that a composed run config's own config types don't declare is a ``ConfigError``."""

import dataclasses
from pathlib import Path

import hydra_zen
import pytest
from hydra.errors import InstantiationException
from hydra_zen import MISSING
from models.kinematic_vehicle import (MODEL_PATH, KinematicVehicle, State,
                                      build_default, settings_default,
                                      vehicle_default)
from omegaconf import DictConfig, OmegaConf

from mtools.errors import ConfigError
from mtools.hydra_registry import HydraZenRegistry
from mtools.internal import run_config
from mtools.internal.omc.parameters import flatten_parameters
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
        ("+settings.parameters.kk=2", "settings.parameters.kk"),
        ("+settings.parameters.state_0.kk=2", "settings.parameters.state_0.kk"),
    ],
)
def test_an_unknown_key_is_a_config_error_naming_it(override, key):
    registry = _registry(fmu=FmuExport(), libraries=[Library("Modelica")])

    with pytest.raises(ConfigError, match="^Invalid config for 'KinematicVehicle':\n") as raised:
        simulate(registry.compose("run", overrides=[override]))

    assert raised.value.diagnostics.startswith(f"{key}: ")
    assert raised.value.diagnostics.endswith(" has no such key")


@dataclasses.dataclass
class _Permissive:
    x: float = 1.0

    def __init__(self, x=1.0, **kwargs):
        self.x = x


@dataclasses.dataclass
class _Table:
    values: list[_Permissive] = dataclasses.field(default_factory=lambda: [_Permissive()])


@dataclasses.dataclass
class _GuardedSettings(RunSettings):
    computed: float = dataclasses.field(init=False)

    def __init__(self, parameters, **kwargs):
        raise AssertionError("invalid input reached the settings constructor")


def test_generated_configs_report_all_unknown_inputs_before_running_constructors():
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_option("settings/parameters", "table", _Table(), default=True)
    registry.build_run_config(base=SimulationRun, build=build_default, settings=_GuardedSettings, name="run")
    cfg = registry.compose("run", overrides=[
        "+settings.parameters.values.0.typo=4", "+settings.computed=3", "+settings.stoptime=1",
    ])

    with pytest.raises(ConfigError) as raised:
        simulate(cfg)

    assert {line.split(":")[0] for line in raised.value.diagnostics.splitlines()} == {
        "settings.parameters.values[0].typo", "settings.computed", "settings.stoptime",
    }


def test_explicit_target_can_still_accept_extra_keywords():
    registry = HydraZenRegistry(store=hydra_zen.ZenStore())
    registry.register_group_option("settings/parameters", "custom", hydra_zen.builds(_Permissive), default=True)
    registry.create_run(model_name="M", model_path=MODEL_PATH, name="run")
    cfg = registry.compose("run", overrides=["+settings.parameters.extra=4"])

    assert run_config.instantiate(cfg).settings.parameters == _Permissive()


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


@dataclasses.dataclass
class _Source:
    k: float = 3.0


def _compose_with_group_source(*overrides: str) -> DictConfig:
    """A hand-written run config that lists the config group ``source`` before ``_self_`` and
    only interpolates from it."""
    store = hydra_zen.ZenStore()
    store(group="source", name="a")(_Source())
    run = hydra_zen.make_config(
        bases=(SimulationRun,),
        hydra_defaults=[{"source": "a"}, "_self_"],
        build=build_default,
        settings=RunSettings(parameters={"k": "${source.k}"}),  # type: ignore[arg-type]
    )
    store(run, name="run")
    return HydraZenRegistry(store=store).compose("run", overrides=list(overrides))


def test_a_config_group_of_the_defaults_may_only_be_an_interpolation_source():
    run = run_config.instantiate(_compose_with_group_source())

    assert run.settings.parameters == {"k": 3.0}


def test_a_config_group_of_the_defaults_is_checked_inside():
    with pytest.raises(ConfigError) as raised:
        run_config.instantiate(_compose_with_group_source("+source.nonsense=1"))

    assert raised.value.diagnostics == "source.nonsense: _Source has no such key"


@pytest.mark.parametrize("override", ["+nonsense=1", "+nonsense.k=1"])
def test_a_top_level_key_that_is_no_config_group_is_still_unknown(override):
    with pytest.raises(ConfigError) as raised:
        run_config.instantiate(_compose_with_group_source(override))

    assert raised.value.diagnostics == "nonsense: SimulationRun has no such key"


@dataclasses.dataclass
class _Extended(KinematicVehicle):
    gain: float = 2.0
    table: dict[str, float] = dataclasses.field(default_factory=dict)


def _extended_parameters() -> DictConfig:
    registry = _registry()
    registry.register_group_options("settings/parameters", {"extended": _Extended(state_0=State())})
    return registry.compose(
        "run", overrides=["settings/parameters=extended", "settings.parameters.gain=3", "+settings.parameters.table.a=1"]
    )


def test_a_selected_subclass_of_the_parameters_keeps_its_fields():
    parameters = run_config.instantiate(_extended_parameters()).settings.parameters

    assert flatten_parameters(parameters)["gain"] == 3
    assert flatten_parameters(parameters)["table.a"] == 1


def test_mapping_parameters_take_any_name():
    settings = RunSettings(parameters={"state_0": {"px": 1.0}})  # type: ignore[arg-type]
    composed = OmegaConf.structured(
        hydra_zen.make_config(build=build_default, settings=settings, output_format="mat")
    )
    OmegaConf.update(composed, "settings.parameters.state_0.py", 2.0, force_add=True)

    parameters = run_config.instantiate(composed).settings.parameters

    assert flatten_parameters(parameters) == {"state_0.px": 1.0, "state_0.py": 2.0}


@pytest.mark.parametrize("key", ["settings.stoptime", "settings.parameters.kk"])
def test_sweep_jobs_are_checked(tmp_path: Path, key):
    registry = _registry()

    with pytest.raises(ConfigError, match=key):
        simulate(
            registry.get_run_config("run"),
            overrides=[f"+{key}=1,2"],
            multirun=True,
            sweep_dir=tmp_path,
            registry=registry,
        )


def _compose_structured(build, *overrides: str) -> DictConfig:
    """A composed run whose ``build`` node is ``build``, with ``overrides`` added as ``+key=value``."""
    composed = OmegaConf.structured(
        hydra_zen.make_config(build=build, settings=settings_default, output_format="mat")
    )
    for override in overrides:
        key, value = override.split("=")
        OmegaConf.update(composed, key, value, force_add=True)
    return composed


def _build_target(**kwargs):
    return hydra_zen.builds(Build, model_path=MODEL_PATH, model_name="KinematicVehicle", **kwargs)


def _wrapper(target):
    return target


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(_build_target(), id="builds"),
        pytest.param(_build_target(zen_meta={"helper": 1}), id="zen_meta"),
        pytest.param(_build_target(zen_wrappers=_wrapper), id="zen_wrappers"),
    ],
)
def test_a_stray_key_of_a_target_is_a_config_error(build):
    with pytest.raises(ConfigError, match="^Invalid config for 'KinematicVehicle':\n") as raised:
        simulate(_compose_structured(build, "build.nonsense=1"))

    assert raised.value.diagnostics == "build.nonsense: the _target_ takes no such argument"


def test_a_stray_top_level_key_of_a_target_is_a_config_error():
    config = OmegaConf.structured(hydra_zen.builds(SimulationRun, build=build_default, settings=settings_default))
    OmegaConf.update(config, "nonsense", 1, force_add=True)

    with pytest.raises(ConfigError) as raised:
        simulate(config)

    assert raised.value.diagnostics == "nonsense: the _target_ takes no such argument"


def _rejects_its_own_keyword(**kwargs):
    return Library(**kwargs)


def _passes_an_unknown_keyword_on(model_name: str = "KinematicVehicle"):
    return Build(model_path=MODEL_PATH, model_name=model_name, model=1)  # type: ignore[call-arg]


def _passes_a_meta_name_on(model_name: str = "KinematicVehicle"):
    return Build(model_path=MODEL_PATH, model_name=model_name, helper=2)  # type: ignore[call-arg]


def _passes_its_own_argument_on(model: str = "KinematicVehicle"):
    return Build(model_path=MODEL_PATH, model_name=model, model=model)  # type: ignore[call-arg]


def _fails_otherwise(**kwargs):
    raise TypeError("unsupported operand")


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(hydra_zen.builds(_passes_an_unknown_keyword_on), id="inside-the-factory"),
        pytest.param(hydra_zen.builds(_passes_its_own_argument_on, model="x"), id="inside-with-a-config-key"),
        pytest.param(hydra_zen.builds(_passes_a_meta_name_on, zen_meta={"helper": 1}), id="inside-with-a-meta-key"),
        pytest.param(hydra_zen.builds(_rejects_its_own_keyword, unknown=1), id="var-keyword"),
        pytest.param(hydra_zen.builds(_fails_otherwise), id="other-type-error"),
    ],
)
def test_other_errors_of_a_target_reach_the_caller(build):
    with pytest.raises(InstantiationException):
        simulate(_compose_structured(build))
