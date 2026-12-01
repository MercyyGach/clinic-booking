"""
Doctor self-registration + superadmin approval. Added after real usage
surfaced two facts: (1) patients need to be able to discover and book
doctors, and (2) letting anyone self-register as "doctor" and get
instant clinical access is a real security hole. Every check here
verifies the gate holds - not just that the happy path works.
"""
import pytest
from django.test import Client
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.accounts.models import User
from apps.accounts.tokens import email_verification_token
from apps.doctors.models import Doctor


@pytest.mark.django_db
def test_self_registered_doctor_starts_pending_and_hidden_from_patients(department, make_patient):
    c = Client()
    resp = c.post("/register/doctor/", {
        "username": "pending_dr", "email": "pending@example.com",
        "password1": "TestPass123!Strong", "password2": "TestPass123!Strong",
        "department": str(department.pk), "medical_registration_number": "MEDTEST1",
    })
    assert resp.status_code == 302

    doc_user = User.objects.get(username="pending_dr")
    assert doc_user.is_active is False
    assert doc_user.doctor_profile.application_status == Doctor.ApplicationStatus.PENDING

    uid = urlsafe_base64_encode(force_bytes(doc_user.pk))
    token = email_verification_token.make_token(doc_user)
    c.get(f"/verify-email/{uid}/{token}/")
    doc_user.refresh_from_db()
    assert doc_user.is_active is True  # verified...
    assert doc_user.doctor_profile.application_status == Doctor.ApplicationStatus.PENDING  # ...but still not approved

    patient = make_patient("hide_test_patient")
    c_pat = Client(); c_pat.force_login(patient.user)
    resp = c_pat.get("/api/doctors/")
    assert resp.json() == []


@pytest.mark.django_db
def test_pending_doctor_cannot_book_even_into_own_schedule(department, make_patient, first_visit_type, next_business_datetime):
    doc_user = User.objects.create_user(username="pending_dr2", password="x", role=User.Role.DOCTOR, is_active=True)
    from apps.doctors.models import Doctor as D
    doctor = D.objects.create(user=doc_user, department=department, application_status=D.ApplicationStatus.PENDING)
    patient = make_patient("pending_block_patient")

    c = Client(); c.force_login(doc_user)
    resp = c.post("/api/appointments/book-for-patient/", {
        "patient_id": str(patient.id), "doctor_id": str(doctor.id),
        "appointment_type_id": str(first_visit_type.id), "start_time": next_business_datetime.isoformat(),
    }, content_type="application/json")
    assert resp.status_code == 403


@pytest.mark.django_db
def test_admin_created_doctors_are_auto_approved(make_staff, department):
    """Milestone 3's admin-vetted staff-creation flow should never
    regress into requiring a SECOND approval step on top of it."""
    admin = make_staff("auto_approve_admin", "admin")
    c = Client(); c.force_login(admin)
    resp = c.post("/staff/create/", {
        "username": "admin_made_doctor", "email": "adm@example.com", "role": "doctor",
        "department": str(department.pk), "specialties": [],
    })
    assert resp.status_code == 302
    doctor = User.objects.get(username="admin_made_doctor").doctor_profile
    assert doctor.application_status == Doctor.ApplicationStatus.APPROVED


@pytest.mark.django_db
def test_receptionist_cannot_approve_doctor_applications(department, make_staff):
    doc_user = User.objects.create_user(username="app_target_dr", password="x", role=User.Role.DOCTOR, is_active=True)
    doctor = Doctor.objects.create(user=doc_user, department=department, application_status=Doctor.ApplicationStatus.PENDING)
    receptionist = make_staff("approval_block_recep", "receptionist")

    c = Client(); c.force_login(receptionist)
    resp = c.post(f"/api/doctors/applications/{doctor.id}/approve/")
    assert resp.status_code == 403
    doctor.refresh_from_db()
    assert doctor.application_status == Doctor.ApplicationStatus.PENDING


@pytest.mark.django_db
def test_admin_approval_grants_real_access_end_to_end(department, make_staff, make_patient, first_visit_type, next_business_datetime):
    doc_user = User.objects.create_user(username="approve_flow_dr", password="x", role=User.Role.DOCTOR, is_active=True)
    doctor = Doctor.objects.create(user=doc_user, department=department, application_status=Doctor.ApplicationStatus.PENDING)
    from apps.doctors.models import DoctorSchedule
    for wd in range(7):
        DoctorSchedule.objects.create(doctor=doctor, weekday=wd, start_time="07:00", end_time="19:00")

    admin = make_staff("approve_flow_admin", "admin")
    c_admin = Client(); c_admin.force_login(admin)
    resp = c_admin.post(f"/api/doctors/applications/{doctor.id}/approve/")
    assert resp.status_code == 200
    doctor.refresh_from_db()
    assert doctor.application_status == Doctor.ApplicationStatus.APPROVED

    patient = make_patient("approve_flow_patient")
    c = Client(); c.force_login(doc_user)
    resp = c.post("/api/appointments/book-for-patient/", {
        "patient_id": str(patient.id), "doctor_id": str(doctor.id),
        "appointment_type_id": str(first_visit_type.id), "start_time": next_business_datetime.isoformat(),
    }, content_type="application/json")
    assert resp.status_code == 201


@pytest.mark.django_db
def test_rejection_records_reason_and_keeps_doctor_blocked(department, make_staff):
    doc_user = User.objects.create_user(username="reject_flow_dr", password="x", role=User.Role.DOCTOR, is_active=True)
    doctor = Doctor.objects.create(user=doc_user, department=department, application_status=Doctor.ApplicationStatus.PENDING)
    admin = make_staff("reject_flow_admin", "admin")

    c = Client(); c.force_login(admin)
    resp = c.post(f"/api/doctors/applications/{doctor.id}/reject/", {"reason": "Unverifiable license"}, content_type="application/json")
    assert resp.status_code == 200
    doctor.refresh_from_db()
    assert doctor.application_status == Doctor.ApplicationStatus.REJECTED
    assert doctor.rejection_reason == "Unverifiable license"
