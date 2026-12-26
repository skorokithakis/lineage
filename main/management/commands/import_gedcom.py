import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError, CommandParser

from main.gedcom_import import import_gedcom

from ._operator import administrator


class Command(BaseCommand):
    help = "Import a GEDCOM file into an empty tree, completely or not at all."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("path", help="The GEDCOM file, or - for standard input.")
        parser.add_argument("--user", required=True, help="An administrator.")
        parser.add_argument(
            "--dry-run", action="store_true", help="Only report; import nothing."
        )
        parser.add_argument(
            "--accept-losses",
            action="store_true",
            help="Import although the listed data will be dropped.",
        )

    def handle(self, *args: object, **options: object) -> None:
        user = administrator(str(options["user"]))
        path = str(options["path"])
        data = sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
        report = import_gedcom(
            data,
            user,
            accept_losses=bool(options["accept_losses"]),
            dry_run=bool(options["dry_run"]),
        )
        for title, messages in (
            ("Error", report.errors),
            ("Lost", report.losses),
            ("Note", report.notices),
        ):
            for message in messages:
                self.stderr.write(f"{title}: {message}")
        summary = ", ".join(
            f"{count} {name.replace('_', ' ')}" for name, count in report.counts.items()
        )
        if report.imported:
            self.stdout.write(f"Imported {summary}.")
        elif report.errors:
            raise CommandError("Nothing was imported because of the errors above.")
        elif options["dry_run"]:
            self.stdout.write(f"Dry run, nothing imported. Found {summary}.")
        else:
            raise CommandError(
                "Nothing was imported. To drop the data listed above, run again with "
                "--accept-losses."
            )
