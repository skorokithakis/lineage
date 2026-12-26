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
        for name in ("DATABASE_URL", "POSTGRES_PASSWORD", "IN_DOCKER"):
            env.pop(name, None)
        env.update(
            {
                "PRODUCTION": "1",
                "SECRET_KEY": "test-secret",
                "ALLOWED_HOSTS": "example.com",
                "REDIS_URL": "redis://redis/1",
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

    def test_compose_password_is_used_directly(self) -> None:
        password = "p@ss:w/rd?%20#"
        database = self.database(POSTGRES_PASSWORD=password)
        self.assertEqual(database["PASSWORD"], password)
        self.assertEqual(database["NAME"], "postgres")
        self.assertEqual(database["USER"], "postgres")
        self.assertEqual(database["HOST"], "db")
        self.assertEqual(database["PORT"], 5432)
        self.assertEqual(database["ENGINE"], "django.db.backends.postgresql")

    def test_missing_or_empty_postgres_password_fails_closed(self) -> None:
        for value in (None, ""):
            with self.subTest(value=value):
                result = self.run_settings(POSTGRES_PASSWORD=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("POSTGRES_PASSWORD", result.stderr)

    def test_dokku_database_url_is_still_used(self) -> None:
        database = self.database(
            DATABASE_URL="postgres://lineage:secret@db.example.com:5432/lineage"
        )
        self.assertEqual(database["NAME"], "lineage")
        self.assertEqual(database["USER"], "lineage")
        self.assertEqual(database["PASSWORD"], "secret")
        self.assertEqual(database["HOST"], "db.example.com")
        self.assertEqual(database["PORT"], 5432)
