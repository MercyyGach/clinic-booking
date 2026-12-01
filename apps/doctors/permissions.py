"""
The single gate every clinical/queue/booking action checks before
trusting a "doctor" role claim. Centralized here so approval logic is
never re-implemented (and potentially gotten wrong) in five different
apps - consultations, queue_management, and appointments all import this
rather than checking application_status themselves.
"""


def doctor_profile_is_approved(doctor):
    """Same check as is_approved_doctor, but for callers that already
    have the Doctor instance in hand rather than the User - most of the
    object-level authorization functions in consultations/queue_management
    are in exactly that position."""
    return doctor is not None and doctor.application_status == doctor.ApplicationStatus.APPROVED


def is_approved_doctor(user):
    """
    True only if the user has a doctor profile AND that profile has been
    explicitly approved. A doctor created via the existing admin
    "add staff account" flow (Milestone 3) is approved immediately at
    creation time - an admin creating the account IS the vetting step,
    there's no second self-approval needed. A self-registered doctor
    (this milestone) starts PENDING and stays that way, with zero
    clinical/queue/booking access, until a superadmin explicitly
    approves them.
    """
    return doctor_profile_is_approved(getattr(user, "doctor_profile", None))
