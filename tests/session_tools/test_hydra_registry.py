import dataclasses
import sys
from functools import partial
from pathlib import Path
from typing import Any, Sequence

import hydra_zen
import pytest
from hydra import compose, initialize
from hydra.core.config_store import ConfigStore
from hydra.core.global_hydra import GlobalHydra
from hydra.errors import ConfigCompositionException
from hydra_zen import MISSING
from omegaconf import OmegaConf

import mtools.session_config as session_config
from mtools.hydra_registry import (ExperimentSpec, HydraZenRegistry, RunConfig,
                                   SlotOption, _run_config_defaults)


@dataclasses.dataclass
class State:
    px: float = 0.0
    py: float = 0.0
    theta: float = 0.0


@dataclasses.dataclass
class KinematicVehicle:
    state_0: State
    v_norm: float = 10.0
    phi: float = 0.1
    l: float = 2.0


@dataclasses.dataclass(frozen=True)
class ComposeCase:
    name: str
    overrides: Sequence[str]
    expected_state_px: float


@dataclasses.dataclass(frozen=True)
class RegistryExampleConfig:
    run_default: type


class TestHydraRegistryWithHydraComposition:
    COMPOSE_CASES = (
        ComposeCase(name="default", overrides=(), expected_state_px=0.0),
        ComposeCase(
            name="group_alias_override",
            overrides=("parameters/state_0=front_position",),
            expected_state_px=1.0,
        ),
        ComposeCase(
            name="experiment_override",
            overrides=("experiment=front_position",),
            expected_state_px=1.0,
        ),
        ComposeCase(
            name="experiment_with_direct_instance_override",
            overrides=("experiment=direct_instance_override",),
            expected_state_px=42.0,
        ),
        ComposeCase(
            name="experiment_with_mixed_selections_and_overrides",
            overrides=("experiment=mixed_selections_and_overrides",),
            expected_state_px=1.0,
        ),
    )

    @pytest.fixture(autouse=True)
    def _reset_global_hydra(self):
        GlobalHydra.instance().clear()
        yield
        GlobalHydra.instance().clear()

    @pytest.fixture(scope="class")
    def registry_example(self) -> RegistryExampleConfig:
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())

        # Register a package path with a shorter group alias as used in examples.
        registry.register_group_name("settings.parameters.state_0", group_name="parameters/state_0")
        registry.register_group_option(group_id="parameters/state_0", name="zero_state", config=State())
        registry.register_group_option(
            group_id="settings.parameters.state_0",
            name="front_position",
            config=State(px=1.0),
        )

        model_name = "KinematicVehicle"
        model_path = Path("tests/session_tools/models/kinematic_vehicle.mo").resolve()
        run_default = registry.create_run(
            model_name=model_name,
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State())),
            model_path=model_path,
            selections={"parameters/state_0": "zero_state"},
            include_experiment_group=True,
            name="default",
        )

        registry.register_experiment(
            name="front_position",
            base_run_config=run_default,
            selections={"parameters/state_0": "front_position"},
        )
        registry.register_experiment(
            name="direct_instance_override",
            base_run_config=run_default,
            overrides={"parameters/state_0": State(px=42.0)},
        )
        registry.register_experiment(
            name="mixed_selections_and_overrides",
            base_run_config=run_default,
            selections={"parameters/state_0": "front_position"},
            overrides={"parameters/state_0": State(px=1.0)},
        )
        registry.add_to_hydra_store()

        return RegistryExampleConfig(run_default=run_default)

    @pytest.mark.parametrize("case", COMPOSE_CASES, ids=lambda case: case.name)
    def test_compose_examples(self, registry_example: RegistryExampleConfig, case: ComposeCase):
        with initialize(version_base=None, config_path=None):
            cfg = compose(config_name="default", overrides=list(case.overrides))

        assert cfg.build.model_name == "KinematicVehicle"
        assert cfg.settings.parameters.state_0.px == case.expected_state_px
        assert cfg.build.model_path == Path("tests/session_tools/models/kinematic_vehicle.mo").resolve()

    def test_multirun_parameter_sweep(self, registry_example: RegistryExampleConfig, tmp_path):
        job_runs = hydra_zen.launch(
            registry_example.run_default,
            lambda cfg: cfg.settings.parameters.v_norm,
            overrides=[
                "settings.parameters.v_norm=10,20",
                f"hydra.sweep.dir={tmp_path}",
                "hydra.job.chdir=False",
            ],
            multirun=True,
            version_base=None,
        )

        run_results = [job.return_value for job in job_runs[0]]
        expected_results = [job.cfg["settings"]["parameters"]["v_norm"] for job in job_runs[0]]
        assert run_results == expected_results


class TestGetRunConfig:
    """Run configs registered via ``create_run``/``register_run_config`` are retrievable by name."""

    def test_registered_run_retrievable_by_name(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        run_default = registry.create_run(
            model_name="KinematicVehicle",
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State())),
            model_path=Path("tests/session_tools/models/kinematic_vehicle.mo").resolve(),
            name="default",
        )

        assert registry.get_run_config("default") is run_default

    def test_unknown_name_raises_key_error(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())

        with pytest.raises(KeyError, match="unknown run config"):
            registry.get_run_config("default")


class TestExperimentConfigs:
    """Experiments remember the base run config they were registered with."""

    @pytest.fixture(autouse=True)
    def _reset_global_hydra(self):
        GlobalHydra.instance().clear()
        yield
        GlobalHydra.instance().clear()

    def _registry_with_experiment(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_option(
            "settings/parameters",
            name="default_params",
            config=KinematicVehicle(state_0=State()),
            default=True,
        )
        run_default = registry.create_run(
            model_name="KinematicVehicle",
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State())),
            model_path=Path("tests/session_tools/models/kinematic_vehicle.mo").resolve(),
            include_experiment_group=True,
            name="default",
        )
        registry.register_experiment(
            name="fast",
            base_run_config=run_default,
            overrides={"settings/parameters": KinematicVehicle(state_0=State(), v_norm=99.0, phi=0.0)},
        )
        return registry, run_default

    def test_experiment_run_config_retrievable(self):
        registry, run_default = self._registry_with_experiment()

        assert registry.get_experiment_run_config("fast") is run_default

    def test_unknown_experiment_raises_key_error(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())

        with pytest.raises(KeyError, match="unknown experiment"):
            registry.get_experiment_run_config("fast")

    def test_unregistered_base_fails_fast(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())

        with pytest.raises(ValueError, match="not a registered run config"):
            registry.register_experiment(name="fast", base_run_config=object())

    def test_base_without_experiment_group_fails_fast(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        run_default = registry.create_run(
            model_name="KinematicVehicle",
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State())),
            model_path=Path("tests/session_tools/models/kinematic_vehicle.mo").resolve(),
            name="default",
        )

        with pytest.raises(ValueError, match="include_experiment_group=True"):
            registry.register_experiment(name="fast", base_run_config=run_default)

    def test_compose_experiment_applies_experiment(self):
        registry, _ = self._registry_with_experiment()

        cfg = registry.compose_experiment("fast")

        assert cfg.settings.parameters.v_norm == 99.0

    def test_register_experiment_is_callable_as_instance_method(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_option(
            "settings/parameters",
            name="default_params",
            config=KinematicVehicle(state_0=State()),
            default=True,
        )
        run_default = registry.create_run(
            model_name="KinematicVehicle",
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State())),
            model_path=Path("tests/session_tools/models/kinematic_vehicle.mo").resolve(),
            include_experiment_group=True,
            name="default",
        )

        registry.register_experiment(name="fast", base_run_config=run_default)

        assert registry.get_experiment_run_config("fast") is run_default
        cfg = registry.compose_experiment("fast")
        assert cfg.build.model_name == "KinematicVehicle"

    def test_compose_experiment_unknown_raises_key_error(self):
        registry, _ = self._registry_with_experiment()

        with pytest.raises(KeyError, match="unknown experiment"):
            registry.compose_experiment("missing")

    def _registry_with_group_default(self) -> tuple[HydraZenRegistry, RunConfig]:
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_name("settings.parameters.state_0", "parameters/state_0")
        registry.register_group_options(
            "parameters/state_0",
            {"zero_state": State(), "front_position": State(px=1.0)},
            default="front_position",
        )
        run_default = registry.create_run(
            model_name="KinematicVehicle",
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State(px=7.0))),
            model_path=Path("tests/session_tools/models/kinematic_vehicle.mo").resolve(),
            include_experiment_group=True,
            name="default",
        )
        return registry, run_default

    def test_experiment_none_selection_drops_default_for_that_experiment_only(self) -> None:
        registry, run_default = self._registry_with_group_default()
        registry.register_experiment(
            name="dropped", base_run_config=run_default, selections={"parameters/state_0": None}
        )
        registry.register_experiment(
            name="zero", base_run_config=run_default, selections={"parameters/state_0": "zero_state"}
        )
        registry.add_to_hydra_store(overwrite_ok=True)

        dropped_cfg = registry.compose_experiment("dropped")
        zero_cfg = registry.compose_experiment("zero")
        plain_cfg = registry.compose("default")

        assert dropped_cfg.settings.parameters.state_0.px == 7.0
        assert zero_cfg.settings.parameters.state_0.px == 0.0
        assert plain_cfg.settings.parameters.state_0.px == 1.0

    def test_experiment_spec_none_selection_drops_default(self) -> None:
        registry, run_default = self._registry_with_group_default()
        registry.register_experiments(
            [ExperimentSpec(name="dropped", selections={"parameters/state_0": None})],
            base_run_config=run_default,
        )
        registry.add_to_hydra_store(overwrite_ok=True)

        assert registry.compose_experiment("dropped").settings.parameters.state_0.px == 7.0
        assert registry.compose("default").settings.parameters.state_0.px == 1.0


def test_register_experiment_can_be_reused_across_registries():
    """One partial experiment definition can be applied to multiple registries."""
    GlobalHydra.instance().clear()

    def registry_with_v_norm(v_norm: float) -> tuple[HydraZenRegistry, object]:
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        parameters = KinematicVehicle(state_0=State(), v_norm=v_norm)
        registry.register_group_option("settings/parameters", "default", parameters, default=True)
        run_default = registry.create_run(
            model_name="KinematicVehicle",
            settings=session_config.RunSettings(parameters=parameters),
            model_path=Path("tests/session_tools/models/kinematic_vehicle.mo").resolve(),
            include_experiment_group=True,
            name="default",
        )
        return registry, run_default

    register_experiment = partial(HydraZenRegistry.register_experiment, name="standstill")

    try:
        first, first_run = registry_with_v_norm(1.0)
        second, second_run = registry_with_v_norm(2.0)
        register_experiment(first, base_run_config=first_run)
        register_experiment(second, base_run_config=second_run)

        first.add_to_hydra_store(overwrite_ok=True)
        assert first.compose_experiment("standstill").settings.parameters.v_norm == 1.0

        second.add_to_hydra_store(overwrite_ok=True)
        assert second.compose_experiment("standstill").settings.parameters.v_norm == 2.0

        first.add_to_hydra_store(overwrite_ok=True)
        assert first.compose_experiment("standstill").settings.parameters.v_norm == 1.0
    finally:
        GlobalHydra.instance().clear()


class TestCreateRun:
    @pytest.fixture(autouse=True)
    def _reset_global_hydra(self):
        GlobalHydra.instance().clear()
        yield
        GlobalHydra.instance().clear()

    def test_create_run_maps_its_arguments_onto_build_fields(self, tmp_path):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        model_path = Path("tests/session_tools/models/kinematic_vehicle.mo").resolve()
        extra_source = tmp_path / "Extra.mo"

        registry.create_run(
            model_name="KinematicVehicle",
            model_path=model_path,
            target="Cpp",
            extra_sources=[extra_source],
            libraries=[session_config.Library("Modelica", version="4.0.0")],
            omc_flags={"-d": "nogen"},
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State()), stop_time=3.0),
            name="mapped",
            fmu=session_config.FmuExport("cs"),
        )
        registry.create_run(
            model_name="KinematicVehicle",
            model_path=model_path,
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State())),
            name="defaults",
        )
        registry.add_to_hydra_store()

        with initialize(version_base=None, config_path=None):
            mapped = compose(config_name="mapped")
            defaults = compose(config_name="defaults")

        assert OmegaConf.to_container(mapped.build, resolve=True) == {
            "model_path": model_path,
            "model_name": "KinematicVehicle",
            "target": "Cpp",
            "extra_sources": [extra_source],
            "libraries": [{"name": "Modelica", "version": "4.0.0", "directory": None}],
            "omc_flags": {"-d": "nogen"},
            "class_choices": {},
            "fmu": {"fmu_type": "cs"},
        }
        assert mapped.settings.stop_time == 3.0
        assert defaults.build.target == "C"
        assert defaults.build.fmu is None
        assert list(defaults.build.extra_sources) == []
        assert list(defaults.build.libraries) == []
        assert dict(defaults.build.omc_flags) == {}

    def test_create_run_propagates_emit_protected_and_allows_override(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        model_path = Path("tests/session_tools/models/kinematic_vehicle.mo").resolve()

        registry.create_run(
            model_name="KinematicVehicle",
            model_path=model_path,
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State()), emit_protected=True),
            name="protected",
        )
        registry.add_to_hydra_store()

        with initialize(version_base=None, config_path=None):
            enabled = compose(config_name="protected")
            disabled = compose(config_name="protected", overrides=["settings.emit_protected=false"])
            cpp = compose(config_name="protected", overrides=["build.target=Cpp"])

        assert enabled.settings.emit_protected is True
        assert disabled.settings.emit_protected is False
        assert cpp.build.target == "Cpp"


class TestRegisterGroupOptions:
    """Batch group-option registration selects a default and exposes the rest."""

    @pytest.fixture(autouse=True)
    def _reset_global_hydra(self):
        GlobalHydra.instance().clear()
        yield
        GlobalHydra.instance().clear()

    def test_registers_options_and_selects_default(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_name("settings.parameters.state_0", "parameters/state_0")
        registry.register_group_options(
            "parameters/state_0",
            {"zero_state": State(), "front_position": State(px=1.0)},
            default="zero_state",
        )
        registry.create_run(
            model_name="KinematicVehicle",
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State())),
            model_path=Path("tests/session_tools/models/kinematic_vehicle.mo").resolve(),
            selections={"parameters/state_0": "zero_state"},
            name="default",
        )
        registry.add_to_hydra_store(overwrite_ok=True)

        with initialize(version_base=None, config_path=None):
            default_cfg = compose(config_name="default")
            front_cfg = compose(config_name="default", overrides=["parameters/state_0=front_position"])

        assert default_cfg.settings.parameters.state_0.px == 0.0
        assert front_cfg.settings.parameters.state_0.px == 1.0

    def test_selections_apply_to_one_run_config_only(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_name("settings.parameters.state_0", "parameters/state_0")
        registry.register_group_options(
            "parameters/state_0",
            {"zero_state": State(), "front_position": State(px=1.0)},
            default="zero_state",
        )
        model_path = Path("tests/session_tools/models/kinematic_vehicle.mo").resolve()
        settings = session_config.RunSettings(parameters=KinematicVehicle(state_0=State()))
        registry.create_run(
            model_name="KinematicVehicle",
            settings=settings,
            model_path=model_path,
            selections={"parameters/state_0": "front_position"},
            name="front",
        )
        registry.create_run(model_name="KinematicVehicle", settings=settings, model_path=model_path, name="later")
        registry.add_to_hydra_store(overwrite_ok=True)

        with initialize(version_base=None, config_path=None):
            front_cfg = compose(config_name="front")
            later_cfg = compose(config_name="later")

        assert front_cfg.settings.parameters.state_0.px == 1.0
        assert later_cfg.settings.parameters.state_0.px == 0.0

    def test_none_selection_drops_default_for_one_run_config_only(self) -> None:
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_name("settings.parameters.state_0", "parameters/state_0")
        registry.register_group_options(
            "parameters/state_0",
            {"zero_state": State(), "front_position": State(px=1.0)},
            default="front_position",
        )
        model_path = Path("tests/session_tools/models/kinematic_vehicle.mo").resolve()
        settings = session_config.RunSettings(parameters=KinematicVehicle(state_0=State(px=7.0)))
        registry.create_run(
            model_name="KinematicVehicle",
            settings=settings,
            model_path=model_path,
            selections={"parameters/state_0": None},
            name="dropped",
        )
        registry.create_run(model_name="KinematicVehicle", settings=settings, model_path=model_path, name="kept")
        registry.add_to_hydra_store(overwrite_ok=True)

        with initialize(version_base=None, config_path=None):
            dropped_cfg = compose(config_name="dropped")
            kept_cfg = compose(config_name="kept")

        assert dropped_cfg.settings.parameters.state_0.px == 7.0
        assert kept_cfg.settings.parameters.state_0.px == 1.0
        assert registry._hydra_defaults == {"parameters/state_0": "front_position"}

    def test_none_selection_for_group_without_default_is_harmless(self) -> None:
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_name("settings.parameters.state_0", "parameters/state_0")
        registry.register_group_options(
            "parameters/state_0",
            {"zero_state": State(), "front_position": State(px=1.0)},
        )
        model_path = Path("tests/session_tools/models/kinematic_vehicle.mo").resolve()
        settings = session_config.RunSettings(parameters=KinematicVehicle(state_0=State(px=7.0)))
        registry.create_run(
            model_name="KinematicVehicle",
            settings=settings,
            model_path=model_path,
            selections={"parameters/state_0": None},
            name="dropped",
        )
        registry.create_run(model_name="KinematicVehicle", settings=settings, model_path=model_path, name="plain")
        registry.add_to_hydra_store(overwrite_ok=True)

        with initialize(version_base=None, config_path=None):
            dropped_cfg = compose(config_name="dropped")
            plain_cfg = compose(config_name="plain")

        assert dropped_cfg.settings == plain_cfg.settings
        assert dropped_cfg.settings.parameters.state_0.px == 7.0

    def test_selections_mapping_is_not_mutated(self) -> None:
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_name("settings.parameters.state_0", "parameters/state_0")
        registry.register_group_options(
            "parameters/state_0",
            {"zero_state": State(), "front_position": State(px=1.0)},
            default="front_position",
        )
        model_path = Path("tests/session_tools/models/kinematic_vehicle.mo").resolve()
        selections = {"parameters/state_0": None}

        registry.create_run(
            model_name="KinematicVehicle",
            settings=session_config.RunSettings(parameters=KinematicVehicle(state_0=State(px=7.0))),
            model_path=model_path,
            selections=selections,
            name="dropped",
        )

        assert selections == {"parameters/state_0": None}

    def test_unknown_default_raises_value_error(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())

        with pytest.raises(ValueError, match="default option"):
            registry.register_group_options(
                "settings/parameters",
                {"default": KinematicVehicle(state_0=State())},
                default="missing",
            )


class TestRegisterExperiments:
    """``ExperimentSpec`` values can be applied to one or more registries."""

    @pytest.fixture(autouse=True)
    def _reset_global_hydra(self):
        GlobalHydra.instance().clear()
        yield
        GlobalHydra.instance().clear()

    def test_register_experiments_applies_all_specs(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_name("settings.parameters.state_0", "parameters/state_0")
        registry.register_group_options(
            "parameters/state_0",
            {"zero_state": State(), "front_position": State(px=1.0)},
            default="zero_state",
        )
        registry.register_group_options(
            "settings/parameters", {"default": KinematicVehicle(state_0=State())}, default="default"
        )
        registry.register_group_options(
            "settings", {"default": session_config.RunSettings(parameters=MISSING)}, default="default"
        )
        run_default = registry.create_run(
            model_name="KinematicVehicle",
            model_path=Path("tests/session_tools/models/kinematic_vehicle.mo").resolve(),
            include_experiment_group=True,
            name="default",
        )

        registry.register_experiments(
            [
                ExperimentSpec(
                    name="slow",
                    overrides={"settings/parameters": KinematicVehicle(state_0=State(), v_norm=1.0)},
                ),
                ExperimentSpec(
                    name="fast",
                    overrides={"settings/parameters": KinematicVehicle(state_0=State(), v_norm=99.0)},
                ),
                ExperimentSpec(name="with_selection", selections={"parameters/state_0": "front_position"}),
            ],
            base_run_config=run_default,
        )

        assert registry.compose_experiment("slow").settings.parameters.v_norm == 1.0
        assert registry.compose_experiment("fast").settings.parameters.v_norm == 99.0
        assert registry.compose_experiment("with_selection").settings.parameters.state_0.px == 1.0

    def test_register_experiments_reused_across_registries(self):
        specs = [ExperimentSpec(name="standstill")]

        def registry_with_v_norm(v_norm: float) -> HydraZenRegistry:
            registry = HydraZenRegistry(store=hydra_zen.ZenStore())
            registry.register_group_options(
                "settings/parameters",
                {"default": KinematicVehicle(state_0=State(), v_norm=v_norm)},
                default="default",
            )
            registry.register_group_options(
                "settings", {"default": session_config.RunSettings(parameters=MISSING)}, default="default"
            )
            run_default = registry.create_run(
                model_name="KinematicVehicle",
                model_path=Path("tests/session_tools/models/kinematic_vehicle.mo").resolve(),
                include_experiment_group=True,
                name="default",
            )
            registry.register_experiments(specs, base_run_config=run_default)
            return registry

        try:
            first = registry_with_v_norm(1.0)
            second = registry_with_v_norm(2.0)

            first.add_to_hydra_store(overwrite_ok=True)
            assert first.compose_experiment("standstill").settings.parameters.v_norm == 1.0

            second.add_to_hydra_store(overwrite_ok=True)
            assert second.compose_experiment("standstill").settings.parameters.v_norm == 2.0

            first.add_to_hydra_store(overwrite_ok=True)
            assert first.compose_experiment("standstill").settings.parameters.v_norm == 1.0
        finally:
            GlobalHydra.instance().clear()


def test_run_settings_default_to_the_annotation_and_no_limits():
    settings = session_config.RunSettings(parameters=KinematicVehicle(state_0=State()))

    assert (settings.start_time, settings.stop_time, settings.interval, settings.tolerance, settings.solver) == (
        None,
        None,
        None,
        None,
        None,
    )
    assert settings.variable_filter == ".*"
    assert settings.emit_protected is False
    assert settings.timeout is None
    assert settings.abort_on_chattering is True


def test_create_run_uses_group_defaults_for_settings_and_parameters():
    """Omitting ``settings`` resolves the run settings and their parameters from group defaults."""
    GlobalHydra.instance().clear()
    try:
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_options(
            "settings/parameters", {"default": KinematicVehicle(state_0=State())}, default="default"
        )
        registry.register_group_options(
            "settings",
            {"default": session_config.RunSettings(parameters=MISSING, solver="cvode", stop_time=5.0)},
            default="default",
        )
        registry.create_run(
            model_name="KinematicVehicle",
            model_path=Path("tests/session_tools/models/kinematic_vehicle.mo").resolve(),
            name="default",
        )
        registry.add_to_hydra_store(overwrite_ok=True)

        with initialize(version_base=None, config_path=None):
            cfg = compose(config_name="default")
            swept = compose(config_name="default", overrides=["settings.parameters.v_norm=3.0", "settings.stop_time=7"])

        assert cfg.settings.parameters.v_norm == 10.0
        assert cfg.settings.solver == "cvode"
        assert cfg.settings.stop_time == 5.0
        assert swept.settings.parameters.v_norm == 3.0
        assert swept.settings.stop_time == 7.0
    finally:
        GlobalHydra.instance().clear()


class TestAutomaticExperimentSharing:
    """Experiments bind to every experiment-capable run config in the registry."""

    @pytest.fixture(autouse=True)
    def _reset_global_hydra(self):
        GlobalHydra.instance().clear()
        yield
        GlobalHydra.instance().clear()

    MODEL = Path("tests/session_tools/models/kinematic_vehicle.mo").resolve()

    def _registry(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_options(
            "settings/parameters", {"default": KinematicVehicle(state_0=State())}, default="default"
        )
        registry.register_group_options(
            "settings", {"default": session_config.RunSettings(parameters=MISSING)}, default="default"
        )
        candidate = registry.create_run(
            model_name="CandidateModel",
            model_path=self.MODEL,
            include_experiment_group=True,
            name="candidate",
        )
        registry.register_experiments(
            [
                ExperimentSpec(
                    name="standstill",
                    overrides={"settings/parameters": KinematicVehicle(state_0=State(), v_norm=0.0)},
                )
            ],
            base_run_config=candidate,
        )
        return registry, candidate

    def _add_reference(self, registry):
        return registry.create_run(
            model_name="ReferenceModel",
            model_path=self.MODEL,
            include_experiment_group=True,
            name="reference",
        )

    def test_experiment_composes_for_a_run_config_added_after_registration(self):
        registry, _ = self._registry()
        reference = self._add_reference(registry)

        cfg = registry.compose_experiment("standstill", run_config=reference)

        assert cfg.build.model_name == "ReferenceModel"
        assert cfg.settings.parameters.v_norm == 0.0

    def test_default_run_config_is_the_registration_base(self):
        registry, candidate = self._registry()
        self._add_reference(registry)

        assert registry.get_experiment_run_config("standstill") is candidate
        assert registry.compose_experiment("standstill").build.model_name == "CandidateModel"

    def test_run_config_without_experiment_group_is_not_bound(self):
        registry, _ = self._registry()
        other = registry.create_run(
            model_name="OtherModel",
            model_path=self.MODEL,
            include_experiment_group=False,
            name="other",
        )

        with pytest.raises(ValueError, match="not one of the run configs bound"):
            registry.get_experiment_run_config("standstill", run_config=other)

    def test_unknown_run_config_raises(self):
        registry, _ = self._registry()

        with pytest.raises(KeyError, match="unknown run config"):
            registry.compose_experiment("standstill", run_config="missing")


class TestRegisterSlot:
    @pytest.fixture(autouse=True)
    def _reset_global_hydra(self):
        GlobalHydra.instance().clear()
        yield
        GlobalHydra.instance().clear()

    @staticmethod
    def _registry() -> HydraZenRegistry:
        return HydraZenRegistry(store=hydra_zen.ZenStore())

    @staticmethod
    def _run(registry: HydraZenRegistry, **kwargs):
        return registry.create_run(
            model_name="M", model_path=Path("M.mo"), include_experiment_group=True, name="m", **kwargs
        )

    def _choices(self, registry: HydraZenRegistry, overrides: list[str] | None = None) -> dict:
        return dict(registry.compose("m", overrides).build.class_choices)

    def test_register_slot_returns_the_group_and_fills_class_choices(self):
        registry = self._registry()
        group = registry.register_slot("guidance", {"pn": "Lib.PN", "pp": "Lib.PP"}, default="pn")
        self._run(registry)

        assert group == "build/slot/guidance"
        assert self._choices(registry) == {"guidance": "Lib.PN"}
        assert self._choices(registry, ["build/slot/guidance=pp"]) == {"guidance": "Lib.PP"}
        assert self._choices(registry, ["~build/slot/guidance"]) == {}

    def test_slot_without_default_is_null_until_selected(self):
        registry = self._registry()
        registry.register_slot("guidance", {"pn": "Lib.PN", "pp": "Lib.PP"})
        self._run(registry)

        assert self._choices(registry) == {}
        assert self._choices(registry, ["build/slot/guidance=pp"]) == {"guidance": "Lib.PP"}
        assert self._choices(registry, ["~build/slot/guidance"]) == {}

    def test_two_slots_fill_separate_entries(self):
        registry = self._registry()
        registry.register_slot("a", {"x": "Lib.X", "y": "Lib.Y"}, default="x")
        registry.register_slot("b", {"u": "Lib.U"}, default="u")
        self._run(registry)

        assert self._choices(registry) == {"a": "Lib.X", "b": "Lib.U"}
        assert self._choices(registry, ["build/slot/a=y"]) == {"a": "Lib.Y", "b": "Lib.U"}

    def test_nested_slot_composes_next_to_its_parent(self):
        registry = self._registry()
        registry.register_slot("unit.guidance", {"pn": "Lib.PN"})
        registry.register_slot("unit", {"simple": "Lib.Simple"}, default="simple")
        self._run(registry)

        assert self._choices(registry) == {"unit": "Lib.Simple"}
        assert list(self._choices(registry, ["build/slot/guidance=pn"]).items()) == [
            ("unit", "Lib.Simple"),
            ("unit.guidance", "Lib.PN"),
        ]

    def test_slot_name_defaults_to_the_lower_cased_last_segment(self):
        registry = self._registry()

        assert registry.register_slot("unit.Guidance", {"pn": "Lib.PN"}) == "build/slot/guidance"
        assert registry.register_slot("unit.other", {"pn": "Lib.PN"}, name="law") == "build/slot/law"

    def test_slot_name_clash_raises_and_registers_nothing(self):
        registry = self._registry()
        registry.register_slot("b.law", {"x": "Lib.X"}, default="x")
        registry.register_group_name("build/slot/law2")
        clashing = [
            ("c.law", {"other1": "Lib.O"}),
            ("a.Law", {"other2": "Lib.O"}),
        ]
        for path, options in clashing:
            with pytest.raises(ValueError, match="build/slot/law"):
                registry.register_slot(path, options)
        with pytest.raises(ValueError, match="build/slot/law2"):
            registry.register_slot("a.law2", {"other3": "Lib.O"})
        self._run(registry)

        assert self._choices(registry) == {"b.law": "Lib.X"}
        for group, option in (("law", "other1"), ("law", "other2"), ("law2", "other3")):
            with pytest.raises(ConfigCompositionException):
                self._choices(registry, [f"build/slot/{group}={option}"])

    def test_slot_path_is_stripped_before_it_is_stored(self):
        registry = self._registry()
        registry.register_slot(" g", {"a": "L.A"}, default="a")
        self._run(registry, class_choices={"g": "L.Mine"})

        assert self._choices(registry) == {"g": "L.Mine"}

    def test_group_registered_after_a_slot_cannot_reuse_its_group(self):
        registry = self._registry()
        registry.register_slot("b.law", {"x": "Lib.X"}, default="x")

        with pytest.raises(ValueError, match="build/slot/law"):
            registry.register_group_name("build/slot/law")
        with pytest.raises(ValueError, match="build/slot/law"):
            registry.register_group_option("build/slot/law", "other", {"k": 1})
        self._run(registry)
        assert self._choices(registry) == {"b.law": "Lib.X"}

    def test_register_slot_rejects_a_default_outside_the_options(self):
        registry = self._registry()

        with pytest.raises(ValueError, match="default option.*pp"):
            registry.register_slot("guidance", {"pn": "Lib.PN"}, default="pp")

        registry.register_slot("guidance", {"pn": "Lib.PN"}, default="pn")
        self._run(registry)
        assert self._choices(registry) == {"guidance": "Lib.PN"}

    def test_register_slot_rejects_empty_options_and_registers_nothing(self):
        registry = self._registry()

        with pytest.raises(ValueError, match="at least one option"):
            registry.register_slot("guidance", {})

        assert registry.register_slot("guidance", {"pn": "Lib.PN"}) == "build/slot/guidance"

    def test_register_slot_rejects_a_name_that_is_not_a_group_name(self):
        registry = self._registry()

        with pytest.raises(ValueError, match="name="):
            registry.register_slot("'My Slot'", {"pn": "Lib.PN"})
        assert registry.register_slot("'My Slot'", {"pn": "Lib.PN"}, name="my_slot") == "build/slot/my_slot"

    def test_slot_defaults_follow_every_other_group_with_parents_first(self):
        registry = self._registry()
        registry.register_group_options(
            "settings/parameters", {"p": KinematicVehicle(state_0=State())}, default="p"
        )
        registry.register_slot("unit.guidance", {"pn": "Lib.PN"}, default="pn")
        registry.register_slot("unit", {"simple": "Lib.Simple"}, default="simple")
        registry.register_slot("engine", {"v8": "Lib.V8"}, default="v8")
        run = self._run(registry)

        defaults = _run_config_defaults(run)
        assert defaults is not None
        groups = [next(iter(entry)) for entry in defaults if isinstance(entry, dict)]
        slots = [g for g in groups if g.startswith("build/slot/")]
        assert slots.index("build/slot/unit") < slots.index("build/slot/guidance")
        assert groups.index("settings/parameters") < groups.index(slots[0])

    def test_experiment_selections_take_slot_groups(self):
        registry = self._registry()
        registry.register_slot("guidance", {"pn": "Lib.PN", "pp": "Lib.PP"}, default="pn")
        run = self._run(registry)
        registry.register_experiment(name="pp", base_run_config=run, selections={"build/slot/guidance": "pp"})
        registry.register_experiment(name="none", base_run_config=run, selections={"build/slot/guidance": None})

        assert dict(registry.compose_experiment("pp").build.class_choices) == {"guidance": "Lib.PP"}
        assert dict(registry.compose_experiment("none").build.class_choices) == {}
        assert self._choices(registry) == {"guidance": "Lib.PN"}

    def test_slots_survive_add_to_hydra_store(self):
        registry = self._registry()
        registry.register_slot("guidance", {"pn": "Lib.PN", "pp": "Lib.PP"}, default="pn")
        self._run(registry)
        registry.add_to_hydra_store()

        with initialize(version_base=None, config_path=None):
            cfg = compose("m", overrides=["build/slot/guidance=pp"])

        assert dict(cfg.build.class_choices) == {"guidance": "Lib.PP"}


class TestCreateRunClassChoices:
    @pytest.fixture(autouse=True)
    def _reset_global_hydra(self):
        GlobalHydra.instance().clear()
        yield
        GlobalHydra.instance().clear()

    @staticmethod
    def _registry() -> HydraZenRegistry:
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_slot("guidance", {"pn": "Lib.PN", "pp": "Lib.PP"}, default="pn")
        registry.register_slot("unit", {"simple": "Lib.Simple"})
        return registry

    @staticmethod
    def _run(registry: HydraZenRegistry, name: str = "m", **kwargs):
        return registry.create_run(
            model_name="M", model_path=Path("M.mo"), include_experiment_group=True, name=name, **kwargs
        )

    @staticmethod
    def _choices(registry: HydraZenRegistry, name: str = "m", overrides: list[str] | None = None) -> dict:
        return dict(registry.compose(name, overrides).build.class_choices)

    def test_class_choices_fill_the_run_config(self):
        registry = self._registry()
        self._run(registry, class_choices={"x": "Lib.X"})

        assert self._choices(registry) == {"x": "Lib.X", "guidance": "Lib.PN"}

    def test_class_choices_beat_a_slot_default(self):
        registry = self._registry()
        self._run(registry, class_choices={"guidance": "Lib.Mine"})

        assert self._choices(registry) == {"guidance": "Lib.Mine"}

    def test_command_line_override_beats_class_choices(self):
        registry = self._registry()
        self._run(registry, class_choices={"guidance": "Lib.Mine"})

        assert self._choices(registry, overrides=["build/slot/guidance=pp"]) == {"guidance": "Lib.PP"}

    def test_fixing_a_path_drops_the_default_for_that_run_config_only(self):
        registry = self._registry()
        self._run(registry, class_choices={"guidance": "Lib.Mine"})
        self._run(registry, name="other")

        assert self._choices(registry, "other") == {"guidance": "Lib.PN"}
        assert registry._hydra_defaults["build/slot/guidance"] == "pn"

    def test_selection_none_drops_a_slot_default_for_one_run_config(self):
        registry = self._registry()
        self._run(registry, selections={"build/slot/guidance": None})
        self._run(registry, name="other")

        assert self._choices(registry) == {}
        assert self._choices(registry, "other") == {"guidance": "Lib.PN"}

    def test_explicit_selection_wins_over_the_class_choices_drop(self):
        registry = self._registry()
        self._run(
            registry, class_choices={"guidance": "Lib.Mine"}, selections={"build/slot/guidance": "pp"}
        )

        assert self._choices(registry) == {"guidance": "Lib.PP"}

    def test_class_choices_without_a_slot_or_default_are_harmless(self):
        registry = self._registry()
        choices = {"other": "Lib.Other", "unit": "Lib.Mine"}
        selections: dict[str, str | None] = {}
        self._run(registry, class_choices=choices, selections=selections)

        assert self._choices(registry) == {"other": "Lib.Other", "unit": "Lib.Mine", "guidance": "Lib.PN"}
        assert choices == {"other": "Lib.Other", "unit": "Lib.Mine"}
        assert selections == {}

    def test_plus_plus_override_sets_a_class_choice_without_a_slot(self):
        registry = self._registry()
        self._run(registry)

        choices = self._choices(registry, overrides=["++build.class_choices={other:Lib.Other}"])

        assert choices == {"other": "Lib.Other", "guidance": "Lib.PN"}

    def test_fixed_path_drops_only_its_slot_default_and_parents_stay_first(self):
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_slot("a.b", {"y": "Lib.Y"}, default="y")
        registry.register_slot("a", {"x": "Lib.X"}, default="x")
        run = self._run(registry, class_choices={"a.b": "Lib.Mine"})

        def slot_defaults(config) -> list[tuple[str, str | None]]:
            defaults = _run_config_defaults(config)
            assert defaults is not None
            return [
                next(iter(entry.items()))
                for entry in defaults
                if isinstance(entry, dict) and next(iter(entry)).startswith("build/slot/")
            ]

        assert slot_defaults(run) == [("build/slot/a", "x"), ("build/slot/b", None)]
        assert self._choices(registry) == {"a": "Lib.X", "a.b": "Lib.Mine"}

        registry.create_run(
            model_name="M", model_path=Path("M.mo"), include_experiment_group=True, name="free"
        )
        assert slot_defaults(registry.get_run_config("free")) == [("build/slot/a", "x"), ("build/slot/b", "y")]


@dataclasses.dataclass
class Params:
    k: float = 1.0
    vehicle: Any = dataclasses.field(default_factory=dict)
    unit: Any = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class LagParams:
    tau: float = 0.5


@dataclasses.dataclass
class UnitParams:
    guidance: Any = dataclasses.field(default_factory=dict)
    gain: float = 1.0


class TestSlotOptionParameters:
    @pytest.fixture(autouse=True)
    def _reset_global_hydra(self):
        GlobalHydra.instance().clear()
        yield
        GlobalHydra.instance().clear()

    @staticmethod
    def _registry() -> HydraZenRegistry:
        registry = HydraZenRegistry(store=hydra_zen.ZenStore())
        registry.register_group_options("settings/parameters", {"default": Params()}, default="default")
        return registry

    @staticmethod
    def _run(registry: HydraZenRegistry, **kwargs):
        return registry.create_run(
            model_name="M", model_path=Path("M.mo"), include_experiment_group=True, name="m", **kwargs
        )

    @staticmethod
    def _vehicle(registry: HydraZenRegistry, default: str | None = None) -> None:
        registry.register_slot(
            "vehicle", {"kin": "Lib.Kin", "lag": SlotOption("Lib.Lag", LagParams())}, default=default
        )

    def test_a_plain_option_leaves_the_parameters_alone(self):
        for option in ("Lib.Kin", SlotOption("Lib.Kin")):
            registry = self._registry()
            registry.register_slot("vehicle", {"kin": option}, default="kin")
            self._run(registry)
            cfg = registry.compose("m", [])

            assert dict(cfg.build.class_choices) == {"vehicle": "Lib.Kin"}
            assert dict(cfg.settings.parameters.vehicle) == {}

    def test_an_option_with_parameters_fills_both_places(self):
        registry = self._registry()
        self._vehicle(registry, default="kin")
        self._run(registry)
        cfg = registry.compose("m", ["build/slot/vehicle=lag"])

        assert dict(cfg.build.class_choices) == {"vehicle": "Lib.Lag"}
        assert dict(cfg.settings.parameters.vehicle) == {"tau": 0.5}
        assert cfg.settings.parameters.k == 1.0

    def test_a_parameter_of_the_option_overrides_without_plus(self):
        registry = self._registry()
        self._vehicle(registry, default="lag")
        self._run(registry)
        cfg = registry.compose("m", ["settings.parameters.vehicle.tau=2.0"])

        assert cfg.settings.parameters.vehicle.tau == 2.0

    @pytest.mark.parametrize("override", ["settings.parameters.vehicle.tau=abc", "settings.parameters.vehicle.bad=1"])
    def test_a_wrong_type_or_an_unknown_key_fails_at_composition(self, override: str):
        registry = self._registry()
        self._vehicle(registry, default="lag")
        self._run(registry)

        with pytest.raises(ConfigCompositionException):
            registry.compose("m", [override])

    def test_dropping_the_slot_drops_its_parameters(self):
        registry = self._registry()
        self._vehicle(registry, default="lag")
        self._run(registry)
        cfg = registry.compose("m", ["~build/slot/vehicle"])
        assert dict(cfg.build.class_choices) == {}
        assert dict(cfg.settings.parameters.vehicle) == {}

        registry.create_run(
            model_name="M",
            model_path=Path("M.mo"),
            include_experiment_group=True,
            name="m2",
            class_choices={"vehicle": "Lib.Mine"},
        )
        cfg = registry.compose("m2", [])
        assert dict(cfg.build.class_choices) == {"vehicle": "Lib.Mine"}
        assert dict(cfg.settings.parameters.vehicle) == {}

    @pytest.mark.parametrize("nested_first", [True, False])
    def test_a_nested_option_composes_inside_the_parent_option(self, nested_first: bool):
        registry = self._registry()

        def parent() -> None:
            registry.register_slot("unit", {"u": SlotOption("Lib.U", UnitParams())})

        def nested() -> None:
            registry.register_slot("unit.guidance", {"l": SlotOption("Lib.L", LagParams())}, name="guidance")

        for register in (nested, parent) if nested_first else (parent, nested):
            register()
        self._run(registry)
        cfg = registry.compose("m", ["build/slot/unit=u", "build/slot/guidance=l"])

        assert dict(cfg.build.class_choices) == {"unit": "Lib.U", "unit.guidance": "Lib.L"}
        assert OmegaConf.to_container(cfg.settings.parameters.unit) == {"guidance": {"tau": 0.5}, "gain": 1.0}

        cfg = registry.compose(
            "m",
            [
                "build/slot/unit=u",
                "build/slot/guidance=l",
                "settings.parameters.unit.guidance.tau=3.0",
                "settings.parameters.unit.gain=2.0",
            ],
        )
        assert cfg.settings.parameters.unit.guidance.tau == 3.0
        assert cfg.settings.parameters.unit.gain == 2.0

    def test_an_experiment_that_overrides_the_parameters_keeps_the_slot_parameters(self):
        registry = self._registry()
        self._vehicle(registry)
        run = self._run(registry)
        registry.register_experiment(
            name="e",
            base_run_config=run,
            overrides={"settings/parameters": Params(k=5.0)},
            selections={"build/slot/vehicle": "lag"},
        )
        cfg = registry.compose_experiment("e")

        assert cfg.settings.parameters.k == 5.0
        assert cfg.settings.parameters.vehicle.tau == 0.5
        assert dict(cfg.build.class_choices) == {"vehicle": "Lib.Lag"}

    def test_an_option_with_parameters_survives_add_to_hydra_store(self):
        registry = self._registry()
        self._vehicle(registry)
        self._run(registry)
        registry.add_to_hydra_store()

        with initialize(version_base=None, config_path=None):
            cfg = compose("m", overrides=["build/slot/vehicle=lag"])

        assert dict(cfg.build.class_choices) == {"vehicle": "Lib.Lag"}
        assert dict(cfg.settings.parameters.vehicle) == {"tau": 0.5}

    @pytest.mark.parametrize("parameters", [LagParams, {"tau": 1}])
    def test_parameters_must_be_a_dataclass_instance(self, parameters: Any):
        registry = self._registry()

        with pytest.raises(ValueError, match="lag"):
            registry.register_slot("vehicle", {"lag": SlotOption("Lib.Lag", parameters)})

        registry.register_slot("vehicle", {"lag": SlotOption("Lib.Lag", LagParams())})


@dataclasses.dataclass
class _NoVehicle:
    k: float = 1.0


@dataclasses.dataclass
class TypedParams:
    vehicle: float = 0.0


@dataclasses.dataclass
class NoGuidanceUnit:
    gain: float = 1.0


def _enter(registry: HydraZenRegistry, entry: str) -> None:
    if entry == "activated":
        with registry.activated():
            pass
    else:
        registry.add_to_hydra_store(overwrite_ok=True)


@pytest.mark.parametrize("entry", ["activated", "add_to_hydra_store"])
class TestSlotParameterCheck:
    @pytest.fixture(autouse=True)
    def _reset_global_hydra(self):
        GlobalHydra.instance().clear()
        yield
        GlobalHydra.instance().clear()

    @staticmethod
    def _registry() -> HydraZenRegistry:
        return HydraZenRegistry(store=hydra_zen.ZenStore())

    @staticmethod
    def _slot(registry: HydraZenRegistry, path: str = "vehicle", **kwargs: Any) -> None:
        registry.register_slot(path, {"lag": SlotOption("Lib.Lag", LagParams())}, **kwargs)

    @staticmethod
    def _run(registry: HydraZenRegistry, settings: Any = None) -> None:
        registry.create_run(
            model_name="M", model_path=Path("M.mo"), include_experiment_group=True, name="m", settings=settings
        )

    @pytest.mark.parametrize("parameters", [_NoVehicle, TypedParams, None])
    def test_no_parameter_dataclass_declares_the_field(self, entry: str, parameters: Any):
        registry = self._registry()
        if parameters is not None:
            registry.register_group_options("settings/parameters", {"default": parameters()})
        self._slot(registry)

        with pytest.raises(ValueError, match=r"build/slot/vehicle.*lag.*settings\.parameters\.vehicle"):
            _enter(registry, entry)

    def test_any_field_in_a_settings_parameters_option_passes(self, entry: str):
        registry = self._registry()
        registry.register_group_options("settings/parameters", {"default": Params()})
        self._slot(registry)
        _enter(registry, entry)

        registry = self._registry()
        registry.register_group_options("settings/parameters", {"a": TypedParams(), "b": Params()})
        self._slot(registry)
        _enter(registry, entry)

    def test_any_field_in_the_parameters_of_a_settings_option_passes(self, entry: str):
        registry = self._registry()
        registry.register_group_options(
            "settings", {"default": session_config.RunSettings(parameters=Params())}
        )
        self._slot(registry)
        _enter(registry, entry)

        registry = self._registry()
        registry.register_group_options(
            "settings", {"default": session_config.RunSettings(parameters=MISSING)}
        )
        self._slot(registry)
        with pytest.raises(ValueError, match="vehicle"):
            _enter(registry, entry)

    def test_any_field_in_the_parameters_of_a_run_config_passes(self, entry: str):
        registry = self._registry()
        self._slot(registry)
        self._run(registry, session_config.RunSettings(parameters=Params()))
        _enter(registry, entry)

    @pytest.mark.parametrize("parameters, raises", [(Params, False), (TypedParams, True)])
    def test_a_run_config_with_a_settings_type_counts(self, entry: str, parameters: Any, raises: bool):
        factory = parameters

        @dataclasses.dataclass
        class TypeSettings(session_config.RunSettings):
            parameters: Any = dataclasses.field(default_factory=factory)

        registry = self._registry()
        self._slot(registry)
        registry.build_run_config(
            base=session_config.SimulationRun,
            build=session_config.Build(model_path=Path("M.mo"), model_name="M"),
            settings=TypeSettings,
            name="m",
        )
        if raises:
            with pytest.raises(ValueError, match="vehicle"):
                _enter(registry, entry)
        else:
            _enter(registry, entry)

    @pytest.mark.parametrize("parameters, raises", [(Params(), False), (TypedParams(), True)])
    def test_the_check_does_not_depend_on_the_registration_order(
        self, entry: str, parameters: Any, raises: bool
    ):
        def build(order: str) -> HydraZenRegistry:
            registry = self._registry()
            steps = {
                "slot": lambda: self._slot(registry),
                "group": lambda: registry.register_group_options("settings/parameters", {"d": parameters}),
                "run": lambda: self._run(registry, session_config.RunSettings(parameters=parameters)),
            }
            for step in order.split(","):
                steps[step]()
            return registry

        for order in ("slot,group", "group,slot"):
            registry = build(order)
            if raises:
                with pytest.raises(ValueError, match="vehicle"):
                    _enter(registry, entry)
            else:
                _enter(registry, entry)
            GlobalHydra.instance().clear()

        for order in ("run,slot", "slot,run"):
            registry = self._registry()
            if order == "run,slot":
                self._run(registry, session_config.RunSettings(parameters=parameters))
                self._slot(registry)
            else:
                self._slot(registry)
                self._run(registry, session_config.RunSettings(parameters=parameters))
            if raises:
                with pytest.raises(ValueError, match="vehicle"):
                    _enter(registry, entry)
            else:
                _enter(registry, entry)
            GlobalHydra.instance().clear()

    def test_an_any_field_behind_typed_nested_dataclasses_passes(self, entry: str):
        registry = self._registry()
        registry.register_group_options("settings/parameters", {"default": _TypedUnitParams()})
        self._slot(registry, "unit.guidance")
        _enter(registry, entry)

    def test_a_nested_slot_needs_the_parent_option_to_declare_its_field(self, entry: str):
        def build(unit: str | SlotOption) -> HydraZenRegistry:
            registry = self._registry()
            registry.register_group_options("settings/parameters", {"default": Params()})
            registry.register_slot("unit", {"u": unit})
            registry.register_slot("unit.guidance", {"lag": SlotOption("Lib.L", LagParams())}, name="guidance")
            return registry

        _enter(build(SlotOption("Lib.U", UnitParams())), entry)
        GlobalHydra.instance().clear()

        for unit in ("Lib.U", SlotOption("Lib.U", NoGuidanceUnit())):
            with pytest.raises(
                ValueError, match=r"build/slot/guidance.*settings\.parameters\.unit\.guidance"
            ):
                _enter(build(unit), entry)

    def test_plain_options_need_no_field(self, entry: str):
        registry = self._registry()
        registry.register_slot("vehicle", {"kin": "Lib.Kin", "lag": SlotOption("Lib.Lag")})
        _enter(registry, entry)

    def test_every_offending_option_is_reported(self, entry: str):
        registry = self._registry()
        registry.register_slot("vehicle", {"lag": SlotOption("Lib.Lag", LagParams())})
        registry.register_slot("drive", {"gear": SlotOption("Lib.Gear", LagParams())})

        with pytest.raises(ValueError) as error:
            _enter(registry, entry)

        message = str(error.value)
        assert "build/slot/vehicle: option 'lag'" in message
        assert "build/slot/drive: option 'gear'" in message

    def test_an_experiment_override_of_the_parameters_counts_as_a_source(self, entry: str):
        registry = self._registry()
        self._slot(registry)
        self._run(registry)
        registry.register_experiment(
            name="e", base_run_config=registry.get_run_config("m"), overrides={"settings/parameters": Params()}
        )
        _enter(registry, entry)

    def test_a_registry_without_parameter_options_builds_no_parameter_types(
        self, entry: str, monkeypatch: pytest.MonkeyPatch
    ):
        def fail(self: HydraZenRegistry) -> list[type]:
            raise AssertionError("the parameter sources were evaluated")

        monkeypatch.setattr(HydraZenRegistry, "_parameter_types", fail)
        registry = self._registry()
        registry.register_slot("vehicle", {"kin": "Lib.Kin", "lag": SlotOption("Lib.Lag")})
        _enter(registry, entry)

    def test_a_settings_option_whose_parameters_factory_fails_is_skipped(
        self, entry: str, monkeypatch: pytest.MonkeyPatch
    ):
        registry = self._registry()
        registry.register_group_options("settings/parameters", {"default": Params()})
        registry.register_group_options("settings", {"broken": _BrokenSettings})
        self._slot(registry)
        monkeypatch.setattr(sys.modules[__name__], "_factory_fails", True)
        registry._check_slot_parameters()

    def test_a_failed_activation_changes_nothing(self, entry: str):
        registry = self._registry()
        self._slot(registry)
        with pytest.raises(ValueError):
            _enter(registry, entry)
        assert "build" not in ConfigStore.instance().repo

        registry.register_group_options("settings/parameters", {"default": Params()}, default="default")
        _enter(registry, entry)


_factory_fails = False


def _fail() -> Any:
    if _factory_fails:
        raise RuntimeError("no parameters")
    return {}


@dataclasses.dataclass
class _BrokenSettings(session_config.RunSettings):
    parameters: Any = dataclasses.field(default_factory=_fail)


@dataclasses.dataclass
class _TypedUnitParams:
    unit: UnitParams = dataclasses.field(default_factory=UnitParams)
