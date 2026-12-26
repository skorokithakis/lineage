import re
import tempfile
from io import StringIO
from pathlib import Path
from typing import Any
from unittest import mock

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.http import HttpResponse
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from . import views
from .editing import edit, undo
from .gedcom_export import export_gedcom
from .gedcom_import import import_gedcom
from .models import ChangeSet, LifeEvent, ParentChild, Partnership, Person, User

HEADER = "0 HEAD\n1 SOUR Gramps\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"

# Fictional people, laid out as the Gramps exporter writes them.
GRAMPS = """0 @I1@ INDI
1 NAME Νίκος /Δοκιμής/
2 TYPE birth
2 GIVN Νίκος
2 SURN Δοκιμής
1 SEX M
1 BIRT
2 DATE ABT 1950
2 PLAC Πάτρα
1 FAMS @F1@
1 CHAN
2 DATE 1 JAN 2020
0 @I2@ INDI
1 NAME Maria /Sample/
1 SEX F
1 DEAT Y
1 FAMS @F1@
0 @I3@ INDI
1 NAME Kid /Sample/
1 BIRT
2 DATE (29 FEB)
1 FAMC @F1@
2 _FREL Adopted
2 _MREL birth
1 ADOP Y
2 FAMC @F1@
3 ADOP HUSB
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 MARR
2 DATE MAR 1975
1 DIV Y
2 DATE 1990
1 CHIL @I3@
"""


def document(body: str, *, source: str = "Gramps") -> bytes:
    header = HEADER.replace("1 SOUR Gramps", f"1 SOUR {source}")
    return f"{header}{body}0 TRLR\n".encode()


def tree() -> dict[str, Any]:
    """Describe the tree by names, which unlike IDs survive a round trip."""
    name = "given_name"
    return {
        "people": sorted(Person.objects.values_list(name, "surname", "sex")),
        "events": sorted(
            LifeEvent.objects.values_list(
                f"person__{name}",
                "kind",
                "description",
                "place",
                "year",
                "month",
                "day",
                "date_text",
            ),
            key=repr,
        ),
        "unions": sorted(
            (
                sorted(
                    [union.first_partner.given_name, union.second_partner.given_name]
                ),
                union.kind,
                (union.start_year, union.start_month, union.start_day),
                (union.end_year, union.end_month, union.end_day),
            )
            for union in Partnership.objects.all()
        ),
        "links": sorted(
            ParentChild.objects.values_list(f"parent__{name}", f"child__{name}", "kind")
        ),
    }


class GedcomTests(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user("administrator", role=User.Role.ADMIN)

    def test_gramps_import_and_undo(self) -> None:
        report = import_gedcom(document(GRAMPS), self.user)
        self.assertTrue(report.imported, report)
        self.assertEqual(report.losses, [])
        self.assertEqual(
            tree()["links"],
            [("Maria", "Kid", "biological"), ("Νίκος", "Kid", "adoptive")],
        )
        birth = LifeEvent.objects.get(person__given_name="Νίκος")
        self.assertEqual((birth.year, birth.date_text), (None, "ABT 1950"))
        self.assertEqual(
            tree()["unions"],
            [(["Maria", "Νίκος"], "marriage", (1975, 3, None), (1990, None, None))],
        )
        undo(self.user, ChangeSet.objects.get())
        self.assertFalse(Person.objects.exists())

    def test_export_round_trip_keeps_the_tree(self) -> None:
        with edit(self.user) as editor:
            people = {}
            sexes = {"a": "male", "b": "female", "c": "", "d": "", "e": "other"}
            for name, sex in sexes.items():
                people[name] = Person(given_name=name, surname="@x@", sex=sex)
                editor.save(people[name])
            a, b, c, d, e = people.values()
            for year, kind in ((1970, "marriage"), (1980, "partnership")):
                editor.save(
                    Partnership(
                        first_partner=a,
                        second_partner=b,
                        kind=kind,
                        start_year=year,
                        end_month=2,
                        end_day=3,
                    )
                )
            # Partners, co-parents who were never partners, and an adoption.
            for parent, child, kind in [
                (a, c, "biological"),
                (b, c, "adoptive"),
                (a, d, "biological"),
                (c, d, "biological"),
                (b, d, "adoptive"),
                (c, e, "biological"),
                (d, e, "biological"),
            ]:
                editor.save(ParentChild(parent=parent, child=child, kind=kind))
            editor.save(LifeEvent(person=a, kind="occupation", description="x\ny"))
            editor.save(LifeEvent(person=a, kind="burial"))
            for kind, partner in (("marriage", c), ("partnership", d)):
                editor.save(
                    Partnership(first_partner=e, second_partner=partner, kind=kind)
                )
            editor.save(LifeEvent(person=c, kind="birth", date_text="BEF 1990"))
            editor.save(
                LifeEvent(
                    person=c, kind="residence", description="x", date_text="ABT 2000"
                )
            )
            # Ordinary descriptions, however much they look like dates.
            editor.save(LifeEvent(person=d, kind="other", description="Date: unknown"))
            editor.save(
                LifeEvent(person=d, kind="burial", description="Date: ABT 1", year=1990)
            )
            editor.save(LifeEvent(person=b, kind="other", description="Census"))
        before = tree()
        text, warnings = export_gedcom()
        self.assertEqual(warnings, [])
        undo(self.user, ChangeSet.objects.get())
        report = import_gedcom(text.encode(), self.user)
        self.assertTrue(report.imported, report)
        self.assertEqual(report.losses, [])
        self.assertEqual(tree(), before)

    def test_shared_children_do_not_make_partners_in_other_exports(self) -> None:
        body = GRAMPS.replace("1 MARR\n2 DATE MAR 1975\n1 DIV Y\n2 DATE 1990\n", "")
        report = import_gedcom(document(body, source="Other"), self.user)
        self.assertTrue(report.imported, report)
        self.assertFalse(Partnership.objects.exists())
        self.assertEqual(len(tree()["links"]), 2)
        self.assertEqual(
            [note for note in report.notices if "no partnership" in note],
            [
                (
                    "@F1@: it does not say whether the two were married or partners, "
                    "so no partnership is recorded."
                )
            ],
        )

    def test_childless_family_without_a_relationship_needs_consent_in_other_exports(
        self,
    ) -> None:
        body = (
            "0 @I1@ INDI\n1 FAMS @F1@\n0 @I2@ INDI\n1 FAMS @F1@\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n"
        )
        report = import_gedcom(document(body, source="Other"), self.user)
        self.assertFalse(report.imported)
        self.assertEqual(len(report.losses), 1)

    def test_gramps_infers_undated_marriages_with_one_summary(self) -> None:
        body = (
            "0 @I1@ INDI\n1 FAMS @F1@\n0 @I2@ INDI\n1 FAMS @F1@\n"
            "0 @I3@ INDI\n1 FAMC @F1@\n"
            "0 @I4@ INDI\n1 FAMS @F2@\n0 @I5@ INDI\n1 FAMS @F2@\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 CHIL @I3@\n"
            "0 @F2@ FAM\n1 HUSB @I4@\n1 WIFE @I5@\n"
        )
        report = import_gedcom(document(body), self.user)
        self.assertTrue(report.imported, report)
        self.assertEqual(report.losses, [])
        self.assertEqual(len(report.notices), 1)
        self.assertIn("2 families", report.notices[0])
        self.assertIn("inferred to be undated marriages", report.notices[0])
        unions = list(Partnership.objects.values_list("kind"))
        self.assertEqual(unions, [("marriage",), ("marriage",)])
        for union in Partnership.objects.all():
            self.assertEqual(
                (
                    union.start_year,
                    union.start_month,
                    union.start_day,
                    union.end_year,
                    union.end_month,
                    union.end_day,
                ),
                (None, None, None, None, None, None),
            )

    def test_gramps_keeps_explicit_unions_without_inference_summary(self) -> None:
        cases = {
            "marriage": (
                "1 MARR\n2 DATE 1975\n",
                "marriage",
                (1975, None, None),
                (None, None, None),
            ),
            "divorce": (
                "1 DIV Y\n2 DATE 1990\n",
                "marriage",
                (None, None, None),
                (1990, None, None),
            ),
            "partnership": (
                "1 EVEN\n2 TYPE Partnership\n2 DATE 1980\n",
                "partnership",
                (1980, None, None),
                (None, None, None),
            ),
            "separation": (
                "1 EVEN\n2 TYPE Separation\n2 DATE 1995\n",
                "partnership",
                (None, None, None),
                (1995, None, None),
            ),
        }
        for case, (events, kind, start, end) in cases.items():
            with self.subTest(case):
                body = (
                    "0 @I1@ INDI\n1 FAMS @F1@\n0 @I2@ INDI\n1 FAMS @F1@\n"
                    f"0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n{events}"
                )
                report = import_gedcom(document(body), self.user)
                self.assertTrue(report.imported, report)
                self.assertEqual(report.notices, [])
                union = Partnership.objects.get()
                self.assertEqual(union.kind, kind)
                self.assertEqual(
                    (union.start_year, union.start_month, union.start_day), start
                )
                self.assertEqual((union.end_year, union.end_month, union.end_day), end)
                undo(self.user, ChangeSet.objects.first())

    def test_three_biological_parents_are_still_rejected(self) -> None:
        body = (
            "0 @I1@ INDI\n1 FAMS @F1@\n0 @I2@ INDI\n1 FAMS @F1@\n"
            "0 @I3@ INDI\n1 FAMS @F2@\n"
            "0 @I4@ INDI\n1 FAMC @F1@\n1 FAMC @F2@\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 CHIL @I4@\n"
            "0 @F2@ FAM\n1 HUSB @I3@\n1 CHIL @I4@\n"
        )
        report = import_gedcom(document(body), self.user, accept_losses=True)
        self.assertFalse(report.imported)
        self.assertTrue(
            any("two biological parents" in error for error in report.errors)
        )
        self.assertEqual(len(report.notices), 1)
        self.assertIn("1 family", report.notices[0])
        self.assertIn("inferred to be an undated marriage", report.notices[0])
        self.assertFalse(Person.objects.exists())

    def test_qualified_dates_never_become_exact(self) -> None:
        qualified = [
            "ABT 1950",
            "EST 2 MAR 1950",
            "CAL 1950",
            "BEF 1950",
            "BET 1950 AND 1960",
            "INT 1950 (family story)",
            "@#DJULIAN@ 2 MAR 1900",
            "BET @#DJULIAN@ 1900 AND @#DJULIAN@ 1901",
        ]
        for text in qualified:
            with self.subTest(text):
                body = f"0 @I1@ INDI\n1 BIRT\n2 DATE {text}\n"
                self.assertTrue(import_gedcom(document(body), self.user).imported)
                event = LifeEvent.objects.get()
                self.assertEqual(
                    (event.year, event.month, event.day, event.date_text),
                    (None, None, None, text),
                )
                exported, warnings = export_gedcom()
                self.assertIn(f"\n1 BIRT\n2 DATE {text}\n", exported)
                self.assertEqual(warnings, [])
                undo(self.user, ChangeSet.objects.first())

    def test_written_date_excludes_date_fields_and_survives_undo(self) -> None:
        with edit(self.user) as editor:
            person = Person()
            editor.save(person)
            event = LifeEvent(person=person, kind="birth", date_text="ABT 1949")
            editor.save(event)
        event.year = 1949
        with self.assertRaises(ValidationError), edit(self.user) as editor:
            editor.save(event)
        event.date_text = ""
        with edit(self.user) as editor:
            editor.save(event)
        undo(self.user, ChangeSet.objects.first())
        event.refresh_from_db()
        self.assertEqual((event.year, event.date_text), (None, "ABT 1949"))

    def test_adoption_by_a_missing_parent_imports_nothing(self) -> None:
        family = "0 @F1@ FAM\n1 WIFE @I1@\n1 CHIL @I2@\n"
        parent = "0 @I1@ INDI\n1 FAMS @F1@\n"
        child = "0 @I2@ INDI\n1 FAMC @F1@\n"
        adoption = "1 ADOP Y\n2 FAMC @F1@\n3 ADOP "
        cases = {
            "other parent": parent + child + adoption + "HUSB\n" + family,
            "both parents": parent + child + adoption + "BOTH\n" + family,
            "father relation": parent + child + "2 _FREL Adopted\n" + family,
            "family's child": parent + child + family + "2 _FREL Adopted\n",
            "no parents": child
            + "2 PEDI adopted\n"
            + family.replace("1 WIFE @I1@\n", ""),
        }
        for case, body in cases.items():
            with self.subTest(case):
                report = import_gedcom(document(body), self.user, accept_losses=True)
                self.assertTrue(report.errors)
                self.assertFalse(report.imported)
                self.assertFalse(Person.objects.exists())
        body = parent + child + adoption + "WIFE\n" + family
        self.assertTrue(import_gedcom(document(body), self.user).imported)
        self.assertEqual(ParentChild.objects.get().kind, "adoptive")

    def test_adoption_without_a_family_is_kept_as_an_event(self) -> None:
        body = "0 @I1@ INDI\n1 ADOP Y\n"
        self.assertTrue(import_gedcom(document(body), self.user).imported)
        self.assertEqual(LifeEvent.objects.get().description, "Adoption")

    def test_qualified_union_date_is_a_reported_loss(self) -> None:
        body = GRAMPS.replace("MAR 1975", "ABT 1975")
        report = import_gedcom(document(body), self.user)
        self.assertFalse(report.imported)
        self.assertEqual(len(report.losses), 1)
        report = import_gedcom(document(body), self.user, accept_losses=True)
        self.assertTrue(report.imported)
        self.assertIsNone(Partnership.objects.get().start_year)

    def test_losses_need_consent(self) -> None:
        body = "0 @I1@ INDI\n1 NAME A /B/\n1 NOTE private words\n"
        report = import_gedcom(document(body), self.user)
        self.assertFalse(report.imported)
        self.assertEqual(len(report.losses), 1)
        self.assertNotIn("private words", report.losses[0])
        self.assertFalse(Person.objects.exists())
        self.assertTrue(
            import_gedcom(document(body), self.user, accept_losses=True).imported
        )

    def test_inconsistent_input_imports_nothing(self) -> None:
        cases = {
            "cycle": GRAMPS + "0 @F2@ FAM\n1 HUSB @I3@\n1 CHIL @I2@\n",
            "missing back reference": GRAMPS.replace("1 FAMS @F1@\n", "", 1),
            "dangling": GRAMPS.replace("CHIL @I3@", "CHIL @I9@"),
            "impossible date": GRAMPS.replace("MAR 1975", "31 FEB 1975"),
            "contradiction": GRAMPS.replace("3 ADOP HUSB", "3 ADOP WIFE"),
        }
        cases["cycle"] = (
            cases["cycle"]
            .replace("1 NAME Maria /Sample/\n", "1 NAME Maria /Sample/\n1 FAMC @F2@\n")
            .replace("1 NAME Kid /Sample/\n", "1 NAME Kid /Sample/\n1 FAMS @F2@\n")
        )
        for case, body in cases.items():
            with self.subTest(case):
                report = import_gedcom(document(body), self.user, accept_losses=True)
                self.assertFalse(report.imported)
                self.assertTrue(report.errors)
                self.assertFalse(Person.objects.exists())
                self.assertFalse(ChangeSet.objects.exists())
        truncated = document(GRAMPS).removesuffix(b"0 TRLR\n")
        self.assertTrue(import_gedcom(truncated, self.user).errors)

    def test_commands_are_for_administrators_and_keep_exports_private(self) -> None:
        User.objects.create_user("editor", role=User.Role.EDITOR)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tree.ged"
            with self.assertRaises(CommandError):
                call_command("export_gedcom", str(path), user="editor")
            call_command("export_gedcom", str(path), user="administrator")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                call_command("export_gedcom", str(path), user="administrator")
            path.write_bytes(document(GRAMPS))
            output = StringIO()
            call_command(
                "import_gedcom",
                str(path),
                user="administrator",
                dry_run=True,
                stdout=output,
                stderr=StringIO(),
            )
            self.assertIn("3 people", output.getvalue())
            self.assertFalse(Person.objects.exists())


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "gedcom-import-view-tests",
        }
    }
)
class GedcomImportViewTests(TestCase):
    def setUp(self) -> None:
        self.administrator = User.objects.create_user(
            "administrator", role=User.Role.ADMIN
        )
        self.editor = User.objects.create_user("editor", role=User.Role.EDITOR)
        self.viewer = User.objects.create_user("viewer")
        self.upload_url = reverse("main:gedcom_import")
        self.confirm_url = reverse("main:gedcom_import_confirm")

    def preview(
        self,
        *,
        body: str = GRAMPS,
        name: str = "family.ged",
        content: bytes | None = None,
    ) -> HttpResponse:
        if content is None:
            content = document(body)
        return self.client.post(
            self.upload_url,
            {"file": SimpleUploadedFile(name, content, content_type="text/plain")},
        )

    def test_import_links_are_for_administrators(self) -> None:
        self.client.force_login(self.administrator)
        for url in ("/", "/people/"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "Import GEDCOM")
                self.assertContains(response, self.upload_url)

        for account in (self.editor, self.viewer):
            self.client.force_login(account)
            for url in ("/", "/people/"):
                with self.subTest(account=account, url=url):
                    response = self.client.get(url)
                    self.assertNotContains(response, "Import GEDCOM")
            with self.subTest(account=account, step="preview"):
                self.assertEqual(self.client.get(self.upload_url).status_code, 403)
            with self.subTest(account=account, step="confirm"):
                response = self.client.post(self.confirm_url, {"token": "x"})
                self.assertEqual(response.status_code, 403)

        self.client.logout()
        self.assertEqual(self.client.get(self.upload_url).status_code, 302)

    def test_import_link_is_kept_in_the_empty_tree_state(self) -> None:
        self.client.force_login(self.administrator)
        response = self.client.get("/")
        empty = re.search(
            r'<div class="tree-empty">.*?</div>', response.content.decode(), re.DOTALL
        )
        self.assertIsNotNone(empty)
        assert empty is not None
        self.assertIn("/import/", empty.group(0))
        with edit(self.administrator) as editor:
            editor.save(Person(given_name="Fictional"))
        response = self.client.get("/")
        self.assertNotContains(response, 'class="tree-empty"')
        self.assertContains(response, "Import GEDCOM")
        self.assertContains(self.client.get("/people/"), "Import GEDCOM")

    def test_preview_does_not_change_tree_and_confirmation_imports_once(self) -> None:
        self.client.force_login(self.administrator)
        response = self.preview()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Preview import")
        self.assertContains(response, "3 people")
        self.assertContains(response, "3 life events")
        self.assertFalse(Person.objects.exists())
        self.assertFalse(ChangeSet.objects.exists())

        token = response.context["token"]
        response = self.client.post(self.confirm_url, {"token": token})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")
        self.assertEqual(Person.objects.count(), 3)
        self.assertEqual(ChangeSet.objects.count(), 1)
        self.assertContains(self.client.get("/"), "Νίκος Δοκιμής")

        response = self.client.post(self.confirm_url, {"token": token})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Person.objects.count(), 3)
        self.assertEqual(ChangeSet.objects.count(), 1)

    def test_empty_gedcom_has_no_token_and_cannot_import(self) -> None:
        self.client.force_login(self.administrator)
        response = self.preview(body="")
        self.assertContains(response, "The file has no people to import.")
        self.assertFalse(response.context["token"])
        self.assertNotContains(response, "Confirm import")
        self.assertFalse(Person.objects.exists())

        token = "zero-people"
        self.addCleanup(cache.delete, views._gedcom_preview_key(token))
        cache.set(
            views._gedcom_preview_key(token),
            {
                "user_id": self.administrator.pk,
                "people": 0,
                "file_name": "empty.ged",
                "data": document(""),
            },
            timeout=60,
        )
        response = self.client.post(self.confirm_url, {"token": token})
        self.assertContains(response, "The file has no people to import.")
        self.assertFalse(Person.objects.exists())
        self.assertFalse(ChangeSet.objects.exists())

    def test_different_upload_cannot_override_cached_preview_bytes(self) -> None:
        self.client.force_login(self.administrator)
        first = self.preview()
        first_token = first.context["token"]
        other_body = "0 @I1@ INDI\n1 NAME Other /Person/\n"
        second = self.preview(body=other_body)
        second_token = second.context["token"]
        self.assertNotEqual(first_token, second_token)

        response = self.client.post(
            self.confirm_url,
            {
                "token": first_token,
                "file": SimpleUploadedFile("other.ged", document(other_body)),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Person.objects.count(), 3)
        self.assertTrue(Person.objects.filter(given_name="Νίκος").exists())
        self.assertFalse(Person.objects.filter(given_name="Other").exists())

    def test_losses_are_visible_and_need_explicit_acceptance(self) -> None:
        self.client.force_login(self.administrator)
        body = "0 @I1@ INDI\n1 NAME Fictional /Person/\n1 NOTE private words\n"
        response = self.preview(body=body)
        self.assertContains(response, "Data that will be dropped")
        self.assertContains(response, "NOTE is not supported")
        self.assertNotContains(response, "private words")
        token = response.context["token"]

        response = self.client.post(self.confirm_url, {"token": token})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "To drop the data listed")
        self.assertFalse(Person.objects.exists())

        for value in ("false", "on", "true", ""):
            with self.subTest(accept_losses=value):
                response = self.client.post(
                    self.confirm_url, {"token": token, "accept_losses": value}
                )
                self.assertEqual(response.status_code, 200)
                self.assertFalse(Person.objects.exists())

        response = self.client.post(
            self.confirm_url, {"token": token, "accept_losses": "1"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Person.objects.count(), 1)

    def test_errors_are_visible_and_prevent_confirmation(self) -> None:
        self.client.force_login(self.administrator)
        response = self.preview(content=b"0 HEAD\n")
        self.assertContains(response, "Errors")
        self.assertFalse(response.context["token"])
        self.assertNotContains(response, "Confirm import")

        with edit(self.administrator) as editor:
            editor.save(Person(given_name="Fictional"))
        response = self.preview()
        self.assertContains(response, "The tree already has people; import needs none.")
        self.assertFalse(response.context["token"])
        self.assertEqual(Person.objects.count(), 1)

    def test_confirmed_preview_refuses_a_tree_that_became_populated(self) -> None:
        self.client.force_login(self.administrator)
        response = self.preview()
        token = response.context["token"]
        with edit(self.administrator) as editor:
            editor.save(Person(given_name="Fictional"))
        response = self.client.post(self.confirm_url, {"token": token})
        self.assertContains(response, "The tree already has people; import needs none.")
        self.assertNotContains(response, "Confirm import")
        self.assertEqual(Person.objects.count(), 1)

    def test_stale_or_mismatched_previews_do_not_import(self) -> None:
        self.client.force_login(self.administrator)
        response = self.preview()
        token = response.context["token"]

        other = User.objects.create_user("other", role=User.Role.ADMIN)
        other_client = Client()
        other_client.force_login(other)
        response = other_client.post(self.confirm_url, {"token": token})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "expired or is not available")
        self.assertFalse(Person.objects.exists())

        cache.delete(views._gedcom_preview_key(token))
        response = self.client.post(self.confirm_url, {"token": token})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "expired")
        response = self.client.post(self.confirm_url, {})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Person.objects.exists())

    def test_upload_rejects_large_and_non_gedcom_files(self) -> None:
        self.client.force_login(self.administrator)
        with mock.patch("main.forms.MAX_GEDCOM_UPLOAD_SIZE", 10):
            response = self.preview(content=b"0 HEAD\n0 TRLR\n")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "The file is too large.")
        response = self.preview(name="family.txt")
        self.assertContains(response, "with a .ged extension")
        self.assertFalse(Person.objects.exists())

    def test_oversized_request_is_rejected_before_view_and_csrf_still_works(
        self,
    ) -> None:
        self.client.force_login(self.administrator)
        with mock.patch("main.middleware.MAX_IMPORT_REQUEST_SIZE", 100):
            response = self.preview()
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.content, b"Request is too large.")
        self.assertFalse(Person.objects.exists())

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.administrator)
        csrf_client.get(self.upload_url)
        csrf_token = csrf_client.cookies["csrftoken"].value
        response = csrf_client.post(
            self.upload_url,
            {"file": SimpleUploadedFile("family.ged", document(GRAMPS))},
        )
        self.assertEqual(response.status_code, 403)
        response = csrf_client.post(
            self.upload_url,
            {
                "csrfmiddlewaretoken": csrf_token,
                "file": SimpleUploadedFile("family.ged", document(GRAMPS)),
            },
        )
        self.assertEqual(response.status_code, 200)
        if response.context["token"]:
            self.addCleanup(
                cache.delete,
                views._gedcom_preview_key(response.context["token"]),
            )

    def test_gedcom_diagnostics_are_english_by_default_and_translate_to_greek(
        self,
    ) -> None:
        body = "0 @I1@ INDI\n1 NAME Fictional /Person/\n1 NOTE private words\n"
        report = import_gedcom(document(body), self.administrator)
        self.assertEqual(
            report.losses,
            ["INDI.NOTE is not supported: 1 time(s), first at line 8."],
        )
        self.assertEqual(
            import_gedcom(b"0 HEAD\n", self.administrator).errors,
            ["The file is incomplete: it needs HEAD first and TRLR last."],
        )
        inferred = (
            "0 @I1@ INDI\n1 FAMS @F1@\n0 @I2@ INDI\n1 FAMS @F1@\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n"
        )
        inferred_plural = (
            "0 @I1@ INDI\n1 FAMS @F1@\n0 @I2@ INDI\n1 FAMS @F1@\n"
            "0 @I3@ INDI\n1 FAMS @F2@\n0 @I4@ INDI\n1 FAMS @F2@\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n"
            "0 @F2@ FAM\n1 HUSB @I3@\n1 WIFE @I4@\n"
        )
        english_inferred = import_gedcom(
            document(inferred), self.administrator, dry_run=True
        )
        self.assertIn("1 family", english_inferred.notices[0])
        self.assertIn("inferred to be an undated marriage", english_inferred.notices[0])
        english_plural = import_gedcom(
            document(inferred_plural), self.administrator, dry_run=True
        )
        self.assertIn("2 families", english_plural.notices[0])
        self.assertIn("inferred to be undated marriages", english_plural.notices[0])
        with translation.override("el"):
            greek = import_gedcom(document(body), self.administrator)
            self.assertIn("δεν υποστηρίζεται", greek.losses[0])
            self.assertEqual(
                import_gedcom(b"0 HEAD\n", self.administrator).errors,
                ["Το αρχείο είναι ελλιπές: χρειάζεται HEAD πρώτο και TRLR τελευταίο."],
            )
            greek_inferred = import_gedcom(
                document(inferred), self.administrator, dry_run=True
            )
            self.assertIn(
                "συμπεράθηκε ότι ήταν γάμος χωρίς ημερομηνία",
                greek_inferred.notices[0],
            )
            greek_plural = import_gedcom(
                document(inferred_plural), self.administrator, dry_run=True
            )
            self.assertIn(
                "συμπεράθηκε ότι ήταν γάμοι χωρίς ημερομηνία",
                greek_plural.notices[0],
            )
        self.client.force_login(self.administrator)
        self.client.post("/i18n/setlang/", {"language": "el"})
        response = self.preview(body=body)
        self.assertContains(response, "Δεδομένα που θα απορριφθούν")
        self.assertContains(response, "δεν υποστηρίζεται")
        self.assertNotContains(response, "INDI.NOTE is not supported")

    def test_import_interface_translates(self) -> None:
        self.client.force_login(self.administrator)
        self.client.post("/i18n/setlang/", {"language": "el"})
        response = self.client.get(self.upload_url)
        self.assertContains(response, "Εισαγωγή GEDCOM")
        self.assertContains(response, "Προεπισκόπηση εισαγωγής")
