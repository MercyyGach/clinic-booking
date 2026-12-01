"""
The functions the rest of the system actually calls - "notify this
patient their appointment was cancelled", not "create a Notification row
with these fields". Each one creates the Notification record (so there's
a permanent trace it was meant to be sent) and enqueues the actual send
as a Celery task, rather than sending inline and blocking the request.
"""
from .models import Notification, NotificationChannel
from .tasks import send_notification_task


def _create_and_send(*, recipient, channel, notification_type, subject, body, resource_type="", resource_id=""):
    notification = Notification.objects.create(
        recipient=recipient, channel=channel, notification_type=notification_type,
        subject=subject, body=body, resource_type=resource_type, resource_id=resource_id,
    )
    send_notification_task.delay(notification.id)
    return notification


def notify_appointment_confirmed(appointment):
    return _create_and_send(
        recipient=appointment.patient.user,
        channel=NotificationChannel.EMAIL,
        notification_type="appointment_confirmation",
        subject="Your appointment is confirmed",
        body=(
            f"Your appointment with Dr. {appointment.doctor.user.get_full_name() or appointment.doctor.user.username} "
            f"is confirmed for {appointment.start_time.strftime('%A, %d %B %Y at %H:%M')}."
        ),
        resource_type="appointment", resource_id=appointment.pk,
    )


def notify_appointment_cancelled(appointment):
    return _create_and_send(
        recipient=appointment.patient.user,
        channel=NotificationChannel.EMAIL,
        notification_type="appointment_cancellation",
        subject="Your appointment was cancelled",
        body=(
            f"Your appointment with Dr. {appointment.doctor.user.get_full_name() or appointment.doctor.user.username} "
            f"scheduled for {appointment.start_time.strftime('%A, %d %B %Y at %H:%M')} has been cancelled."
        ),
        resource_type="appointment", resource_id=appointment.pk,
    )


def notify_appointment_rescheduled(old_appointment, new_appointment):
    return _create_and_send(
        recipient=new_appointment.patient.user,
        channel=NotificationChannel.EMAIL,
        notification_type="appointment_rescheduled",
        subject="Your appointment was rescheduled",
        body=(
            f"Your appointment with Dr. {new_appointment.doctor.user.get_full_name() or new_appointment.doctor.user.username} "
            f"has been moved to {new_appointment.start_time.strftime('%A, %d %B %Y at %H:%M')}."
        ),
        resource_type="appointment", resource_id=new_appointment.pk,
    )


def notify_appointment_reminder(appointment):
    return _create_and_send(
        recipient=appointment.patient.user,
        channel=NotificationChannel.EMAIL,
        notification_type="appointment_reminder",
        subject="Appointment reminder",
        body=(
            f"Reminder: you have an appointment with Dr. "
            f"{appointment.doctor.user.get_full_name() or appointment.doctor.user.username} "
            f"on {appointment.start_time.strftime('%A, %d %B %Y at %H:%M')}."
        ),
        resource_type="appointment", resource_id=appointment.pk,
    )


def notify_doctor_application_approved(doctor):
    return _create_and_send(
        recipient=doctor.user,
        channel=NotificationChannel.EMAIL,
        notification_type="doctor_application_approved",
        subject="Your doctor application has been approved",
        body=(
            "Your application to join Clinique as a doctor has been approved. "
            "Log in and complete two-factor authentication setup to access your dashboard."
        ),
        resource_type="doctor", resource_id=doctor.pk,
    )


def notify_doctor_application_rejected(doctor, reason=""):
    body = "Your application to join Clinique as a doctor was not approved."
    if reason:
        body += f" Reason given: {reason}"
    return _create_and_send(
        recipient=doctor.user,
        channel=NotificationChannel.EMAIL,
        notification_type="doctor_application_rejected",
        subject="Your doctor application",
        body=body,
        resource_type="doctor", resource_id=doctor.pk,
    )
