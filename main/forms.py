"""Forms used by the family browser."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal, cast

from django import forms
from django.core.files.uploadedfile import UploadedFile
from django.forms import BaseForm, BoundField
from django.forms.models import ModelChoiceIterator
from django.utils.translation import gettext_lazy as _

from .insights import person_option_labels
from .models import LifeEvent, ParentChild, Partnership, Person, person_sort_key

SEX_CHOICES = [("", _("Not specified")), *Person.Sex.choices]
MAX_GEDCOM_UPLOAD_SIZE = 5 * 1024 * 1024


@dataclass(frozen=True)
class FormGroup:
    kind: Literal["row", "date"]
    fields: tuple[str, ...]
    legend: object = ""


class FormLayoutMixin:
    fields: dict[str, forms.Field]
    layout: tuple[FormGroup, ...] = ()

    def _bound_field(self, name: str) -> BoundField:
        return cast(BaseForm, self)[name]

    @property
    def layout_groups(self) -> list[dict[str, Any]]:
        groups: list[dict[str, Any]] = []
        covered: set[str] = set()
        for group in self.layout:
            fields = [
                self._bound_field(name)
                for name in group.fields
                if name in self.fields and not self.fields[name].widget.is_hidden
            ]
            if not fields:
                continue
            covered.update(field.name for field in fields)
            groups.append(
                {"kind": group.kind, "legend": group.legend, "fields": fields}
            )
        for name, form_field in self.fields.items():
            if name in covered or form_field.widget.is_hidden:
                continue
            groups.append(
                {"kind": "row", "legend": "", "fields": [self._bound_field(name)]}
            )
        return groups


class DatePartLabelsMixin:
    fields: dict[str, forms.Field]

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        for field_name, label in (
            ("start_day", _("day")),
            ("start_month", _("month")),
            ("start_year", _("year")),
            ("end_day", _("day")),
            ("end_month", _("month")),
            ("end_year", _("year")),
        ):
            if field_name in self.fields:
                self.fields[field_name].label = label


PERSON_NAME_GROUP = FormGroup("row", ("given_name", "surname"))
START_DATE_GROUP = FormGroup(
    "date", ("start_day", "start_month", "start_year"), _("Start date")
)
END_DATE_GROUP = FormGroup("date", ("end_day", "end_month", "end_year"), _("End date"))
EVENT_DATE_GROUP = FormGroup("date", ("day", "month", "year"), _("Date"))


class GedcomImportForm(FormLayoutMixin, forms.Form):
    layout: tuple[FormGroup, ...] = (FormGroup("row", ("file",)),)

    file = forms.FileField(
        label=_("GEDCOM file"),
        widget=forms.ClearableFileInput(attrs={"accept": ".ged"}),
    )

    def clean_file(self) -> UploadedFile:
        uploaded = self.cleaned_data["file"]
        if uploaded.size > MAX_GEDCOM_UPLOAD_SIZE:
            raise forms.ValidationError(
                _("The file is too large. The maximum size is %(size)s MB.")
                % {"size": MAX_GEDCOM_UPLOAD_SIZE // (1024 * 1024)}
            )
        if not uploaded.name.lower().endswith(".ged"):
            raise forms.ValidationError(
                _("Upload a GEDCOM file with a .ged extension.")
            )
        return uploaded


class PersonForm(FormLayoutMixin, forms.ModelForm):
    layout: tuple[FormGroup, ...] = (
        PERSON_NAME_GROUP,
        FormGroup("row", ("sex",)),
    )

    sex = forms.ChoiceField(label=_("Sex"), choices=SEX_CHOICES, required=False)

    class Meta:
        model = Person
        fields = ("given_name", "surname", "sex")


class LifeEventForm(FormLayoutMixin, forms.ModelForm):
    layout: tuple[FormGroup, ...] = (
        FormGroup("row", ("kind",)),
        FormGroup("row", ("description",)),
        FormGroup("row", ("place",)),
        EVENT_DATE_GROUP,
        FormGroup("row", ("date_text",)),
    )

    class Meta:
        model = LifeEvent
        fields = (
            "kind",
            "description",
            "place",
            "year",
            "month",
            "day",
            "date_text",
        )

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.fields["date_text"].help_text = _(
            "For an approximate or qualified date, for example ABT 1900. "
            "Leave the date parts empty."
        )


class ParentChildRelativeForm(PersonForm):
    layout: tuple[FormGroup, ...] = (
        PERSON_NAME_GROUP,
        FormGroup("row", ("sex", "kind")),
    )

    kind = forms.ChoiceField(
        label=_("Kind"),
        choices=ParentChild.Kind.choices,
        initial=ParentChild.Kind.BIOLOGICAL,
    )


class PartnershipRelativeForm(FormLayoutMixin, DatePartLabelsMixin, forms.ModelForm):
    layout: tuple[FormGroup, ...] = (
        PERSON_NAME_GROUP,
        FormGroup("row", ("sex", "kind")),
        START_DATE_GROUP,
        END_DATE_GROUP,
    )

    sex = forms.ChoiceField(label=_("Sex"), choices=SEX_CHOICES, required=False)
    kind = forms.ChoiceField(
        label=_("Kind"),
        choices=Partnership.Kind.choices,
        initial=Partnership.Kind.MARRIAGE,
    )
    start_year = forms.IntegerField(
        label=_("Start year"), required=False, min_value=1, max_value=9999
    )
    start_month = forms.IntegerField(
        label=_("Start month"), required=False, min_value=1, max_value=12
    )
    start_day = forms.IntegerField(
        label=_("Start day"), required=False, min_value=1, max_value=31
    )
    end_year = forms.IntegerField(
        label=_("End year"), required=False, min_value=1, max_value=9999
    )
    end_month = forms.IntegerField(
        label=_("End month"), required=False, min_value=1, max_value=12
    )
    end_day = forms.IntegerField(
        label=_("End day"), required=False, min_value=1, max_value=31
    )

    class Meta:
        model = Person
        fields = ("given_name", "surname", "sex")


class PersonSelectWidget(forms.Select):
    def __init__(self, attrs: dict[str, Any] | None = None) -> None:
        super().__init__(attrs={"data-person-select": True, **(attrs or {})})


class PersonChoiceIterator(ModelChoiceIterator):
    def __iter__(self) -> Iterator[Any]:
        if self.field.empty_label is not None:
            yield ("", self.field.empty_label)
        cached_people = getattr(self.field, "cached_people", None)
        people = cached_people if cached_people is not None else self.queryset
        for person in sorted(people, key=person_sort_key):
            yield self.choice(person)


class PersonChoiceField(forms.ModelChoiceField):
    widget = PersonSelectWidget
    iterator = PersonChoiceIterator
    person_labels: dict[str, str] | None = None
    cached_people: list[Person] | None = None

    def label_from_instance(self, obj: Person) -> str:
        if self.person_labels is not None:
            return self.person_labels.get(obj.pk, obj.sort_name)
        return obj.sort_name


class ExistingPersonForm(FormLayoutMixin, forms.Form):
    layout: tuple[FormGroup, ...] = (FormGroup("row", ("person",)),)

    person = PersonChoiceField(
        queryset=Person.objects.none(), label=_("Existing person")
    )

    def __init__(
        self,
        *args: object,
        exclude_pk: str | None = None,
        person_labels: dict[str, str] | None = None,
        people: list[Person] | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        queryset = Person.objects.all()
        if exclude_pk is not None:
            queryset = queryset.exclude(pk=exclude_pk)
        if people is None:
            people = list(queryset)
        if person_labels is None:
            person_labels = person_option_labels(people)
        person_field = self.fields["person"]
        if isinstance(person_field, PersonChoiceField):
            person_field.queryset = queryset
            person_field.person_labels = person_labels
            person_field.cached_people = [
                person for person in people if person.pk != exclude_pk
            ]


def _add_shared_parent_fields(
    form: forms.Form, parent_links: list[ParentChild]
) -> None:
    for link in parent_links:
        form.fields[f"parent_{link.pk}"] = forms.ChoiceField(
            label=str(link.parent),
            choices=[("", _("Not shared")), *ParentChild.Kind.choices],
            required=False,
            initial="",
        )


class SiblingForm(PersonForm):
    layout: tuple[FormGroup, ...] = (
        PERSON_NAME_GROUP,
        FormGroup("row", ("sex",)),
    )

    def __init__(
        self,
        *args: object,
        parent_links: list[ParentChild] | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        _add_shared_parent_fields(self, parent_links or [])


class ExistingSiblingForm(ExistingPersonForm):
    def __init__(
        self,
        *args: object,
        exclude_pk: str | None = None,
        parent_links: list[ParentChild] | None = None,
        person_labels: dict[str, str] | None = None,
        people: list[Person] | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(
            *args,
            exclude_pk=exclude_pk,
            person_labels=person_labels,
            people=people,
            **kwargs,
        )
        _add_shared_parent_fields(self, parent_links or [])


class ExistingParentChildForm(ExistingPersonForm):
    layout: tuple[FormGroup, ...] = (
        FormGroup("row", ("person",)),
        FormGroup("row", ("kind",)),
    )

    kind = forms.ChoiceField(
        label=_("Kind"),
        choices=ParentChild.Kind.choices,
        initial=ParentChild.Kind.BIOLOGICAL,
    )


class ExistingPartnershipForm(DatePartLabelsMixin, ExistingPersonForm):
    layout: tuple[FormGroup, ...] = (
        FormGroup("row", ("person",)),
        FormGroup("row", ("kind",)),
        START_DATE_GROUP,
        END_DATE_GROUP,
    )

    kind = forms.ChoiceField(
        label=_("Kind"),
        choices=Partnership.Kind.choices,
        initial=Partnership.Kind.MARRIAGE,
    )
    start_year = forms.IntegerField(
        label=_("Start year"), required=False, min_value=1, max_value=9999
    )
    start_month = forms.IntegerField(
        label=_("Start month"), required=False, min_value=1, max_value=12
    )
    start_day = forms.IntegerField(
        label=_("Start day"), required=False, min_value=1, max_value=31
    )
    end_year = forms.IntegerField(
        label=_("End year"), required=False, min_value=1, max_value=9999
    )
    end_month = forms.IntegerField(
        label=_("End month"), required=False, min_value=1, max_value=12
    )
    end_day = forms.IntegerField(
        label=_("End day"), required=False, min_value=1, max_value=31
    )


class ParentChildLinkForm(FormLayoutMixin, forms.ModelForm):
    layout: tuple[FormGroup, ...] = (FormGroup("row", ("kind",)),)

    class Meta:
        model = ParentChild
        fields = ("kind",)


class PartnershipEditForm(FormLayoutMixin, DatePartLabelsMixin, forms.ModelForm):
    layout: tuple[FormGroup, ...] = (
        FormGroup("row", ("kind",)),
        START_DATE_GROUP,
        END_DATE_GROUP,
    )

    class Meta:
        model = Partnership
        fields = (
            "kind",
            "start_year",
            "start_month",
            "start_day",
            "end_year",
            "end_month",
            "end_day",
        )
