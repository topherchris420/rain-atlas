"""Exercise the actual wheel, not a shadow copy. Invoke with python -I tests/run.py."""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import django
from django.core.management import call_command

from atlas_audit import config


def main():
    # Never inherit production database or authentication settings in a test run.
    for key in list(os.environ):
        if key.startswith(config.ENV):
            del os.environ[key]
    os.environ["DJANGO_SETTINGS_MODULE"] = "atlas_audit.settings"
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "test"
        config.initialize_keys(root)
        os.environ["ATLAS_AUDIT_HOME"] = str(root)
        if "ATLAS_TEST_PGPORT" in os.environ:
            os.environ.update(
                ATLAS_AUDIT_PGHOST="127.0.0.1",
                ATLAS_AUDIT_PGPORT=os.environ["ATLAS_TEST_PGPORT"],
                ATLAS_AUDIT_PGUSER="postgres",
                ATLAS_AUDIT_PGDATABASE="postgres",
                ATLAS_AUDIT_PGSSLMODE="disable",
            )
            config.store_secret(root / "postgres.password", os.environ["ATLAS_TEST_PGPASSWORD"].encode())
        django.setup()
        from django.conf import settings

        settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
        call_command("check", verbosity=0)
        call_command("makemigrations", "atlas_audit", "--check", "--dry-run", verbosity=0)
        call_command("test", *(sys.argv[1:] or [str(Path(__file__).parent)]), interactive=False, verbosity=1)


if __name__ == "__main__":
    main()
