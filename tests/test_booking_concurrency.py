"""
The flagship test the brief explicitly demands (section 30): "test two
patients attempting to book the same doctor/time slot simultaneously.
The system must guarantee that only one valid appointment is created."
Real threads, real Postgres, no mocking.
"""
import threading

import pytest
from django.db import connections

from apps.appointments.models import Appointment
from apps.appointments.services import SlotUnavailableError, book_appointment


@pytest.mark.django_db(transaction=True)
def test_only_one_of_ten_concurrent_bookings_for_the_same_slot_succeeds(
    make_doctor, make_patient, first_visit_type, next_business_datetime
):
    doctor = make_doctor("race_doctor")
    patients = [make_patient(f"race_patient_{i}") for i in range(10)]

    results = {"success": 0, "conflict": 0, "error": 0}
    lock = threading.Lock()

    def attempt(patient):
        try:
            book_appointment(
                patient=patient, doctor=doctor, appointment_type=first_visit_type,
                start_time=next_business_datetime,
            )
            with lock:
                results["success"] += 1
        except SlotUnavailableError:
            with lock:
                results["conflict"] += 1
        except Exception:
            with lock:
                results["error"] += 1
        finally:
            connections.close_all()

    threads = [threading.Thread(target=attempt, args=(p,)) for p in patients]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results["success"] == 1
    assert results["conflict"] == 9
    assert results["error"] == 0
    assert Appointment.objects.filter(doctor=doctor, start_time=next_business_datetime).count() == 1


@pytest.mark.django_db
def test_booking_respects_lunch_break(make_doctor, make_patient, first_visit_type):
    import datetime
    from django.utils import timezone

    doctor = make_doctor("lunch_doctor")
    patient = make_patient("lunch_patient")
    tomorrow = timezone.localdate() + datetime.timedelta(days=1)
    lunch_time = timezone.make_aware(datetime.datetime.combine(tomorrow, datetime.time(13, 15)))

    with pytest.raises(SlotUnavailableError):
        book_appointment(patient=patient, doctor=doctor, appointment_type=first_visit_type, start_time=lunch_time)


@pytest.mark.django_db
def test_cancelling_frees_the_slot_for_another_patient(
    make_doctor, make_patient, first_visit_type, far_future_bookable_datetime
):
    from apps.appointments.services import cancel_appointment

    doctor = make_doctor("cancel_doctor")
    p1 = make_patient("cancel_p1")
    p2 = make_patient("cancel_p2")

    appt = book_appointment(patient=p1, doctor=doctor, appointment_type=first_visit_type, start_time=far_future_bookable_datetime)
    cancel_appointment(appointment=appt, actor=p1.user, reason="test")

    # Should succeed now that the slot is free
    appt2 = book_appointment(patient=p2, doctor=doctor, appointment_type=first_visit_type, start_time=far_future_bookable_datetime)
    assert appt2.pk is not None
