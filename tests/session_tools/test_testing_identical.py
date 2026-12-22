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
        with pytest.raises(AssertionError, match="ctx: signal 'x' differs"):
            assert_solutions_identical(_table(x=other), _table(x=x), context=CONTEXT)

    def test_signed_zero_fails(self):
        """0.0 versus -0.0 fails."""
        with pytest.raises(AssertionError, match="ctx: signal 'x' differs in its bit pattern"):
            assert_solutions_identical(
                _table(x=np.array([0.0, 1.0, 2.0])),
                _table(x=np.array([-0.0, 1.0, 2.0])),
                context=CONTEXT,
            )

    def test_nan_payload_fails(self):
        """NaNs with different payloads fail."""
        payload = struct.unpack("<d", struct.pack("<Q", 0x7FF8000000000001))[0]
        with pytest.raises(AssertionError, match="ctx: signal 'x' differs in its bit pattern"):
            assert_solutions_identical(
                _table(x=np.array([payload, 1.0, 2.0])),
                _table(x=np.array([np.nan, 1.0, 2.0])),
                context=CONTEXT,
            )

    def test_column_order_fails(self):
        """The same columns in a different order fail."""
        table = _table()
        with pytest.raises(AssertionError, match="ctx: output signal order differs"):
            assert_solutions_identical(table[["time", "n", "x"]], table, context=CONTEXT)

    def test_missing_column_fails(self):
        """A missing column fails."""
        with pytest.raises(AssertionError, match=r"ctx: output signals differ; missing \['n'\]"):
            assert_solutions_identical(_table().drop(columns="n"), _table(), context=CONTEXT)

    def test_dtype_change_fails(self):
        """An int64 column that becomes float64 with equal values fails."""
        with pytest.raises(AssertionError, match="ctx: signal 'n' dtype differs"):
            assert_solutions_identical(
                _table(n=np.array([1.0, 2.0, 3.0])), _table(), context=CONTEXT
            )

    def test_extension_dtype_change_fails(self):
        """A pandas extension dtype differs from the NumPy dtype it converts to."""
        table = _table().astype({"x": "Float64"})
        with pytest.raises(AssertionError, match="ctx: signal 'x' dtype differs"):
            assert_solutions_identical(table, _table(), context=CONTEXT)

    def test_row_count_fails(self):
        """A different row count fails."""
        with pytest.raises(AssertionError, match="ctx: solution length differs"):
            assert_solutions_identical(_table().iloc[:2], _table(), context=CONTEXT)

    def test_index_value_fails(self):
        """A different row label fails."""
        with pytest.raises(AssertionError, match="ctx: row index differs"):
            assert_solutions_identical(_table().set_axis([0, 1, 5]), _table(), context=CONTEXT)

    def test_index_dtype_fails(self):
        """Row labels of equal value but another dtype fail."""
        with pytest.raises(AssertionError, match="ctx: row index dtype differs"):
            assert_solutions_identical(_table().set_axis([0.0, 1.0, 2.0]), _table(), context=CONTEXT)

    @pytest.mark.parametrize(
        "values",
        [
            pd.Series(["a", None, np.nan], dtype="object"),
            pd.Series(["a", pd.NA, "b"], dtype="string"),
            pd.Series([1.5, pd.NA, 2.5], dtype="Float64"),
        ],
        ids=["object", "string", "Float64"],
    )
    def test_missing_values_match_their_copy(self, values):
        """A text or extension column with missing values equals its own copy."""
        assert_solutions_identical(_table(n=values), _table(n=values.copy()), context=CONTEXT)

    @pytest.mark.parametrize(
        ("value", "other"),
        [(1, True), (0.0, -0.0), (None, np.nan), ("a", "b")],
        ids=["type", "signed zero", "missing marker", "text"],
    )
    def test_object_value_fails(self, value, other):
        """In an object column, a value of another type or with other bits fails."""
        with pytest.raises(AssertionError, match="ctx: signal 'n' differs in row 1"):
            assert_solutions_identical(
                _table(n=pd.Series(["a", value, "c"], dtype="object")),
                _table(n=pd.Series(["a", other, "c"], dtype="object")),
                context=CONTEXT,
            )

    def test_large_integer_beside_a_missing_value_fails(self):
        """A nullable integer column with a missing value is compared as integers."""

        def table(integer: int) -> pd.DataFrame:
            return pd.DataFrame({"n": pd.array([integer, None], dtype="Int64")})

        with pytest.raises(AssertionError, match="ctx: signal 'n' differs in row 0"):  # both are 2**53 as a float
            assert_solutions_identical(table(2**53 + 1), table(2**53), context=CONTEXT)

    def test_large_integer_under_a_repeated_name_fails(self):
        """Columns that share a name are compared one by one, each in its own dtype."""

        def table(integer: int) -> pd.DataFrame:
            return pd.DataFrame({"n": [integer], "x": [0.5]}).set_axis(["x", "x"], axis="columns")

        with pytest.raises(AssertionError, match="ctx: signal 'x' differs"):  # both are 2**53 as a float
            assert_solutions_identical(table(2**53 + 1), table(2**53), context=CONTEXT)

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
