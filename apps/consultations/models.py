"""
Models for the consultations app: Consultation, and the first-visit vs
follow-up intake data as SEPARATE linked tables rather than one wide
table (brief section 14 - "avoid storing everything in one huge patient
table... use appropriate normalized relational tables").

Consultation itself stays thin - session timing and which "shape" of
intake applies. The actual clinical content lives in FirstVisitIntake or
FollowUpNote (never both - a consultation is one or the other, matching
brief section 5's "the system should not duplicate unnecessary
information").

Nothing here is deleted or silently overwritten in place by this
milestone's design - updated_at tracks the last edit, and full
version history / append-only enforcement is the audit-logging
milestone's job, not duplicated here.
"""
import uuid

from django.conf import settings
from django.db import models


class Consultation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # One consultation per appointment - the clinical record of what
    # actually happened during that scheduled/attended slot.
    appointment = models.OneToOneField(
        "appointments.Appointment", on_delete=models.PROTECT, related_name="consultation"
    )

    # Frozen at creation time from the appointment's type category - a
    # consultation's own identity as "first visit" or "follow-up" should
    # never silently change even if an admin later edits the
    # AppointmentType it was booked under.
    is_follow_up = models.BooleanField()

    # For a follow-up, the specific prior consultation this one relates
    # to - this is also the basis for the one authorization exception in
    # permissions.py: a doctor conducting THIS follow-up may view THIS
    # linked prior consultation even if a different doctor wrote it.
    previous_consultation = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="follow_ups"
    )

    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    # Free-text fields common to every consultation regardless of type -
    # recommendations and whether another visit is needed. Type-specific
    # detail (presenting complaint, progress since last visit, etc.)
    # lives in the linked FirstVisitIntake/FollowUpNote below.
    recommendations = models.TextField(blank=True)
    follow_up_required = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        kind = "Follow-up" if self.is_follow_up else "First visit"
        return f"{kind} consultation - {self.appointment}"


class FirstVisitIntake(models.Model):
    """One-to-one with a first-visit Consultation. Brief section 5's list
    of what a first visit needs to collect."""
    consultation = models.OneToOneField(
        Consultation, on_delete=models.CASCADE, related_name="first_visit_intake"
    )
    presenting_complaint = models.TextField()
    medical_history = models.TextField(blank=True)
    current_medications = models.TextField(blank=True)
    allergies = models.TextField(blank=True)
    assessment = models.TextField(blank=True)
    treatment_plan = models.TextField(blank=True)


class FollowUpNote(models.Model):
    """One-to-one with a follow-up Consultation. Brief section 5's list of
    what a follow-up needs to document."""
    consultation = models.OneToOneField(
        Consultation, on_delete=models.CASCADE, related_name="follow_up_note"
    )
    reason_for_follow_up = models.TextField()
    progress_since_previous = models.TextField(blank=True)
    current_symptoms = models.TextField(blank=True)
    updated_observations = models.TextField(blank=True)
    medication_changes = models.TextField(blank=True)


class MedicationRecord(models.Model):
    """
    Brief section 15 - explicitly NOT a full e-prescribing system (that
    has its own regulatory requirements, flagged separately). This is a
    clinical record of what was prescribed/recorded during a
    consultation, for continuity of care and the patient's history.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    consultation = models.ForeignKey(
        Consultation, on_delete=models.CASCADE, related_name="medications"
    )
    prescribing_doctor = models.ForeignKey(
        "doctors.Doctor", on_delete=models.PROTECT, related_name="prescribed_medications"
    )

    name = models.CharField(max_length=200)
    dosage = models.CharField(max_length=100)
    frequency = models.CharField(max_length=100)
    route = models.CharField(max_length=50, blank=True)
    instructions = models.TextField(blank=True)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} {self.dosage} - {self.consultation}"
