"""
Object-level and role-level authorization tests - the actual security
boundary of the system, per brief section 17: "authorization must be
enforced on the server", "a doctor should only access patient
information they are authorized to access."
"""
import pytest
from django.test import Client

from apps.appointments.services import book_appointment
from apps.queue_management import services as queue_services

from .conftest import avoid_lunch


def _run_to_in_session(appointment, patient_user, doctor_user, doctor):
    queue_services.check_in(appointment=appointment, actor=patient_user)
    queue_services.call_next(doctor=doctor, actor=doctor_user)
    appointment.refresh_from_db()
    queue_services.start_session(appointment=appointment, actor=doctor_user)
    appointment.refresh_from_db()


@pytest.mark.django_db
def test_unrelated_doctor_cannot_read_another_doctors_consultation(
    make_doctor, make_patient, first_visit_type, today_bookable_datetime
):
    dr_a = make_doctor("dr_a")
    dr_b = make_doctor("dr_b")
    patient = make_patient("consult_patient")

    appt = book_appointment(patient=patient, doctor=dr_a, appointment_type=first_visit_type, start_time=today_bookable_datetime)
    _run_to_in_session(appt, patient.user, dr_a.user, dr_a)

    c_a = Client(); c_a.force_login(dr_a.user)
    resp = c_a.post(f"/api/consultations/start/{appt.id}/")
    assert resp.status_code == 201
    consultation_id = resp.json()["id"]

    c_b = Client(); c_b.force_login(dr_b.user)
    resp = c_b.get(f"/api/consultations/{consultation_id}/")
    assert resp.status_code == 404  # not 403 - no confirmation the record exists


@pytest.mark.django_db
def test_receptionist_cannot_read_clinical_consultation(
    make_doctor, make_patient, make_staff, first_visit_type, today_bookable_datetime
):
    dr = make_doctor("dr_recep_test")
    patient = make_patient("recep_test_patient")
    receptionist = make_staff("recep_test_recep", "receptionist")

    appt = book_appointment(patient=patient, doctor=dr, appointment_type=first_visit_type, start_time=today_bookable_datetime)
    _run_to_in_session(appt, patient.user, dr.user, dr)

    c_dr = Client(); c_dr.force_login(dr.user)
    consultation_id = c_dr.post(f"/api/consultations/start/{appt.id}/").json()["id"]

    c_recep = Client(); c_recep.force_login(receptionist)
    resp = c_recep.get(f"/api/consultations/{consultation_id}/")
    assert resp.status_code == 403  # blocked at the role level entirely


@pytest.mark.django_db
def test_follow_up_doctor_can_read_but_not_write_prior_doctors_consultation(
    make_doctor, make_patient, first_visit_type, follow_up_type, today_bookable_datetime
):
    import datetime
    dr_a = make_doctor("continuity_dr_a")
    dr_b = make_doctor("continuity_dr_b")
    patient = make_patient("continuity_patient")

    appt1 = book_appointment(patient=patient, doctor=dr_a, appointment_type=first_visit_type, start_time=today_bookable_datetime)
    _run_to_in_session(appt1, patient.user, dr_a.user, dr_a)
    c_a = Client(); c_a.force_login(dr_a.user)
    consult1_id = c_a.post(f"/api/consultations/start/{appt1.id}/").json()["id"]
    c_a.post(f"/api/consultations/{consult1_id}/first-visit/", {"presenting_complaint": "test"}, content_type="application/json")

    t2 = avoid_lunch(today_bookable_datetime + datetime.timedelta(hours=2))
    appt2 = book_appointment(patient=patient, doctor=dr_b, appointment_type=follow_up_type, start_time=t2)
    _run_to_in_session(appt2, patient.user, dr_b.user, dr_b)
    c_b = Client(); c_b.force_login(dr_b.user)
    resp = c_b.post(f"/api/consultations/start/{appt2.id}/")
    assert resp.json()["previous_consultation"] == consult1_id

    # Read exception: allowed
    resp = c_b.get(f"/api/consultations/{consult1_id}/")
    assert resp.status_code == 200

    # Write is NOT extended by the read exception
    resp = c_b.post(f"/api/consultations/{consult1_id}/first-visit/", {"presenting_complaint": "tampered"}, content_type="application/json")
    assert resp.status_code == 404


@pytest.mark.django_db
def test_patient_cannot_cancel_another_patients_appointment(
    make_doctor, make_patient, first_visit_type, next_business_datetime
):
    dr = make_doctor("cancel_auth_doctor")
    owner = make_patient("cancel_auth_owner")
    other = make_patient("cancel_auth_other")
    appt = book_appointment(patient=owner, doctor=dr, appointment_type=first_visit_type, start_time=next_business_datetime)

    c_other = Client(); c_other.force_login(other.user)
    resp = c_other.post(f"/api/appointments/{appt.id}/cancel/", content_type="application/json")
    assert resp.status_code == 404


@pytest.mark.django_db
def test_patient_cannot_mark_self_no_show(make_doctor, make_patient, first_visit_type, next_business_datetime):
    dr = make_doctor("noshow_doctor")
    patient = make_patient("noshow_patient")
    appt = book_appointment(patient=patient, doctor=dr, appointment_type=first_visit_type, start_time=next_business_datetime)

    c = Client(); c.force_login(patient.user)
    resp = c.post(f"/api/queue/{appt.id}/no-show/", content_type="application/json")
    assert resp.status_code == 403
