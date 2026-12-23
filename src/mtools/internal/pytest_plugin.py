"""pytest plugin that records the session's temporary directory for failure plots.

pytest loads this in every session of an environment with mtools installed, so
it must stay cheap: no Matplotlib, Hydra, pandas or NumPy.
"""

from __future__ import annotations
