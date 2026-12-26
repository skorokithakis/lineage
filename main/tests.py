import re

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase
from django.utils import translation

from .editing import EditConflict, edit, undo
from .models import (
    ChangeSet,
    LifeEvent,
    ParentChild,
    Person,
    TreeRecord,
    User,
)


class SmokeTests(TestCase):
    def test_health_returns_ok(self) -> None:
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok")


class TreeTestCase(TestCase):
    def setUp(self) -> None:
        self.editor = User.objects.create_user("editor", role=User.Role.EDITOR)

    def save(self, *records: TreeRecord) -> ChangeSet:
        with edit(self.editor) as editor:
            for record in records:
                editor.save(record)
        return ChangeSet.objects.first()

    def person(self, name: str) -> Person:
        person = Person(given_name=name)
        self.save(person)
        return person

    def link(self, parent: Person, child: Person, kind: str = "biological") -> None:
        self.save(ParentChild(parent=parent, child=child, kind=kind))


class AncestryTests(TreeTestCase):
    def test_cycles_are_rejected_across_link_kinds(self) -> None:
        first, second, third = (self.person(name) for name in "abc")
        self.link(first, second)
        self.link(second, third, "adoptive")
        for parent in (third, first):
            with self.assertRaises(ValidationError):
                self.link(parent, first)

    def test_only_two_biological_parents_but_adoptive_ones_are_extra(self) -> None:
        child, first, second, third = (self.person(name) for name in "abcd")
        self.link(first, child)
        self.link(second, child)
        with self.assertRaises(ValidationError):
            self.link(third, child)
        self.link(third, child, "adoptive")

    def test_birth_order_is_checked_through_people_without_birth_dates(self) -> None:
        grandparent, parent, child = (self.person(name) for name in "abc")
        self.link(grandparent, parent)
        self.link(parent, child)
        self.save(LifeEvent(person=child, kind="birth", year=1950))
        with self.assertRaises(ValidationError):
            self.save(LifeEvent(person=grandparent, kind="birth", year=1960))
        self.save(LifeEvent(person=grandparent, kind="birth", year=1950))

    def test_partial_dates(self) -> None:
        person = self.person("a")
        self.save(LifeEvent(person=person, kind="other", month=2, day=29))
        for date in ({"month": 2}, {"day": 3}, {"year": 1999, "month": 2, "day": 29}):
            with self.subTest(date=date), self.assertRaises(ValidationError):
                self.save(LifeEvent(person=person, kind="other", **date))


class HistoryTests(TreeTestCase):
    def rename(self, person: Person, name: str) -> ChangeSet:
        person.refresh_from_db()
        person.given_name = name
        return self.save(person)

    def test_undo_does_not_overwrite_later_edits_even_with_equal_values(self) -> None:
        person = self.person("a")
        first = self.rename(person, "b")
        self.rename(person, "c")
        self.rename(person, "b")
        with self.assertRaises(EditConflict):
            undo(self.editor, first)
        person.refresh_from_db()
        self.assertEqual(person.given_name, "b")

    def test_edits_can_be_undone_newest_first_and_redone(self) -> None:
        person = self.person("a")
        first = self.rename(person, "b")
        second = self.rename(person, "c")
        undo(self.editor, second)
        undo(self.editor, first)
        person.refresh_from_db()
        self.assertEqual(person.given_name, "a")
        undo(self.editor, ChangeSet.objects.first())
        person.refresh_from_db()
        self.assertEqual(person.given_name, "b")

    def test_stale_copy_cannot_overwrite(self) -> None:
        person = self.person("a")
        stale = Person.objects.get(pk=person.pk)
        self.rename(person, "b")
        stale.surname = "x"
        with self.assertRaises(EditConflict):
            self.save(stale)

    def test_undo_restores_deletion_once(self) -> None:
        person = self.person("a")
        with edit(self.editor) as editor:
            editor.delete(Person.objects.get())
        deletion = ChangeSet.objects.first()
        undo(self.editor, deletion)
        self.assertEqual(Person.objects.get().pk, person.pk)
        with edit(self.editor) as editor:
            editor.delete(Person.objects.get())
        with self.assertRaises(EditConflict):
            undo(self.editor, deletion)

    def test_conflicting_undo_changes_nothing(self) -> None:
        parent, child = Person(given_name="a"), Person(given_name="b")
        creation = self.save(parent, child)
        self.link(parent, self.person("c"))
        with self.assertRaises(EditConflict):
            undo(self.editor, creation)
        self.assertEqual(Person.objects.count(), 3)

    def test_viewers_and_inactive_accounts_cannot_write(self) -> None:
        viewer = User.objects.create_user("viewer")
        inactive = User.objects.create_user(
            "inactive", role=User.Role.ADMIN, is_active=False
        )
        for user in (viewer, inactive):
            with (
                self.subTest(user=user),
                self.assertRaises(PermissionDenied),
                edit(user),
            ):
                pass


class AdminTests(TreeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.administrator = User.objects.create_user(
            "administrator", role=User.Role.ADMIN
        )

    def test_only_administrators_get_in(self) -> None:
        self.client.force_login(self.editor)
        self.assertEqual(self.client.get("/admin/main/person/").status_code, 302)
        self.client.force_login(self.administrator)
        for url in ("person", "lifeevent", "partnership", "parentchild", "user"):
            with self.subTest(url=url):
                response = self.client.get(f"/admin/main/{url}/add/")
                self.assertEqual(response.status_code, 200)

    def test_writes_are_attributed_and_can_be_undone(self) -> None:
        self.client.force_login(self.administrator)
        self.client.post(
            "/admin/main/person/add/", {"given_name": "Ελένη", "surname": ""}
        )
        changeset = ChangeSet.objects.get()
        self.assertEqual(changeset.user, self.administrator)
        self.client.post(
            "/admin/main/changeset/",
            {"action": "undo_selected", "_selected_action": [changeset.pk]},
        )
        self.assertFalse(Person.objects.exists())
        response = self.client.get(f"/admin/main/changeset/{changeset.pk}/change/")
        self.assertContains(response, "Ελένη")

    def test_admin_conflict_retains_submitted_revision_and_requires_reload(
        self,
    ) -> None:
        person = self.person("a")
        other_administrator = User.objects.create_user(
            "administrator2", role=User.Role.ADMIN
        )
        other = Client()
        other.force_login(other_administrator)
        self.client.force_login(self.administrator)
        url = f"/admin/main/person/{person.pk}/change/"
        response = self.client.get(url)
        match = re.search(r'name="revision" value="([^"]+)"', response.content.decode())
        self.assertIsNotNone(match)
        assert match is not None
        stale_revision = match.group(1)
        self.assertEqual(stale_revision, person.revision)

        response = other.post(
            url,
            {
                "given_name": "b",
                "surname": "",
                "sex": "",
                "revision": stale_revision,
            },
        )
        self.assertEqual(response.status_code, 302)
        person.refresh_from_db()
        self.assertEqual(person.given_name, "b")
        new_revision = person.revision
        self.assertNotEqual(new_revision, stale_revision)

        stale_data = {
            "given_name": "c",
            "surname": "",
            "sex": "",
            "revision": stale_revision,
        }
        for _attempt in range(2):
            response = self.client.post(url, stale_data)
            self.assertEqual(response.status_code, 200)
            self.assertContains(
                response, "Somebody else has changed this in the meantime."
            )
            self.assertContains(response, f'name="revision" value="{stale_revision}"')
            person.refresh_from_db()
            self.assertEqual(person.given_name, "b")

        response = self.client.get(url)
        self.assertContains(response, f'name="revision" value="{new_revision}"')
        response = self.client.post(
            url,
            {
                "given_name": "d",
                "surname": "",
                "sex": "",
                "revision": new_revision,
            },
        )
        self.assertEqual(response.status_code, 302)
        person.refresh_from_db()
        self.assertEqual(person.given_name, "d")

    def test_invalid_ancestry_is_a_translated_form_error(self) -> None:
        person = self.person("a")
        self.client.force_login(self.administrator)
        self.client.post("/i18n/setlang/", {"language": "el"})
        response = self.client.post(
            "/admin/main/parentchild/add/",
            {"parent": person.pk, "child": person.pk, "kind": "biological"},
        )
        with translation.override("el"):
            message = translation.gettext("A person cannot be their own ancestor.")
        self.assertNotEqual(message, "A person cannot be their own ancestor.")
        self.assertContains(response, message)
