import re

from django.test import TestCase

from .editing import edit
from .models import Person, TreeRecord, User


class PersonSelectTests(TestCase):
    def setUp(self) -> None:
        self.editor = User.objects.create_user("editor", role=User.Role.EDITOR)
        self.viewer = User.objects.create_user("viewer")

    def save(self, *records: TreeRecord) -> None:
        with edit(self.editor) as editor:
            for record in records:
                editor.save(record)

    def person(self, given_name: str, surname: str = "") -> Person:
        person = Person(given_name=given_name, surname=surname)
        self.save(person)
        return person

    def select(self, html: str, select_id: str) -> tuple[str, list[tuple[str, str]]]:
        match = re.search(
            r'<select\b[^>]*id="' + re.escape(select_id) + r'"[^>]*>.*?</select>',
            html,
            re.S,
        )
        self.assertIsNotNone(match)
        assert match is not None
        options = re.findall(
            r'<option value="([^"]*)"[^>]*>([^<]*)</option>', match.group(0)
        )
        return match.group(0), options

    def test_relationships_and_timeline_dropdowns_are_sorted_by_surname(self) -> None:
        beth = self.person("Beth")
        carl = self.person("Carl", "adams")
        ann = self.person("Ann", "Adams")
        unknown = self.person("")
        zoe = self.person("Zoe")
        self.client.force_login(self.viewer)
        expected_people = [
            (ann.pk, "Adams Ann"),
            (carl.pk, "adams Carl"),
            (unknown.pk, "Unknown person"),
            (beth.pk, "Beth"),
            (zoe.pk, "Zoe"),
        ]

        response = self.client.get("/relationships/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertRegex(content, r'src="[^"]*person-select\.[^"]+\.js"')
        self.assertEqual(content.count("data-person-select"), 2)
        for select_id, empty_label in (
            ("relationship-from", "Select a person"),
            ("relationship-to", "Select a person"),
        ):
            with self.subTest(select_id=select_id):
                tag, options = self.select(content, select_id)
                self.assertIn("data-person-select", tag)
                self.assertEqual(
                    options, [("", empty_label), *expected_people]
                )

        response = self.client.get("/timeline/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertRegex(content, r'src="[^"]*person-select\.[^"]+\.js"')
        self.assertEqual(content.count("data-person-select"), 2)
        for select_id, empty_label in (
            ("timeline-person", "All people"),
            ("timeline-branch", "All branches"),
        ):
            with self.subTest(select_id=select_id):
                tag, options = self.select(content, select_id)
                self.assertIn("data-person-select", tag)
                self.assertEqual(
                    options, [("", empty_label), *expected_people]
                )

    def test_profile_panel_link_existing_dropdowns_use_sorted_person_select(
        self,
    ) -> None:
        target = self.person("Target", "Zeta")
        beth = self.person("Beth")
        carl = self.person("Carl", "adams")
        ann = self.person("Ann", "Adams")
        self.client.force_login(self.editor)
        response = self.client.get(f"/people/{target.pk}/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertRegex(content, r'src="[^"]*person-select\.[^"]+\.js"')
        self.assertEqual(content.count("data-person-select"), 4)
        expected_people = [
            (ann.pk, "Adams Ann"),
            (carl.pk, "adams Carl"),
            (beth.pk, "Beth"),
        ]
        for select_id in (
            "id_parent_link_person",
            "id_child_link_person",
            "id_sibling_link_person",
            "id_partner_link_person",
        ):
            with self.subTest(select_id=select_id):
                tag, options = self.select(content, select_id)
                self.assertIn("data-person-select", tag)
                self.assertEqual(len(options), 4)
                self.assertEqual(options[0][0], "")
                self.assertEqual(options[1:], expected_people)
