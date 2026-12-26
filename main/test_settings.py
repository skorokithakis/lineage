import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import TestCase

BASE_DIR = Path(__file__).resolve().parent.parent


class ProductionDatabaseSettingsTests(TestCase):
    def run_settings(
        self, **environment: str | None
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        for name in ("DATABASE_URL", "SQLITE_PATH"):
            env.pop(name, None)
        env.update(
            {
                "PRODUCTION": "1",
                "SECRET_KEY": "test-secret",
                "ALLOWED_HOSTS": "example.com",
            }
        )
        for name, value in environment.items():
            if value is None:
                env.pop(name, None)
            else:
                env[name] = value
        return subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import json; from lineage import settings; "
                    "print(json.dumps(settings.DATABASES['default']))"
                ),
            ],
            cwd=BASE_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def database(self, **environment: str | None) -> dict[str, object]:
        result = self.run_settings(**environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        database: dict[str, object] = json.loads(result.stdout)
        return database

    def test_dokku_database_url_uses_postgres(self) -> None:
        database = self.database(
            DATABASE_URL="postgres://lineage:secret@db.example.com:5432/lineage"
        )
        self.assertEqual(database["NAME"], "lineage")
        self.assertEqual(database["USER"], "lineage")
        self.assertEqual(database["PASSWORD"], "secret")
        self.assertEqual(database["HOST"], "db.example.com")
        self.assertEqual(database["PORT"], 5432)
        self.assertEqual(database["ENGINE"], "django.db.backends.postgresql")

    def test_sqlite_path_uses_sqlite(self) -> None:
        database = self.database(SQLITE_PATH="/data/db.sqlite3")
        self.assertEqual(database["NAME"], "/data/db.sqlite3")
        self.assertEqual(database["ENGINE"], "django.db.backends.sqlite3")

    def test_missing_database_configuration_fails_closed(self) -> None:
        for environment in (
            {"DATABASE_URL": None, "SQLITE_PATH": None},
            {"DATABASE_URL": "", "SQLITE_PATH": ""},
        ):
            with self.subTest(environment=environment):
                result = self.run_settings(**environment)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("DATABASE_URL", result.stderr)
                self.assertIn("SQLITE_PATH", result.stderr)
