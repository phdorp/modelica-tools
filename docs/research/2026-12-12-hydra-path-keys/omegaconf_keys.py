"""OmegaConf 2.3.0: flat dotted keys vs nested keys in a `dict[str, str]` structured-config field.

Run from the repo root:
    uv run python docs/research/2026-12-12-hydra-path-keys/omegaconf_keys.py
    uv run python docs/research/2026-12-12-hydra-path-keys/omegaconf_keys.py --struct
"""

import dataclasses
import sys
from typing import Any

from omegaconf import OmegaConf


@dataclasses.dataclass
class Build:
    class_choices: dict[str, str] = dataclasses.field(default_factory=dict)
    slots: dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class Run:
    build: Build = dataclasses.field(default_factory=Build)


def show(label, fn):
    try:
        print(f"{label:<60} -> {fn()!r}")
    except Exception as exc:  # noqa: BLE001
        print(f"{label:<60} -> {type(exc).__name__}: {str(exc).splitlines()[0]}")


STRUCT = "--struct" in sys.argv


def fresh():
    cfg = OmegaConf.structured(Run)
    if STRUCT:  # Hydra sets the struct flag on the composed config
        OmegaConf.set_struct(cfg, True)
    return cfg


K = "processing_unit.guidance"
V = "flight_physics.gnc.guidance.GuidancePN"

print(f"struct flag set on root: {STRUCT}")
print("== dict[str, str]: flat dotted key ==")
cfg = fresh()
show("struct flag on class_choices", lambda: OmegaConf.is_struct(cfg.build.class_choices))
show("item assignment cfg.build.class_choices[K] = V", lambda: cfg.build.class_choices.__setitem__(K, V))
show("  keys after", lambda: list(cfg.build.class_choices.keys()))
show("  container", lambda: OmegaConf.to_container(cfg.build.class_choices))
show("OmegaConf.select(cfg, 'build.class_choices.' + K)", lambda: OmegaConf.select(cfg, "build.class_choices." + K))
show("OmegaConf.select(cfg, 'build.class_choices[' + K + ']')", lambda: OmegaConf.select(cfg, f"build.class_choices[{K}]"))
show("interpolation ${build.class_choices[" + K + "]}", lambda: OmegaConf.create({"x": "${build.class_choices[" + K + "]}", **OmegaConf.to_container(cfg)}).x)
show("index with brackets key a.b[2].c", lambda: cfg.build.class_choices.__setitem__("a.b[2].c", V))
show("  keys after", lambda: list(cfg.build.class_choices.keys()))
show("assign non-str value (int 3)", lambda: cfg.build.class_choices.__setitem__("x.y", 3))
show("  value stored", lambda: cfg.build.class_choices["x.y"])
show("assign a dict value (nesting) into dict[str, str]", lambda: cfg.build.class_choices.__setitem__("processing_unit", {"guidance": V}))

print("\n== merge keeps flat keys; two partial dicts combine ==")
a = OmegaConf.create({"build": {"class_choices": {K: V}}})
b = OmegaConf.create({"build": {"class_choices": {"processing_unit.navigation": "pkg.EKF"}}})
show("merge(Run, a, b).build.class_choices", lambda: OmegaConf.to_container(OmegaConf.merge(fresh(), a, b).build.class_choices))
c = OmegaConf.create({"build": {"class_choices": {K: "pkg.GuidancePure"}}})
show("merge(Run, a, c): same key, later wins", lambda: OmegaConf.to_container(OmegaConf.merge(fresh(), a, c).build.class_choices))

print("\n== dotted paths ARE split by update / from_dotlist (the mechanism Hydra overrides use) ==")
cfg = fresh()
show("OmegaConf.update(cfg, 'build.class_choices.' + K, V)", lambda: OmegaConf.update(cfg, "build.class_choices." + K, V))
show("OmegaConf.update(cfg, 'build.class_choices', {K: V}, merge=True)", lambda: OmegaConf.update(cfg, "build.class_choices", {K: V}, merge=True))
show("  container", lambda: OmegaConf.to_container(cfg.build.class_choices))
show("OmegaConf.from_dotlist(['build.class_choices.' + K + '=' + V])", lambda: OmegaConf.to_container(OmegaConf.from_dotlist([f"build.class_choices.{K}={V}"])))

print("\n== dict[str, Any] nested alternative ==")
cfg = fresh()
show("OmegaConf.update(cfg, 'build.slots.processing_unit.guidance', V)", lambda: OmegaConf.update(cfg, "build.slots.processing_unit.guidance", V))
show("  container", lambda: OmegaConf.to_container(cfg.build.slots))
show("OmegaConf.select(cfg, 'build.slots.processing_unit.guidance')", lambda: OmegaConf.select(cfg, "build.slots.processing_unit.guidance"))
show("OmegaConf.update(cfg, 'build.slots.a.b[2].c', V)", lambda: OmegaConf.update(cfg, "build.slots.a.b[2].c", V))
show("  container", lambda: OmegaConf.to_container(cfg.build.slots))
show("ambiguity: slot at a node that also has children", lambda: OmegaConf.update(cfg, "build.slots.processing_unit", "pkg.Unit2"))
show("  container", lambda: OmegaConf.to_container(cfg.build.slots))

print("\n== reserved / colliding names as keys ==")
for name in ["keys", "items", "get", "pop", "values", "copy", "_target_", "_partial_", "defaults", "hydra", "_content", "_metadata", "_parent"]:
    cfg = fresh()
    show(f"flat  class_choices['unit.{name}'] = V", lambda: (cfg.build.class_choices.__setitem__(f"unit.{name}", V), list(cfg.build.class_choices))[1])
    cfg = fresh()
    show(f"nested update build.slots.unit.{name} = V", lambda: (OmegaConf.update(cfg, f"build.slots.unit.{name}", V), OmegaConf.to_container(cfg.build.slots))[1])
cfg = OmegaConf.structured(Run)
OmegaConf.update(cfg, "build.slots.unit.keys", V)
show("attribute access cfg.build.slots.unit.keys", lambda: cfg.build.slots.unit.keys)
show("item access cfg.build.slots.unit['keys']", lambda: cfg.build.slots.unit["keys"])
