"""
Real-time queue consumer. This is the piece that makes the "AJAX polling
vs WebSockets" decision from Milestone 1 concrete - the client opens one
socket per doctor's queue and gets pushed updates instead of polling.

PRIVACY (brief section 8 - explicit requirement): the payload sent to a
patient is never the same object as the payload sent to staff for the
same doctor. A patient gets their own position and a doctor-busy/available
signal - never another patient's name. Staff (the doctor themselves, or
front desk) get the actual ordered list with names, because that's a
legitimate operational need. This split happens in _build_payload() based
on the CONNECTING user's role, not by filtering a shared payload after
the fact - there is no version of this payload that contains other
patients' names and then gets redacted; the staff-only data is simply
never constructed for a patient connection.
"""
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.utils import timezone


class QueueConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.doctor_id = self.scope["url_route"]["kwargs"]["doctor_id"]
        user = self.scope["user"]

        if not user.is_authenticated:
            await self.close(code=4401)
            return

        authorized = await self._authorize(user)
        if not authorized:
            await self.close(code=4403)
            return

        self.group_name = f"queue_doctor_{self.doctor_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

        payload = await self._build_payload(user)
        await self.send_json(payload)

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def queue_update(self, event):
        """Handler for the 'queue.update' group event broadcast.py sends.
        Rebuilds the payload fresh for THIS connection's user every time -
        never forwards a payload built for someone else."""
        user = self.scope["user"]
        payload = await self._build_payload(user)
        await self.send_json(payload)

    @database_sync_to_async
    def _authorize(self, user):
        from apps.appointments.models import Appointment, AppointmentStatus
        from apps.doctors.models import Doctor

        role = getattr(user, "role", None)
        if role == "doctor":
            from apps.doctors.permissions import is_approved_doctor
            return (
                is_approved_doctor(user)
                and str(user.doctor_profile.pk) == str(self.doctor_id)
            )
        if role in ("receptionist", "admin"):
            return Doctor.objects.filter(pk=self.doctor_id).exists()
        if role == "patient":
            patient = getattr(user, "patient_profile", None)
            if patient is None:
                return False
            return Appointment.objects.filter(
                doctor_id=self.doctor_id,
                patient=patient,
                start_time__date=timezone.localdate(),
                status__in=[
                    AppointmentStatus.BOOKED, AppointmentStatus.CONFIRMED,
                    AppointmentStatus.WAITING, AppointmentStatus.CALLED,
                ],
            ).exists()
        return False

    @database_sync_to_async
    def _build_payload(self, user):
        from apps.appointments.models import Appointment, AppointmentStatus

        today = timezone.localdate()
        doctor_appointments_today = Appointment.objects.filter(
            doctor_id=self.doctor_id, start_time__date=today
        )

        if doctor_appointments_today.filter(status=AppointmentStatus.IN_SESSION).exists():
            doctor_status = "in_session"
        elif doctor_appointments_today.filter(status=AppointmentStatus.CALLED).exists():
            doctor_status = "calling_next_patient"
        else:
            doctor_status = "available"

        waiting_qs = doctor_appointments_today.filter(
            status=AppointmentStatus.WAITING
        ).order_by("checked_in_at")
        waiting_count = waiting_qs.count()

        role = getattr(user, "role", None)

        if role == "patient":
            # Patient-facing payload: position and status only. No other
            # patient's name, condition, or any clinical detail ever
            # appears here - this is the whole point of section 8.
            patient = user.patient_profile
            my_appointment = doctor_appointments_today.filter(patient=patient).exclude(
                status__in=[AppointmentStatus.CANCELLED, AppointmentStatus.RESCHEDULED,
                            AppointmentStatus.NO_SHOW, AppointmentStatus.COMPLETED]
            ).first()

            my_position = None
            if my_appointment and my_appointment.status == AppointmentStatus.WAITING:
                my_position = list(waiting_qs.values_list("id", flat=True)).index(my_appointment.id) + 1
            elif my_appointment and my_appointment.status == AppointmentStatus.CALLED:
                my_position = 0  # "you're being called now"

            return {
                "view": "patient",
                "doctor_status": doctor_status,
                "waiting_count": waiting_count,
                "your_position": my_position,
                "your_status": my_appointment.status if my_appointment else None,
            }

        # Staff view (doctor's own queue, or receptionist/admin managing
        # front desk) - the actual ordered list, names included, because
        # calling the next patient by name is the operational point.
        queue = [
            {
                "appointment_id": str(a.id),
                "patient_name": a.patient.user.get_full_name() or a.patient.user.username,
                "checked_in_at": a.checked_in_at.isoformat() if a.checked_in_at else None,
                "status": a.status,
            }
            for a in waiting_qs.select_related("patient__user")
        ]
        called = doctor_appointments_today.filter(status=AppointmentStatus.CALLED).select_related("patient__user").first()

        return {
            "view": "staff",
            "doctor_status": doctor_status,
            "waiting_count": waiting_count,
            "queue": queue,
            "currently_called": {
                "appointment_id": str(called.id),
                "patient_name": called.patient.user.get_full_name() or called.patient.user.username,
            } if called else None,
        }
