"""
Object-level authorization for clinical records - the part role-level
checks (accounts.permissions.HasRole) can't express on their own. Being
"a doctor" gets you nowhere near a consultation by itself; these
functions decide whether THIS doctor may see or write THIS specific
record.

The rule, stated plainly:
  - A doctor may always read/write a consultation for an appointment
    they themselves are the assigned doctor on.
  - A doctor may ALSO read (never write) a consultation that is linked
    as the previous_consultation of one of their own follow-up
    consultations - the specific prior visit that's clinically relevant
    to what they're doing right now, not the patient's entire history
    with every other doctor.
  - Nobody else (a different, unrelated doctor; a receptionist; an
    admin) gets any access through this module at all. Admin does NOT
    get a bypass here - see the brief's own "administrators should not
    automatically have unrestricted access to clinical information"
    requirement. A future "break-glass" elevation with its own audit
    trail is a deliberate v2 addition, not something quietly available
    now.
  - A doctor whose application is not yet APPROVED (self-registered,
    pending superadmin review) gets none of the above, full stop -
    every function here checks doctor_profile_is_approved() first.
"""


def doctor_can_view_consultation(doctor, consultation):
    from apps.doctors.permissions import doctor_profile_is_approved
    if not doctor_profile_is_approved(doctor):
        return False

    if consultation.appointment.doctor_id == doctor.pk:
        return True

    # The one continuity-of-care exception: this doctor is running a
    # follow-up that explicitly points back at this exact prior
    # consultation, regardless of who originally wrote it.
    return consultation.follow_ups.filter(appointment__doctor_id=doctor.pk).exists()


def doctor_can_write_consultation(doctor, consultation):
    from apps.doctors.permissions import doctor_profile_is_approved
    if not doctor_profile_is_approved(doctor):
        return False
    # Writing is never extended by the continuity exception - only the
    # doctor who actually ran this consultation may edit its notes.
    return consultation.appointment.doctor_id == doctor.pk


def doctor_can_create_consultation(doctor, appointment):
    from apps.appointments.models import AppointmentStatus
    from apps.doctors.permissions import doctor_profile_is_approved

    return (
        doctor_profile_is_approved(doctor)
        and appointment.doctor_id == doctor.pk
        and appointment.status == AppointmentStatus.IN_SESSION
    )
