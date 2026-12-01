"""
Staff-assisted booking (added after the original build missed it
entirely - patients could book for themselves, but nothing let a
receptionist or doctor book on a patient's behalf, which was the whole
point of a front-desk workflow).
"""
import pytest
from django.test import Client

from apps.appointments.services import book_appointment


@pytest.mark.django_db
def test_doctor_can_book_a_walk_in_into_their_own_schedule(
    make_doctor, make_patient, first_visit_type, next_business_datetime
):
    doctor = make_doctor("assist_own_doctor")
    patient = make_patient("assist_own_patient")

    c = Client(); c.force_login(doctor.user)
    resp = c.post("/api/appointments/book-for-patient/", {
        "patient_id": str(patient.id), "doctor_id": str(doctor.id),
        "appointment_type_id": str(first_visit_type.id), "start_time": next_business_datetime.isoformat(),
    }, content_type="application/json")
    assert resp.status_code == 201


@pytest.mark.django_db
def test_doctor_cannot_book_into_another_doctors_schedule(
    make_doctor, make_patient, first_visit_type, next_business_datetime
):
    dr_a = make_doctor("assist_dr_a")
    dr_b = make_doctor("assist_dr_b")
    patient = make_patient("assist_cross_patient")

    c = Client(); c.force_login(dr_a.user)
    resp = c.post("/api/appointments/book-for-patient/", {
        "patient_id": str(patient.id), "doctor_id": str(dr_b.id),
        "appointment_type_id": str(first_visit_type.id), "start_time": next_business_datetime.isoformat(),
    }, content_type="application/json")
    assert resp.status_code == 403


@pytest.mark.django_db
def test_receptionist_can_book_into_any_doctors_schedule(
    make_doctor, make_patient, make_staff, first_visit_type, next_business_datetime
):
    doctor = make_doctor("assist_recep_doctor")
    patient = make_patient("assist_recep_patient")
    receptionist = make_staff("assist_recep", "receptionist")

    c = Client(); c.force_login(receptionist)
    resp = c.post("/api/appointments/book-for-patient/", {
        "patient_id": str(patient.id), "doctor_id": str(doctor.id),
        "appointment_type_id": str(first_visit_type.id), "start_time": next_business_datetime.isoformat(),
    }, content_type="application/json")
    assert resp.status_code == 201


@pytest.mark.django_db
def test_patient_cannot_use_the_staff_booking_endpoint(
    make_doctor, make_patient, first_visit_type, next_business_datetime
):
    doctor = make_doctor("assist_block_doctor")
    patient = make_patient("assist_block_patient")

    c = Client(); c.force_login(patient.user)
    resp = c.post("/api/appointments/book-for-patient/", {
        "patient_id": str(patient.id), "doctor_id": str(doctor.id),
        "appointment_type_id": str(first_visit_type.id), "start_time": next_business_datetime.isoformat(),
    }, content_type="application/json")
    assert resp.status_code == 403


@pytest.mark.django_db
def test_patient_search_is_staff_only(make_doctor, make_patient):
    patient = make_patient("searchable_patient")
    c = Client(); c.force_login(patient.user)
    resp = c.get("/api/patients/search/?q=searchable")
    assert resp.status_code == 403
