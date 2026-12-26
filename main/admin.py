from typing import Any

from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.db.models import Model, QuerySet
from django.forms import ModelForm
from django.http import HttpRequest
from django.utils.translation import gettext_lazy as _
from djangoql.admin import DjangoQLSearchMixin

from .editing import EditConflict, edit, undo
from .models import (
    Change,
    ChangeSet,
    LifeEvent,
    ParentChild,
    Partnership,
    Person,
    TreeRecord,
    User,
)


class AdministratorOnlyMixin:
    """Grant admin access by role, ignoring Django's per-model permissions."""

    def _is_administrator(self, request: HttpRequest) -> bool:
        return isinstance(request.user, User) and request.user.can_administer

    def has_module_permission(self, request: HttpRequest) -> bool:
        return self._is_administrator(request)

    def has_view_permission(
        self, request: HttpRequest, obj: Model | None = None
    ) -> bool:
        return self._is_administrator(request)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return self._is_administrator(request)

    def has_change_permission(
        self, request: HttpRequest, obj: Model | None = None
    ) -> bool:
        return self._is_administrator(request)

    def has_delete_permission(
        self, request: HttpRequest, obj: Model | None = None
    ) -> bool:
        return self._is_administrator(request)


@admin.register(User)
class DjangoQLUserAdmin(AdministratorOnlyMixin, DjangoQLSearchMixin, UserAdmin):
    fieldsets = (
        (None, {"fields": ["username", "password"]}),
        (_("Personal info"), {"fields": ["first_name", "last_name", "email"]}),
        (_("Permissions"), {"fields": ["is_active", "role"]}),
        (_("Important dates"), {"fields": ["last_login", "date_joined"]}),
    )
    add_fieldsets = (*UserAdmin.add_fieldsets, (None, {"fields": ["role"]}))
    list_display = ("username", "first_name", "last_name", "role", "is_active")
    list_filter = ("role", "is_active")


class TreeRecordAdminForm(forms.ModelForm):
    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean()
        if self.instance._state.adding:
            return cleaned_data
        stored = (
            type(self.instance)._default_manager.filter(pk=self.instance.pk).first()
        )
        submitted = self.data.get("revision")
        if stored is None or submitted != stored.revision:
            raise forms.ValidationError(
                _("Somebody else has changed this in the meantime.")
            )
        self.instance.revision = submitted
        return cleaned_data


class TreeRecordAdmin(AdministratorOnlyMixin, DjangoQLSearchMixin, admin.ModelAdmin):
    form = TreeRecordAdminForm

    def save_model(
        self, request: HttpRequest, obj: TreeRecord, form: ModelForm, change: bool
    ) -> None:
        with edit(request.user) as editor:
            editor.save(obj)

    def delete_model(self, request: HttpRequest, obj: TreeRecord) -> None:
        with edit(request.user) as editor:
            editor.delete(obj)

    def delete_queryset(self, request: HttpRequest, queryset: QuerySet) -> None:
        with edit(request.user) as editor:
            for record in queryset:
                editor.delete(record)


@admin.register(Person)
class PersonAdmin(TreeRecordAdmin):
    list_display = ("__str__", "given_name", "surname", "sex")
    list_filter = ("sex",)
    search_fields = ("given_name", "surname")


@admin.register(LifeEvent)
class LifeEventAdmin(TreeRecordAdmin):
    list_display = ("person", "kind", "year", "month", "day", "date_text", "place")
    list_filter = ("kind",)
    list_select_related = ("person",)
    search_fields = (
        "person__given_name",
        "person__surname",
        "place",
        "description",
        "date_text",
    )
    autocomplete_fields = ("person",)


@admin.register(Partnership)
class PartnershipAdmin(TreeRecordAdmin):
    list_display = ("first_partner", "second_partner", "kind", "start_year")
    list_filter = ("kind",)
    list_select_related = ("first_partner", "second_partner")
    autocomplete_fields = ("first_partner", "second_partner")


@admin.register(ParentChild)
class ParentChildAdmin(TreeRecordAdmin):
    list_display = ("parent", "child", "kind")
    list_filter = ("kind",)
    list_select_related = ("parent", "child")
    autocomplete_fields = ("parent", "child")


class ReadOnlyMixin(AdministratorOnlyMixin):
    def has_add_permission(
        self, request: HttpRequest, obj: Model | None = None
    ) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: Model | None = None
    ) -> bool:
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: Model | None = None
    ) -> bool:
        return False


class ChangeInline(ReadOnlyMixin, admin.TabularInline):
    model = Change
    fields = ("model", "object_id", "before", "after")
    readonly_fields = fields


@admin.register(ChangeSet)
class ChangeSetAdmin(ReadOnlyMixin, DjangoQLSearchMixin, admin.ModelAdmin):
    list_display = ("__str__", "user", "created_at", "undoes")
    list_select_related = ("user", "undoes__user")
    inlines = (ChangeInline,)
    actions = ("undo_selected",)

    @admin.action(description=_("Undo selected changes"))
    def undo_selected(self, request: HttpRequest, queryset: QuerySet) -> None:
        for changeset in queryset.order_by("-id"):
            try:
                undo(request.user, changeset)
            except EditConflict as conflict:
                self.message_user(
                    request, f"{changeset}: {conflict}", level=messages.ERROR
                )
            else:
                self.message_user(
                    request, f"{changeset}: {_('Undone.')}", level=messages.SUCCESS
                )
