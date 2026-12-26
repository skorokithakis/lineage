"""Write the tree as GEDCOM 5.5.1, in the dialect that Gramps reads."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import batched, combinations

from django.db import transaction

from .gedcom import (
    DESCRIBED_ON_THE_EVENT_LINE,
    EVENT_TAGS,
    MONTHS,
    PARTNERSHIP_EVENT,
    SEPARATION_EVENT,
    SEXES,
)
from .models import LifeEvent, ParentChild, Partnership, Person, TreeLock


@dataclass
class Family:
    husband: str | None
    wife: str | None
    partnership: Partnership | None = None
    # Child ID to the kind of link from each of the two parents.
    children: dict[str, dict[str, str]] = field(default_factory=dict)

    @property
    def parents(self) -> list[tuple[str, str]]:
        slots = (("HUSB", self.husband), ("WIFE", self.wife))
        return [(role, person) for role, person in slots if person is not None]


def export_gedcom() -> tuple[str, list[str]]:
    """Return the file, and what could not be written as it is."""
    with transaction.atomic():
        # Edits write this row first, so they wait and the export is consistent.
        TreeLock.objects.select_for_update().get(pk=1)
        people = {person.pk: person for person in Person.objects.order_by("pk")}
        events = list(LifeEvent.objects.order_by("person_id", "pk"))
        partnerships = list(
            Partnership.objects.order_by("start_year", "start_month", "start_day", "pk")
        )
        links = list(ParentChild.objects.order_by("child_id", "parent_id"))
    return _Writer(people, events, partnerships, links).write()


class _Writer:
    def __init__(
        self,
        people: dict[str, Person],
        events: list[LifeEvent],
        partnerships: list[Partnership],
        links: list[ParentChild],
    ) -> None:
        self.people = people
        self.events = events
        self.partnerships = partnerships
        self.links = links
        self.lines: list[str] = []
        self.warnings: list[str] = []
        self.xrefs = {pk: f"@I{number}@" for number, pk in enumerate(people, 1)}

    def line(self, level: int, tag: str, value: str = "") -> None:
        first, *rest = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        for depth, name, text in [
            (level, tag, first),
            *((level + 1, "CONT", part) for part in rest),
        ]:
            pointer = text.startswith("@") and text.endswith("@")
            # Only our own pointers, and GEDCOM's calendar escapes such as
            # "@#DJULIAN@", may go out with a single "@".
            if not (
                (pointer and name in ("HUSB", "WIFE", "CHIL", "FAMC", "FAMS"))
                or (name == "DATE" and "@#D" in text)
            ):
                text = text.replace("@", "@@")
            self.lines.append(f"{depth} {name} {text}" if text else f"{depth} {name}")

    def write(self) -> tuple[str, list[str]]:
        families = self._families()
        self.lines = [
            "0 HEAD",
            "1 SOUR Lineage",
            "1 SUBM @SUBM@",
            "1 GEDC",
            "2 VERS 5.5.1",
            "2 FORM LINEAGE-LINKED",
            "1 CHAR UTF-8",
            "0 @SUBM@ SUBM",
            "1 NAME Lineage",
        ]
        events: dict[str, list[LifeEvent]] = {}
        for event in self.events:
            events.setdefault(event.person_id, []).append(event)
        for pk, person in self.people.items():
            self._person(person, events.get(pk, []), families)
        for number, family in enumerate(families, 1):
            self._family(number, family)
        self.lines.append("0 TRLR")
        return "\n".join(self.lines) + "\n", self.warnings

    def _families(self) -> list[Family]:
        """Group parents and children into GEDCOM's two-parent families."""
        families: list[Family] = []
        by_parents: dict[frozenset[str], Family] = {}

        def family_of(*parents: str, partnership: Partnership | None = None) -> Family:
            sexes = [self.people[parent].sex for parent in parents]
            slots: list[str | None] = [*parents, None][:2]
            if sexes[0] == Person.Sex.FEMALE or sexes[1:] == [Person.Sex.MALE]:
                slots.reverse()
            family = Family(slots[0], slots[1], partnership)
            families.append(family)
            by_parents.setdefault(frozenset(parents), family)
            return family

        for partnership in self.partnerships:
            family_of(
                partnership.first_partner_id,
                partnership.second_partner_id,
                partnership=partnership,
            )
        parents_of: dict[str, dict[str, str]] = {}
        for link in self.links:
            parents_of.setdefault(link.child_id, {})[link.parent_id] = link.kind
        for child, parents in parents_of.items():
            remaining = dict(parents)
            # Partners raise a child together, even if only one adopted it.
            for pair in sorted(
                combinations(parents, 2),
                key=lambda pair: parents[pair[0]] != parents[pair[1]],
            ):
                key = frozenset(pair)
                if set(pair) <= remaining.keys() and key in by_parents:
                    by_parents[key].children[child] = {
                        parent: remaining.pop(parent) for parent in pair
                    }
            for kind in ParentChild.Kind.values:
                alike = [parent for parent, k in remaining.items() if k == kind]
                for group in batched(alike, 2):
                    family = by_parents.get(frozenset(group)) or family_of(*group)
                    family.children[child] = {parent: kind for parent in group}
        return families

    def _person(
        self, person: Person, events: list[LifeEvent], families: list[Family]
    ) -> None:
        xref = self.xrefs[person.pk]
        self.lines.append(f"0 {xref} INDI")
        given, surname = person.given_name, person.surname
        if "/" in given or "/" in surname:
            self.warnings.append(f"{xref}: '/' in a name is written as '?'.")
            given, surname = given.replace("/", "?"), surname.replace("/", "?")
        self.line(1, "NAME", f"{given} /{surname}/")
        for code, sex in SEXES.items():
            if person.sex == sex:
                self.line(1, "SEX", code)
        tags = {kind: tag for tag, kind in EVENT_TAGS.items()}
        for event in events:
            self._event(tags[event.kind], event)
        for number, family in enumerate(families, 1):
            if person.pk in (family.husband, family.wife):
                self.line(1, "FAMS", f"@F{number}@")
            if person.pk in family.children:
                self._child_link(number, family, family.children[person.pk])

    def _child_link(self, number: int, family: Family, kinds: dict[str, str]) -> None:
        words = {
            role: ("Adopted" if kinds[parent] == ParentChild.Kind.ADOPTIVE else "birth")
            for role, parent in family.parents
        }
        self.line(1, "FAMC", f"@F{number}@")
        if len(set(words.values())) == 1:
            self.line(2, "PEDI", next(iter(words.values())).lower())
        else:
            self.line(2, "_FREL", words["HUSB"])
            self.line(2, "_MREL", words["WIFE"])
        adopting = [role for role, word in words.items() if word == "Adopted"]
        if adopting:
            self.line(1, "ADOP", "Y")
            self.line(2, "FAMC", f"@F{number}@")
            self.line(3, "ADOP", "BOTH" if len(adopting) == 2 else adopting[0])

    def _event(self, tag: str, event: LifeEvent) -> None:
        date = _format_date(event.year, event.month, event.day)
        date = date or event.date_text
        inline = event.description if tag in DESCRIBED_ON_THE_EVENT_LINE else ""
        kind = "" if inline else event.description
        if not inline and tag != "EVEN" and not (date or event.place or kind):
            inline = "Y"
        self.line(1, tag, inline)
        if kind:
            self.line(2, "TYPE", kind)
        if date:
            self.line(2, "DATE", date)
        if event.place:
            self.line(2, "PLAC", event.place)

    def _family(self, number: int, family: Family) -> None:
        self.lines.append(f"0 @F{number}@ FAM")
        for role, person in family.parents:
            self.line(1, role, self.xrefs[person])
        partnership = family.partnership
        if partnership is not None:
            for tag, name, date in self._union_events(partnership):
                self.line(1, tag, "Y" if tag != "EVEN" and not date else "")
                if name:
                    self.line(2, "TYPE", name)
                if date:
                    self.line(2, "DATE", date)
        for child in family.children:
            self.line(1, "CHIL", self.xrefs[child])

    @staticmethod
    def _union_events(partnership: Partnership) -> Iterator[tuple[str, str, str]]:
        married = partnership.kind == Partnership.Kind.MARRIAGE
        start = _format_date(
            partnership.start_year, partnership.start_month, partnership.start_day
        )
        end = _format_date(
            partnership.end_year, partnership.end_month, partnership.end_day
        )
        if married:
            yield "MARR", "", start
        else:
            yield "EVEN", PARTNERSHIP_EVENT, start
        if end:
            yield ("DIV", "", end) if married else ("EVEN", SEPARATION_EVENT, end)


def _format_date(year: int | None, month: int | None, day: int | None) -> str:
    parts = [
        "" if day is None else str(day),
        "" if month is None else MONTHS[month - 1],
        "" if year is None else str(year),
    ]
    text = " ".join(part for part in parts if part)
    # GEDCOM has no date without a year, so Gramps writes it as a phrase.
    return f"({text})" if year is None and text else text
