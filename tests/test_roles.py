"""Rollen: parsen, rendern, nur Generiertes ersetzen, Plugin-Agents synchron."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from brain import roles
from brain.vault import BrainError

REPO = Path(__file__).resolve().parent.parent
ROLE = """---
name: tester
description: Testet Dinge.
model: haiku
tools: Read, Grep
scope: nur tests/
skills: brain
---
Du bist der Tester.
"""


def test_parse_and_render_claude():
    role = roles.parse(ROLE, ".agents/roles/tester.md")
    assert role.tools == ("Read", "Grep") and role.kontext == "projekt"
    text = roles.render_claude(role)
    assert text.startswith("---\nname: tester\n")
    assert "tools: Read, Grep\nmodel: haiku\nskills:\n  - brain\n---\n" in text
    assert roles.MARK in text and "## Scope\nnur tests/" in text


def test_render_copilot_has_description_only():
    text = roles.render_copilot(roles.parse(ROLE, ".agents/roles/tester.md"))
    assert text.startswith("---\ndescription: Testet Dinge.\n---\n")
    assert "Erlaubte Werkzeuge (Claude-Namen): Read, Grep" in text


@pytest.mark.parametrize(
    ("text", "msg"),
    [
        (ROLE.replace("model: haiku\n", ""), "Pflichtfelder"),
        (ROLE.replace("scope:", "kontext: sonstwo\nscope:"), "kontext"),
    ],
)
def test_parse_rejects_invalid(text, msg):
    with pytest.raises(BrainError, match=msg):
        roles.parse(text, "tester.md")


def test_filename_must_match_name():
    with pytest.raises(BrainError, match=r"tester\.md"):
        roles.parse(ROLE, "anders.md")


def test_builtin_roles_are_valid():
    required = {
        "wissens-scout",
        "inbox-kurator",
        "archiv-pfleger",
        "quellen-importeur",
        "m365-assistent",
        "devops-analyst",
        "devops-auswerter",
        "praesentations-autor",
    }
    assert required <= {r.name for r in roles.builtin("plugin")}
    assert roles.builtin("projekt") == []  # Projekt-Rollen liegen im software-plugin


def test_apply_writes_and_respects_hand_made_files(tmp_path):
    src = tmp_path / roles.ROLES_DIR
    src.mkdir(parents=True)
    (src / "tester.md").write_text(ROLE, encoding="utf-8")
    hand = tmp_path / roles.COPILOT_DIR / "tester.agent.md"
    hand.parent.mkdir(parents=True)
    hand.write_text("meins", encoding="utf-8")

    written, foreign = roles.apply(tmp_path)
    assert written == [tmp_path / roles.CLAUDE_DIR / "tester.md"]
    assert foreign == [hand] and hand.read_text(encoding="utf-8") == "meins"

    assert roles.apply(tmp_path) == ([], [hand])  # unverändert -> nichts geschrieben
    (src / "tester.md").write_text(ROLE.replace("Testet", "Prüft"), encoding="utf-8")
    written, _ = roles.apply(tmp_path)
    assert written and "Prüft" in written[0].read_text(encoding="utf-8")


def test_plugin_agents_match_sources():
    spec = importlib.util.spec_from_file_location("sync_agents", REPO / "scripts/sync_agents.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for path, text in module.expected().items():
        assert path.exists(), f"{path.name} fehlt: uv run python scripts/sync_agents.py"
        assert path.read_text(encoding="utf-8") == text, f"{path.name} veraltet: sync_agents.py"


def test_role_command_and_skill_mapping():
    builtin = {role.name: role for role in roles.builtin("plugin")}
    expected_skills = {
        "wissens-scout": ("brain",),
        "inbox-kurator": ("inbox-einsortieren",),
        "archiv-pfleger": ("inbox-einsortieren",),
        "quellen-importeur": ("quellen-import",),
        "m365-assistent": ("m365",),
        "devops-analyst": ("devops-dashboard",),
        "devops-auswerter": ("devops-topics",),
        "praesentations-autor": ("slidev",),
    }
    assert set(expected_skills) <= set(builtin)
    for name, skills in expected_skills.items():
        assert builtin[name].skills == skills


def test_read_roles_have_no_write_tools():
    read_roles = {"wissens-scout", "m365-assistent", "devops-analyst", "devops-auswerter"}
    builtin = {role.name: role for role in roles.builtin("plugin")}
    for name in read_roles:
        assert not (set(builtin[name].tools) & {"Edit", "Write"})
        assert "Daten" in builtin[name].body or "daten" in builtin[name].body


def test_policy_modes_are_valid_names():
    allowed = {"aus", "inbox", "einsortieren", "voll"}
    for role in roles.builtin("plugin"):
        modes = set(re.findall(r"`(aus|inbox|einsortieren|voll)`", role.body))
        assert modes <= allowed


def test_copilot_prompts_bind_existing_roles():
    prompts = REPO / "src/brain/templates/vault/dot_github/prompts"
    expected = {
        "fragen.prompt.md": "wissens-scout",
        "inbox-einsortieren.prompt.md": "inbox-kurator",
        "m365-abholen.prompt.md": "m365-assistent",
        "quellen-import.prompt.md": "quellen-importeur",
    }
    for filename, role_name in expected.items():
        text = (prompts / filename).read_text(encoding="utf-8")
        assert re.search(r"^agent: " + re.escape(role_name) + r"$", text, re.MULTILINE)


def test_inbox_kurator_auto_run_is_dry_run_only():
    role = {r.name: r for r in roles.builtin("plugin")}["inbox-kurator"]
    assert "Auto-Lauf" in role.body
    auto = role.body.split("## Auto-Lauf", 1)[1]
    assert "nie mit" in auto and "brain inbox add" in auto
    assert set(role.tools) == {"Bash"}
