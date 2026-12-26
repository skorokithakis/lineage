import shutil
import subprocess
from pathlib import Path

from django.test import SimpleTestCase


class JavaScriptTests(SimpleTestCase):
    def run_node_test(self, filename: str) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is unavailable.")
        assert node is not None
        script = Path(__file__).resolve().parent.parent / "static" / "js" / filename
        result = subprocess.run(
            [node, "--test", str(script)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_out_of_order_profile_panel_responses(self) -> None:
        self.run_node_test("profile-panel.test.js")

    def test_person_select(self) -> None:
        self.run_node_test("person-select.test.js")

    def test_menu_closing_and_focus_behaviour(self) -> None:
        self.run_node_test("menu.test.js")

    def test_person_search_fetching_and_selection(self) -> None:
        self.run_node_test("person-search.test.js")

    def test_dialog_opening_focus_and_autoshow(self) -> None:
        self.run_node_test("dialogs.test.js")
