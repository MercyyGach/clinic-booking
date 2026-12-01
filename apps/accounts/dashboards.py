"""
Dashboard context builders, one per role (brief section 22). Kept out of
views.py to keep that file focused on auth flow - this module's only job
is "gather what this role needs to see."

Every function here queries directly rather than trusting client-supplied
filters (doctor_id, patient_id, etc.) - a doctor's dashboard is always
scoped to request.user.doctor_profile, never to an ID the template or a
query string could hand it.
"""
from django.utils import timezone


def patient_dashboard_context(user):
    from apps.appointments.models import Appointment, AppointmentStatus

    patient = getattr(user, "patient_profile", None)
    if patient is None:
        return {"patient": None}

    now = timezone.now()
    upcoming = (
        Appointment.objects.filter(patient=patient, start_time__gte=now)
        .exclude(status__in=[AppointmentStatus.CANCELLED, AppointmentStatus.RESCHEDULED])
        .select_related("doctor__user", "appointment_type")
        .order_by("start_time")[:5]
    )
    history = (
        Appointment.objects.filter(patient=patient, start_time__lt=now)
        .select_related("doctor__user", "appointment_type")
        .order_by("-start_time")[:5]
    )
    return {"patient": patient, "upcoming_appointments": upcoming, "appointment_history": history}


def doctor_dashboard_context(user):
    from apps.appointments.models import Appointment, AppointmentStatus

    doctor = getattr(user, "doctor_profile", None)
    if doctor is None:
        return {"doctor": None}

    today = timezone.localdate()
    todays_appointments = (
        Appointment.objects.filter(doctor=doctor, start_time__date=today)
        .select_related("patient__user", "appointment_type", "consultation")
        .order_by("start_time")
    )
    counts = {
        "waiting": todays_appointments.filter(status=AppointmentStatus.WAITING).count(),
        "completed": todays_appointments.filter(status=AppointmentStatus.COMPLETED).count(),
        "cancelled": todays_appointments.filter(status=AppointmentStatus.CANCELLED).count(),
        "no_show": todays_appointments.filter(status=AppointmentStatus.NO_SHOW).count(),
    }
    return {"doctor": doctor, "todays_appointments": todays_appointments, "counts": counts}


def staff_dashboard_context(user):
    """Shared by receptionist and admin - admin gets a couple of extra
    numbers (active doctor count, link to reports), receptionist gets the
    front-desk-relevant list. Neither role sees clinical note content
    here - that's the whole point of consultations.permissions."""
    from apps.appointments.models import Appointment, AppointmentStatus
    from apps.doctors.models import Doctor

    today = timezone.localdate()
    todays_appointments = (
        Appointment.objects.filter(start_time__date=today)
        .select_related("patient__user", "doctor__user")
        .order_by("start_time")
    )
    counts = {
        "total": todays_appointments.count(),
        "waiting": todays_appointments.filter(status=AppointmentStatus.WAITING).count(),
        "in_session": todays_appointments.filter(status=AppointmentStatus.IN_SESSION).count(),
        "completed": todays_appointments.filter(status=AppointmentStatus.COMPLETED).count(),
        "cancelled": todays_appointments.filter(status=AppointmentStatus.CANCELLED).count(),
        "no_show": todays_appointments.filter(status=AppointmentStatus.NO_SHOW).count(),
    }
    context = {
        "todays_appointments": todays_appointments[:20],
        "counts": counts,
        "is_admin": user.role == "admin",
    }
    if user.role == "admin":
        context["active_doctor_count"] = Doctor.objects.filter(is_accepting_patients=True).count()
    return context
