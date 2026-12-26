from django.test import TestCase

from .editing import edit
from .models import LifeEvent, ParentChild, Partnership, Person, TreeRecord, User


class TreeTestCase(TestCase):
    def setUp(self) -> None:
        self.editor = User.objects.create_user(
            "editor", password="a-strong-test-password", role=User.Role.EDITOR
        )
        self.viewer = User.objects.create_user("viewer")

    def save(self, *records: TreeRecord) -> None:
        with edit(self.editor) as editor:
            for record in records:
                editor.save(record)

    def person(self, given_name: str, surname: str = "") -> Person:
        person = Person(given_name=given_name, surname=surname)
        self.save(person)
        return person


class TreePageTests(TreeTestCase):
    def test_authenticated_home_renders_tree_and_panel(self) -> None:
        focus = self.person("Ελένη", "Παππά")
        partner = self.person("Κώστας", "Παππάς")
        parent = self.person("Μαρία", "Παππά")
        child = self.person("Άννα", "Παππά")
        self.save(
            Partnership(first_partner=focus, second_partner=partner, kind="marriage"),
            ParentChild(parent=parent, child=focus, kind="biological"),
            ParentChild(parent=focus, child=child, kind="biological"),
            LifeEvent(person=focus, kind="birth", year=1950),
            LifeEvent(person=focus, kind="death", year=2020),
        )
        self.client.force_login(self.viewer)
        response = self.client.get("/", {"person": focus.pk})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tree - Lineage")
        self.assertContains(response, "Family tree")
        self.assertContains(response, 'id="tree-canvas"')
        self.assertContains(response, 'id="tree-panel"')
        self.assertContains(response, "profile-panel")
        self.assertContains(response, "Ελένη Παππά")
        self.assertNotContains(response, "Edit person")
        self.assertNotContains(response, "<dialog")
        self.assertNotContains(response, "data-dialog-open")

        data = response.context["tree_data"]
        self.assertEqual(response.context["focus_id"], focus.pk)
        people = {person["id"]: person for person in data["people"]}
        self.assertEqual(people[focus.pk]["name"], "Ελένη Παππά")
        self.assertEqual(people[focus.pk]["dates"], "1950 – 2020")
        self.assertIn([focus.pk, partner.pk], data["partnerships"])
        self.assertIn([parent.pk, focus.pk], data["parents"])

    def test_empty_tree_and_unknown_person_parameter(self) -> None:
        self.client.force_login(self.viewer)
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No people yet.")

        focus = self.person("Ελένη")
        self.person("Μαρία")
        response = self.client.get("/", {"person": "missing"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["focus_id"], focus.pk)

    def test_default_focus_prefers_a_connected_person(self) -> None:
        self.person("Άγνωστος")
        parent = self.person("Μαρία")
        first_child = self.person("Ελένη")
        second_child = self.person("Άννα")
        self.save(
            ParentChild(parent=parent, child=first_child, kind="biological"),
            ParentChild(parent=parent, child=second_child, kind="biological"),
        )
        self.client.force_login(self.viewer)
        response = self.client.get("/")
        self.assertEqual(response.context["focus_id"], parent.pk)


class TreePanelTests(TreeTestCase):
    def test_panel_fragment_is_read_only_for_viewers(self) -> None:
        person = self.person("Ελένη")
        event = LifeEvent(person=person, kind="other", description="Note")
        self.save(event)
        self.client.force_login(self.viewer)
        response = self.client.get(f"/people/{person.pk}/panel/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "<html")
        self.assertContains(response, "Ελένη")
        self.assertContains(response, "Note")
        for text in ("Edit person", "Add parent", "Add life event"):
            with self.subTest(text=text):
                self.assertNotContains(response, text)
        self.assertNotContains(response, "<dialog")
        self.assertNotContains(response, "data-dialog-open")

    def test_panel_is_editable_and_returns_to_tree(self) -> None:
        person = self.person("Ελένη")
        next_url = f"/?person={person.pk}"
        self.client.force_login(self.editor)
        response = self.client.get(f"/people/{person.pk}/panel/")
        self.assertContains(response, "Edit person")
        self.assertContains(response, "Add parent")
        self.assertContains(response, 'name="next" value="/?person=' + person.pk + '"')

        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Ελένη",
                "surname": "Παπαδοπούλου",
                "sex": "female",
                "revision": person.revision,
                "next": next_url,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], next_url)
        person.refresh_from_db()
        self.assertEqual(person.surname, "Παπαδοπούλου")

        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Ελένη",
                "surname": "x" * 201,
                "sex": "female",
                "revision": person.revision,
                "next": next_url,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="tree-canvas"')
        person.refresh_from_db()
        self.assertEqual(person.surname, "Παπαδοπούλου")

    def test_panel_requires_authentication(self) -> None:
        person = self.person("Ελένη")
        response = self.client.get(f"/people/{person.pk}/panel/")
        self.assertEqual(response.status_code, 302)


class TreeScaleTests(TreeTestCase):
    def test_tree_data_contains_1000_people_and_multiple_partners(self) -> None:
        focus = self.person("Αλέξανδρος", "Παπαδόπουλος")
        first_partner = self.person("Ελένη", "Παπαδοπούλου")
        second_partner = self.person("Μαρία", "Παπαδοπούλου")
        self.save(
            Partnership(
                first_partner=focus, second_partner=first_partner, kind="marriage"
            ),
            Partnership(
                first_partner=focus, second_partner=second_partner, kind="partnership"
            ),
        )
        Person.objects.bulk_create(
            [Person(given_name=f"Fictional {index}") for index in range(997)]
        )
        self.client.force_login(self.viewer)
        response = self.client.get("/", {"person": focus.pk})
        self.assertEqual(response.status_code, 200)
        data = response.context["tree_data"]
        self.assertEqual(len(data["people"]), 1000)
        self.assertIn([focus.pk, first_partner.pk], data["partnerships"])
        self.assertIn([focus.pk, second_partner.pk], data["partnerships"])
        self.assertContains(response, "Fictional 996")


class TreeLanguageTests(TreeTestCase):
    def test_tree_interface_translates_and_preserves_names(self) -> None:
        person = self.person("Ελένη", "Παππά")
        self.client.force_login(self.editor)
        self.client.post("/i18n/setlang/", {"language": "el", "next": "/"})
        response = self.client.get("/", {"person": person.pk})
        for text in (
            "Δέντρο",
            "Οικογενειακό δέντρο",
            "Αναζήτηση ατόμων",
            "Επαναφορά κέντρου",
            "Επεξεργασία ατόμου",
            "Ελένη Παππά",
        ):
            with self.subTest(text=text):
                self.assertContains(response, text)
        self.assertEqual(
            response.context["tree_labels"]["show_parents"], "Εμφάνιση γονέων"
        )
