"""The main application's URLs."""

from django.contrib.auth import views as auth_views
from django.urls import include, path

from . import views

app_name = "main"
urlpatterns = [
    path("", views.home, name="index"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("people/", views.people, name="people"),
    path("people/search/", views.person_search, name="person_search"),
    path("import/", views.gedcom_import, name="gedcom_import"),
    path(
        "import/confirm/",
        views.gedcom_import_confirm,
        name="gedcom_import_confirm",
    ),
    path("people/add/", views.person_add, name="person_add"),
    path("people/<str:pk>/", views.person_detail, name="person_detail"),
    path("people/<str:pk>/panel/", views.person_panel, name="person_panel"),
    path("people/<str:pk>/edit/", views.person_edit, name="person_edit"),
    path("people/<str:pk>/events/add/", views.event_add, name="event_add"),
    path(
        "people/<str:pk>/events/<str:event_pk>/edit/",
        views.event_edit,
        name="event_edit",
    ),
    path(
        "people/<str:pk>/events/<str:event_pk>/delete/",
        views.event_delete,
        name="event_delete",
    ),
    path("people/<str:pk>/parents/add/", views.parent_add, name="parent_add"),
    path(
        "people/<str:pk>/parents/link/",
        views.parent_link_existing,
        name="parent_link_existing",
    ),
    path("people/<str:pk>/siblings/add/", views.sibling_add, name="sibling_add"),
    path(
        "people/<str:pk>/siblings/link/",
        views.sibling_link_existing,
        name="sibling_link_existing",
    ),
    path("people/<str:pk>/partners/add/", views.partner_add, name="partner_add"),
    path(
        "people/<str:pk>/partners/link/",
        views.partner_link_existing,
        name="partner_link_existing",
    ),
    path("people/<str:pk>/children/add/", views.child_add, name="child_add"),
    path(
        "people/<str:pk>/children/link/",
        views.child_link_existing,
        name="child_link_existing",
    ),
    path(
        "people/<str:pk>/links/<str:link_pk>/edit/",
        views.parent_link_edit,
        name="parent_link_edit",
    ),
    path(
        "people/<str:pk>/links/<str:link_pk>/delete/",
        views.parent_link_delete,
        name="parent_link_delete",
    ),
    path(
        "people/<str:pk>/partnerships/<str:partnership_pk>/edit/",
        views.partnership_edit,
        name="partnership_edit",
    ),
    path(
        "people/<str:pk>/partnerships/<str:partnership_pk>/delete/",
        views.partnership_delete,
        name="partnership_delete",
    ),
    path("ancestry/", views.ancestry, name="ancestry"),
    path("people/<str:pk>/ancestry/", views.ancestry, name="person_ancestry"),
    path("relationships/", views.relationships, name="relationships"),
    path("timeline/", views.timeline, name="timeline"),
    path("history/", views.history, name="history"),
    path("history/<int:pk>/undo/", views.history_undo, name="history_undo"),
    path("health/", views.health, name="health"),
    path("i18n/", include("django.conf.urls.i18n")),
]
