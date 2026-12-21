"""Pytest base classes and signal assertions for Modelica experiment tests.

Requires the ``testing`` extra (``pip install modelica-tools[testing]``)
for the ``pytest``/``numpy`` imports used below.

Test classes inherit the aliases directly and provide model-specific wiring
via pytest fixtures; this module contains no model imports::

    class TestStandstill(Experiment):
        name = "standstill"

        def test_position_unchanged(self):
            ...

Required fixtures (provided once per test module; ``scope="module"``
suffices, and a per-class fixture definition overrides the module-level
one for that class)::

    @pytest.fixture(scope="module")
    def registry():
        return kinematic_registry

Which fixtures each alias needs:

- :data:`Experiment` / :data:`Experiments`: ``registry``.
- :data:`ExperimentSweep` / :data:`ExperimentSweeps`: ``registry``.
- :data:`ExperimentReference` / :data:`ExperimentsReference`:
  ``registry`` + ``reference_run_config``.
- :data:`ExperimentSweepReference` / :data:`ExperimentSweepsReference`:
  ``registry`` + ``reference_run_config``.

A run config holds exactly one ``build.model_name``, so each base reads the
simulated model's name from its composed config instead of a separate fixture.
The reference comparison bases simulate the candidate model composed from the
experiment's registered (default) run config and the reference model composed
from the same ``registry`` with ``reference_run_config``. The two run configs
own their own build config (model name, source, target, libraries) and run
settings. The bases then expose both result sets
and ``assert_matches_reference()``.

Experiments are resolved by name: single runs compose via
``registry.compose_experiment(name)`` (and
``registry.compose_experiment(name, run_config=reference_run_config)`` for the
reference) and read the selected model name from the composed config; sweeps
use ``registry.get_experiment_run_config(name)`` (and the
``run_config=reference_run_config`` overload) as multirun base and read each
job's model name from its composed config.

Sweeps vary ``sweep_slots`` (slot group name to option names, each swept as
``build/slot/<name>=a,b``) and ``sweep_params`` (optional, but a sweep needs
at least one of the two). Result keys list the slot option names in
``sweep_slots`` order, then the parameter values. Jobs are matched to options
by their ``SweepResult.choices``, so two options that fill the same class stay
distinct::

    class TestGuidance(ExperimentSweep):
        name = "turn_left"
        sweep_slots = {"guidance": ["pn", "pp"]}
        sweep_params = {"phi": [0.1, 0.2]}

    # results keys: ("pn", 0.1), ("pn", 0.2), ("pp", 0.1), ("pp", 0.2)
"""

from __future__ import annotations

import dataclasses
import math
from abc import ABC
from collections.abc import Hashable, Mapping, Sequence
from contextlib import AbstractContextManager
from fractions import Fraction
from typing import (TYPE_CHECKING, Any, ClassVar, Generic, Literal, Protocol,
                    TypeAlias, TypeVar, cast, overload, runtime_checkable)

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

import mtools.internal.testing as _internal
from mtools import sim_tools

if TYPE_CHECKING:
    from omegaconf import DictConfig

    import mtools.session_config as session_config
    from mtools.hydra_registry import RunConfig

__all__ = [
    "DataclassInstance",
    "Experiment",
    "ExperimentReference",
    "ExperimentSweep",
    "ExperimentSweepReference",
    "ExperimentSweeps",
    "ExperimentSweepsReference",
    "Experiments",
    "ExperimentsReference",
    "Registry",
    "SweepScalar",
    "SweepValue",
    "assert_signal",
]

_SignalSamples: TypeAlias = (
    Sequence[float] | NDArray[np.bool_ | np.integer | np.floating] | pd.Series
)
_SignalTarget: TypeAlias = float | np.bool_ | np.integer | np.floating | _SignalSamples
_ToleranceLevel: TypeAlias = Literal["exact", "solver-limited", "source-limited"]


def _signal_array(values: _SignalTarget) -> tuple[NDArray[Any], NDArray[np.bool_]]:
    """Return the samples with their dtype and a mask of masked (missing) samples."""
    data = np.ma.getdata(values) if isinstance(values, np.ma.MaskedArray) else np.asarray(values)
    mask = np.ma.getmaskarray(values) if isinstance(values, np.ma.MaskedArray) else np.zeros(data.shape, dtype=bool)
    return data, mask


def _real_signal_array(label: str, values: _SignalTarget) -> tuple[NDArray[Any], NDArray[np.bool_]]:
    """Return :func:`_signal_array` of ``values``, rejecting complex values."""
    data, mask = _signal_array(values)
    if data.dtype.kind == "c" or (data.dtype.kind == "O" and any(
        isinstance(value, (complex, np.complexfloating)) for value in data.flat
    )):
        raise ValueError(f"{label} must be real")
    return data, mask


def _signal_comparisons(
    samples: NDArray[Any], target: NDArray[Any], name: str, atol: float, rtol: float
) -> NDArray[np.bool_]:
    # Object arrays can contain Python integers of arbitrary size. Extended
    # precision floats exceed the float64 filter's error model.
    if any(values.dtype.kind == "O" or (values.dtype.kind == "f" and values.dtype.itemsize > 8)
           for values in (samples, target)):
        return _precise_signal_comparisons(samples, target, name, atol, rtol)

    dtype = np.result_type(samples.dtype, target.dtype, np.float64)
    samples_float = samples.astype(dtype, copy=False)
    target_float = target.astype(dtype, copy=False)
    with np.errstate(over="ignore", invalid="ignore"):
        margin = atol + rtol * np.abs(target_float)
        return _filtered_signal_comparisons(
            samples, target, samples_float, target_float, margin, name, atol, rtol
        )


def _equal_signal_values(samples: NDArray[Any], target: NDArray[Any]) -> NDArray[np.bool_]:
    """Mark samples that equal their target exactly; others may or may not."""
    equal = samples == target
    if np.result_type(samples.dtype, target.dtype).kind == "f":
        # numpy compares in float64, which is inexact for integers of 2**53 or more.
        for values in (samples, target):
            if values.dtype.kind in "iu":
                equal &= (values < 2**53) & (values > -(2**53))
    return equal


def _filtered_signal_comparisons(
    samples: NDArray[Any],
    target: NDArray[Any],
    samples_float: NDArray[Any],
    target_float: NDArray[Any],
    margin: NDArray[Any],
    name: str,
    atol: float,
    rtol: float,
) -> NDArray[np.bool_]:
    """Decide clear cases in float and only the ambiguous ones exactly.

    The gap is positive when the sample satisfies the inequality and negative
    when it does not. Floating-point operands are exact as given, and float16
    and float32 promote exactly to float64; integers of 2**53 or more carry
    at most half an ulp of conversion error. The difference,
    ``rtol * |target|``, the margin sum, the gap, and the bound itself each add
    one more rounding, relative to ``|sample|``, ``|target|``, or the margin.
    Their total stays below about
    ``4 * eps * (|sample| + |target| + margin)``, plus a few smallest
    subnormals for underflow; the factor 8 is deliberately loose, so a gap
    beyond the bound has the exact sign. Ambiguous finite samples, including
    those whose margin, gap, or bound overflowed, go to the exact path with the
    original values. Nonfinite samples and targets stay unmatched.
    """
    finite = np.isfinite(samples_float) & np.isfinite(target_float)
    residual = samples_float - target_float
    gap = margin - np.abs(residual) if name == "expected" else (
        residual + margin if name == "lower" else margin - residual
    )
    info = np.finfo(gap.dtype)
    bound = 8 * info.eps * (np.abs(samples_float) + np.abs(target_float) + margin)
    bound += 8 * info.smallest_subnormal
    matches = finite & (gap > bound)
    ambiguous = finite & ~(np.abs(gap) > bound)
    # Equal values have a zero residual, which every margin admits.
    equal = finite & _equal_signal_values(samples, target)
    matches |= equal
    ambiguous &= ~equal
    if np.any(ambiguous):
        matches[ambiguous] = _precise_signal_comparisons(
            samples[ambiguous], target[ambiguous], name, atol, rtol
        )
    return matches


def _signal_fraction(value: int | float | np.generic) -> Fraction:
    scalar = value.item() if isinstance(value, np.generic) else value
    return Fraction(*scalar.as_integer_ratio())


def _precise_signal_comparisons(
    samples: NDArray[Any], target: NDArray[Any], name: str, atol: float, rtol: float
) -> NDArray[np.bool_]:
    """Evaluate margins without floating-point rounding or overflow."""
    absolute, relative = _signal_fraction(atol), _signal_fraction(rtol)
    matches = np.zeros(samples.shape, dtype=bool)
    for index, (sample, value) in enumerate(zip(samples.tolist(), target.tolist(), strict=True)):
        try:
            sample_exact = _signal_fraction(sample)
            target_exact = _signal_fraction(value)
        except (OverflowError, ValueError):
            continue  # Nonfinite samples or targets are violations.
        margin = absolute + relative * abs(target_exact)
        difference = sample_exact - target_exact
        if name == "expected":
            matches[index] = abs(difference) <= margin
        elif name == "lower":
            matches[index] = difference >= -margin
        else:
            matches[index] = difference <= margin
    return matches


@overload
def assert_signal(
    signal: str,
    actual: _SignalSamples,
    time: _SignalSamples,
    *,
    expected: _SignalTarget,
    atol: float,
    rtol: float,
    tolerance_level: _ToleranceLevel,
    unit: str | None = None,
    frame: str | None = None,
) -> None: ...


@overload
def assert_signal(
    signal: str,
    actual: _SignalSamples,
    time: _SignalSamples,
    *,
    lower: _SignalTarget,
    upper: _SignalTarget | None = None,
    atol: float,
    rtol: float,
    tolerance_level: _ToleranceLevel,
    unit: str | None = None,
    frame: str | None = None,
) -> None: ...


@overload
def assert_signal(
    signal: str,
    actual: _SignalSamples,
    time: _SignalSamples,
    *,
    upper: _SignalTarget,
    atol: float,
    rtol: float,
    tolerance_level: _ToleranceLevel,
    unit: str | None = None,
    frame: str | None = None,
) -> None: ...


def assert_signal(
    signal: str,
    actual: _SignalSamples,
    time: _SignalSamples,
    *,
    expected: _SignalTarget | None = None,
    lower: _SignalTarget | None = None,
    upper: _SignalTarget | None = None,
    atol: float,
    rtol: float,
    tolerance_level: _ToleranceLevel,
    unit: str | None = None,
    frame: str | None = None,
) -> None:
    """Check a signal against an expected value or inclusive bounds.

    Pass ``expected`` for equality, or pass either or both of ``lower`` and
    ``upper`` for a bounds check. Each target may be a scalar or a
    one-dimensional sequence, array, or Series aligned by position with
    ``actual`` and ``time``. Each target gets its own margin at each sample,
    ``atol + rtol * abs(target)``. Tolerances must be finite and nonnegative.

    Choose ``tolerance_level`` to describe the basis for the tolerance.
    ``unit`` and ``frame`` appear in the diagnostic when supplied.
    Missing samples and nonfinite signal or target values fail the check.
    Raises ``AssertionError`` at the first violating sample in input order,
    or ``ValueError`` for invalid target combinations, shapes, tolerances, or
    complex values.
    """
    if expected is not None and (lower is not None or upper is not None):
        raise ValueError("expected cannot be combined with lower or upper")
    if expected is None and lower is None and upper is None:
        raise ValueError("supply expected, lower, or upper")
    if tolerance_level not in ("exact", "solver-limited", "source-limited"):
        raise ValueError("tolerance_level must be exact, solver-limited, or source-limited")
    for name, tolerance in (("atol", atol), ("rtol", rtol)):
        try:
            valid = math.isfinite(tolerance) and tolerance >= 0
        except OverflowError:  # An integer beyond the float range.
            valid = False
        if not valid:
            raise ValueError(f"{name} must be finite, nonnegative, and representable as a float")

    samples, samples_masked = _real_signal_array("actual", actual)
    times, times_masked = _real_signal_array("time", time)
    if samples.ndim != 1 or times.ndim != 1 or samples.shape != times.shape:
        raise ValueError("actual and time must be one-dimensional and have the same shape")

    targets = {}
    missing = samples_masked | times_masked | pd.isna(samples) | pd.isna(times)
    masked = {"actual": samples_masked, "time": times_masked}
    for name, value in (("expected", expected), ("lower", lower), ("upper", upper)):
        if value is None:
            continue
        target, target_masked = _real_signal_array(name, value)
        if target.ndim == 0:
            target = np.broadcast_to(target, samples.shape)
            target_masked = np.broadcast_to(target_masked, samples.shape)
        elif target.shape != samples.shape:
            raise ValueError(f"{name} must be a scalar or have the same one-dimensional shape as time")
        targets[name] = target
        masked[name] = target_masked
        missing = missing | target_masked | pd.isna(target)

    matches = ~missing
    for name, target in targets.items():
        matches[matches] = _signal_comparisons(samples[matches], target[matches], name, atol, rtol)

    violations = np.flatnonzero(~matches)
    if violations.size:
        first = violations[0]

        def show(label: str, values: NDArray[Any]) -> str:
            # str() keeps extended precision that format() would round away.
            return f"{label}={np.nan if masked[label][first] else values[first]!s}"

        details = [show("time", times), show("actual", samples)]
        details.extend(show(name, target) for name, target in targets.items())
        details.append(f"tolerance_level={tolerance_level}")
        if unit is not None:
            details.append(f"unit={unit}")
        if frame is not None:
            details.append(f"frame={frame}")
        raise AssertionError(f"{signal!r} failed at " + ", ".join(details))


#: Scalar types expressible as Hydra override primitives.
SweepScalar: TypeAlias = bool | int | float | str | None


@runtime_checkable
class DataclassInstance(Protocol):
    """Structural type for dataclass instances accepted as sweep values."""

    __dataclass_fields__: ClassVar[dict[str, dataclasses.Field[Any]]]


#: All sweep value types expressible in Hydra override grammar: scalars,
#: lists/tuples (list containers), string-keyed dicts (dict containers),
#: and dataclass instances (coerced via ``asdict``, e.g. ``State``).
SweepValue: TypeAlias = (
    SweepScalar | DataclassInstance | list["SweepValue"] | tuple["SweepValue", ...] | dict[str, "SweepValue"]
)

NameType = TypeVar("NameType", bound="str | list[str]")
ResultType = TypeVar("ResultType")
SweepResultType = TypeVar("SweepResultType")


def _format_model_names(model_names: Mapping[str, str | Sequence[str]]) -> str:
    """Return quoted, distinct model names from an experiment-to-names mapping.

    Values are either a single model name (single-run bases) or a sequence of
    names (sweep bases, where every job is inspected).
    """
    names: set[str] = set()
    for value in model_names.values():
        if isinstance(value, str):
            names.add(value)
        else:
            names.update(value)
    return ", ".join(repr(name) for name in sorted(names))


@runtime_checkable
class Registry(Protocol):
    """Registry seam required by the experiment test bases.

    :class:`mtools.hydra_registry.HydraZenRegistry` satisfies it; test doubles
    only need to implement these three methods.
    """

    def activated(self) -> AbstractContextManager[None]:
        """Let Hydra see exactly this registry's configs inside the block."""
        ...

    def compose_experiment(
        self,
        name: str,
        run_config: RunConfig | str | None = None,
        overrides: list[str] | None = None,
    ) -> DictConfig:
        """Compose the config for experiment ``name``."""
        ...

    def get_experiment_run_config(
        self, name: str, run_config: RunConfig | str | None = None
    ) -> RunConfig:
        """Return the run config experiment ``name`` is swept with."""
        ...


class ExperimentBase(ABC):
    """Shared config for experiment tests.

    Requires the ``registry`` pytest fixture (the Hydra registry experiments
    are composed from and sweeps resolve their base config from). Test modules
    provide it once, e.g.::

        @pytest.fixture(scope="module")
        def registry():
            return kinematic_registry
    """

    #: Absolute tolerance used by test assertions.
    eps: ClassVar[float] = np.finfo(float).eps
    #: Relative tolerance of reference comparisons (default ``0.0``). It
    #: applies together with ``eps`` (the absolute tolerance) to every
    #: compared column.
    rtol: ClassVar[float] = 0.0
    #: Compare reference tests on the reference's time points (default
    #: ``False``: same row count, every column including ``time`` row by
    #: row). When ``True``, the last row of each repeated time is kept on
    #: both sides, the candidate is interpolated onto the reference's time
    #: points (linearly for float columns, last value at or before the time
    #: for Integer and Boolean columns), and ``time`` isn't compared.
    #: Reference times must lie within the candidate's time span.
    interpolate: ClassVar[bool] = False


class _ReferenceComparisonMixin(Generic[ResultType]):
    """Compare candidate results against reference results on demand."""

    #: Absolute tolerance used by :meth:`assert_matches_reference`.
    eps: ClassVar[float]
    #: Relative tolerance used by :meth:`assert_matches_reference`.
    rtol: ClassVar[float]
    #: Align the candidate onto the reference's time points first.
    interpolate: ClassVar[bool]
    results: ResultType
    reference_results: ResultType

    def _comparison_context(self) -> str:
        """Return the failure context naming the test class and model pair.

        The model pair is included when the fetch phase recorded it on the
        class (``_candidate_model_names`` / ``_reference_model_names``);
        direct calls that never ran a fetch fall back to the class and
        experiment name only.
        """
        context = f"{type(self).__name__}(name={getattr(self, 'name', None)!r}"
        candidate = getattr(type(self), "_candidate_model_names", None)
        reference = getattr(type(self), "_reference_model_names", None)
        if candidate and reference:
            context += (
                f", candidate={_format_model_names(candidate)}"
                f" vs reference={_format_model_names(reference)}"
            )
        return f"{context})"

    def assert_matches_reference(self) -> None:
        """Assert that every candidate solution matches its reference solution.

        Both sides must have the same columns. Every compared column must
        satisfy ``rtol`` and ``eps`` (absolute). By default the tables need
        the same row count and are compared row by row, ``time`` included.
        With ``interpolate = True`` the candidate is aligned onto the
        reference's time points first (see :attr:`ExperimentBase.interpolate`)
        and ``time`` isn't compared.
        """
        _internal.assert_solutions_match(
            cast("_internal.Solution", self.results),
            cast("_internal.Solution", self.reference_results),
            atol=self.eps,
            rtol=self.rtol,
            interpolate=self.interpolate,
            context=self._comparison_context(),
        )


class ExperimentT(ExperimentBase, Generic[NameType, ResultType]):
    """Run one experiment per name via ``registry.compose_experiment`` + single-run simulate.

    Requires the ``registry`` pytest fixture (see :class:`ExperimentBase`); the
    simulated model's name is read from each composed config.

    Subclasses set ``name`` to a single experiment name (via
    :data:`Experiment`) or a list of names (via :data:`Experiments`); after
    the class-scoped ``run_experiment`` fixture runs, ``results`` holds the
    solution table (single name) or a mapping of name to solution table.
    """

    #: Experiment name(s) to run.
    name: NameType
    #: Solution table(s) populated by the ``run_experiment`` fixture.
    results: ResultType
    #: Model name per experiment recorded by the fetch phase (private).
    _candidate_model_names: ClassVar[dict[str, str]]

    @classmethod
    def fetch_experiment(cls, registry: Registry):
        """Run each experiment in ``cls.name`` and store solution tables in ``cls.results``.

        Args:
            registry: Hydra registry used to compose each run config. The
                composed config's ``build.model_name`` keys the model's
                solution table.
        """
        names = [cls.name] if isinstance(cls.name, str) else cls.name
        results = {}
        candidate_model_names = {}
        for name in names:
            config = registry.compose_experiment(name)
            model_name, results[name] = _internal.pick_result(
                sim_tools.simulate(cast("session_config.SimulationRun", config)), config.build.model_name
            )
            candidate_model_names[name] = model_name
        cls._candidate_model_names = candidate_model_names
        cls.results = cast(ResultType, results[cls.name] if isinstance(cls.name, str) else results)

    @pytest.fixture(autouse=True, scope="class")
    @classmethod
    def run_experiment(cls, registry: Registry):
        """Class-scoped fixture populating ``results`` before any test runs."""
        cls.fetch_experiment(registry)


# Single experiment: ``name`` is one experiment name, ``results`` its solution table.
Experiment = ExperimentT[str, pd.DataFrame]
# Multiple experiments: ``name`` is a list of names, ``results`` maps name to solution table.
Experiments = ExperimentT[list[str], dict[str, pd.DataFrame]]


class ExperimentReferenceT(
    ExperimentT[NameType, ResultType], _ReferenceComparisonMixin[ResultType]
):
    """Run an experiment for a candidate and a reference model.

    Requires the ``registry`` and ``reference_run_config`` pytest fixtures.
    The candidate experiment is composed from ``registry``'s default run
    config; the reference experiment with the same name is composed from the
    same ``registry`` with ``run_config=reference_run_config``. The two run
    configs own their own build config and run settings. Each side's model name is
    read from its composed config.
    """

    reference_results: ResultType
    #: Reference model name per experiment recorded by the fetch phase (private).
    _reference_model_names: ClassVar[dict[str, str]]

    @classmethod
    def fetch_reference_experiment(
        cls,
        registry: Registry,
        reference_run_config: RunConfig,
    ) -> None:
        """Run the experiment for both the candidate and reference models.

        Args:
            registry: Hydra registry used to compose both run configs.
            reference_run_config: Run config composing the reference experiment.
        """
        super().fetch_experiment(registry)
        names = [cls.name] if isinstance(cls.name, str) else cls.name
        reference_results = {}
        reference_model_names = {}
        for name in names:
            config = registry.compose_experiment(name, run_config=reference_run_config)
            model_name, reference_results[name] = _internal.pick_result(
                sim_tools.simulate(cast("session_config.SimulationRun", config)), config.build.model_name
            )
            reference_model_names[name] = model_name
        cls._reference_model_names = reference_model_names
        cls.reference_results = cast(
            ResultType,
            reference_results[cls.name] if isinstance(cls.name, str) else reference_results,
        )

    @pytest.fixture(autouse=True, scope="class")
    @classmethod
    def run_experiment(
        cls,
        registry: Registry,
        reference_run_config: RunConfig,
    ):
        """Class-scoped fixture populating candidate and reference results."""
        cls.fetch_reference_experiment(registry, reference_run_config)


# Single reference comparison: ``results`` and ``reference_results`` are solution tables.
ExperimentReference = ExperimentReferenceT[str, pd.DataFrame]
# Multiple reference comparisons: each result attribute maps name to solution table.
ExperimentsReference = ExperimentReferenceT[list[str], dict[str, pd.DataFrame]]


class ExperimentSweepT(ExperimentBase, Generic[NameType, SweepResultType]):
    """Sweep parameters across ``sweep_params`` via multirun simulate.

    Requires the ``registry`` pytest fixture (see :class:`ExperimentBase`);
    the multirun base config is the run config the swept experiment was
    registered with, resolved via ``registry.get_experiment_run_config(name)``.
    Each job's model name is read from its composed config.

    Subclasses set ``name`` to a single experiment name (via
    :data:`ExperimentSweep`) or a list of names (via
    :data:`ExperimentSweeps`), plus ``sweep_slots`` and/or ``sweep_params``
    (at least one is required; a sweep with neither raises ``ValueError``).
    After the class-scoped ``run_sweep`` fixture runs, ``results`` maps each
    cartesian-product tuple to its solution table (single name) or each name
    to such a mapping. Each tuple lists the ``sweep_slots`` option names in
    ``sweep_slots`` order, then the ``sweep_params`` values in insertion
    order::

        class TestGuidance(ExperimentSweep):
            name = "turn_left"
            sweep_slots = {"guidance": ["pn", "pp"]}
            sweep_params = {"phi": [0.1, 0.2]}

        # results keys: ("pn", 0.1), ("pn", 0.2), ("pp", 0.1), ("pp", 0.2)
        # with only sweep_slots, the keys are ("pn",), ("pp",)
    """

    #: Hydra package prefix of swept parameters, i.e. overrides are
    #: ``"<prefix>.<param>=<comma-separated values>"`` (one per entry).
    sweep_param_prefix: ClassVar[str] = "settings.parameters"
    #: Swept parameter names (relative to ``sweep_param_prefix``) mapped to
    #: the values swept over. Values must be Hydra-expressible: scalars
    #: (``bool``, ``int``, ``float``, ``str``, ``None``), ``dict`` (dict
    #: container, e.g. ``State`` as ``{"px": ..., "py": ..., "theta": ...}``),
    #: dataclass instances (coerced via ``asdict``, e.g. ``State(...)``),
    #: or ``tuple``/``list`` — mapped positionally onto the target's field
    #: names for mapping targets (e.g. ``(px, py, theta)`` for ``state_0``),
    #: serialized as a list container otherwise.
    sweep_params: ClassVar[dict[str, list[SweepValue]]] = {}
    #: Swept slot names mapped to the option names swept over; each becomes
    #: a ``build/slot/<name>=a,b`` override and its option names lead the
    #: result keys, ahead of the ``sweep_params`` values. Set this, or
    #: ``sweep_params``, or both.
    sweep_slots: ClassVar[dict[str, list[str]]] = {}

    #: Experiment name(s) to sweep.
    name: NameType
    #: Per-value solution table(s) populated by the ``run_sweep`` fixture.
    results: SweepResultType
    #: Candidate model names per experiment recorded by the sweep phase (private).
    _candidate_model_names: ClassVar[dict[str, list[str]]]
    #: Reference model names per experiment recorded by a reference sweep (private).
    _reference_model_names: ClassVar[dict[str, list[str]]]

    @classmethod
    def run_single_sweep(
        cls,
        name: str,
        registry: Registry,
        tmp_path_factory: pytest.TempPathFactory,
        run_config: RunConfig | None = None,
    ) -> dict[tuple[Hashable, ...], pd.DataFrame]:
        """Run one multirun sweep and map each parameter combination to its solution table.

        Args:
            name: Experiment name to sweep.
            registry: Hydra registry providing the experiment's base run
                config via ``get_experiment_run_config(name)``.
            tmp_path_factory: Pytest factory used for the sweep directory.
            run_config: Optional run config whose experiment is swept;
                ``None`` uses the registry's default.

        Returns:
            Mapping of cartesian-product tuple (``sweep_slots`` option names,
            then ``sweep_params`` values, each in insertion order) to solution table. Each table is attributed
            via its own job's composed config, so Hydra launch order does
            not affect the mapping.

        Raises:
            AssertionError: If the number of sweep results differs from
                the cartesian-product size.
            ValueError: If neither ``sweep_slots`` nor ``sweep_params`` is
                set; if a slot has no options or repeats one; if a job did
                not choose one of a slot's swept options; if distinct sweep values freeze to the same result
                key (e.g. ``True`` vs ``1``, or ``1`` vs ``1.0``, which
                compare equal as dict keys); if normalized sweep values
                are ambiguous; if a job's composed config matches no
                swept combination or matches twice; or if a job's composed
                config lacks ``build.model_name``.
        """
        plan = _internal._SweepPlan(
            cls.sweep_params,
            cls.sweep_param_prefix,
            name,
            registry,
            run_config=run_config,
            sweep_slots=cls.sweep_slots,
        )
        sweep_results = plan.launch(registry, tmp_path_factory)
        assert len(sweep_results) == len(plan.combos), (
            f"expected {len(plan.combos)} sweep results, got {len(sweep_results)}"
        )
        results = plan.attribute(sweep_results)
        if run_config is None:
            candidate_model_names = dict(getattr(cls, "_candidate_model_names", {}))
            candidate_model_names[name] = plan.model_names
            cls._candidate_model_names = candidate_model_names
        else:
            reference_model_names = dict(getattr(cls, "_reference_model_names", {}))
            reference_model_names[name] = plan.model_names
            cls._reference_model_names = reference_model_names
        return results

    @pytest.fixture(autouse=True, scope="class")
    @classmethod
    def run_sweep(cls, registry: Registry, tmp_path_factory: pytest.TempPathFactory):
        """Class-scoped fixture populating ``results`` before any test runs."""
        cls.fetch_sweep(registry, tmp_path_factory)

    @classmethod
    def fetch_sweep(cls, registry: Registry, tmp_path_factory: pytest.TempPathFactory) -> None:
        """Sweep each experiment in ``cls.name`` and store per-combination solution tables in ``cls.results``.

        Args:
            registry: Hydra registry providing each experiment's base run
                config via ``get_experiment_run_config(name)``.
            tmp_path_factory: Pytest factory used for the sweep directory.
        """
        names = [cls.name] if isinstance(cls.name, str) else cls.name
        results = {name: cls.run_single_sweep(name, registry, tmp_path_factory) for name in names}
        cls.results = cast(SweepResultType, results[cls.name] if isinstance(cls.name, str) else results)


# Single sweep: ``results`` maps each cartesian-product tuple to its solution table.
ExperimentSweep = ExperimentSweepT[str, dict[tuple[Hashable, ...], pd.DataFrame]]
# Multiple sweeps: ``results`` maps each experiment name to such a per-combination mapping.
ExperimentSweeps = ExperimentSweepT[list[str], dict[str, dict[tuple[Hashable, ...], pd.DataFrame]]]


class ExperimentSweepReferenceT(
    ExperimentSweepT[NameType, SweepResultType], _ReferenceComparisonMixin[SweepResultType]
):
    """Sweep an experiment for a candidate and a reference model.

    Requires the ``registry`` and ``reference_run_config`` pytest fixtures plus
    the builtin ``tmp_path_factory``. The reference sweep uses the same
    parameter combinations and result attribution as the candidate sweep but
    composes its base run config from the same ``registry`` with
    ``run_config=reference_run_config`` and writes to its own temporary sweep
    directory. Each job's model name is read from its composed config. The two
    run configs own their own build config and run settings.
    """

    reference_results: SweepResultType

    @classmethod
    def run_single_reference_sweep(
        cls,
        name: str,
        registry: Registry,
        reference_run_config: RunConfig,
        tmp_path_factory: pytest.TempPathFactory,
    ) -> dict[tuple[Hashable, ...], pd.DataFrame]:
        """Run one reference sweep by reusing the candidate sweep with a different base run config.

        Args:
            name: Experiment name to sweep in ``registry``.
            registry: Hydra registry providing the reference experiment's
                base run config via
                ``get_experiment_run_config(name, run_config=reference_run_config)``.
            reference_run_config: Run config composing the reference sweep.
            tmp_path_factory: Pytest factory used for the sweep directory.

        Returns:
            Mapping of cartesian-product tuple to reference solution table.
        """
        return super().run_single_sweep(
            name, registry, tmp_path_factory, run_config=reference_run_config
        )

    @classmethod
    def fetch_reference_sweep(
        cls,
        registry: Registry,
        reference_run_config: RunConfig,
        tmp_path_factory: pytest.TempPathFactory,
    ) -> None:
        """Sweep the experiment for both the candidate and reference models.

        Args:
            registry: Hydra registry providing each experiment's base run
                config via ``get_experiment_run_config(name)``.
            reference_run_config: Run config composing each reference
                experiment's base run config.
            tmp_path_factory: Pytest factory used for the sweep directories.
        """
        super().fetch_sweep(registry, tmp_path_factory)
        names = [cls.name] if isinstance(cls.name, str) else cls.name
        reference_results = {
            name: cls.run_single_reference_sweep(name, registry, reference_run_config, tmp_path_factory)
            for name in names
        }
        cls.reference_results = cast(
            SweepResultType,
            reference_results[cls.name] if isinstance(cls.name, str) else reference_results,
        )

    @pytest.fixture(autouse=True, scope="class")
    @classmethod
    def run_sweep(
        cls,
        registry: Registry,
        reference_run_config: RunConfig,
        tmp_path_factory: pytest.TempPathFactory,
    ):
        """Class-scoped fixture populating candidate and reference sweep results."""
        cls.fetch_reference_sweep(registry, reference_run_config, tmp_path_factory)


# Single reference sweep: both result attributes map each combination to its table.
ExperimentSweepReference = ExperimentSweepReferenceT[str, dict[tuple[Hashable, ...], pd.DataFrame]]
# Multiple reference sweeps: both result attributes map name to such a mapping.
ExperimentSweepsReference = ExperimentSweepReferenceT[
    list[str], dict[str, dict[tuple[Hashable, ...], pd.DataFrame]]
]
