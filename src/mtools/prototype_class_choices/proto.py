"""PROTOTYPE, throwaway: how a run config chooses the class for a slot.

Question (wayfinder ticket phdorp/modelica-tools#124): where do class choices live in the
run config, are values class names or short option names, how does a model author
register slot options, and how do users pick, override and sweep choices?

The shape under test:

* ``build.class_choices: dict[str, str]`` - slot path (relative to the model, dotted like
  an instance path) -> fully qualified class name. The composed config always holds the
  real class names; that is what the build (and its cache key) sees.
* ``registry.register_slot(path, {option: class_name}, default=..., name=...)`` - the model
  author names the options. Each slot is its own Hydra group ``build/slot/<name>`` whose options
  are one-entry dicts at package ``build.class_choices``, so groups fill separate entries.
* Command line: ``build/slot/guidance=pure_pursuit`` (registered option), ``~build/slot/guidance``
  (back to the model's own default class), ``'++build.class_choices={Tire:Pkg.C}'``
  (escape hatch for an unregistered slot or class).

Run:
    uv run python src/mtools/prototype_class_choices/proto.py walkthrough
    uv run python src/mtools/prototype_class_choices/proto.py build/slot/guidance=pure_pursuit   # any overrides
    uv run python src/mtools/prototype_class_choices/proto.py -m build/slot/guidance=pn,pure_pursuit build/slot/tire=linear,pacejka
"""

from __future__ import annotations

import dataclasses
import os
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import hydra
import hydra_zen
from hydra_zen import MISSING
from omegaconf import OmegaConf

import mtools.hydra_registry as hydra_registry
import mtools.session_config as session_config

HERE = Path(__file__).resolve().parent
LIB = HERE / "ProtoLib.mo"
SCRATCH = Path(tempfile.gettempdir()) / "PROTOTYPE_class_choices_wipe_me"


# --- the stub: the config field and the registry call ---------------------------------


@dataclasses.dataclass
class Build(session_config.Build):
    #: Slot path -> fully qualified class name. A slot path names a replaceable element
    #: of the model, dotted through chosen classes: ``processing_unit.guidance``.
    class_choices: dict[str, str] = dataclasses.field(default_factory=dict)


class Registry(hydra_registry.HydraZenRegistry):
    def register_slot(
        self, path: str, options: Mapping[str, str], *, default: str | None = None, name: str | None = None
    ) -> str:
        """Register the class options of one slot as group ``build/slot/<name>``.

        ``default=None`` leaves the slot to the model's own default class.
        """
        name = name or path.rsplit(".", 1)[-1].lower()
        group = f"{os.environ.get('PROTO_SLOT_PREFIX', 'build/slot')}/{name}"
        store = self._store(group=group, package="build.class_choices")
        for option, class_name in options.items():
            store({path: class_name}, name=option)
        # Prototype hack: the real registry allows one group per package (#123 findings).
        self._group_names[group] = f"build.class_choices.{name}"
        # Every slot is in the defaults list, ``null`` when it has no default, so
        # ``build/slot/<name>=x`` works without a leading ``+`` whether or not it has one.
        self._hydra_defaults[group] = default  # type: ignore[assignment]
        return group

    def create_run(self, *, class_choices: Mapping[str, str] | None = None, **kwargs: Any):  # type: ignore[override]
        # Same as the real create_run, but with the stub Build and a fixed composition.
        build = Build(
            model_path=kwargs.pop("model_path"),
            model_name=kwargs.pop("model_name"),
            target=kwargs.pop("target", "C"),
            class_choices=dict(class_choices or {}),
        )
        return self.build_run_config(
            base=session_config.SimulationRun,
            build=build,
            settings=kwargs.pop("settings", session_config.RunSettings(parameters=MISSING)),
            **kwargs,
        )


# --- what a model author writes --------------------------------------------------------


@dataclasses.dataclass
class Tire:
    mu: float = 1.0


@dataclasses.dataclass
class VehicleParameters:
    front: Tire = dataclasses.field(default_factory=Tire)
    rear: Tire = dataclasses.field(default_factory=Tire)


registry = Registry(store=hydra_zen.ZenStore())
registry.register_group_options("settings/parameters", {"default": VehicleParameters()}, default="default")
registry.register_group_options(
    "settings", {"default": session_config.RunSettings(parameters=MISSING, stop_time=1.0)}, default="default"
)
registry.register_slot(
    "processing_unit",
    {"simple": "ProtoLib.PU.Simple", "advanced": "ProtoLib.PU.Advanced"},
    default="advanced",
)
registry.register_slot(
    "processing_unit.guidance",  # a slot inside the class chosen for processing_unit
    {"pn": "ProtoLib.Guidance.PN", "pure_pursuit": "ProtoLib.Guidance.PurePursuit"},
    default="pn",
)
registry.register_slot("TireModel", {"linear": "ProtoLib.Tire.Linear", "pacejka": "ProtoLib.Tire.Pacejka"}, name="tire")
registry.register_slot("Medium", {"air": "ProtoLib.Media.Air", "water": "ProtoLib.Media.Water"})

run_default = registry.create_run(
    model_name="ProtoLib.Vehicle", model_path=LIB, include_experiment_group=True, name="default"
)
# A second run config with a fixed composition, e.g. a reference model for comparison.
registry.create_run(
    model_name="ProtoLib.Vehicle",
    model_path=LIB,
    class_choices={"TireModel": "ProtoLib.Tire.Pacejka"},
    include_experiment_group=True,
    name="pacejka_reference",
)
registry.register_experiment(
    name="tracking",
    base_run_config=run_default,
    selections={f"{os.environ.get('PROTO_SLOT_PREFIX', 'build/slot')}/guidance": "pure_pursuit", f"{os.environ.get('PROTO_SLOT_PREFIX', 'build/slot')}/tire": "pacejka"},
    overrides={"settings/parameters": VehicleParameters(front=Tire(mu=0.8))},
)


# --- what mtools would do with it (rendering only; the pipeline is a later ticket) -----

#: What OMC would tell mtools about each slot (getElements/isReplaceable); faked here.
SLOT_KINDS = {"Medium": "package", "processing_unit": "component", "TireModel": "model",
              "processing_unit.guidance": "component"}


def render_wrapper(model_name: str, choices: Mapping[str, str]) -> str:
    tree: dict[str, Any] = {}
    for path, class_name in sorted(choices.items()):
        node = tree
        parts = path.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {"class": None, "children": {}})["children"]
        node.setdefault(parts[-1], {"class": None, "children": {}})["class"] = class_name

    def mods(nodes: dict[str, Any], prefix: str) -> str:
        out = []
        for name, node in nodes.items():
            path = f"{prefix}{name}"
            inner = mods(node["children"], f"{path}.")
            inner = f"({inner})" if inner else ""
            kind = SLOT_KINDS.get(path, "component")
            if node["class"] is None:
                out.append(f"{name}{inner}")
            elif kind == "component":
                out.append(f"redeclare {node['class']} {name}{inner}")
            else:
                out.append(f"redeclare {kind} {name} = {node['class']}{inner}")
        return ", ".join(out)

    short = model_name.rsplit(".", 1)[-1]
    body = mods(tree, "")
    return f"model {short}__composed\n  extends {model_name}({body});\nend {short}__composed;"


def omc_check(wrapper: str) -> str:
    SCRATCH.mkdir(exist_ok=True)
    (SCRATCH / "wrapper.mo").write_text(wrapper)
    name = wrapper.split()[1]
    script = SCRATCH / "check.mos"
    script.write_text(
        f'loadFile("{LIB}"); getErrorString();\n'
        f'loadFile("{SCRATCH / "wrapper.mo"}"); getErrorString();\n'
        f"checkModel({name}); getErrorString();\n"
    )
    out = subprocess.run(["omc", str(script)], capture_output=True, text=True, cwd=SCRATCH).stdout
    lines = [ln.strip().strip('"') for ln in out.splitlines() if ln.strip() not in ('true', '""', '"')]
    return "\n".join(f"    {ln}" for ln in lines if ln)


def show(config: Any, check: bool = True) -> None:
    choices = dict(config.build.class_choices)
    print("  build.class_choices:")
    for path, class_name in sorted(choices.items()) or [("(none)", "model's own defaults")]:
        print(f"    {path:28} = {class_name}")
    params = OmegaConf.to_container(config.settings.parameters)
    print(f"  settings.parameters: {params}")
    wrapper = render_wrapper(config.build.model_name, choices)
    print("  generated wrapper:\n" + "\n".join(f"    {ln}" for ln in wrapper.splitlines()))
    if check:
        print("  omc checkModel:\n" + omc_check(wrapper))


# --- guided walkthrough ----------------------------------------------------------------

SCENARIOS: list[tuple[str, str, list[str]]] = [
    ("Defaults", "default", []),
    ("Pick a registered option for a nested slot", "default", ["build/slot/guidance=pure_pursuit"]),
    ("Pick a model slot and a package slot", "default", ["build/slot/tire=pacejka", "build/slot/medium=water"]),
    ("TRAP: parent choice drops the nested slot, its default stays",
     "default", ["build/slot/processing_unit=simple"]),
    ("...fixed by removing the nested choice", "default", ["build/slot/processing_unit=simple", "~build/slot/guidance"]),
    ("Escape hatch: any class by name, no registration",
     "default", ["++build.class_choices={TireModel:ProtoLib.Tire.Pacejka}"]),
    ("Experiment that picks classes", "default", ["experiment=tracking"]),
    ("Run config with a fixed composition (reference model)", "pacejka_reference", []),
    ("...and a CLI choice on top wins over it", "pacejka_reference", ["build/slot/tire=linear"]),
    ("Parameter that exists only in the chosen class",
     "default", ["build/slot/guidance=pure_pursuit", "++settings.parameters.processing_unit.guidance.lookahead=5"]),
    ("Unknown option name", "default", ["build/slot/guidance=nope"]),
]


def walkthrough() -> None:
    for i, (title, config_name, overrides) in enumerate(SCENARIOS, 1):
        print(f"\n=== {i}. {title}")
        print(f"  $ proto.py{' --config-name=' + config_name if config_name != 'default' else ''} "
              f"{' '.join(shlex.quote(o) for o in overrides)}")
        try:
            show(registry.compose(config_name, overrides))
        except Exception as exc:  # noqa: BLE001 - prototype: show whatever Hydra says
            print(f"  ERROR {type(exc).__name__}: {str(exc).splitlines()[0]}")
            for line in str(exc).splitlines()[1:6]:
                print(f"    {line}")

    print("\n=== Sweeps (real command lines, multirun)")
    for args in (
        ["-m", "build/slot/guidance=pn,pure_pursuit", "build/slot/tire=linear,pacejka"],
        ["-m", "++build.class_choices={processing_unit.guidance:ProtoLib.Guidance.PN},"
               "{processing_unit.guidance:ProtoLib.Guidance.PurePursuit}",
         "++build.class_choices={TireModel:ProtoLib.Tire.Linear},{TireModel:ProtoLib.Tire.Pacejka}"],
    ):
        print(f"  $ proto.py {' '.join(shlex.quote(a) for a in args)}")
        out = subprocess.run([sys.executable, __file__, *args, *QUIET], capture_output=True, text=True)
        jobs = [ln for ln in out.stdout.splitlines() if ln.startswith("JOB")]
        print(f"    {len(jobs)} jobs" + "".join(f"\n    {j}" for j in jobs) + (out.stderr[-300:] if not jobs else ""))


QUIET = ["hydra/job_logging=disabled", "hydra/hydra_logging=disabled", "hydra.output_subdir=null",
         f"hydra.run.dir={SCRATCH}/run", f"hydra.sweep.dir={SCRATCH}/sweep"]


@hydra.main(config_name="default", version_base=None, config_path=None)
def main(config: Any) -> None:
    if "-m" in sys.argv or "--multirun" in sys.argv:
        print("JOB", dict(sorted(config.build.class_choices.items())))
    else:
        show(config)


if __name__ == "__main__":
    if sys.argv[1:2] == ["walkthrough"]:
        walkthrough()
    else:
        registry.add_to_hydra_store()
        if not any(a.startswith("hydra.run.dir") for a in sys.argv):
            sys.argv += QUIET
        main()
