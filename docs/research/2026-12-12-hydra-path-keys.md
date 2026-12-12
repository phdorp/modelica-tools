# Class choices keyed by Modelica paths in a Hydra run config

Date: 2026-12-12
Ticket: [#123](https://github.com/phdorp/modelica-tools/issues/123) (map [#120](https://github.com/phdorp/modelica-tools/issues/120), feeds [#124](https://github.com/phdorp/modelica-tools/issues/124)).
Versions (from `uv.lock` on `main`): hydra-core 1.3.8, omegaconf 2.3.0, hydra-zen 0.17.2, antlr4-python3-runtime 4.9.3.
Scripts and their recorded output: [`2026-12-12-hydra-path-keys/`](2026-12-12-hydra-path-keys/).

## Question

Can the run config carry a mapping keyed by Modelica paths, for example
`build.class_choices = {"processing_unit.guidance": "flight_physics.gnc.guidance.GuidancePN"}`,
so that:

- a config-group option fills one entry, and two groups fill different entries without overwriting each other;
- an entry can be set or changed from the command line;
- a multirun sweep over an entry works?

How does that compare with nesting the path (`build.slots = {processing_unit: {guidance: ...}}`), for keys with indices and for reserved names?

## Answer

**The flat mapping works and is the better fit. Mark it `dict[str, str]` and set entries from the command line with a dict-valued `++` override.**

- **Groups:** a group option is a one-entry dict (`{"processing_unit.guidance": "...GuidancePN"}`) stored with package `build.class_choices`. Hydra merges the options of several groups into one dict. Different entries coexist. When two groups set the same entry, the later one in the defaults list wins, silently. mtools' `HydraZenRegistry` does not allow this yet: it accepts only one group per package (F4).
- **Command line:** a dotted path in the override **key** is always split into nesting, and Hydra 1.3 has no quoting or brackets for keys. So `build.class_choices.processing_unit.guidance=X` fails with every prefix. A dotted key **inside a dict value** is kept whole: `++build.class_choices={processing_unit.guidance:X}` sets or adds one entry and merges it into the rest. Index brackets need escaping in that key: `{a.b\[2\].c:X}`, `{a.b\[1\,2\].c:X}`.
- **Sweeps:** `-m '++build.class_choices={k:A},{k:B}'` and `choice(...)` work, as does sweeping a group (`choice/guidance=pn,pure`). Trap: two dict-valued overrides on `build.class_choices` in one multirun collapse into one, so a sweep dimension is lost without any error (F8). To sweep two entries, sweep groups, or list the combinations in one dict sweep.
- **Nested `dict[str, Any]`** gives the plainest command line (`build.slots.processing_unit.guidance=X`, with `~` delete and multi-entry sweeps all working). It breaks on the case #120 requires, though: a slot and a nested slot inside its chosen class (`processing_unit` and `processing_unit.guidance`) cannot both be set, because a node is either a class name or a dict of children (F10). Indices also turn into string segments (`b.2`), and there is no form for `[1,2]`. Hydra's `_target_`/`_args_`/... keys at any depth are acted on by `instantiate`.

## Method

1. Read the Hydra 1.3, OmegaConf 2.3 and hydra-zen docs listed under [Sources](#sources), plus the Hydra 1.3.8 grammar and source shipped in the repo's `.venv`.
2. Ran each claim against the pinned versions with `uv run python` from the repo root:
   - [`omegaconf_keys.py`](2026-12-12-hydra-path-keys/omegaconf_keys.py) covers plain OmegaConf on a `dict[str, str]` field and a `dict[str, Any]` field, without and with `--struct`. Output: [`omegaconf_keys.out.txt`](2026-12-12-hydra-path-keys/omegaconf_keys.out.txt) and [`omegaconf_keys.struct.out.txt`](2026-12-12-hydra-path-keys/omegaconf_keys.struct.out.txt).
   - [`app.py`](2026-12-12-hydra-path-keys/app.py) is a `@hydra.main` app shaped like an mtools run config. `build.class_choices: dict[str, str]` is filled by groups `choice/guidance` and `choice/navigation`, and `build.slots: dict[str, Any]` by groups `slot/guidance` and `slot/navigation`. It instantiates the config the way `src/mtools/internal/run_config.py:49` does (`hydra_zen.instantiate(config, _convert_="object")`).
   - [`run_overrides.py`](2026-12-12-hydra-path-keys/run_overrides.py) runs `app.py` on the real command line with 49 override sets, single runs and multiruns. Output: [`run_overrides.out.txt`](2026-12-12-hydra-path-keys/run_overrides.out.txt).
   - [`registry_check.py`](2026-12-12-hydra-path-keys/registry_check.py) checks what mtools' registry accepts. Output: [`registry_check.out.txt`](2026-12-12-hydra-path-keys/registry_check.out.txt).

## Findings

Each finding gives its source and the run that confirms it. "Confirmed" means the scripts above showed it with the pinned versions.

### OmegaConf: a `dict[str, str]` field

**F1. A dotted key is an ordinary key.** Item assignment, `OmegaConf.merge` and `to_container` keep `"processing_unit.guidance"` as one key. Merging two partial dicts gives both entries, and when both set the same key the later value wins. Values are checked against `str`: `3` is stored as `'3'`, and a dict value raises `ValidationError: Cannot convert 'dict' to string`. *Confirmed* (`omegaconf_keys.out.txt`). Docs: Dict fields' "values ... are verified at runtime", and keys must be `str`, `int`, `Enum`, `float`, `bytes` or `bool` ([structured configs, Dictionaries](https://omegaconf.readthedocs.io/en/2.3_branch/structured_config.html#dictionaries)).

**F2. Every *path* API splits on dots.** `OmegaConf.update(cfg, "build.class_choices.processing_unit.guidance", V)` tries to create a nested node, which fails with `Cannot convert 'dict' to string`. `OmegaConf.from_dotlist` nests the same way, and `OmegaConf.select` with the dotted path returns `None`. Bracket syntax reaches the flat key in `select`: `OmegaConf.select(cfg, "build.class_choices[processing_unit.guidance]")` returns the value. The same brackets fail in an interpolation (`${build.class_choices[processing_unit.guidance]}` raises `GrammarParseError: missing BRACKET_CLOSE at '.'`). *Confirmed.* Docs: select and update take "either a dot-notation or brackets to denote sub-keys" ([usage, select](https://omegaconf.readthedocs.io/en/2.3_branch/usage.html#omegaconf-select), [update](https://omegaconf.readthedocs.io/en/2.3_branch/usage.html#omegaconf-update)). Whether a bracketed key may contain dots is *not stated* in the docs; the runs above are the evidence.

**F3. Under Hydra the dict is closed.** Hydra sets the struct flag on the composed root, and a typed `Dict[K, V]` field inherits it. Adding a key from the command line therefore needs `+` or `++`, while changing an existing key does not. Source: `hydra/_internal/config_loader_impl.py:266-269` in hydra-core 1.3.8, "Note that this will close any dictionaries (including dicts annotated as Dict[K, V]. One must use + to add new fields to them." Inheritance: "if a configuration flag is not set it inherits the value from the parent of the node" ([usage, configuration flags](https://omegaconf.readthedocs.io/en/2.3_branch/usage.html#configuration-flags)). *Confirmed:* `app.py` prints `struct(build.class_choices) = True`, and `omegaconf_keys.py --struct` rejects every new key with `Key ... is not in struct`. This is the same reason `build.omc_flags` overrides need the leading `+` ([docs/hydra-registry.md](../hydra-registry.md)).

### Config groups filling entries

**F4. Two groups can fill different entries of one mapping.** Store each option as a one-entry dict, with every group using package `build.class_choices`. With `choice/guidance=pn` and `choice/navigation=ekf` in the defaults list, both entries are present. `choice/guidance=pure` changes only its own entry, and `~choice/navigation` removes only its own. *Confirmed* (`run_overrides.out.txt`: "defaults only", "group: …"). Docs: "If multiple configs contribute to the same dictionary, the result is the combined dictionary." ([defaults list, composition order](https://hydra.cc/docs/1.3/advanced/defaults_list/#composition-order)); "The package determines where the content of each input config is placed in the output config." ([packages](https://hydra.cc/docs/1.3/advanced/overriding_packages/)); hydra-zen stores plain dicts as configs ([`ZenStore`](https://mit-ll-responsible-ai.github.io/hydra-zen/generated/hydra_zen.ZenStore.html)).

- **When two groups set the same entry, the later one wins, silently.** `+choice/guidance_alt=alt` replaces the `choice/guidance` value without an error. Docs: "If multiple configs define the same value, the last one wins." (same section). Something has to enforce one group per slot.
- **mtools' registry does not allow it yet.** `HydraZenRegistry.register_group_name` raises `ValueError: Hydra package name 'build/class_choices' is already registered` for a second group on the same package (`src/mtools/hydra_registry.py:194-229`). `_normalize_path` also splits a package on `.`, so a Modelica path given as a package nests. *Confirmed* (`registry_check.out.txt`).
- **A group name cannot be a Modelica path.** In the override grammar each group segment is an `ID`, which has no dots (`packageOrGroup: package | ID (SLASH ID)+`, in `hydra/grammar/OverrideParser.g4` of hydra-core 1.3.8). So `+slotpath/processing_unit.guidance=pure` fails with `mismatched input 'processing_unit.guidance' expecting ID`. *Confirmed.* Group names need their own naming scheme, such as `choice/guidance` or `slot/processing_unit/guidance`.

### Command line

**F5. A dotted override key is always split.** `build.class_choices.processing_unit.guidance=X` fails with `Key 'processing_unit' is not in struct`, and the `+` and `++` forms fail with `Cannot convert 'dict' to string`. Hydra applies `=`, `+` and `++` through `OmegaConf.update(cfg, key, value, merge=True[, force_add=True])` (`config_loader_impl.py:370-394`), which splits the key (F2). Quoted keys (`build.class_choices.'processing_unit.guidance'=X`) and bracket keys (`build.class_choices[processing_unit.guidance]=X`) are lexer errors in 1.3.8. *Confirmed.* Docs: "Do not quote keys." ([1.3 basic grammar, quoted values](https://hydra.cc/docs/1.3/advanced/override_grammar/basic/#quoted-values)). The 1.4 docs add "Bracket paths" and "Escaped keys" sections; neither section exists on the 1.3 page.

**F6. A dict-valued override keeps the dotted key and merges.** Dict keys may contain unquoted `.` (`UNQUOTED_CHAR` in the `dictKey` rule), and "Dictionaries are merged, not assigned." ([1.3 basic grammar, dictionaries](https://hydra.cc/docs/1.3/advanced/override_grammar/basic/#dictionaries)). *Confirmed:*

| Override | Existing entry | New entry |
|---|---|---|
| `build.class_choices={processing_unit.guidance:X}` | changed, others kept | `Key ... is not in struct` |
| `+build.class_choices={processing_unit.thrust:Y}` | changed | added |
| `++build.class_choices={processing_unit.thrust:Y}` | changed | added |

- `+` with a dict value also overrides existing entries, because Hydra's `+` branch merges whenever the value is a dict or list (`config_loader_impl.py:370-374`). `++` is the clearest prefix to document: it always means "add or override".
- **Index brackets in a key need escaping.** `{a.b[2].c:X}` fails with `no viable alternative`, and so does the quoted form `{'a.b[2].c':X}`, because `dictKey` has no `QUOTED_VALUE`. The escaped form `{a.b\[2\].c:X}` stores the key `a.b[2].c`, and `{a.b\[1\,2\].c:X}` stores `a.b[1,2].c`. Escapes come from the grammar's `ESC` token in `dictKey`. The 1.3 docs mention escapes only for "unquoted values" ([escaped characters](https://hydra.cc/docs/1.3/advanced/override_grammar/basic/#escaped-characters-in-unquoted-values)), so their use in keys is *not stated* there; the runs above confirm it. The shell needs the backslashes kept, so put the override in single quotes.
- **An entry cannot be removed from the command line.** `~build.class_choices.processing_unit.guidance` splits the key and reports "does not exist". `build.class_choices={}` merges, so nothing changes. `~build.class_choices` is rejected with `Build (DictConfig) does not support deletion`, since it is a dataclass field. Only `~<group>` removes an entry (F4). *Confirmed.*

### Multirun sweeps

**F7. A sweep over one entry works.** These sweeps each give one job per value: `-m '++build.class_choices={processing_unit.guidance:A},{processing_unit.guidance:B}'`, the same with `choice(...)`, an escaped index key, and a group sweep `choice/guidance=pn,pure`. Combined with `choice/navigation=ekf,ukf`, Hydra launches the 4-job product. *Confirmed.* Docs: the choice sweep forms ([1.3 extended grammar](https://hydra.cc/docs/1.3/advanced/override_grammar/extended/#choice-sweep)); "And dictionaries: ChoiceSweep({a:10, b:20}, {c:30,d:40})" ([1.3 basic grammar, sweeper syntax](https://hydra.cc/docs/1.3/advanced/override_grammar/basic/#sweeper-syntax)); "sweep over all combinations" ([1.3 multi-run](https://hydra.cc/docs/1.3/tutorials/basic/running_your_app/multi-run/)).

**F8. Trap: in a multirun, a second override of `build.class_choices` silently replaces the first.** `-m '++build.class_choices={g:A},{g:B}' '++build.class_choices={n:C},{n:D}'` launches 2 jobs, not 4, and the guidance sweep disappears. `BasicSweeper.split_arguments` keys sweeps by override key in a dict (`final_overrides[key] = sweep`, `hydra/_internal/core_plugins/basic_sweeper.py:106-131`), so the later override replaces the earlier. In a single run, the two overrides are applied one after the other and both entries change. *Confirmed* ("sweep: two flat entries in two dict overrides" and "flat: two dict overrides, single run"). `mtools.sim_tools.simulate(..., multirun=True)` launches through `hydra_zen.launch` with the default sweeper, so this applies there too (*inferred, not run*). Workarounds: sweep groups, or list the combinations in one dict sweep (`{g:A,n:C},{g:A,n:D},…`).

### Nested alternative: `slots: {processing_unit: {guidance: ...}}` as `dict[str, Any]`

**F9. Groups, command line and sweeps all work with plain dotted paths.** A group's package can be the slot's parent (`build.slots.processing_unit` with option `{guidance: ...}`) or the root (`build.slots` with a fully nested option), and both merge. `build.slots.processing_unit.guidance=X` changes an entry without a prefix. A new entry needs `+`. `~build.slots.processing_unit.guidance` deletes one entry. `-m build.slots.processing_unit.guidance=A,B build.slots.processing_unit.navigation=C,D` gives the 4-job product, because the keys differ, so F8 does not apply. *Confirmed.* Two slots that share a parent (`guidance` and `navigation` under `processing_unit`) share that package, so they run into the same registry limit as F4 unless each option is nested from `build.slots`.

**F10. A slot and a nested slot inside its chosen class cannot both be stored.** #120 requires nested slots. In the nested form, `processing_unit` is either a class name (string) or a dict of children. `++build.slots.processing_unit=pkg.Unit2` replaces the whole subtree, so the `guidance` and `navigation` choices are gone. The flat form keeps both keys side by side: `++build.class_choices={processing_unit:pkg.Unit2}` leaves `processing_unit.guidance` in place. *Confirmed.* The nested form would need a reserved leaf key, such as `{processing_unit: {_class_: ..., guidance: ...}}`, which is a naming convention mtools would have to own.

**F11. Indices.** Override keys cannot contain `[`: `+build.slots.a.b[2].c=X` is a lexer error. `+build.slots.a.b.2.c=X` parses, because `DOT_PATH` allows integer segments, and stores the key `'2'`. `OmegaConf.update` with `a.b[2].c` stores the same `'2'`. Since Modelica identifiers cannot start with a digit, `'2'` can only mean an index, but mtools would have to turn `b.2` back into `b[2]`. A 2-D index `[1,2]` has no nested form. *Confirmed.* In the flat form the key is the Modelica path itself (F6).

### Reserved and colliding names

**F12.**

- **Flat keys almost never collide**, because a path with a dot cannot be one of Hydra's reserved keys. `unit._target_`, `unit.keys` and `unit.hydra` stay ordinary keys and survive `instantiate`. The one exception is a top-level slot literally named `_target_` (legal in Modelica, since an identifier may start with `_`). `instantiate` then treats the whole mapping as an object to build. With `{_target_: builtins.dict}`, the `_target_` entry is consumed and dropped. With a Modelica class as the value, `{_target_: flight_physics.Vehicle}`, the run fails with `InstantiationException: Error locating target 'flight_physics.Vehicle'`. *Confirmed* ("flat: top-level slot named _target_ …").
- **Nested keys are single identifiers, so collisions happen at any depth.**
  - `_target_`, `_args_`, `_recursive_`, `_convert_` and `_partial_` mean something to `instantiate` wherever they appear, because instantiation is recursive by default: "Hydra will instantiate nested objects recursively by default." ([1.3 instantiate, recursive instantiation](https://hydra.cc/docs/1.3/advanced/instantiate_objects/overview/#recursive-instantiation)). `+build.slots.unit._target_=builtins.dict` makes `unit` instantiate to `{}`, and the choice is lost. *Confirmed.*
  - `keys`, `items`, `get`, `pop`, `values` and `copy` are stored fine, but attribute access returns the `DictConfig` method (`cfg.build.slots.unit.keys` gives a bound method). Item access works. *Confirmed.*
  - `defaults` and `hydra` mean nothing below the config root. They are stored as ordinary keys. *Confirmed.*
- **Not tested:** Modelica quoted identifiers (`'a b'`, which may contain dots, quotes and spaces). They break the flat key's `.`-splitting, and quotes cannot be written in an override dict key.

## Recommendation for #124

Carry the class choices as a flat `dict[str, str]` on `Build`, keyed by the Modelica path written as in Modelica (`a.b[2].c`):

- Each slot that has a set of named options gets its own config group whose options are one-entry dicts with package `build.class_choices`. That needs `HydraZenRegistry` to allow several groups per package, or a dedicated helper.
- Document the command-line form `++build.class_choices={<path>:<class>}`, including `\[`, `\]` and `\,` escaping for indices and single-quoting for the shell.
- Recommend group sweeps for multirun, and warn about F8.
- Deal with silent overlap where two groups set the same entry (F4) and with a top-level slot named `_target_` (F12). For example, validation can reject `_`-prefixed reserved keys, and the registry can enforce one group per slot.

## Sources

- Hydra 1.3 docs (the repo pins 1.3.8; the unversioned URLs serve 1.4):
  - [basic override grammar](https://hydra.cc/docs/1.3/advanced/override_grammar/basic/)
  - [extended override grammar](https://hydra.cc/docs/1.3/advanced/override_grammar/extended/)
  - [defaults list](https://hydra.cc/docs/1.3/advanced/defaults_list/)
  - [overriding packages](https://hydra.cc/docs/1.3/advanced/overriding_packages/)
  - [multi-run](https://hydra.cc/docs/1.3/tutorials/basic/running_your_app/multi-run/)
  - [instantiate](https://hydra.cc/docs/1.3/advanced/instantiate_objects/overview/)
- hydra-core 1.3.8 source in `.venv/lib/python3.11/site-packages/hydra/`:
  - `grammar/OverrideParser.g4`, `grammar/OverrideLexer.g4`
  - `_internal/config_loader_impl.py` (struct flag at lines 266-269; override application at 345-394)
  - `_internal/core_plugins/basic_sweeper.py` (lines 106-131)
- OmegaConf 2.3:
  - [usage](https://omegaconf.readthedocs.io/en/2.3_branch/usage.html)
  - [structured configs](https://omegaconf.readthedocs.io/en/2.3_branch/structured_config.html)
  - [grammar](https://omegaconf.readthedocs.io/en/2.3_branch/grammar.html)
- hydra-zen: [`ZenStore`](https://mit-ll-responsible-ai.github.io/hydra-zen/generated/hydra_zen.ZenStore.html)
