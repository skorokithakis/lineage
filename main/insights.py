"""Data for ancestry, relationship and timeline views."""

import math
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date
from typing import Any

from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _

from .models import LifeEvent, ParentChild, Partnership, Person


def format_partial_date(year: int | None, month: int | None, day: int | None) -> str:
    if year is None and month is None and day is None:
        return ""
    if month is None:
        assert year is not None
        return formats.date_format(date(year, 1, 1), "Y")
    if year is None:
        if day is None:
            return formats.date_format(date(2000, month, 1), "F")
        return formats.date_format(date(2000, month, day), "j F")
    if day is None:
        return formats.date_format(date(year, month, 1), "F Y")
    return formats.date_format(date(year, month, day), "j F Y")


def compact_date(year: int | None, month: int | None, day: int | None) -> str:
    if year is not None:
        return str(year)
    return format_partial_date(year, month, day)


def life_span_labels(people: list[Person]) -> dict[str, str]:
    if not people:
        return {}
    birth_dates: dict[str, tuple[int | None, int | None, int | None]] = {}
    death_dates: dict[str, tuple[int | None, int | None, int | None]] = {}
    events = LifeEvent.objects.filter(
        person_id__in=[person.pk for person in people],
        kind__in=(LifeEvent.Kind.BIRTH, LifeEvent.Kind.DEATH),
    ).values_list("person_id", "kind", "year", "month", "day")
    for person_id, kind, year, month, day in events:
        if kind == LifeEvent.Kind.BIRTH:
            birth_dates[person_id] = (year, month, day)
        else:
            death_dates[person_id] = (year, month, day)
    labels: dict[str, str] = {}
    for person in people:
        birth = compact_date(*birth_dates.get(person.pk, (None, None, None)))
        death = compact_date(*death_dates.get(person.pk, (None, None, None)))
        labels[person.pk] = " – ".join(part for part in (birth, death) if part)
    return labels


def person_option_labels(people: list[Person]) -> dict[str, str]:
    spans = life_span_labels(people)
    return {
        person.pk: (
            f"{person.sort_name} ({spans[person.pk]})"
            if spans.get(person.pk)
            else person.sort_name
        )
        for person in people
    }


def _sex_rank(sex: str) -> int:
    if sex == Person.Sex.MALE:
        return 0
    if sex == Person.Sex.FEMALE:
        return 1
    if sex == Person.Sex.OTHER:
        return 2
    return 3


@dataclass
class FamilyGraph:
    people: dict[str, Person]
    parents: dict[str, list[tuple[Person, str]]]
    children: dict[str, list[tuple[Person, str]]]
    partners: dict[str, list[tuple[Person, str]]]
    partnerships: list[tuple[Person, Person, str]]
    births: dict[str, tuple[int | None, int | None, int | None]]
    deaths: dict[str, tuple[int | None, int | None, int | None]]

    def dates(self, person_id: str, compact: bool = True) -> str:
        formatter = compact_date if compact else format_partial_date
        birth = formatter(*self.births.get(person_id, (None, None, None)))
        death = formatter(*self.deaths.get(person_id, (None, None, None)))
        return " – ".join(part for part in (birth, death) if part)

    def ordered_parents(self, child_id: str) -> list[Person]:
        links = self.parents.get(child_id, [])

        def sort_key(item: tuple[Person, str]) -> tuple[int, int, str]:
            parent, kind = item
            return (
                0 if kind == ParentChild.Kind.BIOLOGICAL else 1,
                _sex_rank(parent.sex),
                parent.pk,
            )

        return [parent for parent, _kind in sorted(links, key=sort_key)]

    def descendants(self, root_id: str) -> set[str]:
        found = {root_id}
        pending = [root_id]
        while pending:
            current = pending.pop()
            for child, _kind in self.children.get(current, []):
                if child.pk not in found:
                    found.add(child.pk)
                    pending.append(child.pk)
        return found


def load_family_graph() -> FamilyGraph:
    people = {person.pk: person for person in Person.objects.all()}
    parents: dict[str, list[tuple[Person, str]]] = defaultdict(list)
    children: dict[str, list[tuple[Person, str]]] = defaultdict(list)
    for link in ParentChild.objects.select_related("parent", "child").order_by("id"):
        if link.parent_id not in people or link.child_id not in people:
            continue
        parent = people[link.parent_id]
        child = people[link.child_id]
        parents[link.child_id].append((parent, link.kind))
        children[link.parent_id].append((child, link.kind))

    partners: dict[str, list[tuple[Person, str]]] = defaultdict(list)
    partnerships: list[tuple[Person, Person, str]] = []
    queryset = Partnership.objects.select_related(
        "first_partner", "second_partner"
    ).order_by("start_year", "start_month", "start_day", "id")
    for partnership in queryset:
        if (
            partnership.first_partner_id not in people
            or partnership.second_partner_id not in people
        ):
            continue
        first = people[partnership.first_partner_id]
        second = people[partnership.second_partner_id]
        partners[first.pk].append((second, partnership.kind))
        partners[second.pk].append((first, partnership.kind))
        partnerships.append((first, second, partnership.kind))

    births: dict[str, tuple[int | None, int | None, int | None]] = {}
    deaths: dict[str, tuple[int | None, int | None, int | None]] = {}
    events = LifeEvent.objects.filter(
        kind__in=(LifeEvent.Kind.BIRTH, LifeEvent.Kind.DEATH)
    ).values_list("person_id", "kind", "year", "month", "day")
    for person_id, kind, year, month, day in events:
        if kind == LifeEvent.Kind.BIRTH:
            births[person_id] = (year, month, day)
        else:
            deaths[person_id] = (year, month, day)

    return FamilyGraph(
        people=people,
        parents=dict(parents),
        children=dict(children),
        partners=dict(partners),
        partnerships=partnerships,
        births=births,
        deaths=deaths,
    )


TERM_MESSAGES: dict[str, tuple[str, str, str]] = {
    "parent": ("the father", "the mother", "the parent"),
    "grandparent": ("the grandfather", "the grandmother", "the grandparent"),
    "great_grandparent": (
        "the great-grandfather",
        "the great-grandmother",
        "the great-grandparent",
    ),
    "great_great_grandparent": (
        "the great-great-grandfather",
        "the great-great-grandmother",
        "the great-great-grandparent",
    ),
    "ancestor": ("the ancestor", "the ancestor", "the ancestor"),
    "child": ("the son", "the daughter", "the child"),
    "grandchild": ("the grandson", "the granddaughter", "the grandchild"),
    "great_grandchild": (
        "the great-grandson",
        "the great-granddaughter",
        "the great-grandchild",
    ),
    "great_great_grandchild": (
        "the great-great-grandson",
        "the great-great-granddaughter",
        "the great-great-grandchild",
    ),
    "descendant": ("the descendant", "the descendant", "the descendant"),
    "sibling": ("the brother", "the sister", "the sibling"),
    "aunt_uncle": ("the uncle", "the aunt", "the aunt or uncle"),
    "niece_nephew": ("the nephew", "the niece", "the nephew or niece"),
    "cousin": ("the cousin", "the cousin", "the cousin"),
    "spouse": ("the husband", "the wife", "the spouse"),
    "partner": ("the partner", "the partner", "the partner"),
    "co_parent": ("the co-parent", "the co-parent", "the co-parent"),
}


def kin_term(key: str, sex: str) -> str:
    male, female, neutral = TERM_MESSAGES[key]
    if sex == Person.Sex.MALE:
        message = male
    elif sex == Person.Sex.FEMALE:
        message = female
    else:
        message = neutral
    return _(message)


def _wrap_name(name: str, width: int, max_lines: int) -> list[str]:
    words = name.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: width - 1].rstrip() + "…"
    else:
        lines = [
            line if len(line) <= width else line[: width - 1].rstrip() + "…"
            for line in lines
        ]
    return lines or [""]


def _sector_path(
    center_x: float,
    center_y: float,
    inner: float,
    outer: float,
    start_angle: float,
    end_angle: float,
) -> str:
    gap = 0.8
    start = start_angle + gap / 2
    end = end_angle - gap / 2
    inner_radius = inner + 1
    outer_radius = outer - 1

    def point(radius: float, angle: float) -> tuple[float, float]:
        radians = math.radians(angle)
        return (
            center_x + radius * math.cos(radians),
            center_y + radius * math.sin(radians),
        )

    outer_start = point(outer_radius, start)
    outer_end = point(outer_radius, end)
    inner_end = point(inner_radius, end)
    inner_start = point(inner_radius, start)
    large_arc = 1 if end - start > 180 else 0
    return (
        f"M{outer_start[0]:.1f},{outer_start[1]:.1f} "
        f"A{outer_radius:.1f},{outer_radius:.1f} 0 {large_arc} 1 "
        f"{outer_end[0]:.1f},{outer_end[1]:.1f} "
        f"L{inner_end[0]:.1f},{inner_end[1]:.1f} "
        f"A{inner_radius:.1f},{inner_radius:.1f} 0 {large_arc} 0 "
        f"{inner_start[0]:.1f},{inner_start[1]:.1f} Z"
    )


def ancestor_fan(
    graph: FamilyGraph, person: Person, generations: int = 4
) -> dict[str, Any]:
    size = 820.0
    center_x = size / 2
    center_y = size / 2
    inner_radius = 62.0
    ring_width = 80.0
    level: dict[int, Person | None] = {0: person}
    role_keys = {
        1: "parent",
        2: "grandparent",
        3: "great_grandparent",
        4: "great_great_grandparent",
    }
    name_widths = {1: 10, 2: 20, 3: 18, 4: 15}
    sectors: list[dict[str, Any]] = []
    omitted_parents: set[str] = set()
    for depth in range(1, generations + 1):
        next_level: dict[int, Person | None] = {}
        previous_level = level
        count = 2**depth
        span = 360.0 / count
        for slot in range(count):
            parent_person = previous_level.get(slot // 2)
            parents = graph.ordered_parents(parent_person.pk) if parent_person else []
            if parent_person is not None and len(parents) > 2:
                omitted_parents.add(str(parent_person))
            ancestor = parents[slot % 2] if slot % 2 < len(parents) else None
            next_level[slot] = ancestor
            inner = inner_radius + (depth - 1) * ring_width
            outer = inner_radius + depth * ring_width
            start_angle = -90.0 + slot * span
            end_angle = start_angle + span
            sector: dict[str, Any] = {
                "depth": depth,
                "branch": 0 if slot < count // 2 else 1,
                "path": _sector_path(
                    center_x,
                    center_y,
                    inner,
                    outer,
                    start_angle,
                    end_angle,
                ),
                "empty": ancestor is None,
            }
            if ancestor is not None:
                middle_angle = start_angle + span / 2
                text_radius = (inner + outer) / 2
                x = center_x + text_radius * math.cos(math.radians(middle_angle))
                y = center_y + text_radius * math.sin(math.radians(middle_angle))
                name_lines = _wrap_name(str(ancestor), name_widths.get(depth, 12), 2)
                dates = graph.dates(ancestor.pk)
                line_height = 12.0 if depth <= 2 else 11.0
                total_lines = len(name_lines) + (1 if dates else 0)
                start_y = y - (total_lines - 1) * line_height / 2
                label_lines = [
                    {
                        "text": line,
                        "y": round(start_y + index * line_height, 1),
                    }
                    for index, line in enumerate(name_lines)
                ]
                date_y = (
                    round(start_y + len(name_lines) * line_height, 1) if dates else None
                )
                role_key = role_keys.get(depth, "ancestor")
                sector.update(
                    {
                        "person": ancestor,
                        "lines": label_lines,
                        "full_name": str(ancestor),
                        "dates": dates,
                        "date_y": date_y,
                        "x": round(x, 1),
                        "title": (f"{ancestor!s} — {kin_term(role_key, ancestor.sex)}"),
                        "url": reverse("main:person_ancestry", args=[ancestor.pk]),
                    }
                )
            sectors.append(sector)
        level = next_level
    center_name_lines = _wrap_name(str(person), 16, 2)
    center_dates = graph.dates(person.pk)
    total_lines = len(center_name_lines) + (1 if center_dates else 0)
    start_y = center_y - (total_lines - 1) * 6.5
    center_lines = [
        {"text": text, "y": round(start_y + index * 13.0, 1)}
        for index, text in enumerate(center_name_lines)
    ]
    center_date_y = (
        round(start_y + len(center_name_lines) * 13.0, 1) if center_dates else None
    )
    truncated = any(
        ancestor is not None and graph.parents.get(ancestor.pk)
        for ancestor in level.values()
    )
    return {
        "size": int(size),
        "center_x": center_x,
        "center_y": center_y,
        "center_radius": inner_radius,
        "center_lines": center_lines,
        "center_dates": center_dates,
        "center_date_y": center_date_y,
        "center_title": str(person),
        "center_url": reverse("main:person_detail", args=[person.pk]),
        "sectors": sectors,
        "truncated": truncated,
        "omitted_parents": sorted(omitted_parents),
    }


def _birth_sort_key(
    graph: FamilyGraph, person: Person
) -> tuple[bool, int, bool, int, bool, int, str]:
    year, month, day = graph.births.get(person.pk, (None, None, None))
    return (
        year is None,
        year or 0,
        month is None,
        month or 0,
        day is None,
        day or 0,
        str(person),
    )


def descendant_chart(
    graph: FamilyGraph, person: Person, generations: int = 5
) -> dict[str, Any]:
    truncated = False

    def build(current: Person, depth: int) -> dict[str, Any]:
        nonlocal truncated
        partner_names: list[str] = []
        seen_partners: set[str] = set()
        for partner, _kind in graph.partners.get(current.pk, []):
            if partner.pk not in seen_partners:
                seen_partners.add(partner.pk)
                partner_names.append(str(partner))
        children: list[Person] = []
        seen_children: set[str] = set()
        for child, _kind in graph.children.get(current.pk, []):
            if child.pk not in seen_children:
                seen_children.add(child.pk)
                children.append(child)
        children.sort(key=lambda child: _birth_sort_key(graph, child))
        node: dict[str, Any] = {
            "person": current,
            "name": str(current),
            "dates": graph.dates(current.pk),
            "partners_text": ", ".join(partner_names),
            "children": [],
            "url": reverse("main:person_ancestry", args=[current.pk]),
        }
        if children and depth >= generations:
            truncated = True
        else:
            node["children"] = [build(child, depth + 1) for child in children]
        return node

    return {"node": build(person, 0), "truncated": truncated}


@dataclass
class Relationship:
    found: bool
    same: bool
    description: str
    steps: list[dict[str, Any]]


def _relationship_key(
    pattern: str, edge_chain: list[tuple[str, str, str]]
) -> str | None:
    if pattern == "P":
        return "spouse" if edge_chain[-1][2] == Partnership.Kind.MARRIAGE else "partner"
    direct = {
        "UD": "sibling",
        "DU": "co_parent",
        "UUD": "aunt_uncle",
        "UDD": "niece_nephew",
        "UUDD": "cousin",
    }
    if pattern in direct:
        return direct[pattern]
    if pattern and set(pattern) == {"U"}:
        return {
            1: "parent",
            2: "grandparent",
            3: "great_grandparent",
            4: "great_great_grandparent",
        }.get(len(pattern), "ancestor")
    if pattern and set(pattern) == {"D"}:
        return {
            1: "child",
            2: "grandchild",
            3: "great_grandchild",
            4: "great_great_grandchild",
        }.get(len(pattern), "descendant")
    return None


def describe_relationship(
    graph: FamilyGraph, source: Person, target: Person
) -> Relationship:
    if source.pk == target.pk:
        description = _("%(target)s is the same person as %(source)s.") % {
            "target": str(target),
            "source": str(source),
        }
        return Relationship(
            found=True,
            same=True,
            description=description,
            steps=[
                {
                    "person": source,
                    "name": str(source),
                    "dates": graph.dates(source.pk),
                    "edge_label": "",
                    "url": reverse("main:person_detail", args=[source.pk]),
                }
            ],
        )

    adjacency: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for child_id, links in graph.parents.items():
        for parent, kind in links:
            adjacency[child_id].append((parent.pk, "up", kind))
            adjacency[parent.pk].append((child_id, "down", kind))
    for first, second, kind in graph.partnerships:
        adjacency[first.pk].append((second.pk, "partner", kind))
        adjacency[second.pk].append((first.pk, "partner", kind))

    previous: dict[str, tuple[str, str, str]] = {}
    queue: deque[str] = deque([source.pk])
    seen = {source.pk}
    while queue:
        current = queue.popleft()
        if current == target.pk:
            break
        for neighbor, direction, kind in adjacency.get(current, []):
            if neighbor not in seen:
                seen.add(neighbor)
                previous[neighbor] = (current, direction, kind)
                queue.append(neighbor)
    if target.pk not in seen:
        description = _(
            "No relationship was found between %(source)s and %(target)s."
        ) % {"source": str(source), "target": str(target)}
        return Relationship(found=False, same=False, description=description, steps=[])

    edge_chain: list[tuple[str, str, str]] = []
    current = target.pk
    while current != source.pk:
        from_id, direction, kind = previous[current]
        edge_chain.append((current, direction, kind))
        current = from_id
    edge_chain.reverse()
    directions = [
        "U" if direction == "up" else "D" if direction == "down" else "P"
        for _to_id, direction, _kind in edge_chain
    ]
    pattern = "".join(directions)
    relation_key = _relationship_key(pattern, edge_chain)
    if relation_key is None:
        description = _("%(target)s is related to %(source)s.") % {
            "target": str(target),
            "source": str(source),
        }
    else:
        description = _("%(target)s is %(relation)s of %(source)s.") % {
            "target": str(target),
            "relation": kin_term(relation_key, target.sex),
            "source": str(source),
        }

    path_ids = [source.pk] + [to_id for to_id, _direction, _kind in edge_chain]
    steps: list[dict[str, Any]] = []
    for index, person_id in enumerate(path_ids):
        step_person = graph.people[person_id]
        edge_label = ""
        if index < len(edge_chain):
            _to_id, direction, kind = edge_chain[index]
            if direction == "up":
                edge_label = _("parent")
            elif direction == "down":
                edge_label = _("child")
            elif kind == Partnership.Kind.MARRIAGE:
                edge_label = _("spouse")
            else:
                edge_label = _("partner")
        steps.append(
            {
                "person": step_person,
                "name": str(step_person),
                "dates": graph.dates(step_person.pk),
                "edge_label": edge_label,
                "url": reverse("main:person_detail", args=[step_person.pk]),
            }
        )
    return Relationship(found=True, same=False, description=description, steps=steps)


def branch_members(graph: FamilyGraph, root_id: str) -> set[str]:
    descendants = graph.descendants(root_id)
    members = set(descendants)
    for person_id in descendants:
        for partner, _kind in graph.partners.get(person_id, []):
            members.add(partner.pk)
    return members
