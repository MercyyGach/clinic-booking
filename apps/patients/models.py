"""
Models for the patients app.

Patient is kept separate from User (linked one-to-one) rather than adding
these fields directly to User, because User is shared by every role -
mixing patient-only fields into it would mean doctors and admins carry
around empty patient columns forever. This is the "don't dump everything
into one huge table" rule from the brief (section 14), applied at the
profile level too.
"""
import uuid

from django.conf import settings
from django.db import models


class PatientStatus(models.TextChoices):
    """
    Lifecycle states for a patient (brief section 7). Terminology chosen
    to avoid ambiguity: DECEASED and LEFT_FACILITY are distinct from
    INACTIVE because they carry different retention/handling implications,
    and neither one ever triggers a delete - only a status change.
    """
    ACTIVE = "active", "Active"
    FOLLOW_UP_REQUIRED = "follow_up_required", "Follow-up required"
    DISCHARGED = "discharged", "Discharged"
    LEFT_FACILITY = "left_facility", "Left facility / no longer a patient"
    DECEASED = "deceased", "Deceased"
    INACTIVE = "inactive", "Inactive"


class Patient(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,  # never cascade-delete a patient's account/records
        related_name="patient_profile",
    )

    date_of_birth = models.DateField(null=True, blank=True)
    phone_number = models.CharField(max_length=20, blank=True)

    status = models.CharField(
        max_length=30, choices=PatientStatus.choices, default=PatientStatus.ACTIVE
    )

    # Kenya Data Protection Act: consent must be captured, not assumed.
    # Null means "not yet given" - distinct from a boolean default of False,
    # which would look identical to "explicitly declined".
    consent_given_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Patient: {self.user.get_full_name() or self.user.username}"
