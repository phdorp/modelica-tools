# AGENTS.md

## Setup

Installation and environment setup instructions are in the README.md section **"Development container"** (`.devcontainer/`).
The devcontainer installs OpenModelica, Python 3.11, uv, and all dependencies automatically.

Prefer working inside the devcontainer (`devcontainer up` / `devcontainer exec`).
Do not install any dependencie unless the devcontainer is unavailable.

The agent skills, role agents and hooks come from the `.agents/skills-src` submodule: run `git submodule update --init` in a fresh clone or worktree.

## Repository layout

- `src/mtools/` — main package: `session_config.py`, `sim_tools.py`, `hydra_registry.py`, `testing.py`, `errors.py`, and internal helpers in `internal/`.
- `src/mtools/internal/omc/` — the OpenModelica backend (build, cache, run); reference in `docs/omc-backend.md`.
- `src/mtools/internal/fmu/` — FMU runs through FMPy (resolve, child process, diagnostics); reference in `docs/fmu-runs.md`.
- `tests/omc_backend/`, `tests/session_tools/`, `tests/plot_tools/`, `tests/fmu/` — pytest suites; `tests/conftest.py` resets process-wide state between tests.
- `tests/claude_config/` — checks that `.claude/settings.json` registers the skills submodule's hooks.
- `examples/` — separate uv workspace member with its own `pyproject.toml`, package, and tests.

## Development

- Run the main test suite with: `uv run pytest tests`. It runs in parallel, one test file per worker; add `-n0` to run serially.
- While iterating, add `-m "not cpp"` to skip the slow Cpp-target builds; run the full suite before reporting.
- Tests compile and simulate real Modelica models with `omc`, so OpenModelica must be installed and on `PATH`.

### Full test suite

The main suite does not cover the `examples` workspace.
Run everything that CI runs:

```bash
uv run pytest tests
uv pip install -e 'examples[test]'
# then, from the examples/ directory:
uv run pytest tests
```

## Code style / quality

```bash
uv run mypy src tests
uv run isort --check-only src tests examples
```

## Conventions

- Uses a `src/` layout; all package config lives in `pyproject.toml` (no `setup.cfg`).
- Follow existing patterns in `src/mtools/` when adding or modifying code.

## Commits and pull requests

- Follow conventional-commit style: `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, ...
- Use the `gh` CLI for GitHub tasks (`gh pr create`, `gh pr edit`, `gh pr list`, etc.).
- Pull requests must follow the template in `.github/pull_request_template.md` (Changes, Relevant links, Reasoning, Explanation, Additional notes, and the Checklist).
- Keep the PR description as brief as possible, including only the information the reviewer needs to quickly grasp the changes.
- Squash-merge pull requests into `main`.
- The squash-merge commit message must be a conventional-commit message that describes the change for both developers and users - `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, followed by a concise summary. Write it with the `squash-merge-message` skill.

## Agent skills

Project settings load the pinned skills submodule hooks in Claude Code (`.claude/settings.json`), Codex (`.codex/hooks.json`), OpenCode 1 (`.opencode/plugins/skills.js`), and OpenCode 2 (`.opencode/plugins/skills-v2`). Codex requires a trusted project and hook approval through `/hooks`.

The review gate holds `gh pr create` and `gh pr ready` until a review is recorded. In Claude Code, the launch gate also denies an `Agent` call that names neither a role agent (`.claude/agents/`) nor a model.

The user of this repository requests the review subagents that a skill directs.

### Issue tracker

Issues live in GitHub Issues on `phdorp/modelica-tools`, managed with the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
