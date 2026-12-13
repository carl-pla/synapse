"""Einsortieren: verschiebt Notizen aus der Inbox in einen bestehenden Ordner.

Schreibt nur mit `apply=True`. Sonst Trockenlauf. Nie überschreiben. Gelöscht wird nur
in `archive_cleanup` (alte Dateien in 00_Inbox/archiv, Policy `archiv_loeschen`).
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from brain import policy, vault
from brain.inbox import INBOX_DIR
from brain.vault import BrainError, nfc

ARCHIVE_DIR = "archiv"  # verarbeitete Rohnotizen: 00_Inbox/archiv
ARCHIVE_DAYS = 14  # so lange bleibt eine Datei im Archiv, bevor sie gelöscht werden darf


def plan(root: Path, name: str, folder: str) -> tuple[Path, Path]:
    """Quelle und Ziel prüfen -> (quelle, ziel). Wirft BrainError bei Regelverstoß."""
    src = vault.resolve(vault.build_index(root), name)
    if src.parent != root / INBOX_DIR or src.name == "README.md":
        raise BrainError(f"{vault.rel(root, src)}: nur Notizen aus {INBOX_DIR}/ einsortieren", 2)

    parts = Path(nfc(folder).strip("/")).parts
    if not parts or Path(folder).is_absolute() or ".." in parts:
        raise BrainError(f"'{folder}': nur Ordner innerhalb des Vaults erlaubt", code=2)
    to_archive = tuple(nfc(x) for x in parts) == (INBOX_DIR, ARCHIVE_DIR)
    if (
        vault._skipped(parts)
        or policy.load().blocked(folder)
        or (nfc(parts[0]) == INBOX_DIR and not to_archive)
    ):
        raise BrainError(f"'{folder}': Zielordner ist gesperrt", code=2)
    target_dir = root.joinpath(*parts)
    if not target_dir.is_dir():
        raise BrainError(f"'{folder}': Ordner existiert nicht (wird nicht angelegt)", code=2)

    dest = target_dir / src.name
    if dest.exists():
        raise BrainError(f"{vault.rel(root, dest)} existiert schon, wird nicht überschrieben")
    return src, dest


def move(root: Path, name: str, folder: str, *, apply: bool = False) -> tuple[Path, Path]:
    src, dest = plan(root, name, folder)
    if apply:
        policy.load().require("einsortieren")
        src.rename(dest)
        if dest.parent.name == ARCHIVE_DIR:
            os.utime(dest)  # Archivfrist ab jetzt, nicht ab dem alten Änderungsdatum
    return src, dest


def archive_cleanup(
    root: Path, days: int = ARCHIVE_DAYS, *, apply: bool = False, now: float | None = None
) -> list[Path]:
    """Dateien direkt in 00_Inbox/archiv, die länger als `days` Tage unberührt sind.

    Mit `apply=True` löschen (nur mit Policy `archiv_loeschen`). Sonst Trockenlauf.
    Unterordner, Symlinks und nicht lesbare Dateien (Cloud-Platzhalter) bleiben unberührt.
    """
    if days < 1:
        raise BrainError("--tage muss mindestens 1 sein", code=2)
    folder = root / INBOX_DIR / ARCHIVE_DIR
    if not folder.is_dir():
        return []
    limit = (time.time() if now is None else now) - days * 86400
    old = []
    for path in sorted(folder.iterdir()):
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_mtime >= limit:
                continue
        except OSError:
            continue
        old.append(path)
    if apply and old:
        policy.load().require("archiv_loeschen")
        for path in old:
            path.unlink()
    return old


ALLOWED_KEYS = ("type", "status", "up", "related", "tags")
LINK_KEYS = {"up", "related"}
LIST_KEYS = {"related", "tags"}


def _format(key: str, value: str, index: vault.Index) -> str:
    """Wert als YAML-Zeile im Vault-Stil. Wikilinks müssen auflösbar sein."""
    items = [v.strip() for v in value.split(",") if v.strip()] if key in LIST_KEYS else [value]
    if not items or not all(items):
        raise BrainError(f"{key}: leerer Wert", code=2)
    if key in LINK_KEYS:
        out = []
        for item in items:
            target = vault.parse_target(item.removeprefix("[[").removesuffix("]]"))
            if len(index.lookup(target)) != 1:
                raise BrainError(f"{key}: Link '[[{target}]]' ist nicht eindeutig auflösbar")
            out.append(f'"[[{target}]]"')
        items = out
    return f"[{', '.join(items)}]" if key in LIST_KEYS else items[0]


def set_fields(
    root: Path, name: str, fields: dict[str, str], *, apply: bool = False
) -> tuple[Path, list[str]]:
    """Fehlende Frontmatter-Felder ergänzen. Nur bei Notizen mit `source: brain-cli`.

    Bestehende Felder werden nie geändert. Der Body bleibt unberührt.
    """
    for key in fields:
        if key not in ALLOWED_KEYS:
            raise BrainError(f"{key}: Feld nicht erlaubt (erlaubt: {', '.join(ALLOWED_KEYS)})", 2)
    index = vault.build_index(root)
    path = vault.resolve(index, name)
    text = vault.read_text(root, path)
    present = vault.parse_frontmatter(text)
    if present.get("source") != "brain-cli":
        raise BrainError(
            f"{vault.rel(root, path)}: nur Notizen mit 'source: brain-cli' ergänzbar", 2
        )
    if clash := sorted(set(fields) & set(present)):
        raise BrainError(f"{', '.join(clash)}: Feld existiert schon, wird nicht geändert")

    lines = [f"{key}: {_format(key, value, index)}" for key, value in fields.items()]
    raw, body = vault.split_frontmatter(text)
    new_raw = "\n".join([*raw.splitlines(), *lines])
    if apply:
        policy.load().require("einsortieren")
        path.write_text(f"---\n{new_raw}\n---\n{body}", encoding="utf-8")
    return path, lines
