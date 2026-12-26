from django.test import TestCase

from .editing import edit
from .insights import Relationship
from .models import LifeEvent, ParentChild, Partnership, Person, TreeRecord, User


class InsightsTestCase(TestCase):
    def setUp(self) -> None:
        self.editor = User.objects.create_user(
            "editor", password="a-strong-test-password", role=User.Role.EDITOR
        )
        self.viewer = User.objects.create_user("viewer")
        self.client.force_login(self.viewer)

    def save(self, *records: TreeRecord) -> None:
        with edit(self.editor) as editor:
            for record in records:
                editor.save(record)

    def person(self, given_name: str, surname: str = "", sex: str = "") -> Person:
        person = Person(given_name=given_name, surname=surname, sex=sex)
        self.save(person)
        return person

    def link(self, parent: Person, child: Person, kind: str = "biological") -> None:
        self.save(ParentChild(parent=parent, child=child, kind=kind))

    def relationship(self, source: Person, target: Person) -> Relationship:
        response = self.client.get(
            "/relationships/", {"from": source.pk, "to": target.pk}
        )
        self.assertEqual(response.status_code, 200)
        return response.context["relationship"]


class AncestryTests(InsightsTestCase):
    def test_ancestry_requires_authentication(self) -> None:
        person = self.person("Ελένη")
        for url in ("/ancestry/", f"/people/{person.pk}/ancestry/"):
            with self.subTest(url=url):
                self.client.logout()
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.client.force_login(self.viewer)

    def test_fan_and_descendant_chart_show_relatives_and_dates(self) -> None:
        focus = self.person("Αλέξανδρος", "Παπαδόπουλος", "male")
        father = self.person("Νίκος", "Παπαδόπουλος", "male")
        mother = self.person("Ελένη", "Παπαδοπούλου", "female")
        grandfather = self.person("Γιώργος", "Παπαδόπουλος", "male")
        child = self.person("Κώστας", "Παπαδόπουλος", "male")
        partner = self.person("Μαρία", "Παπαδοπούλου", "female")
        self.link(father, focus)
        self.link(mother, focus)
        self.link(grandfather, father)
        self.link(focus, child)
        self.save(
            Partnership(
                first_partner=focus,
                second_partner=partner,
                kind="marriage",
            ),
            LifeEvent(person=focus, kind="birth", year=1905),
            LifeEvent(person=focus, kind="death", year=1985),
            LifeEvent(person=child, kind="birth", year=1935),
        )
        response = self.client.get(f"/people/{focus.pk}/ancestry/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "fan-section")
        self.assertContains(response, "fan-viewer")
        self.assertContains(response, "fan-stage")
        self.assertContains(response, 'data-fan-action="zoom-in"')
        self.assertContains(response, 'data-fan-action="zoom-out"')
        self.assertContains(response, 'data-fan-action="reset"')
        self.assertContains(response, "fan-branch-0")
        self.assertContains(response, "fan-branch-1")
        self.assertContains(response, "Αλέξανδρος Παπαδόπουλος")
        self.assertContains(response, "Νίκος Παπαδόπουλος")
        self.assertContains(response, "Ελένη Παπαδοπούλου")
        self.assertContains(response, "Γιώργος Παπαδόπουλος")
        self.assertContains(response, "Κώστας Παπαδόπουλος")
        self.assertContains(response, "Μαρία Παπαδοπούλου")
        self.assertContains(response, "is-root")
        self.assertContains(response, "1905 – 1985")

        sectors = {
            sector["person"].pk: sector
            for sector in response.context["fan"]["sectors"]
            if not sector["empty"]
        }
        self.assertEqual(sectors[father.pk]["branch"], 0)
        self.assertEqual(sectors[mother.pk]["branch"], 1)
        self.assertIn("father", sectors[father.pk]["title"])
        self.assertIn("mother", sectors[mother.pk]["title"])
        self.assertEqual(
            response.context["descendant_chart"]["node"]["children"][0]["person"],
            child,
        )
        self.assertFalse(response.context["fan"]["truncated"])
        self.assertEqual(response.context["fan"]["omitted_parents"], [])
        self.assertContains(
            response,
            "The fan shows up to four generations of ancestors.",
        )
        self.assertContains(
            response,
            "Descendants are shown up to five generations.",
        )

    def test_ancestry_flags_generation_caps_and_omitted_parents(self) -> None:
        focus = self.person("Focus")
        first_parent = self.person("First parent", sex="male")
        second_parent = self.person("Second parent", sex="female")
        adoptive_parent = self.person("Adoptive parent")
        self.link(first_parent, focus, "biological")
        self.link(second_parent, focus, "biological")
        self.link(adoptive_parent, focus, "adoptive")
        previous = first_parent
        for index in range(4):
            ancestor = self.person(f"Ancestor {index}")
            self.link(ancestor, previous)
            previous = ancestor

        descendant_previous = focus
        for index in range(6):
            descendant = self.person(f"Descendant {index}")
            self.link(descendant_previous, descendant)
            descendant_previous = descendant

        response = self.client.get(f"/people/{focus.pk}/ancestry/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["fan"]["truncated"])
        self.assertIn("Focus", response.context["fan"]["omitted_parents"])
        self.assertTrue(response.context["descendant_chart"]["truncated"])
        self.assertContains(
            response,
            "Further ancestors beyond four generations are not shown.",
        )
        self.assertContains(response, "Additional parents are not shown for:")
        self.assertContains(
            response,
            "Further descendants beyond five generations are not shown.",
        )

    def test_ancestry_without_people_and_default_person(self) -> None:
        response = self.client.get("/ancestry/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No people yet.")
        self.person("Ελένη")
        response = self.client.get("/ancestry/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ελένη")


class RelationshipTests(InsightsTestCase):
    def test_localized_parent_child_and_sibling_terms(self) -> None:
        father = self.person("Father", sex="male")
        mother = self.person("Mother", sex="female")
        unknown_parent = self.person("Parent")
        child = self.person("Child", sex="female")
        brother = self.person("Brother", sex="male")
        sister = self.person("Sister", sex="female")
        sibling = self.person("Sibling")
        for parent in (father, mother):
            self.link(parent, child)
        self.link(unknown_parent, child, "adoptive")
        for parent in (father, mother):
            self.link(parent, brother)
            self.link(parent, sister)
            self.link(parent, sibling)

        self.assertEqual(
            self.relationship(child, father).description,
            "Father is the father of Child.",
        )
        self.assertEqual(
            self.relationship(child, mother).description,
            "Mother is the mother of Child.",
        )
        self.assertEqual(
            self.relationship(child, unknown_parent).description,
            "Parent is the parent of Child.",
        )
        self.assertEqual(
            self.relationship(father, child).description,
            "Child is the daughter of Father.",
        )
        self.assertEqual(
            self.relationship(child, brother).description,
            "Brother is the brother of Child.",
        )
        self.assertEqual(
            self.relationship(child, sister).description,
            "Sister is the sister of Child.",
        )
        self.assertEqual(
            self.relationship(child, sibling).description,
            "Sibling is the sibling of Child.",
        )

    def test_grandparent_cousin_partner_same_and_unrelated(self) -> None:
        grandfather = self.person("Grandfather", sex="male")
        grandmother = self.person("Grandmother", sex="female")
        parent = self.person("Parent")
        aunt = self.person("Aunt", sex="female")
        cousin = self.person("Cousin")
        child = self.person("Child")
        self.link(grandfather, parent)
        self.link(grandmother, parent)
        self.link(grandfather, aunt)
        self.link(parent, child)
        self.link(aunt, cousin)
        partner = self.person("Husband", sex="male")
        self.save(
            Partnership(
                first_partner=child,
                second_partner=partner,
                kind="marriage",
            )
        )
        self.assertEqual(
            self.relationship(child, grandfather).description,
            "Grandfather is the grandfather of Child.",
        )
        self.assertEqual(
            self.relationship(child, grandmother).description,
            "Grandmother is the grandmother of Child.",
        )
        cousin_relationship = self.relationship(child, cousin)
        self.assertEqual(
            cousin_relationship.description,
            "Cousin is the cousin of Child.",
        )
        self.assertEqual(
            [step["name"] for step in cousin_relationship.steps],
            ["Child", "Parent", "Grandfather", "Aunt", "Cousin"],
        )
        self.assertEqual(
            self.relationship(child, partner).description,
            "Husband is the husband of Child.",
        )
        self.assertEqual(
            self.relationship(child, child).description,
            "Child is the same person as Child.",
        )
        unrelated = self.person("Unrelated")
        missing = self.relationship(child, unrelated)
        self.assertFalse(missing.found)
        self.assertEqual(
            missing.description,
            "No relationship was found between Child and Unrelated.",
        )

    def test_path_is_highlighted_and_page_supports_greek_terms(self) -> None:
        father = self.person("Father", sex="male")
        mother = self.person("Mother", sex="female")
        child = self.person("Child")
        self.link(father, child)
        self.link(mother, child)
        response = self.client.get(
            "/relationships/", {"from": child.pk, "to": mother.pk}
        )
        self.assertContains(response, "path-person")
        self.assertContains(response, "Child")
        self.assertContains(response, "Mother")

        self.client.post("/i18n/setlang/", {"language": "el", "next": "/"})
        response = self.client.get(
            "/relationships/", {"from": child.pk, "to": mother.pk}
        )
        description = response.context["relationship"].description
        self.assertIn("η μητέρα", description)
        self.assertIn("είναι", description)
        self.assertContains(response, "Διαδρομή σχέσης")


class TimelineTests(InsightsTestCase):
    def test_timeline_groups_years_and_undated_descriptions(self) -> None:
        person = self.person("Ελένη")
        child = self.person("Άννα")
        outsider = self.person("Ξένος")
        self.link(person, child)
        self.save(
            LifeEvent(
                person=person,
                kind="birth",
                year=1900,
                month=3,
                day=2,
                description="Birth record",
            ),
            LifeEvent(
                person=person,
                kind="other",
                year=1900,
                month=1,
                day=1,
                description="New year",
            ),
            LifeEvent(
                person=child,
                kind="residence",
                year=1920,
                description="Moved",
            ),
            LifeEvent(
                person=person,
                kind="other",
                date_text="ABT 1899",
            ),
            LifeEvent(
                person=child,
                kind="other",
                description="Undated note",
            ),
            LifeEvent(person=outsider, kind="birth", year=1910),
        )
        response = self.client.get("/timeline/")
        self.assertEqual(response.status_code, 200)
        groups = response.context["year_groups"]
        self.assertEqual([group["year"] for group in groups], [1900, 1910, 1920])
        self.assertEqual(
            [row["description"] for row in groups[0]["events"]],
            ["New year", "Birth record"],
        )
        self.assertTrue(all(row["show_date"] for row in groups[0]["events"]))
        self.assertEqual(
            [(row["description"], row["show_date"]) for row in groups[2]["events"]],
            [("Moved", False)],
        )
        self.assertContains(response, '<div class="timeline-date"></div>')
        undated = {row["description"] for row in response.context["undated_events"]}
        self.assertEqual(undated, {"", "Undated note"})
        self.assertContains(response, "Undated events")
        self.assertContains(response, "ABT 1899")
        self.assertContains(response, "Undated note")
        self.assertNotContains(response, "<h2>1899</h2>")

    def test_timeline_person_and_branch_filters(self) -> None:
        root = self.person("Ρίζα")
        child = self.person("Παιδί")
        grandchild = self.person("Εγγόνι")
        partner = self.person("Σύντροφος")
        outsider = self.person("Ξένος")
        self.link(root, child)
        self.link(child, grandchild)
        self.save(
            Partnership(
                first_partner=child,
                second_partner=partner,
                kind="partnership",
            ),
            LifeEvent(person=root, kind="birth", year=1900),
            LifeEvent(person=child, kind="birth", year=1930),
            LifeEvent(person=grandchild, kind="birth", year=1960),
            LifeEvent(person=partner, kind="residence", year=1950),
            LifeEvent(person=outsider, kind="birth", year=1940),
        )
        response = self.client.get("/timeline/", {"person": root.pk})
        years = [group["year"] for group in response.context["year_groups"]]
        self.assertEqual(years, [1900])
        self.assertNotContains(response, "<h2>1960</h2>")

        response = self.client.get("/timeline/", {"branch": root.pk})
        years = [group["year"] for group in response.context["year_groups"]]
        self.assertEqual(years, [1900, 1930, 1950, 1960])
        self.assertNotContains(response, "<h2>1940</h2>")

        response = self.client.get(
            "/timeline/", {"branch": root.pk, "person": outsider.pk}
        )
        self.assertEqual(response.context["event_count"], 0)
        self.assertContains(response, "No events.")

    def test_timeline_translates(self) -> None:
        self.person("Ελένη")
        self.client.post("/i18n/setlang/", {"language": "el", "next": "/"})
        response = self.client.get("/timeline/")
        self.assertContains(response, "Χρονολόγιο")
        self.assertContains(response, "Φιλτράρισμα")
