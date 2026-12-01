"""
Celery tasks: sending a single notification (called right after it's
created), and the periodic reminder scan.

CELERY_TASK_ALWAYS_EAGER is True in dev (see settings/dev.py) so these
run synchronously and are testable without a running worker - staging and
prod run them for real through Celery/Redis, unchanged.
"""
import datetime

from celery import shared_task
from django.utils import timezone

from .models import Notification, NotificationStatus
from .providers import get_provider


@shared_task
def send_notification_task(notification_id):
    try:
        notification = Notification.objects.get(pk=notification_id)
    except Notification.DoesNotExist:
        return

    try:
        provider = get_provider(notification.channel)
        provider.send(notification)
        notification.status = NotificationStatus.SENT
        notification.sent_at = timezone.now()
        notification.error_message = ""
    except Exception as exc:  # noqa: BLE001 - genuinely want to catch any provider failure
        notification.status = NotificationStatus.FAILED
        notification.error_message = str(exc)

    notification.save(update_fields=["status", "sent_at", "error_message"])


@shared_task
def send_appointment_reminders():
    """
    Periodic task (see config/celery.py's beat schedule). Finds
    appointments starting in the next reminder window that don't already
    have a reminder notification on record, and sends one for each. The
    "already has one" check is what makes this safe to run hourly without
    double-notifying anyone even though the window overlaps itself.
    """
    from apps.appointments.models import Appointment, AppointmentStatus

    window_start = timezone.now()
    window_end = window_start + datetime.timedelta(hours=25)  # slightly over a day - see reminder logic below

    candidates = Appointment.objects.filter(
        start_time__gte=window_start,
        start_time__lte=window_end,
        status__in=[AppointmentStatus.BOOKED, AppointmentStatus.CONFIRMED],
    )

    sent_count = 0
    for appointment in candidates:
        already_reminded = Notification.objects.filter(
            resource_type="appointment", resource_id=str(appointment.pk),
            notification_type="appointment_reminder",
        ).exists()
        if already_reminded:
            continue

        from .services import notify_appointment_reminder
        notify_appointment_reminder(appointment)
        sent_count += 1

    return sent_count
