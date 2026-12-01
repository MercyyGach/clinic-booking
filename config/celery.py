"""
Celery application instance. Handles background sending (notifications)
and the periodic reminder scan - kept narrow in scope per the Milestone 1
architecture decision: booking logic itself stays synchronous, only
side-effects like sending an email go through here.
"""
import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("hospital_system")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "send-appointment-reminders": {
        "task": "apps.notifications.tasks.send_appointment_reminders",
        "schedule": 3600.0,  # hourly
    },
}
