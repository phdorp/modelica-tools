"""Composed builds for ``build.class_choices``: integration tests against OMC."""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from mtools.errors import ConfigError, TranslationError
from mtools.internal.omc import build as build_module
from mtools.internal.omc.build import Build, build
from mtools.internal.omc.config import BuildConfig, RunSettings, Target
from mtools.internal.omc.script import wrapper_class_name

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


@pytest.fixture
def omc_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[], list[str]]:
    """Builds uncached with an omc that records the name of each script it runs."""
    log = tmp_path / "scripts.log"
    omc = tmp_path / "omc"
    omc.write_text(f'#!/bin/sh\necho "$1" >> {log}\nexec {shutil.which("omc")} "$@"\n')
    omc.chmod(0o755)
    monkeypatch.setattr(build_module, "OMC", str(omc))
    monkeypatch.setenv("MTOOLS_NO_CACHE", "1")
    return lambda: log.read_text().split()


def _last(build_: Build, **parameters: Any) -> dict[str, float]:
    result = build_.simulate(RunSettings(parameters=parameters))
    return {str(name): float(value) for name, value in result.iloc[-1].items()}


def test_without_class_choices_the_model_keeps_its_own_classes() -> None:
    last = _last(build(BuildConfig(model_path=MODEL, model_name="Composition.Top")))
    assert (last["h.cy"], last["h.my"], last["h.rho"], last["h.wy"]) == (1.0, 1.0, 1.0, 2.0)


def test_each_slot_kind_runs_the_chosen_class() -> None:
    last = _last(_composed(ALL_KINDS))
    assert (last["h.cy"], last["h.my"], last["h.rho"], last["h.wy"]) == (6.0, 20.0, 1000.0, 210.0)


def test_choices_in_any_order_give_the_same_build(monkeypatch: pytest.MonkeyPatch) -> None:
    cached = _composed(ALL_KINDS)
    reordered = dict(reversed(list(ALL_KINDS.items())))  # nested slots before their parents
    assert _composed(reordered).directory == cached.directory

    monkeypatch.setenv("MTOOLS_NO_CACHE", "1")  # a hit would not compose the reordered choices at all
    with _composed(reordered) as rebuilt:
        assert _last(rebuilt) == _last(cached)


def test_a_nested_slot_inside_a_chosen_class_slot() -> None:
    last = _last(_composed({"h.M": "Composition.WithFilter", "h.M.filter": "Composition.FilterFive"}))
    assert last["h.my"] == 105.0


@pytest.mark.parametrize(
    ("path", "output", "expected"),
    [("d.M.filter", "d.my", 105.0), ("d.P.F", "d.fg", 5.0), ("d.InPlace.filter", "d.iy", 5.0)],
    ids=["model", "package", "defined-in-place"],
)
def test_a_slot_under_a_class_slot_that_keeps_its_default(path: str, output: str, expected: float) -> None:
    assert _last(_composed({path: "Composition.FilterFive"}, model_name="Composition.DefaultsTop"))[output] == expected


@pytest.mark.parametrize(
    ("model_name", "class_choices", "output"),
    [
        ("ByExtends", {"M.extra": "Composition.FilterFive"}, "my"),
        ("ByShortClass", {"n.M.extra": "Composition.FilterFive"}, "n.my"),
        ("ByShortClass", {"N.M.extra": "Composition.FilterFive"}, "n.my"),
        ("ByDeclaration", {"c": "Composition.Holder", "c.M.extra": "Composition.FilterFive"}, "c.my"),
    ],
    ids=["extends", "component-of-short-class", "short-class", "chosen-slot"],
)
def test_a_path_follows_the_class_that_a_modification_redeclares(
    model_name: str, class_choices: dict[str, str], output: str
) -> None:
    assert _last(_composed(class_choices, model_name=f"Composition.Redeclared.{model_name}"))[output] == 5.0


def test_a_path_follows_a_package_that_a_component_modification_redeclares() -> None:
    _composed({"d.P.G": "Composition.FilterFive"}, model_name="Composition.Redeclared.ByComponent")


def test_a_wrong_path_past_a_redeclared_slot_names_the_new_class() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"M.nope": "Composition.Two", "T.x": "Composition.Two"}, model_name="Composition.Redeclared.ByExtends")
    assert exc.value.diagnostics.splitlines() == [
        "build.class_choices.M.nope: 'Composition.Extended' has no element 'nope'",
        "build.class_choices.T.x: 'Real' has no element 'x'",
    ]


@pytest.mark.parametrize(
    ("model_name", "class_choices"),
    [
        ("Top", {"h.M.extra": "Composition.FilterFive"}),
        ("Sys", {"M": "Composition.Extended", "h.M.extra": "Composition.FilterFive"}),
        ("TopInherited", {"h.M.extra": "Composition.FilterFive"}),
        ("TopEnclosed", {"i.h.M.extra": "Composition.FilterFive"}),
        ("TopTwice", {"s.h.M.extra": "Composition.FilterFive"}),
        ("Twice", {"N": "Composition.Extended", "s.h.M.extra": "Composition.FilterFive"}),
        ("TopMember", {"h.M.extra": "Composition.FilterFive"}),
        ("Member", {"Q": "Composition.RichPackaged", "h.M.extra": "Composition.FilterFive"}),
    ],
    ids=["outer", "chosen", "inherited", "enclosing", "twice", "twice-chosen", "package", "package-chosen"],
)
def test_a_path_follows_a_slot_that_a_redeclaration_passes_on(model_name: str, class_choices: dict[str, str]) -> None:
    assert _last(_composed(class_choices, model_name=f"Composition.Propagated.{model_name}"))["my"] == 5.0


@pytest.mark.parametrize(
    ("model_name", "class_choices", "class_name"),
    [
        ("Top", {}, "Composition.Extended"),
        ("Sys", {"M": "Composition.Extended"}, "Composition.Extended"),
        ("Sys", {"M": "Composition.Two"}, "Composition.Two"),
        ("Sys", {}, "Composition.One"),
    ],
    ids=["outer", "chosen", "chosen-without-it", "default"],
)
def test_a_wrong_path_past_a_passed_on_slot_names_the_class_in_effect(
    model_name: str, class_choices: dict[str, str], class_name: str
) -> None:
    with pytest.raises(ConfigError) as exc:
        choices = {**class_choices, "h.M.nope": "Composition.Two"}
        _composed(choices, model_name=f"Composition.Propagated.{model_name}")
    assert exc.value.diagnostics == f"build.class_choices.h.M.nope: '{class_name}' has no element 'nope'"


def test_a_redeclaration_names_the_class_that_is_visible_where_it_is_written() -> None:
    model_name = "Composition.Lexical.Outer.Derived"
    composed = _composed({"h.M.extra": "Composition.MarkedFilter"}, model_name=model_name)
    assert "h.m.extra.mark" in composed.variables


def test_a_redeclaration_does_not_name_a_class_of_a_derived_class() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"h.M.extra": "Composition.MarkedFilter"}, model_name="Composition.Lexical.Own.Derived")
    assert exc.value.diagnostics == "build.class_choices.h.M.extra: 'Composition.Lexical.Own.M' has no element 'extra'"


def test_a_missing_class_of_a_passed_on_slot_is_reported_once() -> None:
    with pytest.raises(ConfigError) as exc:
        choices = {"M": "Composition.Nope", "h.M.extra": "Composition.FilterFive"}
        _composed(choices, model_name="Composition.Propagated.Sys")
    assert exc.value.diagnostics == "build.class_choices.M: class 'Composition.Nope' not found"


def test_a_slot_redeclared_as_itself_fails_without_recursing() -> None:
    with pytest.raises((ConfigError, TranslationError)):
        _composed({"M.nope": "Composition.Two"}, model_name="Composition.Propagated.Itself")


def test_a_redeclaration_that_cannot_be_looked_up_leaves_the_declared_class() -> None:
    model_name = "Composition.Redeclared.ByLongClass"
    assert _last(_composed({"n.M.filter": "Composition.FilterFive"}, model_name=model_name))["n.my"] == 105.0


@pytest.mark.parametrize(
    ("model_name", "class_choices", "slot", "element"),
    [
        ("Typed", {"M": "Composition.Extended"}, "m.extra", "m.extra"),
        ("Typed", {"M": "Composition.Extended"}, "n.extra", "n.extra"),
        ("Typed", {"M": "Composition.Extended"}, "N.extra", "n.extra"),
        ("Typed", {"P": "Composition.ExtraLibrary"}, "f.extra", "f.extra"),
        ("Typed", {"P": "Composition.ExtraLibrary"}, "q.extra", "q.extra"),
        ("Typed", {"P": "Composition.ExtraLibrary"}, "Q.extra", "q.extra"),
        ("TypedTop", {"t.M": "Composition.Extended"}, "t.m.extra", "t.m.extra"),
        ("Typed", {"M": "Composition.Extended", "m.extra": "Composition.ExtraFilter"}, "m.extra.extra", "m.extra.extra"),
    ],
    ids=["component", "of-short-class", "short-class", "package", "of-package-member", "package-member", "nested", "twice"],
)
def test_a_path_names_an_element_that_only_the_class_chosen_for_a_class_slot_has(
    model_name: str, class_choices: dict[str, str], slot: str, element: str
) -> None:
    choices = {**class_choices, slot: "Composition.MarkedFilter"}
    composed = _composed(choices, model_name=f"Composition.{model_name}")
    assert [name for name in composed.variables if name.endswith(".mark")] == [f"{element}.mark"]


@pytest.mark.parametrize(
    ("path", "class_name", "problem"),
    [
        ("m.nope", "Composition.FilterFive", "has no element 'nope'"),
        ("m.extra", "Composition.Nope", "has no element 'extra'"),
        ("t.N.extra", "Composition.FilterFive", "has no element 'N'"),
    ],
    ids=["no-element", "no-class", "short-class-of-a-component"],
)
def test_a_path_that_names_no_element_of_the_chosen_class_stays_a_config_error(
    path: str, class_name: str, problem: str
) -> None:
    model_name, prefix = ("Composition.TypedTop", "t.") if path.startswith("t.") else ("Composition.Typed", "")
    with pytest.raises(ConfigError) as exc:
        _composed({f"{prefix}M": "Composition.Extended", path: class_name}, model_name=model_name)
    assert exc.value.diagnostics.startswith(f"build.class_choices.{path}: ")
    assert exc.value.diagnostics.endswith(problem)


def test_a_slot_under_a_disabled_component() -> None:
    _composed({"d.off.filter": "Composition.FilterFive"}, model_name="Composition.DefaultsTop")


def test_choices_whose_paths_are_expanded_take_one_inspection(omc_runs: Callable[[], list[str]]) -> None:
    with _composed(ALL_KINDS):
        assert omc_runs() == ["inspect.mos", "build.mos"]


def test_each_unexpanded_class_on_a_path_takes_a_further_inspection(omc_runs: Callable[[], list[str]]) -> None:
    with _composed({"Nested.M.filter": "Composition.FilterFive"}, model_name="Composition.DefaultsTop") as composed:
        assert omc_runs() == ["inspect.mos", "inspect.mos", "inspect.mos", "build.mos"]
        assert _last(composed)["n.my"] == 105.0


def test_problems_found_in_different_inspections_are_reported_together_in_path_order() -> None:
    choices = {"d.zzz": "Composition.Two", "d.M.nope": "Composition.Two", "d.T.x": "Composition.Two"}
    with pytest.raises(ConfigError) as exc:
        _composed(choices, model_name="Composition.DefaultsTop")
    assert exc.value.diagnostics.splitlines() == [
        "build.class_choices.d.M.nope: 'Composition.WithFilter' has no element 'nope'",
        "build.class_choices.d.T.x: 'Real' has no element 'x'",
        "build.class_choices.d.zzz: 'Composition.Defaults' has no element 'zzz'",
    ]


def test_a_parameter_only_the_chosen_class_has_is_set_per_run(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        last = _last(_composed(ALL_KINDS), h={"m": {"onlyTwo": 7.0}})
    assert last["h.my"] == 7.0
    assert not [r for r in caplog.records if r.getMessage().startswith("Building a variant")]


def test_an_unknown_parameter_still_fails_with_its_config_path() -> None:
    with pytest.raises(ConfigError, match=r"settings\.parameters\.h\.m\.nope"):
        _composed(ALL_KINDS).simulate(RunSettings(parameters={"h": {"m": {"nope": 1.0}}}))


@pytest.mark.parametrize(("build_values", "expected"), [(None, 6.0), ({"h.c.n": "3"}, 9.0)], ids=["plain", "variant"])
@pytest.mark.parametrize("model_name", ["Composition.Euler", "Composition.Derived.Stepped"], ids=["own", "inherited"])
def test_a_composed_build_keeps_the_models_solver_annotation(
    model_name: str, build_values: dict[str, str] | None, expected: float
) -> None:
    config = BuildConfig(model_path=MODEL, model_name=model_name, class_choices={"h.c": "Composition.Three"})
    composed = build(config, build_values)
    assert composed.experiment.solver == "euler"
    assert _last(composed)["h.cy"] == expected


@pytest.mark.parametrize("build_values", [None, {"h.c.n": "3"}], ids=["plain", "variant"])
@pytest.mark.parametrize("model_name", ["Composition.Extras.Timed", "Composition.Derived.Timed"], ids=["own", "inherited"])
def test_a_composed_build_keeps_the_models_experiment_annotation(
    model_name: str, build_values: dict[str, str] | None
) -> None:
    config = BuildConfig(model_path=MODEL, model_name=model_name, class_choices={"h.c": "Composition.Three"})
    composed = build(config, build_values)
    experiment = composed.experiment
    assert (experiment.start_time, experiment.stop_time, experiment.interval) == (0.5, 2.0, 0.25)
    assert experiment.tolerance == 1e-4
    times = composed.simulate(RunSettings())["time"]
    assert sorted(set(times.round(9))) == [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0]


def test_a_chosen_class_is_not_shadowed_by_a_local_name() -> None:
    last = _last(_composed({"c": "Alt.Impl", "M": "Alt.Impl"}, model_name="Composition.Shadow"))
    assert (last["c.y"], last["m.y"]) == (8.0, 8.0)


def test_a_chosen_class_reached_through_inheritance_is_built() -> None:
    choices = {
        "h.c": "Composition.Derived.Four",
        "h.M": "Composition.Derived.Filtered",
        "h.M.filter": "Composition.FilterFive",
    }
    last = _last(_composed(choices))
    assert (last["h.cy"], last["h.my"]) == (4.0, 105.0)


@pytest.mark.parametrize("class_name", ["Composition.Derived.Nope", "Composition.Holder.c", "Composition.Holder.c.k", "Real", "Clock"])
def test_a_choice_that_names_no_class_is_reported_as_not_found(class_name: str) -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"h.c": class_name, "h.nope": "Composition.Two"})
    assert exc.value.diagnostics.splitlines() == [
        f"build.class_choices.h.c: class '{class_name}' not found",
        "build.class_choices.h.nope: 'Composition.Holder' has no element 'nope'",
    ]


@pytest.mark.parametrize("build_values", [None, {"p": "3"}], ids=["plain", "variant"])
def test_a_composed_build_keeps_the_models_compiler_options(build_values: dict[str, str] | None) -> None:
    plain = build(BuildConfig(model_path=MODEL, model_name="Composition.Flags"))
    config = BuildConfig(model_path=MODEL, model_name="Composition.Flags", class_choices={"h.c": "Composition.Three"})
    composed = build(config, build_values)
    assert not plain.variables["p"].changeable  # the annotation's -d=evaluateAllParameters
    assert not composed.variables["p"].changeable
    assert _last(composed)["h.cy"] == 6.0


def test_a_composed_build_of_an_inherited_model_keeps_its_compiler_options() -> None:
    composed = _composed({"h.c": "Composition.Three"}, model_name="Composition.Derived.Flagged")
    assert not composed.variables["p"].changeable  # the annotation's -d=evaluateAllParameters


def test_a_plain_variant_keeps_the_models_compiler_options() -> None:
    variant = build(BuildConfig(model_path=MODEL, model_name="Composition.Flags"), {"p": "3"})
    assert not variant.variables["h.c.k"].changeable  # the annotation's -d=evaluateAllParameters


def test_a_plain_variant_keeps_the_models_solver_annotation() -> None:
    variant = build(BuildConfig(model_path=MODEL, model_name="Composition.Euler"), {"h.c.k": "2"})
    assert variant.experiment.solver == "euler"


def test_a_plain_variant_takes_one_omc_process_as_a_plain_build_does(omc_runs: Callable[[], list[str]]) -> None:
    with build(BuildConfig(model_path=MODEL, model_name="Composition.Flags")):
        assert omc_runs() == ["build.mos"]
    with build(BuildConfig(model_path=MODEL, model_name="Composition.Flags"), {"p": "3"}):
        assert omc_runs() == ["build.mos", "build.mos"]


@pytest.mark.parametrize(
    "model_name",
    ["Composition.Flags", "Composition.BracedFlags", "Composition.MarkedFlags"],
    ids=["escapes", "braces", "markers"],
)
def test_a_plain_variant_carries_the_models_compiler_options_unchanged(
    model_name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Stand in an omc whose build script ends by printing the annotations of the model and the variant.
    queries, log, omc = tmp_path / "queries.mos", tmp_path / "stdout.log", tmp_path / "omc"
    names = (model_name, wrapper_class_name(model_name, "variant"))
    queries.write_text("".join(f"getNamedAnnotation({name}, __OpenModelica_commandLineOptions);\n" for name in names))
    omc.write_text(
        f'#!/bin/sh\ncat {queries} >> "$1"\n{shutil.which("omc")} "$@" > {log}\nstatus=$?\ncat {log}\nexit $status\n'
    )
    omc.chmod(0o755)
    monkeypatch.setattr(build_module, "OMC", str(omc))
    monkeypatch.setenv("MTOOLS_NO_CACHE", "1")

    with build(BuildConfig(model_path=MODEL, model_name=model_name), {"p": "3"}):
        of_model, of_variant = log.read_text().splitlines()[-2:]
    assert "--zeroMQFileSuffix=" in of_model
    assert of_variant == of_model


def test_a_plain_variant_ignores_inherited_compiler_options_as_a_plain_build_does() -> None:
    config = BuildConfig(model_path=MODEL, model_name="Composition.InheritedFlags")
    assert build(config).variables["p"].changeable
    assert build(config, {"p": "3"}).variables["h.c.k"].changeable


def test_a_failed_inspection_without_the_cache_leaves_no_run_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MTOOLS_WORK_DIR", str(tmp_path))
    monkeypatch.setenv("MTOOLS_NO_CACHE", "1")
    with pytest.raises(ConfigError):
        _composed({"h.nope": "Composition.Two"})
    assert not list((tmp_path / "runs").glob("*"))


def test_a_missing_slot_path_and_a_missing_class_are_config_errors_before_translation() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"h.nope": "Composition.Two", "h.c": "Composition.Nope", "h.c.inner": "Composition.Two"})
    assert exc.value.diagnostics.splitlines() == [
        "build.class_choices.h.c: class 'Composition.Nope' not found",
        "build.class_choices.h.nope: 'Composition.Holder' has no element 'nope'",
    ]
    assert str(exc.value).startswith("Invalid config for 'Composition.Top':")


@pytest.mark.parametrize("name", ["Inner", "Long"])
@pytest.mark.parametrize(
    ("path", "owner"), [("m", "Composition.Fixed"), ("s", "Composition.ShortFixed")], ids=["class", "short-class"]
)
def test_a_class_that_is_not_replaceable_is_reported_as_such(path: str, owner: str, name: str) -> None:
    choices = {f"{path}.{name}": "Composition.Two", f"{path}.Nope": "Composition.Two"}
    with pytest.raises(ConfigError) as exc:
        _composed(choices, model_name="Composition.HoldsFixed")
    assert exc.value.diagnostics.splitlines() == [
        f"build.class_choices.{path}.{name}: '{name}' is not replaceable",
        f"build.class_choices.{path}.Nope: '{owner}' has no element 'Nope'",
    ]


def test_a_class_that_is_not_replaceable_and_cannot_be_instantiated_is_a_missing_element() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"o.Bad": "Composition.Two"}, model_name="Composition.OwnsBad")
    assert exc.value.diagnostics == "build.class_choices.o.Bad: 'Composition.HoldsBad' has no element 'Bad'"


def test_a_class_that_cannot_be_instantiated_does_not_hide_one_that_is_not_replaceable() -> None:
    choices = {"m.Inner": "Composition.Two", "o.Bad": "Composition.Two"}
    with pytest.raises(ConfigError) as exc:
        _composed(choices, model_name="Composition.HoldsBoth")
    assert exc.value.diagnostics.splitlines() == [
        "build.class_choices.m.Inner: 'Inner' is not replaceable",
        "build.class_choices.o.Bad: 'Composition.HoldsBad' has no element 'Bad'",
    ]


def test_a_valid_choice_costs_no_inspection_for_a_class_that_is_not_replaceable(
    omc_runs: Callable[[], list[str]],
) -> None:
    choices = {"M": "Composition.Extended", "m.extra": "Composition.MarkedFilter"}
    with _composed(choices, model_name="Composition.Typed"):
        assert omc_runs() == ["inspect.mos", "inspect.mos", "build.mos"]


def test_a_path_through_a_class_that_is_not_replaceable_is_not_followed() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"m.Inner.nope": "Composition.Two"}, model_name="Composition.HoldsFixed")
    assert exc.value.diagnostics == "build.class_choices.m.Inner.nope: 'Composition.Fixed' has no element 'Inner'"


def test_a_replaceable_class_beside_those_that_are_not_is_chosen() -> None:
    composed = _composed({"m.Slot": "Composition.Two"}, model_name="Composition.HoldsFixed")
    assert composed.directory.is_dir()


def test_a_path_past_a_builtin_type_is_a_config_error() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"h.c.k.x": "Composition.Two"})
    assert exc.value.diagnostics == "build.class_choices.h.c.k.x: 'Real' has no element 'x'"


def test_a_path_under_a_class_defined_in_place_is_a_config_error() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"R.x": "Composition.Two"}, model_name="Composition.LongForm")
    assert exc.value.diagnostics == "build.class_choices.R.x: 'Composition.LongForm.R' has no element 'x'"


def test_a_path_past_a_clock_is_a_config_error() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"clk.x": "Composition.Two"}, model_name="Composition.LongForm")
    assert exc.value.diagnostics == "build.class_choices.clk.x: 'Clock' has no element 'x'"


def test_a_path_past_an_enumeration_literal_is_a_config_error_of_one_inspection(
    omc_runs: Callable[[], list[str]],
) -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"mode.low.x": "Composition.Two"}, model_name="Composition.LongForm")
    assert exc.value.diagnostics == "build.class_choices.mode.low.x: 'low' has no element 'x'"
    assert omc_runs() == ["inspect.mos"]


@pytest.mark.parametrize("class_name", ["Composition.Broken", "Composition.Derived.Faulty"], ids=["own", "inherited"])
def test_a_broken_chosen_class_is_a_translation_error_without_the_instance_trees(class_name: str) -> None:
    with pytest.raises(TranslationError) as exc:
        _composed({"h.c": class_name})
    assert "Base class Composition.Nowhere not found" in exc.value.diagnostics
    assert "$kind" not in exc.value.diagnostics


def test_a_missing_model_with_class_choices_is_the_builds_translation_error() -> None:
    with pytest.raises(TranslationError, match="Composition.Missing"):
        _composed({"h.c": "Composition.Two"}, model_name="Composition.Missing")


@pytest.mark.parametrize("model_name", ["Composition.'My Top'", "Composition.Masked"], ids=["quoted", "masked"])
@pytest.mark.parametrize(
    ("class_choices", "build_values", "expected"),
    [
        ({"h.c": "Composition.Three"}, None, 6.0),
        ({}, {"h.c.k": "4"}, 4.0),
        ({"h.c": "Composition.Three"}, {"h.c.n": "3"}, 9.0),
    ],
    ids=["composed", "variant", "composed-variant"],
)
def test_wrappers_of_a_model_whose_name_needs_care(
    model_name: str, class_choices: dict[str, str], build_values: dict[str, str] | None, expected: float
) -> None:
    config = BuildConfig(model_path=MODEL, model_name=model_name, class_choices=class_choices)
    assert _last(build(config, build_values))["h.cy"] == expected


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


def test_class_choices_are_never_dropped_for_a_model_that_omc_prints_no_instance_tree_of(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # No model is known to do this, so stand in an omc whose inspection prints nothing for it.
    omc = tmp_path / "omc"
    edit = 's/print(getModelInstance(Composition.Top));/print("");/'
    omc.write_text(f'#!/bin/sh\n[ "$1" = inspect.mos ] && sed -i \'{edit}\' inspect.mos\nexec {shutil.which("omc")} "$@"\n')
    omc.chmod(0o755)
    monkeypatch.setenv("MTOOLS_WORK_DIR", str(tmp_path))
    with monkeypatch.context() as patch:
        patch.setattr(build_module, "OMC", str(omc))
        with pytest.raises(TranslationError, match="no instance tree"):
            _composed({"h.c": "Composition.Two"})

    assert _last(_composed({"h.c": "Composition.Two"}))["h.cy"] == 20.0  # and nothing was cached


def test_a_build_time_parameter_of_a_chosen_class_builds_a_variant_of_the_composition(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO):
        last = _last(_composed({"h.c": "Composition.Three"}), h={"c": {"n": 3}})
    assert last["h.cy"] == 9.0
    assert [r for r in caplog.records if r.getMessage().startswith("Building a variant of 'Composition.Top'")]


def test_compositions_get_their_own_cache_entries() -> None:
    one = _composed({"h.c": "Composition.Two"})
    other = _composed({"h.c": "Composition.Three"})
    plain = build(BuildConfig(model_path=MODEL, model_name="Composition.Top"))
    assert len({one.directory, other.directory, plain.directory}) == 3


def test_a_repeated_composition_is_reused_without_an_inspection(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MTOOLS_WORK_DIR", str(tmp_path))  # so the first build is a miss

    def inspections() -> list[logging.LogRecord]:
        return [r for r in caplog.records if r.getMessage().startswith("Inspecting ")]

    with caplog.at_level(logging.DEBUG):
        _composed({"h.c": "Composition.Two"})
        assert inspections()
        caplog.clear()
        again = _composed({"h.c": "Composition.Two"})
    assert not inspections()
    assert _last(again)["h.cy"] == 20.0


def test_without_the_cache_a_composition_still_inspects_and_builds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MTOOLS_NO_CACHE", "1")
    with _composed({"h.c": "Composition.Two"}) as built:
        assert _last(built)["h.cy"] == 20.0


@pytest.mark.cpp
def test_a_composition_runs_on_cpp() -> None:
    built = build(
        BuildConfig(
            model_path=MODEL, model_name="Composition.Top", target="Cpp", class_choices={"h.c": "Composition.Two"}
        )
    )
    assert _last(built)["h.cy"] == 20.0


TIMED_GRID = [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0]


@pytest.mark.parametrize(
    "model_name", ["Composition.Extras.Timed", "Composition.Derived.Timed"], ids=["own", "inherited"]
)
def test_a_plain_build_of_an_inherited_model_keeps_its_experiment_annotation(model_name: str) -> None:
    built = build(BuildConfig(model_path=MODEL, model_name=model_name))
    experiment = built.experiment
    assert (experiment.start_time, experiment.stop_time, experiment.interval) == (0.5, 2.0, 0.25)
    assert experiment.tolerance == 1e-4
    assert sorted(set(built.simulate(RunSettings())["time"].round(9))) == TIMED_GRID
    assert _last(built)["h.cy"] == 2.0


def test_a_plain_build_of_an_inherited_model_keeps_its_solver_and_compiler_options() -> None:
    stepped = build(BuildConfig(model_path=MODEL, model_name="Composition.Derived.Stepped"))
    assert stepped.experiment.solver == "euler"
    flagged = build(BuildConfig(model_path=MODEL, model_name="Composition.Derived.Flagged"))
    assert not flagged.variables["p"].changeable  # the annotation's -d=evaluateAllParameters


def test_a_plain_build_of_an_inherited_model_inspects_the_model_only_after_it_failed(
    omc_runs: Callable[[], list[str]],
) -> None:
    with build(BuildConfig(model_path=MODEL, model_name="Composition.Extras.Timed")):
        assert omc_runs() == ["build.mos"]
    with build(BuildConfig(model_path=MODEL, model_name="Composition.Derived.Timed")):
        assert omc_runs() == ["build.mos", "build.mos", "inspect.mos", "build.mos"]


def test_a_translation_error_of_a_class_that_is_not_inherited_is_the_builds_own(
    omc_runs: Callable[[], list[str]],
) -> None:
    with pytest.raises(TranslationError, match="Composition.Nowhere"):
        build(BuildConfig(model_path=MODEL, model_name="Composition.Broken"))
    assert omc_runs() == ["build.mos"]


def test_a_missing_model_is_the_builds_translation_error_without_a_retry(omc_runs: Callable[[], list[str]]) -> None:
    with pytest.raises(TranslationError, match="Composition.Missing"):
        build(BuildConfig(model_path=MODEL, model_name="Composition.Missing"))
    assert omc_runs() == ["build.mos"]


@pytest.mark.parametrize(
    "model_name", ["Composition.Extras.Tuned", "Composition.Derived.Tuned"], ids=["own", "inherited"]
)
def test_a_variant_of_a_model_keeps_its_compiler_options_and_experiment(model_name: str) -> None:
    config = BuildConfig(model_path=MODEL, model_name=model_name)
    plain = build(config)
    variant = build(config, {"p": "3"}, named_through_inheritance=plain.experiment.from_declaring_class)
    assert not variant.variables["h.c.k"].changeable  # the annotation's -d=evaluateAllParameters
    assert variant.experiment.stop_time == 2.0
    assert sorted(set(variant.simulate(RunSettings())["time"].round(9))) == TIMED_GRID


def test_a_run_that_needs_a_variant_of_an_inherited_model_keeps_its_experiment() -> None:
    plain = build(BuildConfig(model_path=MODEL, model_name="Composition.Derived.Tuned"))
    result = plain.simulate(RunSettings(parameters={"p": 3.0}))
    assert sorted(set(result["time"].round(9))) == TIMED_GRID


def test_a_plain_build_of_an_inherited_model_runs_on_cpp(target: Target) -> None:
    built = build(BuildConfig(model_path=MODEL, model_name="Composition.Derived.Timed", target=target))
    assert (built.experiment.start_time, built.experiment.stop_time) == (0.5, 2.0)
    times = built.simulate(RunSettings(solver="cvode"))["time"]  # dassl on Cpp ignores the interval
    assert (times.iloc[0], times.iloc[-1]) == (0.5, 2.0)


def test_a_component_that_is_not_replaceable_is_reported_as_such() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"h.m": "Composition.Two"})
    assert exc.value.diagnostics == "build.class_choices.h.m: 'm' is not replaceable"


def test_a_final_element_is_reported_as_such() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"h.fixedC": "Composition.Two"})
    assert exc.value.diagnostics == "build.class_choices.h.fixedC: 'fixedC' is final"


def test_every_kind_of_bad_choice_is_reported_in_one_error_in_path_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MTOOLS_WORK_DIR", str(tmp_path))
    monkeypatch.setenv("MTOOLS_NO_CACHE", "1")
    choices = {
        "h.nope": "Composition.Two",
        "h.m": "Composition.Two",
        "h.fixedC": "Composition.Two",
        "h.c": "Composition.Nope",
    }
    with pytest.raises(ConfigError) as exc:
        _composed(choices)
    assert exc.value.diagnostics.splitlines() == [
        "build.class_choices.h.c: class 'Composition.Nope' not found",
        "build.class_choices.h.fixedC: 'fixedC' is final",
        "build.class_choices.h.m: 'm' is not replaceable",
        "build.class_choices.h.nope: 'Composition.Holder' has no element 'nope'",
    ]
    assert str(exc.value).startswith("Invalid config for 'Composition.Top':")
    assert not list((tmp_path / "runs").glob("*"))


def test_a_replaceable_component_and_class_are_still_chosen() -> None:
    _composed({"h.c": "Composition.Two", "h.M": "Composition.Two"})


STALE = "build.class_choices.h.c.filter: 'h.c' is 'Composition.Two', which has no replaceable element 'filter'"
STALE_CHOICES = {"h.c": "Composition.Two", "h.c.filter": "Composition.FilterFive"}


def test_a_stale_nested_choice_names_the_chosen_class_and_the_fix_without_a_group() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed(STALE_CHOICES)
    assert exc.value.diagnostics == f"{STALE}; remove 'h.c.filter' from build.class_choices"


def test_a_stale_nested_choice_names_the_slot_group() -> None:
    with pytest.raises(ConfigError) as exc:
        build(
            BuildConfig(model_path=MODEL, model_name="Composition.Top", class_choices=STALE_CHOICES),
            slot_groups={"h.c.filter": "build/slot/filter"},
        )
    assert exc.value.diagnostics == f"{STALE}; remove it with ~build/slot/filter"
    with pytest.raises(ConfigError) as exc:
        build(
            BuildConfig(model_path=MODEL, model_name="Composition.Top", class_choices=STALE_CHOICES),
            slot_groups={"h.c": "build/slot/c"},
        )
    assert exc.value.diagnostics == f"{STALE}; remove 'h.c.filter' from build.class_choices"


def test_a_missing_element_below_a_path_that_is_not_a_choice_keeps_its_line() -> None:
    with pytest.raises(ConfigError) as exc:
        build(
            BuildConfig(model_path=MODEL, model_name="Composition.Top", class_choices={"h.nope": "Composition.Two"}),
            slot_groups={"h.nope": "build/slot/nope"},
        )
    assert exc.value.diagnostics == "build.class_choices.h.nope: 'Composition.Holder' has no element 'nope'"


def test_stale_and_other_bad_choices_come_in_one_error() -> None:
    choices = {**STALE_CHOICES, "h.nope": "Composition.Two", "h.M": "Composition.Nope"}
    with pytest.raises(ConfigError) as exc:
        _composed(choices)
    assert exc.value.diagnostics.splitlines() == [
        "build.class_choices.h.M: class 'Composition.Nope' not found",
        f"{STALE}; remove 'h.c.filter' from build.class_choices",
        "build.class_choices.h.nope: 'Composition.Holder' has no element 'nope'",
    ]


def test_a_final_element_that_is_not_replaceable_reads_not_replaceable() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"pinnedC": "Composition.Two"}, model_name="Composition.Pinned")
    assert exc.value.diagnostics == "build.class_choices.pinnedC: 'pinnedC' is not replaceable"


def test_a_component_that_the_model_redeclares_without_replaceable_is_not_replaceable() -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({"c": "Composition.Two"}, model_name="Composition.Direct")
    assert exc.value.diagnostics == "build.class_choices.c: 'c' is not replaceable"


def test_a_class_that_the_model_redeclares_in_its_own_body_is_still_chosen() -> None:
    # Known limitation (docs/omc-backend.md): by the Modelica specification, the class is no
    # longer replaceable, but OMC's instance tree leaves that redeclaration out.
    _composed({"M": "Composition.Two"}, model_name="Composition.Direct")


def test_a_stale_choice_ending_in_a_class_that_is_not_replaceable_reads_not_replaceable() -> None:
    choices = {"h.M": "Composition.Fixed", "h.M.Inner": "Composition.Two"}
    with pytest.raises(ConfigError) as exc:
        _composed(choices)
    assert exc.value.diagnostics == "build.class_choices.h.M.Inner: 'Inner' is not replaceable"


@pytest.mark.parametrize(
    ("model_name", "prefix"), [("Composition.Finalized", "h."), ("Composition.FinalizedByExtends", "")]
)
def test_an_element_that_a_redeclaration_makes_final_is_reported_as_such(model_name: str, prefix: str) -> None:
    choices = {f"{prefix}c": "Composition.Two", f"{prefix}M": "Composition.Two"}
    with pytest.raises(ConfigError) as exc:
        _composed(choices, model_name=model_name)
    assert exc.value.diagnostics.splitlines() == [
        f"build.class_choices.{prefix}M: 'M' is final",
        f"build.class_choices.{prefix}c: 'c' is final",
    ]


def test_a_non_replaceable_class_that_a_redeclaration_declares_replaceable_reads_not_replaceable() -> None:
    # An invalid model by the Modelica specification (docs/omc-backend.md), which OMC accepts.
    with pytest.raises(ConfigError) as exc:
        _composed({"Inner": "Composition.One"}, model_name="Composition.Rewired")
    assert exc.value.diagnostics == "build.class_choices.Inner: 'Inner' is not replaceable"


@pytest.mark.parametrize("name", ["M", "c"])
@pytest.mark.parametrize(
    ("model_name", "prefix"),
    [("Composition.Reselected", ""), ("Composition.RedeclaredInComponent", "h.")],
    ids=["extends", "component"],
)
def test_an_element_that_a_modification_redeclares_without_replaceable_is_not_replaceable(
    model_name: str, prefix: str, name: str
) -> None:
    with pytest.raises(ConfigError) as exc:
        _composed({f"{prefix}{name}": "Composition.Two"}, model_name=model_name)
    assert exc.value.diagnostics == f"build.class_choices.{prefix}{name}: '{name}' is not replaceable"


def test_the_outermost_redeclaration_decides_whether_a_class_is_replaceable() -> None:
    # An invalid model by the Modelica specification, which OMC builds (docs/omc-backend.md).
    _composed({"M": "Composition.Two"}, model_name="Composition.ReselectedAgain")


def test_a_class_that_a_modification_redeclares_as_replaceable_is_chosen() -> None:
    _composed({"M": "Composition.Two"}, model_name="Composition.RedeclaredReplaceable")
