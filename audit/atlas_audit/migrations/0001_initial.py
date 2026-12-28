import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Event',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('number', models.PositiveBigIntegerField()),
                ('at', models.DateTimeField()),
                ('kind', models.CharField(max_length=48)),
                ('resource', models.UUIDField()),
                ('actor', models.CharField(max_length=64)),
                ('units', models.PositiveBigIntegerField(default=0)),
                ('digest', models.CharField(max_length=71, unique=True)),
                ('receipt', models.JSONField()),
            ],
        ),
        migrations.CreateModel(
            name='Throttle',
            fields=[
                ('key', models.CharField(max_length=64, primary_key=True, serialize=False)),
                ('expires_at', models.DateTimeField(db_index=True)),
                ('attempts', models.PositiveIntegerField()),
            ],
        ),
        migrations.CreateModel(
            name='Workspace',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('slug', models.SlugField(max_length=52, unique=True)),
                ('name', models.CharField(max_length=80)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('head', models.CharField(default='sha256:0000000000000000000000000000000000000000000000000000000000000000', max_length=71)),
                ('sequence', models.PositiveBigIntegerField(default=0)),
                ('demo', models.BooleanField(default=False)),
            ],
        ),
        migrations.CreateModel(
            name='Vault',
            fields=[
                ('event', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, primary_key=True, serialize=False, to='atlas_audit.event')),
                ('ciphertext', models.BinaryField()),
            ],
        ),
        migrations.CreateModel(
            name='Catalog',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('event', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='atlas_audit.event')),
                ('purged', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='atlas_audit.event')),
                ('replaced', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='atlas_audit.event')),
                ('workspace', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='atlas_audit.workspace')),
            ],
        ),
        migrations.CreateModel(
            name='Suite',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('name', models.CharField(max_length=64)),
                ('event', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='registered_suite', to='atlas_audit.event')),
                ('purged', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='atlas_audit.event')),
                ('retired', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='atlas_audit.event')),
                ('workspace', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='atlas_audit.workspace')),
            ],
        ),
        migrations.CreateModel(
            name='Screening',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('idempotency', models.CharField(max_length=71, unique=True)),
                ('catalog', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='atlas_audit.catalog')),
                ('event', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='atlas_audit.event')),
                ('purged', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='atlas_audit.event')),
                ('workspace', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='atlas_audit.workspace')),
            ],
        ),
        migrations.CreateModel(
            name='Run',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('build', models.CharField(max_length=64)),
                ('model', models.CharField(max_length=64)),
                ('idempotency', models.CharField(max_length=71, unique=True)),
                ('status', models.CharField(max_length=12)),
                ('decision', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='atlas_audit.event')),
                ('event', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='submitted_run', to='atlas_audit.event')),
                ('purged', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='atlas_audit.event')),
                ('revoked', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='atlas_audit.event')),
                ('suite', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='atlas_audit.suite')),
                ('workspace', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='atlas_audit.workspace')),
            ],
        ),
        migrations.CreateModel(
            name='Member',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('role', models.CharField(choices=[('owner', 'Owner'), ('engineer', 'Engineer'), ('reviewer', 'Reviewer'), ('auditor', 'Auditor')], max_length=16)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('workspace', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='atlas_audit.workspace')),
            ],
        ),
        migrations.AddField(
            model_name='event',
            name='workspace',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='atlas_audit.workspace'),
        ),
        migrations.CreateModel(
            name='AccessKey',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('name', models.CharField(max_length=64)),
                ('scope', models.CharField(choices=[('submit', 'Build submissions'), ('screen', 'Support screening'), ('observe', 'Monitoring')], max_length=16)),
                ('secret_digest', models.CharField(max_length=64, unique=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('expires_at', models.DateTimeField()),
                ('revoked_at', models.DateTimeField(null=True)),
                ('sponsor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('workspace', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='atlas_audit.workspace')),
            ],
        ),
        migrations.CreateModel(
            name='Identity',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('issuer', models.CharField(max_length=512)),
                ('subject', models.CharField(max_length=255)),
                ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('issuer', 'subject'), name='unique_external_subject')],
            },
        ),
        migrations.AddConstraint(
            model_name='suite',
            constraint=models.UniqueConstraint(fields=('workspace', 'name'), name='fixed_suite_names'),
        ),
        migrations.AddIndex(
            model_name='run',
            index=models.Index(fields=['workspace', 'status'], name='review_queue'),
        ),
        migrations.AddConstraint(
            model_name='run',
            constraint=models.UniqueConstraint(fields=('suite', 'build'), name='one_build_per_suite'),
        ),
        migrations.AddConstraint(
            model_name='member',
            constraint=models.UniqueConstraint(fields=('user', 'workspace'), name='member_once'),
        ),
        migrations.AddIndex(
            model_name='event',
            index=models.Index(fields=['workspace', 'at'], name='event_period'),
        ),
        migrations.AddIndex(
            model_name='event',
            index=models.Index(fields=['workspace', 'resource'], name='entity_history'),
        ),
        migrations.AddConstraint(
            model_name='event',
            constraint=models.UniqueConstraint(fields=('workspace', 'number'), name='workspace_sequence'),
        ),
        migrations.AddConstraint(
            model_name='catalog',
            constraint=models.UniqueConstraint(condition=models.Q(('replaced', None)), fields=('workspace',), name='one_active_catalog'),
        ),
    ]
