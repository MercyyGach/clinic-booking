"""Creates two fake clinics with doctors, patients and bookings. FAKE DATA ONLY."""
import json
from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from scheduling.engine import TZ, VISIT_MINUTES
from scheduling.models import Appointment, AuditLog, Clinic, Doctor, Patient, SessionRecord, User

PASSWORD = "Demo-Pass-2026!"
PATTERN = {0: [(9, 0, "first"), (10, 30, "follow_up"), (15, 0, "follow_up")],
           1: [(8, 15, "first"), (11, 0, "follow_up"), (16, 0, "first")],
           2: [(9, 45, "follow_up"), (14, 15, "first"), (17, 0, "follow_up")]}
NAMES = ["Baraka Mwangi", "Neema Wekesa", "Kevin Mutua", "Faith Chebet", "Samuel Odhiambo", "Grace Wairimu", "Hassan Juma",
         "Lucy Akinyi", "Peter Kiprop", "Mary Atieno", "Daniel Mutiso", "Esther Naliaka"]
HISTORY = [("Chest tightness on exertion; blood pressure raised.", [{"name": "Amlodipine", "dose": "5 mg", "how": "Once daily"}], "4"),
           ("Recurring headaches, no warning signs.", [{"name": "Paracetamol", "dose": "1 g", "how": "When needed, up to 4 a day"}], "2"),
           ("Diabetes check; sugar control above target.", [{"name": "Metformin", "dose": "500 mg", "how": "Twice daily with food"}], "6")]

# --- New demo doctors, patients, and fully-filled notes for the extra data ---
NEW_DOCTORS = [
    ("dr.mwende", "Dr. Grace Mwende", "General practice"),
    ("dr.kamau", "Dr. Peter Kamau", "Paediatrics"),
    ("dr.waweru", "Dr. Mary Waweru", "Dermatology"),
]
NEW_PATIENTS = [
    ("Joseph Kipchoge", "joseph@demo.test", "+254712000001"),
    ("Rebecca Wanjiku", "rebecca@demo.test", "+254712000002"),
    ("Michael Onyango", "michael@demo.test", "+254712000003"),
    ("Susan Njoki", "susan@demo.test", "+254712000004"),
    ("David Kimani", "david@demo.test", "+254712000005"),
]

FIRST_VISIT_NOTES = [
    {
        "complaint": "Persistent dry cough for 3 weeks, worse at night. No fever.",
        "history": "Gradual onset, no weight loss, no night sweats. Non-smoker, no recent travel.",
        "past_conditions": "Hypertension since 2019, well controlled. No diabetes.",
        "allergies": "Penicillin — rash.",
        "current_medicines": "Amlodipine 5 mg once daily.",
        "family_history": "Father: hypertension. Mother: type 2 diabetes.",
        "examination": "Chest clear on auscultation. BP 138/86, pulse 78, temp 36.8 C, SpO2 98%.",
        "plan": "Chest X-ray ordered. Trial of inhaled salbutamol as needed. Review in 2 weeks.",
    },
    {
        "complaint": "Recurrent frontal headaches for 2 months, 2-3 per week.",
        "history": "No aura, no vomiting, no visual changes. Worse with stress and screen time.",
        "past_conditions": "None. No chronic illness.",
        "allergies": "None known.",
        "current_medicines": "None.",
        "family_history": "Mother has migraine.",
        "examination": "Neurological exam normal. BP 118/76. Fundoscopy normal.",
        "plan": "Headache diary. Paracetamol 1 g as needed. Reduce screen time. Review in 4 weeks.",
    },
    {
        "complaint": "Itchy rash on both forearms for 10 days.",
        "history": "Started after changing laundry detergent. No fever, no joint pain.",
        "past_conditions": "Eczema as a child.",
        "allergies": "Nickel.",
        "current_medicines": "None.",
        "family_history": "Brother has asthma.",
        "examination": "Erythematous papules on both forearms. No vesicles. No secondary infection.",
        "plan": "Switch to fragrance-free detergent. Hydrocortisone 1% cream twice daily for 7 days. Review if not improved.",
    },
]
FOLLOW_UP_NOTES = [
    {
        "what_changed": "Cough improved about 70%. Sleeping better. No new symptoms.",
        "taking_meds": "Yes — salbutamol inhaler used as prescribed.",
        "side_effects": "Mild tremor after inhaler; tolerable.",
        "targeted_exam": "Chest clear. Peak flow improved from 380 to 450 L/min.",
        "plan": "Continue inhaler for 2 more weeks then stop. Chest X-ray normal.",
    },
    {
        "what_changed": "Headaches reduced from 2-3 to 1 per week. Tolerating screen breaks.",
        "taking_meds": "Yes — paracetamol as needed.",
        "side_effects": "None.",
        "targeted_exam": "Neuro exam normal. BP 118/74.",
        "plan": "Continue diary. Review in 6 weeks. Consider prophylaxis if no further improvement.",
    },
    {
        "what_changed": "Rash much less itchy. Fading.",
        "taking_meds": "Yes — hydrocortisone twice daily.",
        "side_effects": "None.",
        "targeted_exam": "Residual mild erythema on forearms. No new lesions.",
        "plan": "Stop cream after 3 more days. Continue fragrance-free products. Discharge to GP.",
    },
]
NEW_MEDS = [
    [{"name": "Salbutamol inhaler", "dose": "100 mcg", "how": "Two puffs when needed"},
     {"name": "Amlodipine", "dose": "5 mg", "how": "Once daily"}],
    [{"name": "Paracetamol", "dose": "1 g", "how": "Up to 3 times a day as needed"}],
    [{"name": "Hydrocortisone 1% cream", "dose": "Thin layer", "how": "Twice daily for 7 days"}],
]


def mk_user(username, email, phone, role, clinic):
    u = User(username=username, email=email, phone=phone, role=role, clinic=clinic)
    u.set_password(PASSWORD)
    u.save()
    return u


def at(day, h, m):
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


class Command(BaseCommand):
    help = "Create fake demo clinics, doctors, patients and bookings."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true",
                            help="Wipe existing demo data first, then re-seed from scratch.")

    def handle(self, *args, **opts):
        if opts["reset"]:
            with transaction.atomic():
                AuditLog.objects.all().delete()
                SessionRecord.objects.all().delete()
                Appointment.objects.all().delete()
                Patient.objects.all().delete()
                Doctor.objects.all().delete()
                User.objects.filter(email__endswith="@demo.test").delete()
                Clinic.objects.all().delete()
            self.stdout.write(self.style.WARNING("Wiped existing demo data."))

        if Clinic.objects.filter(slug="lakeview").exists():
            return self.stdout.write("Demo data already exists. Run with --reset to rebuild.")

        now, today = timezone.now(), timezone.now().astimezone(TZ).date()
        lake = Clinic.objects.create(name="Lakeview Family Clinic", slug="lakeview")
        river = Clinic.objects.create(name="Riverside Clinic", slug="riverside")
        docs = []
        for i, (name, spec, handle) in enumerate([("Dr. Wanjiru Kamau", "General practice", "wanjiru"), ("Dr. Omar Hassan", "Child health", "omar"),
                                                  ("Dr. Achieng Otieno", "Women's health", "achieng")]):
            u = mk_user(f"dr.{handle}", f"{handle}@demo.test", f"+2547001001{i:02d}", "doctor", lake)
            docs.append(Doctor.objects.create(clinic=lake, user=u, name=name, specialty=spec))
        rdoc = Doctor.objects.create(clinic=river, name="Dr. Ruth Nyaga", specialty="General practice",
                                     user=mk_user("dr.ruth", "ruth@demo.test", "+254700100199", "doctor", river))
        mk_user("reception.lakeview", "reception@demo.test", "+254700100150", "receptionist", lake)
        mk_user("admin.lakeview", "clinicadmin@demo.test", "+254700100151", "clinic_admin", lake)

        def patient(name, email, phone, clinic, returning, doc, n=0):
            u = mk_user(email.split("@")[0].replace(".", "_"), email, phone, "patient", clinic)
            p = Patient.objects.create(clinic=clinic, user=u, full_name=name, phone=phone, email=email,
                                       allergies="None known" if returning else "", consent_recorded_at=now)
            if returning:
                summary, meds, weeks = HISTORY[n % 3]
                a = Appointment.objects.create(clinic=clinic, doctor=doc, patient=p, kind="first", status="completed",
                                               starts_at=at(today - timedelta(days=28), 9, 0), ends_at=at(today - timedelta(days=28), 10, 0))
                SessionRecord.objects.create(appointment=a, notes_json=json.dumps({"plan": summary}), meds_json=json.dumps(meds),
                                             weeks=weeks, started_at=a.starts_at, signed_at=a.ends_at)
            return p

        amina = patient("Amina Njeri", "amina@demo.test", "+254700200001", lake, True, docs[0])
        brian = patient("Brian Otieno", "brian@demo.test", "+254700200002", lake, False, docs[0])
        patient("Riverside Patient", "river@demo.test", "+254700200003", river, False, rdoc)
        crowd = [patient(n, f"p{i}@demo.test", f"+25470030{i:04d}", lake, i % 2 == 0, docs[i % 3], i) for i, n in enumerate(NAMES)]

        k = 0
        for offset in range(1, 16):
            day = today + timedelta(days=offset)
            if day.weekday() >= 5:
                continue
            for di, items in PATTERN.items():
                for h, m, kind in items:
                    s = at(day, h, m) + timedelta(minutes=(offset % 3) * 15)
                    Appointment.objects.create(clinic=lake, doctor=docs[di], patient=crowd[k % len(crowd)], kind=kind, starts_at=s,
                                               ends_at=s + timedelta(minutes=VISIT_MINUTES[kind]))
                    k += 1

        # --- New doctors, patients, and fully-filled past + upcoming visits ---
        new_docs = []
        for i, (handle, name, spec) in enumerate(NEW_DOCTORS):
            u = mk_user(handle, f"{handle.replace('.', '')}@demo.test", f"+2547002001{i:02d}", "doctor", lake)
            new_docs.append(Doctor.objects.create(clinic=lake, user=u, name=name, specialty=spec))

        new_pats = []
        for i, (name, email, phone) in enumerate(NEW_PATIENTS):
            u = mk_user(email.split("@")[0], email, phone, "patient", lake)
            p = Patient.objects.create(clinic=lake, user=u, full_name=name, phone=phone, email=email,
                                       allergies="Penicillin (rash)" if i % 2 == 0 else "None known",
                                       consent_recorded_at=now)
            new_pats.append(p)

        base_past = today - timedelta(days=21)
        for di, doc in enumerate(new_docs):
            for pi, pat in enumerate(new_pats):
                note_i = (di + pi) % len(FIRST_VISIT_NOTES)
                # Past first visit (~3 weeks ago)
                first_start = at(base_past + timedelta(days=pi + di), 9, 0)
                a1 = Appointment.objects.create(clinic=lake, doctor=doc, patient=pat, kind="first", status="completed",
                                                starts_at=first_start,
                                                ends_at=first_start + timedelta(minutes=VISIT_MINUTES["first"]))
                SessionRecord.objects.create(appointment=a1,
                                             notes_json=json.dumps(FIRST_VISIT_NOTES[note_i]),
                                             meds_json=json.dumps(NEW_MEDS[note_i]),
                                             weeks="2",
                                             started_at=a1.starts_at,
                                             signed_at=a1.ends_at)
                # Past follow-up (~1 week ago)
                fu_start = at(base_past + timedelta(days=14 + pi + di), 9, 0)
                a2 = Appointment.objects.create(clinic=lake, doctor=doc, patient=pat, kind="follow_up", status="completed",
                                                starts_at=fu_start,
                                                ends_at=fu_start + timedelta(minutes=VISIT_MINUTES["follow_up"]))
                SessionRecord.objects.create(appointment=a2,
                                             notes_json=json.dumps(FOLLOW_UP_NOTES[note_i]),
                                             meds_json=json.dumps(NEW_MEDS[note_i]),
                                             weeks="4",
                                             started_at=a2.starts_at,
                                             signed_at=a2.ends_at)

        # Two session blocks per day for the next 2 weekdays: morning (3) + afternoon (2)
        FUTURE_SLOTS = [(9, 0), (9, 45), (10, 30), (14, 0), (14, 45)]
        for offset in range(1, 3):
            day = today + timedelta(days=offset)
            if day.weekday() >= 5:
                continue
            for di, doc in enumerate(new_docs):
                for pi, (h, m) in enumerate(FUTURE_SLOTS):
                    pat = new_pats[(di + pi) % len(new_pats)]
                    s = at(day, h, m)
                    Appointment.objects.create(clinic=lake, doctor=doc, patient=pat, kind="follow_up",
                                               starts_at=s,
                                               ends_at=s + timedelta(minutes=VISIT_MINUTES["follow_up"]))

        self.stdout.write(self.style.SUCCESS("Fake demo data created. Every account's password is: " + PASSWORD))
        self.stdout.write("Doctor: dr.wanjiru (or wanjiru@demo.test)   Follow-up patient: amina@demo.test   First-visit patient: brian@demo.test")
        self.stdout.write("Front desk: reception@demo.test   Clinic admin (adds team, sees reports): clinicadmin@demo.test")
        self.stdout.write("Other clinic (isolation check): dr.ruth, river@demo.test.  Sign-in codes print in this console.")
        self.stdout.write("")
        self.stdout.write("New doctors (all password " + PASSWORD + "):")
        for handle, name, spec in NEW_DOCTORS:
            self.stdout.write(f"  {handle}  ({name}, {spec})")
        self.stdout.write("New patients (all password " + PASSWORD + "):")
        for name, email, phone in NEW_PATIENTS:
            self.stdout.write(f"  {email}  ({name})")