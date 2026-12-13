"""Policy: Laden, Validieren, Durchsetzen in der CLI und erzeugte Rechte."""

from __future__ import annotations

import pytest

from brain import policy as pol
from brain.vault import BrainError

MODE = '[schreiben]\nmodus = "{}"\n'


def test_defaults_without_file(policy_file):
    policy_file.unlink()
    p = pol.load()
    assert p.quelle is None
    assert p.modus == "inbox"
    assert p.gesperrt == ("Passwörter",)
    assert not p.web and not p.m365.aktiv


def test_passwoerter_always_blocked(set_policy):
    set_policy('[lesen]\ngesperrt = ["Privat"]\n')
    assert pol.load().gesperrt == ("Passwörter", "Privat")


@pytest.mark.parametrize(
    "toml",
    [
        MODE.format("alles"),
        '[lesen]\ngesperrt = ["../x"]\n',
        '[m365]\nmail = "schreiben"\n',
        "[m365]\nmax_tage = 0\n",
        'sandbox = "vielleicht"\n',
        "[web]\nerlaubt = 1\n",
        "kaputt = [\n",
    ],
)
def test_invalid_policy_is_rejected(set_policy, toml):
    set_policy(toml)
    with pytest.raises(BrainError) as e:
        pol.load()
    assert e.value.code == 2


@pytest.mark.parametrize(
    ("modus", "inbox", "sort", "edit"),
    [
        ("aus", False, False, False),
        ("inbox", True, False, False),
        ("einsortieren", True, True, False),
        ("voll", True, True, True),
    ],
)
def test_mode_matrix(modus, inbox, sort, edit):
    p = pol.from_dict({"schreiben": {"modus": modus}})
    assert (p.allows("inbox"), p.allows("einsortieren"), p.allows("voll")) == (inbox, sort, edit)
    assert not p.allows("m365_senden")


def test_m365_actions():
    p = pol.from_dict({"m365": {"aktiv": True, "teams": "aus"}, "schreiben": {"modus": "aus"}})
    assert p.allows("m365_mail") and not p.allows("m365_teams")
    assert not p.allows("m365_mail_pull")  # Pull braucht Inbox-Schreiben
    assert not pol.from_dict({"m365": {"aktiv": False}}).allows("m365_mail")


def test_blocked_paths():
    p = pol.from_dict({"lesen": {"gesperrt": ["02_Bereiche/Privat"]}})
    assert p.blocked("02_Bereiche/Privat/Tagebuch.md")
    assert p.blocked("02_bereiche/privat")
    assert p.blocked("Passwörter/x.md")
    assert not p.blocked("02_Bereiche/Privatsache.md")
    assert not p.blocked("02_Bereiche/Netzwerk/x.md")


# --- Durchsetzung in der CLI ---------------------------------------------------
def test_mode_aus_blocks_inbox(vault, run, set_policy):
    set_policy(MODE.format("aus"))
    code, _, err = run("inbox", "add", "Hallo")
    assert code == 2
    assert "Gesperrt durch Policy" in err
    assert not list((vault / "00_Inbox").glob("*Hallo*"))


def test_mode_inbox_blocks_apply_but_allows_dry_run(vault, run, set_policy):
    set_policy(MODE.format("inbox"))
    assert run("inbox", "add", "Testnotiz")[0] == 0
    note = next((vault / "00_Inbox").glob("*Testnotiz*")).stem
    assert run("move", note, "03_Wissen/Konzepte")[0] == 0  # Trockenlauf
    code, _, err = run("move", note, "03_Wissen/Konzepte", "--apply")
    assert code == 2 and "einsortieren" in err
    code, _, _ = run("set", note, "type=wissen", "--apply")
    assert code == 2
    assert (vault / "00_Inbox" / f"{note}.md").exists()


def test_blocked_folder_is_invisible(vault, run, set_policy):
    set_policy(
        '[lesen]\ngesperrt = ["02_Bereiche/Netzwerk"]\n[schreiben]\nmodus = "einsortieren"\n'
    )
    code, out, _ = run("search", "Visum")
    assert "Netzwerk" not in out
    code, _, err = run("read", "02_Bereiche/Netzwerk/Personen/Jörg Müller")
    assert code == 2 and "gesperrt" in err
    code, _, _ = run("read", "Jörg Müller")
    assert code == 1  # nicht auffindbar


def test_blocked_folder_not_a_move_target(vault, run, set_policy):
    set_policy('[lesen]\ngesperrt = ["03_Wissen"]\n[schreiben]\nmodus = "einsortieren"\n')
    run("inbox", "add", "Notiz X")
    note = next((vault / "00_Inbox").glob("*Notiz X*")).stem
    code, _, err = run("move", note, "03_Wissen/Konzepte")
    assert code == 2 and "gesperrt" in err


def test_vault_from_policy_when_env_missing(vault, run, set_policy, monkeypatch):
    set_policy(f'vault = "{vault.as_posix()}"\n')
    monkeypatch.delenv("BRAIN_PATH")
    assert run("search", "Visum")[0] == 0


# --- Erzeugte Rechte -----------------------------------------------------------
def _settings(modus: str, **extra) -> dict:
    data = {"vault": "C:/vault", "schreiben": {"modus": modus, "rueckfrage": True}, **extra}
    return pol.claude_settings(pol.from_dict(data), platform="win32")


def test_settings_mode_aus():
    s = _settings("aus")["permissions"]
    assert "Bash(brain search:*)" in s["allow"]
    assert {"Bash(brain inbox add:*)", "Bash(brain move:*)", "Bash(brain set:*)"} <= set(s["deny"])
    assert "Edit(//c/vault/**)" in s["deny"]
    assert {"WebFetch", "WebSearch"} <= set(s["deny"])
    assert "Read(//c/vault/Passwörter/**)" in s["deny"]


def test_settings_mode_einsortieren_asks():
    s = _settings("einsortieren")["permissions"]
    assert "Bash(brain inbox add:*)" in s["allow"]
    assert {"Bash(brain move:*)", "Bash(brain set:*)"} <= set(s["ask"])
    assert "Edit(//c/vault/**)" in s["deny"]


def test_settings_archiv_loeschen():
    base = {"archiv_loeschen": True}
    s = pol.claude_settings(
        pol.from_dict({"vault": "C:/v", "schreiben": {"modus": "einsortieren", **base}}),
        platform="win32",
    )["permissions"]
    assert "Bash(brain archiv:*)" in s["ask"]  # rueckfrage = true (Standard)
    s = pol.claude_settings(
        pol.from_dict(
            {"vault": "C:/v", "schreiben": {"modus": "einsortieren", "rueckfrage": False, **base}}
        ),
        platform="win32",
    )["permissions"]
    assert "Bash(brain archiv:*)" in s["allow"]
    for data in (
        {"modus": "einsortieren"},
        {"modus": "inbox", **base},
    ):  # kein Flag / Modus zu niedrig
        s = pol.claude_settings(
            pol.from_dict({"vault": "C:/v", "schreiben": data}), platform="win32"
        )["permissions"]
        assert "Bash(brain archiv:*)" in s["deny"]


def test_settings_mode_voll_and_web():
    s = _settings("voll", web={"erlaubt": True})["permissions"]
    assert "Edit(//c/vault/**)" in s["ask"]
    assert "WebFetch" not in s["deny"]


@pytest.mark.parametrize("modus", pol.MODES)
def test_settings_agent_cannot_change_own_rights(policy_file, modus):
    s = _settings(modus)["permissions"]
    assert f"Edit({pol.perm_path(policy_file)})" in s["deny"]
    assert {"Bash(brain policy init:*)", "Bash(brain policy apply:*)"} <= set(s["ask"])
    assert not any(r.startswith("Bash(brain policy init") for r in s["allow"])


def test_settings_m365():
    s = _settings("inbox", m365={"aktiv": True, "teams": "aus"})["permissions"]
    assert "Bash(brain m365 mail list:*)" in s["allow"]
    assert "Bash(brain m365 mail pull:*)" in s["allow"]
    assert "Bash(brain m365 teams pull:*)" in s["deny"]
    assert "Bash(brain m365 login:*)" in s["ask"]


def test_sandbox_auto():
    p = pol.from_dict({"vault": "/v"})
    assert "sandbox" not in pol.claude_settings(p, platform="win32")
    sandbox = pol.claude_settings(p, platform="linux")["sandbox"]
    assert sandbox["enabled"] and sandbox["excludedCommands"] == ["brain *"]


def test_perm_path_windows_and_posix():
    assert pol.perm_path("C:/Users/x/vault") == "//c/Users/x/vault"


def test_rights_markdown_reflects_policy():
    text = pol.rights_markdown(pol.from_dict({"schreiben": {"modus": "aus"}}))
    assert "⛔ Neue Notizen" in text
    assert "Passwörter" in text
