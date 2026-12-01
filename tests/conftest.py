"""
Shared fixtures. Every fixture here builds real objects through the
actual models/services - no mocking of the database, because the whole
point of this project's test suite (concurrency, exclusion constraints,
authorization) only means anything against the real thing.
"""
import datetime

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.administration.models import FacilitySettings
from apps.appointments.models import AppointmentType
from apps.doctors.models import Department, Doctor, DoctorSchedule
from apps.patients.models import Patient


@pytest.fixture(autouse=True)
def _facility_settings(db):
    # Widened to nearly 24h so tests aren't at the mercy of what time the
    # test suite happens to run - lunch (13:00-14:00) is kept realistic
    # since test_booking_respects_lunch_break specifically exercises it.
    fs = FacilitySettings.load()
    fs.opening_time = datetime.time(0, 0)
    fs.closing_time = datetime.time(23, 59)
    fs.lunch_start = datetime.time(13, 0)
    fs.lunch_end = datetime.time(14, 0)
    fs.save()
    return fs


@pytest.fixture
def department(db):
    return Department.objects.create(name="Test Department")


@pytest.fixture
def make_doctor(db, department):
    def _make(username, hours=("00:00", "23:59"), application_status=None):
        from apps.doctors.models import Doctor as DoctorModel
        user = User.objects.create_user(username=username, password="x", role=User.Role.DOCTOR)
        doctor = Doctor.objects.create(
            user=user, department=department,
            # Approved by default - most tests exercise behavior OTHER
            # than the approval gate itself (booking, queue, consultations),
            # and shouldn't need to know that gate exists to pass. Tests
            # that specifically exercise the approval workflow pass
            # application_status=DoctorModel.ApplicationStatus.PENDING.
            application_status=application_status or DoctorModel.ApplicationStatus.APPROVED,
        )
        for wd in range(7):
            DoctorSchedule.objects.create(doctor=doctor, weekday=wd, start_time=hours[0], end_time=hours[1])
        return doctor
    return _make


@pytest.fixture
def make_patient(db):
    def _make(username):
        user = User.objects.create_user(username=username, password="x", role=User.Role.PATIENT)
        return Patient.objects.create(user=user)
    return _make


@pytest.fixture
def make_staff(db):
    def _make(username, role):
        return User.objects.create_user(username=username, password="x", role=role)
    return _make


@pytest.fixture
def first_visit_type(db):
    return AppointmentType.objects.create(
        name="First Consultation", category="first_visit", default_duration_minutes=60
    )


@pytest.fixture
def follow_up_type(db):
    return AppointmentType.objects.create(
        name="Follow-up", category="follow_up", default_duration_minutes=30
    )


@pytest.fixture
def next_business_datetime():
    """A real, bookable datetime: tomorrow at 10:00 local time. Use this
    for tests that only care about booking itself."""
    tomorrow = timezone.localdate() + datetime.timedelta(days=1)
    return timezone.make_aware(datetime.datetime.combine(tomorrow, datetime.time(10, 0)))


def avoid_lunch(dt, buffer_minutes=90):
    """
    Nudge a datetime past the 13:00-14:00 lunch window if IT OR AN
    APPOINTMENT STARTING AT IT (up to buffer_minutes long) would overlap
    lunch. Centralized here because "just check if the start time is in
    the window" isn't enough - a 60-minute appointment starting at 12:50
    still crosses into lunch at 13:00, and that bug bit three different
    tests before this got centralized instead of copy-pasted.

    Normalizes to localtime FIRST - .replace(hour=13) on a UTC-aware
    datetime sets 13:00 UTC, not 13:00 local, which silently produces the
    wrong answer everywhere Africa/Nairobi (UTC+3) differs from UTC. A
    caller passing timezone.now() directly (UTC) instead of
    timezone.localtime(timezone.now()) hit exactly this.
    """
    dt = timezone.localtime(dt)
    unsafe_start = dt.replace(hour=13, minute=0) - datetime.timedelta(minutes=buffer_minutes)
    lunch_end = dt.replace(hour=14, minute=0)
    if unsafe_start <= dt < lunch_end:
        return lunch_end + datetime.timedelta(minutes=5)
    return dt


@pytest.fixture
def today_bookable_datetime():
    """A bookable datetime later TODAY - check-in (queue_management) only
    allows checking in on the appointment's actual day, so any test that
    exercises check-in/call-next/session flow needs this, not
    next_business_datetime."""
    now = timezone.localtime()
    candidate = (now + datetime.timedelta(minutes=10)).replace(second=0, microsecond=0)
    return avoid_lunch(candidate)


@pytest.fixture
def far_future_bookable_datetime():
    """Deliberately 5 days out at a fixed, lunch-safe hour - for tests
    that need to be unambiguously OUTSIDE the cancellation window
    (default 24h) regardless of what time the suite happens to run."""
    target_date = timezone.localdate() + datetime.timedelta(days=5)
    return timezone.make_aware(datetime.datetime.combine(target_date, datetime.time(10, 0)))
