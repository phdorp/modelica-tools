"""Internal simulation helpers backing :mod:`mtools.sim_tools`.

This module contains implementation details not intended for direct use:
single-run execution, multirun sweep plumbing, and solution persistence.
Public entry points live in :mod:`mtools.sim_tools` and delegate here.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

import hydra_zen
import pandas
from hydra.core.config_store import ConfigStore
from hydra.core.utils import JobReturn
from omegaconf import DictConfig, OmegaConf

import mtools.internal.fmu.runner as fmu_runner
import mtools.internal.hydra_state as hydra_state
import mtools.internal.omc.build as omc_build
import mtools.internal.omc.workdir as workdir
import mtools.internal.run_config as run_config
import mtools.session_config as session_config
from mtools.hydra_registry import HydraZenRegistry

if TYPE_CHECKING:
    from mtools.internal.hydra_state import ActivatableRegistry


def simulate_run(config: session_config.SimulationRun | DictConfig) -> dict[str, pandas.DataFrame]:
    """Validate a run config, build its model (or take the build from the cache) and run it.

    A given FMU (an :class:`~mtools.session_config.FmuFile` build) needs no build and
    runs through FMPy in a child process. A build with ``fmu`` set exports the model as
    an FMU, cached like any build, and runs that the same way.

    ``hydra_zen.instantiate`` only turns the config into config objects; building and
    running happen afterwards, so their exceptions reach the caller unwrapped. Builds
    and run directories this call creates without caching them are deleted when it ends.

    Args:
        config: Run config, as config objects or as a composed Hydra config.

    Returns:
        The result keyed by ``build.model_name``; for a given FMU without one, by the
        FMU's ``modelName``.

    Raises:
        ImportError: The run needs FMPy and it isn't installed.
        mtools.errors.ConfigError: The config is invalid; nothing was built.
        mtools.errors.BuildError: Translating or compiling the model failed.
        mtools.errors.SimulationError: The run failed or timed out.
    """
    run = run_config.instantiate(config)
    if isinstance(run.build, session_config.FmuFile):
        fmu_config, fmu_settings = run_config.validate_fmu_file(run)
        model_name, result = fmu_runner.simulate_file(fmu_config, fmu_settings)
        return {model_name: result}
    build_config, settings = run_config.validate(run)
    with omc_build.build(
        build_config, slot_groups=_slot_groups() if build_config.class_choices else {}
    ) as built:
        if build_config.fmu is not None:
            return {build_config.model_name: fmu_runner.simulate_export(built, settings)}
        return {build_config.model_name: built.simulate(settings)}


def _option_paths(node: Any) -> Mapping[Any, Any]:
    """Return the slot paths of an option node, empty when it is neither node shape."""
    if not isinstance(node, Mapping):
        return {}
    build_node = node.get("build")
    if not isinstance(build_node, Mapping):
        return node  # plain option; a plain slot may even have the path ``build``
    choices = build_node.get("class_choices")
    return choices if isinstance(choices, Mapping) else {}


def _slot_groups() -> dict[str, str]:
    """Map each slot path to its Hydra group, from the ``build/slot`` groups of Hydra's config store.

    Each option of a slot group is a node ``{<path>: <class>}``, or, for an option with
    parameters, ``{"build": {"class_choices": {<path>: <class>}}, ...}``, so a group's path is the
    key of any of its options. A path that two groups set is left out: the hint can't know which is
    meant. Empty without an active store or without slots; entries that aren't groups or options
    are skipped.
    """
    build = ConfigStore.instance().repo.get("build")
    slots = build.get("slot") if isinstance(build, dict) else None
    if not isinstance(slots, dict):
        return {}
    groups: dict[str, str] = {}
    ambiguous: set[str] = set()
    for options in slots.values():
        if not isinstance(options, dict):
            continue
        for option in options.values():
            paths = _option_paths(getattr(option, "node", None))
            for path in paths:
                if groups.setdefault(str(path), option.group) != option.group:
                    ambiguous.add(str(path))
            if paths:
                break
    return {path: group for path, group in groups.items() if path not in ambiguous}


def build_multirun_overrides(overrides: list[str], sweep_dir: str | Path | None) -> list[str]:
    """Build the full override list for a Hydra multirun sweep.

    Args:
        overrides: Sweep overrides provided by the caller.
        sweep_dir: Optional ``hydra.sweep.dir`` value to append.

    Returns:
        A new override list with the sweep directory (when given),
        ``hydra.job.chdir=False`` and, when this process disables the build
        cache, the same switch for each job appended. A job may run in a
        worker process that started before the switch was set.
    """
    full_overrides = list(overrides)
    if sweep_dir is not None:
        full_overrides.append(f"hydra.sweep.dir={sweep_dir}")
    full_overrides.append("hydra.job.chdir=False")
    if workdir.no_cache():
        full_overrides.append(f"++hydra.job.env_set.{workdir.NO_CACHE_VARIABLE}=1")
    return full_overrides


def job_choices(job: JobReturn) -> dict[str, str]:
    """Return the Hydra group choices of a multirun job, without Hydra's own ``hydra/`` groups.

    Args:
        job: A job returned by :func:`launch_sweep`.

    Returns:
        Map from config group (e.g. ``build/slot/c``) to the chosen option name.
    """
    assert job.hydra_cfg is not None
    choices = OmegaConf.to_container(job.hydra_cfg.hydra.runtime.choices)
    assert isinstance(choices, dict)
    return {str(k): v for k, v in choices.items() if isinstance(v, str) and not str(k).startswith("hydra/")}


def launch_sweep(
    config: type[session_config.SimulationRun],
    overrides: list[str],
    registry: ActivatableRegistry | None = None,
) -> list[JobReturn]:
    """Launch a Hydra multirun sweep and return the flat job list.

    The sweep runs in the caller's process, so it leaves that process as it
    found it: Hydra's config store is restored afterwards, and Hydra does not
    configure logging unless ``overrides`` choose a ``hydra/job_logging`` or
    ``hydra/hydra_logging`` option.

    Args:
        config: Run config type to fan out via ``hydra_zen.launch``.
        overrides: Full override list including sweep values.
        registry: Registry the sweep resolves its config groups from. Without
            one, the sweep resolves them from Hydra's global config store.

    Returns:
        Flat list of per-job results, unwrapping the nested list that
        ``hydra_zen.launch`` returns for multirun sweeps.
    """
    if isinstance(registry, HydraZenRegistry):
        scope = registry._activated_for_sweep(config)
    elif registry is not None:
        scope = registry.activated()
    else:
        scope = hydra_state.config_store_scope()
    with scope:
        launched = hydra_zen.launch(
            config,
            lambda job_config: simulate_run(job_config),
            overrides=hydra_state.without_logging_setup(overrides),
            multirun=True,
            version_base=None,
        )
    first = launched[0]
    job_iter = first if isinstance(first, (list, tuple)) else launched
    return list(job_iter)
