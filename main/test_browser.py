import re
from contextlib import contextmanager
from unittest import mock

from django.test import Client, TestCase

from . import views
from .editing import edit, undo
from .models import (
    ChangeSet,
    LifeEvent,
    ParentChild,
    Partnership,
    Person,
    TreeRecord,
    User,
)

PASSWORD = "a-strong-test-password"


class BrowserTestCase(TestCase):
    def setUp(self) -> None:
        self.editor = User.objects.create_user(
            "editor", password=PASSWORD, role=User.Role.EDITOR
        )
        self.viewer = User.objects.create_user("viewer", password=PASSWORD)

    def save(self, *records: TreeRecord) -> ChangeSet:
        with edit(self.editor) as editor:
            for record in records:
                editor.save(record)
        changeset = ChangeSet.objects.order_by("-id").first()
        assert changeset is not None
        return changeset

    def person(self, given_name: str, surname: str = "") -> Person:
        person = Person(given_name=given_name, surname=surname)
        self.save(person)
        return person

    def open_details_for(self, response, action: str) -> None:
        self.assertRegex(
            response.content.decode(),
            r'(?s)<details[^>]*\bopen\b[^>]*>.*?action="' + re.escape(action) + '"',
        )


class SignInTests(BrowserTestCase):
    def test_sign_in_form_is_served_at_root_and_replaces_example_title(self) -> None:
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sign in - Lineage")
        self.assertNotContains(response, "example.com")

        for url in ("/people/", "/history/"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.headers["Location"], f"/?next={url}")

        self.assertEqual(self.client.get("/health/").content, b"ok")

    def test_root_sign_in_authenticates_and_logs_out(self) -> None:
        self.person("Ελένη")
        response = self.client.post("/", {"username": "editor", "password": PASSWORD})
        self.assertEqual(response.status_code, 302)
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tree - Lineage")
        self.assertContains(response, "Family tree")
        self.assertContains(response, "Ελένη")
        self.assertContains(self.client.get("/people/"), "Add person")

        response = self.client.post("/logout/")
        self.assertEqual(response.status_code, 302)
        self.assertContains(self.client.get("/"), "Sign in")

    def test_inactive_account_cannot_sign_in(self) -> None:
        User.objects.create_user(
            "inactive", password=PASSWORD, is_active=False, role=User.Role.EDITOR
        )
        response = self.client.post("/", {"username": "inactive", "password": PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Add person")

    def test_safe_next_redirect_only(self) -> None:
        response = self.client.post(
            "/",
            {
                "username": "editor",
                "password": PASSWORD,
                "next": "https://evil.example/",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")


class PeopleTests(BrowserTestCase):
    def test_add_and_search_people_preserves_names(self) -> None:
        self.client.force_login(self.editor)
        response = self.client.post(
            "/people/add/",
            {"given_name": "Ελένη", "surname": "Παπαδοπούλου", "sex": ""},
        )
        person = Person.objects.get()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], f"/people/{person.pk}/")
        self.assertEqual(person.sex, "")
        self.assertEqual(person.given_name, "Ελένη")

        response = self.client.get("/people/")
        self.assertContains(response, "Ελένη Παπαδοπούλου")
        response = self.client.get("/people/", {"q": "Παπαδοπούλου"})
        self.assertContains(response, "Ελένη Παπαδοπούλου")
        self.assertContains(response, "1 match")
        response = self.client.get("/people/", {"q": "John"})
        self.assertNotContains(response, "Ελένη Παπαδοπούλου")
        self.assertContains(response, "No people match your search.")

    def test_search_normalizes_greek_tokens_on_sqlite(self) -> None:
        person = self.person("Ελένη", "Παπαδοπούλου")
        other = self.person("Νίκος", "Παππάς")
        self.client.force_login(self.viewer)
        cases = (
            ("ελένη", person),
            ("ΕΛΕΝΗ", person),
            ("Παπαδοπουλου", person),
            ("ΠΑΠΑΔΟΠΟΥΛΟΥ", person),
            ("Παππάς Νίκος", other),
            ("παππασ", other),
        )
        for query, expected in cases:
            with self.subTest(query=query):
                response = self.client.get("/people/", {"q": query})
                self.assertContains(response, str(expected))
        response = self.client.get("/people/", {"q": "Μαρία"})
        self.assertNotContains(response, "Ελένη Παπαδοπούλου")
        self.assertNotContains(response, "Νίκος Παππάς")

    def test_profile_shows_relatives_columns_and_events_without_dates(self) -> None:
        person = self.person("Ελένη", "Παππά")
        mother = self.person("Μαρία", "Παππά")
        father = self.person("Νίκος", "Παππά")
        sibling = self.person("Γιώργος", "Παππά")
        partner = self.person("Κώστας", "Παππάς")
        child = self.person("Άννα", "Παππά")
        self.save(
            ParentChild(parent=mother, child=person, kind="biological"),
            ParentChild(parent=father, child=person, kind="biological"),
            ParentChild(parent=mother, child=sibling, kind="biological"),
            ParentChild(parent=father, child=sibling, kind="biological"),
            Partnership(
                first_partner=person,
                second_partner=partner,
                kind="marriage",
                start_year=1975,
            ),
            ParentChild(parent=person, child=child, kind="biological"),
            LifeEvent(person=person, kind="birth", year=1950),
            LifeEvent(person=person, kind="death", year=2020),
            LifeEvent(
                person=person,
                kind="other",
                description="Date known only from a letter",
                place="Αθήνα",
            ),
        )

        self.client.force_login(self.viewer)
        response = self.client.get(f"/people/{person.pk}/")
        self.assertEqual(response.status_code, 200)
        for text in (
            "Parents",
            "Siblings",
            "Partners",
            "Children",
            "Life events",
            "Μαρία Παππά",
            "Νίκος Παππά",
            "Γιώργος Παππά",
            "Κώστας Παππάς",
            "Άννα Παππά",
            "Born 1950",
            "Died 2020",
            "Date known only from a letter",
            "Αθήνα",
            "1975",
        ):
            with self.subTest(text=text):
                self.assertContains(response, text)


class EditingTests(BrowserTestCase):
    def test_inline_person_edit_updates_sex_and_rejects_stale_copy(self) -> None:
        person = self.person("Ελένη")
        self.client.force_login(self.editor)
        response = self.client.get(f"/people/{person.pk}/")
        self.assertContains(response, "Edit person")
        stale_revision = person.revision
        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Ελένη",
                "surname": "Παπαδοπούλου",
                "sex": "female",
                "revision": person.revision,
            },
        )
        self.assertEqual(response.status_code, 302)
        person.refresh_from_db()
        self.assertEqual(person.surname, "Παπαδοπούλου")
        self.assertEqual(person.sex, Person.Sex.FEMALE)
        self.assertNotEqual(person.revision, stale_revision)
        self.assertContains(
            self.client.get(f"/people/{person.pk}/"),
            "Sex: Female",
        )

        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Άλλη",
                "surname": "Παπαδοπούλου",
                "sex": "female",
                "revision": stale_revision,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Somebody else has changed this in the meantime.")
        person.refresh_from_db()
        self.assertEqual(person.given_name, "Ελένη")

    def test_adding_parent_partner_and_child_is_one_attributed_change_each(
        self,
    ) -> None:
        person = self.person("Ελένη")
        self.client.force_login(self.editor)

        response = self.client.post(
            f"/people/{person.pk}/parents/add/",
            {
                "given_name": "Μαρία",
                "surname": "",
                "sex": "female",
                "kind": "biological",
            },
        )
        self.assertEqual(response.status_code, 302)
        parent = Person.objects.get(given_name="Μαρία")
        self.assertTrue(
            ParentChild.objects.filter(
                parent=parent, child=person, kind=ParentChild.Kind.BIOLOGICAL
            ).exists()
        )
        self.assertEqual(ChangeSet.objects.order_by("-id").first().changes.count(), 2)

        response = self.client.post(
            f"/people/{person.pk}/partners/add/",
            {
                "given_name": "Νίκος",
                "surname": "Παππάς",
                "sex": "male",
                "kind": "marriage",
                "start_year": "1960",
                "start_month": "",
                "start_day": "",
                "end_year": "",
                "end_month": "",
                "end_day": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        partner = Person.objects.get(given_name="Νίκος")
        partnership = Partnership.objects.get(
            first_partner=person, second_partner=partner
        )
        self.assertEqual(partnership.start_year, 1960)
        self.assertContains(self.client.get(f"/people/{person.pk}/"), "Νίκος Παππάς")

        response = self.client.post(
            f"/people/{person.pk}/children/add/",
            {
                "given_name": "Άννα",
                "surname": "Παππά",
                "sex": "female",
                "kind": "biological",
            },
        )
        self.assertEqual(response.status_code, 302)
        child = Person.objects.get(given_name="Άννα")
        self.assertTrue(ParentChild.objects.filter(parent=person, child=child).exists())

    def test_sibling_creation_selects_shared_parents_and_types(self) -> None:
        person = self.person("Ελένη")
        mother = self.person("Μαρία")
        father = self.person("Νίκος")
        self.save(
            ParentChild(parent=mother, child=person, kind="biological"),
            ParentChild(parent=father, child=person, kind="biological"),
        )
        mother_link = ParentChild.objects.get(parent=mother, child=person)
        father_link = ParentChild.objects.get(parent=father, child=person)
        self.client.force_login(self.editor)

        response = self.client.post(
            f"/people/{person.pk}/siblings/add/",
            {
                "given_name": "Γιώργος",
                "surname": "Παππάς",
                "sex": "male",
                f"parent_{mother_link.pk}": "biological",
                f"parent_{father_link.pk}": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        sibling = Person.objects.get(given_name="Γιώργος")
        kinds = dict(
            ParentChild.objects.filter(child=sibling).values_list("parent_id", "kind")
        )
        self.assertEqual(kinds, {mother.pk: "biological"})
        self.assertEqual(ChangeSet.objects.order_by("-id").first().changes.count(), 2)
        self.assertContains(self.client.get(f"/people/{person.pk}/"), "Γιώργος Παππάς")
        self.assertContains(self.client.get(f"/people/{sibling.pk}/"), "Ελένη")

        response = self.client.post(
            f"/people/{person.pk}/siblings/add/",
            {
                "given_name": "Άννα",
                "surname": "Παππά",
                "sex": "female",
                f"parent_{mother_link.pk}": "biological",
                f"parent_{father_link.pk}": "adoptive",
            },
        )
        self.assertEqual(response.status_code, 302)
        second_sibling = Person.objects.get(given_name="Άννα")
        kinds = dict(
            ParentChild.objects.filter(child=second_sibling).values_list(
                "parent_id", "kind"
            )
        )
        self.assertEqual(kinds, {mother.pk: "biological", father.pk: "adoptive"})

    def test_sibling_creation_rechecks_deletion_before_lock_acquisition(
        self,
    ) -> None:
        person = self.person("Ελένη")
        mother = self.person("Μαρία")
        link = ParentChild(parent=mother, child=person, kind="biological")
        self.save(link)
        other = User.objects.create_user("editor2", role=User.Role.EDITOR)
        self.client.force_login(self.editor)

        @contextmanager
        def deleting_edit(user, undoes=None):
            with edit(other) as editor:
                editor.delete(ParentChild.objects.get(pk=link.pk))
            with edit(user, undoes) as editor:
                yield editor

        before_people = Person.objects.count()
        before_changes = ChangeSet.objects.count()
        with mock.patch.object(views, "edit", deleting_edit):
            response = self.client.post(
                f"/people/{person.pk}/siblings/add/",
                {
                    "given_name": "Γιώργος",
                    "surname": "",
                    "sex": "",
                    f"parent_{link.pk}": "biological",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Somebody else has changed this in the meantime.")
        self.assertEqual(Person.objects.count(), before_people)
        self.assertFalse(Person.objects.filter(given_name="Γιώργος").exists())
        self.assertFalse(
            ParentChild.objects.filter(child__given_name="Γιώργος").exists()
        )
        self.assertEqual(ChangeSet.objects.count(), before_changes + 1)

    def test_sibling_creation_rejects_deleted_source_parent_link(self) -> None:
        person = self.person("Ελένη")
        mother = self.person("Μαρία")
        father = self.person("Νίκος")
        self.save(
            ParentChild(parent=mother, child=person, kind="biological"),
            ParentChild(parent=father, child=person, kind="biological"),
        )
        mother_link = ParentChild.objects.get(parent=mother, child=person)
        father_link = ParentChild.objects.get(parent=father, child=person)
        data = {
            "given_name": "Γιώργος",
            "surname": "",
            "sex": "",
            f"parent_{mother_link.pk}": "biological",
            f"parent_{father_link.pk}": "biological",
        }
        with edit(self.editor) as editor:
            editor.delete(ParentChild.objects.get(pk=mother_link.pk))
        before_people = Person.objects.count()
        before_changes = ChangeSet.objects.count()
        self.client.force_login(self.editor)
        response = self.client.post(f"/people/{person.pk}/siblings/add/", data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Somebody else has changed this in the meantime.")
        self.assertEqual(Person.objects.count(), before_people)
        self.assertEqual(ChangeSet.objects.count(), before_changes)
        self.assertFalse(Person.objects.filter(given_name="Γιώργος").exists())
        self.open_details_for(response, f"/people/{person.pk}/siblings/add/")

    def test_sibling_creation_requires_at_least_one_shared_parent(self) -> None:
        person = self.person("Ελένη")
        mother = self.person("Μαρία")
        self.save(ParentChild(parent=mother, child=person, kind="biological"))
        mother_link = ParentChild.objects.get(parent=mother, child=person)
        before_people = Person.objects.count()
        before_changes = ChangeSet.objects.count()
        self.client.force_login(self.editor)
        response = self.client.post(
            f"/people/{person.pk}/siblings/add/",
            {
                "given_name": "Γιώργος",
                "surname": "",
                "sex": "",
                f"parent_{mother_link.pk}": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Select at least one shared parent.")
        self.assertEqual(Person.objects.count(), before_people)
        self.assertEqual(ChangeSet.objects.count(), before_changes)
        self.open_details_for(response, f"/people/{person.pk}/siblings/add/")

    def test_adding_sibling_without_parents_is_refused(self) -> None:
        person = self.person("Ελένη")
        before_people = Person.objects.count()
        before_changes = ChangeSet.objects.count()
        self.client.force_login(self.editor)
        response = self.client.post(
            f"/people/{person.pk}/siblings/add/",
            {"given_name": "Γιώργος", "surname": "", "sex": ""},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add a parent first.")
        self.assertEqual(Person.objects.count(), before_people)
        self.assertEqual(ChangeSet.objects.count(), before_changes)

    def test_invalid_relative_addition_rolls_back_new_person(self) -> None:
        person = self.person("Ελένη")
        first = self.person("Μαρία")
        second = self.person("Νίκος")
        self.save(
            ParentChild(parent=first, child=person, kind="biological"),
            ParentChild(parent=second, child=person, kind="biological"),
        )
        before_people = Person.objects.count()
        before_changes = ChangeSet.objects.count()
        self.client.force_login(self.editor)
        response = self.client.post(
            f"/people/{person.pk}/parents/add/",
            {"given_name": "Τρίτος", "surname": "", "sex": "", "kind": "biological"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "A person cannot have more than two biological parents."
        )
        self.assertEqual(Person.objects.count(), before_people)
        self.assertEqual(ChangeSet.objects.count(), before_changes)

    def test_life_event_add_edit_delete_and_validation(self) -> None:
        person = self.person("Ελένη")
        self.client.force_login(self.editor)

        response = self.client.post(
            f"/people/{person.pk}/events/add/",
            {
                "kind": "other",
                "description": "Moved to Thessaloniki",
                "place": "",
                "year": "",
                "month": "",
                "day": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        event = LifeEvent.objects.get(person=person)
        self.assertContains(
            self.client.get(f"/people/{person.pk}/"), "Moved to Thessaloniki"
        )

        response = self.client.post(
            f"/people/{person.pk}/events/{event.pk}/edit/",
            {
                "kind": "other",
                "description": "Stayed in Thessaloniki",
                "place": "",
                "year": "1980",
                "month": "",
                "day": "",
                "revision": event.revision,
            },
        )
        self.assertEqual(response.status_code, 302)
        event.refresh_from_db()
        self.assertEqual(event.description, "Stayed in Thessaloniki")
        self.assertEqual(event.year, 1980)

        response = self.client.post(
            f"/people/{person.pk}/events/add/",
            {
                "kind": "other",
                "description": "",
                "place": "",
                "year": "",
                "month": "2",
                "day": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A month needs a year or a day.")
        self.assertEqual(LifeEvent.objects.filter(person=person).count(), 1)

        response = self.client.post(
            f"/people/{person.pk}/events/add/",
            {
                "kind": "birth",
                "description": "",
                "place": "",
                "year": "1910",
                "month": "",
                "day": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.post(
            f"/people/{person.pk}/events/add/",
            {
                "kind": "birth",
                "description": "",
                "place": "",
                "year": "1911",
                "month": "",
                "day": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This person already has an event of this kind.")
        self.assertEqual(
            LifeEvent.objects.filter(person=person, kind="birth").count(), 1
        )

        response = self.client.post(
            f"/people/{person.pk}/events/{event.pk}/delete/",
            {"revision": event.revision},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(LifeEvent.objects.filter(pk=event.pk).exists())


class InvalidFormTests(BrowserTestCase):
    def test_invalid_february_dates_show_errors_and_saved_records(self) -> None:
        person = self.person("Ελένη")
        other = self.person("Νίκος")
        event = LifeEvent(
            person=person,
            kind="residence",
            description="Saved description",
            year=1900,
            month=1,
            day=2,
        )
        partnership = Partnership(
            first_partner=person,
            second_partner=other,
            kind="marriage",
            start_year=1950,
            start_month=3,
            start_day=4,
        )
        self.save(event, partnership)
        self.client.force_login(self.editor)

        response = self.client.post(
            f"/people/{person.pk}/events/{event.pk}/edit/",
            {
                "kind": "residence",
                "description": "Unsaved change",
                "place": "",
                "year": "2025",
                "month": "2",
                "day": "31",
                "date_text": "",
                "revision": event.revision,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This date does not exist.")
        self.assertContains(response, "Saved description")
        self.assertContains(response, 'value="Unsaved change"')
        self.open_details_for(response, f"/people/{person.pk}/events/{event.pk}/edit/")
        event.refresh_from_db()
        self.assertEqual(event.year, 1900)
        self.assertEqual(event.description, "Saved description")

        response = self.client.post(
            f"/people/{person.pk}/partnerships/{partnership.pk}/edit/",
            {
                "kind": "partnership",
                "start_year": "2025",
                "start_month": "2",
                "start_day": "31",
                "end_year": "",
                "end_month": "",
                "end_day": "",
                "revision": partnership.revision,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This date does not exist.")
        self.assertContains(response, "1950")
        self.assertContains(response, 'value="2025"')
        self.open_details_for(
            response, f"/people/{person.pk}/partnerships/{partnership.pk}/edit/"
        )
        partnership.refresh_from_db()
        self.assertEqual(partnership.start_year, 1950)
        self.assertEqual(partnership.kind, Partnership.Kind.MARRIAGE)

    def test_rejected_disclosure_keeps_values_errors_revision_and_unique_ids(
        self,
    ) -> None:
        person = self.person("Ελένη")
        parent = self.person("Μαρία")
        child = self.person("Άννα")
        partner = self.person("Νίκος")
        first_event = LifeEvent(person=person, kind="birth", year=1900)
        second_event = LifeEvent(person=person, kind="residence", year=1950)
        self.save(
            ParentChild(parent=parent, child=person, kind="biological"),
            ParentChild(parent=person, child=child, kind="biological"),
            Partnership(first_partner=person, second_partner=partner, kind="marriage"),
            first_event,
            second_event,
        )
        self.client.force_login(self.editor)
        profile = self.client.get(f"/people/{person.pk}/")
        self.assertEqual(profile.status_code, 200)
        ids = re.findall(r'\bid="([^"]+)"', profile.content.decode())
        self.assertEqual(len(ids), len(set(ids)))

        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Submitted",
                "surname": "x" * 201,
                "sex": "female",
                "revision": person.revision,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="Submitted"')
        self.assertContains(response, f'value="{person.revision}"')
        self.open_details_for(response, f"/people/{person.pk}/edit/")
        self.assertTrue(response.context["person_form"].errors)
        self.assertEqual(response.context["person"].given_name, "Ελένη")

        response = self.client.post(
            f"/people/{person.pk}/events/add/",
            {
                "kind": "other",
                "description": "Draft event",
                "place": "",
                "year": "2025",
                "month": "2",
                "day": "31",
                "date_text": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This date does not exist.")
        self.assertContains(response, 'value="Draft event"')
        self.assertTrue(response.context["event_add_form"].errors)
        self.open_details_for(response, f"/people/{person.pk}/events/add/")
        ids = re.findall(r'\bid="([^"]+)"', response.content.decode())
        self.assertEqual(len(ids), len(set(ids)))


class ConflictTests(BrowserTestCase):
    def other_editor(self) -> Client:
        editor = User.objects.create_user(
            "editor2", password=PASSWORD, role=User.Role.EDITOR
        )
        client = Client()
        client.force_login(editor)
        return client

    def test_two_editor_conflict_retains_revision_and_requires_reload(self) -> None:
        person = self.person("Ελένη")
        stale_revision = person.revision
        self.client.force_login(self.editor)
        other = self.other_editor()
        response = other.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Νέα",
                "surname": "",
                "sex": "",
                "revision": stale_revision,
            },
        )
        self.assertEqual(response.status_code, 302)
        person.refresh_from_db()
        new_revision = person.revision
        self.assertNotEqual(new_revision, stale_revision)

        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "x" * 201,
                "surname": "",
                "sex": "",
                "revision": stale_revision,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'name="revision" value="{stale_revision}"')
        self.assertNotContains(response, f'name="revision" value="{new_revision}"')

        stale_data = {
            "given_name": "Προσπάθεια",
            "surname": "",
            "sex": "",
            "revision": stale_revision,
        }
        for _attempt in range(2):
            response = self.client.post(f"/people/{person.pk}/edit/", stale_data)
            self.assertEqual(response.status_code, 200)
            self.assertContains(
                response, "Somebody else has changed this in the meantime."
            )
            self.assertContains(response, f'name="revision" value="{stale_revision}"')
            person.refresh_from_db()
            self.assertEqual(person.given_name, "Νέα")

        response = self.client.get(f"/people/{person.pk}/")
        self.assertContains(response, f'name="revision" value="{new_revision}"')
        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Τελικά",
                "surname": "",
                "sex": "",
                "revision": new_revision,
            },
        )
        self.assertEqual(response.status_code, 302)
        person.refresh_from_db()
        self.assertEqual(person.given_name, "Τελικά")

    def test_event_conflict_retains_submitted_revision(self) -> None:
        person = self.person("Ελένη")
        event = LifeEvent(
            person=person, kind="other", description="Initial", date_text="ABT 1900"
        )
        self.save(event)
        stale_revision = event.revision
        self.client.force_login(self.editor)
        other = self.other_editor()
        response = other.post(
            f"/people/{person.pk}/events/{event.pk}/edit/",
            {
                "kind": "other",
                "description": "Other",
                "place": "",
                "year": "",
                "month": "",
                "day": "",
                "date_text": "ABT 1900",
                "revision": stale_revision,
            },
        )
        self.assertEqual(response.status_code, 302)
        event.refresh_from_db()
        new_revision = event.revision
        self.assertNotEqual(new_revision, stale_revision)
        stale_data = {
            "kind": "other",
            "description": "Mine",
            "place": "",
            "year": "",
            "month": "",
            "day": "",
            "date_text": "ABT 1900",
            "revision": stale_revision,
        }
        for _attempt in range(2):
            response = self.client.post(
                f"/people/{person.pk}/events/{event.pk}/edit/", stale_data
            )
            self.assertEqual(response.status_code, 200)
            self.assertContains(
                response, "Somebody else has changed this in the meantime."
            )
            self.assertContains(response, f'name="revision" value="{stale_revision}"')
            event.refresh_from_db()
            self.assertEqual(event.description, "Other")
        response = self.client.post(
            f"/people/{person.pk}/events/{event.pk}/edit/",
            {
                **stale_data,
                "description": "Final",
                "revision": new_revision,
            },
        )
        self.assertEqual(response.status_code, 302)
        event.refresh_from_db()
        self.assertEqual(event.description, "Final")
        self.assertEqual(event.date_text, "ABT 1900")


class RelationshipEditingTests(BrowserTestCase):
    def test_link_existing_parent_child_sibling_and_partner(self) -> None:
        person = self.person("Ελένη")
        existing_parent = self.person("Μαρία")
        existing_child = self.person("Άννα")
        existing_partner = self.person("Νίκος")
        existing_sibling = self.person("Γιώργος")
        self.client.force_login(self.editor)

        response = self.client.post(
            f"/people/{person.pk}/parents/link/",
            {"person": existing_parent.pk, "kind": "biological"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            ParentChild.objects.filter(
                parent=existing_parent, child=person, kind="biological"
            ).exists()
        )
        self.assertEqual(ChangeSet.objects.order_by("-id").first().user, self.editor)
        parent_link = ParentChild.objects.get(parent=existing_parent, child=person)

        response = self.client.post(
            f"/people/{person.pk}/children/link/",
            {"person": existing_child.pk, "kind": "adoptive"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            ParentChild.objects.filter(
                parent=person, child=existing_child, kind="adoptive"
            ).exists()
        )

        response = self.client.post(
            f"/people/{person.pk}/siblings/link/",
            {
                "person": existing_sibling.pk,
                f"parent_{parent_link.pk}": "biological",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            ParentChild.objects.filter(
                parent=existing_parent, child=existing_sibling, kind="biological"
            ).exists()
        )

        response = self.client.post(
            f"/people/{person.pk}/partners/link/",
            {
                "person": existing_partner.pk,
                "kind": "marriage",
                "start_year": "1950",
                "start_month": "",
                "start_day": "",
                "end_year": "",
                "end_month": "",
                "end_day": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        partnership = Partnership.objects.get(
            first_partner=person, second_partner=existing_partner
        )
        self.assertEqual(partnership.start_year, 1950)
        self.assertEqual(partnership.kind, Partnership.Kind.MARRIAGE)

    def test_linking_existing_sibling_preserves_links_and_selects_parents(
        self,
    ) -> None:
        person = self.person("Ελένη")
        mother = self.person("Μαρία")
        father = self.person("Νίκος")
        existing = self.person("Γιώργος")
        other_parent = self.person("Άλλος")
        mother_link = ParentChild(parent=mother, child=person, kind="biological")
        father_link = ParentChild(parent=father, child=person, kind="biological")
        existing_mother_link = ParentChild(
            parent=mother, child=existing, kind="biological"
        )
        existing_other_link = ParentChild(
            parent=other_parent, child=existing, kind="adoptive"
        )
        self.save(
            mother_link,
            father_link,
            existing_mother_link,
            existing_other_link,
        )
        self.client.force_login(self.editor)

        response = self.client.post(
            f"/people/{person.pk}/siblings/link/",
            {
                "person": existing.pk,
                f"parent_{mother_link.pk}": "adoptive",
                f"parent_{father_link.pk}": "biological",
            },
        )
        self.assertEqual(response.status_code, 302)
        links = dict(
            ParentChild.objects.filter(child=existing).values_list("parent_id", "kind")
        )
        self.assertEqual(
            links,
            {
                mother.pk: "biological",
                father.pk: "biological",
                other_parent.pk: "adoptive",
            },
        )
        self.assertTrue(ParentChild.objects.filter(pk=existing_mother_link.pk).exists())
        self.assertTrue(ParentChild.objects.filter(pk=existing_other_link.pk).exists())
        self.assertContains(self.client.get(f"/people/{person.pk}/"), "Γιώργος")
        self.assertContains(self.client.get(f"/people/{existing.pk}/"), "Ελένη")

    def test_linking_existing_half_sibling_preserves_existing_links(self) -> None:
        person = self.person("Ελένη")
        mother = self.person("Μαρία")
        father = self.person("Νίκος")
        existing = self.person("Γιώργος")
        other_parent = self.person("Άλλος")
        mother_link = ParentChild(parent=mother, child=person, kind="biological")
        father_link = ParentChild(parent=father, child=person, kind="biological")
        existing_other_link = ParentChild(
            parent=other_parent, child=existing, kind="biological"
        )
        self.save(mother_link, father_link, existing_other_link)
        self.client.force_login(self.editor)
        response = self.client.post(
            f"/people/{person.pk}/siblings/link/",
            {
                "person": existing.pk,
                f"parent_{mother_link.pk}": "biological",
                f"parent_{father_link.pk}": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        links = dict(
            ParentChild.objects.filter(child=existing).values_list("parent_id", "kind")
        )
        self.assertEqual(
            links,
            {
                other_parent.pk: "biological",
                mother.pk: "biological",
            },
        )
        self.assertFalse(
            ParentChild.objects.filter(parent=father, child=existing).exists()
        )
        self.assertTrue(ParentChild.objects.filter(pk=existing_other_link.pk).exists())
        self.assertContains(self.client.get(f"/people/{person.pk}/"), "Γιώργος")
        self.assertContains(self.client.get(f"/people/{existing.pk}/"), "Ελένη")

    def test_sibling_link_rechecks_deletion_before_lock_acquisition(self) -> None:
        person = self.person("Ελένη")
        mother = self.person("Μαρία")
        existing = self.person("Γιώργος")
        link = ParentChild(parent=mother, child=person, kind="biological")
        self.save(link)
        other = User.objects.create_user("editor2", role=User.Role.EDITOR)
        self.client.force_login(self.editor)

        @contextmanager
        def deleting_edit(user, undoes=None):
            with edit(other) as editor:
                editor.delete(ParentChild.objects.get(pk=link.pk))
            with edit(user, undoes) as editor:
                yield editor

        before_changes = ChangeSet.objects.count()
        with mock.patch.object(views, "edit", deleting_edit):
            response = self.client.post(
                f"/people/{person.pk}/siblings/link/",
                {
                    "person": existing.pk,
                    f"parent_{link.pk}": "biological",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Somebody else has changed this in the meantime.")
        self.assertEqual(ParentChild.objects.count(), 0)
        self.assertFalse(ParentChild.objects.filter(child=existing).exists())
        self.assertEqual(ChangeSet.objects.count(), before_changes + 1)

    def test_linking_existing_sibling_rejects_deleted_source_parent_link(
        self,
    ) -> None:
        person = self.person("Ελένη")
        mother = self.person("Μαρία")
        father = self.person("Νίκος")
        existing = self.person("Γιώργος")
        self.save(
            ParentChild(parent=mother, child=person, kind="biological"),
            ParentChild(parent=father, child=person, kind="biological"),
        )
        mother_link = ParentChild.objects.get(parent=mother, child=person)
        father_link = ParentChild.objects.get(parent=father, child=person)
        data = {
            "person": existing.pk,
            f"parent_{mother_link.pk}": "biological",
            f"parent_{father_link.pk}": "biological",
        }
        with edit(self.editor) as editor:
            editor.delete(ParentChild.objects.get(pk=mother_link.pk))
        before_links = ParentChild.objects.count()
        before_changes = ChangeSet.objects.count()
        self.client.force_login(self.editor)
        response = self.client.post(f"/people/{person.pk}/siblings/link/", data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Somebody else has changed this in the meantime.")
        self.assertEqual(ParentChild.objects.count(), before_links)
        self.assertEqual(ChangeSet.objects.count(), before_changes)
        self.assertFalse(
            ParentChild.objects.filter(parent=father, child=existing).exists()
        )
        self.open_details_for(response, f"/people/{person.pk}/siblings/link/")

    def test_linking_existing_sibling_rechecks_existing_target_links(
        self,
    ) -> None:
        person = self.person("Ελένη")
        mother = self.person("Μαρία")
        existing = self.person("Γιώργος")
        source_link = ParentChild(parent=mother, child=person, kind="biological")
        self.save(source_link)
        with edit(self.editor) as editor:
            editor.save(ParentChild(parent=mother, child=existing, kind="adoptive"))
        before_changes = ChangeSet.objects.count()
        self.client.force_login(self.editor)
        response = self.client.post(
            f"/people/{person.pk}/siblings/link/",
            {
                "person": existing.pk,
                f"parent_{source_link.pk}": "biological",
            },
        )
        self.assertEqual(response.status_code, 302)
        links = list(
            ParentChild.objects.filter(parent=mother, child=existing).values_list(
                "kind", flat=True
            )
        )
        self.assertEqual(links, ["adoptive"])
        self.assertEqual(ChangeSet.objects.count(), before_changes)

    def test_linking_existing_sibling_requires_selected_shared_parent(self) -> None:
        person = self.person("Ελένη")
        mother = self.person("Μαρία")
        existing = self.person("Γιώργος")
        parent_link = ParentChild(parent=mother, child=person, kind="biological")
        existing_link = ParentChild(parent=mother, child=existing, kind="biological")
        self.save(parent_link, existing_link)
        before_changes = ChangeSet.objects.count()
        self.client.force_login(self.editor)
        response = self.client.post(
            f"/people/{person.pk}/siblings/link/",
            {
                "person": existing.pk,
                f"parent_{parent_link.pk}": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Select at least one shared parent.")
        self.assertEqual(ChangeSet.objects.count(), before_changes)
        self.assertEqual(ParentChild.objects.filter(child=existing).count(), 1)
        self.assertTrue(ParentChild.objects.filter(pk=existing_link.pk).exists())
        self.open_details_for(response, f"/people/{person.pk}/siblings/link/")

    def test_linking_existing_invalid_relationships_changes_nothing(self) -> None:
        person = self.person("Ελένη")
        first = self.person("Μαρία")
        second = self.person("Νίκος")
        third = self.person("Τρίτη")
        child = self.person("Άννα")
        partner = self.person("Κώστας")
        self.save(
            ParentChild(parent=first, child=person, kind="biological"),
            ParentChild(parent=second, child=person, kind="biological"),
            ParentChild(parent=person, child=child, kind="biological"),
        )
        before_people = Person.objects.count()
        before_links = ParentChild.objects.count()
        before_changes = ChangeSet.objects.count()
        self.client.force_login(self.editor)

        response = self.client.post(
            f"/people/{person.pk}/parents/link/",
            {"person": third.pk, "kind": "biological"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "A person cannot have more than two biological parents."
        )
        self.assertEqual(ParentChild.objects.count(), before_links)

        response = self.client.post(
            f"/people/{person.pk}/children/link/",
            {"person": first.pk, "kind": "biological"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A person cannot be their own ancestor.")
        self.assertEqual(ParentChild.objects.count(), before_links)

        response = self.client.post(
            f"/people/{person.pk}/partners/link/",
            {
                "person": partner.pk,
                "kind": "marriage",
                "start_year": "1960",
                "start_month": "",
                "start_day": "",
                "end_year": "1950",
                "end_month": "",
                "end_day": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A partnership cannot end before it starts.")
        self.assertFalse(Partnership.objects.exists())
        self.assertEqual(Person.objects.count(), before_people)
        self.assertEqual(ChangeSet.objects.count(), before_changes)

    def test_edit_and_delete_links_and_partnerships_are_attributed(self) -> None:
        person = self.person("Ελένη")
        parent = self.person("Μαρία")
        partner = self.person("Νίκος")
        link = ParentChild(parent=parent, child=person, kind="biological")
        partnership = Partnership(
            first_partner=person,
            second_partner=partner,
            kind="marriage",
            start_year=1950,
        )
        self.save(link, partnership)
        self.client.force_login(self.editor)
        profile = self.client.get(f"/people/{person.pk}/")
        self.assertContains(profile, f"/people/{person.pk}/links/{link.pk}/edit/")
        self.assertContains(
            profile, f"/people/{person.pk}/partnerships/{partnership.pk}/edit/"
        )

        response = self.client.post(
            f"/people/{person.pk}/links/{link.pk}/edit/",
            {"kind": "adoptive", "revision": link.revision},
        )
        self.assertEqual(response.status_code, 302)
        link.refresh_from_db()
        self.assertEqual(link.kind, ParentChild.Kind.ADOPTIVE)
        self.assertEqual(ChangeSet.objects.order_by("-id").first().user, self.editor)

        response = self.client.post(
            f"/people/{person.pk}/partnerships/{partnership.pk}/edit/",
            {
                "kind": "partnership",
                "start_year": "1951",
                "start_month": "2",
                "start_day": "",
                "end_year": "1960",
                "end_month": "",
                "end_day": "",
                "revision": partnership.revision,
            },
        )
        self.assertEqual(response.status_code, 302)
        partnership.refresh_from_db()
        self.assertEqual(partnership.kind, Partnership.Kind.PARTNERSHIP)
        self.assertEqual(partnership.start_year, 1951)
        self.assertEqual(partnership.end_year, 1960)

        response = self.client.post(
            f"/people/{person.pk}/links/{link.pk}/delete/",
            {"revision": link.revision},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ParentChild.objects.filter(pk=link.pk).exists())
        self.assertEqual(Person.objects.count(), 3)
        deletion = ChangeSet.objects.order_by("-id").first()
        assert deletion is not None
        undo(self.editor, deletion)
        self.assertTrue(ParentChild.objects.filter(pk=link.pk).exists())

        partnership.refresh_from_db()
        response = self.client.post(
            f"/people/{person.pk}/partnerships/{partnership.pk}/delete/",
            {"revision": partnership.revision},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Partnership.objects.filter(pk=partnership.pk).exists())
        self.assertEqual(Person.objects.count(), 3)

    def test_stale_link_or_partnership_change_or_delete_is_refused(self) -> None:
        person = self.person("Ελένη")
        parent = self.person("Μαρία")
        partner = self.person("Νίκος")
        link = ParentChild(parent=parent, child=person, kind="biological")
        partnership = Partnership(
            first_partner=person,
            second_partner=partner,
            kind="marriage",
        )
        self.save(link, partnership)
        stale_link_revision = link.revision
        stale_partnership_revision = partnership.revision
        link.kind = ParentChild.Kind.ADOPTIVE
        self.save(link)
        partnership.kind = Partnership.Kind.PARTNERSHIP
        self.save(partnership)
        self.client.force_login(self.editor)

        response = self.client.post(
            f"/people/{person.pk}/links/{link.pk}/edit/",
            {"kind": "biological", "revision": stale_link_revision},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Somebody else has changed this in the meantime.")
        self.assertContains(response, f'name="revision" value="{stale_link_revision}"')
        link.refresh_from_db()
        self.assertEqual(link.kind, ParentChild.Kind.ADOPTIVE)

        response = self.client.post(
            f"/people/{person.pk}/links/{link.pk}/delete/",
            {"revision": stale_link_revision},
            follow=True,
        )
        self.assertContains(response, "Somebody else has changed this in the meantime.")
        self.assertTrue(ParentChild.objects.filter(pk=link.pk).exists())

        response = self.client.post(
            f"/people/{person.pk}/partnerships/{partnership.pk}/delete/",
            {"revision": stale_partnership_revision},
            follow=True,
        )
        self.assertContains(response, "Somebody else has changed this in the meantime.")
        self.assertTrue(Partnership.objects.filter(pk=partnership.pk).exists())

    def test_invalid_link_correction_and_foreign_link_are_refused(self) -> None:
        person = self.person("Ελένη")
        first = self.person("Μαρία")
        second = self.person("Νίκος")
        third = self.person("Τρίτη")
        outsider = self.person("Ξένος")
        links = [
            ParentChild(parent=first, child=person, kind="biological"),
            ParentChild(parent=second, child=person, kind="biological"),
            ParentChild(parent=third, child=person, kind="adoptive"),
        ]
        self.save(*links)
        adoptive_link = links[2]
        self.client.force_login(self.editor)
        response = self.client.post(
            f"/people/{person.pk}/links/{adoptive_link.pk}/edit/",
            {"kind": "biological", "revision": adoptive_link.revision},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "A person cannot have more than two biological parents."
        )
        adoptive_link.refresh_from_db()
        self.assertEqual(adoptive_link.kind, ParentChild.Kind.ADOPTIVE)

        response = self.client.post(
            f"/people/{outsider.pk}/links/{adoptive_link.pk}/delete/",
            {"revision": adoptive_link.revision},
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(ParentChild.objects.filter(pk=adoptive_link.pk).exists())


class HistoryTests(BrowserTestCase):
    def test_large_import_history_summary_is_compact_and_undoable(self) -> None:
        with edit(self.editor) as editor:
            for index in range(60):
                person = Person(given_name=f"Person {index:02d}")
                editor.save(person)
                if index < 2:
                    editor.save(LifeEvent(person=person, kind="other"))
        self.client.force_login(self.editor)
        response = self.client.get("/history/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Added: 2 life events, 60 people")
        self.assertContains(response, "Added:", count=1)
        self.assertNotContains(response, "Person 00")

        changeset = ChangeSet.objects.get()
        response = self.client.post(f"/history/{changeset.pk}/undo/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Person.objects.count(), 0)
        self.assertEqual(ChangeSet.objects.count(), 2)
        response = self.client.get("/history/")
        self.assertContains(response, "Deleted: 2 life events, 60 people")
        self.assertContains(response, f"Undo of #{changeset.pk}")

    def test_undo_conflict_keeps_later_edit(self) -> None:
        person = self.person("a")
        creation = ChangeSet.objects.get()
        person.given_name = "b"
        self.save(person)
        self.client.force_login(self.editor)
        response = self.client.post(f"/history/{creation.pk}/undo/", follow=True)
        self.assertContains(
            response,
            "This cannot be undone because of later changes to the same records.",
        )
        person.refresh_from_db()
        self.assertEqual(person.given_name, "b")


class PermissionsTests(BrowserTestCase):
    def test_viewer_reads_but_cannot_change_anything(self) -> None:
        person = self.person("Ελένη")
        event = LifeEvent(person=person, kind="other", description="Note")
        self.save(event)
        changeset = ChangeSet.objects.order_by("-id").first()
        assert changeset is not None
        self.client.force_login(self.viewer)
        for url in ("/people/", f"/people/{person.pk}/", "/history/"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        profile = self.client.get(f"/people/{person.pk}/")
        for form_text in (
            "Edit person",
            "Add life event",
            "Add parent",
            "Link existing parent",
            "Undo",
        ):
            with self.subTest(form_text=form_text):
                self.assertNotContains(profile, form_text)

        posts: tuple[tuple[str, dict[str, str]], ...] = (
            ("/people/add/", {"given_name": "X"}),
            (
                f"/people/{person.pk}/edit/",
                {
                    "given_name": "X",
                    "surname": "",
                    "sex": "",
                    "revision": person.revision,
                },
            ),
            (
                f"/people/{person.pk}/events/add/",
                {
                    "kind": "other",
                    "description": "",
                    "place": "",
                    "year": "",
                    "month": "",
                    "day": "",
                },
            ),
            (
                f"/people/{person.pk}/events/{event.pk}/edit/",
                {
                    "kind": "other",
                    "description": "Changed",
                    "place": "",
                    "year": "",
                    "month": "",
                    "day": "",
                    "revision": event.revision,
                },
            ),
            (
                f"/people/{person.pk}/events/{event.pk}/delete/",
                {"revision": event.revision},
            ),
            (
                f"/people/{person.pk}/parents/add/",
                {"given_name": "X", "surname": "", "sex": "", "kind": "biological"},
            ),
            (f"/people/{person.pk}/parents/link/", {}),
            (f"/people/{person.pk}/siblings/link/", {}),
            (f"/people/{person.pk}/children/link/", {}),
            (f"/people/{person.pk}/partners/link/", {}),
            (
                f"/people/{person.pk}/siblings/add/",
                {"given_name": "X", "surname": "", "sex": ""},
            ),
            (
                f"/people/{person.pk}/partners/add/",
                {
                    "given_name": "X",
                    "surname": "",
                    "sex": "",
                    "kind": "marriage",
                    "start_year": "",
                    "start_month": "",
                    "start_day": "",
                    "end_year": "",
                    "end_month": "",
                    "end_day": "",
                },
            ),
            (
                f"/people/{person.pk}/children/add/",
                {"given_name": "X", "surname": "", "sex": "", "kind": "biological"},
            ),
            (f"/people/{person.pk}/links/link/delete/", {}),
            (f"/people/{person.pk}/links/link/edit/", {}),
            (f"/people/{person.pk}/partnerships/partnership/delete/", {}),
            (f"/people/{person.pk}/partnerships/partnership/edit/", {}),
            (f"/history/{changeset.pk}/undo/", {}),
        )
        for url, data in posts:
            with self.subTest(url=url):
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 403)
        self.assertEqual(Person.objects.count(), 1)
        person.refresh_from_db()
        self.assertEqual(person.given_name, "Ελένη")
        event.refresh_from_db()
        self.assertEqual(event.description, "Note")


class LanguageTests(BrowserTestCase):
    def test_language_switch_translates_interface_and_preserves_names(self) -> None:
        person = self.person("Ελένη", "Παππά")
        self.client.force_login(self.editor)
        response = self.client.post(
            "/i18n/setlang/", {"language": "el", "next": "/people/"}
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.get("/people/")
        self.assertContains(response, "Άτομα")
        self.assertContains(response, "Προσθήκη ατόμου")
        self.assertContains(response, "Ελένη Παππά")
        response = self.client.get(f"/people/{person.pk}/")
        self.assertContains(response, "Γονείς")
        self.assertContains(response, "Ελένη Παππά")
        self.assertContains(response, "Γεγονότα ζωής")

        response = self.client.post("/logout/")
        self.assertEqual(response.status_code, 302)
        response = self.client.get("/")
        self.assertContains(response, "Σύνδεση")
