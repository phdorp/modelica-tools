from typing import ClassVar

import numpy as np
import pytest
from kinematic_vehicle.kinematic_vehicle import registry as kinematic_registry

from mtools.testing import (Experiment, Experiments, ExperimentSweep, Repeated,
                            SweepValue, experiment_parameters,
                            replace_parameters)


@pytest.fixture(scope="module")
def registry():
    return kinematic_registry


class TestStandstill(Experiment):

    name = "standstill"

    def test_position_unchanged(self):
        np.testing.assert_array_less(self.results["vehicle.px"].abs(), self.eps, "px should remain ~0.0")
        np.testing.assert_array_less(self.results["vehicle.py"].abs(), self.eps, "py should remain ~0.0")
        np.testing.assert_array_less(
            self.results["vehicle.theta"].abs(), self.eps, "theta should remain ~0.0"
        )

    def test_protected_columns_hidden_by_default(self):
        for column in ("vehicle.px_dot", "vehicle.py_dot", "vehicle.theta_dot"):
            assert column not in self.results.columns


class TestStraightDriving(ExperimentSweep):

    name = "straight_driving"
    # `v_norm` demonstrates int sweep values.
    sweep_params: ClassVar[dict[str, list[SweepValue]]] = {"v_norm": [5, 10]}

    def test_monotonic_forward_motion(self):
        for result in self.results.values():
            px_vals = result["vehicle.px"].to_numpy()
            assert np.all(np.diff(px_vals) >= -self.eps), "px should increase monotonically"

    def test_final_position_matches_velocity(self):
        for result in self.results.values():
            px0 = result["vehicle.px"].iloc[0]
            expected_px = px0 + result["time"].iloc[-1] * result["der(vehicle.px)"].iloc[-1]
            np.testing.assert_allclose(result["vehicle.px"].iloc[-1], expected_px)

    def test_no_lateral_drift(self):
        for result in self.results.values():
            py0 = result["vehicle.py"].iloc[0]
            np.testing.assert_array_less(
                (result["vehicle.py"] - py0).abs(),
                self.eps,
                f"py should remain near {py0} with zero steering",
            )

    def test_heading_unchanged(self):
        for result in self.results.values():
            np.testing.assert_array_less(
                result["vehicle.theta"].abs(), self.eps, "theta should remain near 0.0 with zero steering"
            )

    def test_constant_speed(self):
        for result in self.results.values():
            vel = np.sqrt(result["der(vehicle.px)"] ** 2 + result["der(vehicle.py)"] ** 2)
            np.testing.assert_allclose(vel, vel[0])


class TestTurnLeft(ExperimentSweep):

    name = "turn_left"
    sweep_params: ClassVar[dict[str, list[SweepValue]]] = {
        "phi": [np.deg2rad(0.1), np.deg2rad(0.5), np.deg2rad(1.0)]
    }

    def test_monotonic_heading_rotation(self):
        for result in self.results.values():
            theta_vals = result["vehicle.theta"].to_numpy()
            assert np.all(np.diff(theta_vals) >= -self.eps), "theta should increase for left turn"

    def test_final_position_first_quadrant(self):
        for result in self.results.values():
            final_px = result["vehicle.px"].iloc[-1]
            final_py = result["vehicle.py"].iloc[-1]
            assert final_px > 0, f"final px should be positive, got {final_px}"
            assert final_py > 0, f"final py should be positive, got {final_py}"

    def test_no_singular_heading(self):
        for result in self.results.values():
            final_theta = abs(result["vehicle.theta"].iloc[-1])
            assert final_theta < np.pi / 2, f"final heading |theta| should be < pi/2, got {final_theta}"


class TestWheelbase(ExperimentSweep):

    name = "turn_left"
    sweep_params: ClassVar[dict[str, list[SweepValue]]] = {"wheelbase": [2.0, 4.0]}

    def test_longer_wheelbase_turns_slower(self):
        short = self.results[(2.0,)]
        long = self.results[(4.0,)]
        assert abs(long["vehicle.theta"].iloc[-1]) < abs(short["vehicle.theta"].iloc[-1])


class TestVelocityIncrease(Experiments):

    name: list[str] = ["standstill", "straight_driving"]  # noqa: RUF012 - shared immutable test config

    def test_monotonic_speed_increase(self):
        standstill = self.results["standstill"]
        straight_driving = self.results["straight_driving"]
        assert np.all(
            straight_driving["der(vehicle.px)"].to_numpy()
            - standstill["der(vehicle.px)"].to_numpy()
            >= -self.eps
        ), "speed should increase monotonically"


class TestProtectedOutput(Experiment):

    name = "protected_output"

    def test_protected_columns_present(self):
        for column in ("vehicle.px_dot", "vehicle.py_dot", "vehicle.theta_dot"):
            assert column in self.results.columns

    def test_protected_derivatives_match_state_derivatives(self):
        for name, state in (("px", "vehicle.px"), ("py", "vehicle.py"), ("theta", "vehicle.theta")):
            np.testing.assert_allclose(self.results[f"vehicle.{name}_dot"], self.results[f"der({state})"])


class TestTurnLeftRepeat(Repeated, Experiment):
    """A second run with a fresh build reproduces the first one bit for bit."""

    name = "turn_left"

    def test_outputs_identical(self):
        self.assert_matches_repeat()


def test_example_builds_and_solves_with_cpp_target():
    config = kinematic_registry.compose("default")

    assert config.build.model_name == "kinematic_vehicle.WrapperKinematicVehicle"
    assert config.build.target == "Cpp"
    assert "--simCodeTarget" not in config.build.omc_flags
    assert config.settings.parameters.v_norm == 10.0
    assert config.settings.parameters.phi == 0.0
    assert config.settings.parameters.wheelbase == 2.0
    assert config.settings.solver == "dassl"
    assert config.settings.stop_time == 10.0


def test_protected_output_experiment_leaves_the_solver_to_the_run():
    # Unset, so the native run takes its dassl default (the model has no solver annotation)
    # and an FMU run takes CVode.
    config = kinematic_registry.compose_experiment("protected_output")

    assert config.settings.solver is None
    assert config.settings.emit_protected is True
    assert config.settings.parameters.v_norm == 10.0


def test_parameter_override_path():
    config = kinematic_registry.compose("default", overrides=["settings.parameters.phi=0.1", "settings.stop_time=2"])

    assert config.settings.parameters.phi == 0.1
    assert config.settings.stop_time == 2.0


class TestVehicleSlotSweep(ExperimentSweep):
    name = "turn_left"
    sweep_slots: ClassVar[dict[str, list[str]]] = {"vehicle": ["kinematic", "steering_lag"]}

    def test_steering_lag_delays_heading(self):
        instant = self.results[("kinematic",)]["vehicle.theta"].iloc[-1]
        lagged = self.results[("steering_lag",)]["vehicle.theta"].iloc[-1]
        assert 0 < lagged < instant


class TestSteeringLagParameterSweep(ExperimentSweep):
    name = "turn_left"
    sweep_slots: ClassVar[dict[str, list[str]]] = {"vehicle": ["steering_lag"]}
    sweep_params: ClassVar[dict[str, list[SweepValue]]] = {"vehicle.tau": [0.5, 2.0]}

    def test_parameters_of_a_case_follow_from_its_result_key(self, registry):
        key = ("steering_lag", 2.0)
        slots = dict(zip(self.sweep_slots, key))
        params = experiment_parameters(registry, self.name, slots=slots)
        values = key[len(slots):]
        case = replace_parameters(params, dict(zip(self.sweep_params, values, strict=True)))
        assert case.vehicle.tau == 2.0

    def test_longer_lag_turns_more_slowly(self):
        fast = self.results[("steering_lag", 0.5)]["vehicle.theta"].iloc[-1]
        slow = self.results[("steering_lag", 2.0)]["vehicle.theta"].iloc[-1]
        assert 0 < slow < fast
