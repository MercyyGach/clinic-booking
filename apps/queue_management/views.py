"""
Queue action endpoints. Thin wrappers around services.py - all the actual
state-transition and authorization logic lives there so it's identical
whether triggered from a REST call (here) or, later, directly from a
dashboard's server-rendered form.
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.appointments.models import Appointment
from apps.doctors.models import Doctor

from . import services
from .services import NotAuthorizedError, QueueActionError


class CheckInView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, appointment_id):
        appointment = Appointment.objects.filter(pk=appointment_id).first()
        if appointment is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            services.check_in(appointment=appointment, actor=request.user)
        except NotAuthorizedError:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except QueueActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response({"status": appointment.status, "checked_in_at": appointment.checked_in_at})


class CallNextView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, doctor_id):
        doctor = Doctor.objects.filter(pk=doctor_id).first()
        if doctor is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            appointment = services.call_next(doctor=doctor, actor=request.user)
        except NotAuthorizedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except QueueActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response({"appointment_id": appointment.id, "status": appointment.status})


class StartSessionView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, appointment_id):
        appointment = Appointment.objects.filter(pk=appointment_id).first()
        if appointment is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            services.start_session(appointment=appointment, actor=request.user)
        except NotAuthorizedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except QueueActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response({"status": appointment.status})


class EndSessionView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, appointment_id):
        appointment = Appointment.objects.filter(pk=appointment_id).first()
        if appointment is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            services.end_session(appointment=appointment, actor=request.user)
        except NotAuthorizedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except QueueActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response({"status": appointment.status})


class MarkNoShowView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, appointment_id):
        appointment = Appointment.objects.filter(pk=appointment_id).first()
        if appointment is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            services.mark_no_show(appointment=appointment, actor=request.user)
        except NotAuthorizedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except QueueActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response({"status": appointment.status})
