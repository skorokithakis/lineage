"""Forms used by the family browser."""

from collections.abc import Iterator
from typing import Any

from django import forms
from django.core.files.uploadedfile import UploadedFile
from django.forms.models import ModelChoiceIterator
from django.utils.translation import gettext_lazy as _

from .models import LifeEvent, ParentChild, Partnership, Person, person_sort_key

SEX_CHOICES = [("", _("Not specified")), *Person.Sex.choices]
MAX_GEDCOM_UPLOAD_SIZE = 5 * 1024 * 1024


class GedcomImportForm(forms.Form):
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


class PersonForm(forms.ModelForm):
    sex = forms.ChoiceField(label=_("Sex"), choices=SEX_CHOICES, required=False)

    class Meta:
        model = Person
        fields = ("given_name", "surname", "sex")


class LifeEventForm(forms.ModelForm):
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


class ParentChildRelativeForm(PersonForm):
    kind = forms.ChoiceField(
        label=_("Kind"),
        choices=ParentChild.Kind.choices,
        initial=ParentChild.Kind.BIOLOGICAL,
    )


class PartnershipRelativeForm(PersonForm):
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


class PersonSelectWidget(forms.Select):
    def __init__(self, attrs: dict[str, Any] | None = None) -> None:
        super().__init__(attrs={"data-person-select": True, **(attrs or {})})


class PersonChoiceIterator(ModelChoiceIterator):
    def __iter__(self) -> Iterator[Any]:
        if self.field.empty_label is not None:
            yield ("", self.field.empty_label)
        for person in sorted(self.queryset, key=person_sort_key):
            yield self.choice(person)


class PersonChoiceField(forms.ModelChoiceField):
    widget = PersonSelectWidget
    iterator = PersonChoiceIterator

    def label_from_instance(self, obj: Person) -> str:
        return obj.sort_name


class ExistingPersonForm(forms.Form):
    person = PersonChoiceField(
        queryset=Person.objects.none(), label=_("Existing person")
    )

    def __init__(
        self,
        *args: object,
        exclude_pk: str | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        queryset = Person.objects.all()
        if exclude_pk is not None:
            queryset = queryset.exclude(pk=exclude_pk)
        person_field = self.fields["person"]
        if isinstance(person_field, forms.ModelChoiceField):
            person_field.queryset = queryset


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
        **kwargs: object,
    ) -> None:
        super().__init__(*args, exclude_pk=exclude_pk, **kwargs)
        _add_shared_parent_fields(self, parent_links or [])


class ExistingParentChildForm(ExistingPersonForm):
    kind = forms.ChoiceField(
        label=_("Kind"),
        choices=ParentChild.Kind.choices,
        initial=ParentChild.Kind.BIOLOGICAL,
    )


class ExistingPartnershipForm(ExistingPersonForm):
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


class ParentChildLinkForm(forms.ModelForm):
    class Meta:
        model = ParentChild
        fields = ("kind",)


class PartnershipEditForm(forms.ModelForm):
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
