import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from mtools import testing


def test_signal_equality_accepts_scalar_and_aligned_targets() -> None:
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
    with pytest.raises(AssertionError, match=detail):
        testing.assert_signal("x", actual, time, expected=expected, atol=0, rtol=0, tolerance_level="exact")


def _count_exact_elements(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    seen: list[int] = []
    original = testing._precise_signal_comparisons

    def spy(samples: Any, target: Any, *args: Any) -> Any:
        seen.append(len(samples))
        return original(samples, target, *args)

    monkeypatch.setattr(testing, "_precise_signal_comparisons", spy)
    return seen


def test_masked_float_signal_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _count_exact_elements(monkeypatch)
    values = np.ma.array(np.linspace(0.0, 1.0, 100_000), mask=np.zeros(100_000, dtype=bool))
    time = np.arange(100_000.0)
    testing.assert_signal("x", values, time, expected=values, atol=1e-9, rtol=0, tolerance_level="exact")
    assert sum(seen) == 0


def test_large_int64_signal_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _count_exact_elements(monkeypatch)
    values = np.arange(100_000, dtype=np.int64) + 2**53
    testing.assert_signal(
        "x", values, np.arange(100_000.0), expected=values, atol=1e-9, rtol=0, tolerance_level="exact"
    )
    assert sum(seen) < 10


def test_rounded_residual_does_not_hide_expected_violation() -> None:
    # Exact |diff| = 2**53 + 1 exceeds the margin 2**53; float rounds the residual down.
    with pytest.raises(AssertionError):
        testing.assert_signal(
            "x", np.array([-1]), [0], expected=np.array([2.0**53]), atol=0, rtol=1.0, tolerance_level="exact"
        )


def test_rounded_margin_does_not_reject_upper_boundary() -> None:
    # Exactly on the boundary: 1 <= -2**53 + (1 + 2**53); float rounds the margin to 2**53.
    testing.assert_signal(
        "x", np.array([1]), [0], upper=-(2.0**53), atol=1, rtol=1, tolerance_level="exact"
    )


def test_rounded_margin_does_not_reject_lower_boundary() -> None:
    # Exactly on the boundary: -1 >= 2**53 - (1 + 2**53); float rounds the margin to 2**53.
    testing.assert_signal(
        "x", np.array([-1]), [0], lower=2.0**53, atol=1, rtol=1, tolerance_level="exact"
    )


def test_equal_float_signal_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _count_exact_elements(monkeypatch)
    values = np.sin(np.arange(100_000.0))
    testing.assert_signal(
        "x", values, np.arange(100_000.0), expected=values.copy(), atol=0, rtol=0, tolerance_level="exact"
    )
    assert sum(seen) < 10


def test_typical_float_signal_uses_vectorized_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _count_exact_elements(monkeypatch)
    t = np.linspace(0, 10, 100_000)
    testing.assert_signal(
        "x", np.sin(t), t, expected=np.sin(t) + 1e-12, atol=1e-9, rtol=0, tolerance_level="exact"
    )
    assert sum(seen) < 10


@pytest.mark.skipif(np.finfo(np.longdouble).nmant <= 52, reason="longdouble is no wider than float64")
def test_longdouble_sample_compares_without_float64_rounding() -> None:
    sample = np.array([np.longdouble(1) + np.longdouble(2) ** -60])
    with pytest.raises(AssertionError, match="actual=1.0000000000000000009"):
        testing.assert_signal("x", sample, [0], expected=1, atol=2.0**-61, rtol=0, tolerance_level="exact")


@pytest.mark.parametrize("name", ["expected", "lower", "upper"])
@pytest.mark.parametrize("offset", [2**53, 2**60, -(2**60)])
def test_large_integer_margin_boundary_is_inclusive(name: str, offset: int) -> None:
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
    keywords: Any = {"atol": 0, "rtol": 0, "tolerance_level": "exact", **options}
    with pytest.raises(ValueError, match=invalid):
        testing.assert_signal("x", actual, time, **keywords)


def test_installed_signal_assertion_overloads(tmp_path: Path) -> None:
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
