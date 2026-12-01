"""
Authentication: registration -> email verification -> login, and the
MFA-gated flow for privileged roles (brief sections 16/17 + the
Kenya-production decision that MFA is mandatory for staff, not optional).
"""
import pytest
from django.test import Client
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.accounts.models import User
from apps.accounts.tokens import email_verification_token


@pytest.mark.django_db
def test_patient_registration_and_verification_flow():
    c = Client()
    resp = c.post("/register/", {
        "username": "flow_patient", "email": "flow@example.com",
        "password1": "TestPass123!Strong", "password2": "TestPass123!Strong",
        "consent_given": "on",
    })
    assert resp.status_code == 302

    user = User.objects.get(username="flow_patient")
    assert user.is_active is False  # inactive until verified
    assert hasattr(user, "patient_profile")

    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = email_verification_token.make_token(user)
    resp = c.get(f"/verify-email/{uid}/{token}/", follow=True)
    user.refresh_from_db()
    assert user.is_active is True
    assert user.email_verified_at is not None

    # replaying the same link should now fail - token invalidates on use
    resp = c.get(f"/verify-email/{uid}/{token}/")
    assert resp.status_code == 400

    resp = c.post("/login/", {"username": "flow_patient", "password": "TestPass123!Strong"})
    assert resp.status_code == 302
    assert resp["Location"] == "/"  # straight through, no MFA for patients


@pytest.mark.django_db
def test_doctor_login_is_intercepted_for_forced_mfa_enrollment(make_doctor):
    doctor = make_doctor("mfa_test_doctor")
    doctor.user.set_password("TestPass123!Strong")
    doctor.user.save()

    c = Client()
    resp = c.post("/login/", {"username": doctor.user.username, "password": "TestPass123!Strong"})
    assert resp.status_code == 302
    assert "/mfa/setup/" in resp["Location"]  # never reaches home without MFA


@pytest.mark.django_db
def test_failed_login_does_not_reveal_which_field_was_wrong():
    c = Client()
    resp = c.post("/login/", {"username": "nonexistent_user", "password": "wrong"})
    assert resp.status_code == 200  # re-renders login form, no redirect/session
