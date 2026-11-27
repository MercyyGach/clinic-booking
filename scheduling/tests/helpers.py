import re
from datetime import datetime, timedelta

from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from scheduling.engine import TZ, VISIT_MINUTES
from scheduling.models import Appointment, Clinic, Doctor, Patient, SessionRecord, User

PW = "pw-Test-12345!"
FAST = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])


def future_day(n=3):
    d = datetime.now(TZ).date() + timedelta(days=n)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def at(day, h, m=0):
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def user(username, role, clinic, email=None, phone=None):
    u = User(username=username, role=role, clinic=clinic, email=email, phone=phone)
    u.set_password(PW)
    u.save()
    return u


def client_for(u):
    c = Client()
    c.force_login(u)
    return c


def post(c, url, body):
    return c.post(url, body, content_type="application/json")


def sign_in(c, identifier, password=PW):
    assert post(c, "/api/auth/login/", {"identifier": identifier, "password": password}).status_code == 200
    code = re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)
    return post(c, "/api/auth/verify/", {"code": code})


@FAST
class WorldTest(TestCase):
    """Two clinics. Clinic A: doctors Ann and Ben, patients Amina (has had a visit) and Brian (new). Clinic B: Ruth and Rita."""

    def setUp(self):
        cache.clear()
        mail.outbox.clear()
        self.A, self.B = Clinic.objects.create(name="A", slug="a"), Clinic.objects.create(name="B", slug="b")
        self.ann = Doctor.objects.create(clinic=self.A, name="Dr. Ann", user=user("ann", "doctor", self.A, "ann@t.test", "+254711000001"))
        self.ben = Doctor.objects.create(clinic=self.A, name="Dr. Ben", user=user("ben", "doctor", self.A, "ben@t.test"))
        self.ruth = Doctor.objects.create(clinic=self.B, name="Dr. Ruth", user=user("ruth", "doctor", self.B, "ruth@t.test"))
        self.amina = self.patient("amina", "Amina", self.A, "amina@t.test", "+254722000001")
        self.brian = self.patient("brian", "Brian", self.A, "brian@t.test", "+254722000002")
        self.rita = self.patient("rita", "Rita", self.B, "rita@t.test", "+254722000003")
        self.recep = user("recep", "receptionist", self.A, "recep@t.test")
        self.cadmin = user("cadmin", "clinic_admin", self.A, "cadmin@t.test")
        self.recep_b = user("recepb", "receptionist", self.B, "recepb@t.test")
        past = datetime.now(TZ) - timedelta(days=30)
        old = Appointment.objects.create(clinic=self.A, doctor=self.ann, patient=self.amina, kind="first", status="completed",
                                         starts_at=past, ends_at=past + timedelta(hours=1))
        SessionRecord.objects.create(appointment=old, notes_json='{"plan": "Old plan"}', meds_json="[]", started_at=past, signed_at=past)
        self.day = future_day()

    def patient(self, name, full, clinic, email, phone):
        return Patient.objects.create(clinic=clinic, user=user(name, "patient", clinic, email, phone), full_name=full, phone=phone, email=email)

    def appt(self, doctor, patient, h=9, m=0, kind="first", status="booked", day=None):
        s = at(day or self.day, h, m)
        return Appointment.objects.create(clinic=doctor.clinic, doctor=doctor, patient=patient, kind=kind, status=status,
                                          starts_at=s, ends_at=s + timedelta(minutes=VISIT_MINUTES[kind]))
