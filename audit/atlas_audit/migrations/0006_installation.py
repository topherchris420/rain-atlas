from django.db import migrations, models


def initialize(apps, schema_editor):
    apps.get_model("atlas_audit", "Installation").objects.using(schema_editor.connection.alias).create(id=1)


class Migration(migrations.Migration):
    dependencies = [("atlas_audit", "0005_archive_scope")]
    operations = [
        migrations.CreateModel(
            name="Installation",
            fields=[
                ("id", models.PositiveSmallIntegerField(primary_key=True, serialize=False)),
                ("policy", models.JSONField(null=True)),
                ("recovering", models.BooleanField(default=False)),
            ],
        ),
        migrations.RunPython(initialize, migrations.RunPython.noop),
    ]
