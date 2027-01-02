# The Hydra registry

A run config tells `sim_tools.simulate` what to build, how to run it and how to save the result. `mtools.hydra_registry.HydraZenRegistry` creates run configs, registers the config groups that fill them, and registers experiments, which are named variations of a run config. Hydra composes the result, so every value can be overridden from the command line. The [`kinematic_vehicle` example](../examples/src/kinematic_vehicle/kinematic_vehicle.py) uses everything on this page. To learn what happens when a run config is simulated, see [The OMC backend](omc-backend.md).

## The run config

A run config is a `mtools.session_config.SimulationRun` with three parts:

```
SimulationRun
├── build: Build                 what to build
│   ├── model_path, model_name
│   ├── target                   "C" (default) or "Cpp"
│   ├── extra_sources            list of files
│   ├── libraries                list of Library(name, version, directory)
│   ├── omc_flags                {"-d": "initialization", "--flag": None}
│   └── class_choices            {"guidance": "Lib.PN"}, the class chosen for each slot
├── settings: RunSettings        how to run it
│   ├── parameters               a (nested) parameter dataclass
│   ├── start_time, stop_time, interval, tolerance, solver
│   └── variable_filter, emit_protected, timeout, abort_on_chattering
└── output_format                "mat" (default) or "csv", used by save_solutions
```

| Override path | Content |
|---|---|
| `build.model_path`, `build.model_name` | Source file and fully qualified model class. Results are keyed by the name. |
| `build.target` | `C` (default) or `Cpp`; see [Targets](omc-backend.md#targets). |
| `build.extra_sources`, `build.libraries`, `build.omc_flags` | Extra packages, libraries (`name`, `version`, `directory`) and OMC flags. `--simCodeTarget` is rejected; use `build.target`. |
| `build.class_choices` | The class to use for each replaceable slot of the model, `{path: class}`; see [Slots](#slots). |
| `settings.parameters.*` | Parameter values. The structure follows the parameter dataclass. |
| `settings.start_time`, `stop_time`, `interval`, `tolerance`, `solver` | Values left unset come from the model's `experiment` annotation, or OMC's defaults (0 to 1 s) if it has none. The default solver comes from the `__OpenModelica_simulationFlags(s=...)` annotation, else `dassl`. |
| `settings.variable_filter`, `emit_protected`, `timeout`, `abort_on_chattering` | Result columns (an OMC regular expression; Python's `re` for FMU runs), protected variables, a time limit in seconds, and aborting a chattering run (C only). |
| `output_format` | `mat` (default) or `csv`; see [Saving results](omc-backend.md#saving-results). |

Parameters:

- Nested dataclasses become dotted names, and arrays become 1-based indexed names: `y=[1, 2]` sets `y[1]` and `y[2]`, and a 2-D array sets `m[1,2]`, with no space after the comma.
- If OMC fixes a parameter at build time (for example an array size or an `Evaluate=true` parameter), mtools builds and caches a variant with that value. An enumeration value for such a parameter must be a qualified literal, `"Mode.high"`.
- An unknown or protected parameter name raises `ConfigError`.

`simulate` validates the whole run config before building anything, and reports every invalid value by its path in one `ConfigError`.

Unknown keys such as `+build.nonsense=1`, `+settings.stoptime=2` and `+nonsense=1` raise `ConfigError`. Each node’s config type declares its keys, including helper fields on a `make_config` class. Mappings such as `build.omc_flags` can hold arbitrary keys. The model checks the names in mapping parameters when the run starts.

A hand-written run config can use a top-level group in its defaults list as an interpolation source. The option must be a dataclass or a `hydra_zen.builds` node. A plain dict at the top level is still unknown. mtools checks a dataclass group’s fields, including nested dataclasses. An explicit `builds` node used only for interpolation is never instantiated, so its arguments are unchecked.

For registry-generated targets, mtools checks declared inputs before instantiation, even if a constructor accepts `**kwargs`. A typo in a list element is reported with its full path, for example `settings.parameters.values[0].typo`.

Explicit Hydra targets handle their own arguments. A mapping that replaces a generated target with another factory can supply that factory’s arguments. Keeping the same target on the generated schema retains its field checks. A key that the target rejects also raises `ConfigError`.

## Creating a run config

```python
import dataclasses
from pathlib import Path

import hydra_zen
from hydra_zen import MISSING

import mtools.hydra_registry as hydra_registry
import mtools.session_config as session_config


@dataclasses.dataclass
class Parameters:
    k: float = 1.0
    n: int = 3


registry = hydra_registry.HydraZenRegistry(store=hydra_zen.ZenStore())

# Options for the `settings/parameters` and `settings` groups. The defaults fill every run config.
registry.register_group_options("settings/parameters", {"default": Parameters()}, default="default")
registry.register_group_options(
    "settings",
    {"default": session_config.RunSettings(parameters=MISSING, stop_time=10.0)},
    default="default",
)

run_default = registry.create_run(
    model_name="my_simulation.MyModel",
    model_path=(Path(__file__).parent / "package.mo").resolve(),
    target="C",
    libraries=[session_config.Library("Modelica", version="4.0.0")],
    omc_flags={"-d": "initialization"},
    include_experiment_group=True,
    name="default",
)
```

`create_run` takes these arguments, all keyword-only:

| Argument | Content |
|---|---|
| `model_name`, `model_path` | The model class and its source file. A model inside a package is loaded from the package's `package.mo`. |
| `target`, `extra_sources`, `libraries`, `omc_flags` | The other `build` fields. |
| `class_choices` | `{path: class}` for the slots of this run config. A path it fixes drops that slot's registry-wide default for this run config; a command-line override still wins. See [Slots](#slots). |
| `settings` | A `RunSettings`. When it is omitted, the parameters come from the `settings/parameters` group and every other value comes from the model's annotation. A `settings` group default replaces it either way. |
| `selections` | `{group: option}`, choosing a non-default option of a registered group for this run config. `None` as the option drops the group's registry-wide default for this run config only. |
| `include_experiment_group` | Whether experiments can be applied to this run config (`experiment=<name>`). |
| `name` | The name to register the run config under. It becomes the `config_name` for `@hydra.main` and for `compose`. |

For a different base class, call `build_run_config(base=..., build=session_config.Build(...), settings=...)` instead. `get_run_config(name)` returns a registered run config.

To run an FMU instead of a native build, pass `fmu=FmuExport()` to `create_run`, or use `create_fmu_run(fmu_path=...)` for an FMU you supply; see [FMU runs](fmu-runs.md).

## Config groups

`register_group_options(group, {name: config}, default=name)` registers the interchangeable options of one group, and `register_group_option` registers a single option. The group path is also the config path it fills:

- **`settings/parameters`** holds parameter dataclass instances. Select one with `settings/parameters=<option>`.
- **`settings`** holds `RunSettings` instances. Their `parameters` are merged with the `settings/parameters` group, so leave them `MISSING`.

Group options are shared by every run config in the registry.

### Choosing between parameter subclasses

When only the parameters vary, use one settings class and declare `parameters` with the common base of the options. Here the group selects speed control by default. A run can select torque control instead.

```python
from dataclasses import dataclass
from pathlib import Path

from hydra_zen import MISSING, ZenStore

from mtools.hydra_registry import HydraZenRegistry
from mtools.session_config import RunSettings


@dataclass
class VehicleParameters:
    pass


@dataclass
class SpeedParameters(VehicleParameters):
    target_speed: float = 20.0


@dataclass
class TorqueParameters(VehicleParameters):
    target_torque: float = 150.0


@dataclass
class VehicleSettings(RunSettings):
    parameters: VehicleParameters = MISSING


registry = HydraZenRegistry(store=ZenStore())
registry.register_group_options(
    "settings/parameters",
    {"speed": SpeedParameters(), "torque": TorqueParameters()},
    default="speed",
)
registry.create_run(
    model_name="M", model_path=Path("M.mo"), settings=VehicleSettings(), name="vehicle"
)
cfg = registry.compose("vehicle", overrides=["settings/parameters=torque"])
```

`MISSING` leaves the choice to the group while the annotation still requires a `VehicleParameters` instance. Setting the field itself to a `SpeedParameters` instance would prevent OmegaConf from merging its sibling `TorqueParameters`. For [typed slots](#slots), the receiving field must also default to an instance of the exact base type.

### Nested parameter options

A nested group can fill a dataclass field with a factory default or a field declared with `MISSING`. For example, given `Outer.inner: Inner = field(default_factory=Inner)` and `Inner.x` defaulting to `1.0`:

```python
registry.register_group_option("settings/parameters", "outer", Outer(), default=True)
registry.register_group_option("settings/parameters/inner", "two", Inner(x=2.0))
registry.create_run(model_name="M", model_path=Path("M.mo"), name="run",
                    selections={"settings/parameters/inner": "two"})
```

Omit the selection to keep the factory default. A subclass of `Inner` can add fields. Use a base instance as the default when several subclasses are selectable. A concrete subclass default restricts replacements to its own type and subclasses.

The registry shares one [target config type per importable parameter dataclass](adr/0010-parameter-config-types.md) across group options, inline settings and slot payloads. Registering another option leaves existing entries intact. Register plain instances such as `Inner(x=2.0)` to use the shared type.

If you register `hydra_zen.builds(Outer, inner=MISSING, populate_full_signature=True)`, the registry adapts the typed missing field so the nested option can fill it. With `inner=Inner()`, the field already has an independently generated config type. Hydra can reject `Inner(x=2.0)` even though both values are instances of `Inner`. Register `Outer()` directly to keep the default and allow the override. Frozen `builds` schemas remain read-only. The registry leaves their missing fields untouched.

Move parameter dataclasses and `RunSettings` subclasses defined inside functions or tests to module scope. You can still create instances locally. The class's qualified name must resolve to the original class, including for nested parameters. Otherwise the registry raises `ValueError` when you register a group option or slot payload, or build a run with inline settings. Explicit Hydra targets keep their existing behavior. When you register a plain `hydra_zen.make_config` class as a parameter option, the registry takes a snapshot of its defaults and checks nested values at registration.

Use a named `@dataclass` for parameter objects. On Python 3.11, `dataclasses.make_dataclass` can create anonymous classes in the same `types` module as Hydra schemas. The registry treats these classes as plain schemas unless they have a post-init hook or non-Hydra `init=False` fields. In those cases it requires an importable class.

If a hand-written `hydra_zen.make_config` embeds `RunSettings(parameters=Outer())`, Hydra can reject the nested option during composition. Let the registry supply the parameter types in one of two ways.

- To keep inline parameters, pass the same settings to `registry.build_run_config` and select the nested option with `selections` as above.
- To keep `make_config`, use `RunSettings(parameters=MISSING)` and register `Outer()` as shown above. In `hydra_defaults`, put `{"settings/parameters": "outer"}` after `"_self_"` and before `{"settings/parameters/inner": "two"}`.

### Migrating settings and parameter configs

Plain `RunSettings` stays a structured config. Every registry-managed subclass now has a `_target_` entry in `cfg.settings`, even if it just adds a field. Generated parameter blocks also contain `_target_`, so even an empty parameter block is truthy. Update serialized snapshots and whole-mapping comparisons. To check for parameter fields, use `if set(block) - {"_target_"}:`. Individual inputs such as `cfg.settings.stop_time` remain accessible.

Read computed values from the instantiated object, for example `settings = hydra_zen.instantiate(cfg.settings, _convert_="object")`. When running a simulation, mtools validates the composed fields before Hydra constructs the parameters and passes them to the settings constructor. Validation in a custom constructor or `__post_init__` runs at instantiation. The registry checks the signature earlier, when registering an option or building a run.

Passing a class to `build_run_config` or the `settings` group lets Hydra supply missing inputs such as `settings.gain=3`. Passing an instance preserves its current constructor inputs. Suppose `__post_init__` sets `stop_time = 2 * parameters.speed` only when `stop_time is None`. An instance created with speed 1 already holds 2. Overriding speed to 5 leaves that 2 in place. Pass the class with `stop_time=None` as its default to get 10, or recompute the value unconditionally if it should always follow speed.

Only constructor fields can be configured. The constructor must accept them as keyword arguments without extra required inputs such as a mandatory `InitVar`. Both settings and parameter subclasses must keep all inherited constructor fields. Changing a base constructor field such as `RunSettings.stop_time` to `init=False` fails at registration because Hydra would still pass that argument.

The registry checks typed slots against the registered values, so later edits to the original parameter instance have no effect on that check.

## Slots

A slot is a place in the model where one of several classes can be plugged in, for example a replaceable guidance law. `register_slot(path, options, default=None, name=None)` registers the choices and returns the config group `build/slot/<name>`:

```python
registry.register_slot("guidance", {"pn": "Lib.PN", "pp": "Lib.PP"}, default="pn")  # "build/slot/guidance"
```

- `path` is the slot's dotted path in the model. Selecting an option sets `build.class_choices[path]` to its class name, so a slot is an ordinary group. `options` maps an option name to a class name or to a `SlotOption`. A class name `"Lib.PN"` is equivalent to `SlotOption("Lib.PN")`. A string path registers class choices only. Use `SlotRef` for [slot options with parameters](#slot-options-with-parameters).
- `name` defaults to the lower-cased last segment of `path`; an explicit `name` is used verbatim, so `name="Law"` and a slot `law` are distinct groups. It must be a Hydra group name (letters, digits and underscores, not starting with a digit); otherwise pass one as `name=`. `register_slot` raises a `ValueError`, and registers nothing, for an empty `path`, empty `options`, a name that is not a group name, a name that is already registered (also as a package group), or a `default` that is not one of the options.
- Every slot is in the defaults list of a run config, `null` when it has no `default`. The defaults lists are built in `build_run_config`, so register slots before creating run configs: a run config created earlier has no `build/slot/<name>` default, and `build/slot/<name>=opt` fails with "No match in the defaults list".

```bash
uv run python -m my_simulation build/slot/guidance=pp                 # choose an option
uv run python -m my_simulation '~build/slot/guidance'                 # drop the default: no class is chosen
uv run python -m my_simulation -m build/slot/guidance=pn,pp build/slot/sensor=a,b   # sweep two slots (`sensor` is a second registered slot): four runs
```

In an experiment, `selections={"build/slot/guidance": "pp"}` chooses an option, and `None` drops the default.

`create_run(class_choices={"guidance": "Lib.Mine"})` fixes a slot for one run config without registering it. It beats a slot default (which it drops for that run config only) and loses to a command-line override. An explicit `selections` entry for the slot group wins over that drop.

For a slot that is not registered, set the entry directly with `++`:

```bash
uv run python -m my_simulation '++build.class_choices={guidance:Lib.PN}'
```

Two dict sweeps of `build.class_choices` in one multirun collapse into one dimension, because Hydra cannot tell them apart. Register the slots to sweep several of them.

When several models share a registry, register a slot without a `default`. A slot default reaches every run config, including one from `create_fmu_run`, and so a run config whose model has no such slot. Drop it there with `selections={"build/slot/<name>": None}`. When the default option has parameters, they reach those run configs too; dropping the slot drops them, except any default values the parameter dataclass itself declares (see the `~build/slot/vehicle` note below).

### Slot options with parameters

Options with parameter payloads require `SlotRef(path, parameter_dataclass_type)`. The reference lets mypy check each payload in the registration call.

```python
from dataclasses import dataclass, field

from mtools.hydra_registry import SlotOption, SlotRef

@dataclass
class VehicleParameters:
    pass

@dataclass
class LagParameters(VehicleParameters):
    tau: float = 1.0

@dataclass
class Params:
    vehicle: VehicleParameters = field(default_factory=VehicleParameters)

registry.register_group_option("settings/parameters", "base", Params(), default=True)
registry.register_slot(
    SlotRef("vehicle", VehicleParameters),
    {"kin": "Lib.Kin", "lag": SlotOption("Lib.Lag", LagParameters())},
    default="kin",
)
```

The receiving field's annotation and its default value must have the exact type in the reference. An option can supply that type or a subclass. A plain option leaves the receiving value in place. `register_slot` raises `ValueError` for an invalid payload or for a payload passed with a string path.

Before exposing the registry to Hydra, `activated()` and `add_to_hydra_store()` check eligible run settings, registered settings choices and experiments. For a nested path such as `unit.vehicle`, a selected parent option can supply the receiving field. A plain parent falls back to the earlier settings or ancestor payload. Each eligible parent choice needs a valid receiver, and each typed path and ancestor path can have one participating slot group.

A settings group that writes directly to a typed slot's parameter value must supply an exact base instance. A group that writes to an enclosing field must preserve the receiving declaration and default.

Sweeps also check the run config passed to `simulate`. If you activate a registry for a Hydra run config without a registered name, pass it as `activated(run_config=config)`.

Selecting `lag` fills `build.class_choices["vehicle"]` and `settings.parameters.vehicle`. Slot options merge after the settings groups, with parent slots before their children. Use `build/slot/vehicle=lag settings.parameters.vehicle.tau=2.0` to select the lag option and override `tau`. `~build/slot/vehicle` drops the choice and its payload, leaving the receiving default in place. A raw `++build.class_choices` override supplies a class choice alone. Hydra checks composition and override values. The preflight covers registry-owned receiving schemas.

## Experiments

An experiment is a named set of overrides on a run config:

```python
registry.register_experiment(
    name="stiff",
    base_run_config=run_default,
    overrides={"settings/parameters": Parameters(k=1e4)},
)
registry.register_experiment(
    name="long",
    base_run_config=run_default,
    overrides={"settings": session_config.RunSettings(parameters=MISSING, stop_time=100.0)},
)
```

- `overrides` maps a group to a config instance that replaces that group's default. `selections` maps a group to the name of a registered option, or to `None` to drop that group's default for this experiment only.
- Each experiment is bound to every run config whose defaults include the `experiment` group, both the ones registered now and the ones registered later. A reference model's run config therefore gets the same experiments.
- `ExperimentSpec(name, overrides, selections)` with `register_experiments(specs, base_run_config=...)` replays one set of experiments in several registries.
- `compose_experiment(name, run_config=...)` returns the composed config, and `get_experiment_run_config` returns the run config it uses. The `mtools.testing` base classes run experiments in pytest, and their sweep bases sweep slot options with `sweep_slots` (slot group name to option names, swept as `build/slot/<name>=a,b`).

## Running from the command line

The entry point registers the configs in Hydra's store and saves the solutions in the chosen format:

```python
import hydra
from hydra.core.hydra_config import HydraConfig

import my_simulation.config
import mtools.session_config as session_config
import mtools.sim_tools as sim_tools


@hydra.main(config_name="default", version_base=None, config_path=None)
def main(config: session_config.SimulationRun) -> None:
    solutions = sim_tools.simulate(config)
    sim_tools.save_solutions(solutions, HydraConfig.get().runtime.output_dir, config.output_format)


if __name__ == "__main__":
    my_simulation.config.registry.add_to_hydra_store()
    main()
```

```bash
uv run python -m my_simulation settings.parameters.k=5.0           # one value
uv run python -m my_simulation settings.stop_time=20 build.target=Cpp
uv run python -m my_simulation experiment=stiff                    # an experiment
uv run python -m my_simulation output_format=csv                   # save CSV instead of .mat
uv run python -m my_simulation -m settings.parameters.k=1,10,100   # a sweep
uv run python -m my_simulation '+build.omc_flags={-d:initialization,--maxSizeLinearTearing:300}'
```

`build.omc_flags` needs the leading `+`; without it, Hydra rejects the override with `Key ... is not in struct`. The given flags are added to the configured ones, and `null` gives a flag without a value (`{--showErrorMessages:null}`).

From Python, `simulate(run_default, overrides=["settings.parameters.k=1,10"], multirun=True, registry=registry)` runs a sweep and returns one `SweepResult(config, solutions, choices)` per point, where `choices` maps each Hydra group to the option the job chose (e.g. `build/slot/guidance` to `pn`). No `add_to_hydra_store()` call is needed.

A sweep from Python runs inside your process and leaves it as it found it: Hydra's config store is restored, and Hydra changes no log levels or handlers. So Hydra writes no per-job `.log` files; to get them, pass a logging option yourself, e.g. `hydra/job_logging=default`, and Hydra configures logging for your process as it does for a command-line run.

## Several registries

Each run from Python resolves its configs from the registry it is given, and nothing else: `compose(name, overrides)`, `simulate(..., multirun=True, registry=registry)`, and the sweeps in `mtools.testing`. For the duration of the call, Hydra sees only its own configs and that registry's; afterwards Hydra's global config store is as it was, and the registry is unchanged. So separate registries, for example one per run or per test module, never see each other's configs, even when they reuse names. `registry.activated()` gives you the same scope for your own Hydra calls.

Only the command line reads Hydra's global store: `add_to_hydra_store()` adds a registry's configs to it once, for `hydra.main`. If two registries put the same names there, the later call needs `overwrite_ok=True`.
