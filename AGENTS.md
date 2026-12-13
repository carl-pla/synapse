# AGENTS.md – synapse (Entwicklung)

Agent-Setup rund um ein persönliches 2brain (Obsidian-Vault): `brain`-CLI mit Guardrails (Policy), Setup,
Outlook/Teams über Graph, MCP-Hülle, Claude-Code-Plugin. Diese Datei gilt für die Arbeit **an diesem Repo**.
Die Regeln für einen Vault stehen in `src/brain/templates/vault/AGENTS.md`. Software-Projekte: eigenes
Plugin `software-plugin`, nicht hier.

Antworten und Commit-Messages auf Deutsch, kurz.

## Leitregel

1. **Wiederholung wird Skript.** Passiert etwas zum zweiten Mal von Hand, schreib einen CLI-Befehl.
2. **Fehler wird Test oder Lint-Regel**, nicht noch ein Satz in dieser Datei.
3. **CLI vor MCP.** MCP nur als dünne Hülle um dieselben Funktionen (`mcp_server.py`).
4. **Modell nur für Urteile.** Was deterministisch in Code passt, gehört in Code.
5. **Guardrails im Code.** Jede neue Schreib- oder Fremdzugriffs-Aktion fragt `policy.require()` und bekommt
   einen Eintrag in `policy.claude_settings()` und einen Test.

## Befehle

```bash
uv sync                      # Umgebung
uv run pytest -q             # Tests
uv run ruff check            # Lint
uv run ruff format --check   # Formatierung (ohne --check: formatieren)
uv run brain --help          # CLI
claude plugin validate .     # Plugin-Manifest
```

**Fertig heißt:** Tests und ruff grün. Neuer Befehl oder neues Verhalten ⇒ neuer Test.
Version in `pyproject.toml` und `.claude-plugin/plugin.json` gemeinsam erhöhen.

## Aufbau

| Modul | Rolle | Schreibt? |
|---|---|---|
| `vault.py` | lesen, Index, Suche, Policy-Sperren beim Listen | nie |
| `inbox.py` | neue Inbox-Dateien (exklusiv, nie überschreiben) | ja |
| `sort.py` | `move`/`set`, nur mit `apply` | ja |
| `policy.py` | Policy laden/prüfen, Rechte für Claude/VS Code/Text erzeugen | nie |
| `setup.py` | Vault-Vorlage, erzeugte Dateien, `policy.toml`, Settings, Rechte | ja (außerhalb Notizen) |
| `roles.py` | Rollen parsen und rendern (für `agents/`) | nur über `setup.write_generated` |
| `roles/*.md` | Quellen der Plugin-Agents → `agents/` per `scripts/sync_agents.py` | – |
| `cli.py`, `cli_extra.py` | Argumente → Funktionen | nie |
| `m365/` | Graph-Client (urllib), Auth (MSAL), Mail, Teams, Render, Pull | nur über `inbox.add`; `auth.py` nur Token-Cache-Ordner |
| `mcp_server.py` | Tools je nach Policy | nur über `inbox.add` |
| `devops_dashboard.py`, `devops_ui.py` | lokales Dashboard: altes HTML unter `/`, neue Oberfläche unter `/neu/` (JSON `/api/`) | nur Export/Anhänge über `devops_export` |
| `dashboard_ui/` | **gebautes** Bundle der neuen Oberfläche, nie von Hand ändern: `cd prototype/react-dashboard && npm run build` | – |

`tests/test_readonly.py` prüft per AST, dass nur die erlaubten Module Schreibaufrufe enthalten.

## Regeln

- Nie löschen, einzige Ausnahme `brain archiv aufraeumen` (alte Dateien in `00_Inbox/archiv`, nur mit
  Policy `archiv_loeschen`). Vorhandene Notizen nicht überschreiben; einzige Ausnahme sind gezielt freigegebene
  DevOps-Exporte nach Vorschau, Bestätigung und Prüfung des ursprünglichen Inhalts.
- `Passwörter/` wird nie gelesen. Gesperrte Ordner aus der Policy ebenso.
- Tests laufen nur gegen den Fixture-Vault (`tests/conftest.py`) und eine Test-Policy, nie gegen echte Daten.
  M365 nur gegen den Fake-Graph in `tests/test_m365.py`, nie gegen das Netz.
- Keine persönlichen Daten, Namen, Tenant- oder Client-IDs ins Repo.
- Dateien in Cloud-Ordnern können Platzhalter sein. Lesefehler melden, nicht abstürzen.

Alle Skills tragen `disable-model-invocation: true` (Test: `tests/test_skills.py`). Quelle ist
`src/brain/skills/<name>/SKILL.md`. `skills/` und `.github/skills/` werden per `scripts/sync_agents.py` erzeugt,
nie von Hand bearbeiten. In den Quellen nur Konstrukte, die Claude Code und Copilot kennen: kein `$ARGUMENTS`, kein
`allowed-tools`, keine `!`-Befehle. Befehle als `{{CMD}}name`.

## Pflege

Unter 100 Zeilen halten. Regeln löschen, sobald ein Test sie abdeckt.
