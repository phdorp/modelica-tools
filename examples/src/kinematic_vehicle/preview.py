"""Print the drive after Hydra applies the command-line overrides."""

import hydra
import hydra_zen
from kinematic_vehicle.drive import registry
from omegaconf import DictConfig


@hydra.main(config_name="preview", version_base=None, config_path=None)
def main(config: DictConfig) -> None:
    settings = hydra_zen.instantiate(config.settings)
    print(settings.parameters.drive)


if __name__ == "__main__":
    registry.add_to_hydra_store()
    main()
