"""Preview a drive through the command line and the example registry."""

import subprocess
import sys
from pathlib import Path

import hydra_zen
import pytest
from hydra.errors import InstantiationException
from kinematic_vehicle.drive import Drive, registry


@pytest.mark.parametrize(
    ("overrides", "distance"),
    [
        pytest.param([], 100.0, id="factory"),
        pytest.param(["settings/parameters/drive=slow"], 50.0, id="plain-option"),
        pytest.param(["settings.parameters.drive.duration_s=20"], 200.0, id="exact-track-length"),
    ],
)
def test_preview_composes_a_plain_drive(overrides, distance):
    config = registry.compose("preview", overrides=overrides)
    drive = hydra_zen.instantiate(config.settings).parameters.drive

    assert type(drive) is Drive
    assert drive.distance_m == distance


def test_preview_prints_the_turn_distance_after_a_speed_override(tmp_path: Path):
    result = subprocess.run(
        [
            sys.executable, "-m", "kinematic_vehicle.preview", f"hydra.run.dir={tmp_path}",
            "settings/parameters/drive=turn", "settings.parameters.drive.speed_m_s=15",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    assert "Turn(" in result.stdout
    assert "distance_m=150.0" in result.stdout
    assert "steering_rad=0.1" in result.stdout


def test_settings_reject_a_drive_that_exceeds_the_track_after_overrides():
    config = registry.compose("preview", overrides=["settings.parameters.drive.speed_m_s=21"])

    with pytest.raises(InstantiationException, match="drive exceeds the track length"):
        hydra_zen.instantiate(config.settings)
