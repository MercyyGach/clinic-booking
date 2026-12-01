"""
Add-a-patient, inactive status, PDF downloads, charts' data endpoints,
and the dashboard pages that tie them together. Each feature is tested
for who is NOT allowed in, not just that the happy path works.
"""
import datetime

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.appointments.services import book_appointment
from apps.audit.models import AuditLog
from apps.doctors.models import Doctor
from apps.patients.models import Patient
from apps.queue_management import services as queue_services

from .conftest import avoid_lunch

NEW_PATIENT = {"username": "walkin_pat", "email": "walkin@example.com", "first_name": "Wan", "last_name": "Jiru"}


def _in_session(appointment, patient_user, doctor):
    queue_services.check_in(appointment=appointment, actor=patient_user)
    queue_services.call_next(doctor=doctor, actor=doctor.user)
    appointment.refresh_from_db()
    queue_services.start_session(appointment=appointment, actor=doctor.user)
    appointment.refresh_from_db()


# ---------- add a patient / inactive status ----------

@pytest.mark.django_db
def test_approved_doctor_can_register_a_walk_in_patient(make_doctor):
    doctor = make_doctor("add_pat_dr")
    c = Client(); c.force_login(doctor.user)
    resp = c.post("/api/patients/create/", NEW_PATIENT, content_type="application/json")
    assert resp.status_code == 201

    user = User.objects.get(username="walkin_pat")
    assert user.role == User.Role.PATIENT
    assert user.has_usable_password() is False  # nobody on staff sets it
    assert user.patient_profile.consent_given_at is None  # consent isn't assumed
    assert AuditLog.objects.filter(action="patient_registered_by_staff", user=doctor.user).exists()


@pytest.mark.django_db
def test_pending_doctor_cannot_register_search_or_change_status(department, make_patient):
    user = User.objects.create_user(username="pend_dr_x", password="x", role=User.Role.DOCTOR, is_active=True)
    Doctor.objects.create(user=user, department=department, application_status=Doctor.ApplicationStatus.PENDING)
    patient = make_patient("pend_target")
    c = Client(); c.force_login(user)

    assert c.post("/api/patients/create/", NEW_PATIENT, content_type="application/json").status_code == 403
    assert c.get("/api/patients/search/?q=pend").status_code == 403
    resp = c.post(f"/api/patients/{patient.id}/status/", {"status": "inactive"}, content_type="application/json")
    assert resp.status_code == 403
    patient.refresh_from_db()
    assert patient.status == "active"


@pytest.mark.django_db
def test_patient_role_cannot_register_patients(make_patient):
    patient = make_patient("sneaky_patient")
    c = Client(); c.force_login(patient.user)
    assert c.post("/api/patients/create/", NEW_PATIENT, content_type="application/json").status_code == 403


@pytest.mark.django_db
def test_receptionist_can_register_and_duplicate_username_is_rejected(make_staff):
    recep = make_staff("dup_recep", "receptionist")
    c = Client(); c.force_login(recep)
    assert c.post("/api/patients/create/", NEW_PATIENT, content_type="application/json").status_code == 201
    assert c.post("/api/patients/create/", NEW_PATIENT, content_type="application/json").status_code == 400


@pytest.mark.django_db
def test_setting_patient_inactive_keeps_their_history(make_doctor, make_patient, first_visit_type, next_business_datetime):
    doctor = make_doctor("inactive_dr")
    patient = make_patient("inactive_pat")
    appt = book_appointment(patient=patient, doctor=doctor, appointment_type=first_visit_type, start_time=next_business_datetime)

    c = Client(); c.force_login(doctor.user)
    resp = c.post(f"/api/patients/{patient.id}/status/", {"status": "inactive", "reason": "moved away"}, content_type="application/json")
    assert resp.status_code == 200

    patient.refresh_from_db()
    assert patient.status == "inactive"
    assert type(appt).objects.filter(pk=appt.pk).exists()  # the record is archived, never deleted
    assert Patient.objects.filter(pk=patient.pk).exists()


# ---------- PDF downloads ----------

@pytest.mark.django_db
def test_patient_downloads_own_appointment_pdf_but_not_someone_elses(
    make_doctor, make_patient, make_staff, first_visit_type, next_business_datetime
):
    doctor = make_doctor("pdf_dr")
    owner = make_patient("pdf_owner")
    other = make_patient("pdf_other")
    appt = book_appointment(patient=owner, doctor=doctor, appointment_type=first_visit_type, start_time=next_business_datetime)

    c = Client(); c.force_login(owner.user)
    resp = c.get(f"/api/appointments/{appt.id}/pdf/")
    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")

    c2 = Client(); c2.force_login(other.user)
    assert c2.get(f"/api/appointments/{appt.id}/pdf/").status_code == 404

    c3 = Client(); c3.force_login(doctor.user)
    assert c3.get(f"/api/appointments/{appt.id}/pdf/").status_code == 403  # patient-only endpoint


@pytest.mark.django_db
def test_consultation_pdf_authorization_and_markup_safety(
    make_doctor, make_patient, make_staff, first_visit_type, today_bookable_datetime
):
    dr_a = make_doctor("cpdf_a")
    dr_b = make_doctor("cpdf_b")
    patient = make_patient("cpdf_patient")
    recep = make_staff("cpdf_recep", "receptionist")

    appt = book_appointment(patient=patient, doctor=dr_a, appointment_type=first_visit_type, start_time=today_bookable_datetime)
    _in_session(appt, patient.user, dr_a)

    c_a = Client(); c_a.force_login(dr_a.user)
    cid = c_a.post(f"/api/consultations/start/{appt.id}/").json()["id"]
    # clinical free text with markup-like characters must not break rendering
    c_a.post(f"/api/consultations/{cid}/first-visit/",
             {"presenting_complaint": "BP < 90 & dizzy <b>unclosed", "assessment": "R&D note"},
             content_type="application/json")

    resp = c_a.get(f"/api/consultations/{cid}/pdf/")
    assert resp.status_code == 200
    assert resp.content.startswith(b"%PDF")

    c_b = Client(); c_b.force_login(dr_b.user)
    assert c_b.get(f"/api/consultations/{cid}/pdf/").status_code == 404  # unrelated doctor

    c_r = Client(); c_r.force_login(recep)
    assert c_r.get(f"/api/consultations/{cid}/pdf/").status_code == 403  # receptionist: no clinical access

    c_p = Client(); c_p.force_login(patient.user)
    assert c_p.get(f"/api/consultations/{cid}/pdf/").status_code == 403  # patients don't get the clinical PDF


# ---------- chart data endpoints ----------

@pytest.mark.django_db
def test_patient_attendance_stats_are_scoped_to_the_patient(
    make_doctor, make_patient, first_visit_type, next_business_datetime
):
    doctor = make_doctor("stats_dr")
    mine = make_patient("stats_mine")
    theirs = make_patient("stats_theirs")
    a1 = book_appointment(patient=mine, doctor=doctor, appointment_type=first_visit_type, start_time=next_business_datetime)
    a2 = book_appointment(patient=theirs, doctor=doctor, appointment_type=first_visit_type,
                          start_time=avoid_lunch(next_business_datetime + datetime.timedelta(hours=3)))
    from apps.appointments.models import Appointment
    Appointment.objects.filter(pk=a1.pk).update(status="completed")
    Appointment.objects.filter(pk=a2.pk).update(status="completed")

    c = Client(); c.force_login(mine.user)
    data = c.get("/api/appointments/mine/stats/").json()
    assert len(data["labels"]) == 6
    assert sum(data["completed"]) <= 1  # never counts the other patient's visit

    c_doc = Client(); c_doc.force_login(doctor.user)
    assert c_doc.get("/api/appointments/mine/stats/").status_code == 403


@pytest.mark.django_db
def test_doctor_session_stats_and_availability_are_own_doctor_only(
    make_doctor, make_patient, make_staff, first_visit_type, today_bookable_datetime
):
    dr_a = make_doctor("sess_a")
    dr_b = make_doctor("sess_b")
    patient = make_patient("sess_patient")
    appt = book_appointment(patient=patient, doctor=dr_a, appointment_type=first_visit_type, start_time=today_bookable_datetime)
    _in_session(appt, patient.user, dr_a)

    c = Client(); c.force_login(dr_a.user)
    data = c.get(f"/api/doctors/{dr_a.id}/session-stats/").json()
    assert data["today_vs_yesterday"]["today"] == 1
    assert data["today_vs_yesterday"]["yesterday"] == 0
    assert len(data["daily_trend"]["labels"]) == 14 and data["daily_trend"]["counts"][-1] == 1

    avail = c.get(f"/api/doctors/{dr_a.id}/today-availability/").json()
    assert set(avail) == {"has_open_slot_today", "next_slot", "open_slot_count_today"}

    assert c.get(f"/api/doctors/{dr_b.id}/session-stats/").status_code == 404
    assert c.get(f"/api/doctors/{dr_b.id}/today-availability/").status_code == 404

    c_p = Client(); c_p.force_login(patient.user)
    assert c_p.get(f"/api/doctors/{dr_a.id}/session-stats/").status_code == 404

    recep = make_staff("sess_recep", "receptionist")
    c_r = Client(); c_r.force_login(recep)
    assert c_r.get(f"/api/doctors/{dr_a.id}/session-stats/").status_code == 200


# ---------- dashboard pages ----------

@pytest.mark.django_db
def test_dashboards_render_their_cards_charts_and_links(
    make_doctor, make_patient, make_staff, first_visit_type, next_business_datetime, department
):
    doctor = make_doctor("dash_dr")
    patient = make_patient("dash_pat")
    book_appointment(patient=patient, doctor=doctor, appointment_type=first_visit_type, start_time=next_business_datetime)

    c_p = Client(); c_p.force_login(patient.user)
    html = c_p.get("/").content.decode()
    assert "greeting-card" in html and "attendanceChart" in html and "/pdf/" in html

    c_d = Client(); c_d.force_login(doctor.user)
    html = c_d.get("/").content.decode()
    assert "greeting-card" in html and "compareChart" in html and "trendChart" in html
    assert "availability-line" in html

    recep = make_staff("dash_recep", "receptionist")
    c_r = Client(); c_r.force_login(recep)
    assert "greeting-card" in c_r.get("/").content.decode()

    assert c_d.get("/patients/manage/").status_code == 200
    assert c_r.get("/patients/manage/").status_code == 200
    assert c_p.get("/patients/manage/").status_code == 403

    pending = User.objects.create_user(username="dash_pending", password="x", role=User.Role.DOCTOR, is_active=True)
    Doctor.objects.create(user=pending, department=department, application_status=Doctor.ApplicationStatus.PENDING)
    c_x = Client(); c_x.force_login(pending)
    assert c_x.get("/patients/manage/").status_code == 302  # bounced to the pending-status page
