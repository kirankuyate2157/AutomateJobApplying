"""Reports feature: `report`, `export`, `ui` commands."""
from __future__ import annotations

import argparse
from datetime import date

from ...core.command import Command
from ...core.context import AppContext
from ...core.registry import commands, exporters
from ...reporting import exporters as _builtin_exporters  # noqa: F401  (registers csv/xlsx)
from ...reporting.datasets import build_datasets
from ...reporting.report import today_report


def export_all(ctx: AppContext, formats: list[str] | None = None) -> list:
    out = ctx.settings.path(ctx.settings.paths.data_dir) / "exports"
    datasets = build_datasets(ctx.repo)
    paths = []
    for fmt in formats or ["csv", "xlsx"]:
        paths += exporters.get(fmt)(datasets, out / fmt if fmt == "csv" else out)
    return paths


def _report(ctx: AppContext, args: argparse.Namespace) -> int:
    print(today_report(ctx.repo, ctx.settings.apply.daily_target))
    return 0


def _export_cfg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--format", action="append", choices=exporters.names(), help="csv, xlsx (repeatable)")


def _export(ctx: AppContext, args: argparse.Namespace) -> int:
    for path in export_all(ctx, args.format):
        print("wrote", path)
    return 0


def _export_mail_cfg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--since", default="", help="only contacts sent/seen at or after this time (e.g. '2026-12-04 09:00')")
    p.add_argument("--limit", type=int, help="maximum contacts to export")
    p.add_argument("--dir", default="", help="override the output directory")
    p.add_argument("--include-exported", action="store_true", help="include contacts exported by earlier runs")
    p.add_argument("--only-sent", action="store_true", help="only contacts with a sent mail (prevents re-sending)")
    p.add_argument("--dry-run", action="store_true", help="show what would be written without creating a file")


def _export_mail(ctx: AppContext, args: argparse.Namespace) -> int:
    from ...reporting.mail_export import export_mail_csv
    from ...reporting.mail_export import normalize_since

    result = export_mail_csv(
        ctx.repo, ctx.settings, ctx.profile.email,
        since=normalize_since(args.since) if args.since else "",
        limit=args.limit,
        include_exported=args.include_exported,
        only_sent=args.only_sent,
        dry_run=args.dry_run,
        directory=args.dir or None,
    )
    verb = "would write" if result.dry_run else "wrote"
    print(f"{verb} {result.path} ({result.rows} contacts)")
    return 0


def _export_contacts_cfg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--since", default="", help="only contacts at/after this time (default: today with --fresh-only)")
    p.add_argument("--fresh-only", action="store_true",
                   help="only brand-new contacts first seen at/after --since; deduplicated, no re-sightings")
    p.add_argument("--kinds", default="", help="comma-separated kinds, e.g. email,phone,link")
    p.add_argument("--limit", type=int, help="maximum contacts to export")
    p.add_argument("--dir", default="", help="override the output directory")
    p.add_argument("--dry-run", action="store_true", help="show what would be written without creating a file")


def _export_contacts(ctx: AppContext, args: argparse.Namespace) -> int:
    from ...reporting.contact_export import export_contacts_csv

    since = args.since or (date.today().isoformat() if args.fresh_only else "")
    result = export_contacts_csv(
        ctx.repo, ctx.settings,
        since=since, kinds=args.kinds, limit=args.limit,
        dry_run=args.dry_run, directory=args.dir or None,
        fresh_only=args.fresh_only,
    )
    verb = "would write" if result.dry_run else "wrote"
    label = "fresh unique contacts" if args.fresh_only else "contacts"
    print(f"{verb} {result.path} ({result.rows} {label})")
    return 0


def _ui(ctx: AppContext, args: argparse.Namespace) -> int:
    from ...ui.app import create_app           # needs the optional 'ui' extra
    print(f"JobPilot UI on http://127.0.0.1:{args.port}  (Ctrl+C to stop)")
    create_app(ctx).run(host="127.0.0.1", port=args.port)
    return 0


commands.register("report")(Command("report", "Print today's status report", _report))
commands.register("export")(Command("export", "Export all data to CSV/Excel", _export, _export_cfg))
commands.register("export-mail")(Command(
    "export-mail", "Export unique, mail-ready contacts CSV for the bulk sender",
    _export_mail, _export_mail_cfg))
commands.register("export-contacts")(Command(
    "export-contacts", "Export all contact kinds with full metadata",
    _export_contacts, _export_contacts_cfg))
commands.register("ui")(Command("ui", "Start the local dashboard", _ui,
                                lambda p: p.add_argument("--port", type=int, default=5000)))
