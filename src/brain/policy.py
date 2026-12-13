"""Guardrails: was der Agent darf. Eine Policy-Datei pro Nutzer:in, außerhalb des Vaults.

Dieses Modul liest und rechnet nur. Geschrieben wird die Policy von `brain.setup`.
Jede Schreib- oder M365-Aktion der CLI und des MCP-Servers fragt hier vorher `require()`.
"""

from __future__ import annotations

import os
import sys
import tomllib
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from brain.vault import BrainError, nfc

ENV_POLICY = "BRAIN_POLICY"
POLICY_FILE = "policy.toml"

MODES = ("aus", "inbox", "einsortieren", "voll")
M365_LEVELS = ("aus", "lesen")
ALWAYS_BLOCKED = ("Passwörter",)

M365_READ_COMMANDS = {
    "mail": ("list", "read"),
    "teams": ("chats", "messages", "teams", "channels", "channel-messages"),
}

# Wissensquellen (nur lesen): Name -> Felder im Policy-Abschnitt (außer aktiv/url)
QUELLEN = {
    "gitlab": ("gruppen",),
    "azdevops": (
        "collection",
        "projekt",
        "api_version",
        "personen",
        "abteilungen",
        "export_ordner",
        "export_bearbeiten",
    ),
    "fluidtopics": ("sprache",),
}
QUELLE_NAMEN = {"gitlab": "GitLab", "azdevops": "Azure DevOps", "fluidtopics": "Fluid Topics"}
QUELLE_CLI = {"gitlab": "gitlab", "azdevops": "devops", "fluidtopics": "ft"}

# Aktion -> Mindest-Schreibmodus
WRITE_ACTIONS = {"inbox": "inbox", "einsortieren": "einsortieren", "voll": "voll"}


def config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    new = base / "synapse"
    legacy = base / "gen-stack"  # alter Produktname: weiter lesen, solange nichts Neues existiert
    return legacy if legacy.is_dir() and not new.exists() else new


def policy_path() -> Path:
    raw = os.environ.get(ENV_POLICY)
    return Path(raw).expanduser() if raw else config_dir() / POLICY_FILE


def normalize_department(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()).casefold()


@dataclass(frozen=True)
class M365:
    aktiv: bool = False
    tenant_id: str = ""
    client_id: str = ""
    mail: str = "lesen"
    teams: str = "lesen"
    max_tage: int = 30
    senden: bool = False


@dataclass(frozen=True)
class Quelle:
    """Eine Wissensquelle. Tokens stehen nie hier, sondern im Schlüsselbund (brain secret)."""

    aktiv: bool = False
    url: str = ""
    gruppen: tuple[str, ...] = ()  # gitlab: Gruppen für Suche über mehrere Projekte
    collection: str = ""  # azdevops (Server/TFS), bei dev.azure.com leer
    projekt: str = ""  # azdevops
    api_version: str = "5.0"  # azdevops
    personen: tuple[str, ...] = ()  # azdevops: explizit erlaubte AssignedTo-Profile
    abteilungen: tuple[str, ...] = ()  # azdevops: exakte letzte Klammer im Anzeigenamen
    export_ordner: str = ""  # azdevops: Zielordner im Vault für Exporte (leer = gesperrt)
    export_bearbeiten: bool = False  # gezielte Bearbeitung vorhandener Exporte
    sprache: str = ""  # fluidtopics, z. B. de-DE


@dataclass(frozen=True)
class Policy:
    vault: str = ""
    gesperrt: tuple[str, ...] = ALWAYS_BLOCKED
    modus: str = "inbox"
    rueckfrage: bool = True
    archiv_loeschen: bool = False  # alte Dateien in 00_Inbox/archiv löschen (brain archiv)
    web: bool = False
    sandbox: str = "auto"  # auto | an | aus
    m365: M365 = field(default_factory=M365)
    gitlab: Quelle = field(default_factory=Quelle)
    azdevops: Quelle = field(default_factory=Quelle)
    fluidtopics: Quelle = field(default_factory=Quelle)
    quelle: Path | None = None  # Datei, aus der geladen wurde (None = Defaults)

    # --- Abfragen -------------------------------------------------------------
    def level(self) -> int:
        return MODES.index(self.modus)

    def allows(self, action: str) -> bool:
        if action == "quelle_azdevops_abteilungen":
            return self.allows("quelle_azdevops") and bool(self.azdevops.abteilungen)
        if action == "devops_export":
            return self.allows("quelle_azdevops_abteilungen") and bool(self.azdevops.export_ordner)
        if action == "devops_prompt_setup":
            return self.allows("devops_export") and self.allows("einsortieren")
        if action == "devops_export_bearbeiten":
            return (
                self.allows("devops_export")
                and self.allows("einsortieren")
                and self.azdevops.export_bearbeiten
            )
        if action == "archiv_loeschen":
            return self.archiv_loeschen and self.allows("einsortieren")
        if action in WRITE_ACTIONS:
            return self.level() >= MODES.index(WRITE_ACTIONS[action])
        if action in ("m365_mail", "m365_teams"):
            kind = action.removeprefix("m365_")
            return self.m365.aktiv and getattr(self.m365, kind) == "lesen"
        if action in ("m365_mail_pull", "m365_teams_pull"):
            return self.allows(action.removesuffix("_pull")) and self.allows("inbox")
        if action == "m365_senden":
            return False  # v1: nicht implementiert
        if action.startswith("quelle_") and action.removeprefix("quelle_") in QUELLEN:
            q: Quelle = getattr(self, action.removeprefix("quelle_"))
            return q.aktiv and bool(q.url)
        raise ValueError(f"unbekannte Aktion: {action}")

    def require(self, action: str) -> None:
        if not self.allows(action):
            raise BrainError(f"Gesperrt durch Policy ({self.where()}): {explain(self, action)}", 2)

    def blocked(self, rel_path: str) -> bool:
        """True, wenn der relative Pfad in einem gesperrten Ordner liegt."""
        parts = PurePosixPath(nfc(rel_path).strip("/")).parts
        for entry in self.gesperrt:
            block = PurePosixPath(nfc(entry).strip("/")).parts
            if block and tuple(p.lower() for p in parts[: len(block)]) == tuple(
                b.lower() for b in block
            ):
                return True
        return False

    def where(self) -> str:
        return str(self.quelle) if self.quelle else "Standard, keine policy.toml"


def explain(policy: Policy, action: str) -> str:
    texts = {
        "inbox": f"Schreibmodus '{policy.modus}' erlaubt keine neuen Inbox-Notizen (mind. 'inbox')",
        "einsortieren": f"Schreibmodus '{policy.modus}' erlaubt kein Einsortieren "
        "(mind. 'einsortieren')",
        "voll": f"Schreibmodus '{policy.modus}' erlaubt keine Änderungen an Notizen",
        "archiv_loeschen": "Löschen im Inbox-Archiv ist nicht freigegeben "
        "([schreiben] archiv_loeschen = true und mind. Schreibmodus 'einsortieren')",
        "m365_mail": "Outlook-Mail ist nicht freigegeben ([m365] aktiv / mail = 'lesen')",
        "m365_teams": "Teams ist nicht freigegeben ([m365] aktiv / teams = 'lesen')",
        "m365_senden": "Senden in M365 ist nicht implementiert",
        "quelle_azdevops_abteilungen": "Azure-DevOps-Abteilungen sind nicht freigegeben "
        "([azdevops] abteilungen und aktive Quelle erforderlich)",
        "devops_export": "Export von Azure-DevOps-Items ist nicht freigegeben "
        "([azdevops] export_ordner, abteilungen und aktive Quelle erforderlich)",
        "devops_export_bearbeiten": "Bearbeitung vorhandener Exporte ist nicht freigegeben "
        "([azdevops] export_bearbeiten = true, Exportfreigabe und Modus einsortieren erforderlich)",
        "devops_prompt_setup": "Aktualisierung des DevOps-Prompts benötigt Exportfreigabe "
        "und mindestens Schreibmodus einsortieren",
        **{
            f"quelle_{k}": f"{v} ist nicht freigegeben ([{k}] aktiv = true und url)"
            for k, v in QUELLE_NAMEN.items()
        },
    }
    if action.endswith("_pull"):
        return f"{texts[action.removesuffix('_pull')]} oder Inbox-Schreiben gesperrt"
    return texts.get(action, action)


# --- Laden und Prüfen ---------------------------------------------------------
def _expect(value: object, typ: type, key: str) -> object:
    if not isinstance(value, typ) or (typ is int and isinstance(value, bool)):
        raise BrainError(f"policy.toml: '{key}' muss vom Typ {typ.__name__} sein", 2)
    return value


def from_dict(data: dict, quelle: Path | None = None) -> Policy:
    lesen = data.get("lesen", {})
    schreiben = data.get("schreiben", {})
    web = data.get("web", {})
    m = data.get("m365", {})

    gesperrt = [str(x) for x in _expect(lesen.get("gesperrt", []), list, "lesen.gesperrt")]
    for entry in gesperrt:
        if ".." in PurePosixPath(entry).parts or Path(entry).is_absolute():
            raise BrainError(f"policy.toml: gesperrter Ordner '{entry}' muss relativ sein", 2)
    for always in reversed(ALWAYS_BLOCKED):
        if always not in gesperrt:
            gesperrt.insert(0, always)

    modus = _expect(schreiben.get("modus", "inbox"), str, "schreiben.modus")
    if modus not in MODES:
        raise BrainError(f"policy.toml: schreiben.modus='{modus}', erlaubt: {', '.join(MODES)}", 2)
    sandbox = _expect(data.get("sandbox", "auto"), str, "sandbox")
    if sandbox not in ("auto", "an", "aus"):
        raise BrainError("policy.toml: sandbox muss 'auto', 'an' oder 'aus' sein", 2)

    m365 = M365(
        aktiv=bool(_expect(m.get("aktiv", False), bool, "m365.aktiv")),
        tenant_id=str(_expect(m.get("tenant_id", ""), str, "m365.tenant_id")),
        client_id=str(_expect(m.get("client_id", ""), str, "m365.client_id")),
        mail=str(_expect(m.get("mail", "lesen"), str, "m365.mail")),
        teams=str(_expect(m.get("teams", "lesen"), str, "m365.teams")),
        max_tage=int(_expect(m.get("max_tage", 30), int, "m365.max_tage")),
        senden=bool(_expect(m.get("senden", False), bool, "m365.senden")),
    )
    for key in ("mail", "teams"):
        if getattr(m365, key) not in M365_LEVELS:
            raise BrainError(f"policy.toml: m365.{key} muss 'aus' oder 'lesen' sein", 2)
    if not 1 <= m365.max_tage <= 365:
        raise BrainError("policy.toml: m365.max_tage muss zwischen 1 und 365 liegen", 2)

    quellen = {name: _quelle(data.get(name, {}), name) for name in QUELLEN}

    return Policy(
        vault=str(_expect(data.get("vault", ""), str, "vault")),
        gesperrt=tuple(gesperrt),
        modus=modus,
        rueckfrage=bool(_expect(schreiben.get("rueckfrage", True), bool, "schreiben.rueckfrage")),
        archiv_loeschen=bool(
            _expect(schreiben.get("archiv_loeschen", False), bool, "schreiben.archiv_loeschen")
        ),
        web=bool(_expect(web.get("erlaubt", False), bool, "web.erlaubt")),
        sandbox=sandbox,
        m365=m365,
        **quellen,
        quelle=quelle,
    )


def _quelle(raw: dict, name: str) -> Quelle:
    _expect(raw, dict, name)
    url = str(_expect(raw.get("url", ""), str, f"{name}.url")).rstrip("/")
    if url and not url.startswith("https://"):
        raise BrainError(f"policy.toml: {name}.url muss mit https:// beginnen", 2)
    gruppen = [str(g) for g in _expect(raw.get("gruppen", []), list, f"{name}.gruppen")]
    personen = [str(p).strip() for p in _expect(raw.get("personen", []), list,
                                               f"{name}.personen")]  # fmt: skip
    if any(not p for p in personen):
        raise BrainError(f"policy.toml: {name}.personen darf keine leeren Namen enthalten", 2)
    if len({p.casefold() for p in personen}) != len(personen):
        raise BrainError(f"policy.toml: {name}.personen enthält doppelte Namen", 2)
    abteilungen = []
    for value in _expect(raw.get("abteilungen", []), list, f"{name}.abteilungen"):
        value = str(_expect(value, str, f"{name}.abteilungen[]"))
        clean = " ".join(unicodedata.normalize("NFC", value).split())
        if not clean or any(char in clean for char in "()"):
            raise BrainError(f"policy.toml: {name}.abteilungen: leere Werte/Klammern verboten", 2)
        abteilungen.append(clean)
    if len({normalize_department(value) for value in abteilungen}) != len(abteilungen):
        raise BrainError(f"policy.toml: {name}.abteilungen enthält doppelte Werte", 2)
    export_ordner = _export_ordner(raw.get("export_ordner", ""), name)
    return Quelle(
        aktiv=bool(_expect(raw.get("aktiv", False), bool, f"{name}.aktiv")),
        url=url,
        gruppen=tuple(gruppen),
        collection=str(_expect(raw.get("collection", ""), str, f"{name}.collection")),
        projekt=str(_expect(raw.get("projekt", ""), str, f"{name}.projekt")),
        api_version=str(_expect(raw.get("api_version", "5.0"), str, f"{name}.api_version")),
        personen=tuple(personen),
        abteilungen=tuple(abteilungen),
        sprache=str(_expect(raw.get("sprache", ""), str, f"{name}.sprache")),
        export_ordner=export_ordner,
        export_bearbeiten=bool(
            _expect(raw.get("export_bearbeiten", False), bool, f"{name}.export_bearbeiten")
        ),
    )


def _export_ordner(value: object, name: str) -> str:
    """Relativer Vault-Ordner für Exporte; leer = gesperrt."""
    given = nfc(str(_expect(value, str, f"{name}.export_ordner"))).strip()
    raw = given.rstrip("/")
    if not raw:
        return ""
    path = PurePosixPath(raw)
    if "\\" in raw or ".." in path.parts or given.startswith("/") or raw[1:2] == ":":
        raise BrainError(f"policy.toml: {name}.export_ordner muss ein relativer Vault-Pfad sein", 2)
    if name != "azdevops":
        raise BrainError(f"policy.toml: {name}.export_ordner wird nicht unterstützt", 2)
    return str(path)


def load(path: Path | None = None) -> Policy:
    """Policy laden. Fehlt die Datei, gelten sichere Defaults (modus 'inbox')."""
    path = path or policy_path()
    if not path.is_file():
        return Policy()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise BrainError(f"{path}: Policy nicht lesbar ({e})", 2) from e
    return from_dict(data, quelle=path)


def to_dict(policy: Policy) -> dict:
    m = policy.m365
    return {
        "vault": policy.vault,
        "sandbox": policy.sandbox,
        "lesen": {"gesperrt": list(policy.gesperrt)},
        "schreiben": {
            "modus": policy.modus,
            "rueckfrage": policy.rueckfrage,
            "archiv_loeschen": policy.archiv_loeschen,
        },
        "web": {"erlaubt": policy.web},
        "m365": {
            "aktiv": m.aktiv,
            "tenant_id": m.tenant_id,
            "client_id": m.client_id,
            "mail": m.mail,
            "teams": m.teams,
            "max_tage": m.max_tage,
            "senden": m.senden,
        },
        **{name: _quelle_dict(getattr(policy, name), name) for name in QUELLEN},
    }


def _quelle_dict(q: Quelle, name: str) -> dict:
    out: dict = {"aktiv": q.aktiv, "url": q.url}
    for key in QUELLEN[name]:
        value = getattr(q, key)
        out[key] = list(value) if isinstance(value, tuple) else value
    return out


def with_changes(policy: Policy, **changes: object) -> Policy:
    """Neue Policy mit geänderten Feldern, erneut validiert."""
    return from_dict(to_dict(replace(policy, **changes)), quelle=policy.quelle)  # type: ignore[arg-type]


# --- Generatoren: Claude Code, VS Code/Copilot, Text --------------------------
def perm_path(path: str | Path) -> str:
    """Absoluten Pfad als Claude-Code-Regelpfad: '//c/Users/x' (Windows) bzw. '//home/x'."""
    raw = str(path).replace("\\", "/") if path else ""
    if len(raw) >= 3 and raw[0].isalpha() and raw[1:3] == ":/":
        posix = raw  # Windows-Pfad: auch auf Linux/macOS nicht relativ zum cwd auflösen
    else:
        posix = Path(path).expanduser().resolve().as_posix() if path else ""
    if len(posix) >= 2 and posix[1] == ":":
        posix = f"/{posix[0].lower()}{posix[2:]}"
    return "/" + posix


def sandbox_enabled(policy: Policy, platform: str = sys.platform) -> bool:
    if policy.sandbox == "auto":
        return platform != "win32"  # Claude-Code-Sandbox: macOS, Linux, WSL
    return policy.sandbox == "an"


def claude_settings(policy: Policy, platform: str = sys.platform) -> dict:
    """Die von synapse verwalteten Teile einer Claude-Code-settings.json."""
    if not policy.vault:
        raise BrainError("Policy hat keinen 'vault'-Pfad", 2)
    vault = perm_path(policy.vault)
    allow = ["Bash(brain search:*)", "Bash(brain read:*)", "Bash(brain related:*)",
             "Bash(brain policy show:*)", "Bash(brain --version)"]  # fmt: skip
    # Eigene Rechte ändern geht nie ohne Rückfrage, egal welcher Modus
    ask: list[str] = ["Bash(brain policy init:*)", "Bash(brain policy apply:*)"]
    deny: list[str] = []
    write_rule = ask if policy.rueckfrage else allow

    (allow if policy.allows("inbox") else deny).append("Bash(brain inbox add:*)")
    (allow if policy.allows("inbox") else deny).append("Bash(brain inbox import-quelle:*)")
    for cmd in ("move", "set"):
        (write_rule if policy.allows("einsortieren") else deny).append(f"Bash(brain {cmd}:*)")
    # Löschen: nur alte Dateien in 00_Inbox/archiv, nur mit eigener Freigabe in der Policy
    (write_rule if policy.allows("archiv_loeschen") else deny).append("Bash(brain archiv:*)")

    if policy.m365.aktiv:
        allow.append("Bash(brain m365 whoami:*)")
        ask.append("Bash(brain m365 login:*)")
        allow.append("Bash(brain m365 logout:*)")
    for kind in ("mail", "teams"):
        if policy.allows(f"m365_{kind}"):
            for sub in M365_READ_COMMANDS[kind]:
                allow.append(f"Bash(brain m365 {kind} {sub}:*)")
        (allow if policy.allows(f"m365_{kind}_pull") else deny).append(
            f"Bash(brain m365 {kind} pull:*)"
        )

    for name, cli in QUELLE_CLI.items():  # Quellen: nur lesende Befehle
        (allow if policy.allows(f"quelle_{name}") else deny).append(f"Bash(brain {cli}:*)")
    (allow if policy.allows("quelle_azdevops_abteilungen") else deny).append(
        "Bash(brain devops abteilungen:*)"
    )
    for sub in ("export",):  # schreibt außerhalb der Inbox: nie ohne Rückfrage
        (ask if policy.allows("devops_export") else deny).append(f"Bash(brain devops {sub}:*)")
    (allow if policy.allows("devops_export") else deny).append("Bash(brain devops ablage:*)")
    (ask if policy.allows("devops_export_bearbeiten") else deny).append(
        "Bash(brain devops aktualisieren:*)"
    )
    (allow if policy.allows("devops_export") else deny).append("Bash(brain devops export-lesen:*)")
    (ask if policy.allows("devops_prompt_setup") else deny).append(
        "Bash(brain setup devops-prompt:*)"
    )
    allow.append("Bash(brain doctor:*)")
    allow.append("Bash(brain secret status:*)")
    deny.append("Bash(brain secret set:*)")  # Tokens tippt der User selbst

    # Dateiwerkzeuge: Vault nur über brain, außer im Modus 'voll'
    (ask if policy.allows("voll") else deny).append(f"Edit({vault}/**)")
    for entry in policy.gesperrt:
        target = f"{vault}/{nfc(entry).strip('/')}/**"
        deny += [f"Read({target})", f"Edit({target})"]
    deny.append(f"Edit({perm_path(policy.quelle or policy_path())})")  # eigene Regeln nie ändern
    if not policy.web:
        deny += ["WebFetch", "WebSearch"]

    settings: dict = {
        "env": {"BRAIN_PATH": str(Path(policy.vault).expanduser())},
        "permissions": {"allow": allow, "ask": ask, "deny": deny},
    }
    if sandbox_enabled(policy, platform):
        settings["sandbox"] = {
            "enabled": True,
            "allowUnsandboxedCommands": False,
            "excludedCommands": ["brain *"],
        }
    return settings


def is_managed_rule(rule: str, policy: Policy) -> bool:
    """Regeln, die synapse beim erneuten `apply` ersetzt (alles andere bleibt unangetastet)."""
    vault = perm_path(policy.vault)
    policy_file = perm_path(policy.quelle or policy_path())
    return rule.startswith("Bash(brain ") or f"({vault}/" in rule or f"({policy_file})" in rule


def vscode_mcp(policy: Policy) -> dict:
    return {
        "servers": {
            "brain": {
                "type": "stdio",
                "command": "brain",
                "args": ["mcp"],
                "env": {"BRAIN_PATH": str(Path(policy.vault).expanduser())},
            }
        }
    }


def rights_markdown(policy: Policy) -> str:
    """Abschnitt 'Deine Rechte' für AGENTS.md / copilot-instructions.md (nur Orientierung)."""
    yes, no = "✅", "⛔"
    ask = " (nur nach Rückfrage)" if policy.rueckfrage else ""
    lines = [
        f"Erzeugt von `brain policy apply` aus `{policy.where()}`. Nicht von Hand ändern:",
        "Durchgesetzt wird in der brain-CLI und in den Claude-Code-Rechten.",
        "",
        f"- Schreibmodus: **{policy.modus}**",
        f"- {yes} Lesen über `brain search/read/related`",
        f"- {yes if policy.allows('inbox') else no} Neue Notizen in `00_Inbox/` "
        "(`brain inbox add`)",
        f"- {yes if policy.allows('einsortieren') else no} Einsortieren (`brain move`, "
        f"`brain set`){ask if policy.allows('einsortieren') else ''}",
        f"- {yes if policy.allows('voll') else no} Bestehende Notizen direkt bearbeiten"
        f"{ask if policy.allows('voll') else ''}",
        f"- {yes if policy.allows('archiv_loeschen') else no} Löschen: nur alte Dateien in "
        "`00_Inbox/archiv` (`brain archiv aufraeumen`)"
        f"{ask if policy.allows('archiv_loeschen') else ''}",
        f"- {no} Löschen sonst (nie)",
        f"- {no} Gesperrte Ordner: {', '.join(f'`{g}`' for g in policy.gesperrt)}",
        f"- {yes if policy.web else no} Websuche",
        f"- {yes if policy.allows('m365_mail') else no} Outlook-Mail lesen (`brain m365 mail`)",
        f"- {yes if policy.allows('m365_teams') else no} Teams lesen (`brain m365 teams`)",
        f"- {no} In M365 senden oder posten",
        *[
            f"- {yes if policy.allows(f'quelle_{k}') else no} {v} lesen (`brain {QUELLE_CLI[k]}`)"
            for k, v in QUELLE_NAMEN.items()
        ],
        f"- {yes if policy.allows('quelle_azdevops_abteilungen') else no} "
        "Azure-DevOps-Abteilungsscope: ausschließlich explizit lokal freigegebene "
        "vollständige letzte Klammerwerte (keine Aliasse)",
        f"- {yes if policy.allows('devops_export') else no} Azure-DevOps-Export in den "
        "konfigurierten Vault-Ordner (`brain devops export`, nur nach Rückfrage)",
        f"- {yes if policy.allows('devops_export_bearbeiten') else no} Vorhandene DevOps-Exporte "
        "gezielt bearbeiten (`brain devops aktualisieren`, nur nach ausdrücklicher Bestätigung)",
    ]
    return "\n".join(lines)
