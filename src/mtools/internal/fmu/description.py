"""What mtools reads from an FMU's ``modelDescription.xml``.

FMPy is imported only inside these functions, so importing this module never needs it.
"""

from __future__ import annotations

import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

FMPY_MISSING = "FMU runs need FMPy: install modelica-tools[fmu]"

#: The FMU types a run can use, ``"me"`` and ``"cs"``, by the interface name FMPy takes.
FMI_TYPES = {"me": "ModelExchange", "cs": "CoSimulation"}
FMU_TYPES = tuple(FMI_TYPES)
#: What messages call each FMU type.
INTERFACE_NAMES = {"me": "Model Exchange", "cs": "Co-Simulation"}

#: The value kind of each FMI type name: ``Real``, ``Integer``, ``Boolean``, ``String`` or
#: ``Enumeration``. FMI 3.0's sized types take the kind of FMI 2.0's ``Real`` and ``Integer``.
VALUE_KINDS = {
    "Real": "Real",
    "Float32": "Real",
    "Float64": "Real",
    "Integer": "Integer",
    **{f"{prefix}Int{width}": "Integer" for prefix in ("", "U") for width in (8, 16, 32, 64)},
    "Boolean": "Boolean",
    "String": "String",
    "Enumeration": "Enumeration",
}

#: The binaries directory of a 64-bit Linux FMU, by FMI major version; FMI 1.0 and 2.0
#: share ``linux64``, so an unknown version is checked for that.
LINUX_PLATFORMS = {"1": "linux64", "2": "linux64", "3": "x86_64-linux"}


@dataclass(frozen=True)
class FmuVariable:
    """One model variable.

    Attributes:
        name: The FMU's variable name.
        type: FMPy's type name: ``Real``, ``Float64``, ``Int32``, ``UInt64``, ``Boolean``,
            ``Enumeration``, ``String``, ``Binary``, ...
        causality: ``parameter``, ``calculatedParameter``, ``input``, ``output``, ``local``,
            ``independent``, ...
        variability: ``constant``, ``fixed``, ``tunable``, ``discrete`` or ``continuous``.
        initial: ``exact``, ``approx``, ``calculated`` or ``None``.
        declared_type: Name of the variable's type definition, if any.
        items: An enumeration's item names and values; empty for other types.
    """

    name: str
    type: str
    causality: str
    variability: str
    initial: str | None
    declared_type: str | None
    items: Mapping[str, int]


@dataclass(frozen=True)
class FmuDescription:
    """The parts of a model description a run needs.

    Attributes:
        model_name: The FMU's ``modelName``.
        fmi_version: ``"2.0"``, ``"3.0"``, ...
        fmu_types: The FMU types it offers, from ``"me"`` and ``"cs"``.
        can_handle_variable_step: Whether its Co-Simulation interface can change the
            communication step size.
        start_time: ``DefaultExperiment`` start time, if given.
        stop_time: ``DefaultExperiment`` stop time, if given.
        interval: ``DefaultExperiment`` step size, if given.
        tolerance: ``DefaultExperiment`` tolerance, if given.
        variables: The model variables, in model-description order.
    """

    model_name: str
    fmi_version: str
    fmu_types: frozenset[str]
    can_handle_variable_step: bool
    start_time: float | None
    stop_time: float | None
    interval: float | None
    tolerance: float | None
    variables: tuple[FmuVariable, ...]


def require_fmpy() -> None:
    """Raise ``ImportError`` with the install hint when FMPy can't be imported."""
    try:
        import fmpy  # noqa: F401
    except ImportError:
        raise ImportError(FMPY_MISSING) from None


def read_file(path: Path, config_path: str = "build.fmu_path") -> tuple[FmuDescription | None, list[str]]:
    """Read the model description of the FMU file at ``path``, if it can be run.

    It must be a zip archive with a readable ``modelDescription.xml`` and a shared
    library for 64-bit Linux: ``binaries/linux64/*.so`` for FMI 2.0,
    ``binaries/x86_64-linux/*.so`` for FMI 3.0.

    Returns:
        The model description and no problems, or ``None`` and why the file can't be
        run, naming ``config_path``.
    """
    from fmpy import read_model_description

    location = path.absolute()
    if not path.is_file():
        return None, [f"{config_path}: no such file '{location}'"]
    if not zipfile.is_zipfile(path):
        return None, [f"{config_path}: not an FMU archive '{location}'"]
    try:
        raw = read_model_description(str(path), validate=False)
    except Exception as error:  # FMPy raises whatever zipfile, lxml or its own parser raise
        return None, [f"{config_path}: no readable modelDescription.xml in '{location}': {error}"]
    description = _description(raw)
    platform = LINUX_PLATFORMS.get(description.fmi_version.split(".")[0], LINUX_PLATFORMS["2"])
    with zipfile.ZipFile(path) as archive:
        entries = [PurePosixPath(name) for name in archive.namelist()]
    if not any(entry.parent == PurePosixPath("binaries", platform) and entry.suffix == ".so" for entry in entries):
        return None, [f"{config_path}: no {platform} binary in '{location}'"]
    return description, []


def read_description(path: Path) -> FmuDescription:
    """Read the model description of the FMU at ``path``."""
    from fmpy import read_model_description

    return _description(read_model_description(str(path), validate=False))


def _description(description: Any) -> FmuDescription:
    """Take what a run needs from FMPy's model description."""
    experiment = description.defaultExperiment
    co_simulation = description.coSimulation
    interfaces = {"me": description.modelExchange, "cs": co_simulation}
    return FmuDescription(
        model_name=description.modelName,
        fmi_version=description.fmiVersion,
        fmu_types=frozenset(name for name in FMU_TYPES if interfaces[name] is not None),
        can_handle_variable_step=bool(co_simulation and co_simulation.canHandleVariableCommunicationStepSize),
        start_time=_float(experiment and experiment.startTime),
        stop_time=_float(experiment and experiment.stopTime),
        interval=_float(experiment and experiment.stepSize),
        tolerance=_float(experiment and experiment.tolerance),
        variables=tuple(_variable(variable) for variable in description.modelVariables),
    )


def _variable(variable: Any) -> FmuVariable:
    declared_type = variable.declaredType
    return FmuVariable(
        name=variable.name,
        type=variable.type,
        causality=variable.causality,
        variability=variable.variability,
        initial=variable.initial,
        declared_type=None if declared_type is None else declared_type.name,
        items={} if declared_type is None else {item.name: int(item.value) for item in declared_type.items},
    )


def _float(value: Any) -> float | None:
    return None if value is None else float(value)
