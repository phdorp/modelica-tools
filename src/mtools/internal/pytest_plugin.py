"""pytest plugin that finds the session's temporary directory for failure plots.

pytest loads this in every session of an environment with mtools installed, so
it must stay cheap: no Matplotlib, Hydra, pandas or NumPy.
"""

from __future__ import annotations

from pathlib import Path

import pytest

# Imported for its ``START_DIR``, which is then taken at session start.
from mtools.internal.omc import workdir  # noqa: F401

#: The running sessions, innermost last: a test can run pytest in its own process.
_configs: list[pytest.Config] = []


def pytest_configure(config: pytest.Config) -> None:
    _configs.append(config)
    # Not in ``pytest_unconfigure``, which also runs if a conftest aborted before this hook.
    config.add_cleanup(lambda: _configs.remove(config))


def base_temp() -> Path | None:
    """The base temporary directory of the running session, if it has one.

    Read from pytest's private attribute, as its own plugins do: requesting the
    ``tmp_path_factory`` fixture would run a project's override of it in every
    session, even if no test uses it. ``-p no:tmpdir`` leaves the attribute out.
    """
    factory = getattr(_configs[-1], "_tmp_path_factory", None) if _configs else None
    return None if factory is None else factory.getbasetemp()
