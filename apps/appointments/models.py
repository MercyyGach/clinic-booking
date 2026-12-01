"""
Models for the appointments app: AppointmentType and Appointment.

The double-booking guarantee lives here, at the database level, not in
application code. See Appointment.Meta.constraints - it's a Postgres
EXCLUDE constraint, not a unique_together or an application-side check.
Application code (services.py) still validates hours/lunch/leave/holidays
before attempting a save, but even if that logic had a bug, or two
requests raced past it simultaneously, the database itself refuses a
second overlapping row for the same doctor. This is why the project
standardized on Postgres over MySQL/SQLite back in the architecture
discussion - MySQL has no equivalent to EXCLUDE USING gist.
"""
import uuid

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.db import models
from django.db.models import F, Func, Q


class AppointmentType(models.Model):
    """
    Configurable per brief section 4 - "the system should allow
    administrators to configure these durations", not hard-code
    first-visit=60/follow-up=45 in code.
    """
    class Category(models.TextChoices):
        FIRST_VISIT = "first_visit", "First visit / consultation"
        FOLLOW_UP = "follow_up", "Follow-up"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100, unique=True)
    # Drives which intake form the doctor sees (brief section 5 - "the
    # doctor interface and intake form should dynamically change
    # depending on the appointment type"). Kept as an explicit admin-set
    # field rather than guessed from the name string, which would break
    # the moment someone names a type something like "New Patient Visit".
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.FIRST_VISIT)
    default_duration_minutes = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.name} ({self.default_duration_minutes} min)"


class AppointmentStatus(models.TextChoices):
    """Brief section 6 - the full appointment lifecycle."""
    BOOKED = "booked", "Booked"
    CONFIRMED = "confirmed", "Confirmed"
    ARRIVED = "arrived", "Arrived"
    WAITING = "waiting", "Waiting"
    CALLED = "called", "Called"
    IN_SESSION = "in_session", "In session"
    COMPLETED = "completed", "Completed"
    CANCELLED = "cancelled", "Cancelled"
    RESCHEDULED = "rescheduled", "Rescheduled"
    NO_SHOW = "no_show", "No-show"


# Statuses that still occupy the doctor's time and must block a new
# overlapping booking. Cancelled/rescheduled/no-show appointments free
# the slot back up - a patient who cancels shouldn't leave a "ghost"
# booking that blocks everyone else from that time.
BLOCKING_STATUSES = [
    AppointmentStatus.BOOKED,
    AppointmentStatus.CONFIRMED,
    AppointmentStatus.ARRIVED,
    AppointmentStatus.WAITING,
    AppointmentStatus.CALLED,
    AppointmentStatus.IN_SESSION,
    AppointmentStatus.COMPLETED,
]

# Complement of the above - statuses that free the slot back up.
RELEASING_STATUSES = [
    AppointmentStatus.CANCELLED,
    AppointmentStatus.RESCHEDULED,
    AppointmentStatus.NO_SHOW,
]


class Appointment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    patient = models.ForeignKey(
        "patients.Patient", on_delete=models.PROTECT, related_name="appointments"
    )
    doctor = models.ForeignKey(
        "doctors.Doctor", on_delete=models.PROTECT, related_name="appointments"
    )
    appointment_type = models.ForeignKey(AppointmentType, on_delete=models.PROTECT)

    start_time = models.DateTimeField()
    end_time = models.DateTimeField()

    # Database-generated column: always exactly tstzrange(start_time,
    # end_time), maintained by Postgres itself, never set from Python.
    # This is what the exclusion constraint below actually checks against.
    time_range = models.GeneratedField(
        expression=Func(F("start_time"), F("end_time"), function="TSTZRANGE"),
        output_field=DateTimeRangeField(),
        db_persist=True,
    )

    status = models.CharField(
        max_length=20, choices=AppointmentStatus.choices, default=AppointmentStatus.BOOKED
    )

    # Audit trail for cancellation/rescheduling (brief sections 10 & 11) -
    # the row is never deleted, only its status changed, so history survives.
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="cancelled_appointments",
    )
    cancellation_reason = models.CharField(max_length=255, blank=True)
    rescheduled_from = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="rescheduled_to"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Set when the patient checks in (self-service or via receptionist).
    # This - not created_at, not start_time - is what orders the queue:
    # a patient who arrives early and checks in first should be seen
    # before one whose appointment was merely booked earlier (brief
    # section 8 - queue position reflects arrival, not booking history).
    checked_in_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # THE double-booking guarantee. Reads as: "no two rows for the
            # same doctor may have overlapping time_ranges, unless one of
            # them is cancelled/rescheduled/no-show." Enforced by Postgres
            # itself at INSERT/UPDATE time - not something application
            # code can accidentally bypass by skipping a check.
            ExclusionConstraint(
                name="exclude_overlapping_appointments_per_doctor",
                expressions=[
                    ("doctor", RangeOperators.EQUAL),
                    ("time_range", RangeOperators.OVERLAPS),
                ],
                condition=Q(status__in=BLOCKING_STATUSES),
            ),
            models.CheckConstraint(
                check=Q(start_time__lt=F("end_time")),
                name="appointment_start_before_end",
            ),
        ]
        indexes = [
            models.Index(fields=["doctor", "start_time"]),
            models.Index(fields=["patient", "start_time"]),
        ]
        ordering = ["start_time"]

    def __str__(self):
        return f"{self.patient} with {self.doctor} at {self.start_time}"
