"""pytest plugin that records the session's temporary directory for failure plots.

pytest loads this in every session of an environment with mtools installed, so
it must stay cheap: no Matplotlib, Hydra, pandas or NumPy.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

# Imported for its ``START_DIR``, which is then taken at session start.
from mtools.internal.omc import workdir  # noqa: F401

_factory: pytest.TempPathFactory | None = None


def base_temp() -> Path | None:
    """The base temporary directory of the running session, if it has one."""
    return None if _factory is None else _factory.getbasetemp()


@pytest.fixture(scope="session", autouse=True)
def _mtools_plot_base(request: pytest.FixtureRequest) -> Iterator[None]:
    """Record the session's ``tmp_path_factory``, and restore an outer session's."""
    global _factory
    previous = _factory
    try:
        _factory = request.getfixturevalue("tmp_path_factory")
    except pytest.exit.Exception:  # an ``Exception``, unlike fail and skip
        raise
    # No such fixture (``-p no:tmpdir``), or a project's override of it that has
    # a narrower scope, raises, fails or skips. That only costs the plot location.
    except (Exception, pytest.fail.Exception, pytest.skip.Exception):
        _factory = None
    yield
    _factory = previous
