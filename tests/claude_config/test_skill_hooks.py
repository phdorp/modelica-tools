"""The project's Claude Code hooks match the skills collection they load.

`.claude/settings.json` registers the hooks of the skills submodule
(`.agents/skills-src`) by hand, because the collection's own `hooks/hooks.json`
loads only under a plugin install. These tests catch a submodule bump that
changes the collection's hooks without the same edit here. They compare each
hook's event, matcher and script name; command arguments and per-hook fields
such as `timeout` are not compared.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_SETTINGS = json.loads((_REPO / ".claude" / "settings.json").read_text())
_SKILLS_HOOK_DIR = Path(".agents/skills-src/hooks")
_SKILLS_HOOKS = _REPO / _SKILLS_HOOK_DIR / "hooks.json"
_SCRIPT = re.compile(r"hooks/([\w-]+\.py)")


def _registrations(config: dict) -> list[tuple[str, str, str]]:
    """Every (event, matcher, hook script) a Claude Code hooks block registers, sorted."""
    found = []
    for event, groups in config["hooks"].items():
        for group in groups:
            for hook in group["hooks"]:
                script = _SCRIPT.search(hook["command"])
                assert script, f"no hook script in {hook['command']!r}"
                found.append((event, group.get("matcher") or "", script.group(1)))
    return sorted(found)


@pytest.mark.skipif(
    not _SKILLS_HOOKS.exists(), reason="skills submodule not checked out: git submodule update --init"
)
def test_settings_register_the_skills_hooks() -> None:
    skills = json.loads(_SKILLS_HOOKS.read_text())
    assert _registrations(_SETTINGS) == _registrations(skills)
    for groups in _SETTINGS["hooks"].values():
        for group in groups:
            for hook in group["hooks"]:
                assert f'$CLAUDE_PROJECT_DIR/{_SKILLS_HOOK_DIR.as_posix()}/' in hook["command"]


def test_prompt_hook_warns_without_submodule(tmp_path: Path) -> None:
    command = _SETTINGS["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    result = subprocess.run(
        ["sh", "-c", command],
        input="{}",
        text=True,
        capture_output=True,
        env=dict(os.environ, CLAUDE_PROJECT_DIR=str(tmp_path)),
    )
    assert result.returncode == 0
    message = json.loads(result.stdout)["systemMessage"]
    assert "git submodule update --init" in message
