import os
import time

import pytest


@pytest.fixture
def inbox_note(vault):
    path = vault / "00_Inbox" / "2026-11-26 0905 Idee.md"
    path.write_text("---\ncreated: 2026-11-26\nsource: brain-cli\n---\n\nIdee\n", encoding="utf-8")
    return path


def test_dry_run_changes_nothing(vault, run, inbox_note):
    code, out, _ = run("move", "2026-11-26 0905 Idee", "03_Wissen/Konzepte")
    assert code == 0
    assert "Trockenlauf" in out
    assert inbox_note.exists()
    assert not (vault / "03_Wissen/Konzepte" / inbox_note.name).exists()


def test_apply_moves(vault, run, inbox_note):
    code, out, _ = run("move", "2026-11-26 0905 Idee", "03_Wissen/Konzepte", "--apply")
    assert code == 0
    assert "verschoben" in out
    assert not inbox_note.exists()
    assert "Idee" in (vault / "03_Wissen/Konzepte" / inbox_note.name).read_text(encoding="utf-8")


def test_never_overwrites(vault, run, inbox_note):
    existing = vault / "03_Wissen/Konzepte" / inbox_note.name
    existing.write_text("alt", encoding="utf-8")
    code, _, err = run("move", "00_Inbox/2026-11-26 0905 Idee", "03_Wissen/Konzepte", "--apply")
    assert code == 1
    assert "überschrieben" in err
    assert existing.read_text(encoding="utf-8") == "alt"
    assert inbox_note.exists()


@pytest.mark.parametrize(
    "folder", ["Passwörter", "00_Inbox", "../draussen", "/tmp", "Gibt/es/nicht", ""]
)
def test_bad_target_rejected(vault, run, inbox_note, folder):
    code, _, _ = run("move", "2026-11-26 0905 Idee", folder, "--apply")
    assert code == 2
    assert inbox_note.exists()


@pytest.mark.parametrize("name", ["Projekt Alpha", "README"])
def test_only_inbox_notes_movable(vault, run, name):
    code, _, _ = run("move", name, "03_Wissen/Konzepte", "--apply")
    assert code == 2
    assert (vault / "01_Projekte/Projekt Alpha.md").exists()
    assert (vault / "00_Inbox/README.md").exists()


def test_set_dry_run_then_apply(vault, run, inbox_note):
    args = ("set", "2026-11-26 0905 Idee", "type=wissen", "up=[[MOC Projekte]]", "tags=ki, agent")
    code, out, _ = run(*args)
    assert code == 0
    assert 'up: "[[MOC Projekte]]"' in out
    assert "tags: [ki, agent]" in out
    assert "type" not in inbox_note.read_text(encoding="utf-8")

    code, _, _ = run(*args, "--apply")
    assert code == 0
    text = inbox_note.read_text(encoding="utf-8")
    assert text == (
        "---\ncreated: 2026-11-26\nsource: brain-cli\n---\n\nIdee\n".replace(
            "source: brain-cli\n",
            'source: brain-cli\ntype: wissen\nup: "[[MOC Projekte]]"\ntags: [ki, agent]\n',
        )
    )


def test_set_never_changes_existing_field(vault, run, inbox_note):
    run("set", "2026-11-26 0905 Idee", "type=wissen", "--apply")
    before = inbox_note.read_text(encoding="utf-8")
    code, _, err = run("set", "2026-11-26 0905 Idee", "type=projekt", "--apply")
    assert code == 1
    assert "existiert schon" in err
    assert inbox_note.read_text(encoding="utf-8") == before


def test_set_rejects_foreign_notes_and_bad_input(vault, run, inbox_note):
    assert run("set", "Projekt Alpha", "type=wissen", "--apply")[0] == 2
    assert run("set", "2026-11-26 0905 Idee", "created=heute", "--apply")[0] == 2
    assert run("set", "2026-11-26 0905 Idee", "type", "--apply")[0] == 2
    assert run("set", "2026-11-26 0905 Idee", "up=[[Gibt es nicht]]", "--apply")[0] == 1
    assert "type" not in inbox_note.read_text(encoding="utf-8")


def test_move_to_inbox_archive_allowed(vault, run):
    (vault / "00_Inbox" / "archiv").mkdir()
    run("inbox", "add", "Roh aus Outlook")
    note = next((vault / "00_Inbox").glob("*Roh aus Outlook*")).stem
    code, _, err = run("move", note, "00_Inbox/archiv", "--apply")
    assert code == 0, err
    assert (vault / "00_Inbox" / "archiv" / f"{note}.md").exists()
    assert run("move", "README", "00_Inbox/archiv")[0] == 2


# --- Archiv: verschieben und nach 14 Tagen löschen --------------------------------
@pytest.fixture
def archive(vault):
    folder = vault / "00_Inbox" / "archiv"
    folder.mkdir()
    return folder


def _aged(path, days):
    path.write_text("alt", encoding="utf-8")
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))
    return path


def _allow_delete(set_policy):
    set_policy('[schreiben]\nmodus = "einsortieren"\narchiv_loeschen = true\n')


def test_move_to_archive_resets_age(vault, run, inbox_note, archive):
    stamp = time.time() - 40 * 86400
    os.utime(inbox_note, (stamp, stamp))
    code, _, _ = run("move", inbox_note.stem, "00_Inbox/archiv", "--apply")
    assert code == 0
    assert time.time() - (archive / inbox_note.name).stat().st_mtime < 60


def test_cleanup_dry_run_lists_only_old(vault, run, archive):
    old = _aged(archive / "alt.md", 15)
    new = _aged(archive / "neu.md", 13)
    code, out, _ = run("archiv", "aufraeumen")
    assert code == 0 and "alt.md" in out and "neu.md" not in out and "Trockenlauf" in out
    assert old.exists() and new.exists()


def test_cleanup_apply_deletes_only_old_files(vault, run, set_policy, archive):
    _allow_delete(set_policy)
    old = _aged(archive / "alt.md", 15)
    new = _aged(archive / "neu.md", 13)
    sub = archive / "unter"
    sub.mkdir()
    nested = _aged(sub / "tief.md", 30)
    inbox_old = _aged(vault / "00_Inbox" / "roh.md", 30)
    other = _aged(vault / "04_Archiv" / "Notiz.md", 30)
    code, out, _ = run("archiv", "aufraeumen", "--apply")
    assert code == 0 and "gelöscht" in out
    assert not old.exists()
    assert all(p.exists() for p in (new, nested, inbox_old, other))


def test_cleanup_apply_needs_policy_flag(vault, run, archive):
    old = _aged(archive / "alt.md", 15)
    code, _, err = run("archiv", "aufraeumen", "--apply")  # Standard: archiv_loeschen = false
    assert code == 2 and "archiv_loeschen" in err
    assert old.exists()


def test_cleanup_needs_mode_einsortieren(vault, run, set_policy, archive):
    set_policy('[schreiben]\nmodus = "inbox"\narchiv_loeschen = true\n')
    old = _aged(archive / "alt.md", 15)
    code, _, _ = run("archiv", "aufraeumen", "--apply")
    assert code == 2 and old.exists()


def test_cleanup_without_archive_folder_and_bad_days(vault, run, set_policy):
    _allow_delete(set_policy)
    assert run("archiv", "aufraeumen", "--apply")[0] == 0
    assert run("archiv", "aufraeumen", "--tage", "0")[0] == 2
