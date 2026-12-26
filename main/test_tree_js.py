import shutil
import subprocess
from pathlib import Path

from django.test import SimpleTestCase


class ProfilePanelJSTests(SimpleTestCase):
    def test_out_of_order_profile_panel_responses(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is unavailable.")
        assert node is not None
        script = (
            Path(__file__).resolve().parent.parent
            / "static"
            / "js"
            / "profile-panel.test.js"
        )
        result = subprocess.run(
            [node, "--test", str(script)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
