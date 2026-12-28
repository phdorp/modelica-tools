# Failure Plots Implementation Plan

**Goal:** Every failing time-series comparison in `mtools.testing` saves one PNG of the signal against its target and names the file in the assertion message.

**Architecture:** `mtools.internal.failure_plot` owns everything about a plot: the switch, the location, the file name, the drawing and the error handling. Each comparison keeps its own semantics and calls one function, `with_plot(message, build)`. A light `pytest11` plugin hands that module pytest's base temporary directory.

**Tech Stack:** Python 3.11, NumPy, pandas, pytest (`pytester`, `pytest-xdist`), Matplotlib (`Figure`, Agg).

**Spec:** Agent brief and addendum in the comments of [#114](https://github.com/phdorp/modelica-tools/issues/114) (`gh issue view 114 --comments`).

## Global Constraints

- One PNG per failure; its absolute path goes into the assertion message. Signatures, pass/fail results and existing message text stay unchanged.
- The band is `atol + rtol * abs(target)` around `expected` or the reference, and outward from each bound. `assert_solutions_identical` has no band.
- Reference comparisons stop at the first differing signal, as today. Neither comparison is rewritten on top of another.
- Missing or unexpected columns, column order, differing lengths, dtypes, row indexes or result keys, alignment errors and invalid arguments save nothing and add no note.
- `MTOOLS_NO_PLOTS=1` is parsed like `MTOOLS_NO_CACHE`, wins over `MTOOLS_PLOT_DIR` and leaves the message as it is today. Both variables are read when a comparison fails.
- `MTOOLS_PLOT_DIR` is created if needed; a relative path resolves against the directory the process started in, like `MTOOLS_WORK_DIR`. Unset: below pytest's base temporary directory. Unset outside pytest: nothing is saved and the message is unchanged.
- If a plot can't be saved, the original `AssertionError` is still raised with a short note saying why.
- Matplotlib is imported only when a plot is saved; use `matplotlib.figure.Figure`, never `pyplot`. The user's rcParams, figures and backend stay untouched.
- The plugin must not import Matplotlib, Hydra, pandas or NumPy, and must not break a session run with `-p no:tmpdir`.
- `uv run pytest tests`, the `examples` tests, `uv run mypy src tests` and `uv run isort --check-only src tests examples` pass.

## Review Focus

- A signal name with `$`, `_` in front, `/` or 300 characters still gives a plot.
- `-W error` in the user's pytest config does not turn a Matplotlib warning into a lost plot.
- A violation whose sample is NaN or infinite is still marked, at the target's value, in an otherwise finite plot.
- User rcParams (`text.usetex`, a style) neither break the plot nor change afterwards.
- A nested or later pytest session does not write into another session's directory.

## File Structure

- `src/mtools/internal/failure_plot.py` (new): `SignalPlot`, `with_plot`, drawing, location, file names.
- `src/mtools/internal/pytest_plugin.py` (new): finds the session's base temporary directory.
- `src/mtools/internal/omc/workdir.py`: `_enabled` becomes `enabled`, for reuse.
- `src/mtools/testing.py`: `assert_signal` calls `with_plot`; module docstring mentions the plots.
- `src/mtools/internal/testing.py`: reference and exact comparisons call `with_plot`.
- `pyproject.toml`, `uv.lock`: entry point; `matplotlib~=3.11.2` in `testing` and `dev`.
- `tests/conftest.py`: sets `MTOOLS_NO_PLOTS=1` for the suite, which fails comparisons on purpose hundreds of times.
- `tests/session_tools/test_failure_plots.py` (new): all plot tests, with plots switched back on.
- `README.md`, `docs/omc-backend.md`: behaviour and both variables.

### Task 1: Plots for `assert_signal`

**Files:** Create `failure_plot.py`, `pytest_plugin.py`, `test_failure_plots.py`. Modify `workdir.py`, `src/mtools/testing.py`, `pyproject.toml`, `uv.lock`, `tests/conftest.py`, `README.md` (signal section and the variable list in "OMC backend"), `docs/omc-backend.md` (variable table).

**Interfaces — Produces:**

```python
@dataclass(frozen=True)
class SignalPlot:
    signal: str
    actual: ArrayLike                 # may be a masked array
    time: ArrayLike | None            # None: x-axis is the row index
    targets: Mapping[str, ArrayLike]  # keys among "expected", "lower", "upper", "reference"
    first: int                        # position of the first violation
    atol: float | None = None         # None: exact comparison, no band
    rtol: float = 0.0
    unit: str | None = None
    frame: str | None = None

def with_plot(message: str, build: Callable[[], SignalPlot]) -> str
```

`with_plot` returns `message` unchanged when plots are off or have no location, else `message` plus `"\nplot: <absolute path>"` or `"\nno plot: <one-line reason>"`. It calls `build` inside its error handling, so a comparison may compute `first` there. It catches `Exception` only.

Drawing, which the tests read back:

- Line labels are `actual` and each target's key; band labels are `<key> tolerance` (`fill_between`; both sides for `expected` and `reference`, below for `lower`, above for `upper`); the marker's label is `first violation` (`first difference` when `atol` is `None`), plus an unlabelled vertical line at the same x.
- The title is the signal, then ` [<unit>]` and `, frame <frame>` when supplied, with `parse_math=False`. The x-label is `time` or `row index`.
- Values convert to float; masked, missing and infinite ones become gaps. The marker sits at the actual value or, if that isn't finite, at the first finite target value there. When `time[first]` isn't finite, the x-axis falls back to the row index.
- Text, complex and datetime values, arrays that aren't one-dimensional, and data without any finite value to draw raise inside `with_plot`, giving the note. Text such as `"1"` is not parsed as a number.
- Draw samples as points too when there are 200 or fewer, so a single sample is visible.
- Draw inside `matplotlib.style.context("default")` with warnings ignored.
- Added later: signals above 10,000 samples are thinned to real samples that keep extremes, gaps and the first violation; samples whose band has no width get a bar; long titles wrap and are cut after 8 lines; values beyond 1e307 that fail to draw give a "too large to draw" note.

Files: the directory is `MTOOLS_PLOT_DIR` or `<basetemp>/mtools-plots`. The name is `<test file>/<test>-<signal>.png` below it, or `<signal>.png` outside a test. The test name comes from `PYTEST_CURRENT_TEST` without the file path and the phase. Each part keeps `[A-Za-z0-9_.-]`, replaces runs of anything else by `_`, and is cut to 100 characters. Render to memory first, then create the file in exclusive mode, adding `-2`, `-3`, … while the name is taken; remove a partly written file. Use plain file creation, not `mkstemp`, whose 0600 mode would block a CI upload by another user.

Plugin: `pytest_configure` keeps a stack of the running sessions' configs, and a config cleanup removes each one. The base directory comes from pytest's private `config._tmp_path_factory`, read when a plot is saved, so that a project's override of the `tmp_path_factory` fixture never runs because of mtools. `failure_plot` reads it through `pytest_plugin.base_temp() -> Path | None`. The plugin imports `workdir`, so its `START_DIR` is taken at session start.

Work in slices, one failing test then its code and commit. Tests observe plots through the public assertion. A fixture `drawn` wraps `Figure.savefig` to record each figure.

- [ ] **Slice 1: dependency, plugin, path in the message.** `uv lock`, then `uv pip install -e '.[dev]'`. Tests: a failing `assert_signal` saves exactly one valid PNG under `MTOOLS_PLOT_DIR` and its message is the old text plus `\nplot: <absolute path>`.
- [ ] **Slice 2: contents.** Parametrised over `expected`, `lower`, `upper`, both bounds, each with scalar and array targets: the line data, band edges written as literals, marker position, title with unit and frame. Use `rtol > 0` and a negative target in at least one case.
- [ ] **Slice 3: location.** `MTOOLS_NO_PLOTS=1` with and without `MTOOLS_PLOT_DIR`; a relative `MTOOLS_PLOT_DIR` after `chdir`, in a subprocess; default location with `pytester` (`runpytest_subprocess`, `--basetemp`), serially and with `-n 2`; outside pytest in a subprocess nothing is saved and the message is unchanged; `-p no:tmpdir` still runs; an inner in-process session restores the outer base.
- [ ] **Slice 4: file names.** Test and signal name are in the file name; two failures of one signal in one test give two files; the signal names of the Review Focus.
- [ ] **Slice 5: never hides the failure.** Missing Matplotlib (`sys.modules["matplotlib"] = None`), a plot directory below a regular file, all-NaN data (note); one NaN, one infinite, one masked and one `pd.NA` sample (plot, marked); `-W error`; rcParams with `text.usetex`.
- [ ] **Slice 6: nothing else.** In a subprocess: a passing check and an invalid argument leave `matplotlib` out of `sys.modules`; importing the plugin leaves `matplotlib`, `hydra`, `pandas` and `numpy` out.
- [ ] **Slice 7: docs.** README signal section (content, location, both variables, `testing` extra includes Matplotlib), README variable list, variable table in `docs/omc-backend.md`, docstrings.
- [ ] **Verify:** `uv run pytest tests -m "not cpp"`, `uv run mypy src tests`, `uv run isort --check-only src tests examples`. Expected: all pass.

### Task 2: Plots for reference and exact comparisons

**Files:** Modify `src/mtools/internal/testing.py`, `src/mtools/testing.py` (docstrings), `README.md` (reproducibility section and a sentence that reference comparisons plot too), `examples/README.md` (one sentence at `assert_matches_reference()`). Test `tests/session_tools/test_failure_plots.py`.

**Interfaces — Consumes:** `SignalPlot` and `with_plot` from Task 1.

Decisions:

- Keep the raised exception and its traceback: catch the `AssertionError`, set `error.args = (with_plot(str(error), ...),)` and re-raise with a bare `raise`.
- `assert_solutions_match`: plot only if both columns have the same shape. `first` is the first position where `np.isclose(actual, reference, rtol=rtol, atol=atol, equal_nan=True)` is false. The target key is `reference`.
- `_assert_tables_identical`: plot only for columns, not the row index, and only when both dtypes are equal. `first` is the first sample whose bytes differ; for object values the first pair that fails `_is_same_object_value`. Select columns by position.
- The time axis is the reference table's `time` column (after alignment with `interpolate`), or `None` when the differing column is `time` or there is none. Take the first one if the name repeats.

- [ ] **Slice 1: `assert_matches_reference`.** Single experiment and sweep, each with and without `interpolate`: one PNG for the first of two differing signals, its path in the message, aligned series, band with `rtol > 0`, marker. NaN at the same position on both sides is not the first violation.
- [ ] **Slice 2: x-axis.** `time` differs, and no `time` column: x-label `row index`.
- [ ] **Slice 3: `assert_solutions_identical` and `assert_matches_repeat`.** One PNG of the first differing signal, both series, no band, `first difference` marker; `0.0` vs `-0.0` and a NaN payload still raise the original message; a text column gets the note.
- [ ] **Slice 4: non-value failures.** Missing column, unexpected column, length, result keys, alignment error, column order, dtype, row index: no file and no added text, for each comparison they apply to. `MTOOLS_NO_PLOTS=1` leaves both messages unchanged.
- [ ] **Slice 5: docs.**
- [ ] **Verify:** `uv run pytest tests`; `uv pip install -e 'examples[test]'`, then `uv run pytest tests` from `examples/`; mypy and isort as in Task 1. Expected: all pass.
