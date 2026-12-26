import datetime

import shortuuid
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _


def new_id() -> str:
    return shortuuid.uuid()


class User(AbstractUser):
    """An account. Its role applies to the whole tree and is its only permission."""

    class Role(models.TextChoices):
        VIEWER = "viewer", _("Viewer")
        EDITOR = "editor", _("Editor")
        ADMIN = "admin", _("Administrator")

    role = models.CharField(_("role"), max_length=10, choices=Role, default=Role.VIEWER)

    def save(self, *args, **kwargs) -> None:
        if self.is_superuser:
            self.role = self.Role.ADMIN
        self.is_staff = self.role == self.Role.ADMIN
        super().save(*args, **kwargs)

    @property
    def can_edit(self) -> bool:
        return self.is_active and self.role in (self.Role.EDITOR, self.Role.ADMIN)

    @property
    def can_administer(self) -> bool:
        return self.is_active and self.role == self.Role.ADMIN


class PartialDate:
    """A date of which only the year, year and month, or month and day may be known."""

    def __init__(self, year: int | None, month: int | None, day: int | None) -> None:
        self.year = year
        self.month = month
        self.day = day

    def validate(self) -> None:
        if self.day is not None and self.month is None:
            raise ValidationError(_("A day needs a month."))
        if self.month is not None and self.year is None and self.day is None:
            raise ValidationError(_("A month needs a year or a day."))
        if self.month is None:
            if self.year is not None:
                self._check_calendar(self.year, 1, 1)
            return
        # 2000 is a leap year, so 29 February is accepted when the year is unknown.
        year = 2000 if self.year is None else self.year
        self._check_calendar(year, self.month, 1 if self.day is None else self.day)

    @staticmethod
    def _check_calendar(year: int, month: int, day: int) -> None:
        try:
            datetime.date(year, month, day)
        except ValueError as error:
            raise ValidationError(_("This date does not exist.")) from error

    def is_certainly_not_before(self, other: PartialDate) -> bool:
        if self.year is None or other.year is None:
            return False
        earliest = (self.year, self.month or 1, self.day or 1)
        latest = (other.year, other.month or 12, other.day or 31)
        return earliest >= latest

    def is_certainly_after(self, other: PartialDate) -> bool:
        if self.year is None or other.year is None:
            return False
        earliest = (self.year, self.month or 1, self.day or 1)
        latest = (other.year, other.month or 12, other.day or 31)
        return earliest > latest


class TreeRecord(models.Model):
    """A part of the family tree. Write these only through `main.editing`."""

    id = models.CharField(
        primary_key=True, max_length=22, default=new_id, editable=False
    )
    # Changes on every edit and is restored by undo, so equal revisions mean that
    # nobody's later work would be lost.
    revision = models.CharField(max_length=22, editable=False)

    class Meta:
        abstract = True


class Person(TreeRecord):
    class Sex(models.TextChoices):
        MALE = "male", _("Male")
        FEMALE = "female", _("Female")
        OTHER = "other", _("Other")

    given_name = models.CharField(_("given name"), max_length=200, blank=True)
    surname = models.CharField(_("surname"), max_length=200, blank=True)
    sex = models.CharField(_("sex"), max_length=10, choices=Sex, blank=True)

    class Meta:
        verbose_name = _("person")
        verbose_name_plural = _("people")
        ordering = ("surname", "given_name", "id")

    def __str__(self) -> str:
        name = " ".join(part for part in (self.given_name, self.surname) if part)
        return name or str(_("Unknown person"))

    # Only person dropdowns show surname first, so long lists are easy to scan.
    # Everywhere else keeps the given-name-first form from __str__ by choice.
    @property
    def sort_name(self) -> str:
        name = " ".join(part for part in (self.surname, self.given_name) if part)
        return name or str(_("Unknown person"))


def person_sort_key(person: Person) -> tuple[bool, str, str, str]:
    return (
        not person.surname,
        person.surname.casefold(),
        person.given_name.casefold(),
        person.id,
    )


class LifeEvent(TreeRecord):
    class Kind(models.TextChoices):
        BIRTH = "birth", _("Birth")
        BAPTISM = "baptism", _("Baptism")
        RESIDENCE = "residence", _("Residence")
        OCCUPATION = "occupation", _("Occupation")
        DEATH = "death", _("Death")
        BURIAL = "burial", _("Burial")
        OTHER = "other", _("Other")

    person = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="events",
        verbose_name=_("person"),
    )
    kind = models.CharField(_("kind"), max_length=20, choices=Kind)
    description = models.CharField(_("description"), max_length=200, blank=True)
    place = models.CharField(_("place"), max_length=200, blank=True)
    year = models.PositiveSmallIntegerField(_("year"), null=True, blank=True)
    month = models.PositiveSmallIntegerField(_("month"), null=True, blank=True)
    day = models.PositiveSmallIntegerField(_("day"), null=True, blank=True)
    # For what the year, month and day cannot say, such as "ABT 1900".
    date_text = models.CharField(_("date as written"), max_length=200, blank=True)

    class Meta:
        verbose_name = _("life event")
        verbose_name_plural = _("life events")
        ordering = ("year", "month", "day", "id")
        constraints = (
            models.UniqueConstraint(
                fields=["person", "kind"],
                condition=Q(kind__in=["birth", "death"]),
                name="one_birth_and_death_per_person",
                violation_error_message=_(
                    "This person already has an event of this kind."
                ),
            ),
        )

    def __str__(self) -> str:
        return f"{self.get_kind_display()}: {self.person}"

    @property
    def date(self) -> PartialDate:
        return PartialDate(self.year, self.month, self.day)

    def clean(self) -> None:
        self.date.validate()
        if self.date_text and (self.year, self.month, self.day) != (None, None, None):
            raise ValidationError(
                _("Enter either a date or a date as written, not both.")
            )
        if self.kind == self.Kind.BIRTH and self.person_id:
            ancestry = Ancestry.load(without_event=self.pk)
            ancestry.births[self.person_id] = self.date
            ancestry.check_birth_order(
                ancestry.ancestors(self.person_id), {self.person_id}
            )
            ancestry.check_birth_order(
                {self.person_id}, ancestry.descendants(self.person_id)
            )


class Partnership(TreeRecord):
    class Kind(models.TextChoices):
        MARRIAGE = "marriage", _("Marriage")
        PARTNERSHIP = "partnership", _("Partnership")

    first_partner = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="partnerships_as_first",
        verbose_name=_("first partner"),
    )
    second_partner = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="partnerships_as_second",
        verbose_name=_("second partner"),
    )
    kind = models.CharField(_("kind"), max_length=20, choices=Kind)
    start_year = models.PositiveSmallIntegerField(
        _("start year"), null=True, blank=True
    )
    start_month = models.PositiveSmallIntegerField(
        _("start month"), null=True, blank=True
    )
    start_day = models.PositiveSmallIntegerField(_("start day"), null=True, blank=True)
    end_year = models.PositiveSmallIntegerField(_("end year"), null=True, blank=True)
    end_month = models.PositiveSmallIntegerField(_("end month"), null=True, blank=True)
    end_day = models.PositiveSmallIntegerField(_("end day"), null=True, blank=True)

    class Meta:
        verbose_name = _("partnership")
        verbose_name_plural = _("partnerships")
        ordering = ("start_year", "start_month", "start_day", "id")
        constraints = (
            models.CheckConstraint(
                condition=~Q(first_partner=F("second_partner")),
                name="partners_are_different_people",
                violation_error_message=_("A person cannot be their own partner."),
            ),
        )

    def __str__(self) -> str:
        return f"{self.first_partner} – {self.second_partner}"

    def clean(self) -> None:
        start = PartialDate(self.start_year, self.start_month, self.start_day)
        end = PartialDate(self.end_year, self.end_month, self.end_day)
        start.validate()
        end.validate()
        if start.is_certainly_after(end):
            raise ValidationError(_("A partnership cannot end before it starts."))


class ParentChild(TreeRecord):
    class Kind(models.TextChoices):
        BIOLOGICAL = "biological", _("Biological")
        ADOPTIVE = "adoptive", _("Adoptive")

    parent = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="child_links",
        verbose_name=_("parent"),
    )
    child = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="parent_links",
        verbose_name=_("child"),
    )
    kind = models.CharField(_("kind"), max_length=20, choices=Kind)

    class Meta:
        verbose_name = _("parent–child link")
        verbose_name_plural = _("parent–child links")
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(
                fields=["parent", "child"],
                name="one_link_per_parent_and_child",
                violation_error_message=_("These two people are already linked."),
            ),
        )

    def __str__(self) -> str:
        return f"{self.parent} → {self.child}"

    def clean(self) -> None:
        if not self.parent_id or not self.child_id:
            return
        ancestry = Ancestry.load(without_link=self.pk)
        if self.parent_id == self.child_id or self.child_id in ancestry.ancestors(
            self.parent_id, biological_only=False
        ):
            raise ValidationError(_("A person cannot be their own ancestor."))
        if self.kind != self.Kind.BIOLOGICAL:
            return
        if len(ancestry.biological_parents.get(self.child_id, ())) >= 2:
            raise ValidationError(
                _("A person cannot have more than two biological parents.")
            )
        ancestry.check_birth_order(
            ancestry.ancestors(self.parent_id) | {self.parent_id},
            ancestry.descendants(self.child_id) | {self.child_id},
        )


class Ancestry:
    """The parent links and birth dates of the whole tree."""

    def __init__(self) -> None:
        self.parents: dict[str, set[str]] = {}
        self.biological_parents: dict[str, set[str]] = {}
        self.biological_children: dict[str, set[str]] = {}
        self.births: dict[str, PartialDate] = {}

    @classmethod
    def load(
        cls, without_link: str | None = None, without_event: str | None = None
    ) -> Ancestry:
        ancestry = cls()
        links = ParentChild.objects.exclude(pk=without_link)
        for parent, child, kind in links.values_list("parent_id", "child_id", "kind"):
            ancestry.parents.setdefault(child, set()).add(parent)
            if kind == ParentChild.Kind.BIOLOGICAL:
                ancestry.biological_parents.setdefault(child, set()).add(parent)
                ancestry.biological_children.setdefault(parent, set()).add(child)
        births = LifeEvent.objects.filter(kind=LifeEvent.Kind.BIRTH).exclude(
            pk=without_event
        )
        for person, year, month, day in births.values_list(
            "person_id", "year", "month", "day"
        ):
            ancestry.births[person] = PartialDate(year, month, day)
        return ancestry

    def ancestors(self, person: str, biological_only: bool = True) -> set[str]:
        parents = self.biological_parents if biological_only else self.parents
        return self._reachable(person, parents)

    def descendants(self, person: str) -> set[str]:
        return self._reachable(person, self.biological_children)

    @staticmethod
    def _reachable(start: str, edges: dict[str, set[str]]) -> set[str]:
        found: set[str] = set()
        pending = [start]
        while pending:
            for person in edges.get(pending.pop(), ()):
                if person not in found:
                    found.add(person)
                    pending.append(person)
        return found

    def check_birth_order(self, older: set[str], younger: set[str]) -> None:
        for elder in older & self.births.keys():
            for junior in younger & self.births.keys():
                if self.births[elder].is_certainly_not_before(self.births[junior]):
                    raise ValidationError(
                        _("A biological ancestor must be born before a descendant.")
                    )


class TreeLock(models.Model):
    """A single row that every edit writes first, so that edits run one at a time.

    Without it, two concurrent edits could each pass validation and together create
    an ancestry cycle.
    """

    edits = models.PositiveBigIntegerField(default=0)


class ChangeSet(models.Model):
    user = models.ForeignKey(User, on_delete=models.PROTECT, verbose_name=_("user"))
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    undoes = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="undone_by",
        verbose_name=_("undoes"),
    )

    class Meta:
        verbose_name = _("change")
        verbose_name_plural = _("editing history")
        ordering = ("-id",)

    def __str__(self) -> str:
        return f"#{self.pk} {self.user}"


class Change(models.Model):
    changeset = models.ForeignKey(
        ChangeSet, on_delete=models.PROTECT, related_name="changes"
    )
    model = models.CharField(_("record type"), max_length=50)
    object_id = models.CharField(_("record ID"), max_length=22)
    before = models.JSONField(_("before"), null=True, blank=True)
    after = models.JSONField(_("after"), null=True, blank=True)

    class Meta:
        verbose_name = _("changed record")
        verbose_name_plural = _("changed records")
        ordering = ("id",)
        indexes = (models.Index(fields=["model", "object_id"]),)

    def __str__(self) -> str:
        return f"{self.model} {self.object_id}"
