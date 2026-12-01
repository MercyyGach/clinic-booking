"""
Queue ordering and state-machine tests (brief section 8).
"""
import datetime

import pytest
from django.utils import timezone

from apps.appointments.services import book_appointment
from apps.queue_management import services as queue_services

from .conftest import avoid_lunch

from .conftest import avoid_lunch


@pytest.mark.django_db
def test_queue_orders_by_check_in_time_not_appointment_time(
    make_doctor, make_patient, first_visit_type, today_bookable_datetime
):
    doctor = make_doctor("queue_order_doctor")
    p1 = make_patient("queue_order_p1")
    p2 = make_patient("queue_order_p2")

    t1 = today_bookable_datetime
    t2 = avoid_lunch(t1 + datetime.timedelta(minutes=90))  # past appt1's 60-min duration - no overlap

    appt1 = book_appointment(patient=p1, doctor=doctor, appointment_type=first_visit_type, start_time=t1)
    appt2 = book_appointment(patient=p2, doctor=doctor, appointment_type=first_visit_type, start_time=t2)

    # p2's appointment is later, but p2 checks in FIRST
    queue_services.check_in(appointment=appt2, actor=p2.user)
    queue_services.check_in(appointment=appt1, actor=p1.user)

    called = queue_services.call_next(doctor=doctor, actor=doctor.user)
    assert called.id == appt2.id  # first checked in, first called


@pytest.mark.django_db
def test_doctor_cannot_start_another_doctors_session(make_doctor, make_patient, first_visit_type, today_bookable_datetime):
    dr_a = make_doctor("session_auth_a")
    dr_b = make_doctor("session_auth_b")
    patient = make_patient("session_auth_patient")

    appt = book_appointment(patient=patient, doctor=dr_a, appointment_type=first_visit_type, start_time=today_bookable_datetime)
    queue_services.check_in(appointment=appt, actor=patient.user)
    queue_services.call_next(doctor=dr_a, actor=dr_a.user)
    appt.refresh_from_db()

    with pytest.raises(queue_services.NotAuthorizedError):
        queue_services.start_session(appointment=appt, actor=dr_b.user)


@pytest.mark.django_db
def test_checkin_requires_same_day_appointment(make_doctor, make_patient, first_visit_type):
    import datetime
    doctor = make_doctor("checkin_future_doctor")
    patient = make_patient("checkin_future_patient")
    far_future = avoid_lunch(timezone.now() + datetime.timedelta(days=10))

    appt = book_appointment(patient=patient, doctor=doctor, appointment_type=first_visit_type, start_time=far_future)
    with pytest.raises(queue_services.QueueActionError):
        queue_services.check_in(appointment=appt, actor=patient.user)
