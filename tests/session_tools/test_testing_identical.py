"""Unit tests of ``mtools.testing.assert_solutions_identical``: equal in every bit, tolerance none."""

import struct

import numpy as np
import pandas as pd
import pytest

from mtools.testing import assert_solutions_identical

CONTEXT = "ctx"


def _table(**overrides) -> pd.DataFrame:
    columns = {
        "time": np.array([0.0, 1.0, 2.0]),
        "x": np.array([1.5, 2.5, 3.5]),
        "n": np.array([1, 2, 3], dtype=np.int64),
    }
    columns.update(overrides)
    return pd.DataFrame(columns)


class TestAssertSolutionsIdentical:
    """Exact comparison of solution tables: equal in every bit, tolerance none."""

    def test_identical_tables_pass(self):
        """Two equal tables pass."""
        assert_solutions_identical(_table(), _table(), context=CONTEXT)

    def test_shared_nan_passes(self):
        """Equal NaN bit patterns in both tables pass."""
        nan = np.array([np.nan, 1.0, 2.0])
        assert_solutions_identical(_table(x=nan), _table(x=nan.copy()), context=CONTEXT)

    def test_one_ulp_fails(self):
        """A one-ulp difference in a float column fails."""
        x = np.array([1.5, 2.5, 3.5])
        other = x.copy()
        other[1] = np.nextafter(other[1], np.inf)
        with pytest.raises(AssertionError, match=CONTEXT):
            assert_solutions_identical(_table(x=other), _table(x=x), context=CONTEXT)

    def test_signed_zero_fails(self):
        """0.0 versus -0.0 fails."""
        with pytest.raises(AssertionError, match=CONTEXT):
            assert_solutions_identical(
                _table(x=np.array([0.0, 1.0, 2.0])),
                _table(x=np.array([-0.0, 1.0, 2.0])),
                context=CONTEXT,
            )

    def test_nan_payload_fails(self):
        """NaNs with different payloads fail."""
        payload = struct.unpack("<d", struct.pack("<Q", 0x7FF8000000000001))[0]
        with pytest.raises(AssertionError, match=CONTEXT):
            assert_solutions_identical(
                _table(x=np.array([payload, 1.0, 2.0])),
                _table(x=np.array([np.nan, 1.0, 2.0])),
                context=CONTEXT,
            )

    def test_column_order_fails(self):
        """The same columns in a different order fail."""
        table = _table()
        with pytest.raises(AssertionError, match=CONTEXT):
            assert_solutions_identical(table[["time", "n", "x"]], table, context=CONTEXT)

    def test_missing_column_fails(self):
        """A missing column fails."""
        with pytest.raises(AssertionError, match=CONTEXT):
            assert_solutions_identical(_table().drop(columns="n"), _table(), context=CONTEXT)

    def test_dtype_change_fails(self):
        """An int64 column that becomes float64 with equal values fails."""
        with pytest.raises(AssertionError, match=CONTEXT):
            assert_solutions_identical(
                _table(n=np.array([1.0, 2.0, 3.0])), _table(), context=CONTEXT
            )

    def test_extension_dtype_change_fails(self):
        """A pandas extension dtype differs from the NumPy dtype it converts to."""
        table = _table().astype({"x": "Float64"})
        with pytest.raises(AssertionError, match="dtype"):
            assert_solutions_identical(table, _table(), context=CONTEXT)

    def test_row_count_fails(self):
        """A different row count fails."""
        with pytest.raises(AssertionError, match=CONTEXT):
            assert_solutions_identical(_table().iloc[:2], _table(), context=CONTEXT)

    def test_mapping_key_mismatch_fails(self):
        """A missing key in a result mapping fails and the message names the key."""
        with pytest.raises(AssertionError, match="'b'"):
            assert_solutions_identical(
                {"a": _table()}, {"a": _table(), "b": _table()}, context=CONTEXT
            )

    def test_mapping_values_compared_per_key(self):
        """A differing table under one key fails and the message names that key."""
        other = _table(x=np.array([9.0, 9.0, 9.0]))
        with pytest.raises(AssertionError, match=r"\['b'\]"):
            assert_solutions_identical(
                {"a": _table(), "b": other},
                {"a": _table(), "b": _table()},
                context=CONTEXT,
            )

    def test_unsupported_type_raises(self):
        """A reference that is neither a table nor a mapping raises TypeError."""
        with pytest.raises(TypeError):
            assert_solutions_identical(1, 1, context=CONTEXT)

    def test_table_reference_against_mapping_raises(self):
        """A table reference compared against a mapping raises TypeError."""
        with pytest.raises(TypeError, match="expected a solution table"):
            assert_solutions_identical({"a": _table()}, _table(), context=CONTEXT)

    def test_mapping_reference_against_table_raises(self):
        """A mapping reference compared against a table raises TypeError."""
        with pytest.raises(TypeError, match="expected a result mapping"):
            assert_solutions_identical(_table(), {"a": _table()}, context=CONTEXT)
