"""
Custom User model for the whole system.

Why a custom user model instead of Django's default: every role (patient,
doctor, receptionist, admin) needs to authenticate through the same login
flow, but with different permissions and a different profile attached.
Django strongly recommends starting a project with a custom user model
even if it looks like the default would do, because swapping it in later
requires rebuilding the database - this is set once, on day one, and never
changed.

This model itself stays deliberately thin: it only holds what's true for
every user regardless of role (identity, credentials, role tag, security
metadata). Role-specific data (a patient's status, a doctor's department)
lives in each domain app's own model, linked back here by a one-to-one
field - keeping this model from becoming a dumping ground.
"""
import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        PATIENT = "patient", "Patient"
        DOCTOR = "doctor", "Doctor"
        RECEPTIONIST = "receptionist", "Receptionist"
        ADMIN = "admin", "Administrator"

    # UUID primary key rather than Django's default incrementing integer -
    # prevents IDOR-style enumeration attacks where a user guesses
    # /patients/4/ then /patients/5/ (see project's security requirements,
    # section 16 - "enumeration attacks").
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    role = models.CharField(max_length=20, choices=Role.choices)

    # MFA for privileged roles (doctor, receptionist, admin) - required in
    # the MVP itself per the Kenya-production decision, not deferred.
    # mfa_secret stores the TOTP shared secret, ENCRYPTED (see
    # apps.accounts.crypto) - never the raw pyotp secret. 255 chars is
    # sized for the actual Fernet-encrypted token (~140 chars for a
    # 32-char pyotp secret), not the 32-char raw secret this field was
    # originally sized for before encryption was added on top of it -
    # that mismatch was a real bug (DataError on every MFA enrollment)
    # caught by actually completing the full login+MFA flow end to end,
    # not just checking that it redirects to the setup page.
    # PRODUCTION NOTE: this is stored in cleartext for now. Before real
    # patient data touches this system, replace with an encrypted field
    # (e.g. KMS-backed) - a leaked database should not also hand over
    # every privileged account's second factor.
    mfa_enabled = models.BooleanField(default=False)
    mfa_secret = models.CharField(max_length=255, blank=True)

    # Set once the user clicks the verification link. Accounts stay
    # is_active=False until this is populated, so an unverified email
    # can never log in - not just "shouldn't", can't.
    email_verified_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.get_full_name() or self.username} ({self.role})"
