"""Can mtools' HydraZenRegistry register two groups that fill the same package (build.class_choices)?

Run from the repo root: uv run python docs/research/2026-12-12-hydra-path-keys/registry_check.py
"""

import hydra_zen

import mtools.hydra_registry as hydra_registry

registry = hydra_registry.HydraZenRegistry(store=hydra_zen.ZenStore())
print("first group :", registry.register_group_name("build/class_choices", "choice/guidance"))
try:
    registry.register_group_name("build/class_choices", "choice/navigation")
except ValueError as exc:
    print("second group:", type(exc).__name__, exc)
# A package path is normalized by splitting on '/' and '.', so a Modelica path in it nests.
print("normalized package:", registry._normalize_path("build/slots/processing_unit.guidance"))
