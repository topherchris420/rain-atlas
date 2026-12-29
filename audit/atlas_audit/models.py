"""Mutable account and workflow indexes point to immutable, individually signed events."""

from uuid import uuid4

from django.conf import settings
from django.db import models

from .proofs import BEGIN

USER = settings.AUTH_USER_MODEL
PROTECT = models.PROTECT


class Workspace(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    slug = models.SlugField(max_length=52, unique=True)
    name = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)
    head = models.CharField(max_length=71, default=BEGIN)
    sequence = models.PositiveBigIntegerField(default=0)
    demo = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class Member(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ENGINEER = "engineer", "Engineer"
        REVIEWER = "reviewer", "Reviewer"
        AUDITOR = "auditor", "Auditor"

    user = models.ForeignKey(USER, on_delete=PROTECT)
    workspace = models.ForeignKey(Workspace, on_delete=PROTECT)
    role = models.CharField(max_length=16, choices=Role.choices)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "workspace"], name="member_once")]

    def __str__(self):
        return f"{self.user_id} in {self.workspace_id}"


class Identity(models.Model):
    """Operator-provisioned issuer and subject. Email and user-controlled claims never grant access."""

    user = models.OneToOneField(USER, on_delete=models.CASCADE)
    issuer = models.CharField(max_length=512)
    subject = models.CharField(max_length=255)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["issuer", "subject"], name="unique_external_subject")]

    def __str__(self):
        return f"External account {self.user_id}"


class AccessKey(models.Model):
    class Scope(models.TextChoices):
        SUBMIT = "submit", "Build submissions"
        SCREEN = "screen", "Support screening"
        OBSERVE = "observe", "Monitoring"
        ARCHIVE = "archive", "Event archive"

    id = models.UUIDField(default=uuid4, primary_key=True, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=PROTECT)
    name = models.CharField(max_length=64)
    scope = models.CharField(max_length=16, choices=Scope.choices)
    sponsor = models.ForeignKey(USER, on_delete=PROTECT)
    secret_digest = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)

    def __str__(self):
        return self.name


class Event(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=PROTECT)
    number = models.PositiveBigIntegerField()
    at = models.DateTimeField()
    kind = models.CharField(max_length=48)
    resource = models.UUIDField()
    actor = models.CharField(max_length=64)
    units = models.PositiveBigIntegerField(default=0)
    digest = models.CharField(max_length=71, unique=True)
    receipt = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["workspace", "number"], name="workspace_sequence")]
        indexes = [
            models.Index(fields=["workspace", "at"], name="event_period"),
            models.Index(fields=["workspace", "resource"], name="entity_history"),
        ]

    def __str__(self):
        return f"{self.workspace_id} / {self.number} · {self.kind}"


class Vault(models.Model):
    """Erase private records independently from the signed counts."""

    event = models.OneToOneField(Event, primary_key=True, on_delete=PROTECT)
    ciphertext = models.BinaryField()

    def __str__(self):
        return f"Private data for event {self.event_id}"


class Suite(models.Model):
    id = models.UUIDField(default=uuid4, primary_key=True, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=PROTECT)
    name = models.CharField(max_length=64)
    event = models.OneToOneField(Event, on_delete=PROTECT, related_name="registered_suite")
    retired = models.OneToOneField(Event, on_delete=PROTECT, null=True, related_name="+")
    purged = models.OneToOneField(Event, on_delete=PROTECT, null=True, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["workspace", "name"], name="fixed_suite_names")]

    def __str__(self):
        return self.name


class Run(models.Model):
    id = models.UUIDField(default=uuid4, primary_key=True, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=PROTECT)
    suite = models.ForeignKey(Suite, on_delete=PROTECT)
    build = models.CharField(max_length=64)
    model = models.CharField(max_length=64)
    event = models.OneToOneField(Event, on_delete=PROTECT, related_name="submitted_run")
    decision = models.OneToOneField(Event, on_delete=PROTECT, null=True, related_name="+")
    revoked = models.OneToOneField(Event, on_delete=PROTECT, null=True, related_name="+")
    purged = models.OneToOneField(Event, on_delete=PROTECT, null=True, related_name="+")
    idempotency = models.CharField(max_length=71, unique=True)
    status = models.CharField(max_length=12)
    valid_until = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["suite", "build"], name="one_build_per_suite")]
        indexes = [models.Index(fields=["workspace", "status"], name="review_queue")]

    def __str__(self):
        return self.build


class Catalog(models.Model):
    """An operator can replace an active, date-bound support snapshot."""

    id = models.UUIDField(default=uuid4, primary_key=True, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=PROTECT)
    event = models.OneToOneField(Event, on_delete=PROTECT, related_name="+")
    replaced = models.OneToOneField(Event, on_delete=PROTECT, null=True, related_name="+")
    purged = models.OneToOneField(Event, on_delete=PROTECT, null=True, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace"], condition=models.Q(replaced=None), name="one_active_catalog"
            )
        ]

    def __str__(self):
        return str(self.id)


class Screening(models.Model):
    id = models.UUIDField(default=uuid4, primary_key=True, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=PROTECT)
    catalog = models.ForeignKey(Catalog, on_delete=PROTECT)
    event = models.OneToOneField(Event, on_delete=PROTECT, related_name="+")
    idempotency = models.CharField(max_length=71, unique=True)
    reviewed = models.OneToOneField(Event, on_delete=PROTECT, null=True, related_name="+")
    revoked = models.OneToOneField(Event, on_delete=PROTECT, null=True, related_name="+")
    purged = models.OneToOneField(Event, on_delete=PROTECT, null=True, related_name="+")

    def __str__(self):
        return str(self.id)


class Throttle(models.Model):
    """Short-lived keyed counters shared by all server processes."""

    key = models.CharField(max_length=64, primary_key=True)
    expires_at = models.DateTimeField(db_index=True)
    attempts = models.PositiveIntegerField()

    def __str__(self):
        return "Request limit"


class Installation(models.Model):
    """Singleton operated by the database owner. The runtime has SELECT only."""

    id = models.PositiveSmallIntegerField(primary_key=True)
    policy = models.JSONField(null=True)
    recovering = models.BooleanField(default=False)

    def __str__(self):
        return "Installation policy"
