"""Unterbefehle für Einrichtung (policy, setup), Microsoft 365 und MCP."""

from __future__ import annotations

import argparse
import json
from importlib import metadata
from pathlib import Path

from brain import policy as pol
from brain import setup, vault
from brain.vault import BrainError


def version() -> str:
    try:
        return metadata.version("synapse")
    except metadata.PackageNotFoundError:
        return "dev"


def _print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _csv(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


# --- policy --------------------------------------------------------------------
def cmd_policy_init(args: argparse.Namespace) -> int:
    base = pol.load() if args.edit else pol.Policy()
    data = pol.to_dict(base)
    if args.vault:
        data["vault"] = str(Path(args.vault).expanduser().resolve())
    if args.gesperrt is not None:
        data["lesen"]["gesperrt"] = _csv(args.gesperrt)
    if args.modus:
        data["schreiben"]["modus"] = args.modus
    if args.rueckfrage is not None:
        data["schreiben"]["rueckfrage"] = args.rueckfrage
    if args.archiv_loeschen is not None:
        data["schreiben"]["archiv_loeschen"] = args.archiv_loeschen
    if args.web is not None:
        data["web"]["erlaubt"] = args.web
    if args.sandbox:
        data["sandbox"] = args.sandbox
    m365 = data["m365"]
    for key, value in (("aktiv", args.m365), ("tenant_id", args.tenant_id),
                       ("client_id", args.client_id), ("mail", args.mail),
                       ("teams", args.teams), ("max_tage", args.max_tage)):  # fmt: skip
        if value is not None:
            m365[key] = value
    from brain import cli_quellen

    cli_quellen.apply_policy_flags(data, args)
    new = pol.from_dict(data)
    path = setup.write_policy(new, force=args.force or args.edit)
    print(f"Policy geschrieben: {path}")
    print("Nächster Schritt: brain policy apply")
    return 0


def cmd_policy_show(args: argparse.Namespace) -> int:
    policy = pol.load()
    if args.json:
        _print_json({**pol.to_dict(policy), "quelle": policy.where()})
    else:
        print(pol.rights_markdown(policy))
    return 0


def cmd_policy_apply(args: argparse.Namespace) -> int:
    policy = pol.load()
    if policy.quelle is None:
        raise BrainError("Keine policy.toml gefunden. Erst: brain policy init --vault <pfad>", 2)
    settings_file = None
    if args.global_:
        settings_file = Path.home() / ".claude" / "settings.json"
    for path in setup.apply(policy, settings_file=settings_file):
        print(f"aktualisiert: {path}")
    print("Claude Code neu starten, damit die Rechte greifen.")
    return 0


def cmd_setup_vault(args: argparse.Namespace) -> int:
    created, skipped = setup.setup_vault(Path(args.ziel), args.name or "", apply=not args.dry_run)
    target = Path(args.ziel).expanduser().resolve()
    if args.json:
        if args.dry_run:
            _print_json({
                "vault": str(target), "trockenlauf": True,
                "wuerde_anlegen": created, "uebersprungen": skipped,
            })  # fmt: skip
        else:
            _print_json({"vault": str(target), "angelegt": created, "uebersprungen": skipped})
        return 0
    if args.dry_run:
        print(f"Vault: {target}\nTrockenlauf: {len(created)} Dateien würden angelegt:")
        print("\n".join(f"  + {s}" for s in created))
        if skipped:
            print(f"• {len(skipped)} schon vorhanden, würden übersprungen:")
            print("\n".join(f"  - {s}" for s in skipped))
        return 0
    print(f"Vault: {target}\n✓ {len(created)} Dateien angelegt")
    if skipped:
        print(f"• {len(skipped)} schon vorhanden, nicht überschrieben:")
        print("\n".join(f"  - {s}" for s in skipped))
    return 0


def cmd_setup_devops_prompt(args: argparse.Namespace) -> int:
    result = setup.devops_prompt(
        vault.vault_root(), pol.load(), expected=args.sha256 or "", apply=args.apply
    )
    _print_json(result)
    return 0


def cmd_setup_slidev(args: argparse.Namespace) -> int:
    created, skipped = setup.setup_slidev(Path(args.ziel), args.titel or "Präsentation")
    target = Path(args.ziel).expanduser().resolve()
    if args.json:
        _print_json({"ordner": str(target), "angelegt": created, "uebersprungen": skipped})
        return 0
    print(f"Slidev-Ordner: {target}\n✓ {len(created)} Dateien angelegt")
    if skipped:
        print(f"• {len(skipped)} schon vorhanden, nicht überschrieben:")
        print("\n".join(f"  - {s}" for s in skipped))
    print("Nächster Schritt im Zielordner: npm install && npm run dev")
    return 0


# --- m365 ----------------------------------------------------------------------
def _ctx(action: str):
    from brain.m365 import auth
    from brain.m365.graph import Graph

    policy = pol.load()
    policy.require(action)
    return policy, Graph(token=lambda: auth.token(policy))


def _days(policy: pol.Policy, raw: str) -> int:
    try:
        value = int(raw.rstrip("d"))
    except ValueError:
        raise BrainError(f"--since '{raw}': erwartet z. B. 7d", 2) from None
    if value < 1:
        raise BrainError("--since muss mindestens 1d sein", 2)
    return min(value, policy.m365.max_tage)


def cmd_m365_login(args: argparse.Namespace) -> int:
    from brain.m365 import auth

    claims = auth.login(pol.load())
    print(f"Angemeldet als {claims.get('name') or claims.get('preferred_username', '?')}")
    return 0


def cmd_m365_whoami(args: argparse.Namespace) -> int:
    policy = pol.load()
    if not policy.m365.aktiv:
        raise BrainError("M365 ist in der Policy nicht aktiv", 2)
    from brain.m365 import auth
    from brain.m365.graph import Graph

    me = Graph(token=lambda: auth.token(policy)).get("me", {"$select": "displayName,jobTitle"})
    if args.json:
        _print_json(me)
    else:
        print(f"{me.get('displayName')} ({me.get('jobTitle') or '-'})")
    return 0


def cmd_m365_logout(args: argparse.Namespace) -> int:
    from brain.m365 import auth

    print(f"{auth.logout(pol.load())} Konto/Konten abgemeldet")
    return 0


def cmd_mail_list(args: argparse.Namespace) -> int:
    from brain.m365 import mail, render

    policy, graph = _ctx("m365_mail")
    msgs = mail.list_messages(graph, days=_days(policy, args.since), sender=args.sender,
                              folder=args.folder, search=args.search, limit=args.limit)  # fmt: skip
    rows = [render.mail_summary(m) for m in msgs]
    if args.json:
        _print_json(rows)
    else:
        for r in rows:
            print(f"{r['datum']}  {r['von'][:25]:<25}  {r['betreff'][:70]}\n    id: {r['id']}")
    return 0 if rows else 1


def cmd_mail_read(args: argparse.Namespace) -> int:
    from brain.m365 import mail, render

    _, graph = _ctx("m365_mail")
    print(render.mail_markdown(mail.get_message(graph, args.id)))
    return 0


def cmd_mail_pull(args: argparse.Namespace) -> int:
    from brain.m365 import pull

    policy, graph = _ctx("m365_mail_pull")
    root = vault.vault_root()
    created = pull.pull_mails(root, graph, policy, days=_days(policy, args.since),
                              sender=args.sender, folder=args.folder, search=args.search,
                              limit=args.limit)  # fmt: skip
    print("\n".join(created) if created else "Nichts Neues")
    return 0


def cmd_teams_chats(args: argparse.Namespace) -> int:
    from brain.m365 import render, teams

    _, graph = _ctx("m365_teams")
    chats = [
        {"id": c["id"], "titel": render.chat_title(c)} for c in teams.list_chats(graph, args.limit)
    ]
    if args.json:
        _print_json(chats)
    else:
        print("\n".join(f"{c['titel'][:60]:<60}  {c['id']}" for c in chats))
    return 0 if chats else 1


def cmd_teams_messages(args: argparse.Namespace) -> int:
    from brain.m365 import render, teams

    policy, graph = _ctx("m365_teams")
    msgs = teams.chat_messages(graph, args.chat_id, days=_days(policy, args.since))
    print("\n".join(render.message_line(m) for m in msgs) or "Keine Nachrichten")
    return 0


def cmd_teams_teams(args: argparse.Namespace) -> int:
    from brain.m365 import teams

    _, graph = _ctx("m365_teams")
    print("\n".join(f"{t['displayName'][:60]:<60}  {t['id']}" for t in teams.list_teams(graph)))
    return 0


def cmd_teams_channels(args: argparse.Namespace) -> int:
    from brain.m365 import teams

    _, graph = _ctx("m365_teams")
    rows = teams.list_channels(graph, args.team_id)
    print("\n".join(f"{c['displayName'][:60]:<60}  {c['id']}" for c in rows))
    return 0


def cmd_teams_channel_messages(args: argparse.Namespace) -> int:
    from brain.m365 import render, teams

    policy, graph = _ctx("m365_teams")
    msgs = teams.channel_messages(graph, args.team_id, args.channel_id,
                                  days=_days(policy, args.since))  # fmt: skip
    print("\n".join(render.message_line(m) for m in msgs) or "Keine Nachrichten")
    return 0


def cmd_teams_pull(args: argparse.Namespace) -> int:
    from brain.m365 import pull

    policy, graph = _ctx("m365_teams_pull")
    root = vault.vault_root()
    days = _days(policy, args.since)
    if args.chat:
        result = pull.pull_chat(root, graph, policy, args.chat, days)
    elif args.team and args.channel:
        result = pull.pull_channel(root, graph, policy, args.team, args.channel, days)
    else:
        raise BrainError("--chat <id> oder --team <id> --channel <id> angeben", 2)
    print(result or "Nichts Neues")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from brain import mcp_server

    return mcp_server.main()


# --- secret, doctor -------------------------------------------------------------
def cmd_secret_set(args: argparse.Namespace) -> int:
    import getpass

    from brain import secrets

    value = getpass.getpass(f"Token für {args.name} (Eingabe bleibt unsichtbar): ")
    secrets.set_(args.name, value)
    print(f"gespeichert: {args.name} (Schlüsselbund, Dienst {secrets.SERVICE})")
    return 0


def cmd_secret_status(args: argparse.Namespace) -> int:
    from brain import secrets

    names = args.namen or []
    rows = {name: secrets.where(name) for name in names}
    if args.json:
        _print_json(rows)
    else:
        for name, where in rows.items():
            print(f"{'✓' if where else '✗'} {name}: {where or 'kein Token'}")
        if not names:
            print("Namen angeben, z. B.: brain secret status gitlab azdevops")
    return 0 if all(rows.values()) else 1


def cmd_secret_delete(args: argparse.Namespace) -> int:
    from brain import secrets

    print("gelöscht" if secrets.delete(args.name) else "nichts zu löschen")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from brain import doctor

    checks = doctor.run(online=not args.offline)
    if args.json:
        _print_json([c.__dict__ for c in checks])
    else:
        print(doctor.format_text(checks))
    return 1 if any(c.status == doctor.FEHLER for c in checks) else 0


# --- Parser --------------------------------------------------------------------
def _bool_flag(p: argparse.ArgumentParser, name: str, help_: str) -> None:
    p.add_argument(f"--{name}", dest=name.replace("-", "_"), action=argparse.BooleanOptionalAction,
                   default=None, help=help_)  # fmt: skip


def add_parsers(sub, common: argparse.ArgumentParser) -> None:
    # policy
    p = sub.add_parser("policy", help="Guardrails: was der Agent darf")
    psub = p.add_subparsers(dest="policy_command", required=True)
    p = psub.add_parser("init", help="Policy anlegen oder mit --edit ändern")
    p.add_argument("--vault", help="Pfad zum Vault")
    p.add_argument("--gesperrt", help="gesperrte Ordner, kommagetrennt (Passwörter immer)")
    p.add_argument("--modus", choices=pol.MODES, help="Schreibmodus")
    _bool_flag(p, "rueckfrage", "move/set/Bearbeiten nur nach Rückfrage")
    _bool_flag(p, "archiv-loeschen", "alte Dateien in 00_Inbox/archiv löschen dürfen")
    _bool_flag(p, "web", "Websuche erlauben")
    p.add_argument("--sandbox", choices=("auto", "an", "aus"))
    _bool_flag(p, "m365", "Outlook/Teams aktivieren")
    p.add_argument("--tenant-id")
    p.add_argument("--client-id")
    p.add_argument("--mail", choices=pol.M365_LEVELS)
    p.add_argument("--teams", choices=pol.M365_LEVELS)
    p.add_argument("--max-tage", type=int)
    from brain import cli_quellen

    cli_quellen.add_policy_flags(p)
    p.add_argument("--force", action="store_true", help="bestehende Policy ersetzen (mit Backup)")
    p.add_argument(
        "--edit", action="store_true", help="bestehende Policy laden und nur Angegebenes ändern"
    )
    p.set_defaults(func=cmd_policy_init)
    p = psub.add_parser("show", parents=[common], help="aktuelle Rechte anzeigen")
    p.set_defaults(func=cmd_policy_show)
    p = psub.add_parser("apply", help="Rechte nach Claude Code, VS Code und AGENTS.md schreiben")
    p.add_argument(
        "--global",
        dest="global_",
        action="store_true",
        help="in ~/.claude/settings.json statt <vault>/.claude/settings.local.json",
    )
    p.set_defaults(func=cmd_policy_apply)

    # setup
    p = sub.add_parser("setup", help="Einrichtung")
    ssub = p.add_subparsers(dest="setup_command", required=True)
    p = ssub.add_parser("vault", parents=[common], help="neuen Vault aus der Vorlage anlegen")
    p.add_argument("ziel")
    p.add_argument("--name", help="Vorname für Begrüßung und AGENTS.md")
    p.add_argument("--dry-run", action="store_true", help="nur geplante Dateien anzeigen")
    p.set_defaults(func=cmd_setup_vault)
    p = ssub.add_parser("devops-prompt", help="vorhandenen DevOps-Prompt gezielt aktualisieren")
    p.add_argument("--sha256", help="SHA-256 aus der Vorschau")
    p.add_argument("--apply", action="store_true", help="nach Vorschau und Bestätigung anwenden")
    p.set_defaults(func=cmd_setup_devops_prompt)
    p = ssub.add_parser(
        "slidev",
        parents=[common],
        help="separaten Slidev-Präsentationsordner (außerhalb des Vaults) anlegen",
    )
    p.add_argument("ziel")
    p.add_argument("--titel", default="Präsentation", help="Titel der ersten Folie")
    p.set_defaults(func=cmd_setup_slidev)

    # m365
    p = sub.add_parser("m365", help="Outlook und Teams (nur lesen)")
    msub = p.add_subparsers(dest="m365_command", required=True)
    for name, func in (("login", cmd_m365_login), ("logout", cmd_m365_logout)):
        msub.add_parser(name).set_defaults(func=func)
    msub.add_parser("whoami", parents=[common]).set_defaults(func=cmd_m365_whoami)

    filters = argparse.ArgumentParser(add_help=False)
    filters.add_argument("--since", default="7d", help="Zeitraum in Tagen, z. B. 7d")
    filters.add_argument("--sender", help="Absender (Teil von Name oder Adresse)")
    filters.add_argument("--folder", help="Mail-Ordner-ID oder well-known name, z. B. inbox")
    filters.add_argument("--search", help="Suchbegriff")
    filters.add_argument("--limit", type=int, default=20)

    p = msub.add_parser("mail", help="Outlook-Mail")
    mail_sub = p.add_subparsers(dest="mail_command", required=True)
    mail_sub.add_parser("list", parents=[common, filters]).set_defaults(func=cmd_mail_list)
    p = mail_sub.add_parser("read", parents=[common])
    p.add_argument("id")
    p.set_defaults(func=cmd_mail_read)
    mail_sub.add_parser("pull", parents=[filters], help="als Rohnotizen in 00_Inbox/").set_defaults(
        func=cmd_mail_pull
    )

    since = argparse.ArgumentParser(add_help=False)
    since.add_argument("--since", default="7d")
    p = msub.add_parser("teams", help="Teams-Chats und Kanäle")
    t_sub = p.add_subparsers(dest="teams_command", required=True)
    p = t_sub.add_parser("chats", parents=[common])
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_teams_chats)
    p = t_sub.add_parser("messages", parents=[since])
    p.add_argument("chat_id")
    p.set_defaults(func=cmd_teams_messages)
    t_sub.add_parser("teams").set_defaults(func=cmd_teams_teams)
    p = t_sub.add_parser("channels")
    p.add_argument("team_id")
    p.set_defaults(func=cmd_teams_channels)
    p = t_sub.add_parser("channel-messages", parents=[since])
    p.add_argument("team_id")
    p.add_argument("channel_id")
    p.set_defaults(func=cmd_teams_channel_messages)
    p = t_sub.add_parser("pull", parents=[since], help="Chat oder Kanal als Rohnotiz in 00_Inbox/")
    p.add_argument("--chat")
    p.add_argument("--team")
    p.add_argument("--channel")
    p.set_defaults(func=cmd_teams_pull)

    sub.add_parser("mcp", help="MCP-Server (stdio) für Copilot/VS Code").set_defaults(func=cmd_mcp)

    cli_quellen.add_parsers(sub)

    # secret
    p = sub.add_parser("secret", help="Zugangs-Tokens im Schlüsselbund (Werte nie sichtbar)")
    sec = p.add_subparsers(dest="secret_command", required=True)
    p = sec.add_parser("set", help="Token unsichtbar eingeben und speichern")
    p.add_argument("name", help="z. B. gitlab, azdevops, fluidtopics")
    p.set_defaults(func=cmd_secret_set)
    p = sec.add_parser("status", parents=[common], help="wo liegt welcher Token (ohne Wert)")
    p.add_argument("namen", nargs="*")
    p.set_defaults(func=cmd_secret_status)
    p = sec.add_parser("delete", help="Token aus dem Schlüsselbund löschen")
    p.add_argument("name")
    p.set_defaults(func=cmd_secret_delete)

    # doctor
    p = sub.add_parser("doctor", parents=[common], help="Einrichtung prüfen (nur lesend)")
    p.add_argument("--offline", action="store_true", help="Quellen nicht live testen")
    p.set_defaults(func=cmd_doctor)
