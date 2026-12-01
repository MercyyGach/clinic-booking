"""
Patient lifecycle management (brief section 7) and staff-initiated
patient registration.
"""
from django.db import transaction

from .models import Patient, PatientStatus


class NotAuthorizedError(Exception):
    pass


# Receptionist and admin always qualify; a doctor qualifies only if
# approved - a pending self-registered doctor gets none of this.
STAFF_ROLES = {"receptionist", "admin", "doctor"}


def _actor_is_authorized_staff(actor):
    role = getattr(actor, "role", None)
    if role not in STAFF_ROLES:
        return False
    if role == "doctor":
        from apps.doctors.permissions import is_approved_doctor
        return is_approved_doctor(actor)
    return True


@transaction.atomic
def change_patient_status(*, patient, new_status, actor, reason=""):
    """
    Status change only - never a delete. "Removing" a patient from active
    use means setting them to 'inactive' (or left_facility etc.); every
    appointment, consultation and audit entry stays intact underneath,
    per the retention requirements in DEPLOYMENT.md.
    """
    if not _actor_is_authorized_staff(actor):
        raise NotAuthorizedError("Only staff may change a patient's status.")

    old_status = patient.status
    patient.status = new_status
    patient.save(update_fields=["status", "updated_at"])

    from apps.audit.services import log_action
    log_action(
        actor=actor, action="patient_status_changed", resource_type="patient",
        resource_id=patient.pk, metadata={"old_status": old_status, "new_status": new_status, "reason": reason},
    )
    return patient


@transaction.atomic
def create_patient_by_staff(*, form_data, actor, request):
    """
    A doctor/receptionist/admin registering a walk-in patient. Account is
    created with an UNUSABLE password; the patient sets their own through
    the same reset-confirm link used for staff invitations.
    """
    from django.contrib.auth.tokens import default_token_generator
    from django.core.mail import send_mail
    from django.template.loader import render_to_string
    from django.urls import reverse
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    from apps.accounts.models import User

    if not _actor_is_authorized_staff(actor):
        raise NotAuthorizedError("You are not authorized to register a new patient.")

    user = User.objects.create(
        username=form_data["username"],
        email=form_data["email"],
        first_name=form_data.get("first_name", ""),
        last_name=form_data.get("last_name", ""),
        role=User.Role.PATIENT,
        is_active=True,  # staff has a real person in front of them
    )
    user.set_unusable_password()
    user.save()

    patient = Patient.objects.create(
        user=user,
        phone_number=form_data.get("phone_number", ""),
        date_of_birth=form_data.get("date_of_birth"),
        # Consent is the patient's own decision - staff registering them
        # hasn't obtained it, so it's left unset rather than assumed.
        consent_given_at=None,
    )

    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    set_password_url = request.build_absolute_uri(
        reverse("accounts:password_reset_confirm", kwargs={"uidb64": uid, "token": token})
    )
    body = render_to_string(
        "patients/emails/patient_registered_by_staff.txt",
        {"user": user, "set_password_url": set_password_url},
    )
    send_mail("An account has been created for you at Clinique", body, None, [user.email])

    from apps.audit.services import log_action
    log_action(
        actor=actor, action="patient_registered_by_staff", resource_type="patient",
        resource_id=patient.pk, metadata={"registered_username": user.username}, request=request,
    )
    return patient
