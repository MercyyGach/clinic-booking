"""
The append-only audit log (brief section 18).

"Append-only" here isn't just a convention application code follows - a
Postgres trigger (added in migration 0002) physically rejects any UPDATE
or DELETE on this table, at the database level, no matter what code path
tries it. That's a deliberately stronger guarantee than "the admin site
happens to hide the delete button" - see migrations/0002_append_only.py
for the actual mechanism, and services.py for how entries get written.
"""
import uuid

from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # SET_NULL, not CASCADE or PROTECT: a deleted user account should
    # never be able to delete their own history by association, and the
    # log entry itself must survive regardless of what happens to the
    # account that generated it.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="audit_log_entries",
    )
    # Kept even when `user` is null (e.g. a failed login with a bad
    # username) - the log should still show what was attempted.
    username_attempted = models.CharField(max_length=150, blank=True)

    action = models.CharField(max_length=100)
    resource_type = models.CharField(max_length=100, blank=True)
    # Stored as text, not a FK - this table logs actions across every app
    # in the system (appointments, consultations, accounts...), and a
    # generic FK would couple the audit app to all of them. A string ID
    # plus resource_type is enough to look the record up if needed.
    resource_id = models.CharField(max_length=64, blank=True)

    metadata = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["resource_type", "resource_id"]),
            models.Index(fields=["user", "created_at"]),
        ]

    def __str__(self):
        who = self.user or self.username_attempted or "anonymous"
        return f"{self.created_at} - {who} - {self.action}"
