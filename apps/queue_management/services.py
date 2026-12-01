"""
Queue actions: check-in, call-next, start/end session, no-show. Each
function is a validated state transition on an existing Appointment
(queue state IS appointment state in this design - see models.py comment
on why there's no separate QueueEntry table) plus a broadcast to anyone
watching that doctor's queue in real time.

Every function here also enforces WHO can perform the transition -
that's not incidental, it's the actual authorization boundary for
actions that change a clinical session's state.
"""
from django.db import transaction
from django.utils import timezone

from apps.appointments.models import Appointment, AppointmentStatus

from .broadcast import broadcast_queue_update

STAFF_ROLES = {"receptionist", "admin"}


class QueueActionError(Exception):
    """Invalid state transition (e.g. calling a patient who isn't waiting).
    Message is safe to show directly to staff."""


class NotAuthorizedError(Exception):
    """Wrong role/relationship for this action (e.g. a doctor trying to
    start another doctor's session)."""


def _assert_role(actor, *allowed_roles):
    if getattr(actor, "role", None) not in allowed_roles:
        raise NotAuthorizedError("You are not authorized to perform this action.")


@transaction.atomic
def check_in(*, appointment, actor):
    """
    Patient arrives. Self-service (the patient checking themselves in) or
    receptionist-assisted - both land here. Moves BOOKED/CONFIRMED straight
    to WAITING (brief's ARRIVED state is folded into the same moment as
    WAITING for MVP simplicity: there's no meaningful gap between "arrived"
    and "waiting" from the queue's perspective until called).
    """
    is_own_patient = (
        getattr(actor, "role", None) == "patient"
        and getattr(actor, "patient_profile", None) == appointment.patient
    )
    if not (is_own_patient or getattr(actor, "role", None) in STAFF_ROLES):
        raise NotAuthorizedError("You are not authorized to check in this appointment.")

    if appointment.status not in (AppointmentStatus.BOOKED, AppointmentStatus.CONFIRMED):
        raise QueueActionError("This appointment can't be checked in from its current status.")

    if timezone.localtime(appointment.start_time).date() != timezone.localdate():
        raise QueueActionError("Check-in is only available on the day of the appointment.")

    appointment.status = AppointmentStatus.WAITING
    appointment.checked_in_at = timezone.now()
    appointment.save(update_fields=["status", "checked_in_at", "updated_at"])

    broadcast_queue_update(appointment.doctor_id)
    return appointment


@transaction.atomic
def call_next(*, doctor, actor):
    """
    Front-desk/doctor action: calls the longest-waiting patient for this
    doctor. Receptionists call on the doctor's behalf (front desk manages
    the physical waiting room); doctors can also call their own next
    patient directly.
    """
    _assert_role(actor, "receptionist", "admin", "doctor")
    if getattr(actor, "role", None) == "doctor":
        from apps.doctors.permissions import is_approved_doctor
        if not is_approved_doctor(actor):
            raise NotAuthorizedError("Your doctor account is pending approval.")
        if getattr(actor, "doctor_profile", None) != doctor:
            raise NotAuthorizedError("You can only manage your own queue.")

    next_appointment = (
        Appointment.objects.select_for_update()
        .filter(doctor=doctor, status=AppointmentStatus.WAITING)
        .order_by("checked_in_at")
        .first()
    )
    if next_appointment is None:
        raise QueueActionError("No patients are currently waiting.")

    next_appointment.status = AppointmentStatus.CALLED
    next_appointment.save(update_fields=["status", "updated_at"])

    broadcast_queue_update(doctor.pk)
    return next_appointment


@transaction.atomic
def start_session(*, appointment, actor):
    """Doctor-only - beginning a consultation is a clinical act, not a
    front-desk one, even though a receptionist can call the patient in."""
    _assert_role(actor, "doctor")
    from apps.doctors.permissions import is_approved_doctor
    if not is_approved_doctor(actor):
        raise NotAuthorizedError("Your doctor account is pending approval.")
    if getattr(actor, "doctor_profile", None) != appointment.doctor:
        raise NotAuthorizedError("You can only start your own appointments.")
    if appointment.status != AppointmentStatus.CALLED:
        raise QueueActionError("This patient hasn't been called yet.")

    appointment.status = AppointmentStatus.IN_SESSION
    appointment.save(update_fields=["status", "updated_at"])

    broadcast_queue_update(appointment.doctor_id)
    return appointment


@transaction.atomic
def end_session(*, appointment, actor):
    _assert_role(actor, "doctor")
    from apps.doctors.permissions import is_approved_doctor
    if not is_approved_doctor(actor):
        raise NotAuthorizedError("Your doctor account is pending approval.")
    if getattr(actor, "doctor_profile", None) != appointment.doctor:
        raise NotAuthorizedError("You can only end your own appointments.")
    if appointment.status != AppointmentStatus.IN_SESSION:
        raise QueueActionError("This appointment isn't currently in session.")

    appointment.status = AppointmentStatus.COMPLETED
    appointment.save(update_fields=["status", "updated_at"])

    broadcast_queue_update(appointment.doctor_id)
    return appointment


@transaction.atomic
def mark_no_show(*, appointment, actor):
    """Staff-only - a patient never marks themselves a no-show."""
    _assert_role(actor, "receptionist", "admin", "doctor")
    if getattr(actor, "role", None) == "doctor":
        from apps.doctors.permissions import is_approved_doctor
        if not is_approved_doctor(actor):
            raise NotAuthorizedError("Your doctor account is pending approval.")
    if appointment.status not in (AppointmentStatus.BOOKED, AppointmentStatus.CONFIRMED, AppointmentStatus.WAITING, AppointmentStatus.CALLED):
        raise QueueActionError("This appointment can't be marked as a no-show from its current status.")

    appointment.status = AppointmentStatus.NO_SHOW
    appointment.save(update_fields=["status", "updated_at"])

    broadcast_queue_update(appointment.doctor_id)
    return appointment
