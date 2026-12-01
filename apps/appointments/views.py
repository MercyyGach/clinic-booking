"""
API views for slot discovery and booking. Patient-facing only in this
milestone - receptionist-assisted booking and the doctor/admin-facing
schedule views come with their respective dashboards later.
"""
import datetime

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasRole
from apps.doctors.models import Doctor

from .models import Appointment, AppointmentType
from .serializers import (
    AppointmentSerializer,
    AppointmentTypeSerializer,
    BookAppointmentSerializer,
    RescheduleAppointmentSerializer,
    SlotSerializer,
)
from .services import (
    AppointmentActionError,
    NotAuthorizedError,
    SlotUnavailableError,
    book_appointment,
    cancel_appointment,
    get_available_slots,
    reschedule_appointment,
)


class AppointmentTypeListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        types = AppointmentType.objects.filter(is_active=True)
        return Response(AppointmentTypeSerializer(types, many=True).data)


class AvailableSlotsView(APIView):
    """
    GET /api/appointments/slots/?doctor_id=...&appointment_type_id=...&date=YYYY-MM-DD

    Read-only. Deliberately does not reserve anything - a patient browsing
    slots creates no side effects, so refreshing this endpoint repeatedly
    while deciding is always safe.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        doctor_id = request.query_params.get("doctor_id")
        appointment_type_id = request.query_params.get("appointment_type_id")
        date_str = request.query_params.get("date")

        if not (doctor_id and appointment_type_id and date_str):
            return Response(
                {"detail": "doctor_id, appointment_type_id, and date are all required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            date = datetime.date.fromisoformat(date_str)
        except ValueError:
            return Response({"detail": "date must be YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)

        doctor = Doctor.objects.filter(pk=doctor_id, is_accepting_patients=True).first()
        appointment_type = AppointmentType.objects.filter(pk=appointment_type_id, is_active=True).first()
        if not doctor or not appointment_type:
            return Response({"detail": "Doctor or appointment type not found."}, status=404)

        slots = get_available_slots(doctor, date, appointment_type)
        data = [{"start_time": s, "end_time": e} for s, e in slots]
        return Response(SlotSerializer(data, many=True).data)


class BookAppointmentView(APIView):
    """
    POST /api/appointments/book/

    Patient-only (HasRole.for_roles("patient")) - a receptionist-assisted
    booking flow is a distinct, separately-authorized action added later,
    not this endpoint with a different caller.
    """
    permission_classes = [HasRole.for_roles("patient")]

    def post(self, request):
        input_serializer = BookAppointmentSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        patient_profile = getattr(request.user, "patient_profile", None)
        if patient_profile is None:
            return Response({"detail": "No patient profile on this account."}, status=400)

        try:
            appointment = book_appointment(
                patient=patient_profile,
                doctor=input_serializer.validated_data["doctor"],
                appointment_type=input_serializer.validated_data["appointment_type"],
                start_time=input_serializer.validated_data["start_time"],
            )
        except SlotUnavailableError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

        from apps.audit.services import log_action
        log_action(
            actor=request.user, action="appointment_created", resource_type="appointment",
            resource_id=appointment.pk, metadata={"doctor_id": str(appointment.doctor_id)},
            request=request,
        )
        return Response(AppointmentSerializer(appointment).data, status=status.HTTP_201_CREATED)


class StaffBookAppointmentView(APIView):
    """
    POST /api/appointments/book-for-patient/

    The receptionist-assisted (and doctor-assisted, for walk-ins) booking
    flow flagged as "added later, not this endpoint" back when
    BookAppointmentView was built - this is that later. Deliberately a
    separate endpoint rather than loosening BookAppointmentView's
    permission classes: the two have different authorization shapes (a
    patient can only ever book for themselves; staff must specify WHICH
    patient), and conflating them would mean every request needs an
    if-branch to figure out which rule applies.

    A doctor may only book into their OWN schedule here - this is a
    "walk-in registered while I'm free" action, not a way for one doctor
    to fill another doctor's calendar. Receptionist/admin may book into
    any doctor's schedule, matching their front-desk role.
    """
    permission_classes = [HasRole.for_roles("receptionist", "doctor", "admin")]

    def post(self, request):
        from apps.patients.models import Patient

        patient_id = request.data.get("patient_id")
        patient = Patient.objects.filter(pk=patient_id).first() if patient_id else None
        if patient is None:
            return Response({"detail": "A valid patient_id is required."}, status=status.HTTP_400_BAD_REQUEST)

        input_serializer = BookAppointmentSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        doctor = input_serializer.validated_data["doctor"]

        if request.user.role == "doctor":
            from apps.doctors.permissions import is_approved_doctor
            if not is_approved_doctor(request.user):
                return Response(
                    {"detail": "Your doctor account is pending approval and cannot book appointments yet."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if getattr(request.user, "doctor_profile", None) != doctor:
                return Response(
                    {"detail": "Doctors may only book appointments into their own schedule."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        try:
            appointment = book_appointment(
                patient=patient,
                doctor=doctor,
                appointment_type=input_serializer.validated_data["appointment_type"],
                start_time=input_serializer.validated_data["start_time"],
            )
        except SlotUnavailableError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

        from apps.audit.services import log_action
        log_action(
            actor=request.user, action="appointment_created", resource_type="appointment",
            resource_id=appointment.pk,
            metadata={"doctor_id": str(appointment.doctor_id), "booked_for_patient_by_staff": True},
            request=request,
        )
        return Response(AppointmentSerializer(appointment).data, status=status.HTTP_201_CREATED)


class MyAppointmentsView(APIView):
    """GET-only list of the logged-in patient's own appointments - object-
    level scoping happens by construction here (filtered to request.user's
    own profile), not by trusting a patient_id the client could tamper with."""
    permission_classes = [HasRole.for_roles("patient")]

    def get(self, request):
        patient_profile = getattr(request.user, "patient_profile", None)
        if patient_profile is None:
            return Response([])
        appointments = Appointment.objects.filter(patient=patient_profile).order_by("-start_time")
        return Response(AppointmentSerializer(appointments, many=True).data)


class CancelAppointmentView(APIView):
    """
    POST /api/appointments/<id>/cancel/

    Open to any authenticated role (patient, receptionist, admin) -
    object-level authorization happens inside the service (a patient can
    only cancel their own booking; staff can cancel any), not by
    restricting the endpoint to one role. A patient probing another
    patient's appointment ID gets a flat 404 - not "403 forbidden", which
    would confirm the ID exists and belongs to someone else.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, appointment_id):
        appointment = Appointment.objects.filter(pk=appointment_id).first()
        if appointment is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        reason = request.data.get("reason", "")
        try:
            cancel_appointment(appointment=appointment, actor=request.user, reason=reason)
        except NotAuthorizedError:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except AppointmentActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

        return Response(AppointmentSerializer(appointment).data)


class RescheduleAppointmentView(APIView):
    """POST /api/appointments/<id>/reschedule/ - same authorization shape
    as cancellation. Returns the NEW appointment; the original is kept,
    marked RESCHEDULED, linked via rescheduled_from for history."""
    permission_classes = [IsAuthenticated]

    def post(self, request, appointment_id):
        appointment = Appointment.objects.filter(pk=appointment_id).first()
        if appointment is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        input_serializer = RescheduleAppointmentSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        try:
            new_appointment = reschedule_appointment(
                appointment=appointment,
                new_start_time=input_serializer.validated_data["new_start_time"],
                actor=request.user,
            )
        except NotAuthorizedError:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except AppointmentActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except SlotUnavailableError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

        return Response(AppointmentSerializer(new_appointment).data, status=status.HTTP_201_CREATED)


class MyAppointmentStatsView(APIView):
    """
    GET /api/appointments/mine/stats/ - patient-only. Monthly attendance
    (completed / no-show / cancelled) for the last 6 months. Scoped to the
    logged-in patient by construction, never by a client-supplied id.
    """
    permission_classes = [HasRole.for_roles("patient")]

    def get(self, request):
        import calendar

        from django.utils import timezone as tz

        from .models import AppointmentStatus

        patient_profile = getattr(request.user, "patient_profile", None)
        if patient_profile is None:
            return Response({"labels": [], "completed": [], "no_show": [], "cancelled": []})

        today = tz.localdate()
        months = []
        for i in range(5, -1, -1):
            total = today.year * 12 + (today.month - 1) - i
            months.append((total // 12, total % 12 + 1))

        labels, completed, no_show, cancelled = [], [], [], []
        for year, month in months:
            qs = Appointment.objects.filter(patient=patient_profile, start_time__year=year, start_time__month=month)
            labels.append(f"{calendar.month_abbr[month]} {year}")
            completed.append(qs.filter(status=AppointmentStatus.COMPLETED).count())
            no_show.append(qs.filter(status=AppointmentStatus.NO_SHOW).count())
            cancelled.append(qs.filter(status=AppointmentStatus.CANCELLED).count())

        return Response({"labels": labels, "completed": completed, "no_show": no_show, "cancelled": cancelled})


class AppointmentPdfView(APIView):
    """
    GET /api/appointments/<id>/pdf/ - patient-only, own appointment only.
    Booking-level details only (see apps.appointments.pdf) - clinical
    notes stay behind clinician-authorized channels.
    """
    permission_classes = [HasRole.for_roles("patient")]

    def get(self, request, appointment_id):
        from django.http import HttpResponse

        from .pdf import render_appointment_pdf

        patient_profile = getattr(request.user, "patient_profile", None)
        appointment = Appointment.objects.filter(pk=appointment_id, patient=patient_profile).first()
        if appointment is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        response = HttpResponse(render_appointment_pdf(appointment), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="appointment-{appointment.id}.pdf"'
        return response
