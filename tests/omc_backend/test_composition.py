"""Composed builds for ``build.class_choices``: integration tests against OMC."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

import pytest

from mtools.errors import ConfigError, TranslationError
from mtools.internal.omc import build as build_module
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


def test_a_missing_slot_path_and_a_missing_class_are_config_errors_before_translation() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"h.nope": "Composition.Two", "h.c": "Composition.Nope", "h.c.inner": "Composition.Two"})
    assert exc.value.diagnostics.splitlines() == [
        "build.class_choices.h.c: class 'Composition.Nope' not found",
        "build.class_choices.h.nope: 'Composition.Holder' has no element 'nope'",
    ]
    assert str(exc.value).startswith("Invalid config for 'Composition.Top':")


def test_a_path_past_a_builtin_type_is_a_config_error() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"h.c.k.x": "Composition.Two"})
    assert exc.value.diagnostics == "build.class_choices.h.c.k.x: 'Real' has no element 'x'"


def test_a_path_under_a_class_defined_in_place_is_a_config_error() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"R.x": "Composition.Two"}, model_name="Composition.LongForm")
    assert exc.value.diagnostics == "build.class_choices.R.x: 'R' has no element 'x'"


def test_a_broken_chosen_class_is_a_translation_error_without_the_instance_trees() -> None:
    with pytest.raises(TranslationError) as exc:
        _composed({"h.c": "Composition.Broken"})
    assert "Base class Composition.Nowhere not found" in exc.value.diagnostics
    assert "$kind" not in exc.value.diagnostics


def test_a_missing_model_with_class_choices_is_the_builds_translation_error() -> None:
    with pytest.raises(TranslationError, match="Composition.Missing"):
        _composed({"h.c": "Composition.Two"}, model_name="Composition.Missing")


def test_a_model_name_with_a_space_and_class_choices_is_a_translation_error() -> None:
    with pytest.raises(TranslationError):
        _composed({"h.c": "Composition.Two"}, model_name="Composition.'My Top'")


def test_an_inspection_that_stops_early_with_exit_0_is_a_translation_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # An aborted .mos script can exit 0: stand in an omc that does so for the inspection only.
    omc = tmp_path / "omc"
    omc.write_text(f'#!/bin/sh\n[ "$1" = inspect.mos ] && exit 0\nexec {shutil.which("omc")} "$@"\n')
    omc.chmod(0o755)
    monkeypatch.setattr(build_module, "OMC", str(omc))
    monkeypatch.setenv("MTOOLS_NO_CACHE", "1")

    with pytest.raises(TranslationError):
        _composed({"h.c": "Composition.Two"})
