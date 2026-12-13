"""The project's Claude Code hooks match the skills collection they load.

`.claude/settings.json` registers the hooks of the skills submodule
(`.claude/skills-src`) by hand, because the collection's own `hooks/hooks.json`
loads only under a plugin install. These tests catch a submodule bump that
changes the collection's hooks without the same edit here.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SETTINGS = REPO / ".claude" / "settings.json"
SKILLS_HOOKS = REPO / ".claude" / "skills-src" / "hooks" / "hooks.json"
SCRIPT = re.compile(r"hooks/([\w-]+\.py)")

Registration = tuple[str, str | None, str]


def registrations(config: dict) -> list[Registration]:
    """Every (event, matcher, hook script) a Claude Code hooks block registers."""
    found = []
    for event, groups in config["hooks"].items():
        for group in groups:
            for hook in group["hooks"]:
                script = SCRIPT.search(hook["command"])
                assert script, f"no hook script in {hook['command']!r}"
                found.append((event, group.get("matcher"), script.group(1)))
    return sorted(found, key=lambda r: (r[0], r[1] or "", r[2]))


def prompt_hook_command() -> str:
    settings = json.loads(SETTINGS.read_text())
    command: str = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    return command


@pytest.mark.skipif(not SKILLS_HOOKS.exists(),
                    reason="skills submodule not checked out: git submodule update --init")
def test_settings_register_the_skills_hooks() -> None:
    settings = json.loads(SETTINGS.read_text())
    skills = json.loads(SKILLS_HOOKS.read_text())
    assert registrations(settings) == registrations(skills)


def test_prompt_hook_warns_without_submodule(tmp_path: Path) -> None:
    result = subprocess.run(["sh", "-c", prompt_hook_command()], input="{}", text=True,
                            capture_output=True, env=dict(os.environ, CLAUDE_PROJECT_DIR=str(tmp_path)))
    assert result.returncode == 0
    message = json.loads(result.stdout)["systemMessage"]
    assert "git submodule update --init" in message
