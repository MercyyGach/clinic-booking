"""Run every 5-10 minutes (cron or a systemd timer). Sends a reminder the day before and 2 hours before each visit."""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from scheduling import notify, waitlist
from scheduling.models import Appointment, Reminder

DAY, SOON, WELL_AHEAD, JUST_BOOKED = timedelta(hours=24), timedelta(hours=2), timedelta(hours=26), timedelta(minutes=30)


def text(kind, a, now):
    when = a.starts_at.astimezone(waitlist.TZ)
    hhmm = when.strftime("%H:%M")
    if kind == "two_hours":
        return f"Reminder: your visit with {a.doctor.name} is today at {hhmm} at {a.clinic.name}."
    day = "today" if when.date() == now.astimezone(waitlist.TZ).date() else "tomorrow"
    return (f"Reminder: you have a visit with {a.doctor.name} {day} at {hhmm} at {a.clinic.name}. "
            "To cancel, sign in (up to 12 hours before) or call the clinic.")


def due(a, now):
    until = a.starts_at - now
    if a.created_at and now - a.created_at < JUST_BOOKED:
        return None  # they were told when they booked
    if until <= SOON:
        return "two_hours"
    if until <= DAY and (a.created_at is None or a.starts_at - a.created_at > WELL_AHEAD):
        return "day_before"
    return None


class Command(BaseCommand):
    help = "Send visit reminders by email and SMS."

    def handle(self, *args, **opts):
        now, sent = timezone.now(), 0
        rows = (Appointment.objects.filter(status__in=("booked", "checked_in"), starts_at__gt=now, starts_at__lte=now + DAY,
                                           patient__status="active").select_related("patient__user", "doctor", "clinic"))
        for a in rows:
            kind = due(a, now)
            if not kind or not a.patient.user:
                continue
            _, fresh = Reminder.objects.get_or_create(appointment=a, kind=kind)  # claim first so overlapping runs never double-send
            if fresh:
                notify.send(a.patient.user, "Appointment reminder", text(kind, a, now))
                sent += 1
        self.stdout.write(f"Reminders sent: {sent}")
