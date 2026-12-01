"""
Doctor-listing endpoint for the patient booking flow (added when
"why can't a patient book an appointment" turned out to be caused by
there being no way to discover which doctors exist), plus the
superadmin doctor-application review workflow (self-registered doctors
start PENDING and are invisible/inert everywhere until approved here -
see apps.doctors.permissions.is_approved_doctor for where that's
actually enforced).
"""
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasRole

from .models import Doctor
from .serializers import DoctorApplicationSerializer, DoctorListSerializer


class DoctorListView(APIView):
    """
    GET /api/doctors/  - optionally ?department_id=...

    is_accepting_patients=True AND application_status=APPROVED only - a
    doctor an admin has temporarily hidden from booking (long leave, etc.,
    see Doctor.is_accepting_patients) never appears here, and neither
    does a self-registered doctor still awaiting superadmin approval -
    even though both still have real accounts and history underneath.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        doctors = Doctor.objects.filter(
            is_accepting_patients=True,
            application_status=Doctor.ApplicationStatus.APPROVED,
        ).select_related("user", "department").prefetch_related("specialties")

        department_id = request.query_params.get("department_id")
        if department_id:
            doctors = doctors.filter(department_id=department_id)

        return Response(DoctorListSerializer(doctors, many=True).data)


class DoctorTodayAvailabilityView(APIView):
    """
    GET /api/doctors/<id>/today-availability/ - does the doctor have an
    open slot today. Uses a generic 30-minute stand-in duration
    (get_available_slots only reads .default_duration_minutes), since
    this is a status indicator, not a real booking flow.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, doctor_id):
        from types import SimpleNamespace

        doctor = Doctor.objects.filter(pk=doctor_id).first()
        if doctor is None:
            return Response({"detail": "Not found."}, status=404)
        if request.user.role == "doctor":
            if getattr(request.user, "doctor_profile", None) != doctor:
                return Response({"detail": "Not found."}, status=404)
        elif request.user.role not in ("receptionist", "admin"):
            return Response({"detail": "Not found."}, status=404)

        from apps.appointments.services import get_available_slots

        slots = get_available_slots(doctor, timezone.localdate(), SimpleNamespace(default_duration_minutes=30))
        return Response({
            "has_open_slot_today": len(slots) > 0,
            "next_slot": slots[0][0].isoformat() if slots else None,
            "open_slot_count_today": len(slots),
        })


class DoctorSessionStatsView(APIView):
    """
    GET /api/doctors/<id>/session-stats/ - own doctor (or receptionist/
    admin). today_vs_yesterday + a 14-day daily trend. A "session" is an
    appointment that reached in_session or completed; merely booked
    appointments don't count, since they may still be cancelled.
    """
    permission_classes = [IsAuthenticated]
    SESSION_STATUSES = ["in_session", "completed"]

    def get(self, request, doctor_id):
        import datetime

        from apps.appointments.models import Appointment

        doctor = Doctor.objects.filter(pk=doctor_id).first()
        if doctor is None:
            return Response({"detail": "Not found."}, status=404)
        if request.user.role == "doctor":
            if getattr(request.user, "doctor_profile", None) != doctor:
                return Response({"detail": "Not found."}, status=404)
        elif request.user.role not in ("receptionist", "admin"):
            return Response({"detail": "Not found."}, status=404)

        today = timezone.localdate()
        yesterday = today - datetime.timedelta(days=1)

        def count_on(day):
            return Appointment.objects.filter(
                doctor=doctor, start_time__date=day, status__in=self.SESSION_STATUSES
            ).count()

        labels, counts = [], []
        for i in range(13, -1, -1):
            day = today - datetime.timedelta(days=i)
            labels.append(day.strftime("%d %b"))
            counts.append(count_on(day))

        return Response({
            "today_vs_yesterday": {"today": count_on(today), "yesterday": count_on(yesterday)},
            "daily_trend": {"labels": labels, "counts": counts},
        })


class DoctorApplicationListView(APIView):
    """
    GET /api/doctors/applications/ - superadmin-only. Lists PENDING
    applications with the professional details a superadmin actually
    needs to verify (registration number, qualifications) before
    approving - deliberately more detail than DoctorListSerializer
    exposes to patients, because this is an internal vetting screen, not
    a public listing.
    """
    permission_classes = [HasRole.for_roles("admin")]

    def get(self, request):
        applications = Doctor.objects.filter(
            application_status=Doctor.ApplicationStatus.PENDING
        ).select_related("user", "department").order_by("created_at")
        return Response(DoctorApplicationSerializer(applications, many=True).data)


class ApproveDoctorApplicationView(APIView):
    """POST /api/doctors/applications/<id>/approve/ - superadmin-only."""
    permission_classes = [HasRole.for_roles("admin")]

    def post(self, request, doctor_id):
        doctor = Doctor.objects.filter(
            pk=doctor_id, application_status=Doctor.ApplicationStatus.PENDING
        ).first()
        if doctor is None:
            return Response({"detail": "No pending application with that ID."}, status=404)

        doctor.application_status = Doctor.ApplicationStatus.APPROVED
        doctor.reviewed_by = request.user
        doctor.reviewed_at = timezone.now()
        doctor.save(update_fields=["application_status", "reviewed_by", "reviewed_at", "updated_at"])

        from apps.audit.services import log_action
        log_action(
            actor=request.user, action="doctor_application_approved", resource_type="doctor",
            resource_id=doctor.pk,
            metadata={"medical_registration_number": doctor.medical_registration_number},
            request=request,
        )

        from apps.notifications.services import notify_doctor_application_approved
        notify_doctor_application_approved(doctor)

        return Response({"application_status": doctor.application_status})


class RejectDoctorApplicationView(APIView):
    """POST /api/doctors/applications/<id>/reject/ - superadmin-only."""
    permission_classes = [HasRole.for_roles("admin")]

    def post(self, request, doctor_id):
        doctor = Doctor.objects.filter(
            pk=doctor_id, application_status=Doctor.ApplicationStatus.PENDING
        ).first()
        if doctor is None:
            return Response({"detail": "No pending application with that ID."}, status=404)

        reason = request.data.get("reason", "")
        doctor.application_status = Doctor.ApplicationStatus.REJECTED
        doctor.reviewed_by = request.user
        doctor.reviewed_at = timezone.now()
        doctor.rejection_reason = reason
        doctor.save(update_fields=["application_status", "reviewed_by", "reviewed_at", "rejection_reason", "updated_at"])

        from apps.audit.services import log_action
        log_action(
            actor=request.user, action="doctor_application_rejected", resource_type="doctor",
            resource_id=doctor.pk,
            metadata={"medical_registration_number": doctor.medical_registration_number, "reason": reason},
            request=request,
        )

        from apps.notifications.services import notify_doctor_application_rejected
        notify_doctor_application_rejected(doctor, reason=reason)

        return Response({"application_status": doctor.application_status})
