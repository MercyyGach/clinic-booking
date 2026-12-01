"""
Models for the doctors app: reference data (Department, Specialty), the
Doctor profile, and doctor-specific scheduling (DoctorSchedule,
DoctorLeave).

Doctor stays separate from User for the same reason Patient does (see
apps.patients.models) - department/specialty/bio only ever apply to
doctors, not to receptionists or admins who share the same User model.
"""
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Department(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Specialty(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120, unique=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "Specialties"

    def __str__(self):
        return self.name


class Doctor(models.Model):
    class ApplicationStatus(models.TextChoices):
        PENDING = "pending", "Pending review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="doctor_profile",
    )
    department = models.ForeignKey(
        Department, on_delete=models.PROTECT, related_name="doctors"
    )
    specialties = models.ManyToManyField(Specialty, blank=True, related_name="doctors")

    bio = models.TextField(blank=True)

    # Doctor self-registration: anyone can submit an application, but it
    # carries no access at all until a superadmin approves it (see
    # apps.doctors.permissions.is_approved_doctor, which every clinical
    # and queue action checks). Verifying an email only proves the
    # applicant controls that inbox - it says nothing about whether
    # they're actually a doctor, which is why this is a SEPARATE gate
    # from User.is_active, not folded into it.
    application_status = models.CharField(
        max_length=20, choices=ApplicationStatus.choices, default=ApplicationStatus.PENDING
    )
    medical_registration_number = models.CharField(max_length=100, blank=True)
    qualifications = models.TextField(blank=True)
    years_of_experience = models.PositiveIntegerField(null=True, blank=True)

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="doctor_applications_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=255, blank=True)

    # Lets an admin temporarily hide a doctor from booking (e.g. long-term
    # leave) without touching their account or historical appointments.
    is_accepting_patients = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Dr. {self.user.get_full_name() or self.user.username} ({self.department})"


class DoctorSchedule(models.Model):
    """
    One row per recurring working block, e.g. "Monday 08:00-12:00". A
    doctor with a split shift (morning + afternoon) gets two rows for the
    same weekday rather than one row with a gap - keeps the slot-generation
    logic in the appointments milestone simple (just union the blocks).
    """
    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="schedules")
    weekday = models.IntegerField(choices=Weekday.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=models.Q(start_time__lt=models.F("end_time")),
                name="doctor_schedule_start_before_end",
            )
        ]
        ordering = ["weekday", "start_time"]

    def __str__(self):
        return f"{self.doctor} - {self.get_weekday_display()} {self.start_time}-{self.end_time}"


class DoctorLeave(models.Model):
    """
    A date range the doctor is unavailable - approved leave, training,
    conferences, etc. Deliberately date-level, not datetime-level: leave
    is granted for whole days in this system, matching how it's actually
    requested and approved in practice.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="leave_periods")
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=models.Q(start_date__lte=models.F("end_date")),
                name="doctor_leave_start_before_end",
            )
        ]
        ordering = ["start_date"]

    def __str__(self):
        return f"{self.doctor} unavailable {self.start_date} to {self.end_date}"
