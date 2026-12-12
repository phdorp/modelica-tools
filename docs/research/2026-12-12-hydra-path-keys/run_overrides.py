"""Run app.py with command-line overrides and print what Hydra composes for each.

Run from the repo root: uv run python docs/research/2026-12-12-hydra-path-keys/run_overrides.py
"""

import subprocess
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).with_name("app.py")
OUT = tempfile.mkdtemp(prefix="hydra-path-keys-")
QUIET = ["hydra/job_logging=none", "hydra/hydra_logging=none", f"hydra.run.dir={OUT}/run", f"hydra.sweep.dir={OUT}/sweep"]

CASES: list[tuple[str, list[str]]] = [
    ("defaults only", []),
    # --- flat dict[str, str], dotted key in the override path
    ("flat: path, no prefix (existing key)", ["build.class_choices.processing_unit.guidance=X"]),
    ("flat: path, + (new key)", ["+build.class_choices.processing_unit.thrust=X"]),
    ("flat: path, ++", ["++build.class_choices.processing_unit.guidance=X"]),
    ("flat: path, quoted key", ["build.class_choices.'processing_unit.guidance'=X"]),
    ("flat: path, bracket key", ["build.class_choices[processing_unit.guidance]=X"]),
    # --- flat, dict value
    ("flat: dict value, no prefix", ["build.class_choices={processing_unit.guidance:X}"]),
    ("flat: dict value, +", ["+build.class_choices={processing_unit.guidance:X}"]),
    ("flat: dict value, ++ (existing key)", ["++build.class_choices={processing_unit.guidance:X}"]),
    ("flat: dict value, ++ (new key)", ["++build.class_choices={processing_unit.thrust:Y}"]),
    ("flat: dict value, ++ index key a.b[2].c", ["++build.class_choices={a.b[2].c:X}"]),
    ("flat: dict value, ++ quoted index key", ["++build.class_choices={'a.b[2].c':X}"]),
    ("flat: dict value, ++ escaped index key a.b\\[2\\].c", [r"++build.class_choices={a.b\[2\].c:X}"]),
    ("flat: dict value, ++ escaped 2-D index key", [r"++build.class_choices={a.b\[1\,2\].c:X}"]),
    ("flat: dict value, no prefix (new key)", ["build.class_choices={processing_unit.thrust:Y}"]),
    ("flat: dict value, + (new key)", ["+build.class_choices={processing_unit.thrust:Y}"]),
    ("flat: dict value, ++ key unit._target_", ["++build.class_choices={unit._target_:X}"]),
    ("flat: dict value, ++ key unit.keys / unit.hydra", ["++build.class_choices={unit.keys:X,unit.hydra:Y}"]),
    ("flat: top-level slot named _target_", ["++build.class_choices={_target_:builtins.dict}"]),
    ("flat: top-level slot named _target_ (Modelica class)", ["++build.class_choices={_target_:flight_physics.Vehicle}"]),
    ("flat: slot and child slot on one path", ["++build.class_choices={processing_unit:pkg.Unit2}"]),
    ("flat: delete entry with ~path", ["~build.class_choices.processing_unit.guidance"]),
    ("flat: assign {} (merges, does not clear)", ["build.class_choices={}"]),
    ("flat: delete whole dict with ~", ["~build.class_choices"]),
    ("flat: replace whole dict: ~ then +", ["~build.class_choices", "+build.class_choices={a.b:X}"]),
    ("flat: two dict overrides, single run", ["++build.class_choices={processing_unit.guidance:A}", "++build.class_choices={processing_unit.navigation:C}"]),
    # --- groups
    ("group: choose other option", ["choice/guidance=pure"]),
    ("group: two groups, same entry (later wins)", ["+choice/guidance_alt=alt"]),
    ("group: drop one group", ["~choice/navigation"]),
    ("group: group named by Modelica path", ["+slotpath/processing_unit.guidance=pure"]),
    # --- nested dict[str, Any]
    ("nested: path, no prefix (existing key)", ["build.slots.processing_unit.guidance=X"]),
    ("nested: path, no prefix (new key)", ["build.slots.processing_unit.thrust=X"]),
    ("nested: path, + (new key)", ["+build.slots.processing_unit.thrust=X"]),
    ("nested: path, + index a.b[2].c", ["+build.slots.a.b[2].c=X"]),
    ("nested: path, + index as a.b.2.c", ["+build.slots.a.b.2.c=X"]),
    ("nested: path, + unit.keys", ["+build.slots.unit.keys=X"]),
    ("nested: path, + unit.hydra / unit.defaults", ["+build.slots.unit.hydra=X", "+build.slots.unit.defaults=Y"]),
    ("nested: path, + unit._target_", ["+build.slots.unit._target_=builtins.dict"]),
    ("nested: delete entry with ~path", ["~build.slots.processing_unit.guidance"]),
    ("nested: slot and child slot on one path", ["++build.slots.processing_unit=X"]),
    # --- multirun
    ("sweep: group options", ["-m", "choice/guidance=pn,pure"]),
    ("sweep: flat dict values with ++", ["-m", "++build.class_choices={processing_unit.guidance:A},{processing_unit.guidance:B}"]),
    ("sweep: flat dict values via choice()", ["-m", "++build.class_choices=choice({processing_unit.guidance:A},{processing_unit.guidance:B})"]),
    ("sweep: flat escaped index key", ["-m", r"++build.class_choices={a.b\[2\].c:A},{a.b\[2\].c:B}"]),
    ("sweep: two entries, cartesian product", ["-m", "++build.class_choices={processing_unit.guidance:A},{processing_unit.guidance:B}", "choice/navigation=ekf,ukf"]),
    ("sweep: two flat entries in two dict overrides", ["-m", "++build.class_choices={processing_unit.guidance:A},{processing_unit.guidance:B}", "++build.class_choices={processing_unit.navigation:C},{processing_unit.navigation:D}"]),
    ("sweep: flat path with ++", ["-m", "++build.class_choices.processing_unit.guidance=A,B"]),
    ("sweep: nested path", ["-m", "build.slots.processing_unit.guidance=A,B"]),
    ("sweep: two nested entries", ["-m", "build.slots.processing_unit.guidance=A,B", "build.slots.processing_unit.navigation=C,D"]),
]

only = sys.argv[1:]
for label, overrides in CASES:
    if only and not any(o in label for o in only):
        continue
    proc = subprocess.run(
        [sys.executable, str(APP), *overrides, *QUIET], capture_output=True, text=True
    )
    print(f"\n### {label}\n$ app.py {' '.join(repr(o) for o in overrides)}   (exit {proc.returncode})")
    out = (proc.stdout + proc.stderr).strip().splitlines()
    print("\n".join(line for line in out if line.strip() and not line.startswith(("Set the environment", "[20"))))
