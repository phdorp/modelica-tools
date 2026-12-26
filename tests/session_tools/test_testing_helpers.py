"""Tests for the helpers of ``mtools.testing`` that test definitions share.

No simulation runs: the helpers read result tables built here, replace
fields of dataclass parameter trees, and compose parameters through a fake
registry or a real one. Covered behavior:

- ``signal_values`` / ``vector_values``: read one signal, or the indexed
  columns ``name[1]..name[size]`` of a vector signal, optionally resampled
  onto another time grid.
- ``replace_parameters``: return a copy of a dataclass parameter tree with
  fields replaced by dotted parameter path.
- ``experiment_parameters``: the parameters an experiment's composed run
  config sets, as the dataclass instance they were declared with.
"""

import dataclasses
from collections.abc import Hashable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from hydra_zen import ZenStore, builds
from omegaconf import II, MISSING, OmegaConf
from test_testing import FakeRegistry

import mtools.internal.testing as _internal
import mtools.testing as testing
from mtools.hydra_registry import HydraZenRegistry, SlotOption, SlotRef


def _results() -> pd.DataFrame:
    """A result table on the grid 0, 1, 2 s with a scalar and a 3-vector signal."""
    return pd.DataFrame(
        {
            "time": [0.0, 1.0, 2.0],
            "x": [0.0, 10.0, 30.0],
            "v[1]": [1.0, 2.0, 3.0],
            "v[2]": [4.0, 5.0, 6.0],
            "v[3]": [7.0, 8.0, 9.0],
        }
    )


def test_signal_values_reads_column():
    np.testing.assert_array_equal(testing.signal_values(_results(), "x"), [0.0, 10.0, 30.0])


def test_signal_values_resamples_onto_time():
    np.testing.assert_array_equal(
        testing.signal_values(_results(), "x", time=[0.5, 1.5]), [5.0, 20.0]
    )


@pytest.mark.parametrize("values", [[False, True, True], [1, 2, 3]])
def test_signal_values_resampling_non_float_signal_raises(values):
    results = pd.DataFrame({"time": [0.0, 1.0, 2.0], "mode": values})
    with pytest.raises(TypeError, match="mode"):
        testing.signal_values(results, "mode", time=[0.5])


def test_signal_values_reads_non_float_signal_without_time():
    results = pd.DataFrame({"time": [0.0, 1.0], "mode": [1, 2]})
    np.testing.assert_array_equal(testing.signal_values(results, "mode"), [1, 2])


@pytest.mark.parametrize("time", [-0.5, 2.5, float("nan")])
def test_signal_values_time_outside_result_raises(time):
    with pytest.raises(ValueError, match="time span"):
        testing.signal_values(_results(), "x", time=[time])


def test_signal_values_takes_value_after_event():
    results = pd.DataFrame({"time": [0.0, 1.0, 1.0, 2.0], "x": [0.0, 0.0, 5.0, 5.0]})
    np.testing.assert_array_equal(
        testing.signal_values(results, "x", time=results["time"]), [0.0, 5.0, 5.0, 5.0]
    )


def test_signal_values_keeps_an_event_a_step():
    results = pd.DataFrame({"time": [0.0, 1.0, 1.0, 2.0], "x": [0.0, 0.0, 5.0, 5.0]})
    np.testing.assert_array_equal(
        testing.signal_values(results, "x", time=[0.5, 0.9, 1.0, 1.5]), [0.0, 0.0, 5.0, 5.0]
    )


@pytest.mark.parametrize("times", [[0.0, 2.0, 1.0], []])
def test_signal_values_unusable_result_times_raise(times):
    results = pd.DataFrame({"time": times, "x": times}, dtype=float)
    with pytest.raises(ValueError, match="cannot resample 'x'"):
        testing.signal_values(results, "x", time=[0.5])


def test_signal_values_scalar_time_gives_one_entry():
    np.testing.assert_array_equal(testing.signal_values(_results(), "x", time=0.5), [5.0])


def test_vector_values_scalar_time_gives_one_row():
    np.testing.assert_array_equal(testing.vector_values(_results(), "v", 2, time=0.5), [[1.5, 4.5]])


@pytest.mark.parametrize("end", [3 * 0.1, 0.3 - 2**-54])
def test_signal_values_accepts_end_times_apart_by_rounding(end):
    results = pd.DataFrame({"time": [0.0, 0.3], "x": [0.0, 1.0]})
    np.testing.assert_allclose(testing.signal_values(results, "x", time=[end]), [1.0])


@pytest.mark.parametrize("read", [
    lambda results, **kwargs: testing.signal_values(results, "v[1]", **kwargs),
    lambda results, **kwargs: testing.vector_values(results, "v", 1, **kwargs)[:, 0],
], ids=["signal", "vector"])
def test_time_slack_sets_how_far_outside_the_span_counts_as_the_end(read):
    np.testing.assert_array_equal(read(_results(), time=[-0.05, 2.05], time_slack=0.1), [1.0, 3.0])
    with pytest.raises(ValueError, match="outside"):
        read(_results(), time=[2.2], time_slack=0.1)


def test_zero_time_slack_forgives_no_rounding():
    results = pd.DataFrame({"time": [0.0, 0.3], "x": [0.0, 1.0]})
    with pytest.raises(ValueError, match="outside"):
        testing.signal_values(results, "x", time=[3 * 0.1], time_slack=0.0)


@pytest.mark.parametrize("end", [0.7, 1.0])
def test_time_slack_includes_a_point_exactly_that_far_outside(end):
    results = pd.DataFrame({"time": [0.0, end], "x": [0.0, 1.0]})
    target = round(end + 0.1, 1)
    np.testing.assert_array_equal(testing.signal_values(results, "x", time=[target], time_slack=0.1), [1.0])


def test_time_outside_the_span_is_reported_in_full_with_the_setting():
    results = pd.DataFrame({"time": [0.0, 10.0], "x": [0.0, 1.0]})
    with pytest.raises(ValueError, match=r"time 10\.0000001 lies outside .*\[0\.0, 10\.0\].*time_slack"):
        testing.signal_values(results, "x", time=[10.0000001])


@pytest.mark.parametrize("slack", [-1.0, float("nan")])
def test_time_slack_must_not_be_negative(slack):
    with pytest.raises(ValueError, match="time_slack"):
        testing.signal_values(_results(), "x", time=[1.0], time_slack=slack)


def test_vector_values_stacks_indexed_columns():
    np.testing.assert_array_equal(
        testing.vector_values(_results(), "v", 3),
        [[1.0, 4.0, 7.0], [2.0, 5.0, 8.0], [3.0, 6.0, 9.0]],
    )


def test_vector_values_resamples_onto_time():
    np.testing.assert_array_equal(
        testing.vector_values(_results(), "v", 2, time=[0.5]), [[1.5, 4.5]]
    )


def test_vector_values_missing_column_raises_key_error():
    with pytest.raises(KeyError, match=r"v\[4\]"):
        testing.vector_values(_results(), "v", 4)


@dataclasses.dataclass
class _Engine:
    thrust: float = 1.0
    impulse: float = 2.0


@dataclasses.dataclass
class _Vehicle:
    mass: float = 10.0
    engine: _Engine = dataclasses.field(default_factory=_Engine)


def test_replace_parameters_replaces_top_level_field():
    assert testing.replace_parameters(_Vehicle(), {"mass": 20.0}) == _Vehicle(mass=20.0)


def test_replace_parameters_replaces_nested_field():
    assert testing.replace_parameters(_Vehicle(), {"engine.thrust": 5.0}).engine.thrust == 5.0


def test_replace_parameters_applies_every_path():
    replaced = testing.replace_parameters(_Vehicle(), {"engine.thrust": 5.0, "mass": 20.0})
    assert (replaced.engine.thrust, replaced.mass) == (5.0, 20.0)


def test_replace_parameters_keeps_unnamed_fields():
    replaced = testing.replace_parameters(_Vehicle(), {"engine.thrust": 5.0})
    assert (replaced.engine.impulse, replaced.mass) == (2.0, 10.0)


def test_replace_parameters_leaves_input_unchanged():
    params = _Vehicle()
    testing.replace_parameters(params, {"engine.thrust": 5.0})
    assert params == _Vehicle()


def test_replace_parameters_unknown_field_raises():
    with pytest.raises(TypeError, match="drag"):
        testing.replace_parameters(_Vehicle(), {"engine.drag": 5.0})


class _ParameterRegistry(FakeRegistry):
    """Registry double: composes each experiment to ``settings.parameters`` of a ``_Vehicle``."""

    @property
    def composed(self) -> list[str]:
        return [call["compose_experiment"] for call in self.calls]

    def compose_experiment(self, name, run_config=None, overrides=None):
        self.calls.append({"compose_experiment": name, "overrides": overrides})
        mass = len(name) if run_config is None else len(run_config)
        return OmegaConf.create({"settings": {"parameters": OmegaConf.structured(_Vehicle(mass=mass))}})


def test_experiment_parameters_converts_composed_parameters():
    params = testing.experiment_parameters(_ParameterRegistry(), "heavy")
    assert params == _Vehicle(mass=5.0)


def test_experiment_parameters_composes_once_per_name():
    registry = _ParameterRegistry()
    testing.experiment_parameters(registry, "a")
    testing.experiment_parameters(registry, "a")
    testing.experiment_parameters(registry, "bb")
    assert registry.composed == ["a", "bb"]


def test_experiment_parameters_returns_a_copy_of_the_cached_parameters():
    registry = _ParameterRegistry()
    first = testing.experiment_parameters(registry, "a")
    first.engine.thrust = 99.0
    assert testing.experiment_parameters(registry, "a") == _Vehicle(mass=1.0)
    assert registry.composed == ["a"]


def test_experiment_parameters_composes_with_run_config():
    registry = _ParameterRegistry()
    testing.experiment_parameters(registry, "a")
    params = testing.experiment_parameters(registry, "a", run_config="reference")
    assert params == _Vehicle(mass=9.0)


def test_experiment_parameters_composes_with_slot_options():
    registry = _ParameterRegistry()
    testing.experiment_parameters(registry, "a", slots={"law": "pn", "body": "rigid"})
    assert registry.calls[-1]["overrides"] == ["build/slot/body=rigid", "build/slot/law=pn"]


def test_experiment_parameters_composes_once_per_slot_choice():
    registry = _ParameterRegistry()
    for option in ["pn", "pn", "pp"]:
        testing.experiment_parameters(registry, "a", slots={"law": option})
    assert [call["overrides"] for call in registry.calls] == [["build/slot/law=pn"], ["build/slot/law=pp"]]


@dataclasses.dataclass
class _State:
    px: float = 0.0
    py: float = 0.0


@dataclasses.dataclass
class _Body:
    k: float = 1.0


@dataclasses.dataclass
class _LagBody(_Body):
    tau: float = MISSING


@dataclasses.dataclass
class _Pair:
    first: _State = dataclasses.field(default_factory=_State)
    second: float = 0.0


@dataclasses.dataclass
class _Gains:
    pass


@dataclasses.dataclass
class _KnGains(_Gains):
    k: float = 0.0
    n: float = 0.0


@dataclasses.dataclass
class _NkGains(_Gains):
    n: float = 0.0
    k: float = 0.0


@dataclasses.dataclass
class _Case:
    phi: float = 0.5
    twice: float = II(".phi")
    required: float = MISSING
    state: _State = dataclasses.field(default_factory=_State)
    body: _Body = dataclasses.field(default_factory=_Body)
    gains: _Gains = dataclasses.field(default_factory=_Gains)
    pair: _Pair = dataclasses.field(default_factory=_Pair)
    states: list[_State] = dataclasses.field(default_factory=list)
    extra: Any = None


@pytest.fixture(scope="module")
def case_registry():
    """A real registry: experiment ``case`` with a required parameter and a slot with options."""
    registry = HydraZenRegistry(ZenStore())
    registry.register_slot(
        SlotRef("body", _Body),
        {"plain": "Lib.Plain", "lag": SlotOption("Lib.Lag", _LagBody())},
        default="plain",
    )
    registry.register_slot(
        SlotRef("gains", _Gains),
        {"kn": SlotOption("Lib.Kn", _KnGains()), "nk": SlotOption("Lib.Nk", _NkGains())},
        default="kn",
    )
    registry.register_group_option("settings/parameters", "base", _Case(), default=True)
    base = registry.create_run(
        model_name="M",
        model_path=Path("M.mo"),
        include_experiment_group=True,
        name="default",
    )
    registry.register_experiment(name="case", base_run_config=base, overrides={"settings/parameters": _Case()})
    return registry


@dataclasses.dataclass
class _Built:
    k: float = 1.0


@pytest.mark.parametrize("nested", [False, True], ids=["parameters", "field"])
def test_experiment_parameters_instantiates_built_configs_as_a_job_does(nested):
    @dataclasses.dataclass
    class _Holder:
        part: Any = dataclasses.field(default_factory=builds(_Built, populate_full_signature=True))

    registry = HydraZenRegistry(ZenStore())
    parameters = _Holder() if nested else builds(_Built, populate_full_signature=True)()
    registry.register_group_option("settings/parameters", "base", parameters, default=True)
    base = registry.create_run(
        model_name="M", model_path=Path("M.mo"), include_experiment_group=True, name="default"
    )
    registry.register_experiment(name="built", base_run_config=base, overrides={"settings/parameters": parameters})

    params = testing.experiment_parameters(registry, "built")

    assert (params.part if nested else params) == _Built(k=1.0)


def test_experiment_parameters_accepts_the_parts_of_a_result_key(case_registry: HydraZenRegistry) -> None:
    key: tuple[Hashable, ...] = ("lag", 1.0, 2.0)
    slots = dict(zip(["body"], key))
    values = dict(zip(["required", "body.tau"], key[len(slots) :], strict=True))

    params = testing.experiment_parameters(case_registry, "case", slots=slots, values=values)

    assert params.body == _LagBody(tau=2.0)


def test_experiment_parameters_composes_a_required_swept_value(case_registry):
    params = testing.experiment_parameters(case_registry, "case", values={"required": 3.0})
    assert params.required == 3.0


def test_experiment_parameters_derives_from_a_swept_value(case_registry):
    params = testing.experiment_parameters(case_registry, "case", values={"required": 1.0, "phi": 1.0})
    assert params.twice == 1.0


def test_experiment_parameters_composes_a_slot_only_value(case_registry):
    params = testing.experiment_parameters(
        case_registry, "case", slots={"body": "lag"}, values={"required": 1.0, "body.tau": 2.0}
    )
    assert params.body == _LagBody(tau=2.0)


@pytest.mark.parametrize(
    "value",
    [
        {"px": 1.0, "py": 2.0},
        _State(1.0, 2.0),
        (1.0, 2.0),
        [1.0, 2.0],
        _internal._to_hashable({"px": 1.0, "py": 2.0}),
    ],
    ids=["dict", "dataclass", "tuple", "list", "frozen-dict"],
)
def test_experiment_parameters_composes_every_form_of_a_sweep_value(case_registry, value):
    params = testing.experiment_parameters(case_registry, "case", values={"required": 1.0, "state": value})
    assert params.state == _State(1.0, 2.0)


def test_experiment_parameters_composes_equal_values_of_distinct_types_apart(case_registry):
    composed = [
        testing.experiment_parameters(case_registry, "case", values={"required": 1.0, "extra": value}).extra
        for value in (1, 1.0, True)
    ]
    assert [type(value) for value in composed] == [int, float, bool]


@pytest.mark.parametrize(
    "mapping, sequence",
    [({"a": 1.0, "b": 2.0}, (("a", 1.0), ("b", 2.0))), ({}, ())],
    ids=["pairs", "empty"],
)
def test_experiment_parameters_composes_a_frozen_dict_apart_from_a_tuple(case_registry, mapping, sequence):
    composed = [
        testing.experiment_parameters(case_registry, "case", values={"required": 1.0, "extra": value}).extra
        for value in (_internal._to_hashable(mapping), sequence)
    ]
    assert composed == [mapping, [list(pair) for pair in sequence]]


def test_experiment_parameters_applies_overlapping_values_in_the_given_order(case_registry):
    whole_first = {"required": 1.0, "state": _State(1.0, 2.0), "state.px": 5.0}
    field_first = {"required": 1.0, "state.px": 5.0, "state": _State(1.0, 2.0)}
    composed = [
        testing.experiment_parameters(case_registry, "case", values=values).state.px
        for values in (whole_first, field_first)
    ]
    assert composed == [5.0, 1.0]


@pytest.mark.parametrize(
    "slots, param, value",
    [
        ({}, "pair", (_State(1.0, 2.0), 3.0)),
        ({}, "pair", ({"px": 1.0, "py": 2.0}, 3.0)),
        ({}, "states", [_State(1.0, 2.0), _State(3.0, 4.0)]),
        ({}, "extra", {"a": 1.0, "b": {"c": 2.0}}),
        ({}, "extra", [[_State(1.0, 2.0)], ({},)]),
        ({}, "extra", (("a", 1.0), ("b", 2.0))),
        ({"gains": "kn"}, "gains", (1.0, 2.0)),
        ({"gains": "nk"}, "gains", (1.0, 2.0)),
    ],
    ids=["dataclass-in-positional", "dict-in-positional", "dataclasses-in-list", "dict-in-any",
         "nested-in-any", "pairs-in-any", "first-option", "reordered-option"],
)
@pytest.mark.parametrize("form", ["raw", "result-key"])
def test_experiment_parameters_matches_the_sweep_job(case_registry, slots, param, value, form):
    plan = _internal._SweepPlan(
        {"required": [1.0], param: [value]},
        "settings.parameters",
        "case",
        case_registry,
        sweep_slots={name: [option] for name, option in slots.items()},
    )
    job = case_registry.compose_experiment("case", overrides=plan.build_overrides()[1:])
    key = plan.frozen_combos[0][len(slots) :] if form == "result-key" else (1.0, value)

    params = testing.experiment_parameters(
        case_registry, "case", slots=slots, values=dict(zip(plan.params, key, strict=True))
    )

    assert params == OmegaConf.to_object(job.settings.parameters)
