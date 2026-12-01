"""
Models for the notifications app: a record of every notification sent (or
attempted), regardless of channel. This exists as its own table - not
just a fire-and-forget email call - so a failed send is visible and
retriable, and so "did the patient get notified about this cancellation"
has a real answer.
"""
import uuid

from django.conf import settings
from django.db import models


class NotificationChannel(models.TextChoices):
    EMAIL = "email", "Email"
    SMS = "sms", "SMS"


class NotificationStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    SENT = "sent", "Sent"
    FAILED = "failed", "Failed"


class Notification(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    channel = models.CharField(max_length=10, choices=NotificationChannel.choices)
    notification_type = models.CharField(max_length=50)  # e.g. appointment_confirmation

    subject = models.CharField(max_length=200, blank=True)
    body = models.TextField()

    # Generic reference, same pattern as AuditLog - a notification can be
    # about an appointment today, a lab result later, without a hard FK
    # into every possible source app.
    resource_type = models.CharField(max_length=100, blank=True)
    resource_id = models.CharField(max_length=64, blank=True)

    status = models.CharField(max_length=10, choices=NotificationStatus.choices, default=NotificationStatus.PENDING)
    error_message = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["resource_type", "resource_id"])]

    def __str__(self):
        return f"{self.notification_type} to {self.recipient} ({self.status})"
