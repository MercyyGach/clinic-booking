"""
Booking service: slot generation and the actual booking transaction.

Two separate concerns, kept in two functions, on purpose:

- get_available_slots() answers "what could a patient book?" - pure
  read-only computation, safe to call as often as the UI needs.
- book_appointment() is the only place a new Appointment is ever created.
  It re-validates everything get_available_slots() would have shown
  (never trust that the slot a client asked for is still what the client
  saw - time passes between page load and submit) and relies on the
  database's own exclusion constraint as the final word on conflicts,
  not on re-running the same read that already has a race window.
"""
import datetime

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.administration.models import FacilitySettings, Holiday
from apps.doctors.models import DoctorLeave, DoctorSchedule

from .models import RELEASING_STATUSES, Appointment, AppointmentStatus


class SlotUnavailableError(Exception):
    """Raised when the requested time can't be booked - conflict, outside
    hours, lunch, holiday, or doctor leave. The message is safe to show
    directly to the patient."""


class AppointmentActionError(Exception):
    """Raised when a cancel/reschedule action isn't allowed - wrong state
    (already completed/cancelled), or a patient acting outside the
    configured cancellation window. Message is safe to show directly."""


class NotAuthorizedError(Exception):
    """Raised when the acting user isn't allowed to act on this specific
    appointment (e.g. a patient acting on someone else's booking). Kept
    separate from AppointmentActionError so views can map it to 403
    rather than 400/409 without string-matching the message."""


def _local_dt(date, time_):
    """Combine a date and a naive local clock time into an aware datetime
    in the project's configured timezone (Africa/Nairobi)."""
    tz = timezone.get_current_timezone()
    return timezone.make_aware(datetime.datetime.combine(date, time_), tz)


def get_available_slots(doctor, date, appointment_type):
    """
    Returns a list of (start, end) aware-datetime tuples the given doctor
    could be booked for on the given date, for the given appointment type.

    Computed on every call from source data (schedule, leave, hospital
    hours, existing bookings) rather than stored as pre-generated "slot"
    rows - a stored slots table would need to be kept in perfect sync with
    every appointment change, leave request, and schedule edit, which is
    exactly the kind of state-duplication bug this design avoids.
    """
    if Holiday.objects.filter(date=date).exists():
        return []

    if DoctorLeave.objects.filter(
        doctor=doctor, start_date__lte=date, end_date__gte=date
    ).exists():
        return []

    weekday = date.weekday()
    schedule_blocks = DoctorSchedule.objects.filter(doctor=doctor, weekday=weekday)
    if not schedule_blocks.exists():
        return []

    facility = FacilitySettings.load()
    duration = datetime.timedelta(minutes=appointment_type.default_duration_minutes)

    lunch_start = _local_dt(date, facility.lunch_start)
    lunch_end = _local_dt(date, facility.lunch_end)
    facility_open = _local_dt(date, facility.opening_time)
    facility_close = _local_dt(date, facility.closing_time)

    # Already-booked (active) appointments for this doctor on this date -
    # fetched once, checked in memory, cheaper than a query per candidate slot.
    booked = list(
        Appointment.objects.filter(
            doctor=doctor,
            start_time__date=date,
        )
        .exclude(status__in=RELEASING_STATUSES)
        .values_list("start_time", "end_time")
    )

    slots = []
    for block in schedule_blocks:
        block_start = max(_local_dt(date, block.start_time), facility_open)
        block_end = min(_local_dt(date, block.end_time), facility_close)

        cursor = block_start
        while cursor + duration <= block_end:
            slot_start, slot_end = cursor, cursor + duration

            overlaps_lunch = slot_start < lunch_end and slot_end > lunch_start
            overlaps_booking = any(
                slot_start < b_end and slot_end > b_start for b_start, b_end in booked
            )

            if not overlaps_lunch and not overlaps_booking and slot_start > timezone.now():
                slots.append((slot_start, slot_end))

            cursor += duration

    return slots


@transaction.atomic
def book_appointment(*, patient, doctor, appointment_type, start_time, _notify=True):
    """
    The only function that should ever create an Appointment directly.

    select_for_update() locks the doctor's existing active-appointment
    rows for the transaction's duration, so two concurrent requests for
    genuinely different (non-overlapping) times don't block each other,
    but two requests racing for the SAME doctor serialize instead of
    both reading "free" simultaneously. The database's exclusion
    constraint is still the actual safety net - this lock just means the
    loser of a race gets a clean SlotUnavailableError instead of, in rarer
    interleavings, a raw IntegrityError.
    """
    end_time = start_time + datetime.timedelta(minutes=appointment_type.default_duration_minutes)

    if start_time <= timezone.now():
        raise SlotUnavailableError("That time has already passed.")

    date = timezone.localtime(start_time).date()
    if Holiday.objects.filter(date=date).exists():
        raise SlotUnavailableError("The facility is closed on that date.")
    if DoctorLeave.objects.filter(doctor=doctor, start_date__lte=date, end_date__gte=date).exists():
        raise SlotUnavailableError("The doctor is unavailable on that date.")

    facility = FacilitySettings.load()
    local_start, local_end = timezone.localtime(start_time), timezone.localtime(end_time)
    lunch_start = _local_dt(date, facility.lunch_start)
    lunch_end = _local_dt(date, facility.lunch_end)
    if local_start < lunch_end and local_end > lunch_start:
        raise SlotUnavailableError("That time falls within the lunch break.")
    if local_start < _local_dt(date, facility.opening_time) or local_end > _local_dt(
        date, facility.closing_time
    ):
        raise SlotUnavailableError("That time is outside working hours.")

    weekday = date.weekday()
    in_schedule = DoctorSchedule.objects.filter(
        doctor=doctor, weekday=weekday, start_time__lte=local_start.time(), end_time__gte=local_end.time()
    ).exists()
    if not in_schedule:
        raise SlotUnavailableError("The doctor is not scheduled to work at that time.")

    # Lock this doctor's active appointments for the transaction so a
    # concurrent request for the same doctor has to wait its turn rather
    # than racing against this one.
    (
        Appointment.objects.select_for_update()
        .filter(doctor=doctor)
        .exclude(status__in=RELEASING_STATUSES)
    ).exists()  # forces the lock to be taken even though we don't need the rows

    try:
        with transaction.atomic():
            appointment = Appointment.objects.create(
                patient=patient,
                doctor=doctor,
                appointment_type=appointment_type,
                start_time=start_time,
                end_time=end_time,
                status=AppointmentStatus.BOOKED,
            )
    except IntegrityError:
        # The exclusion constraint fired - someone else took this exact
        # slot in the gap between our checks above and this insert.
        raise SlotUnavailableError("That slot was just booked by someone else. Please choose another.")

    from apps.notifications.services import notify_appointment_confirmed
    if _notify:
        notify_appointment_confirmed(appointment)

    return appointment


# Statuses where "still just a plan, nothing has physically started" -
# these are the only ones a cancel/reschedule action can touch. Once a
# patient has checked in, cancelling would corrupt whatever's happening
# at the front desk right now, and it's a receptionist/doctor action from
# that point on, not a self-service one - see queue_management for that.
_MODIFIABLE_STATUSES = {AppointmentStatus.BOOKED, AppointmentStatus.CONFIRMED}

STAFF_ROLES = {"receptionist", "admin"}


def _assert_can_modify(appointment, actor):
    """
    Shared authorization + state check for cancel and reschedule.
    Raises NotAuthorizedError or AppointmentActionError; returns nothing
    on success. actor is the User performing the action.
    """
    is_own_patient = (
        getattr(actor, "role", None) == "patient"
        and getattr(actor, "patient_profile", None) == appointment.patient
    )
    is_staff = getattr(actor, "role", None) in STAFF_ROLES

    if not (is_own_patient or is_staff):
        raise NotAuthorizedError("You are not authorized to modify this appointment.")

    if appointment.status not in _MODIFIABLE_STATUSES:
        raise AppointmentActionError(
            "This appointment can no longer be changed online - it may already be in "
            "progress, completed, or cancelled. Contact the front desk for help."
        )

    if is_own_patient and not is_staff:
        facility = FacilitySettings.load()
        cutoff = appointment.start_time - datetime.timedelta(hours=facility.cancellation_window_hours)
        if timezone.now() > cutoff:
            raise AppointmentActionError(
                f"Online changes require at least {facility.cancellation_window_hours} hours' notice. "
                "Please contact the front desk."
            )


@transaction.atomic
def cancel_appointment(*, appointment, actor, reason=""):
    """
    Cancelling never deletes the row (brief section 10 - "cancelled
    appointments should remain in the audit/history rather than simply
    disappearing"). Setting status to CANCELLED is also what makes the
    exclusion constraint stop counting this row - the slot becomes
    bookable again automatically, with no separate "release the slot"
    step to remember.
    """
    _assert_can_modify(appointment, actor)

    appointment.status = AppointmentStatus.CANCELLED
    appointment.cancelled_at = timezone.now()
    appointment.cancelled_by = actor
    appointment.cancellation_reason = reason
    appointment.save(update_fields=["status", "cancelled_at", "cancelled_by", "cancellation_reason", "updated_at"])

    from apps.audit.services import log_action
    log_action(
        actor=actor, action="appointment_cancelled", resource_type="appointment",
        resource_id=appointment.pk, metadata={"reason": reason},
    )

    from apps.notifications.services import notify_appointment_cancelled
    notify_appointment_cancelled(appointment)

    return appointment


@transaction.atomic
def reschedule_appointment(*, appointment, new_start_time, actor):
    """
    Brief section 11 is explicit about ordering: "release the old slot
    only after the new booking is successfully created." That's exactly
    what happens here - book_appointment() runs first and can raise
    SlotUnavailableError, which aborts this whole transaction before the
    original appointment's status is ever touched. The two rows are
    linked via rescheduled_from/rescheduled_to so the change is traceable,
    not a silent overwrite.
    """
    _assert_can_modify(appointment, actor)

    new_appointment = book_appointment(
        patient=appointment.patient,
        doctor=appointment.doctor,
        appointment_type=appointment.appointment_type,
        start_time=new_start_time,
        _notify=False,  # the reschedule notification below covers this - avoid double-notifying
    )
    new_appointment.rescheduled_from = appointment
    new_appointment.save(update_fields=["rescheduled_from"])

    appointment.status = AppointmentStatus.RESCHEDULED
    appointment.save(update_fields=["status", "updated_at"])

    from apps.audit.services import log_action
    log_action(
        actor=actor, action="appointment_rescheduled", resource_type="appointment",
        resource_id=appointment.pk, metadata={"new_appointment_id": str(new_appointment.pk)},
    )

    from apps.notifications.services import notify_appointment_rescheduled
    notify_appointment_rescheduled(appointment, new_appointment)

    return new_appointment
