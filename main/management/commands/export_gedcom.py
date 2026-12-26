import os

from django.core.management.base import BaseCommand, CommandParser

from main.gedcom_export import export_gedcom

from ._operator import administrator


def _private(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


class Command(BaseCommand):
    help = "Export the tree as a GEDCOM 5.5.1 file."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("path", help="A new file, or - for standard output.")
        parser.add_argument("--user", required=True, help="An administrator.")

    def handle(self, *args: object, **options: object) -> None:
        administrator(str(options["user"]))
        text, warnings = export_gedcom()
        for warning in warnings:
            self.stderr.write(f"Changed: {warning}")
        path = str(options["path"])
        if path == "-":
            self.stdout.write(text, ending="")
            return
        with open(path, "x", opener=_private) as file:
            file.write(text)
