"""Block replacement of history even via ordinary bulk ORM writes."""
from django.db import migrations


def protect(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            CREATE FUNCTION atlas_deny_event_edit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'ATLAS audit events cannot be updated or deleted'; END;
            $$;
        """)
        schema_editor.execute("""
            CREATE TRIGGER atlas_guard_events BEFORE UPDATE OR DELETE OR TRUNCATE ON atlas_audit_event
            FOR EACH STATEMENT EXECUTE FUNCTION atlas_deny_event_edit()
        """)
    elif schema_editor.connection.vendor == "sqlite":
        for op in ("UPDATE","DELETE"):
            schema_editor.execute(f"""
                CREATE TRIGGER atlas_deny_{op} BEFORE {op} ON atlas_audit_event
                BEGIN SELECT RAISE(ABORT, 'ATLAS audit events cannot be updated or deleted'); END
            """)
    else:
        raise RuntimeError("ATLAS Audit requires PostgreSQL or SQLite")


def unprotect(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("DROP TRIGGER atlas_guard_events ON atlas_audit_event")
        schema_editor.execute("DROP FUNCTION atlas_deny_event_edit()")
    else:
        for op in ("UPDATE","DELETE"):
            schema_editor.execute(f"DROP TRIGGER atlas_deny_{op}")


class Migration(migrations.Migration):
    dependencies = [("atlas_audit","0001_initial")]
    operations = [migrations.RunPython(protect,unprotect)]
