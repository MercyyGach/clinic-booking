"""
Consultation creation and note-taking. Every function here re-checks
authorization itself rather than trusting the caller already did -
services.py is the actual enforcement boundary, views.py is just a
transport layer on top of it.
"""
from django.db import transaction
from django.utils import timezone

from apps.appointments.models import AppointmentType

from .models import Consultation, FirstVisitIntake, FollowUpNote, MedicationRecord
from .permissions import doctor_can_create_consultation, doctor_can_write_consultation


class ConsultationActionError(Exception):
    """Invalid state (e.g. appointment not in session, consultation
    already exists for this appointment). Safe to show to the doctor."""


class NotAuthorizedError(Exception):
    """Wrong doctor for this appointment/consultation."""


@transaction.atomic
def start_consultation(*, appointment, actor):
    """
    Called once, right when a doctor begins seeing a patient (brief
    section 6 - "IN SESSION"). Freezes is_follow_up from the appointment
    type's category at this moment, and auto-links the most recent prior
    consultation for this patient (any doctor) as previous_consultation
    when this is a follow-up - that's what makes the continuity-of-care
    read exception in permissions.py meaningful without the doctor having
    to go hunting for the right record themselves.
    """
    doctor = getattr(actor, "doctor_profile", None)
    if doctor is None or not doctor_can_create_consultation(doctor, appointment):
        raise NotAuthorizedError("You can only start a consultation for your own in-session appointment.")

    if hasattr(appointment, "consultation"):
        raise ConsultationActionError("A consultation already exists for this appointment.")

    is_follow_up = appointment.appointment_type.category == AppointmentType.Category.FOLLOW_UP

    previous = None
    if is_follow_up:
        previous = (
            Consultation.objects.filter(appointment__patient=appointment.patient)
            .exclude(appointment=appointment)
            .order_by("-started_at")
            .first()
        )

    consultation = Consultation.objects.create(
        appointment=appointment,
        is_follow_up=is_follow_up,
        previous_consultation=previous,
        started_at=timezone.now(),
    )

    from apps.audit.services import log_action
    log_action(
        actor=actor, action="consultation_created", resource_type="consultation",
        resource_id=consultation.pk, metadata={"patient_id": str(appointment.patient_id), "is_follow_up": is_follow_up},
    )
    return consultation


@transaction.atomic
def save_first_visit_intake(*, consultation, actor, **fields):
    doctor = getattr(actor, "doctor_profile", None)
    if doctor is None or not doctor_can_write_consultation(doctor, consultation):
        raise NotAuthorizedError("You are not authorized to edit this consultation.")
    if consultation.is_follow_up:
        raise ConsultationActionError("This is a follow-up consultation, not a first visit.")

    intake, created = FirstVisitIntake.objects.update_or_create(consultation=consultation, defaults=fields)

    from apps.audit.services import log_action
    log_action(
        actor=actor, action="medical_note_created" if created else "medical_note_modified",
        resource_type="first_visit_intake", resource_id=consultation.pk,
        metadata={"patient_id": str(consultation.appointment.patient_id)},
    )
    return intake


@transaction.atomic
def save_follow_up_note(*, consultation, actor, **fields):
    doctor = getattr(actor, "doctor_profile", None)
    if doctor is None or not doctor_can_write_consultation(doctor, consultation):
        raise NotAuthorizedError("You are not authorized to edit this consultation.")
    if not consultation.is_follow_up:
        raise ConsultationActionError("This is a first-visit consultation, not a follow-up.")

    note, created = FollowUpNote.objects.update_or_create(consultation=consultation, defaults=fields)

    from apps.audit.services import log_action
    log_action(
        actor=actor, action="medical_note_created" if created else "medical_note_modified",
        resource_type="follow_up_note", resource_id=consultation.pk,
        metadata={"patient_id": str(consultation.appointment.patient_id)},
    )
    return note


@transaction.atomic
def add_medication(*, consultation, actor, **fields):
    doctor = getattr(actor, "doctor_profile", None)
    if doctor is None or not doctor_can_write_consultation(doctor, consultation):
        raise NotAuthorizedError("You are not authorized to edit this consultation.")

    medication = MedicationRecord.objects.create(consultation=consultation, prescribing_doctor=doctor, **fields)

    from apps.audit.services import log_action
    log_action(
        actor=actor, action="medication_recorded", resource_type="medication",
        resource_id=medication.pk, metadata={"consultation_id": str(consultation.pk), "medication_name": fields.get("name", "")},
    )
    return medication


@transaction.atomic
def end_consultation(*, consultation, actor, recommendations="", follow_up_required=False):
    doctor = getattr(actor, "doctor_profile", None)
    if doctor is None or not doctor_can_write_consultation(doctor, consultation):
        raise NotAuthorizedError("You are not authorized to edit this consultation.")

    consultation.ended_at = timezone.now()
    consultation.recommendations = recommendations
    consultation.follow_up_required = follow_up_required
    consultation.save(update_fields=["ended_at", "recommendations", "follow_up_required", "updated_at"])
    return consultation
