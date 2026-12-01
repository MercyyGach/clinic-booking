from django.db import models
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasRole

from .forms import StaffPatientCreationForm
from .models import Patient
from .services import NotAuthorizedError, change_patient_status, create_patient_by_staff


def _doctor_caller_is_approved(request):
    """HasRole checks the ROLE tag only - a pending self-registered doctor
    carries the same tag as an approved one, so staff-only views also
    check approval here."""
    if request.user.role != "doctor":
        return True
    from apps.doctors.permissions import is_approved_doctor
    return is_approved_doctor(request.user)


class PatientSearchView(APIView):
    """
    GET /api/patients/search/?q=... - receptionist, approved doctor, admin.
    Deliberately narrow: id, name, phone, email. No clinical anything.
    """
    permission_classes = [HasRole.for_roles("receptionist", "doctor", "admin")]

    def get(self, request):
        if not _doctor_caller_is_approved(request):
            return Response({"detail": "Your doctor account is pending approval."}, status=403)

        query = request.query_params.get("q", "").strip()
        if len(query) < 2:
            return Response([])

        patients = Patient.objects.filter(
            models.Q(user__username__icontains=query)
            | models.Q(user__first_name__icontains=query)
            | models.Q(user__last_name__icontains=query)
            | models.Q(user__email__icontains=query)
            | models.Q(phone_number__icontains=query)
        ).select_related("user")[:10]

        return Response([
            {
                "id": p.id,
                "name": p.user.get_full_name() or p.user.username,
                "email": p.user.email,
                "phone_number": p.phone_number,
            }
            for p in patients
        ])


class ChangePatientStatusView(APIView):
    """
    POST /api/patients/<id>/status/ - the system's way of "removing" a
    patient: status moves to 'inactive' (or similar), nothing is deleted.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, patient_id):
        if not _doctor_caller_is_approved(request):
            return Response({"detail": "Your doctor account is pending approval."}, status=403)

        patient = Patient.objects.filter(pk=patient_id).first()
        if patient is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        new_status = request.data.get("status")
        if new_status not in dict(Patient._meta.get_field("status").choices):
            return Response({"detail": "Invalid status."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            change_patient_status(
                patient=patient, new_status=new_status, actor=request.user,
                reason=request.data.get("reason", ""),
            )
        except NotAuthorizedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        return Response({"status": patient.status})


class CreatePatientView(APIView):
    """POST /api/patients/create/ - staff registering a walk-in patient."""
    permission_classes = [HasRole.for_roles("receptionist", "doctor", "admin")]

    def post(self, request):
        if not _doctor_caller_is_approved(request):
            return Response({"detail": "Your doctor account is pending approval."}, status=403)

        form = StaffPatientCreationForm(request.data)
        if not form.is_valid():
            return Response({"detail": form.errors}, status=status.HTTP_400_BAD_REQUEST)

        try:
            patient = create_patient_by_staff(form_data=form.cleaned_data, actor=request.user, request=request)
        except NotAuthorizedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)

        return Response(
            {"id": patient.id, "name": patient.user.get_full_name() or patient.user.username},
            status=status.HTTP_201_CREATED,
        )
