import dataclasses
from functools import partial
from pathlib import Path
from typing import Sequence

import hydra_zen
import pytest
from hydra import compose, initialize
from hydra.core.global_hydra import GlobalHydra
from hydra_zen import MISSING
from omegaconf import OmegaConf

import mtools.session_config as session_config
from mtools.hydra_registry import ExperimentSpec, HydraZenRegistry, RunConfig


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
