# Composed Builds Implementation Plan

**Goal:** A run config with `build.class_choices` builds and runs the composition, the model with every chosen class redeclared, and a run config without class choices builds exactly as today ([#132](https://github.com/phdorp/modelica-tools/issues/132)).

**Architecture:** `build.class_choices` flows from the public run config into the backend's `BuildConfig` and its cache key. On a cache miss with class choices, the backend first runs an inspection OMC script. It loads the sources and prints `getModelInstance` JSON for the model and each chosen class. A pure resolver walks that JSON to each slot's kind. The build script then defines a composition wrapper `extends <model>(<redeclare tree>)` and builds it, and an ADR 0001 variant extends that wrapper.

**Tech Stack:** Python 3.11, OpenModelica 1.27.2 (`getModelInstance`, `existClass`), pytest, Hydra/hydra-zen (run config only).

**Spec:** [#130](https://github.com/phdorp/modelica-tools/issues/130), ADR 0004 (`docs/adr/0004-compositions-in-the-build-pipeline.md`). Ticket: [#132](https://github.com/phdorp/modelica-tools/issues/132).

## Global Constraints

- `build.class_choices: dict[str, str]`, default `{}`. The key is a slot path relative to the model, dotted through chosen classes. The value is a fully qualified class name.
- The composition wrapper is `model <model with . as _>_mtools_composition extends <model>(<redeclare tree>); end <same>;`. A variant extends the composition wrapper when both exist.
- Redeclare tree, choices grouped by path, children in path order:
  - a component slot: `redeclare C x(<children>)`;
  - a class slot: `redeclare <restriction> X = C(<children>)`;
  - an unchosen prefix: `a(<children>)`;
  - an array slot: `redeclare C wheels`, with no dimensions;
  - with no children, a slot has no parentheses.
- The cache key includes `sorted(class_choices.items())`. Resolved kinds are not part of the key.
- Every cache miss with class choices inspects, variants and `MTOOLS_NO_CACHE` included. A cache hit never inspects.
- A build with empty `class_choices` generates exactly today's build script.
- `Build.model_name`, result keys and exception `model_name` stay the user's model.
- Inspection config errors use the header `Invalid config for '<model>':`, one line per choice in path order, each starting `build.class_choices.<path>: `.
- Out of this ticket: the replaceable/`final` checks, the stale-nested hint and the indexed-path message (#134), and class choices in error headers and logs (#135).
- Checks: `uv run pytest tests` (add `-m "not cpp"` while iterating), `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Commits are conventional commits.

## Review Focus

1. A class name or slot path holding characters that would break or inject into the generated `.mos` (`Lib.X; system("rm -rf x")`, a quote, a space) must fail as a `ConfigError` naming `build.class_choices.<path>`, and must never be written into a script. Test in Task 1.
2. Choices given nested-before-parent (`{"h.wheels.filter": …, "h.wheels": …}`) must give the same build and the same cache key as parent-first. Tests in Task 1 (key) and Task 2 (build).
3. A slot declared in a base class, reached through `extends`, must resolve like a local one. The fixture's `P` slot lives in `HolderBase`; test in Task 2.
4. With `MTOOLS_NO_CACHE=1` a composed build must still inspect and run the chosen classes. Test in Task 3.
5. A chosen class that doesn't exist must be reported once by its own path, without follow-on errors for slots nested under it. Test in Task 2.

## File Structure

- `src/mtools/session_config.py`: `Build` gains `class_choices`.
- `src/mtools/internal/run_config.py`: validates `build.class_choices` and maps it onto `BuildConfig`.
- `src/mtools/internal/omc/config.py`: `BuildConfig` gains `class_choices`.
- `src/mtools/internal/omc/cache.py`: the key includes class choices, and the `backend_version()` sample includes a composition.
- `src/mtools/internal/omc/composition.py` (new): pure composition logic. Holds `ResolvedSlot`, `composition_class_name`, `resolve_slots` (the JSON walk) and `redeclare_modifier` (the tree writer).
- `src/mtools/internal/omc/script.py`: shared load lines; `inspection_script`; `build_script` takes resolved slots; `ScriptOutput.instances`.
- `src/mtools/internal/omc/build.py`: runs the inspection on a cache miss with class choices and passes the slots to the build script.
- `tests/omc_backend/models/Composition.mo` (new): the fixture (verified against OMC 1.27.2 while planning).
- `tests/omc_backend/test_composition.py` (new): composed builds through `build(BuildConfig)` → `Build.simulate`.
- `tests/omc_backend/test_cache_key.py`: class choices in the key; the backend-version test passes keyword arguments through.
- `tests/session_tools/test_config_validation.py`: `build.class_choices` validation through `sim_tools.simulate`.
- `docs/omc-backend.md`: the composition step in "How a run works".

## Tasks

### Task 1: Class choices in the run config, the build config and the cache key

**Files:**
- Modify: `src/mtools/session_config.py` (`Build`), `src/mtools/internal/omc/config.py` (`BuildConfig`), `src/mtools/internal/run_config.py` (`validate`, `_build_problems`), `src/mtools/internal/omc/cache.py` (`cache_key`)
- Test: `tests/session_tools/test_config_validation.py`, `tests/omc_backend/test_cache_key.py`

**Interfaces:**
- Produces: `session_config.Build.class_choices: dict[str, str] = field(default_factory=dict)`, documented with a `#:` comment like the other fields. Produces `BuildConfig.class_choices: Mapping[str, str] = field(default_factory=dict)`, documented in its Attributes. `run_config.validate` passes `class_choices=dict(build.class_choices)`.

- [ ] **Step 1: Write the failing tests**

In `test_config_validation.py`, add cases to `test_invalid_config_fails_before_building_and_names_the_path`:

```python
pytest.param({"class_choices": ["h.c"]}, {}, "build.class_choices", id="class_choices-type"),
pytest.param({"class_choices": {"h.c": ""}}, {}, "build.class_choices.h.c", id="class_choices-empty-class"),
pytest.param({"class_choices": {"h c": "Lib.X"}}, {}, "build.class_choices.h c", id="class_choices-path"),
pytest.param(
    {"class_choices": {"h.c": 'Lib.X; system("rm -rf x")'}}, {}, "build.class_choices.h.c", id="class_choices-injection"
),
```

and a test that a valid mapping reaches the backend:

```python
def test_class_choices_reach_the_build_config():
    run = _run({"class_choices": {"h.c": "Lib.X"}})
    build_config, _ = run_config.validate(run)  # import mtools.internal.run_config as run_config
    assert build_config.class_choices == {"h.c": "Lib.X"}
```

In `test_cache_key.py`:

```python
def test_class_choices_extend_the_key(tmp_path: Path):
    model = tmp_path / "A.mo"
    model.write_text("model A end A;")
    plain = BuildConfig(model_path=model, model_name="A")
    one = dataclasses.replace(plain, class_choices={"c": "Lib.X"})
    assert cache.cache_key(one) != cache.cache_key(plain)
    assert cache.cache_key(one) != cache.cache_key(dataclasses.replace(plain, class_choices={"c": "Lib.Y"}))
    nested_first = dataclasses.replace(plain, class_choices={"c.f": "Lib.F", "c": "Lib.X"})
    parent_first = dataclasses.replace(plain, class_choices={"c": "Lib.X", "c.f": "Lib.F"})
    assert cache.cache_key(nested_first) == cache.cache_key(parent_first)
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest tests/session_tools/test_config_validation.py tests/omc_backend/test_cache_key.py -n0 -k "class_choices" -v`
Expected: FAIL, with `TypeError: ... unexpected keyword argument 'class_choices'`.

- [ ] **Step 3: Implement**

- Add the two fields.
- In `_build_problems`, call a new `_class_choice_problems(class_choices: Any) -> Iterator[str]`:
  - a non-mapping yields `build.class_choices: expected a mapping of slot path to class name, got <repr>`;
  - a key that isn't a dotted Modelica name yields `build.class_choices.<key>: expected a slot path such as 'a.b', got <repr>`;
  - a value that isn't one yields `build.class_choices.<key>: expected a fully qualified class name, got <repr>`.

  A dotted Modelica name matches `^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$`, kept as the module constant `_DOTTED_NAME`.
- In `cache_key`, add `"class_choices": sorted(config.class_choices.items())` to `description`.

- [ ] **Step 4: Run them and see them pass**

Run the Step 2 command. Expected: PASS. Then `uv run pytest tests -m "not cpp"`: PASS. Every existing cache entry gets a new key, which is expected.

- [ ] **Step 5: Commit**

`feat: add build.class_choices to the run config and the cache key`

### Task 2: Composed builds run the chosen classes

**Files:**
- Create: `src/mtools/internal/omc/composition.py`, `tests/omc_backend/models/Composition.mo`, `tests/omc_backend/test_composition.py`
- Modify: `src/mtools/internal/omc/script.py`, `src/mtools/internal/omc/build.py`

**Interfaces:**
- Consumes: `BuildConfig.class_choices` (Task 1).
- Produces, in `composition.py`:
  - `@dataclass(frozen=True) class ResolvedSlot: path: str; class_name: str; restriction: str | None`, where `restriction` is `None` for a component slot and the class restriction (`"model"`, `"block"`, `"package"`, …) for a class slot;
  - `composition_class_name(model_name: str) -> str`, returning `model_name.replace(".", "_") + "_mtools_composition"`;
  - `resolve_slots(model_name: str, class_choices: Mapping[str, str], instances: Mapping[str, Mapping[str, Any] | None]) -> tuple[dict[str, ResolvedSlot], list[str]]`, which returns the slots by path and the problem lines;
  - `redeclare_modifier(slots: Mapping[str, ResolvedSlot]) -> str`, the modifier list without its outer parentheses.
- Produces, in `script.py`:
  - `inspection_script(config: BuildConfig) -> str`;
  - `build_script(config, file_name_prefix, build_values=None, slots: Mapping[str, ResolvedSlot] | None = None) -> str`;
  - `ScriptOutput.instances: Mapping[str, Mapping[str, Any] | None]`, defaulting to empty, keyed by class name, `None` when the class doesn't exist.
- Produces, in `build.py`: `INSPECTION_SCRIPT_NAME = "inspect.mos"` and `_inspect(config: BuildConfig) -> dict[str, ResolvedSlot]`. It raises `TranslationError` (load failure, through `_build_error`) or `ConfigError` (problems).

- [ ] **Step 1: Add the fixture `tests/omc_backend/models/Composition.mo`**

Package `Composition` with `Top` (experiment `StopTime = 1, Interval = 0.5`) holding `Holder h`:

- `partial model Base`: `parameter Real k = 1; output Real y;`.
- `One` (`y = k * time`), `Two` (`parameter Real onlyTwo = 20; y = onlyTwo * time`), `Three` (`parameter Integer n = 2; parameter Real v[n] = fill(3, n); y = sum(v) * time`), and `WithFilter` (`replaceable Filter filter; y = (100 + filter.g) * time`), all extending `Base`.
- `Filter` (`parameter Real g = 1`) and `FilterFive` (`extends Filter(g = 5)`).
- `package Medium` (`constant Real rho = 1`) and `package Water` (`extends Medium(rho = 1000)`).
- `partial model HolderBase`: `replaceable package P = Medium;`.
- `model Holder extends HolderBase`:
  - slots `replaceable One c constrainedby Base;`, `replaceable model M = One constrainedby Base;` and `replaceable One wheels[2] constrainedby Base;`;
  - `final replaceable One fixedC;` and `model Local = One;`, for #134;
  - `M m;`;
  - outputs `Real cy = c.y; Real my = m.y; Real rho = P.rho * time; Real wy = wheels[1].y + wheels[2].y;`.

The default composition gives `h.cy = h.my = h.rho = 1` and `h.wy = 2` at `t = 1`.

- [ ] **Step 2: Write the failing tests in `tests/omc_backend/test_composition.py`**

Use a module-scoped work directory with `MTOOLS_WORK_DIR`, like `test_variants.py`, and the C target. Define `MODEL = Path(__file__).parent / "models" / "Composition.mo"` and `_last(build_, **parameters) -> dict[str, float]` as in `test_variants.py`. Choices are fully qualified (`"Composition.Three"`).

```python
ALL_KINDS = {
    "h.c": "Composition.Three",
    "h.M": "Composition.Two",
    "h.P": "Composition.Water",
    "h.wheels": "Composition.WithFilter",
    "h.wheels.filter": "Composition.FilterFive",
}

def test_without_class_choices_the_model_keeps_its_own_classes():
    last = _last(build(BuildConfig(model_path=MODEL, model_name="Composition.Top")))
    assert (last["h.cy"], last["h.my"], last["h.rho"], last["h.wy"]) == (1.0, 1.0, 1.0, 2.0)

def test_each_slot_kind_runs_the_chosen_class():
    last = _last(_composed(ALL_KINDS))
    assert (last["h.cy"], last["h.my"], last["h.rho"], last["h.wy"]) == (6.0, 20.0, 1000.0, 210.0)

def test_choices_in_any_order_give_the_same_build():
    reordered = dict(reversed(list(ALL_KINDS.items())))
    assert _composed(reordered).directory == _composed(ALL_KINDS).directory

def test_a_nested_slot_inside_a_chosen_class_slot():
    last = _last(_composed({"h.M": "Composition.WithFilter", "h.M.filter": "Composition.FilterFive"}))
    assert last["h.my"] == 105.0

def test_a_parameter_only_the_chosen_class_has_is_set_per_run(caplog):
    with caplog.at_level(logging.INFO):
        last = _last(_composed(ALL_KINDS), h={"m": {"onlyTwo": 7.0}})
    assert last["h.my"] == 7.0
    assert not [r for r in caplog.records if r.getMessage().startswith("Building a variant")]

def test_an_unknown_parameter_still_fails_with_its_config_path():
    with pytest.raises(ConfigError, match=r"settings\.parameters\.h\.m\.nope"):
        _composed(ALL_KINDS).simulate(RunSettings(parameters={"h": {"m": {"nope": 1.0}}}))

def test_a_missing_slot_path_and_a_missing_class_are_config_errors_before_translation():
    with pytest.raises(ConfigError) as exc:
        _composed({"h.nope": "Composition.Two", "h.c": "Composition.Nope", "h.c.inner": "Composition.Two"})
    assert exc.value.diagnostics.splitlines() == [
        "build.class_choices.h.c: class 'Composition.Nope' not found",
        "build.class_choices.h.nope: 'Composition.Holder' has no element 'nope'",
    ]
    assert str(exc.value).startswith("Invalid config for 'Composition.Top':")
```

Here `_composed(choices) -> Build` returns `build(BuildConfig(model_path=MODEL, model_name="Composition.Top", class_choices=choices))`.

- [ ] **Step 3: Run them and see them fail**

Run: `uv run pytest tests/omc_backend/test_composition.py -n0 -v`
Expected: only `test_without_class_choices_the_model_keeps_its_own_classes` passes. The others fail because the default classes run (`h.cy == 1.0`), or because no `ConfigError` is raised.

- [ ] **Step 4: Implement `composition.py`**

`resolve_slots` visits paths in segment order (`sorted(class_choices, key=lambda p: p.split("."))`). It starts at `instances[model_name]` and looks up each segment among the node's `elements`, descending into every `{"$kind": "extends"}` entry's `baseClass`. The node after a segment is the chosen class's instance when that prefix is itself in `class_choices`. Otherwise it is the element's `type` (component) or `baseClass` (class), when that is a dict. Lines:

- a lookup that fails: `build.class_choices.<path>: '<node name>' has no element '<segment>'`;
- a chosen class whose instance is `None`: `build.class_choices.<path>: class '<class>' not found`, with every path under it skipped.

The resolved slot is `restriction=None` for `"$kind": "component"` and `element["restriction"]` for `"$kind": "class"`. Problems come back in path order. `redeclare_modifier` writes the tree under Global Constraints, children in segment order.

- [ ] **Step 5: Implement `script.py`**

- Extract the existing stage lines, from `setCommandLineOptions` through the `loaded_libraries` data section, into `_load_lines(config: BuildConfig) -> list[str]`, used by both scripts. `build_script` output for a config without slots must stay byte-for-byte unchanged; the existing `test_script.py` guards this.
- `inspection_script` appends, after `_load_lines`, a data section `instance:<model>` that prints `getModelInstance(<model>)`. For each distinct chosen class it appends a data section `instance:<class>` holding `if existClass(<class>) then print(getModelInstance(<class>)); end if;`. `existClass` keeps a missing class from aborting the script, which `getModelInstance` alone would do.
- `parse_output` fills `instances` from `instance:*` data sections, with `json.loads` on non-empty text and `None` on empty text.
- With `slots`, `build_script` loads `model <composition> extends <model>(<redeclare_modifier(slots)>); end <composition>;` via `loadString` (stage `LOAD_SOURCES`) after the sources, and builds that class. A variant then extends the composition class instead of the model.

- [ ] **Step 6: Implement the inspection call in `build.py`**

Factor the `subprocess.run([OMC, script_name], …)` call and its debug log out of `_run_omc` into `_run_script(directory: Path, script_name: str) -> subprocess.CompletedProcess[str]`. `_inspect(config)`:

1. writes `inspection_script(config)` to `INSPECTION_SCRIPT_NAME` in `workdir.new_tmp_directory()` and logs DEBUG `Inspecting class choices of '%s' in %s`;
2. runs it;
3. on a non-zero exit raises `_build_error(config, returncode, stage_text, raw_output, directory)`;
4. calls `resolve_slots` and raises `ConfigError(f"Invalid config for '{config.model_name}':", model_name=config.model_name, diagnostics="\n".join(problems))` on problems;
5. discards the directory in a `finally`.

`build()` calls `_inspect` only when `config.class_choices` is non-empty, right before each `_make` on the no-cache and cache-miss paths. `_make` and `_run_omc` gain `slots: Mapping[str, ResolvedSlot] | None` and pass it to `build_script`.

- [ ] **Step 7: Run the tests and see them pass**

Run: `uv run pytest tests/omc_backend/test_composition.py tests/omc_backend/test_script.py -n0 -v`
Expected: PASS.

- [ ] **Step 8: Commit**

`feat: build the composition of build.class_choices`

### Task 3: Variants, cache reuse and Cpp on composed builds

**Files:**
- Modify: `src/mtools/internal/omc/cache.py` (`backend_version`), `docs/omc-backend.md`
- Test: `tests/omc_backend/test_composition.py`, `tests/omc_backend/test_cache_key.py`

**Interfaces:**
- Consumes: `build_script(..., slots=...)`, `ResolvedSlot` and `_inspect`'s DEBUG line `Inspecting class choices of …` (Task 2).

- [ ] **Step 1: Write the failing and regression tests**

In `test_composition.py`:

```python
def test_a_build_time_parameter_of_a_chosen_class_builds_a_variant_of_the_composition(caplog):
    with caplog.at_level(logging.INFO):
        last = _last(_composed({"h.c": "Composition.Three"}), h={"c": {"n": 3}})
    assert last["h.cy"] == 9.0
    assert [r for r in caplog.records if r.getMessage().startswith("Building a variant of 'Composition.Top'")]

def test_compositions_get_their_own_cache_entries():
    one = _composed({"h.c": "Composition.Two"})
    other = _composed({"h.c": "Composition.Three"})
    plain = build(BuildConfig(model_path=MODEL, model_name="Composition.Top"))
    assert len({one.directory, other.directory, plain.directory}) == 3

def test_a_repeated_composition_is_reused_without_an_inspection(caplog):
    _composed({"h.c": "Composition.Two"})
    with caplog.at_level(logging.DEBUG):
        again = _composed({"h.c": "Composition.Two"})
    assert not [r for r in caplog.records if r.getMessage().startswith("Inspecting class choices")]
    assert _last(again)["h.cy"] == 20.0

def test_without_the_cache_a_composition_still_inspects_and_builds(monkeypatch):
    monkeypatch.setenv("MTOOLS_NO_CACHE", "1")
    with _composed({"h.c": "Composition.Two"}) as built:
        assert _last(built)["h.cy"] == 20.0

def test_a_composition_runs_on_cpp():
    built = build(BuildConfig(model_path=MODEL, model_name="Composition.Top", target="Cpp",
                              class_choices={"h.c": "Composition.Two"}))
    assert _last(built)["h.cy"] == 20.0
```

The `target="Cpp"` argument doesn't trigger the auto-marker, so mark the Cpp test with `@pytest.mark.cpp` explicitly. In `test_cache_key.py`, `test_backend_version_changes_the_key_and_follows_the_script_template` changes its patch to `lambda *args, **kwargs: original(*args, **kwargs) + "// changed\n"`, and a new test asserts that patching `cache.redeclare_modifier` to return other text changes `backend_version()`. Clear `backend_version`'s cache around it as the existing test does.

- [ ] **Step 2: Run them**

Run: `uv run pytest tests/omc_backend/test_composition.py tests/omc_backend/test_cache_key.py -n0 -v`
Expected: the backend-version test for `redeclare_modifier` FAILS (the sample has no composition). Most others pass already through Task 2's placement. Any that fail point at a gap to fix in this task.

- [ ] **Step 3: Implement**

Give `backend_version()`'s sample `class_choices={"a": "Lib.A", "a.M": "Lib.B"}`. Build its script with `slots={"a": ResolvedSlot("a", "Lib.A", None), "a.M": ResolvedSlot("a.M", "Lib.B", "model")}` and `build_values={"n": "1"}`, so the composition and variant wrappers both enter the template hash. `script.py` imports the module (`from mtools.internal.omc import composition`) and calls `composition.redeclare_modifier(...)`, so the new test can patch `composition.redeclare_modifier`. `cache.py` imports only `ResolvedSlot`.

In `docs/omc-backend.md` "How a run works", add a step between Validate and Build: **Compose.** With `build.class_choices`, a cache miss first runs one inspection OMC process (`getModelInstance`), which resolves each slot's kind, and a bad slot path or missing class fails as a `ConfigError`. The build then translates the generated wrapper `<model>_mtools_composition`, which redeclares every chosen class. Build variants extend the composition. Link ADR 0004. Mention the extra OMC process on a cache miss, about 3 s with the MSL loaded.

- [ ] **Step 4: Run the full checks**

Run: `uv run pytest tests`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`
Expected: all pass, including `cpp`-marked tests.

- [ ] **Step 5: Commit**

`feat: stack build variants on composed builds and version the wrapper`

## Self-review

- **Spec coverage (#132's criteria):**
  - fixture: Task 2 Step 1;
  - each slot kind, nesting and chosen-class proof: Task 2;
  - chosen-class-only and unknown parameters: Task 2;
  - variant: Task 3;
  - distinct keys and directories, reuse without inspection, `backend_version` sample: Task 1 and Task 3;
  - malformed `build.class_choices`: Task 1;
  - Cpp: Task 3;
  - docs: Task 3;
  - full checks: Task 3 Step 4.
- **Review Focus:** 1 is in Task 1 (injection case); 2 in Task 1 (key) and Task 2 (same directory); 3 in Task 2 (`h.P` through `HolderBase`, `test_each_slot_kind_runs_the_chosen_class`); 4 in Task 3 (`MTOOLS_NO_CACHE`); 5 in Task 2 (`h.c.inner` not reported).
- **Type consistency:** `ResolvedSlot(path, class_name, restriction)`, `resolve_slots`, `redeclare_modifier`, `composition_class_name`, `inspection_script` and `ScriptOutput.instances` are named the same in every task.
- **Proportion:** test code is given, and implementation is given as signatures and rules, plus the one walk algorithm that the tests don't fully determine.
