"""Einrichten: Vault aus der Vorlage anlegen, Policy schreiben, Rechte erzeugen.

Neben inbox.py und sort.py das einzige Modul, das schreibt. Regeln:
- Vorlagen (Vault, Projekt): nur neue Dateien, nie überschreiben.
- Erzeugte Dateien (Rollen): nur über `write_generated`, nur mit Generiert-Hinweis.
- Policy: nur mit `force` überschreiben, vorher Backup.
- Settings: verwaltete Regeln ersetzen, fremde Regeln behalten, vorher Backup.
- Generierte Abschnitte in AGENTS.md / copilot-instructions.md nur zwischen den Markern ersetzen.
"""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import shutil
from importlib import resources
from pathlib import Path

from brain import policy as pol
from brain.vault import BrainError

TEMPLATE_PKG = "brain.templates"
DOT_PREFIX = "dot_"  # Paketdaten ohne Punktdateien: dot_gitignore -> .gitignore
TEXT_SUFFIXES = {".md", ".json", ".py", ".toml", ".yml", ".yaml", ""}
MARKER_START = "<!-- synapse:rechte:start -->"
MARKER_END = "<!-- synapse:rechte:ende -->"
# alter Produktname
LEGACY_MARKERS = ("<!-- gen-stack:rechte:start -->", "<!-- gen-stack:rechte:ende -->")
RIGHTS_FILES = ("AGENTS.md", ".github/copilot-instructions.md")


# --- Vorlagen anlegen ------------------------------------------------------------
def _template_root(kind: str = "vault") -> Path:
    return Path(str(resources.files(TEMPLATE_PKG).joinpath(kind)))


def _dest_rel(parts: tuple[str, ...]) -> list[str]:
    return [p.replace(DOT_PREFIX, ".", 1) if p.startswith(DOT_PREFIX) else p for p in parts]


def render_template(
    kind: str,
    target: Path,
    values: dict[str, str],
    *,
    skip: set[str] | frozenset[str] = frozenset(),
    extra: dict[str, Path] | None = None,
    apply: bool = True,
) -> tuple[list[str], list[str]]:
    """Vorlage `kind` nach `target` kopieren, nur neue Dateien. -> (angelegt, übersprungen).

    `skip`: Zielpfade, die ausgelassen werden. `extra`: weitere Dateien {Zielpfad: Quelle}.
    `apply=False`: nur ermitteln, was angelegt würde (Trockenlauf).
    """
    src_root = _template_root(kind)
    target = target.expanduser().resolve()
    sources: dict[str, Path] = {}
    for src in sorted(src_root.rglob("*")):
        if src.is_dir() or "__pycache__" in src.parts or src.name == "__init__.py":
            continue
        sources["/".join(_dest_rel(src.relative_to(src_root).parts))] = src
    sources.update(extra or {})
    if apply:
        target.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    skipped: list[str] = []
    for rel, src in sources.items():
        if rel in skip:
            continue
        dest = target.joinpath(*rel.split("/"))
        if dest.exists():
            skipped.append(rel)
            continue
        created.append(rel)
        if not apply:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix in TEXT_SUFFIXES:
            text = src.read_text(encoding="utf-8")
            for key, value in values.items():
                text = text.replace(key, value)
            with dest.open("x", encoding="utf-8", newline="\n") as f:
                f.write(text)
        else:
            shutil.copyfile(src, dest)
        if rel.startswith(".githooks/"):
            dest.chmod(0o755)
    return created, skipped


def setup_vault(
    target: Path, name: str, today: dt.date | None = None, *, apply: bool = True
) -> tuple[list[str], list[str]]:
    """Vault-Vorlage nach `target` kopieren. -> (angelegt, übersprungen)."""
    target = target.expanduser().resolve()
    if target.exists() and not target.is_dir():
        raise BrainError("Vault-Ziel ist kein Ordner.", 2)
    today = today or dt.date.today()
    values = {"{{NAME}}": name.strip() or "ich", "{{DATUM}}": today.isoformat()}
    return render_template("vault", target, values, apply=apply)


def devops_prompt(
    root: Path, policy: pol.Policy, *, expected: str = "", apply: bool = False
) -> dict:
    """Festes Prompt-Ziel als Vorschau oder nach Bestätigung aktualisieren."""
    policy.require("devops_prompt_setup")
    root = root.resolve()
    path = root
    for part in (".github", "prompts", "devops-topics.prompt.md"):
        path = path / part
        if path.is_symlink() or path.is_junction():
            raise BrainError("Symlink im Promptpfad nicht erlaubt.", 2)
    if not path.is_file() or not path.resolve().is_relative_to(root):
        raise BrainError("Vorhandener DevOps-Prompt nicht gefunden.", 2)
    source = _template_root("vault") / "dot_github" / "prompts" / "devops-topics.prompt.md"
    try:
        original = path.read_bytes()
        old = original.decode("utf-8")
        new = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise BrainError(f"DevOps-Prompt nicht lesbar: {exc}") from exc
    digest = hashlib.sha256(original).hexdigest()
    diff = "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile="bisher",
            tofile="neu",
        )
    )
    if apply:
        if expected != digest:
            raise BrainError("Prompt wurde seit der Vorschau geändert; erneut prüfen.", 2)
        try:
            path.write_text(new, encoding="utf-8", newline="\n")
        except OSError as exc:
            raise BrainError(f"DevOps-Prompt konnte nicht gespeichert werden: {exc}") from exc
    return {"pfad": str(path), "sha256": digest, "diff": diff, "gespeichert": apply}


def setup_slidev(
    target: Path, titel: str = "Präsentation", today: dt.date | None = None
) -> tuple[list[str], list[str]]:
    """Slidev-Starter-Ordner außerhalb des Vaults anlegen. -> (angelegt, übersprungen)."""
    today = today or dt.date.today()
    values = {"{{TITEL}}": titel.strip() or "Präsentation", "{{DATUM}}": today.isoformat()}
    return render_template("slidev", target, values)


def write_generated(path: Path, text: str) -> bool:
    """Erzeugte Datei schreiben (z. B. Rollen). Nur neu oder wenn sich der Inhalt ändert."""
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return True


# --- Policy schreiben -----------------------------------------------------------
def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)  # TOML-Basic-String == JSON-String


COMMENTS = {
    "vault": "Pfad zum Vault",
    "sandbox": "auto | an | aus  (Claude-Code-Sandbox; auto = an außer unter Windows)",
    "gesperrt": "nie lesen/listen (Passwörter ist immer gesperrt)",
    "modus": "aus | inbox | einsortieren | voll",
    "rueckfrage": "move/set und Bearbeiten nur nach Rückfrage (ask)",
    "archiv_loeschen": "Dateien in 00_Inbox/archiv nach X Tagen löschen (brain archiv aufraeumen)",
    "erlaubt": "WebSearch/WebFetch für den Agent",
    "aktiv": "Outlook/Teams über Microsoft Graph",
    "tenant_id": "aus der Entra-App-Registrierung (kein Secret)",
    "client_id": "aus der Entra-App-Registrierung (kein Secret)",
    "mail": "aus | lesen",
    "teams": "aus | lesen",
    "max_tage": "wie weit zurück gelesen wird (1-365)",
    "senden": "reserviert, in v1 nicht implementiert",
    "url": "Basis-URL (https://…)",
    "gruppen": "Gruppen für die Suche über mehrere Projekte",
    "collection": "Collection (Azure DevOps Server/TFS), bei dev.azure.com leer",
    "projekt": "Projektname",
    "api_version": "REST-API-Version",
    "personen": "explizit erlaubte AssignedTo-Profile (nur Azure DevOps Server/TFS)",
    "abteilungen": "explizit erlaubte vollständige letzte Klammerwerte der AssignedTo-Anzeigenamen",
    "export_ordner": "Vault-Ordner für Azure-DevOps-Exporte, relativ (leer = Export gesperrt)",
    "export_bearbeiten": "bestehende DevOps-Exporte nach Vorschau und Bestätigung bearbeiten",
    "sprache": "Inhaltssprache, z. B. de-DE (leer = alle)",
    "gitlab.aktiv": "GitLab lesen (Token: brain secret set gitlab)",
    "azdevops.aktiv": "Azure DevOps lesen (Token: brain secret set azdevops)",
    "fluidtopics.aktiv": "Fluid Topics lesen (API-Key optional: brain secret set fluidtopics)",
}


def dump_toml(policy: pol.Policy) -> str:
    data = pol.to_dict(policy)
    lines = ["# synapse Policy: was der Agent darf. Ändern, dann `brain policy apply`.", ""]
    for key, value in data.items():
        if not isinstance(value, dict):
            lines.append(f"{key} = {_toml_value(value)}  # {COMMENTS[key]}")
    for section, values in data.items():
        if isinstance(values, dict):
            lines += ["", f"[{section}]"]
            lines += [
                f"{k} = {_toml_value(v)}  # {COMMENTS.get(f'{section}.{k}', COMMENTS[k])}"
                for k, v in values.items()
            ]
    return "\n".join(lines) + "\n"


def _backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.{stamp}.bak")
    shutil.copy2(path, backup)
    return backup


def write_policy(policy: pol.Policy, path: Path | None = None, *, force: bool = False) -> Path:
    path = path or pol.policy_path()
    pol.from_dict(pol.to_dict(policy))  # validieren
    if path.exists() and not force:
        raise BrainError(
            f"{path} existiert schon. Mit --force überschreiben (Backup wird angelegt)"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    _backup(path)
    path.write_text(dump_toml(policy), encoding="utf-8")
    return path


# --- Rechte anwenden -------------------------------------------------------------
def _merge_rules(existing: list[str], ours: list[str], policy: pol.Policy) -> list[str]:
    kept = [r for r in existing if not pol.is_managed_rule(r, policy)]
    return list(dict.fromkeys(kept + ours))


def merge_settings(existing: dict, managed: dict, policy: pol.Policy) -> dict:
    merged = dict(existing)
    merged["env"] = {**existing.get("env", {}), **managed["env"]}
    perms = dict(existing.get("permissions", {}))
    for kind in ("allow", "ask", "deny"):
        perms[kind] = _merge_rules(perms.get(kind, []), managed["permissions"][kind], policy)
    merged["permissions"] = perms
    if "sandbox" in managed:
        sandbox = {**existing.get("sandbox", {}), **managed["sandbox"]}
        sandbox["excludedCommands"] = list(
            dict.fromkeys([*existing.get("sandbox", {}).get("excludedCommands", []), "brain *"])
        )
        merged["sandbox"] = sandbox
    return merged


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _backup(path)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _replace_block(text: str, block: str) -> str:
    section = f"{MARKER_START}\n{block}\n{MARKER_END}"
    for m_start, m_end in ((MARKER_START, MARKER_END), LEGACY_MARKERS):
        start, end = text.find(m_start), text.find(m_end)
        if start != -1 and end > start:
            return text[:start] + section + text[end + len(m_end) :]
    return text.rstrip("\n") + f"\n\n## Deine Rechte\n\n{section}\n"


def apply(policy: pol.Policy, *, settings_file: Path | None = None) -> list[Path]:
    """Rechte aus der Policy in Claude Code, VS Code und die Instruktionen schreiben."""
    if not policy.vault:
        raise BrainError(
            "Policy hat keinen 'vault'-Pfad. Erst: brain policy init --vault <pfad>", 2
        )
    vault = Path(policy.vault).expanduser()
    if not vault.is_dir():
        raise BrainError(f"vault={policy.vault} ist kein Verzeichnis", 2)
    written: list[Path] = []

    settings_file = settings_file or vault / ".claude" / "settings.local.json"
    existing = (
        json.loads(settings_file.read_text(encoding="utf-8")) if settings_file.exists() else {}
    )
    _write_json(settings_file, merge_settings(existing, pol.claude_settings(policy), policy))
    written.append(settings_file)

    mcp_file = vault / ".vscode" / "mcp.json"
    mcp = json.loads(mcp_file.read_text(encoding="utf-8")) if mcp_file.exists() else {}
    mcp.setdefault("servers", {}).update(pol.vscode_mcp(policy)["servers"])
    _write_json(mcp_file, mcp)
    written.append(mcp_file)

    block = pol.rights_markdown(policy)
    for name in RIGHTS_FILES:
        path = vault / name
        if path.exists():
            path.write_text(
                _replace_block(path.read_text(encoding="utf-8"), block), encoding="utf-8"
            )
            written.append(path)
    return written
