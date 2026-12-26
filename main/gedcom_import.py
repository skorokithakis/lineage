"""Import a GEDCOM file, such as a Gramps export, into an empty tree."""

import re
from collections import Counter
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from .editing import edit
from .gedcom import (
    EVENT_TAGS,
    MONTHS,
    PARTNERSHIP_EVENT,
    PEDIGREES,
    SEPARATION_EVENT,
    SEXES,
    GedcomError,
    Node,
    parse,
)
from .models import LifeEvent, ParentChild, Partnership, Person, TreeRecord, User

# Events without a kind of their own, which are kept as named "other" events.
OTHER_EVENTS = {
    "ADOP": "Adoption",
    "CENS": "Census",
    "CHR": "Christening",
    "CONF": "Confirmation",
    "CREM": "Cremation",
    "EDUC": "Education",
    "EMIG": "Emigration",
    "GRAD": "Graduation",
    "IMMI": "Immigration",
    "NATU": "Naturalisation",
    "RETI": "Retirement",
}

# Bookkeeping of the program that wrote the file, not family data.
IGNORED_TAGS = {"CHAN", "RIN", "SUBM", "_UID"}
IGNORED_RECORDS = {"HEAD", "SUBM", "SUBN", "TRLR"}

_DATE = re.compile(r"(?:(\d{1,2}) )?(?:([A-Z]{3}) )?(\d{1,4})")
_DATE_WITHOUT_YEAR = re.compile(r"\((\d{1,2}) ([A-Z]{3})\)")

Date = tuple[int | None, int | None, int | None]
NO_DATE: Date = (None, None, None)


@dataclass
class Report:
    """What happened to a file. Only line numbers and IDs, never names."""

    errors: list[str] = field(default_factory=list)
    # Data that would be dropped, which the operator has to accept.
    losses: list[str] = field(default_factory=list)
    # Data that is kept in another form.
    notices: list[str] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)
    imported: bool = False


@dataclass
class Plan:
    people: dict[str, Person] = field(default_factory=dict)
    # Each record with the place in the file that it came from.
    events: list[tuple[str, LifeEvent]] = field(default_factory=list)
    partnerships: list[tuple[str, Partnership]] = field(default_factory=list)
    links: list[tuple[str, ParentChild]] = field(default_factory=list)


@dataclass
class Family:
    node: Node
    parents: dict[str, str]
    children: list[str]
    # The claimed relationships of each (child, "HUSB" or "WIFE").
    claims: dict[tuple[str, str], set[str]] = field(default_factory=dict)


class _Rollback(Exception):
    pass


def import_gedcom(
    data: bytes, user: User, *, accept_losses: bool = False, dry_run: bool = False
) -> Report:
    """Import everything or nothing, as one undoable change."""
    report = Report()
    try:
        records = parse(data)
        gramps = _check_header(records[0])
    except GedcomError as error:
        report.errors.append(str(error))
        return report
    plan = _Reader(records, report, gramps=gramps).read()
    if report.errors:
        return report
    try:
        with edit(user) as editor:
            if Person.objects.exists():
                report.errors.append(
                    _("The tree already has people; import needs none.")
                )
                raise _Rollback

            def save(place: str, record: TreeRecord) -> None:
                try:
                    editor.save(record)
                except ValidationError as error:
                    report.errors.append(f"{place}: {' '.join(error.messages)}")

            for xref, person in plan.people.items():
                save(xref, person)
            # Later records refer to people, so they cannot be checked without them.
            if report.errors:
                raise _Rollback
            for records_of_a_kind in (plan.events, plan.partnerships, plan.links):
                for place, record in records_of_a_kind:
                    save(place, record)
            if report.errors or dry_run or (report.losses and not accept_losses):
                raise _Rollback
            report.imported = True
    except _Rollback:
        pass
    return report


def _check_header(header: Node) -> bool:
    gedcom = header.take("GEDC")
    if gedcom is None or not gedcom.take_value("VERS").startswith("5.5"):
        raise GedcomError(_("Only GEDCOM 5.5 and 5.5.1 are supported."))
    if header.take_value("CHAR").upper() not in ("UTF-8", "UTF8", "ASCII"):
        raise GedcomError(_("Only UTF-8 files are supported."))
    # Gramps omits marriage events for families it treats as married, so its
    # exports need co-parents to get an inferred marriage. Other exporters can
    # write unrelated co-parents, so their families stay as they are.
    return header.take_value("SOUR").strip() == "Gramps"


class _Reader:
    def __init__(self, records: list[Node], report: Report, *, gramps: bool) -> None:
        self.records = records
        self.report = report
        self.gramps = gramps
        self.plan = Plan()
        self.individuals: dict[str, Node] = {}
        self.families: dict[str, Family] = {}
        self.inferred_marriages = 0

    def read(self) -> Plan:
        self._index()
        for xref, node in self.individuals.items():
            self._person(xref, node)
        for xref, family in self.families.items():
            self._members(xref, family)
        for xref, node in self.individuals.items():
            self._family_links(xref, node)
        links: dict[tuple[str, str], tuple[str, str]] = {}
        for xref, family in self.families.items():
            self._parent_links(xref, family, links)
            self._partnership(xref, family)
        for (parent, child), (kind, place) in links.items():
            link = ParentChild(
                parent=self.plan.people[parent],
                child=self.plan.people[child],
                kind=kind,
            )
            self.plan.links.append((place, link))
        self._unused()
        if self.inferred_marriages:
            self.report.notices.append(
                ngettext(
                    "%(count)s family with no marriage or partnership in this "
                    "Gramps export was inferred to be an undated marriage.",
                    "%(count)s families with no marriage or partnership in this "
                    "Gramps export were inferred to be undated marriages.",
                    self.inferred_marriages,
                )
                % {"count": self.inferred_marriages}
            )
        self.report.counts.update(
            people=len(self.plan.people),
            events=len(self.plan.events),
            partnerships=len(self.plan.partnerships),
            parent_links=len(self.plan.links),
        )
        return self.plan

    def _index(self) -> None:
        seen: set[str] = set()
        for node in self.records:
            if node.xref is not None:
                if node.xref in seen:
                    self.report.errors.append(
                        _("Line %(line)s: %(xref)s is defined twice.")
                        % {"line": node.line, "xref": node.xref}
                    )
                    continue
                seen.add(node.xref)
            if node.tag in IGNORED_RECORDS:
                node.used = True
            elif node.tag in ("INDI", "FAM"):
                node.used = True
                if node.xref is None:
                    self.report.errors.append(
                        _("Line %(line)s: record without ID.") % {"line": node.line}
                    )
                elif node.tag == "INDI":
                    self.individuals[node.xref] = node
                else:
                    self.families[node.xref] = Family(node, {}, [])

    def _person(self, xref: str, node: Node) -> None:
        person = Person()
        name = node.take("NAME")
        if name is not None:
            person.given_name, person.surname = self._name(xref, name)
        sexes = [sex.value.strip() for sex in node.take_all("SEX")]
        if len(sexes) > 1 or any(sex not in (*SEXES, "U", "") for sex in sexes):
            self.report.errors.append(
                _("%(xref)s: the sex is invalid or repeated.") % {"xref": xref}
            )
        elif sexes:
            person.sex = SEXES.get(sexes[0], "")
        self.plan.people[xref] = person
        for child in node.children:
            if child.tag in EVENT_TAGS or child.tag in OTHER_EVENTS:
                child.used = True
                self._event(xref, person, child)

    def _name(self, xref: str, node: Node) -> tuple[str, str]:
        match = re.fullmatch(r"([^/]*)(?:/([^/]*)/?(.*))?", node.value)
        if match is None:
            self.report.errors.append(
                _("%(xref)s: the name is malformed.") % {"xref": xref}
            )
            return "", ""
        given, surname, suffix = ((part or "").strip() for part in match.groups())
        if not node.value.strip():
            given = node.take_value("GIVN").strip()
            surname = node.take_value("SURN").strip()
        # These repeat parts of the name line; a different one stays unused.
        for piece in node.children:
            text = piece.value.strip()
            if (
                (piece.tag == "GIVN" and text == given)
                or (piece.tag in ("SPFX", "SURN") and text in surname)
                or (piece.tag == "TYPE" and text.lower() == "birth")
            ):
                piece.used = True
        if suffix:
            self.report.losses.append(
                _("%(xref)s: the name suffix is not kept.") % {"xref": xref}
            )
        return given, surname

    def _event(self, xref: str, person: Person, node: Node) -> None:
        kind = EVENT_TAGS.get(node.tag, LifeEvent.Kind.OTHER)
        value = "" if node.value == "Y" else node.value
        details = [value, node.take_value("TYPE")]
        place = node.take_value("PLAC")
        raw_date = node.take_value("DATE")
        # A bare adoption of this kind only marks a parent link, read separately.
        marks_link = node.tag == "ADOP" and any(c.tag == "FAMC" for c in node.children)
        if marks_link and not any((*details, place, raw_date)):
            return
        date, exact = _parse_date(raw_date)
        if not exact:
            self.report.notices.append(
                _(
                    "%(xref)s, line %(line)s: the date is not exact, so it is kept "
                    "as written and the date fields are left empty."
                )
                % {"xref": xref, "line": node.line}
            )
        label = OTHER_EVENTS.get(node.tag, "")
        description = "; ".join(part for part in (label, *details) if part)
        event = LifeEvent(
            person=person,
            kind=kind,
            description=description,
            place=place,
            year=date[0],
            month=date[1],
            day=date[2],
            date_text="" if exact else raw_date.strip(),
        )
        self.plan.events.append((f"{xref}, line {node.line}", event))

    def _members(self, xref: str, family: Family) -> None:
        for role in ("HUSB", "WIFE"):
            pointers = [node.value for node in family.node.take_all(role)]
            if len(pointers) > 1:
                self.report.errors.append(
                    _("%(xref)s: more than one %(role)s.")
                    % {"xref": xref, "role": role}
                )
            elif pointers:
                family.parents[role] = pointers[0]
        for node in family.node.take_all("CHIL"):
            if node.value in family.children:
                self.report.errors.append(
                    _("%(xref)s: a child is listed twice.") % {"xref": xref}
                )
                continue
            family.children.append(node.value)
            for tag, role in (("_FREL", "HUSB"), ("_MREL", "WIFE")):
                if relation := node.take_value(tag):
                    self._claim(xref, family, node.value, role, relation)
            if adoption := node.take("ADOP"):
                self._adopt(xref, family, node.value, adoption.value)
        for pointer in (*family.parents.values(), *family.children):
            if pointer not in self.individuals:
                self.report.errors.append(
                    _("%(xref)s: %(pointer)s does not exist.")
                    % {"xref": xref, "pointer": pointer}
                )
        if len(set(family.parents.values())) < len(family.parents):
            self.report.errors.append(
                _("%(xref)s: one person is both parents.") % {"xref": xref}
            )

    def _family_links(self, xref: str, node: Node) -> None:
        """Check that a person's families agree with the families' members."""
        as_child: set[str] = set()
        for link in node.take_all("FAMC"):
            family = self.families.get(link.value)
            if family is None or xref not in family.children:
                self.report.errors.append(
                    _("%(xref)s: %(family)s does not list them as a child.")
                    % {"xref": xref, "family": link.value}
                )
                continue
            as_child.add(link.value)
            for tag, role in (("PEDI", None), ("_FREL", "HUSB"), ("_MREL", "WIFE")):
                if relation := link.take_value(tag):
                    self._claim(link.value, family, xref, role, relation)
        as_parent: set[str] = set()
        for link in node.take_all("FAMS"):
            family = self.families.get(link.value)
            if family is None or xref not in family.parents.values():
                self.report.errors.append(
                    _("%(xref)s: %(family)s does not list them as a parent.")
                    % {"xref": xref, "family": link.value}
                )
                continue
            as_parent.add(link.value)
        for family_xref, family in self.families.items():
            if (xref in family.children and family_xref not in as_child) or (
                xref in family.parents.values() and family_xref not in as_parent
            ):
                self.report.errors.append(
                    _("%(family)s lists %(person)s, who does not refer back to it.")
                    % {"family": family_xref, "person": xref}
                )
        for adoption in node.take_all("ADOP"):
            for link in adoption.take_all("FAMC"):
                family = self.families.get(link.value)
                if family is None or xref not in family.children:
                    self.report.errors.append(
                        _("%(xref)s: adopted into a family that does not list them.")
                        % {"xref": xref}
                    )
                    continue
                self._adopt(link.value, family, xref, link.take_value("ADOP"))

    def _adopt(self, xref: str, family: Family, child: str, by: str) -> None:
        if by in ("HUSB", "WIFE", "BOTH"):
            self._claim(xref, family, child, by, "adopted")
        elif by in ("", "Y"):
            self._claim(xref, family, child, None, "adopted")
        else:
            self.report.errors.append(
                _("%(xref)s: unknown adopting parent.") % {"xref": xref}
            )

    def _claim(
        self,
        xref: str,
        family: Family,
        child: str,
        role: str | None,
        relation: str,
    ) -> None:
        """Note a relationship to "HUSB", "WIFE", "BOTH", or whoever is there."""
        relation = relation.strip().lower()
        named = ["HUSB", "WIFE"] if role in (None, "BOTH") else [role]
        present = [name for name in named if name in family.parents]
        # An adoption by a parent who is not there would otherwise vanish.
        if relation == "adopted" and (
            not present or (role is not None and present != named)
        ):
            self.report.errors.append(
                _(
                    "%(xref)s: %(child)s is adopted by a parent that the family "
                    "does not have."
                )
                % {"xref": xref, "child": child}
            )
        for name in present:
            family.claims.setdefault((child, name), set()).add(relation)

    def _parent_links(
        self,
        xref: str,
        family: Family,
        links: dict[tuple[str, str], tuple[str, str]],
    ) -> None:
        for child in family.children:
            for role, parent in family.parents.items():
                claims = family.claims.get((child, role), {"birth"})
                kinds = {PEDIGREES.get(claim, claim) for claim in claims}
                if len(kinds) > 1:
                    self.report.errors.append(
                        _("%(xref)s: contradicting relationships for %(child)s.")
                        % {"xref": xref, "child": child}
                    )
                    continue
                kind = kinds.pop()
                if kind not in ParentChild.Kind.values:
                    self.report.losses.append(
                        _(
                            "%(xref)s: the %(kind)s link from %(parent)s to "
                            "%(child)s is not supported."
                        )
                        % {
                            "xref": xref,
                            "kind": kind,
                            "parent": parent,
                            "child": child,
                        }
                    )
                    continue
                if parent not in self.plan.people or child not in self.plan.people:
                    continue
                previous = links.setdefault((parent, child), (str(kind), xref))
                if previous[0] != kind:
                    self.report.errors.append(
                        _(
                            "%(xref)s: %(parent)s is both biological and adoptive "
                            "parent of %(child)s."
                        )
                        % {"xref": xref, "parent": parent, "child": child}
                    )

    def _partnership(self, xref: str, family: Family) -> None:
        """Record a union only if the file says there was one, not for co-parents."""
        if len(family.parents) != 2:
            return
        marriage = family.node.take("MARR")
        divorce = family.node.take("DIV")
        separation = None if divorce else _take_event(family.node, SEPARATION_EVENT)
        inferred = False
        if marriage or divorce:
            kind = Partnership.Kind.MARRIAGE
            start, end = marriage, divorce or separation
        else:
            start = _take_event(family.node, PARTNERSHIP_EVENT)
            kind, end = Partnership.Kind.PARTNERSHIP, separation
            if start is None and end is None:
                if self.gramps:
                    kind = Partnership.Kind.MARRIAGE
                    inferred = True
                else:
                    message = _(
                        "%(xref)s: it does not say whether the two were married or "
                        "partners, so no partnership is recorded."
                    ) % {"xref": xref}
                    # Without children, nothing else would connect the two.
                    if family.children:
                        self.report.notices.append(message)
                    else:
                        self.report.losses.append(message)
                    return
        start_date = self._union_date(xref, start)
        end_date = self._union_date(xref, end)
        if end is not None and end_date == NO_DATE:
            self.report.losses.append(
                _("%(xref)s: that the union ended cannot be kept without a date.")
                % {"xref": xref}
            )
        first, second = (
            self.plan.people.get(family.parents[role]) for role in ("HUSB", "WIFE")
        )
        if first is None or second is None:
            return
        partnership = Partnership(
            first_partner=first,
            second_partner=second,
            kind=kind,
            start_year=start_date[0],
            start_month=start_date[1],
            start_day=start_date[2],
            end_year=end_date[0],
            end_month=end_date[1],
            end_day=end_date[2],
        )
        self.plan.partnerships.append((xref, partnership))
        if inferred:
            self.inferred_marriages += 1

    def _union_date(self, xref: str, node: Node | None) -> Date:
        if node is None:
            return NO_DATE
        date, exact = _parse_date(node.take_value("DATE"))
        if not exact:
            self.report.losses.append(
                _(
                    "%(xref)s, line %(line)s: a union date that is not exact cannot "
                    "be stored, so it is dropped."
                )
                % {"xref": xref, "line": node.line}
            )
        return date

    def _unused(self) -> None:
        found: dict[str, list[int]] = {}

        def walk(node: Node, path: str) -> None:
            if node.tag in IGNORED_TAGS:
                return
            path = f"{path}.{node.tag}" if path else node.tag
            if not node.used:
                found.setdefault(path, []).append(node.line)
                return
            if node.tag not in IGNORED_RECORDS:
                for child in node.children:
                    walk(child, path)

        for record in self.records:
            walk(record, "")
        for path, lines in found.items():
            self.report.losses.append(
                _(
                    "%(path)s is not supported: %(count)s time(s), first at line "
                    "%(line)s."
                )
                % {"path": path, "count": len(lines), "line": lines[0]}
            )


def _take_event(family: Node, name: str) -> Node | None:
    for node in family.children:
        if node.tag == "EVEN" and any(
            child.tag == "TYPE" and child.value == name for child in node.children
        ):
            node.used = True
            node.take("TYPE")
            return node
    return None


def _parse_date(text: str) -> tuple[Date, bool]:
    """Return the date and True, or no date and False if the text is not exact."""
    text = text.strip().upper().removeprefix("@#DGREGORIAN@ ")
    if not text:
        return NO_DATE, True
    if match := _DATE_WITHOUT_YEAR.fullmatch(text):
        day, month, year = match[1], match[2], None
    elif match := _DATE.fullmatch(text):
        day, month, year = match.groups()
    else:
        return NO_DATE, False
    if month is not None and month not in MONTHS:
        return NO_DATE, False
    return (
        None if year is None else int(year),
        None if month is None else MONTHS.index(month) + 1,
        None if day is None else int(day),
    ), True
