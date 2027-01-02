"""Compose a drive for inspection, without sending preview fields to OpenModelica."""

from dataclasses import dataclass, field

from hydra_zen import MISSING
from kinematic_vehicle.kinematic_vehicle import MODEL_NAME, MODEL_PATH

from mtools.hydra_registry import HydraZenRegistry
from mtools.session_config import RunSettings


@dataclass
class Drive:
    speed_m_s: float = 10.0
    duration_s: float = 10.0
    distance_m: float = field(init=False)

    def __post_init__(self) -> None:
        self.distance_m = self.speed_m_s * self.duration_s


@dataclass
class Turn(Drive):
    steering_rad: float = 0.1


@dataclass
class PreviewParameters:
    drive: Drive = field(default_factory=Drive)


@dataclass
class PreviewSettings(RunSettings):
    parameters: PreviewParameters = MISSING
    track_length_m: float = 200.0

    def __post_init__(self) -> None:
        if self.parameters.drive.distance_m > self.track_length_m:
            raise ValueError("drive exceeds the track length")


registry = HydraZenRegistry()
registry.register_group_option("settings", "checked", PreviewSettings, default=True)
registry.register_group_option("settings/parameters", "preview", PreviewParameters, default=True)
registry.register_group_options(
    "settings/parameters/drive",
    {"slow": Drive(speed_m_s=5.0), "turn": Turn()},
)
registry.create_run(
    name="preview",
    model_name=MODEL_NAME,
    model_path=MODEL_PATH,
    selections={"settings/parameters/drive": None},
)
