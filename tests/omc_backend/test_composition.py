"""Composed builds for ``build.class_choices``: integration tests against OMC."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from mtools.errors import ConfigError
from mtools.internal.omc.build import Build, build
from mtools.internal.omc.config import BuildConfig, RunSettings

MODEL = Path(__file__).parent / "models" / "Composition.mo"

ALL_KINDS = {
    "h.c": "Composition.Three",
    "h.M": "Composition.Two",
    "h.P": "Composition.Water",
    "h.wheels": "Composition.WithFilter",
    "h.wheels.filter": "Composition.FilterFive",
}


@pytest.fixture(scope="module")
def shared_work_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("composition-work")


@pytest.fixture(autouse=True)
def work_dir(shared_work_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """One work directory for the module: each composition is built once."""
    monkeypatch.setenv("MTOOLS_WORK_DIR", str(shared_work_dir))
    monkeypatch.delenv("MTOOLS_NO_CACHE", raising=False)
    monkeypatch.delenv("MTOOLS_KEEP_RUNS", raising=False)
    return shared_work_dir


def _composed(choices: dict[str, str], model_name: str = "Composition.Top") -> Build:
    return build(BuildConfig(model_path=MODEL, model_name=model_name, class_choices=choices))


def _last(build_: Build, **parameters: Any) -> dict[str, float]:
    result = build_.simulate(RunSettings(parameters=parameters))
    return {str(name): float(value) for name, value in result.iloc[-1].items()}


def test_without_class_choices_the_model_keeps_its_own_classes() -> None:
    last = _last(build(BuildConfig(model_path=MODEL, model_name="Composition.Top")))
    assert (last["h.cy"], last["h.my"], last["h.rho"], last["h.wy"]) == (1.0, 1.0, 1.0, 2.0)


def test_each_slot_kind_runs_the_chosen_class() -> None:
    last = _last(_composed(ALL_KINDS))
    assert (last["h.cy"], last["h.my"], last["h.rho"], last["h.wy"]) == (6.0, 20.0, 1000.0, 210.0)


def test_choices_in_any_order_give_the_same_build() -> None:
    reordered = dict(reversed(list(ALL_KINDS.items())))
    assert _composed(reordered).directory == _composed(ALL_KINDS).directory


def test_a_nested_slot_inside_a_chosen_class_slot() -> None:
    last = _last(_composed({"h.M": "Composition.WithFilter", "h.M.filter": "Composition.FilterFive"}))
    assert last["h.my"] == 105.0


def test_a_parameter_only_the_chosen_class_has_is_set_per_run(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        last = _last(_composed(ALL_KINDS), h={"m": {"onlyTwo": 7.0}})
    assert last["h.my"] == 7.0
    assert not [r for r in caplog.records if r.getMessage().startswith("Building a variant")]


def test_an_unknown_parameter_still_fails_with_its_config_path() -> None:
    with pytest.raises(ConfigError, match=r"settings\.parameters\.h\.m\.nope"):
        _composed(ALL_KINDS).simulate(RunSettings(parameters={"h": {"m": {"nope": 1.0}}}))


@pytest.mark.parametrize(("build_values", "expected"), [(None, 6.0), ({"h.c.n": "3"}, 9.0)], ids=["plain", "variant"])
def test_a_composed_build_keeps_the_models_solver_annotation(
    build_values: dict[str, str] | None, expected: float
) -> None:
    config = BuildConfig(model_path=MODEL, model_name="Composition.Euler", class_choices={"h.c": "Composition.Three"})
    composed = build(config, build_values)
    assert composed.experiment.solver == "euler"
    assert _last(composed)["h.cy"] == expected
