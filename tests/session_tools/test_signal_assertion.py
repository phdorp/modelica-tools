import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from mtools import testing

_WIDE_LONGDOUBLE = pytest.mark.skipif(
    np.finfo(np.longdouble).nmant <= 52, reason="longdouble is no wider than float64"
)


def test_signal_equality_accepts_scalar_and_aligned_targets() -> None:
    """Scalar and array targets within margin pass, aligned by position, not by index."""
    time = pd.Series([0.0, 1.0], index=[10, 11])
    testing.assert_signal(
        "x", [-9, -11], time, expected=-10, atol=0.5, rtol=0.05, tolerance_level="solver-limited"
    )
    testing.assert_signal(
        "x",
        pd.Series([-9.0, 22.5], index=[20, 21]),
        time,
        expected=np.array([-10.0, 20.0]),
        atol=0.5,
        rtol=0.1,
        tolerance_level="source-limited",
    )


def test_signal_bounds_include_expanded_endpoints() -> None:
    """Samples exactly on a lower or upper bound widened by the margin pass."""
    testing.assert_signal(
        "x", [-11.5], [0], lower=-10, atol=0.5, rtol=0.1, tolerance_level="source-limited"
    )
    testing.assert_signal(
        "x", [-2.5], [0], upper=-4, atol=0.5, rtol=0.25, tolerance_level="solver-limited"
    )
    testing.assert_signal(
        "x",
        [-11.5, 11.5],
        [0, 1],
        lower=np.array([-10, -5]),
        upper=[5, 10],
        atol=0.5,
        rtol=0.1,
        tolerance_level="source-limited",
    )


def test_signal_exact_comparison_preserves_integer_samples() -> None:
    """An integer one above the target 2**53 fails with zero tolerance and is shown unrounded."""
    with pytest.raises(AssertionError, match="actual=9007199254740993"):
        testing.assert_signal(
            "count", np.array([2**53 + 1]), [0], expected=2**53,
            atol=0, rtol=0, tolerance_level="exact",
        )


@pytest.mark.parametrize(
    "target",
    [
        {"expected": 2**53, "atol": 0.25},
        {"upper": 2**53, "atol": 0.25},
        {"expected": float(2**53), "atol": 0},
    ],
)
def test_signal_preserves_large_integer_precision(target: Any) -> None:
    """2**53 + 1 fails against 2**53 even where float64 would round the two together."""
    with pytest.raises(AssertionError, match="actual=9007199254740993"):
        testing.assert_signal(
            "count", np.array([2**53 + 1]), [0], rtol=0,
            tolerance_level="solver-limited", **target,
        )


@pytest.mark.parametrize(
    "options",
    [
        {"expected": -1.7e308, "atol": 0.0, "rtol": 1.5},
        {"upper": -1.7e308, "atol": 1e308, "rtol": 0.6},
    ],
)
def test_signal_comparison_does_not_pass_on_overflow(options: Any) -> None:
    """A violating sample still fails when the margin or difference overflows float64."""
    with pytest.raises(AssertionError, match=r"actual=1\.7e\+308"):
        testing.assert_signal("x", [1.7e308], [0], tolerance_level="source-limited", **options)


@pytest.mark.parametrize(
    ("actual", "time", "expected", "detail"),
    [
        (np.ma.array([1], mask=[True]), [0], 1, "actual=nan"),
        ([1], [0], np.ma.array([1], mask=[True]), "expected=nan"),
        (pd.Series([pd.NA], dtype="boolean"), [0], True, "actual=<NA>"),
        (pd.Series([np.int64(1), pd.NA], dtype=object), [0, 1], 1, "actual=<NA>"),
        (pd.Series([None], dtype=object), [0], pd.Series([None], dtype=object), "actual=None"),
        ([1], [np.nan], 1, "time=nan"),
    ],
)
def test_signal_reports_missing_sample(actual: Any, time: Any, expected: Any, detail: str) -> None:
    """A missing actual, time, or target value fails and appears in the diagnostic."""
    with pytest.raises(AssertionError, match=detail):
        testing.assert_signal("x", actual, time, expected=expected, atol=0, rtol=0, tolerance_level="exact")


def _count_exact_elements(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Return a list that collects the sample count of every call to the fraction path."""
    seen: list[int] = []
    original = testing._precise_signal_comparisons

    def spy(samples: Any, target: Any, *args: Any) -> Any:
        """Record the sample count, then delegate to the real fraction path."""
        seen.append(len(samples))
        return original(samples, target, *args)

    monkeypatch.setattr(testing, "_precise_signal_comparisons", spy)
    return seen


def test_masked_float_signal_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    """A masked array with nothing masked passes without any fraction-path samples."""
    seen = _count_exact_elements(monkeypatch)
    values = np.ma.array(np.linspace(0.0, 1.0, 100_000), mask=np.zeros(100_000, dtype=bool))
    time = np.arange(100_000.0)
    testing.assert_signal("x", values, time, expected=values, atol=1e-9, rtol=0, tolerance_level="exact")
    assert sum(seen) == 0


def test_large_int64_signal_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    """int64 samples above 2**53 equal to their target rarely reach the fraction path."""
    seen = _count_exact_elements(monkeypatch)
    values = np.arange(100_000, dtype=np.int64) + 2**53
    testing.assert_signal(
        "x", values, np.arange(100_000.0), expected=values, atol=1e-9, rtol=0, tolerance_level="exact"
    )
    assert sum(seen) < 10


def test_rounded_residual_does_not_hide_expected_violation() -> None:
    """A difference one past the margin fails although float64 rounds it onto the margin."""
    # Exact |diff| = 2**53 + 1 exceeds the margin 2**53; float rounds the residual down.
    with pytest.raises(AssertionError):
        testing.assert_signal(
            "x", np.array([-1]), [0], expected=np.array([2.0**53]), atol=0, rtol=1.0, tolerance_level="exact"
        )


def test_rounded_margin_does_not_reject_upper_boundary() -> None:
    """A sample exactly on an upper bound passes although float64 rounds the margin down."""
    # Exactly on the boundary: 1 <= -2**53 + (1 + 2**53); float rounds the margin to 2**53.
    testing.assert_signal(
        "x", np.array([1]), [0], upper=-(2.0**53), atol=1, rtol=1, tolerance_level="exact"
    )


def test_rounded_margin_does_not_reject_lower_boundary() -> None:
    """A sample exactly on a lower bound passes although float64 rounds the margin down."""
    # Exactly on the boundary: -1 >= 2**53 - (1 + 2**53); float rounds the margin to 2**53.
    testing.assert_signal(
        "x", np.array([-1]), [0], lower=2.0**53, atol=1, rtol=1, tolerance_level="exact"
    )


def test_equal_float_signal_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    """Float samples equal to their target at zero tolerance rarely reach the fraction path."""
    seen = _count_exact_elements(monkeypatch)
    values = np.sin(np.arange(100_000.0))
    testing.assert_signal(
        "x", values, np.arange(100_000.0), expected=values.copy(), atol=0, rtol=0, tolerance_level="exact"
    )
    assert sum(seen) < 10


def test_typical_float_signal_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    """Float samples well within tolerance rarely reach the fraction path."""
    seen = _count_exact_elements(monkeypatch)
    t = np.linspace(0, 10, 100_000)
    testing.assert_signal(
        "x", np.sin(t), t, expected=np.sin(t) + 1e-12, atol=1e-9, rtol=0, tolerance_level="exact"
    )
    assert sum(seen) < 10


def test_tolerance_below_float_resolution_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tolerance tiny relative to samples near 1e9 is decided without the fraction path."""
    seen = _count_exact_elements(monkeypatch)
    t = np.linspace(0, 10, 100_000)
    testing.assert_signal(
        "x", 1e9 + np.sin(t) + 1e-7, t, expected=1e9 + np.sin(t), atol=1e-6, rtol=0, tolerance_level="exact"
    )
    assert sum(seen) < 10


def test_difference_on_the_limit_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    """Differences exactly equal to the margin pass without the fraction path."""
    seen = _count_exact_elements(monkeypatch)
    t = np.arange(100_000.0)
    testing.assert_signal("x", t, t, expected=t - 1, atol=1, rtol=0, tolerance_level="exact")
    assert sum(seen) < 10


def test_difference_one_ulp_past_the_limit_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    """A margin one ulp below the difference fails at the first sample, without fractions."""
    seen = _count_exact_elements(monkeypatch)
    t = np.arange(100_000.0)
    with pytest.raises(AssertionError, match=r"time=0\.0, actual=0\.0, expected=-1\.0"):
        testing.assert_signal(
            "x", t, t, expected=t - 1, atol=np.nextafter(1.0, 0.0), rtol=0, tolerance_level="exact"
        )
    assert sum(seen) < 10


def test_large_int64_matches_equal_float_target_vectorized(monkeypatch: pytest.MonkeyPatch) -> None:
    """int64 samples near 2**60 match exactly equal float targets without fractions."""
    seen = _count_exact_elements(monkeypatch)
    values = 2**60 + 256 * np.arange(100_000, dtype=np.int64)  # exactly representable as float64
    testing.assert_signal(
        "x", values, np.arange(100_000.0), expected=values.astype(np.float64), atol=0, rtol=0,
        tolerance_level="exact",
    )
    assert sum(seen) < 10


def test_one_ulp_differences_report_first_sample_vectorized(monkeypatch: pytest.MonkeyPatch) -> None:
    """Targets one ulp from the samples fail at the first one, without fractions."""
    seen = _count_exact_elements(monkeypatch)
    t = np.arange(100_000.0)
    values = 2 + np.sin(t)
    with pytest.raises(AssertionError, match=r"time=0\.0, actual=2\.0, expected=2\.0000000000000004"):
        testing.assert_signal(
            "x", values, t, expected=np.nextafter(values, 4), atol=0, rtol=0, tolerance_level="exact"
        )
    assert sum(seen) < 10


@pytest.mark.parametrize(
    ("actual", "expected", "atol"),
    [
        (np.array([2**63 - 1]), 2.0**63, 1),
        (np.array([2**64 - 1], dtype=np.uint64), 2.0**64, 1),
        (np.array([2**64 - 2049], dtype=np.uint64), 2.0**64 - 2048, 1),
        (np.array([-(2**63)]), -(2.0**63) - 2048, 2048),
    ],
)
def test_integer_extremes_compare_exactly(actual: Any, expected: float, atol: int) -> None:
    """Near the int64/uint64 limits the exact margin passes and one ulp less fails."""
    testing.assert_signal("x", actual, [0], expected=expected, atol=atol, rtol=0, tolerance_level="exact")
    with pytest.raises(AssertionError, match=f"actual={actual[0]}"):
        testing.assert_signal(
            "x", actual, [0], expected=expected, atol=np.nextafter(float(atol), 0.0), rtol=0,
            tolerance_level="exact",
        )


@pytest.mark.parametrize("name", ["expected", "lower", "upper"])
def test_rounded_relative_margin_does_not_admit_sample(name: str) -> None:
    """A sample past ``rtol * target`` fails although float64 rounds the product up to it."""
    # 3 * float(1/3) is just below 1, though it rounds to 1.0 in float.
    direction = -1 if name == "lower" else 1
    options: Any = {name: 3.0}
    with pytest.raises(AssertionError, match=f"actual={3.0 + direction}"):
        testing.assert_signal("x", [3.0 + direction], [0], atol=0, rtol=1 / 3, tolerance_level="exact", **options)


def test_relative_margin_below_subnormal_resolution_stays_exact() -> None:
    """A sample past the margin by less than the smallest subnormal fails."""
    # The sample sits on rtol * target rounded; the exact product is smaller by
    # less than the smallest subnormal, so the sample is past the margin.
    with pytest.raises(AssertionError, match="actual=8.615099065184596e-308"):
        testing.assert_signal(
            "x", [8.615099065184596e-308], [0], upper=3.5123209816958493e-308, atol=0,
            rtol=1.4528222534561688, tolerance_level="exact",
        )


def test_margin_beyond_float_range_admits_sample() -> None:
    """A sample within a margin too large for float64 passes."""
    # The margin 1.7e308 + 0.85e308 overflows float, yet covers the tiny difference.
    testing.assert_signal(
        "x", [np.finfo(np.float64).max], [0], expected=1.7e308, atol=1.7e308, rtol=0.5,
        tolerance_level="exact",
    )


@pytest.mark.parametrize("name", ["expected", "lower", "upper"])
def test_zero_signal_matches_zero_target_without_tolerance(name: str) -> None:
    """Positive and negative zero samples pass a zero target or bound at zero tolerance."""
    options: Any = {name: 0.0}
    testing.assert_signal("x", [0.0, -0.0], [0, 1], atol=0, rtol=0, tolerance_level="exact", **options)


@pytest.mark.parametrize("value", [np.inf, -np.inf])
@pytest.mark.parametrize("name", ["expected", "lower", "upper"])
def test_infinite_sample_fails_against_equal_infinite_target(name: str, value: float) -> None:
    """An infinite sample fails even when the target or bound is the same infinity."""
    options: Any = {name: value}
    with pytest.raises(AssertionError, match=f"actual={value}"):
        testing.assert_signal("x", [value], [0], atol=0, rtol=0, tolerance_level="exact", **options)


_TINY = 2.0**-1074


@pytest.mark.parametrize(
    ("target", "atol", "rtol", "on", "past"),
    [(2 * _TINY, 3 * _TINY, 0, 3, 4), (16 * _TINY, 0, 0.25, 4, 5)],
    ids=["atol", "rtol"],
)
@pytest.mark.parametrize("name", ["expected", "lower", "upper"])
def test_subnormal_margin_boundary_is_inclusive(
    name: str, target: float, atol: float, rtol: float, on: int, past: int
) -> None:
    """A subnormal margin admits samples on it and rejects the first sample past it."""
    direction = -1 if name == "lower" else 1
    samples = target + direction * np.array([0, on, past]) * _TINY
    options: Any = {name: np.full(3, target), "atol": atol, "rtol": rtol}
    with pytest.raises(AssertionError, match=re.escape(f"time=2.0, actual={samples[2]}")):
        testing.assert_signal("x", samples, [0.0, 1.0, 2.0], tolerance_level="exact", **options)
    options[name] = np.full(2, target)
    testing.assert_signal("x", samples[:2], [0.0, 1.0], tolerance_level="exact", **options)


@_WIDE_LONGDOUBLE
def test_longdouble_sample_compares_without_float64_rounding() -> None:
    """A longdouble sample just past the margin fails and is shown in extended precision."""
    sample = np.array([np.longdouble(1) + np.longdouble(2) ** -60])
    with pytest.raises(AssertionError, match="actual=1.0000000000000000009"):
        testing.assert_signal("x", sample, [0], expected=1, atol=2.0**-61, rtol=0, tolerance_level="exact")


@_WIDE_LONGDOUBLE
def test_longdouble_tolerance_does_not_admit_sample_past_margin() -> None:
    """A longdouble ``atol`` is not rounded up to admit a sample a quarter past the margin."""
    # Exact gap: 1e16 + 2.25 - (1e16 + 2 + 0.5) = -1/4.
    atol: Any = np.longdouble(1e16) + np.longdouble(2.25)
    with pytest.raises(AssertionError, match=re.escape("actual=1.0000000000000002e+16,")):
        testing.assert_signal("x", [1e16 + 2], [0], expected=-0.5, atol=atol, rtol=0, tolerance_level="exact")


@_WIDE_LONGDOUBLE
def test_longdouble_tolerance_admits_sample_within_margin() -> None:
    """A longdouble ``atol`` admits a sample half a unit inside its exact margin."""
    # Exact gap: 1e16 + 3.5 - (1e16 + 2 + 1) = 1/2.
    atol: Any = np.longdouble(1e16) + np.longdouble(3.5)
    testing.assert_signal("x", [1e16 + 2], [0], expected=-1.0, atol=atol, rtol=0, tolerance_level="exact")


@pytest.mark.parametrize(
    ("actual", "detail"),
    [
        (np.array([0.1], dtype=np.float32), "actual=0.10000000149011612"),
        (np.array([1.1], dtype=np.float16), "actual=1.099609375"),
    ],
)
def test_narrow_float_diagnostic_shows_exact_value(actual: Any, detail: str) -> None:
    """float32 and float16 violations are shown with the exact value they hold."""
    with pytest.raises(AssertionError, match=re.escape(detail + ",")):
        testing.assert_signal("x", actual, [0.0], expected=0.1, atol=0, rtol=0, tolerance_level="exact")


def test_integer_tolerance_beyond_float_precision_is_exact() -> None:
    """An integer ``atol`` of 2**54 + 1 admits a difference equal to it but not one larger."""
    # 2**54 + 1 needs two float terms; float(2**54 + 1) == 2**54.
    testing.assert_signal(
        "x", np.array([2**54 + 1]), [0], expected=0, atol=2**54 + 1, rtol=0, tolerance_level="exact"
    )
    with pytest.raises(AssertionError, match=f"actual={2**54 + 2}"):
        testing.assert_signal(
            "x", np.array([2**54 + 2]), [0], expected=0, atol=2**54 + 1, rtol=0, tolerance_level="exact"
        )


def _count_expansion_elements(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Return a list that collects the sample count of every call to the expansion tier."""
    seen: list[int] = []
    original = testing._expansion_signal_comparisons

    def spy(samples: Any, *args: Any) -> Any:
        """Record the sample count, then delegate to the real expansion tier."""
        seen.append(len(samples))
        return original(samples, *args)

    monkeypatch.setattr(testing, "_expansion_signal_comparisons", spy)
    return seen


@pytest.mark.parametrize(
    "values",
    [np.sin(np.arange(100_000.0)), 2**60 + np.arange(100_000, dtype=np.int64)],
    ids=["float64", "int64"],
)
def test_equal_values_skip_expansion_comparison(monkeypatch: pytest.MonkeyPatch, values: Any) -> None:
    """Samples equal to their target are accepted before the expansion tier."""
    seen = _count_expansion_elements(monkeypatch)
    testing.assert_signal(
        "x", values, np.arange(100_000.0), expected=values.copy(), atol=0, rtol=0, tolerance_level="exact"
    )
    assert sum(seen) == 0


@pytest.mark.parametrize("name", ["expected", "lower", "upper"])
@pytest.mark.parametrize("offset", [2**53, 2**60, -(2**60)])
def test_large_integer_margin_boundary_is_inclusive(name: str, offset: int) -> None:
    """A large int64 sample on the margin passes and one unit beyond it fails."""
    target = np.full(1000, offset, dtype=np.int64)
    direction = -1 if name == "lower" else 1
    samples = target.copy()
    samples[100] = offset + direction * 4  # exactly on the margin
    options: Any = {name: target, "atol": 4, "rtol": 0}
    testing.assert_signal("x", samples, np.arange(1000.0), tolerance_level="exact", **options)
    samples[500] = offset + direction * 5  # one beyond the margin
    with pytest.raises(AssertionError, match=f"time=500.0, actual={offset + direction * 5}"):
        testing.assert_signal("x", samples, np.arange(1000.0), tolerance_level="exact", **options)


@pytest.mark.parametrize("kind", [float, int])
def test_masked_sample_fails_and_unmasked_values_compare_exactly(kind: Any) -> None:
    """An off-by-one unmasked sample is reported first; once tolerated, the masked one fails."""
    base = 2**53 if kind is int else 1.0
    data = np.array([base, base + 1, base + 1], dtype=kind)
    masked = np.ma.array(data, mask=[False, False, True])
    # The unmasked second sample differs from the target by one: reported exactly.
    with pytest.raises(AssertionError, match=f"time=1.0, actual={base + 1}"):
        testing.assert_signal("x", masked, [0.0, 1.0, 2.0], expected=base, atol=0, rtol=0, tolerance_level="exact")
    # With that sample accepted, the masked sample is the violation.
    with pytest.raises(AssertionError, match="time=2.0, actual=nan"):
        testing.assert_signal("x", masked, [0.0, 1.0, 2.0], expected=base + 1, atol=1, rtol=0, tolerance_level="exact")


def test_signal_equality_reports_first_violation() -> None:
    """An equality failure names signal, time, values, level, unit, and frame of the first miss."""
    with pytest.raises(AssertionError) as failure:
        testing.assert_signal(
            "position",
            [1, 21, 33],
            [0, 0.125, 0.25],
            expected=[1, 20, 30],
            atol=0,
            rtol=0,
            tolerance_level="exact",
            unit="m",
            frame="world",
        )
    message = str(failure.value)
    for detail in ("position", "time=0.125", "actual=21", "expected=20", "exact", "unit=m", "frame=world"):
        assert detail in message


def test_signal_bounds_report_first_violation_across_both_bounds() -> None:
    """A two-sided failure reports the earliest violating sample with both of its bounds."""
    with pytest.raises(AssertionError) as failure:
        testing.assert_signal(
            "speed", [0, 12, -20], [0, 0.5, 1], lower=[-5, -4, -3], upper=[6, 8, 10],
            atol=0.5, rtol=0.25, tolerance_level="solver-limited",
        )
    message = str(failure.value)
    for detail in ("speed", "time=0.5", "actual=12", "lower=-4", "upper=8", "solver-limited"):
        assert detail in message


@pytest.mark.parametrize(
    ("target", "value"),
    [("lower", -11.75), ("upper", -2.25), ("expected", -11.75), ("lower", np.nan), ("upper", np.nan)],
)
def test_signal_rejects_values_outside_tolerance(target: str, value: float) -> None:
    """A sample past the margin, or NaN, fails with a diagnostic naming the target."""
    options: Any = {target: -10 if target != "upper" else -4}
    with pytest.raises(AssertionError, match=target):
        testing.assert_signal(
            "x", [value], [0], atol=0.5, rtol=0.1 if target != "upper" else 0.25,
            tolerance_level="solver-limited", **options,
        )


@pytest.mark.parametrize(
    ("actual", "time", "options", "invalid"),
    [
        ([1], [0], {}, "expected|lower|upper"),
        ([1], [0], {"expected": 1, "lower": 0}, "expected"),
        ([1], [0], {"expected": 1, "upper": 2}, "expected"),
        (1, [0], {"expected": 1}, "actual"),
        ([1], [[0]], {"expected": 1}, "time"),
        ([1, 2], [0], {"expected": 1}, "actual|time"),
        ([1, 2], [0, 1], {"expected": [1]}, "expected"),
        ([1], [0], {"lower": [[0]]}, "lower"),
        ([1, 2], [0, 1], {"lower": 0, "upper": [2]}, "upper"),
        ([1], [0], {"expected": 1, "atol": -1}, "atol"),
        ([1], [0], {"expected": 1, "rtol": np.inf}, "rtol"),
        ([1], [0], {"expected": 1, "tolerance_level": "unknown"}, "tolerance_level"),
        ([1], [0], {"expected": 1, "atol": 10**400}, "atol"),
        ([1], [0], {"expected": 1, "rtol": 10**400}, "rtol"),
        ([1j], [0], {"expected": 1}, "actual must be real"),
        (pd.Series([1j], dtype=object), [0], {"expected": 1}, "actual must be real"),
        ([1], [0j], {"expected": 1}, "time must be real"),
        ([1], [0], {"expected": 1 + 0j}, "expected must be real"),
        ([1], [0], {"lower": np.array([0j])}, "lower must be real"),
        ([1], [0], {"upper": [2 + 0j]}, "upper must be real"),
    ],
)
def test_signal_rejects_invalid_arguments(
    actual: Any, time: Any, options: dict[str, Any], invalid: str
) -> None:
    """Invalid targets, shapes, tolerances, levels, or complex values raise ``ValueError``."""
    keywords: Any = {"atol": 0, "rtol": 0, "tolerance_level": "exact", **options}
    with pytest.raises(ValueError, match=invalid):
        testing.assert_signal("x", actual, time, **keywords)


def test_installed_signal_assertion_overloads(tmp_path: Path) -> None:
    """mypy accepts the valid call forms of the installed package and rejects invalid ones."""
    example = tmp_path / "example.py"
    example.write_text(
        """\
import numpy as np
import pandas as pd
from mtools.testing import assert_signal

actual = pd.Series([1.0])
time = np.array([0])
assert_signal("x", actual, time, expected=1, atol=0, rtol=0, tolerance_level="exact", unit="m")
assert_signal("x", actual, time, lower=[0.0], atol=0, rtol=0, tolerance_level="solver-limited")
assert_signal("x", actual, time, upper=np.array([2]), atol=0, rtol=0, tolerance_level="source-limited")
assert_signal("x", actual, time, lower=0, upper=2, atol=0, rtol=0, tolerance_level="exact", frame="world")
assert_signal("x", actual, time, atol=0, rtol=0, tolerance_level="exact")  # type: ignore[call-overload]
assert_signal("x", actual, time, expected=1, lower=0, atol=0, rtol=0, tolerance_level="exact")  # type: ignore[call-overload]
assert_signal("x", actual, time, expected=1, upper=2, atol=0, rtol=0, tolerance_level="exact")  # type: ignore[call-overload]
assert_signal("x", actual, time, expected=1, atol=0, rtol=0)  # type: ignore[call-overload]
assert_signal("x", actual, time, expected=1, atol=0, rtol=0, tolerance_level="wrong")  # type: ignore[call-overload]
""",
        encoding="utf-8",
    )
    config = tmp_path / "mypy.ini"
    config.write_text("[mypy]\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--config-file", str(config), "--warn-unused-ignores", str(example)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
