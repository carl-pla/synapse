"""brain: CLI für den 2brain-Vault.

Vault-Pfad aus $BRAIN_PATH oder der Policy.

Was erlaubt ist, regelt die Policy (`brain policy show`).

Exit-Codes: 0 ok, 1 nichts gefunden / mehrdeutig / nicht lesbar, 2 Bedienfehler.
"""

from __future__ import annotations

import argparse
import json
import sys

from brain import cli_extra, inbox, sort, vault
from brain.vault import BrainError


def _print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_search(args: argparse.Namespace) -> int:
    root = vault.vault_root()
    hits, warnings = vault.search(
        root, args.query, type_=args.type, folder=args.folder, limit=args.limit
    )
    for w in warnings:
        print(f"Warnung: {w}", file=sys.stderr)
    if args.json:
        _print_json(hits)
    else:
        for h in hits:
            print(f"{h['path']}:{h['line']}: {h['text']}")
    if not hits:
        print(f"Keine Treffer für '{args.query}'", file=sys.stderr)
        return 1
    return 0


def cmd_read(args: argparse.Namespace) -> int:
    note = vault.read_note(vault.vault_root(), args.name)
    if args.frontmatter:
        note.pop("content")
    if args.json:
        _print_json(note)
    elif args.frontmatter:
        for key, value in note["frontmatter"].items():
            print(f"{key}: {value}")
    else:
        sys.stdout.write(note["content"])
    return 0


def cmd_inbox_add(args: argparse.Namespace) -> int:
    text = args.text
    if text is None:
        if sys.stdin.isatty():
            raise BrainError("Kein Text: als Argument übergeben oder per stdin pipen", code=2)
        text = sys.stdin.read()
    root = vault.vault_root()
    path = inbox.add(root, text, title=args.title)
    if args.json:
        _print_json({"path": vault.rel(root, path)})
    else:
        print(vault.rel(root, path))
    return 0


def cmd_inbox_import_quelle(args: argparse.Namespace) -> int:
    text = args.text
    if text is None:
        if sys.stdin.isatty():
            raise BrainError("Kein Text: als Argument übergeben oder per stdin pipen", code=2)
        text = sys.stdin.read()
    root = vault.vault_root()
    path, duplicate = inbox.add_source(
        root,
        quelle=args.quelle,
        quelle_id=args.id,
        url=args.url,
        kategorie=args.kategorie,
        text=text,
        title=args.title,
    )
    rel_path = vault.rel(root, path)
    if args.json:
        _print_json({"path": rel_path, "duplicate": duplicate})
    elif duplicate:
        print(f"bereits vorhanden: {rel_path}")
    else:
        print(rel_path)
    return 0


def cmd_move(args: argparse.Namespace) -> int:
    root = vault.vault_root()
    src, dest = sort.move(root, args.name, args.folder, apply=args.apply)
    result = {"from": vault.rel(root, src), "to": vault.rel(root, dest), "applied": args.apply}
    if args.json:
        _print_json(result)
    else:
        verb = "verschoben" if args.apply else "Trockenlauf, mit --apply ausführen"
        print(f"{result['from']} -> {result['to']} ({verb})")
    return 0


def cmd_archiv_aufraeumen(args: argparse.Namespace) -> int:
    root = vault.vault_root()
    old = sort.archive_cleanup(root, args.tage, apply=args.apply)
    names = [vault.rel(root, p) for p in old]
    if args.json:
        _print_json({"files": names, "days": args.tage, "applied": args.apply})
        return 0
    verb = "gelöscht" if args.apply else "Trockenlauf, mit --apply löschen"
    for name in names:
        print(f"{name} ({verb})")
    print(f"{len(names)} Datei(en) älter als {args.tage} Tage im Inbox-Archiv")
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    fields = {}
    for pair in args.fields:
        key, sep, value = pair.partition("=")
        if not sep or key in fields:
            raise BrainError(f"'{pair}': erwartet KEY=VALUE, jedes Feld nur einmal", code=2)
        fields[key.strip()] = value.strip()
    root = vault.vault_root()
    path, lines = sort.set_fields(root, args.name, fields, apply=args.apply)
    if args.json:
        _print_json({"path": vault.rel(root, path), "added": lines, "applied": args.apply})
    else:
        print(f"{vault.rel(root, path)} ({'ergänzt' if args.apply else 'Trockenlauf'})")
        for line in lines:
            print(f"  + {line}")
    return 0


def cmd_related(args: argparse.Namespace) -> int:
    data = vault.related(vault.vault_root(), args.name)
    if args.json:
        _print_json(data)
        return 0
    print(data["path"])
    for group in ("up", "related", "links"):
        print(f"\n{group}:")
        for e in data[group]:
            print(f"  {e['path'] or e['target'] + '  (nicht aufgelöst)'}")
    print("\nbacklinks:")
    for p in data["backlinks"]:
        print(f"  {p}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="Ausgabe als JSON")

    parser = argparse.ArgumentParser(prog="brain", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("search", parents=[common], help="Volltextsuche")
    p.add_argument("query")
    p.add_argument("--type", help="nur Notizen mit diesem Frontmatter-type")
    p.add_argument("--folder", help="nur unterhalb dieses Ordners")
    p.add_argument("--limit", type=int, help="maximale Anzahl Treffer")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("read", parents=[common], help="Notiz lesen")
    p.add_argument("name", help="Dateiname ohne .md oder relativer Pfad")
    p.add_argument("--frontmatter", action="store_true", help="nur Frontmatter")
    p.set_defaults(func=cmd_read)

    p = sub.add_parser("inbox", help="Inbox")
    inbox_sub = p.add_subparsers(dest="inbox_command", required=True)
    p = inbox_sub.add_parser("add", parents=[common], help="Rohnotiz in 00_Inbox/ anlegen")
    p.add_argument("text", nargs="?", help="Text (sonst stdin)")
    p.add_argument("--title", help="Titel für den Dateinamen (sonst erste Zeile)")
    p.set_defaults(func=cmd_inbox_add)
    p = inbox_sub.add_parser(
        "import-quelle",
        parents=[common],
        help="Einzelnes Quellenobjekt mit Metadaten und Dublettenprüfung in 00_Inbox/ speichern",
    )
    p.add_argument("--quelle", required=True, choices=inbox.ALLOWED_SOURCES)
    p.add_argument("--id", required=True, help="stabile ID der Quelle, z. B. 6561280")
    p.add_argument("--url", default="", help="Quell-URL")
    p.add_argument("--kategorie", default="element", help="z. B. Bug, Task, Issue, Doku")
    p.add_argument("--title", help="Titel für den Dateinamen (sonst erste Zeile)")
    p.add_argument("text", nargs="?", help="Inhalt als Markdown (sonst stdin)")
    p.set_defaults(func=cmd_inbox_import_quelle)

    p = sub.add_parser("move", parents=[common], help="Inbox-Notiz einsortieren (Trockenlauf)")
    p.add_argument("name", help="Notiz in 00_Inbox/")
    p.add_argument("folder", help="bestehender Zielordner, z. B. 03_Wissen/Konzepte")
    p.add_argument("--apply", action="store_true", help="wirklich verschieben")
    p.set_defaults(func=cmd_move)

    p = sub.add_parser("set", parents=[common], help="Frontmatter ergänzen (Trockenlauf)")
    p.add_argument("name", help="Notiz mit 'source: brain-cli'")
    p.add_argument("fields", nargs="+", metavar="KEY=VALUE", help="type, status, up, related, tags")
    p.add_argument("--apply", action="store_true", help="wirklich schreiben")
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("archiv", help="Inbox-Archiv pflegen")
    arch_sub = p.add_subparsers(dest="archiv_command", required=True)
    p = arch_sub.add_parser(
        "aufraeumen", parents=[common], help="alte Dateien in 00_Inbox/archiv löschen (Trockenlauf)"
    )
    p.add_argument("--tage", type=int, default=sort.ARCHIVE_DAYS, help="Mindestalter in Tagen")
    p.add_argument("--apply", action="store_true", help="wirklich löschen")
    p.set_defaults(func=cmd_archiv_aufraeumen)

    p = sub.add_parser("related", parents=[common], help="Beziehungen einer Notiz")
    p.add_argument("name")
    p.set_defaults(func=cmd_related)

    cli_extra.add_parsers(sub, common)
    parser.add_argument("--version", action="version", version=f"brain {cli_extra.version()}")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows-Konsole (cp1252) kann ✓/✅ nicht
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BrainError as e:
        print(f"brain: {e}", file=sys.stderr)
        return e.code


if __name__ == "__main__":
    sys.exit(main())
