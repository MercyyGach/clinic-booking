"""
Models for hospital-wide operational settings - not tied to any single
doctor or department, so they don't belong in the doctors app. This is
what the appointment-slot engine reads in the next milestone: hospital
hours and lunch window here, doctor-specific hours in
apps.doctors.DoctorSchedule - availability is the intersection of both.
"""
import uuid

from django.core.exceptions import ValidationError
from django.db import models


class FacilitySettings(models.Model):
    """
    Singleton: exactly one row. Enforced by always saving to pk=1 rather
    than trusting admins not to create a second row - a second
    FacilitySettings row would make "what are our hours" an ambiguous
    query with no correct answer.
    """
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)

    opening_time = models.TimeField(default="07:00")
    closing_time = models.TimeField(default="19:00")
    lunch_start = models.TimeField(default="13:00")
    lunch_end = models.TimeField(default="14:00")

    # How many hours before an appointment a patient can self-cancel
    # without staff intervention (brief section 10). Added now rather
    # than in the cancellation milestone since it's a natural extension
    # of this same settings row, not new domain logic.
    cancellation_window_hours = models.PositiveIntegerField(default=24)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Facility settings"
        verbose_name_plural = "Facility settings"

    def clean(self):
        if self.opening_time >= self.closing_time:
            raise ValidationError("Opening time must be before closing time.")
        if not (self.opening_time <= self.lunch_start < self.lunch_end <= self.closing_time):
            raise ValidationError("Lunch period must fall entirely within working hours.")

    def save(self, *args, **kwargs):
        self.pk = 1
        self.full_clean()
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return f"Facility settings ({self.opening_time}–{self.closing_time})"


class Holiday(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    date = models.DateField(unique=True)
    name = models.CharField(max_length=120)

    class Meta:
        ordering = ["date"]

    def __str__(self):
        return f"{self.date} - {self.name}"
