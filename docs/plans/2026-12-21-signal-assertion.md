# Signal assertion implementation plan

**Goal** Add a typed assertion for a sampled signal that identifies the first sample outside its expected value or bounds.

**Architecture** Put the public function and its three overloads in `mtools.testing`. Validate alignment before using NumPy to compare samples in input order. Mark the installed package as typed so mypy can use the overloads in downstream tests.

**Tech stack** Python 3.11, NumPy, pandas, pytest, mypy.

**Spec** [Approved agent brief for #113](https://github.com/phdorp/modelica-tools/issues/113#issuecomment-7906455886).

## Global Constraints

- Use Python 3.11-compatible typing.
- Declare the keyword arguments explicitly for editor signature help.
- Use `atol + rtol * abs(target)` per sample and apply inclusive comparisons.
- Keep this a standalone assertion alongside the reference comparison API. Failure plots are tracked in #114.

## Review Focus

- An earlier upper-bound violation takes priority over a later lower-bound violation.
- A negative bound still expands by a positive relative margin.
- Single-item vectors cannot be broadcast across multiple samples.
- Mypy sees the overloads from outside the source tree.
- Samples with missing values cannot silently pass comparison.

## File Structure

- `src/mtools/testing.py` exports the assertion and defines its overloads.
- `src/mtools/py.typed` exposes inline typing to consumers.
- `tests/session_tools/test_signal_assertion.py` exercises runtime and installed type contracts.
- `README.md` demonstrates equality and bounds checks.

## Task 1 — Deliver the signal assertion

**Consumes** NumPy arrays and numeric pandas result columns, as well as ordinary numeric sequences.

**Produces** `assert_signal(signal, actual, time, *, expected, atol, rtol, tolerance_level, unit=None, frame=None) -> None` and corresponding overloads with `lower, upper=None` or `upper` in place of `expected`. Targets accept scalars or aligned samples. The tolerance level is a literal of the three approved strings.

1. Add runtime tests for the four supported target combinations, constants and arrays, both margins and inclusive limits, the first failure and its metadata, invalid combinations, tolerance parameters, and misaligned actual/time/target arrays. Add a downstream mypy test with valid calls and invalid calls checked through error-code-specific ignores and unused-ignore checking.
2. Run `uv run --no-sync pytest -n0 tests/session_tools/test_signal_assertion.py` before implementation. Expected failure comes from the missing public assertion.
3. Implement and export the overloads and assertion, add the typing marker, and document equality and bounds examples. Use `ValueError` for invalid target combinations, dimensions, and tolerance settings. Use `AssertionError` for a violation and show unexpanded targets at the first violating sample.
4. Run `uv run --no-sync pytest -n0 tests/session_tools/test_signal_assertion.py` and `uv run --no-sync mypy src tests`. Expected all tests pass and mypy reports success.
5. Commit as `feat: add sampled signal assertions`. Run the full repository checks and request whole-branch review.

