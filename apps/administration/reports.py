"""
Operational reports (brief section 23). Pure query/aggregation functions,
deliberately separate from views.py so they're independently testable
and reusable (e.g. from a future scheduled "email me the weekly report"
task) without going through an HTTP request at all.

Every number here is computed from Appointment/Consultation directly -
nothing is a separately-maintained counter that could drift from the
source data.
"""
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F

from apps.appointments.models import Appointment, AppointmentStatus
from apps.consultations.models import Consultation
from apps.doctors.models import Doctor


def get_report_summary(start_date, end_date):
    appointments = Appointment.objects.filter(
        start_time__date__gte=start_date, start_time__date__lte=end_date
    )
    total = appointments.count()
    completed = appointments.filter(status=AppointmentStatus.COMPLETED).count()
    cancelled = appointments.filter(status=AppointmentStatus.CANCELLED).count()
    no_show = appointments.filter(status=AppointmentStatus.NO_SHOW).count()

    consultations = Consultation.objects.filter(
        appointment__in=appointments, ended_at__isnull=False
    ).annotate(
        duration=ExpressionWrapper(F("ended_at") - F("started_at"), output_field=DurationField())
    )
    avg_consultation_duration = consultations.aggregate(avg=Avg("duration"))["avg"]

    waits = appointments.filter(
        checked_in_at__isnull=False, consultation__started_at__isnull=False
    ).annotate(
        wait=ExpressionWrapper(F("consultation__started_at") - F("checked_in_at"), output_field=DurationField())
    )
    avg_wait_duration = waits.aggregate(avg=Avg("wait"))["avg"]

    new_patients = appointments.filter(appointment_type__category="first_visit").count()
    returning_patients = appointments.filter(appointment_type__category="follow_up").count()

    doctor_utilization = list(
        appointments.filter(status=AppointmentStatus.COMPLETED)
        .values("doctor__user__username")
        .annotate(completed_count=Count("id"))
        .order_by("-completed_count")
    )

    return {
        "start_date": str(start_date),
        "end_date": str(end_date),
        "total_appointments": total,
        "completed": completed,
        "cancelled": cancelled,
        "no_show": no_show,
        "cancellation_rate": round(cancelled / total, 4) if total else 0,
        "no_show_rate": round(no_show / total, 4) if total else 0,
        "avg_consultation_minutes": round(avg_consultation_duration.total_seconds() / 60, 1) if avg_consultation_duration else None,
        "avg_wait_minutes": round(avg_wait_duration.total_seconds() / 60, 1) if avg_wait_duration else None,
        "new_patient_visits": new_patients,
        "returning_patient_visits": returning_patients,
        "doctor_utilization": doctor_utilization,
    }
