"""Minimal Hydra app (hydra-core 1.3.8, hydra-zen 0.17.2) shaped like an mtools run config.

`build.class_choices` is a flat `dict[str, str]` keyed by Modelica paths; `build.slots` is the
nested alternative (`dict[str, Any]`). Config groups fill entries of both. Prints the composed
`build` node. Driven by run_overrides.py; can also be run by hand:
    uv run python docs/research/2026-12-12-hydra-path-keys/app.py 'build.class_choices={a.b:X}'
"""

import dataclasses
from typing import Any

import hydra
import hydra_zen
from omegaconf import OmegaConf

GUIDANCE = "processing_unit.guidance"
NAVIGATION = "processing_unit.navigation"


@dataclasses.dataclass
class Build:
    model_name: str = "flight_physics.Vehicle"
    class_choices: dict[str, str] = dataclasses.field(default_factory=dict)
    slots: dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class SimulationRun:
    build: Build = dataclasses.field(default_factory=Build)


store = hydra_zen.ZenStore()

# Flat representation: two groups, same package, each fills one entry.
guidance = store(group="choice/guidance", package="build.class_choices")
guidance({GUIDANCE: "flight_physics.gnc.guidance.GuidancePN"}, name="pn")
guidance({GUIDANCE: "flight_physics.gnc.guidance.GuidancePure"}, name="pure")
navigation = store(group="choice/navigation", package="build.class_choices")
navigation({NAVIGATION: "flight_physics.gnc.navigation.EKF"}, name="ekf")
navigation({NAVIGATION: "flight_physics.gnc.navigation.UKF"}, name="ukf")
# A third group that fills the same entry as choice/guidance (conflict test).
store(group="choice/guidance_alt", package="build.class_choices")(
    {GUIDANCE: "flight_physics.gnc.guidance.GuidanceAlt"}, name="alt"
)

# A group whose name is the slot's Modelica path (tests whether the override grammar accepts it).
store(group="slotpath/processing_unit.guidance", package="build.class_choices")(
    {GUIDANCE: "flight_physics.gnc.guidance.GuidancePure"}, name="pure"
)

# Nested representation: package at the slot's parent, option fills the leaf.
store(group="slot/guidance", package="build.slots.processing_unit")(
    {"guidance": "flight_physics.gnc.guidance.GuidancePN"}, name="pn"
)
store(group="slot/guidance", package="build.slots.processing_unit")(
    {"guidance": "flight_physics.gnc.guidance.GuidancePure"}, name="pure"
)
store(group="slot/navigation", package="build.slots")(
    {"processing_unit": {"navigation": "flight_physics.gnc.navigation.EKF"}}, name="ekf"
)

Run = hydra_zen.make_config(
    bases=(SimulationRun,),
    hydra_defaults=[
        "_self_",
        {"choice/guidance": "pn"},
        {"choice/navigation": "ekf"},
        {"slot/guidance": "pn"},
        {"slot/navigation": "ekf"},
    ],
)
store(Run, name="run")


@hydra.main(config_name="run", config_path=None, version_base=None)
def main(cfg) -> None:
    from hydra.core.hydra_config import HydraConfig

    job = HydraConfig.get().job
    print(f"--- job {job.get('num', '-')} override_dirname={job.override_dirname!r}")
    print("struct(build.class_choices) =", OmegaConf.is_struct(cfg.build.class_choices))
    print("class_choices =", OmegaConf.to_container(cfg.build.class_choices))
    print("slots =", OmegaConf.to_container(cfg.build.slots))
    try:  # as mtools does in src/mtools/internal/run_config.py
        run = hydra_zen.instantiate(cfg, _convert_="object")
        print("instantiate ->", type(run.build).__name__, "class_choices:", run.build.class_choices, "slots:", run.build.slots)
    except Exception as exc:  # noqa: BLE001
        print("instantiate ->", type(exc).__name__, str(exc).splitlines()[0])


if __name__ == "__main__":
    store.add_to_hydra_store()
    main()
