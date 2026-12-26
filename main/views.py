"""Views for the private family browser."""

import secrets
import unicodedata
from typing import Any

from django.apps import apps
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Count, Q
from django.forms import BaseForm
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from .editing import EditConflict, edit, undo
from .forms import (
    ExistingParentChildForm,
    ExistingPartnershipForm,
    ExistingSiblingForm,
    GedcomImportForm,
    LifeEventForm,
    ParentChildLinkForm,
    ParentChildRelativeForm,
    PartnershipEditForm,
    PartnershipRelativeForm,
    PersonForm,
    SiblingForm,
)
from .gedcom_import import Report, import_gedcom
from .insights import (
    ancestor_fan,
    branch_members,
    descendant_chart,
    describe_relationship,
    life_span_labels,
    load_family_graph,
    person_option_labels,
)
from .insights import format_partial_date as _format_partial_date
from .models import (
    Change,
    ChangeSet,
    LifeEvent,
    ParentChild,
    Partnership,
    Person,
    User,
    person_sort_key,
)


def home(request: HttpRequest) -> HttpResponse:
    """Show the sign-in form to anonymous visitors and the tree to signed-in ones."""
    if request.user.is_authenticated:
        return tree(request)

    form = AuthenticationForm(request, data=request.POST or None)
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            {request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect("main:index")
    return render(
        request,
        "registration/login.html",
        {"form": form, "next": next_url},
    )


def health(request: HttpRequest) -> HttpResponse:
    """Check database and cache readiness.

    Errors are deliberately not caught: this endpoint is the Dokku deploy gate,
    so an unavailable database or cache must fail the health check.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")

    value = "ok"
    cache.set("healthcheck", value, 10)
    if cache.get("healthcheck") != value:
        raise RuntimeError("Cache health check failed")

    return HttpResponse("ok", content_type="text/plain")


def _can_edit(request: HttpRequest) -> bool:
    return isinstance(request.user, User) and request.user.can_edit


def _require_editor(request: HttpRequest) -> User:
    if not isinstance(request.user, User) or not request.user.can_edit:
        raise PermissionDenied
    return request.user


def _can_administer(request: HttpRequest) -> bool:
    return isinstance(request.user, User) and request.user.can_administer


def _require_administrator(request: HttpRequest) -> User:
    if not isinstance(request.user, User) or not request.user.can_administer:
        raise PermissionDenied
    return request.user


def _set_auto_id(form: BaseForm, auto_id: str) -> None:
    form.auto_id = auto_id
    for field_name, errors in form.errors.items():
        if field_name != NON_FIELD_ERRORS and hasattr(errors, "field_id"):
            errors.field_id = form[field_name].auto_id


def _add_errors(form: BaseForm, error: Exception) -> None:
    if isinstance(error, ValidationError):
        for message in error.messages:
            form.add_error(None, message)
    else:
        form.add_error(None, str(error))


def _normalize_search(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    unaccented = "".join(
        character for character in decomposed if not unicodedata.combining(character)
    )
    return unaccented.casefold().replace("ς", "σ")


def _name_tokens(person: Person) -> list[str]:
    combined = f"{person.given_name} {person.surname}"
    return [
        token
        for token in (_normalize_search(part) for part in combined.split())
        if token
    ]


def _filter_people_by_query(people: list[Person], query: str) -> list[Person]:
    query_tokens = [
        token for token in (_normalize_search(part) for part in query.split()) if token
    ]
    if not query_tokens:
        return []
    return [
        person
        for person in people
        if all(
            any(token in name_token for name_token in _name_tokens(person))
            for token in query_tokens
        )
    ]


def _render_people(
    request: HttpRequest,
    query: str = "",
    person_form: PersonForm | None = None,
    next_url: str = "",
) -> HttpResponse:
    people_list = list(Person.objects.all())
    if query:
        people_list = _filter_people_by_query(people_list, query)
    life_spans = life_span_labels(people_list)
    people_rows = [
        {"person": person, "life_span": life_spans.get(person.pk, "")}
        for person in people_list
    ]
    context = {
        "people": people_list,
        "people_rows": people_rows,
        "people_count": len(people_list),
        "query": query,
        "person_form": PersonForm() if person_form is None else person_form,
        "next_url": next_url,
        "language_next_url": reverse("main:people"),
        "can_edit": _can_edit(request),
        "can_administer": _can_administer(request),
    }
    return render(request, "main/people.html", context)


@login_required
def people(request: HttpRequest) -> HttpResponse:
    return _render_people(request, query=request.GET.get("q", "").strip())


@login_required
def person_search(request: HttpRequest) -> JsonResponse:
    query = request.GET.get("q", "").strip()
    if not query:
        return JsonResponse({"results": []})
    matches = _filter_people_by_query(list(Person.objects.all()), query)[:8]
    labels = life_span_labels(matches)
    return JsonResponse(
        {
            "results": [
                {
                    "id": person.pk,
                    "name": str(person),
                    "dates": labels.get(person.pk, ""),
                    "url": reverse("main:person_detail", args=[person.pk]),
                }
                for person in matches
            ]
        }
    )


@login_required
@require_POST
def person_add(request: HttpRequest) -> HttpResponse:
    user = _require_editor(request)
    form = PersonForm(request.POST)
    if form.is_valid():
        person = Person(
            given_name=form.cleaned_data["given_name"],
            surname=form.cleaned_data["surname"],
            sex=form.cleaned_data["sex"],
        )
        try:
            with edit(user) as editor:
                editor.save(person)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Added."))
            return _redirect_after_change(request, person)
    next_url = _safe_next(request)
    if (
        next_url
        and next_url.split("?", 1)[0] == reverse("main:index")
        and not Person.objects.exists()
    ):
        return render(
            request,
            "main/tree.html",
            _tree_page_context(
                request,
                [],
                None,
                person_form=form,
                next_url=next_url,
            ),
        )
    return _render_people(request, person_form=form, next_url=next_url)


def _format_event_date(event: LifeEvent) -> str:
    structured = _format_partial_date(event.year, event.month, event.day)
    return structured or event.date_text


def _format_partnership_dates(partnership: Partnership) -> str:
    start = _format_partial_date(
        partnership.start_year, partnership.start_month, partnership.start_day
    )
    end = _format_partial_date(
        partnership.end_year, partnership.end_month, partnership.end_day
    )
    if start and end:
        return f"{start} – {end}"
    return start or end


def _person_detail_context(
    request: HttpRequest,
    person: Person,
    *,
    person_form: PersonForm | None = None,
    event_add_form: LifeEventForm | None = None,
    event_edit_forms: dict[str, LifeEventForm] | None = None,
    parent_form: ParentChildRelativeForm | None = None,
    partner_form: PartnershipRelativeForm | None = None,
    child_form: ParentChildRelativeForm | None = None,
    sibling_form: SiblingForm | None = None,
    parent_link_form: ExistingParentChildForm | None = None,
    child_link_form: ExistingParentChildForm | None = None,
    sibling_link_form: ExistingSiblingForm | None = None,
    partner_link_form: ExistingPartnershipForm | None = None,
    link_edit_forms: dict[str, ParentChildLinkForm] | None = None,
    partnership_edit_forms: dict[str, PartnershipEditForm] | None = None,
    next_url: str = "",
) -> dict[str, Any]:
    parent_links = list(
        ParentChild.objects.filter(child=person)
        .select_related("parent", "child")
        .order_by("id")
    )
    child_links = list(
        ParentChild.objects.filter(parent=person)
        .select_related("parent", "child")
        .order_by("id")
    )
    parent_ids = [link.parent_id for link in parent_links]
    sibling_ids = (
        ParentChild.objects.filter(parent_id__in=parent_ids)
        .exclude(child=person)
        .values_list("child_id", flat=True)
    )
    siblings = list(
        Person.objects.filter(pk__in=sibling_ids).order_by(
            "surname", "given_name", "id"
        )
    )
    partnerships = list(
        Partnership.objects.filter(Q(first_partner=person) | Q(second_partner=person))
        .select_related("first_partner", "second_partner")
        .order_by("start_year", "start_month", "start_day", "id")
    )

    can_edit = _can_edit(request)
    link_forms = link_edit_forms or {}
    parent_relations = []
    for link in parent_links:
        relation: dict[str, Any] = {
            "person": link.parent,
            "kind": link.get_kind_display(),
            "link": link,
        }
        if can_edit:
            edit_form = link_forms.get(link.pk)
            if edit_form is None:
                edit_form = ParentChildLinkForm(instance=link)
            _set_auto_id(edit_form, f"id_link_{link.pk}_%s")
            relation["form"] = edit_form
            relation["revision"] = edit_form.instance.revision
        parent_relations.append(relation)
    child_relations = []
    for link in child_links:
        relation = {
            "person": link.child,
            "kind": link.get_kind_display(),
            "link": link,
        }
        if can_edit:
            edit_form = link_forms.get(link.pk)
            if edit_form is None:
                edit_form = ParentChildLinkForm(instance=link)
            _set_auto_id(edit_form, f"id_link_{link.pk}_%s")
            relation["form"] = edit_form
            relation["revision"] = edit_form.instance.revision
        child_relations.append(relation)

    partnership_forms = partnership_edit_forms or {}
    partner_relations = []
    for partnership in partnerships:
        relation = {
            "person": (
                partnership.second_partner
                if partnership.first_partner_id == person.pk
                else partnership.first_partner
            ),
            "kind": partnership.get_kind_display(),
            "dates": _format_partnership_dates(partnership),
            "partnership": partnership,
        }
        if can_edit:
            edit_form = partnership_forms.get(partnership.pk)
            if edit_form is None:
                edit_form = PartnershipEditForm(instance=partnership)
            _set_auto_id(edit_form, f"id_partnership_{partnership.pk}_%s")
            relation["form"] = edit_form
            relation["revision"] = edit_form.instance.revision
        partner_relations.append(relation)

    all_relations = parent_relations + child_relations + partner_relations
    related_people = [relation["person"] for relation in all_relations] + siblings
    life_spans = life_span_labels(related_people)
    for relation in all_relations:
        relation["life_span"] = life_spans.get(relation["person"].pk, "")
    sibling_rows = [
        {"person": sibling, "life_span": life_spans.get(sibling.pk, "")}
        for sibling in siblings
    ]

    override_forms = event_edit_forms or {}
    event_rows = []
    for event in person.events.order_by("year", "month", "day", "id"):
        row: dict[str, Any] = {
            "event": event,
            "date": _format_event_date(event),
        }
        if can_edit:
            edit_form = override_forms.get(event.pk)
            if edit_form is None:
                edit_form = LifeEventForm(instance=event)
            _set_auto_id(edit_form, f"id_event_{event.pk}_%s")
            row["form"] = edit_form
            row["revision"] = edit_form.instance.revision
        event_rows.append(row)
    birth_date = next(
        (
            row["date"]
            for row in event_rows
            if row["event"].kind == LifeEvent.Kind.BIRTH and row["date"]
        ),
        "",
    )
    death_date = next(
        (
            row["date"]
            for row in event_rows
            if row["event"].kind == LifeEvent.Kind.DEATH and row["date"]
        ),
        "",
    )
    context: dict[str, Any] = {
        "person": person,
        "person_revision": person.revision,
        "birth_date": birth_date,
        "death_date": death_date,
        "parents": parent_relations,
        "children": child_relations,
        "siblings": sibling_rows,
        "partners": partner_relations,
        "events": event_rows,
        "next_url": next_url,
        "language_next_url": next_url
        or reverse("main:person_detail", args=[person.pk]),
        "can_edit": can_edit,
    }
    if can_edit:
        all_people = list(Person.objects.all())
        person_labels = person_option_labels(all_people)
        person_form = (
            PersonForm(instance=person) if person_form is None else person_form
        )
        _set_auto_id(person_form, "id_person_%s")
        event_add_form = LifeEventForm() if event_add_form is None else event_add_form
        _set_auto_id(event_add_form, "id_event_add_%s")
        parent_form = ParentChildRelativeForm() if parent_form is None else parent_form
        _set_auto_id(parent_form, "id_parent_add_%s")
        partner_form = (
            PartnershipRelativeForm() if partner_form is None else partner_form
        )
        _set_auto_id(partner_form, "id_partner_add_%s")
        child_form = ParentChildRelativeForm() if child_form is None else child_form
        _set_auto_id(child_form, "id_child_add_%s")
        sibling_form = (
            SiblingForm(parent_links=parent_links)
            if sibling_form is None
            else sibling_form
        )
        _set_auto_id(sibling_form, "id_sibling_add_%s")
        parent_link_form = (
            ExistingParentChildForm(
                exclude_pk=person.pk,
                person_labels=person_labels,
                people=all_people,
            )
            if parent_link_form is None
            else parent_link_form
        )
        _set_auto_id(parent_link_form, "id_parent_link_%s")
        child_link_form = (
            ExistingParentChildForm(
                exclude_pk=person.pk,
                person_labels=person_labels,
                people=all_people,
            )
            if child_link_form is None
            else child_link_form
        )
        _set_auto_id(child_link_form, "id_child_link_%s")
        sibling_link_form = (
            ExistingSiblingForm(
                exclude_pk=person.pk,
                parent_links=parent_links,
                person_labels=person_labels,
                people=all_people,
            )
            if sibling_link_form is None
            else sibling_link_form
        )
        _set_auto_id(sibling_link_form, "id_sibling_link_%s")
        partner_link_form = (
            ExistingPartnershipForm(
                exclude_pk=person.pk,
                person_labels=person_labels,
                people=all_people,
            )
            if partner_link_form is None
            else partner_link_form
        )
        _set_auto_id(partner_link_form, "id_partner_link_%s")
        context.update(
            {
                "person_revision": person_form.instance.revision,
                "person_form": person_form,
                "event_add_form": event_add_form,
                "parent_form": parent_form,
                "partner_form": partner_form,
                "child_form": child_form,
                "sibling_form": sibling_form,
                "parent_link_form": parent_link_form,
                "child_link_form": child_link_form,
                "sibling_link_form": sibling_link_form,
                "partner_link_form": partner_link_form,
            }
        )
    return context


def _render_person_detail(
    request: HttpRequest,
    person: Person,
    **overrides: Any,
) -> HttpResponse:
    context = _person_detail_context(request, person, **overrides)
    return render(request, "main/person_detail.html", context)


def _safe_next(request: HttpRequest) -> str:
    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        {request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return ""


def _redirect_after_change(request: HttpRequest, person: Person) -> HttpResponse:
    next_url = _safe_next(request)
    if next_url:
        return redirect(next_url)
    return redirect("main:person_detail", pk=person.pk)


def _tree_url(pk: str) -> str:
    return f"{reverse('main:index')}?person={pk}"


def _tree_data(people: list[Person]) -> dict[str, Any]:
    labels = life_span_labels(people)
    people_data = [
        {
            "id": person.pk,
            "name": str(person),
            "dates": labels.get(person.pk, ""),
        }
        for person in people
    ]
    parent_data = [
        [parent_id, child_id]
        for parent_id, child_id in ParentChild.objects.values_list(
            "parent_id", "child_id"
        )
    ]
    partnership_data = [
        [first_id, second_id]
        for first_id, second_id in Partnership.objects.values_list(
            "first_partner_id", "second_partner_id"
        )
    ]
    return {
        "people": people_data,
        "parents": parent_data,
        "partnerships": partnership_data,
    }


def _default_focus_person() -> Person | None:
    return (
        Person.objects.annotate(
            family=Count("child_links", distinct=True)
            + Count("parent_links", distinct=True)
            + Count("partnerships_as_first", distinct=True)
            + Count("partnerships_as_second", distinct=True)
        )
        .order_by("-family", "surname", "given_name", "id")
        .first()
    )


def _tree_page_context(
    request: HttpRequest,
    people: list[Person],
    focus_person: Person | None,
    panel_overrides: dict[str, Any] | None = None,
    person_form: PersonForm | None = None,
    next_url: str = "",
) -> dict[str, Any]:
    can_edit = _can_edit(request)
    context: dict[str, Any] = {
        "tree_data": _tree_data(people),
        "focus_id": focus_person.pk if focus_person is not None else "",
        "tree_labels": {
            "show_parents": _("Show parents"),
            "hide_parents": _("Hide parents"),
            "show_children": _("Show children"),
            "hide_children": _("Hide children"),
            "panel_error": _("Could not load profile."),
            "retry": _("Retry"),
        },
        "can_edit": can_edit,
        "can_administer": _can_administer(request),
        "person": None,
        "next_url": next_url,
        "language_next_url": next_url or reverse("main:index"),
    }
    if can_edit:
        context["person_form"] = PersonForm() if person_form is None else person_form
    if focus_person is not None:
        detail_overrides: dict[str, Any] = {
            "next_url": _tree_url(focus_person.pk),
            **(panel_overrides or {}),
        }
        context.update(
            _person_detail_context(
                request,
                focus_person,
                **detail_overrides,
            )
        )
    return context


@login_required
def tree(request: HttpRequest) -> HttpResponse:
    people = list(Person.objects.all())
    focus_person = None
    if people:
        requested = request.GET.get("person")
        focus_person = next(
            (person for person in people if person.pk == requested), None
        )
        if focus_person is None:
            focus_person = _default_focus_person() or people[0]
    return render(
        request,
        "main/tree.html",
        _tree_page_context(
            request,
            people,
            focus_person,
            next_url=request.get_full_path() if focus_person is None else "",
        ),
    )


def _render_tree(
    request: HttpRequest,
    focus_person: Person,
    panel_overrides: dict[str, Any] | None = None,
) -> HttpResponse:
    people = list(Person.objects.all())
    return render(
        request,
        "main/tree.html",
        _tree_page_context(request, people, focus_person, panel_overrides),
    )


def _render_form_response(
    request: HttpRequest,
    person: Person,
    **overrides: Any,
) -> HttpResponse:
    next_url = _safe_next(request)
    if next_url and next_url.split("?", 1)[0] == reverse("main:index"):
        return _render_tree(
            request,
            person,
            panel_overrides={**overrides, "next_url": next_url},
        )
    return _render_person_detail(request, person, next_url=next_url, **overrides)


@login_required
def person_detail(request: HttpRequest, pk: str) -> HttpResponse:
    person = get_object_or_404(Person, pk=pk)
    return _render_person_detail(request, person)


@login_required
def person_panel(request: HttpRequest, pk: str) -> HttpResponse:
    person = get_object_or_404(Person, pk=pk)
    context = _person_detail_context(request, person, next_url=_tree_url(person.pk))
    return render(request, "main/_profile_panel.html", context)


@login_required
@require_POST
def person_edit(request: HttpRequest, pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    person.revision = request.POST.get("revision", "")
    form = PersonForm(request.POST, instance=person)
    if form.is_valid():
        try:
            with edit(user) as editor:
                editor.save(person)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Saved."))
            return _redirect_after_change(request, person)
    return _render_form_response(
        request, get_object_or_404(Person, pk=pk), person_form=form
    )


@login_required
@require_POST
def event_add(request: HttpRequest, pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    event = LifeEvent(person=person)
    form = LifeEventForm(request.POST, instance=event)
    if form.is_valid():
        try:
            with edit(user) as editor:
                editor.save(event)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Added."))
            return _redirect_after_change(request, person)
    return _render_form_response(request, person, event_add_form=form)


@login_required
@require_POST
def event_edit(request: HttpRequest, pk: str, event_pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    event = get_object_or_404(LifeEvent, pk=event_pk, person=person)
    event.revision = request.POST.get("revision", "")
    form = LifeEventForm(request.POST, instance=event)
    if form.is_valid():
        try:
            with edit(user) as editor:
                editor.save(event)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Saved."))
            return _redirect_after_change(request, person)
    return _render_form_response(request, person, event_edit_forms={event.pk: form})


@login_required
@require_POST
def event_delete(request: HttpRequest, pk: str, event_pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    event = get_object_or_404(LifeEvent, pk=event_pk, person=person)
    event.revision = request.POST.get("revision", "")
    try:
        with edit(user) as editor:
            editor.delete(event)
    except EditConflict as error:
        messages.error(request, str(error))
    else:
        messages.success(request, _("Deleted."))
    return _redirect_after_change(request, person)


def _person_from_form(
    form: ParentChildRelativeForm | PartnershipRelativeForm,
) -> Person:
    return Person(
        given_name=form.cleaned_data["given_name"],
        surname=form.cleaned_data["surname"],
        sex=form.cleaned_data["sex"],
    )


@login_required
@require_POST
def parent_add(request: HttpRequest, pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    form = ParentChildRelativeForm(request.POST)
    if form.is_valid():
        relative = _person_from_form(form)
        link = ParentChild(
            parent=relative,
            child=person,
            kind=form.cleaned_data["kind"],
        )
        try:
            with edit(user) as editor:
                editor.save(relative)
                editor.save(link)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Added."))
            return _redirect_after_change(request, person)
    return _render_form_response(request, person, parent_form=form)


@login_required
@require_POST
def child_add(request: HttpRequest, pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    form = ParentChildRelativeForm(request.POST)
    if form.is_valid():
        relative = _person_from_form(form)
        link = ParentChild(
            parent=person,
            child=relative,
            kind=form.cleaned_data["kind"],
        )
        try:
            with edit(user) as editor:
                editor.save(relative)
                editor.save(link)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Added."))
            return _redirect_after_change(request, person)
    return _render_form_response(request, person, child_form=form)


def _selected_parent_links(
    form: SiblingForm | ExistingSiblingForm,
    parent_links: list[ParentChild],
) -> list[tuple[ParentChild, str]]:
    return [
        (link, form.cleaned_data[f"parent_{link.pk}"])
        for link in parent_links
        if form.cleaned_data.get(f"parent_{link.pk}")
    ]


def _submitted_parent_link_ids(request: HttpRequest) -> list[str]:
    prefix = "parent_"
    return [
        key[len(prefix) :]
        for key, value in request.POST.items()
        if key.startswith(prefix) and value
    ]


def _recheck_selected_parent_links(
    person: Person,
    selected_links: list[tuple[ParentChild, str]],
) -> dict[str, ParentChild]:
    selected_ids = [link.pk for link, _kind in selected_links]
    current_links = {
        link.pk: link
        for link in ParentChild.objects.filter(
            pk__in=selected_ids, child=person
        ).select_related("parent")
    }
    for link, _kind in selected_links:
        current = current_links.get(link.pk)
        if current is None or current.parent_id != link.parent_id:
            raise EditConflict(_("Somebody else has changed this in the meantime."))
    return current_links


@login_required
@require_POST
def sibling_add(request: HttpRequest, pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    parent_links = list(
        ParentChild.objects.filter(child=person).select_related("parent").order_by("id")
    )
    form = SiblingForm(request.POST, parent_links=parent_links)
    current_link_ids = {link.pk for link in parent_links}
    stale_parent_ids = [
        link_id
        for link_id in _submitted_parent_link_ids(request)
        if link_id not in current_link_ids
    ]
    if stale_parent_ids:
        form.add_error(None, _("Somebody else has changed this in the meantime."))
    elif not parent_links:
        form.add_error(None, _("Add a parent first."))
    elif form.is_valid():
        selected_links = _selected_parent_links(form, parent_links)
        if not selected_links:
            form.add_error(None, _("Select at least one shared parent."))
        else:
            relative = Person(
                given_name=form.cleaned_data["given_name"],
                surname=form.cleaned_data["surname"],
                sex=form.cleaned_data["sex"],
            )
            try:
                with edit(user) as editor:
                    current_links = _recheck_selected_parent_links(
                        person, selected_links
                    )
                    editor.save(relative)
                    for link, kind in selected_links:
                        current = current_links[link.pk]
                        editor.save(
                            ParentChild(
                                parent=current.parent,
                                child=relative,
                                kind=kind,
                            )
                        )
            except (EditConflict, ValidationError) as error:
                _add_errors(form, error)
            else:
                messages.success(request, _("Added."))
                return _redirect_after_change(request, person)
    return _render_form_response(request, person, sibling_form=form)


@login_required
@require_POST
def partner_add(request: HttpRequest, pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    form = PartnershipRelativeForm(request.POST)
    if form.is_valid():
        relative = _person_from_form(form)
        partnership = Partnership(
            first_partner=person,
            second_partner=relative,
            kind=form.cleaned_data["kind"],
            start_year=form.cleaned_data["start_year"],
            start_month=form.cleaned_data["start_month"],
            start_day=form.cleaned_data["start_day"],
            end_year=form.cleaned_data["end_year"],
            end_month=form.cleaned_data["end_month"],
            end_day=form.cleaned_data["end_day"],
        )
        try:
            with edit(user) as editor:
                editor.save(relative)
                editor.save(partnership)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Added."))
            return _redirect_after_change(request, person)
    return _render_form_response(request, person, partner_form=form)


def _person_link(person: Person, link_pk: str) -> ParentChild:
    return get_object_or_404(
        ParentChild.objects.select_related("parent", "child"),
        Q(child=person) | Q(parent=person),
        pk=link_pk,
    )


def _person_partnership(person: Person, partnership_pk: str) -> Partnership:
    return get_object_or_404(
        Partnership.objects.select_related("first_partner", "second_partner"),
        Q(first_partner=person) | Q(second_partner=person),
        pk=partnership_pk,
    )


@login_required
@require_POST
def parent_link_existing(request: HttpRequest, pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    form = ExistingParentChildForm(request.POST, exclude_pk=person.pk)
    if form.is_valid():
        link = ParentChild(
            parent=form.cleaned_data["person"],
            child=person,
            kind=form.cleaned_data["kind"],
        )
        try:
            with edit(user) as editor:
                editor.save(link)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Linked."))
            return _redirect_after_change(request, person)
    return _render_form_response(request, person, parent_link_form=form)


@login_required
@require_POST
def child_link_existing(request: HttpRequest, pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    form = ExistingParentChildForm(request.POST, exclude_pk=person.pk)
    if form.is_valid():
        link = ParentChild(
            parent=person,
            child=form.cleaned_data["person"],
            kind=form.cleaned_data["kind"],
        )
        try:
            with edit(user) as editor:
                editor.save(link)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Linked."))
            return _redirect_after_change(request, person)
    return _render_form_response(request, person, child_link_form=form)


@login_required
@require_POST
def sibling_link_existing(request: HttpRequest, pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    parent_links = list(
        ParentChild.objects.filter(child=person).select_related("parent").order_by("id")
    )
    form = ExistingSiblingForm(
        request.POST, exclude_pk=person.pk, parent_links=parent_links
    )
    current_link_ids = {link.pk for link in parent_links}
    stale_parent_ids = [
        link_id
        for link_id in _submitted_parent_link_ids(request)
        if link_id not in current_link_ids
    ]
    if stale_parent_ids:
        form.add_error(None, _("Somebody else has changed this in the meantime."))
    elif not parent_links:
        form.add_error(None, _("Add a parent first."))
    elif form.is_valid():
        selected_links = _selected_parent_links(form, parent_links)
        if not selected_links:
            form.add_error(None, _("Select at least one shared parent."))
        else:
            existing = form.cleaned_data["person"]
            try:
                with edit(user) as editor:
                    current_links = _recheck_selected_parent_links(
                        person, selected_links
                    )
                    if not Person.objects.filter(pk=existing.pk).exists():
                        raise EditConflict(
                            _("Somebody else has changed this in the meantime.")
                        )
                    existing_parent_ids = set(
                        ParentChild.objects.filter(child=existing).values_list(
                            "parent_id", flat=True
                        )
                    )
                    for link, kind in selected_links:
                        current = current_links[link.pk]
                        if current.parent_id in existing_parent_ids:
                            continue
                        existing_parent_ids.add(current.parent_id)
                        editor.save(
                            ParentChild(
                                parent=current.parent,
                                child=existing,
                                kind=kind,
                            )
                        )
            except (EditConflict, ValidationError) as error:
                _add_errors(form, error)
            else:
                messages.success(request, _("Linked."))
                return _redirect_after_change(request, person)
    return _render_form_response(request, person, sibling_link_form=form)


@login_required
@require_POST
def partner_link_existing(request: HttpRequest, pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    form = ExistingPartnershipForm(request.POST, exclude_pk=person.pk)
    if form.is_valid():
        partnership = Partnership(
            first_partner=person,
            second_partner=form.cleaned_data["person"],
            kind=form.cleaned_data["kind"],
            start_year=form.cleaned_data["start_year"],
            start_month=form.cleaned_data["start_month"],
            start_day=form.cleaned_data["start_day"],
            end_year=form.cleaned_data["end_year"],
            end_month=form.cleaned_data["end_month"],
            end_day=form.cleaned_data["end_day"],
        )
        try:
            with edit(user) as editor:
                editor.save(partnership)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Linked."))
            return _redirect_after_change(request, person)
    return _render_form_response(request, person, partner_link_form=form)


@login_required
@require_POST
def parent_link_edit(request: HttpRequest, pk: str, link_pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    link = _person_link(person, link_pk)
    link.revision = request.POST.get("revision", "")
    form = ParentChildLinkForm(request.POST, instance=link)
    if form.is_valid():
        try:
            with edit(user) as editor:
                editor.save(link)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Saved."))
            return _redirect_after_change(request, person)
    return _render_form_response(request, person, link_edit_forms={link.pk: form})


@login_required
@require_POST
def parent_link_delete(request: HttpRequest, pk: str, link_pk: str) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    link = _person_link(person, link_pk)
    link.revision = request.POST.get("revision", "")
    try:
        with edit(user) as editor:
            editor.delete(link)
    except EditConflict as error:
        messages.error(request, str(error))
    else:
        messages.success(request, _("Deleted."))
    return _redirect_after_change(request, person)


@login_required
@require_POST
def partnership_edit(
    request: HttpRequest, pk: str, partnership_pk: str
) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    partnership = _person_partnership(person, partnership_pk)
    partnership.revision = request.POST.get("revision", "")
    form = PartnershipEditForm(request.POST, instance=partnership)
    if form.is_valid():
        try:
            with edit(user) as editor:
                editor.save(partnership)
        except (EditConflict, ValidationError) as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Saved."))
            return _redirect_after_change(request, person)
    return _render_form_response(
        request, person, partnership_edit_forms={partnership.pk: form}
    )


@login_required
@require_POST
def partnership_delete(
    request: HttpRequest, pk: str, partnership_pk: str
) -> HttpResponse:
    user = _require_editor(request)
    person = get_object_or_404(Person, pk=pk)
    partnership = _person_partnership(person, partnership_pk)
    partnership.revision = request.POST.get("revision", "")
    try:
        with edit(user) as editor:
            editor.delete(partnership)
    except EditConflict as error:
        messages.error(request, str(error))
    else:
        messages.success(request, _("Deleted."))
    return _redirect_after_change(request, person)


@login_required
def ancestry(request: HttpRequest, pk: str | None = None) -> HttpResponse:
    if pk is None:
        person = _default_focus_person()
    else:
        person = get_object_or_404(Person, pk=pk)
    if person is None:
        return render(
            request,
            "main/ancestry.html",
            {"person": None, "fan": None, "descendant_chart": None},
        )
    graph = load_family_graph()
    graph_person = graph.people.get(person.pk, person)
    context = {
        "person": person,
        "fan": ancestor_fan(graph, graph_person),
        "descendant_chart": descendant_chart(graph, graph_person),
    }
    context.update(
        _person_detail_context(request, person, next_url=request.get_full_path())
    )
    return render(request, "main/ancestry.html", context)


@login_required
def relationships(request: HttpRequest) -> HttpResponse:
    graph = load_family_graph()
    from_id = request.GET.get("from", "").strip()
    to_id = request.GET.get("to", "").strip()
    source = graph.people.get(from_id)
    target = graph.people.get(to_id)
    relationship = None
    if source is not None and target is not None:
        relationship = describe_relationship(graph, source, target)
    people = sorted(graph.people.values(), key=person_sort_key)
    option_labels = person_option_labels(people)
    context = {
        "people": people,
        "person_options": [
            {"pk": person.pk, "label": option_labels[person.pk]} for person in people
        ],
        "from_id": from_id if source is not None else "",
        "to_id": to_id if target is not None else "",
        "source": source,
        "target": target,
        "relationship": relationship,
    }
    return render(request, "main/relationships.html", context)


@login_required
def timeline(request: HttpRequest) -> HttpResponse:
    graph = load_family_graph()
    person_id = request.GET.get("person", "").strip()
    branch_id = request.GET.get("branch", "").strip()
    if person_id not in graph.people:
        person_id = ""
    if branch_id not in graph.people:
        branch_id = ""
    allowed: set[str] | None = branch_members(graph, branch_id) if branch_id else None
    events = list(
        LifeEvent.objects.select_related("person").order_by(
            "year", "month", "day", "id"
        )
    )
    if person_id:
        events = [event for event in events if event.person_id == person_id]
    if allowed is not None:
        events = [event for event in events if event.person_id in allowed]
    events.sort(
        key=lambda event: (
            event.year is None,
            event.year or 0,
            event.month is None,
            event.month or 0,
            event.day is None,
            event.day or 0,
            event.person.surname,
            event.person.given_name,
            event.kind,
            event.date_text,
            event.description,
            event.pk,
        )
    )
    dated: dict[int, list[dict[str, Any]]] = {}
    undated: list[dict[str, Any]] = []
    for event in events:
        date = _format_event_date(event)
        row = {
            "person": event.person,
            "kind": event.get_kind_display(),
            "date": date,
            "show_date": bool(date) and (event.year is None or date != str(event.year)),
            "description": event.description,
            "place": event.place,
        }
        if event.year is not None:
            dated.setdefault(event.year, []).append(row)
        else:
            undated.append(row)
    year_groups: list[dict[str, Any]] = [
        {"year": year, "events": dated[year]} for year in sorted(dated)
    ]
    people = sorted(graph.people.values(), key=person_sort_key)
    option_labels = person_option_labels(people)
    context = {
        "people": people,
        "person_options": [
            {"pk": person.pk, "label": option_labels[person.pk]} for person in people
        ],
        "person_id": person_id,
        "branch_id": branch_id,
        "year_groups": year_groups,
        "undated_events": undated,
        "event_count": (
            sum(len(group["events"]) for group in year_groups) + len(undated)
        ),
    }
    return render(request, "main/timeline.html", context)


def _summaries(changesets: list[ChangeSet]) -> dict[int, str]:
    if not changesets:
        return {}
    ids = [changeset.pk for changeset in changesets]
    counts = (
        Change.objects.filter(changeset_id__in=ids)
        .values("changeset_id", "model")
        .annotate(
            added=Count("id", filter=Q(before__isnull=True, after__isnull=False)),
            changed=Count("id", filter=Q(before__isnull=False, after__isnull=False)),
            deleted=Count("id", filter=Q(before__isnull=False, after__isnull=True)),
        )
        .order_by("changeset_id", "model")
    )
    grouped: dict[int, dict[str, list[str]]] = {}
    for row in counts:
        model = apps.get_model("main", row["model"])
        if model is None:
            continue
        changeset_id = row["changeset_id"]
        if changeset_id not in grouped:
            grouped[changeset_id] = {"added": [], "changed": [], "deleted": []}
        for action in ("added", "changed", "deleted"):
            count = row[action]
            if not count:
                continue
            records = str(
                model._meta.verbose_name
                if count == 1
                else model._meta.verbose_name_plural
            )
            grouped[changeset_id][action].append(f"{count} {records}")
    summaries = {}
    for changeset_id, actions in grouped.items():
        parts = [
            _("%(label)s: %(records)s")
            % {"label": label, "records": ", ".join(actions[action])}
            for action, label in (
                ("added", _("Added")),
                ("changed", _("Changed")),
                ("deleted", _("Deleted")),
            )
            if actions[action]
        ]
        summaries[changeset_id] = ", ".join(parts)
    return summaries


@login_required
def history(request: HttpRequest) -> HttpResponse:
    changesets = ChangeSet.objects.select_related("user", "undoes").order_by("-id")
    paginator = Paginator(changesets, 40)
    page = paginator.get_page(request.GET.get("page"))
    changesets_page = list(page.object_list)
    summaries = _summaries(changesets_page)
    rows = [
        {
            "changeset": changeset,
            "summary": summaries.get(changeset.pk, _("No changes.")),
        }
        for changeset in changesets_page
    ]
    return render(
        request,
        "main/history.html",
        {"page": page, "rows": rows, "can_edit": _can_edit(request)},
    )


@login_required
@require_POST
def history_undo(request: HttpRequest, pk: int) -> HttpResponse:
    user = _require_editor(request)
    changeset = get_object_or_404(ChangeSet, pk=pk)
    try:
        undo(user, changeset)
    except EditConflict as error:
        messages.error(request, str(error))
    else:
        messages.success(request, _("Undone."))
    return redirect("main:history")


GEDCOM_PREVIEW_TIMEOUT = 15 * 60
_GEDCOM_PREVIEW_KEY_PREFIX = "gedcom-import-preview:"


def _gedcom_preview_key(token: str) -> str:
    return f"{_GEDCOM_PREVIEW_KEY_PREFIX}{token}"


def _gedcom_count_rows(report: Report) -> list[dict[str, Any]]:
    labels = {
        "people": (_("person"), _("people")),
        "events": (_("life event"), _("life events")),
        "partnerships": (_("partnership"), _("partnerships")),
        "parent_links": (_("parent–child link"), _("parent–child links")),
    }
    rows = []
    for name, (singular, plural) in labels.items():
        if name not in report.counts:
            continue
        count = report.counts[name]
        rows.append({"count": count, "label": singular if count == 1 else plural})
    return rows


def _render_gedcom_preview(
    request: HttpRequest,
    report: Report,
    *,
    token: str,
    file_name: str,
    confirmation_error: str = "",
) -> HttpResponse:
    return render(
        request,
        "main/gedcom_import_preview.html",
        {
            "report": report,
            "counts": _gedcom_count_rows(report),
            "token": token,
            "file_name": file_name,
            "confirmation_error": confirmation_error,
            # The preview is only ever the response to a POST, so a language
            # switch must return to the upload page, which accepts GET.
            "language_next_url": reverse("main:gedcom_import"),
        },
    )


def _render_gedcom_import_error(request: HttpRequest, message: str) -> HttpResponse:
    return render(
        request,
        "main/gedcom_import.html",
        {
            "form": GedcomImportForm(),
            "error": message,
            "language_next_url": reverse("main:gedcom_import"),
        },
    )


@login_required
def gedcom_import(request: HttpRequest) -> HttpResponse:
    user = _require_administrator(request)
    form = GedcomImportForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
    )
    if request.method == "POST" and form.is_valid():
        uploaded = form.cleaned_data["file"]
        data = uploaded.read()
        report = import_gedcom(data, user, dry_run=True)
        if not report.errors and not report.counts.get("people", 0):
            report.errors.append(_("The file has no people to import."))
        token = ""
        if not report.errors:
            token = secrets.token_urlsafe(32)
            cache.set(
                _gedcom_preview_key(token),
                {
                    "user_id": user.pk,
                    "people": report.counts.get("people", 0),
                    "file_name": uploaded.name,
                    "data": data,
                },
                timeout=GEDCOM_PREVIEW_TIMEOUT,
            )
        return _render_gedcom_preview(
            request,
            report,
            token=token,
            file_name=uploaded.name,
        )
    return render(request, "main/gedcom_import.html", {"form": form})


@login_required
@require_POST
def gedcom_import_confirm(request: HttpRequest) -> HttpResponse:
    user = _require_administrator(request)
    token = request.POST.get("token", "")
    if not token or len(token) > 128:
        return _render_gedcom_import_error(
            request,
            _("This preview has expired or is not available. Upload the file again."),
        )
    entry = cache.get(_gedcom_preview_key(token))
    if not isinstance(entry, dict) or entry.get("user_id") != user.pk:
        return _render_gedcom_import_error(
            request,
            _("This preview has expired or is not available. Upload the file again."),
        )
    data = entry.get("data")
    if not isinstance(data, bytes):
        return _render_gedcom_import_error(
            request,
            _("This preview has expired or is not available. Upload the file again."),
        )
    if not entry.get("people", 0):
        return _render_gedcom_import_error(
            request,
            _("The file has no people to import."),
        )
    accept_losses = request.POST.get("accept_losses") == "1"
    report = import_gedcom(data, user, accept_losses=accept_losses)
    if report.imported and not report.counts.get("people", 0):
        report.imported = False
        report.errors.append(_("The file has no people to import."))
    if report.imported:
        cache.delete(_gedcom_preview_key(token))
        messages.success(request, _("Imported GEDCOM file."))
        return redirect("main:index")
    confirmation_error = ""
    if report.losses and not accept_losses and not report.errors:
        confirmation_error = _("To drop the data listed, confirm that you accept it.")
    return _render_gedcom_preview(
        request,
        report,
        token="" if report.errors else token,
        file_name=str(entry.get("file_name", "")),
        confirmation_error=confirmation_error,
    )
