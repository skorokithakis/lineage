import re
from contextlib import contextmanager
from unittest import mock

from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext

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

    def open_dialog_for(self, response, action: str) -> None:
        self.assertRegex(
            response.content.decode(),
            r"(?s)<dialog[^>]*\bdata-dialog-autoshow\b[^>]*>"
            r'(?:(?!</dialog>).)*?action="' + re.escape(action) + '"',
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


class HeaderTests(BrowserTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.administrator = User.objects.create_user(
            "administrator", password=PASSWORD, role=User.Role.ADMIN
        )

    def nav(self, content: str) -> str:
        match = re.search(r'<nav class="site-nav".*?</nav>', content, re.DOTALL)
        self.assertIsNotNone(match)
        assert match is not None
        return match.group(0)

    def test_main_nav_marks_current_section_and_omits_ancestry(self) -> None:
        person = self.person("Ελένη")
        self.client.force_login(self.editor)
        cases: tuple[tuple[str, dict[str, str], str], ...] = (
            ("/", {}, "Tree"),
            ("/people/", {}, "People"),
            (f"/people/{person.pk}/", {}, "People"),
            (f"/people/{person.pk}/ancestry/", {}, "People"),
            ("/ancestry/", {}, "People"),
            ("/timeline/", {}, "Timeline"),
            ("/relationships/", {}, "Relationships"),
            ("/history/", {}, "History"),
        )
        for url, params, label in cases:
            with self.subTest(url=url):
                content = self.client.get(url, params).content.decode()
                nav = self.nav(content)
                self.assertNotIn("/ancestry/", nav)
                self.assertNotIn(">Ancestry<", nav)
                current = re.findall(
                    r'<a[^>]*aria-current="page"[^>]*>\s*(.*?)\s*</a>', nav
                )
                self.assertEqual(current, [label])
        self.client.force_login(self.administrator)
        content = self.client.get("/import/").content.decode()
        self.assertNotIn('aria-current="page"', self.nav(content))

    def test_account_menu_shows_admin_items_only_to_administrators(self) -> None:
        for account in (self.viewer, self.editor):
            with self.subTest(account=account.username):
                self.client.force_login(account)
                response = self.client.get("/")
                self.assertContains(response, account.username)
                self.assertContains(response, "Sign out")
                self.assertNotContains(response, "Import GEDCOM")
                self.assertNotContains(response, "Administration")
                self.assertNotContains(response, 'href="/admin/"')
        self.client.force_login(self.administrator)
        response = self.client.get("/")
        self.assertContains(response, "administrator")
        self.assertContains(response, "Sign out")
        self.assertContains(response, "Import GEDCOM")
        self.assertContains(response, 'href="/admin/"')
        self.assertContains(response, "Administration")

    def test_header_forms_post_and_mark_the_current_language(self) -> None:
        self.client.force_login(self.editor)
        response = self.client.get("/")
        header = re.search(
            r'<header class="app-bar">.*?</header>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(header)
        assert header is not None
        header_html = header.group(0)
        self.assertNotIn("<select", header_html)
        self.assertNotIn("Change language", header_html)
        menu = re.search(r'<details class="menu">.*?</details>', header_html, re.DOTALL)
        self.assertIsNotNone(menu)
        assert menu is not None
        menu_html = menu.group(0)
        forms = re.findall(r"<form\b[^>]*>", menu_html)
        language_forms = [form for form in forms if 'action="/i18n/setlang/"' in form]
        self.assertEqual(len(language_forms), 2)
        for form in forms:
            self.assertIn('method="post"', form)
        self.assertIn('action="/logout/"', menu_html)
        current = re.findall(
            r'<button[^>]*aria-current="true"[^>]*>([^<]+)</button>',
            menu_html,
        )
        self.assertEqual(current, ["English"])

    def test_signed_out_header_has_languages_but_no_nav_or_menu(self) -> None:
        response = self.client.get("/")
        header = re.search(
            r'<header class="app-bar">.*?</header>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(header)
        assert header is not None
        header_html = header.group(0)
        self.assertNotIn('class="site-nav"', header_html)
        self.assertNotIn('class="menu"', header_html)
        self.assertNotIn("Sign out", header_html)
        self.assertIn('action="/i18n/setlang/"', header_html)
        self.assertIn("English", header_html)
        self.assertIn("Ελληνικά", header_html)


class PersonSearchTests(BrowserTestCase):
    def test_endpoint_requires_sign_in(self) -> None:
        response = self.client.get("/people/search/", {"q": "Ελένη"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            response.headers["Location"].startswith("/?next=/people/search/")
        )

    def test_endpoint_matches_greek_without_accents_and_returns_life_span(self) -> None:
        person = self.person("Ελένη", "Παππά")
        self.person("Νίκος", "Παππάς")
        self.save(
            LifeEvent(person=person, kind="birth", year=1950),
            LifeEvent(person=person, kind="death", year=2020),
        )
        self.client.force_login(self.viewer)
        response = self.client.get("/people/search/", {"q": "ελενη παππα"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "results": [
                    {
                        "id": person.pk,
                        "name": "Ελένη Παππά",
                        "dates": "1950 – 2020",
                        "url": f"/people/{person.pk}/",
                    }
                ]
            },
        )

    def test_search_field_is_on_signed_in_pages_including_import(self) -> None:
        administrator = User.objects.create_user(
            "administrator", password=PASSWORD, role=User.Role.ADMIN
        )
        self.client.force_login(administrator)
        for url in ("/", "/people/", "/import/"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, 'id="person-search-form"')
                self.assertContains(response, 'data-search-url="/people/search/"')
        self.assertEqual(Client().get("/").status_code, 200)
        self.assertNotContains(Client().get("/"), 'id="person-search-form"')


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
        self.assertContains(response, "Results for")
        self.assertContains(response, "Παπαδοπούλου")
        self.assertContains(response, "Clear")
        self.assertNotContains(response, 'id="search"')
        response = self.client.get("/people/", {"q": "John"})
        self.assertNotContains(response, "Ελένη Παπαδοπούλου")
        self.assertContains(response, "No people match your search.")

    def test_people_list_shows_life_spans_without_n_plus_one_queries(self) -> None:
        first = self.person("Ελένη", "Παππά")
        second = self.person("Ελένη", "Παππά")
        self.person("Νίκος")
        self.save(
            LifeEvent(person=first, kind="birth", year=1950),
            LifeEvent(person=first, kind="death", year=2020),
            LifeEvent(person=second, kind="birth", year=1980),
        )
        self.client.force_login(self.viewer)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get("/people/")
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertRegex(
            html,
            r"<li>\s*<a[^>]*>Ελένη Παππά</a>\s*"
            r'<span class="person-dates">1950 – 2020</span>\s*</li>',
        )
        self.assertRegex(
            html,
            r"<li>\s*<a[^>]*>Ελένη Παππά</a>\s*"
            r'<span class="person-dates">1980</span>\s*</li>',
        )
        self.assertRegex(html, r"<li>\s*<a[^>]*>Νίκος</a>\s*</li>")
        for index in range(5):
            extra = self.person(f"Extra {index}")
            self.save(LifeEvent(person=extra, kind="birth", year=1990))
        with CaptureQueriesContext(connection) as more_queries:
            response = self.client.get("/people/")
        self.assertEqual(len(more_queries), len(queries))

    def test_person_selects_and_relative_list_show_life_spans(self) -> None:
        first = self.person("Ελένη", "Παππά")
        second = self.person("Ελένη", "Παππά")
        plain = self.person("Νίκος", "Παππάς")
        focus = self.person("Γιώργος")
        self.save(
            LifeEvent(person=first, kind="birth", year=1950),
            LifeEvent(person=first, kind="death", year=2020),
            LifeEvent(person=second, kind="birth", year=1980),
            ParentChild(parent=first, child=focus, kind="biological"),
            ParentChild(parent=plain, child=focus, kind="biological"),
        )
        self.client.force_login(self.editor)
        for url in ("/relationships/", "/timeline/"):
            response = self.client.get(url)
            self.assertContains(response, "Παππά Ελένη (1950 – 2020)")
            self.assertContains(response, "Παππά Ελένη (1980)")
            self.assertContains(response, "Παππάς Νίκος")
            self.assertNotContains(response, "Παππάς Νίκος (")
        profile = self.client.get(f"/people/{focus.pk}/")
        self.assertContains(profile, "Παππά Ελένη (1950 – 2020)")
        self.assertContains(profile, "Παππά Ελένη (1980)")
        self.assertContains(profile, "Παππάς Νίκος")
        self.assertNotContains(profile, "Παππάς Νίκος (")
        self.assertContains(profile, "1950 – 2020 · Biological")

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


class EmptyStateTests(BrowserTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.administrator = User.objects.create_user(
            "administrator", password=PASSWORD, role=User.Role.ADMIN
        )

    def test_empty_tree_and_people_actions_by_role(self) -> None:
        for account, can_add, can_import in (
            (self.viewer, False, False),
            (self.editor, True, False),
            (self.administrator, True, True),
        ):
            self.client.force_login(account)
            for url in ("/", "/people/"):
                with self.subTest(account=account.username, url=url):
                    response = self.client.get(url)
                    self.assertContains(response, "No people yet.")
                    if can_add:
                        self.assertContains(
                            response, 'data-dialog-open="dialog-person-add"'
                        )
                        self.assertContains(response, 'id="dialog-person-add"')
                    else:
                        self.assertNotContains(response, "Add person")
                        self.assertNotContains(response, "dialog-person-add")
                    if can_import:
                        self.assertContains(response, "Import GEDCOM")
                    else:
                        self.assertNotContains(response, "Import GEDCOM")

    def test_add_first_person_from_empty_tree(self) -> None:
        self.client.force_login(self.editor)
        response = self.client.get("/")
        self.assertContains(response, 'form id="form-person-add"')
        self.assertContains(response, 'name="next" value="/"')
        response = self.client.post(
            "/people/add/",
            {
                "given_name": "Submitted",
                "surname": "x" * 201,
                "sex": "",
                "next": "/",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "dialog-person-add")
        self.open_dialog_for(response, "/people/add/")
        self.assertContains(response, "Ensure this value has at most 200 characters")
        self.assertContains(response, 'value="Submitted"')
        dialog = re.search(
            r'<dialog[^>]*id="dialog-person-add".*?</dialog>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(dialog)
        assert dialog is not None
        next_match = re.search(r'name="next" value="([^"]+)"', dialog.group(0))
        self.assertIsNotNone(next_match)
        assert next_match is not None
        next_url = next_match.group(1)
        self.assertEqual(next_url, "/")
        self.assertFalse(Person.objects.exists())
        response = self.client.post(
            "/people/add/",
            {
                "given_name": "Ελένη",
                "surname": "",
                "sex": "",
                "next": next_url,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")
        response = self.client.get("/")
        self.assertContains(response, "Ελένη")
        self.assertContains(response, 'id="tree-canvas"')

    def test_add_person_dialog_on_people_page(self) -> None:
        self.client.force_login(self.editor)
        response = self.client.get("/people/")
        self.assertContains(response, 'id="dialog-person-add"')
        self.assertContains(response, 'data-dialog-open="dialog-person-add"')
        self.assertNotContains(response, 'class="disclosure')
        self.assertNotContains(response, "add-person")
        response = self.client.post(
            "/people/add/",
            {"given_name": "Submitted", "surname": "x" * 201, "sex": ""},
        )
        self.assertEqual(response.status_code, 200)
        self.open_dialog_for(response, "/people/add/")
        self.assertContains(response, "Ensure this value has at most 200 characters")
        self.assertContains(response, 'value="Submitted"')
        dialog = re.search(
            r'<dialog[^>]*id="dialog-person-add".*?</dialog>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(dialog)
        assert dialog is not None
        self.assertNotIn('name="next"', dialog.group(0))

    def test_people_empty_heading_hides_add_button(self) -> None:
        self.client.force_login(self.editor)
        response = self.client.get("/people/")
        content = response.content.decode()
        self.assertEqual(content.count('data-dialog-open="dialog-person-add"'), 1)
        self.assertContains(response, "No people yet.")
        self.person("Ελένη")
        response = self.client.get("/people/")
        content = response.content.decode()
        self.assertEqual(content.count('data-dialog-open="dialog-person-add"'), 1)
        self.assertContains(response, "Ελένη")
        response = self.client.get("/people/", {"q": "missing"})
        content = response.content.decode()
        self.assertEqual(content.count('data-dialog-open="dialog-person-add"'), 1)
        self.assertContains(response, "No people match your search.")


class EditingTests(BrowserTestCase):
    def test_ancestry_failed_submit_returns_to_ancestry_after_correction(self) -> None:
        person = self.person("Ελένη")
        self.client.force_login(self.editor)
        ancestry_url = f"/people/{person.pk}/ancestry/"
        response = self.client.get(ancestry_url)
        self.assertContains(response, f'name="next" value="{ancestry_url}"')
        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Submitted",
                "surname": "x" * 201,
                "sex": "",
                "revision": person.revision,
                "next": ancestry_url,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.open_dialog_for(response, f"/people/{person.pk}/edit/")
        self.assertContains(response, f'name="next" value="{ancestry_url}"')
        self.assertNotContains(response, 'name="next" value="/people/add/"')
        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Ελένη",
                "surname": "Παππά",
                "sex": "",
                "revision": person.revision,
                "next": ancestry_url,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], ancestry_url)
        self.assertContains(self.client.get(ancestry_url), "Ελένη Παππά")

    def test_tree_failed_submit_keeps_tree_next(self) -> None:
        person = self.person("Ελένη")
        self.client.force_login(self.editor)
        tree_url = f"/?person={person.pk}"
        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Submitted",
                "surname": "x" * 201,
                "sex": "",
                "revision": person.revision,
                "next": tree_url,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.open_dialog_for(response, f"/people/{person.pk}/edit/")
        self.assertContains(response, f'name="next" value="{tree_url}"')
        response = self.client.post(
            f"/people/{person.pk}/edit/",
            {
                "given_name": "Ελένη",
                "surname": "Παππά",
                "sex": "",
                "revision": person.revision,
                "next": tree_url,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], tree_url)

    def test_profile_picker_labels_shared_and_skipped_for_viewers(self) -> None:
        focus = self.person("Ελένη")
        parent = self.person("Μαρία")
        self.save(ParentChild(parent=parent, child=focus, kind="biological"))
        self.client.force_login(self.editor)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(f"/people/{focus.pk}/")
        self.assertEqual(response.status_code, 200)
        editor_queries = len(queries.captured_queries)
        editor_life_queries = [
            query
            for query in queries.captured_queries
            if "main_lifeevent" in query["sql"]
        ]
        self.assertLessEqual(len(editor_life_queries), 3)
        self.client.force_login(self.viewer)
        with CaptureQueriesContext(connection) as viewer_queries:
            response = self.client.get(f"/people/{focus.pk}/")
        self.assertEqual(response.status_code, 200)
        viewer_life_queries = [
            query
            for query in viewer_queries.captured_queries
            if "main_lifeevent" in query["sql"]
        ]
        self.assertLess(len(viewer_life_queries), len(editor_life_queries))
        for index in range(4):
            self.person(f"Extra {index}")
        self.client.force_login(self.editor)
        with CaptureQueriesContext(connection) as more_queries:
            self.client.get(f"/people/{focus.pk}/")
        self.assertEqual(len(more_queries), editor_queries)

    def test_partnership_dialog_groups_dates_in_two_rows(self) -> None:
        person = self.person("Ελένη")
        self.client.force_login(self.editor)
        response = self.client.get(f"/people/{person.pk}/")
        html = response.content.decode()
        match = re.search(
            r'<form id="dialog-partner-add-form-new".*?</form>', html, re.DOTALL
        )
        self.assertIsNotNone(match)
        assert match is not None
        form_html = match.group(0)
        fieldsets = re.findall(
            r'<fieldset class="form-date">.*?</fieldset>', form_html, re.DOTALL
        )
        self.assertEqual(len(fieldsets), 2)
        self.assertIn("<legend>Start date</legend>", fieldsets[0])
        self.assertIn("<legend>End date</legend>", fieldsets[1])
        for fieldset, prefix in ((fieldsets[0], "start_"), (fieldsets[1], "end_")):
            positions = [
                fieldset.index(f'name="{prefix}{part}"')
                for part in ("day", "month", "year")
            ]
            self.assertEqual(positions, sorted(positions))
        self.assertIn(
            '<span class="visually-hidden">Start date, </span>Day',
            form_html,
        )
        self.assertIn(
            '<span class="visually-hidden">End date, </span>Year',
            form_html,
        )

    def test_dialog_openers_reference_existing_dialogs(self) -> None:
        person = self.person("Ελένη")
        parent = self.person("Μαρία")
        child = self.person("Άννα")
        partner = self.person("Νίκος")
        self.save(
            ParentChild(parent=parent, child=person, kind="biological"),
            ParentChild(parent=person, child=child, kind="biological"),
            Partnership(first_partner=person, second_partner=partner, kind="marriage"),
            LifeEvent(person=person, kind="birth", year=1900),
        )
        self.client.force_login(self.editor)
        for url in (
            f"/people/{person.pk}/",
            f"/people/{person.pk}/ancestry/",
            f"/people/{person.pk}/panel/",
        ):
            with self.subTest(url=url):
                content = self.client.get(url).content.decode()
                opener_ids = set(re.findall(r'data-dialog-open="([^"]+)"', content))
                dialog_ids = set(re.findall(r'<dialog[^>]*\bid="([^"]+)"', content))
                self.assertTrue(opener_ids)
                self.assertEqual(opener_ids - dialog_ids, set())

    def test_inline_person_edit_updates_sex_and_rejects_stale_copy(self) -> None:
        person = self.person("Ελένη")
        self.client.force_login(self.editor)
        response = self.client.get(f"/people/{person.pk}/")
        self.assertContains(response, "Edit person")
        self.assertContains(response, 'data-dialog-open="dialog-person-edit"')
        self.assertContains(response, "Save person")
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
        self.open_dialog_for(response, f"/people/{person.pk}/siblings/add/")
        self.assertRegex(
            response.content.decode(),
            r'id="dialog-sibling-add-mode-new"[^>]*\bchecked\b',
        )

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
        self.open_dialog_for(response, f"/people/{person.pk}/siblings/add/")
        self.assertRegex(
            response.content.decode(),
            r'id="dialog-sibling-add-mode-new"[^>]*\bchecked\b',
        )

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

        response = self.client.get(f"/people/{person.pk}/")
        self.assertContains(response, "Delete event")
        self.assertContains(response, "Save event")
        self.assertContains(response, "Add event")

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
        self.open_dialog_for(response, f"/people/{person.pk}/events/{event.pk}/edit/")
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
        self.open_dialog_for(
            response, f"/people/{person.pk}/partnerships/{partnership.pk}/edit/"
        )
        partnership.refresh_from_db()
        self.assertEqual(partnership.start_year, 1950)
        self.assertEqual(partnership.kind, Partnership.Kind.MARRIAGE)

    def test_rejected_dialog_keeps_values_errors_revision_and_unique_ids(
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
        self.assertContains(response, 'aria-describedby="id_person_surname_error"')
        self.assertContains(response, 'id="id_person_surname_error"')
        self.open_dialog_for(response, f"/people/{person.pk}/edit/")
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
        self.assertContains(response, 'id="id_event_add_date_text_helptext"')
        self.assertContains(response, "For an approximate or qualified date")
        self.assertContains(
            response, 'aria-describedby="id_event_add_date_text_helptext"'
        )
        self.assertTrue(response.context["event_add_form"].errors)
        self.open_dialog_for(response, f"/people/{person.pk}/events/add/")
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
        self.open_dialog_for(response, f"/people/{person.pk}/siblings/link/")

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
        self.open_dialog_for(response, f"/people/{person.pk}/siblings/link/")
        self.assertRegex(
            response.content.decode(),
            r'id="dialog-sibling-add-mode-existing"[^>]*\bchecked\b',
        )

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
        self.assertContains(profile, "Remove link")
        self.assertContains(profile, "Remove partnership")
        self.assertContains(profile, "Save link")
        self.assertContains(profile, "Save partnership")
        self.assertNotContains(profile, "Delete person")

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
        self.assertNotContains(profile, "<dialog")
        self.assertNotContains(profile, "data-dialog-open")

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
        self.assertContains(response, "Νέος συγγενής")
        self.assertContains(response, "Νέο γεγονός")
        self.assertContains(response, "Ημερομηνία")
        self.assertContains(response, "Για κατά προσέγγιση ή μη ακριβή ημερομηνία")

        response = self.client.post("/logout/")
        self.assertEqual(response.status_code, 302)
        response = self.client.get("/")
        self.assertContains(response, "Σύνδεση")
