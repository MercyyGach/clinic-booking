"""Database models. Every clinical/booking table carries a clinic, so one install serves many clinics.

The rule that PostgreSQL refuses overlapping appointments for one doctor is added in migration
0003 (PostgreSQL only), so these models and the migrations always agree on every database.
Still to add: Waitlist, PostgreSQL row-level security on clinic_id.
"""
import json

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import F, Q

from .crypto import EncryptedTextField

ACTIVE_STATUSES = ("booked", "checked_in", "in_session")


class Clinic(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(unique=True)
    opens = models.TimeField(default="07:00")
    closes = models.TimeField(default="19:00")
    lunch_starts = models.TimeField(default="13:00")
    lunch_ends = models.TimeField(default="14:00")

    def __str__(self):
        return self.name


class User(AbstractUser):
    """One account type for everyone; `role` decides what they may open."""
    class Role(models.TextChoices):
        SUPERADMIN = "superadmin"
        CLINIC_ADMIN = "clinic_admin"
        RECEPTIONIST = "receptionist"
        DOCTOR = "doctor"
        PATIENT = "patient"

    role = models.CharField(max_length=14, choices=Role, default=Role.PATIENT)
    clinic = models.ForeignKey(Clinic, null=True, blank=True, on_delete=models.PROTECT, related_name="users")
    email = models.EmailField(unique=True, null=True, blank=True)
    phone = models.CharField(max_length=16, unique=True, null=True, blank=True, help_text="+2547...")
    failed_logins = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower() or None
        self.phone = (self.phone or "").strip() or None
        if self.is_superuser:
            self.role = self.Role.SUPERADMIN
        super().save(*args, **kwargs)


class Doctor(models.Model):
    clinic = models.ForeignKey(Clinic, on_delete=models.PROTECT, related_name="doctors")
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    name = models.CharField(max_length=120)
    specialty = models.CharField(max_length=120, blank=True)

    def __str__(self):
        return self.name


class Patient(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active"
        LEFT = "left", "Left the practice"
        DECEASED = "deceased", "Deceased"

    clinic = models.ForeignKey(Clinic, on_delete=models.PROTECT, related_name="patients")
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    full_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, help_text="+2547...")
    email = models.EmailField(blank=True)
    allergies = EncryptedTextField(blank=True, default="")
    status = models.CharField(max_length=10, choices=Status, default=Status.ACTIVE)
    consent_recorded_at = models.DateTimeField(null=True, blank=True)  # Data Protection Act consent
    consent_recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        indexes = [models.Index(fields=["clinic", "full_name"])]

    def __str__(self):
        return self.full_name


class PatientEvent(models.Model):
    """Who changed a patient's status, when, and why (for example discharge)."""
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="events")
    to_status = models.CharField(max_length=10)
    reason = models.CharField(max_length=60)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    at = models.DateTimeField(auto_now_add=True)


class Appointment(models.Model):
    class Kind(models.TextChoices):
        FIRST = "first", "First visit (60 min)"
        FOLLOW_UP = "follow_up", "Follow-up (45 min)"

    class Status(models.TextChoices):
        BOOKED = "booked"
        CHECKED_IN = "checked_in"
        IN_SESSION = "in_session"
        COMPLETED = "completed"
        CANCELLED = "cancelled"
        NO_SHOW = "no_show"

    clinic = models.ForeignKey(Clinic, on_delete=models.PROTECT)
    doctor = models.ForeignKey(Doctor, on_delete=models.PROTECT, related_name="appointments")
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="appointments")
    kind = models.CharField(max_length=10, choices=Kind)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    status = models.CharField(max_length=12, choices=Status, default=Status.BOOKED)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        indexes = [models.Index(fields=["doctor", "starts_at"]), models.Index(fields=["clinic", "starts_at"]),
                   models.Index(fields=["patient", "status"]), models.Index(fields=["doctor", "patient"])]
        constraints = [models.CheckConstraint(condition=Q(ends_at__gt=F("starts_at")), name="appt_ends_after_start")]


class Waitlist(models.Model):
    """A patient asking to be told if a time opens up with a doctor on a given day."""
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="waitlist")
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE)
    day = models.DateField()
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["patient", "doctor", "day"], condition=Q(active=True), name="one_active_waitlist_entry")]


class SlotOffer(models.Model):
    """A freed time. The doctor decides whether to offer it to the next person in line; the patient then has a short window to accept."""
    class Status(models.TextChoices):
        AWAITING_DOCTOR = "awaiting_doctor"
        OFFERED = "offered"
        ACCEPTED = "accepted"
        DECLINED = "declined"
        LEFT_OPEN = "left_open"
        EXPIRED = "expired"

    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="offers")
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="offers")
    waitlist = models.ForeignKey(Waitlist, null=True, on_delete=models.SET_NULL)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    status = models.CharField(max_length=16, choices=Status, default=Status.AWAITING_DOCTOR)
    decide_by = models.DateTimeField()
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["doctor", "status"])]


class Reminder(models.Model):
    """Records that a reminder was sent, so a visit never gets the same reminder twice."""
    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="reminders")
    kind = models.CharField(max_length=12)  # day_before | two_hours
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["appointment", "kind"], name="one_reminder_per_kind")]


class SessionRecord(models.Model):
    """The clinical notes for one appointment. Text is encrypted; once signed it can never be saved again."""
    appointment = models.OneToOneField(Appointment, on_delete=models.PROTECT, related_name="record")
    notes_json = EncryptedTextField(default="{}")
    meds_json = EncryptedTextField(default="[]")
    followup = EncryptedTextField(blank=True, default="")
    weeks = models.CharField(max_length=10, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    signed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    def save(self, *args, **kwargs):
        if self.pk and SessionRecord.objects.filter(pk=self.pk, signed_at__isnull=False).exists():
            raise PermissionError("Signed notes cannot be changed. Add an addendum instead.")
        super().save(*args, **kwargs)

    @property
    def notes(self):
        return json.loads(self.notes_json or "{}")

    @property
    def meds(self):
        return json.loads(self.meds_json or "[]")


class Addendum(models.Model):
    record = models.ForeignKey(SessionRecord, on_delete=models.PROTECT, related_name="addenda")
    text = EncryptedTextField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)


class LoginCode(models.Model):
    """The 6-digit code emailed after a correct password. Only a hash is stored."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    code_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class AuditHead(models.Model):
    """One row that holds the hash of the latest audit entry; locking it keeps the chain in order."""
    last_hash = models.CharField(max_length=64)


class AuditLog(models.Model):
    """Who did what to which record, when, from where. Hash-chained so any edit or deletion shows up."""
    clinic = models.ForeignKey(Clinic, null=True, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=40)
    resource = models.CharField(max_length=60, blank=True)
    ip = models.CharField(max_length=45, blank=True)
    at = models.DateTimeField()
    prev_hash = models.CharField(max_length=64)
    hash = models.CharField(max_length=64, unique=True)

    class Meta:
        indexes = [models.Index(fields=["clinic", "at"])]

    def save(self, *args, **kwargs):
        if self.pk:
            raise PermissionError("Audit entries cannot be edited.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Audit entries cannot be deleted.")
