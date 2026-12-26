"""The parts of GEDCOM 5.5.1 syntax that reading and writing share."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from django.utils.translation import gettext as _

from .models import LifeEvent, ParentChild, Person

MONTHS = (
    "JAN",
    "FEB",
    "MAR",
    "APR",
    "MAY",
    "JUN",
    "JUL",
    "AUG",
    "SEP",
    "OCT",
    "NOV",
    "DEC",
)

SEXES = {"M": Person.Sex.MALE, "F": Person.Sex.FEMALE, "X": Person.Sex.OTHER}

EVENT_TAGS = {
    "BIRT": LifeEvent.Kind.BIRTH,
    "BAPM": LifeEvent.Kind.BAPTISM,
    "RESI": LifeEvent.Kind.RESIDENCE,
    "OCCU": LifeEvent.Kind.OCCUPATION,
    "DEAT": LifeEvent.Kind.DEATH,
    "BURI": LifeEvent.Kind.BURIAL,
    "EVEN": LifeEvent.Kind.OTHER,
}

# GEDCOM puts the description of these on the event line itself.
DESCRIBED_ON_THE_EVENT_LINE = {"OCCU", "RESI"}

# Family events that record a union without marriage. Gramps keeps them as
# custom events, so they survive a passage through it.
PARTNERSHIP_EVENT = "Partnership"
SEPARATION_EVENT = "Separation"

PEDIGREES = {
    "birth": ParentChild.Kind.BIOLOGICAL,
    "natural": ParentChild.Kind.BIOLOGICAL,
    "adopted": ParentChild.Kind.ADOPTIVE,
}

_POINTER = re.compile(r"@[^@]+@")
_LINE = re.compile(r"[ \t]*(\d{1,2}) (?:(@[^@]+@) )?([A-Za-z0-9_]+)(?: (.*))?")


class GedcomError(Exception):
    """The file cannot be read as GEDCOM."""


@dataclass
class Node:
    tag: str
    value: str
    line: int
    xref: str | None = None
    children: list[Node] = field(default_factory=list)
    # Set once the importer has dealt with a line, so that nothing is lost silently.
    used: bool = False

    def take_all(self, tag: str) -> Iterator[Node]:
        for child in self.children:
            if child.tag == tag:
                child.used = True
                yield child

    def take(self, tag: str) -> Node | None:
        """Use the first child with this tag; any others stay unused."""
        for child in self.children:
            if child.tag == tag:
                child.used = True
                return child
        return None

    def take_value(self, tag: str) -> str:
        child = self.take(tag)
        return "" if child is None else child.value


def parse(data: bytes) -> list[Node]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise GedcomError(_("The file is not UTF-8.")) from error
    records: list[Node] = []
    stack: list[Node] = []
    # Not `splitlines`, which also splits on characters that may be inside a name.
    for number, line in enumerate(re.split("\r\n|\r|\n", text), start=1):
        if not line.strip():
            continue
        match = _LINE.fullmatch(line)
        if match is None:
            raise GedcomError(
                _("Line %(line)s is not a GEDCOM line.") % {"line": number}
            )
        level, xref, tag, value = match.groups()
        depth = int(level)
        value = value or ""
        if depth > len(stack):
            raise GedcomError(_("Line %(line)s skips a level.") % {"line": number})
        del stack[depth:]
        if tag in ("CONC", "CONT"):
            if not stack:
                raise GedcomError(
                    _("Line %(line)s continues nothing.") % {"line": number}
                )
            stack[-1].value += value if tag == "CONC" else f"\n{value}"
            continue
        node = Node(tag, value, number, xref)
        (stack[-1].children if stack else records).append(node)
        stack.append(node)
    if not records or records[0].tag != "HEAD" or records[-1].tag != "TRLR":
        raise GedcomError(
            _("The file is incomplete: it needs HEAD first and TRLR last.")
        )
    for record in records:
        _unescape(record)
    return records


def _unescape(node: Node) -> None:
    # Only after joining continuation lines, which may split an escaped "@@".
    if not _POINTER.fullmatch(node.value):
        node.value = node.value.replace("@@", "@")
    for child in node.children:
        _unescape(child)
