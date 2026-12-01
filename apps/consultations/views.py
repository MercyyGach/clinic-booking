"""
Consultation views. Every retrieval goes through
get_object_or_404-then-authorize rather than a queryset pre-filtered to
"my consultations" - the distinction matters: a queryset filter would
make an unauthorized record invisible (404), which is fine for most
cases, but the explicit permission check is what makes the continuity-
of-care read exception (permissions.doctor_can_view_consultation)
possible to express in one place rather than duplicated into every
queryset.
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasRole
from apps.appointments.models import Appointment

from . import services
from .models import Consultation
from .permissions import doctor_can_view_consultation
from .serializers import ConsultationSerializer, MedicationRecordSerializer


class StartConsultationView(APIView):
    """POST /api/consultations/start/<appointment_id>/ - doctor-only,
    own in-session appointment only (see services.start_consultation)."""
    permission_classes = [HasRole.for_roles("doctor")]

    def post(self, request, appointment_id):
        appointment = Appointment.objects.filter(pk=appointment_id).first()
        if appointment is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            consultation = services.start_consultation(appointment=appointment, actor=request.user)
        except services.NotAuthorizedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except services.ConsultationActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(ConsultationSerializer(consultation).data, status=status.HTTP_201_CREATED)


class ConsultationDetailView(APIView):
    """GET /api/consultations/<id>/ - the object-level check IS the
    endpoint's security, not a decorator; see permissions.py."""
    permission_classes = [HasRole.for_roles("doctor")]

    def get(self, request, consultation_id):
        consultation = Consultation.objects.select_related(
            "appointment__doctor", "appointment__patient"
        ).filter(pk=consultation_id).first()
        if consultation is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        doctor = getattr(request.user, "doctor_profile", None)
        if doctor is None or not doctor_can_view_consultation(doctor, consultation):
            # 404, not 403 - a doctor probing consultation IDs learns
            # nothing about which ones exist versus which ones they're
            # merely blocked from.
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        from apps.audit.services import log_action
        log_action(
            actor=request.user, action="patient_record_accessed", resource_type="consultation",
            resource_id=consultation.pk, metadata={"patient_id": str(consultation.appointment.patient_id)},
            request=request,
        )
        return Response(ConsultationSerializer(consultation).data)


class SaveFirstVisitIntakeView(APIView):
    permission_classes = [HasRole.for_roles("doctor")]

    def post(self, request, consultation_id):
        consultation = Consultation.objects.filter(pk=consultation_id).first()
        if consultation is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            services.save_first_visit_intake(consultation=consultation, actor=request.user, **request.data)
        except services.NotAuthorizedError:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except services.ConsultationActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(ConsultationSerializer(consultation).data)


class SaveFollowUpNoteView(APIView):
    permission_classes = [HasRole.for_roles("doctor")]

    def post(self, request, consultation_id):
        consultation = Consultation.objects.filter(pk=consultation_id).first()
        if consultation is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            services.save_follow_up_note(consultation=consultation, actor=request.user, **request.data)
        except services.NotAuthorizedError:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except services.ConsultationActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(ConsultationSerializer(consultation).data)


class AddMedicationView(APIView):
    permission_classes = [HasRole.for_roles("doctor")]

    def post(self, request, consultation_id):
        consultation = Consultation.objects.filter(pk=consultation_id).first()
        if consultation is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            medication = services.add_medication(consultation=consultation, actor=request.user, **request.data)
        except services.NotAuthorizedError:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(MedicationRecordSerializer(medication).data, status=status.HTTP_201_CREATED)


class EndConsultationView(APIView):
    permission_classes = [HasRole.for_roles("doctor")]

    def post(self, request, consultation_id):
        consultation = Consultation.objects.filter(pk=consultation_id).first()
        if consultation is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            services.end_consultation(
                consultation=consultation,
                actor=request.user,
                recommendations=request.data.get("recommendations", ""),
                follow_up_required=request.data.get("follow_up_required", False),
            )
        except services.NotAuthorizedError:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(ConsultationSerializer(consultation).data)


class ConsultationPdfView(APIView):
    """
    GET /api/consultations/<id>/pdf/ - uses the SAME
    doctor_can_view_consultation() check as the on-screen read (continuity
    exception included, approval included). If a doctor may read it, they
    may download it - a PDF doesn't change the authorization boundary.
    """
    permission_classes = [HasRole.for_roles("doctor")]

    def get(self, request, consultation_id):
        from django.http import HttpResponse

        from .pdf import render_consultation_pdf

        consultation = Consultation.objects.select_related(
            "appointment__doctor__user", "appointment__doctor__department", "appointment__patient__user"
        ).filter(pk=consultation_id).first()
        if consultation is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        doctor = getattr(request.user, "doctor_profile", None)
        if doctor is None or not doctor_can_view_consultation(doctor, consultation):
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        response = HttpResponse(render_consultation_pdf(consultation), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="consultation-{consultation.id}.pdf"'
        return response
