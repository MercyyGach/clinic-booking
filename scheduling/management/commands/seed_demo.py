"""Creates fake clinics with doctors, patients, signed visit notes and bookings. FAKE DATA ONLY.

Six clinics, about 200 patients and a few hundred visits. Built with bulk inserts and one password hash, so it is quick even
on a remote database. Run with --reset to wipe everything and start again.
"""
import json
import random
from datetime import datetime, time, timedelta

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from scheduling.engine import TZ, VISIT_MINUTES
from scheduling.models import (Addendum, Appointment, AuditHead, AuditLog, Clinic, Doctor, Patient, PatientEvent, SessionRecord,
                               SlotOffer, User, Waitlist)

PASSWORD = "Demo-Pass-2026!"
GRID = 15

FIRST = ["Baraka", "Neema", "Kevin", "Faith", "Samuel", "Grace", "Hassan", "Lucy", "Peter", "Mary", "Daniel", "Esther", "Joseph", "Rebecca",
         "Michael", "Susan", "David", "Amina", "Brian", "Wanjiku", "Otieno", "Achieng", "Kamau", "Njeri", "Mwangi", "Wambui", "Kiprono", "Chebet",
         "Juma", "Fatuma", "Salim", "Zuhura", "Ali", "Halima", "Moses", "Ruth", "Eric", "Cynthia", "Dennis", "Naomi", "Victor", "Joyce", "Collins",
         "Mercy", "Brenda", "Felix", "Irene", "Tabitha", "Isaac", "Caroline", "Abdi", "Sharon", "George", "Purity", "Hillary", "Lilian", "Ibrahim",
         "Beatrice", "Stephen", "Monica", "Patrick", "Dorcas", "Nelson", "Judith", "Allan", "Agnes", "Ken", "Rose"]
LAST = ["Mwangi", "Wekesa", "Mutua", "Chebet", "Odhiambo", "Wairimu", "Juma", "Akinyi", "Kiprop", "Atieno", "Mutiso", "Naliaka", "Kipchoge",
        "Wanjiku", "Onyango", "Njoki", "Kimani", "Njeri", "Otieno", "Kamau", "Mohamed", "Barasa", "Cheruiyot", "Kariuki", "Ndungu", "Omondi",
        "Wafula", "Maina", "Korir", "Ochieng", "Karanja", "Lemayian", "Bakari", "Hassan", "Rotich", "Mburu", "Anyango", "Mugo", "Kibet",
        "Gitau", "Owino", "Simiyu", "Nyambura", "Langat", "Muriuki", "Abdalla", "Koech", "Waweru"]
ALLERGIES = ["None known"] * 6 + ["Penicillin (rash)", "Nickel", "Peanuts", "Sulfa drugs (rash)", "Dust mites", "Latex", "Ibuprofen (stomach upset)"]

# Each condition: the first-visit story, the follow-ups that follow it, and what was prescribed. (Notes use the same field names as the
# notes form: complaint, hpi, pmh, allergies, curmeds, family, exam, plan / changes, adherence, effects, exam, plan.)
CONDITIONS = {
    "cough": {
        "first": dict(complaint="Persistent dry cough for 3 weeks, worse at night. No fever.", hpi="Gradual onset, no weight loss, no night sweats. Non-smoker, no recent travel.",
                      pmh="Hypertension since 2019, well controlled. No diabetes.", curmeds="Amlodipine 5 mg once daily.", family="Father: hypertension. Mother: type 2 diabetes.",
                      exam="Chest clear on auscultation.", plan="Chest X-ray ordered. Trial of inhaled salbutamol as needed. Review in 2 weeks."),
        "follow": [dict(changes="Cough improved about 70%. Sleeping better. No new symptoms.", effects="Mild tremor after inhaler; tolerable.", exam="Chest clear. Peak flow improved from 380 to 450 L/min.",
                        plan="Continue inhaler for 2 more weeks then stop. Chest X-ray normal."),
                   dict(changes="Cough gone. Back to normal activity.", effects="None.", exam="Chest clear. Peak flow 470 L/min.", plan="Stop inhaler. Return if the cough comes back.")],
        "meds": [{"name": "Salbutamol inhaler", "dose": "100 mcg", "how": "Two puffs when needed"}, {"name": "Amlodipine", "dose": "5 mg", "how": "Once daily"}], "weeks": "2"},
    "headache": {
        "first": dict(complaint="Recurrent frontal headaches for 2 months, 2-3 per week.", hpi="No aura, no vomiting, no visual changes. Worse with stress and screen time.",
                      pmh="None. No chronic illness.", curmeds="None.", family="Mother has migraine.", exam="Neurological exam normal. Fundoscopy normal.",
                      plan="Headache diary. Paracetamol 1 g as needed. Reduce screen time. Review in 4 weeks."),
        "follow": [dict(changes="Headaches reduced from 2-3 to 1 per week. Tolerating screen breaks.", effects="None.", exam="Neuro exam normal.",
                        plan="Continue diary. Review in 6 weeks. Consider prophylaxis if no further improvement."),
                   dict(changes="About one mild headache a fortnight now.", effects="None.", exam="Neuro exam normal.", plan="Keep up the routine. Discharge to GP if it stays settled.")],
        "meds": [{"name": "Paracetamol", "dose": "1 g", "how": "Up to 3 times a day as needed"}], "weeks": "4"},
    "dermatitis": {
        "first": dict(complaint="Itchy rash on both forearms for 10 days.", hpi="Started after changing laundry detergent. No fever, no joint pain.", pmh="Eczema as a child.",
                      curmeds="None.", family="Brother has asthma.", exam="Erythematous papules on both forearms. No vesicles. No secondary infection.",
                      plan="Switch to fragrance-free detergent. Hydrocortisone 1% cream twice daily for 7 days. Review if not improved."),
        "follow": [dict(changes="Rash much less itchy. Fading.", effects="None.", exam="Residual mild erythema on forearms. No new lesions.", plan="Stop cream after 3 more days. Continue fragrance-free products.")],
        "meds": [{"name": "Hydrocortisone 1% cream", "dose": "Thin layer", "how": "Twice daily for 7 days"}], "weeks": "2"},
    "hypertension": {
        "first": dict(complaint="Chest tightness on exertion; blood pressure found to be raised.", hpi="Two months of occasional pressure in the chest when climbing stairs. No fainting.",
                      pmh="No previous diagnosis. Never had a blood pressure check.", curmeds="None.", family="Father had a stroke at 63.", exam="Heart sounds normal, no murmur. Chest clear.",
                      plan="Start amlodipine. Salt reduction. ECG and baseline bloods ordered. Home BP readings. Review in 4 weeks.", bp=True),
        "follow": [dict(changes="Chest tightness no longer happening. Home readings mostly 130s over 80s.", effects="Mild ankle swelling in the evenings.", exam="Heart sounds normal. Mild ankle swelling.", plan="Continue the same dose. ECG normal. Review in 6 weeks.", bp=True),
                   dict(changes="Feels well. Walking daily.", effects="Ankle swelling settled.", exam="No swelling. Heart sounds normal.", plan="Continue treatment. Repeat bloods at next visit.", bp=True)],
        "meds": [{"name": "Amlodipine", "dose": "5 mg", "how": "Once daily"}], "weeks": "4"},
    "diabetes": {
        "first": dict(complaint="Diabetes check; sugar control above target.", hpi="Known type 2 diabetes. Recent fasting readings 9-11 mmol/L. More thirsty than usual.",
                      pmh="Type 2 diabetes for 4 years.", curmeds="Metformin 500 mg once daily.", family="Mother: type 2 diabetes.", exam="Feet: pulses present, sensation intact. No ulcers.",
                      plan="Increase metformin to twice daily with food. Diet advice. HbA1c and kidney tests ordered. Review in 6 weeks."),
        "follow": [dict(changes="Fasting readings now 7-8 mmol/L. Less thirsty.", effects="Mild stomach upset in the first week, settled.", exam="Weight down 2 kg. Feet normal.", plan="Continue metformin. HbA1c 7.9%. Review in 12 weeks."),
                   dict(changes="Readings steady, no symptoms.", effects="None.", exam="Feet normal. Weight stable.", plan="Continue. Eye check referral.")],
        "meds": [{"name": "Metformin", "dose": "500 mg", "how": "Twice daily with food"}], "weeks": "6"},
    "asthma": {
        "first": dict(complaint="Wheeze and night cough, worse in the cold season.", hpi="Several months of symptoms, needing a reliever about 3 times a week.", pmh="Hay fever.",
                      curmeds="None.", family="Mother has asthma.", exam="Mild wheeze on breathing out. Peak flow 360 L/min.",
                      plan="Start a low-dose preventer inhaler and a reliever. Inhaler technique shown. Review in 4 weeks."),
        "follow": [dict(changes="Night cough gone. Reliever used once a week.", effects="Slight hoarseness.", exam="Chest clear. Peak flow 440 L/min.", plan="Continue preventer. Rinse mouth after use. Review in 8 weeks.")],
        "meds": [{"name": "Beclometasone inhaler", "dose": "100 mcg", "how": "Two puffs twice daily"}, {"name": "Salbutamol inhaler", "dose": "100 mcg", "how": "Two puffs when needed"}], "weeks": "4"},
    "back_pain": {
        "first": dict(complaint="Lower back pain for 3 weeks after lifting.", hpi="Dull ache, worse bending forward. No leg weakness, no numbness, no bladder problems.", pmh="None.",
                      curmeds="None.", family="Nothing relevant.", exam="Tender over lower back muscles. Straight leg raise normal. Power and reflexes normal.",
                      plan="Stay active, avoid heavy lifting for 2 weeks. Short course of anti-inflammatory with food. Back exercises. Review in 2 weeks."),
        "follow": [dict(changes="Pain much better, about 2 out of 10.", effects="None.", exam="Movement almost full. No tenderness.", plan="Stop the tablets. Continue exercises. Return if pain comes back.")],
        "meds": [{"name": "Diclofenac", "dose": "50 mg", "how": "Twice daily with food for 5 days"}], "weeks": "2"},
    "gastritis": {
        "first": dict(complaint="Burning upper stomach pain after meals for a month.", hpi="Worse with spicy food and on an empty stomach. No vomiting blood, no black stools.", pmh="None.",
                      curmeds="Occasional ibuprofen for headaches.", family="Father: stomach ulcer.", exam="Mild tenderness in the upper abdomen. No lumps.",
                      plan="Stop ibuprofen. Omeprazole for 4 weeks. Smaller, regular meals. Test for H. pylori. Review in 4 weeks."),
        "follow": [dict(changes="Pain mostly gone. Eating normally.", effects="None.", exam="Abdomen soft, no tenderness.", plan="Finish the course. H. pylori negative. Avoid anti-inflammatories.")],
        "meds": [{"name": "Omeprazole", "dose": "20 mg", "how": "Once daily before breakfast"}], "weeks": "4"},
    "malaria": {
        "first": dict(complaint="Fever and chills for 3 days with headache and body aches.", hpi="Recently travelled to a lowland area. Poor appetite, no vomiting, no diarrhoea.", pmh="None.",
                      curmeds="None.", family="Nothing relevant.", exam="Temperature raised. Mild pallor. Abdomen soft.", plan="Malaria rapid test positive. Artemether-lumefantrine 3-day course. Fluids, rest. Review in 1 week.", temp=True),
        "follow": [dict(changes="Fever gone since day 2. Energy returning.", effects="None.", exam="Afebrile. No pallor.", plan="Completed treatment. Repeat test negative. Use a net when travelling.")],
        "meds": [{"name": "Artemether-lumefantrine", "dose": "80/480 mg", "how": "Twice daily for 3 days with food"}], "weeks": "1"},
    "ear": {
        "first": dict(complaint="Ear pain and fever for 2 days (child).", hpi="Tugging at the right ear, irritable at night. Recent cold. Eating less.", pmh="Two ear infections last year.",
                      curmeds="None.", family="Nothing relevant.", exam="Right eardrum red and bulging. Left ear normal. Throat mildly red.",
                      plan="Amoxicillin for 5 days. Paracetamol syrup for pain. Review in 2 weeks to check the ear.", temp=True),
        "follow": [dict(changes="Pain and fever gone. Sleeping well.", effects="None.", exam="Eardrum normal colour, no bulge.", plan="Infection cleared. Return if it recurs.")],
        "meds": [{"name": "Amoxicillin", "dose": "250 mg", "how": "Three times a day for 5 days"}, {"name": "Paracetamol syrup", "dose": "5 ml", "how": "When needed, up to 4 times a day"}], "weeks": "2"},
    "antenatal": {
        "first": dict(complaint="Booking visit, about 12 weeks pregnant.", hpi="Planned pregnancy. Mild morning sickness. No bleeding, no pain.", pmh="One previous normal delivery.", curmeds="Folic acid.",
                      family="Nothing relevant.", exam="Abdomen soft. Fundal height not yet palpable. Heartbeat heard.", plan="Bloods, urine test and scan ordered. Continue folic acid, add iron. Review in 4 weeks.", bp=True),
        "follow": [dict(changes="Sickness settled. Feeling well.", effects="None.", exam="Fundal height matches dates. Heartbeat normal.", plan="Scan normal. Bloods normal. Next check in 4 weeks.", bp=True)],
        "meds": [{"name": "Folic acid", "dose": "5 mg", "how": "Once daily"}, {"name": "Ferrous sulphate", "dose": "200 mg", "how": "Once daily"}], "weeks": "4"},
    "knee": {
        "first": dict(complaint="Right knee pain for 6 months, worse on stairs.", hpi="Stiff in the morning for about 20 minutes. No locking, no giving way, no injury.", pmh="Overweight.",
                      curmeds="None.", family="Mother had knee replacement.", exam="Mild swelling, crepitus on movement. Ligaments stable.", plan="Weight loss advice, strengthening exercises, topical anti-inflammatory gel. X-ray ordered. Review in 6 weeks."),
        "follow": [dict(changes="Pain better with exercises, 4 out of 10 on stairs.", effects="None.", exam="Less swelling. Movement improved.", plan="X-ray shows mild wear. Continue exercises. Physiotherapy referral.")],
        "meds": [{"name": "Diclofenac gel", "dose": "1%", "how": "Rub on twice daily"}], "weeks": "6"},
}
BY_SPECIALTY = {"Child health": ["ear", "asthma", "cough", "dermatitis"], "Paediatrics": ["ear", "asthma", "cough", "dermatitis"], "Women's health": ["antenatal", "hypertension", "headache"],
                "Dermatology": ["dermatitis"], "Orthopaedics": ["back_pain", "knee"], "Cardiology": ["hypertension"], "Internal medicine": ["diabetes", "hypertension", "gastritis"]}
GENERAL = ["cough", "headache", "hypertension", "diabetes", "asthma", "back_pain", "gastritis", "malaria", "dermatitis", "knee"]
ADDENDA = ["Dose clarified with the patient: to be taken after food.", "Result received after the visit: normal. Patient informed by phone.", "Correction: weight recorded as 71 kg, not 17 kg."]

# name, slug, opens, closes, lunch start, lunch end, doctors (handle, name, specialty), patients to generate
CLINICS = [
    ("Lakeview Family Clinic", "lakeview", "07:00", "19:00", "13:00", "14:00",
     [("wanjiru", "Dr. Wanjiru Kamau", "General practice"), ("omar", "Dr. Omar Hassan", "Child health"), ("achieng", "Dr. Achieng Otieno", "Women's health"),
      ("mwende", "Dr. Grace Mwende", "General practice"), ("kamau", "Dr. Peter Kamau", "Paediatrics"), ("waweru", "Dr. Mary Waweru", "Dermatology")], 22),
    ("Riverside Clinic", "riverside", "07:00", "19:00", "13:00", "14:00",
     [("ruth", "Dr. Ruth Nyaga", "General practice"), ("kiptoo", "Dr. Samuel Kiptoo", "Internal medicine"), ("njeri", "Dr. Faith Njeri", "Paediatrics")], 26),
    ("Coastline Medical Centre", "coastline", "08:00", "18:00", "13:00", "14:00",
     [("salim", "Dr. Salim Bakari", "General practice"), ("zuhura", "Dr. Zuhura Mohamed", "Women's health"), ("hamisi", "Dr. Hamisi Mwinyi", "Internal medicine"),
      ("amani", "Dr. Amani Katana", "Child health")], 34),
    ("Highlands Health Centre", "highlands", "08:00", "17:00", "12:30", "13:30",
     [("kiprotich", "Dr. John Kiprotich", "General practice"), ("jepchirchir", "Dr. Mercy Jepchirchir", "Paediatrics"), ("kibet", "Dr. Daniel Kibet", "Orthopaedics")], 30),
    ("Savannah Family Clinic", "savannah", "07:30", "18:30", "13:00", "14:00",
     [("naserian", "Dr. Naserian Lemayian", "General practice"), ("mutiso", "Dr. Paul Mutiso", "Dermatology"), ("wafula", "Dr. Esther Wafula", "Cardiology")], 28),
    ("Mount Kenya Wellness Centre", "mtkenya", "08:00", "17:30", "13:00", "14:00",
     [("gathoni", "Dr. Lucy Gathoni", "General practice"), ("mugambi", "Dr. Kevin Mugambi", "Internal medicine"), ("wanjohi", "Dr. Alice Wanjohi", "Women's health")], 24),
]
# the original demo logins keep working
FIXED = {"lakeview": {"reception": ("reception.lakeview", "reception@demo.test", "+254700100150"), "admin": ("admin.lakeview", "clinicadmin@demo.test", "+254700100151")},
         "riverside": {"reception": ("reception.riverside", "reception.riverside@demo.test", None), "admin": ("admin.riverside", "admin.riverside@demo.test", None)}}
FIXED_DOCTOR = {"wanjiru": ("wanjiru@demo.test", "+254700100100"), "omar": ("omar@demo.test", "+254700100101"), "achieng": ("achieng@demo.test", "+254700100102"),
                "mwende": ("drmwende@demo.test", "+254700200100"), "kamau": ("drkamau@demo.test", "+254700200101"), "waweru": ("drwaweru@demo.test", "+254700200102"),
                "ruth": ("ruth@demo.test", "+254700100199")}
# patients the earlier demo had; Joseph..David are seen by the three newer Lakeview doctors with full notes
FIXED_PATIENTS = {"lakeview": [("Amina Njeri", "amina@demo.test", "+254700200001", True), ("Brian Otieno", "brian@demo.test", "+254700200002", False),
                               ("Joseph Kipchoge", "joseph@demo.test", "+254712000001", True), ("Rebecca Wanjiku", "rebecca@demo.test", "+254712000002", True),
                               ("Michael Onyango", "michael@demo.test", "+254712000003", True), ("Susan Njoki", "susan@demo.test", "+254712000004", True),
                               ("David Kimani", "david@demo.test", "+254712000005", True)],
                  "riverside": [("Riverside Patient", "river@demo.test", "+254700200003", False)]}
FEATURED_DOCS, FEATURED_PATS = ("mwende", "kamau", "waweru"), ("joseph", "rebecca", "michael", "susan", "david")


def at(day, h, m):
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def weekday_on_or_before(day):
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def vitals(rng, cond):
    sys_, dia = (rng.randint(132, 152), rng.randint(84, 96)) if cond.get("bp") else (rng.randint(108, 126), rng.randint(68, 80))
    temp = rng.choice([38.2, 38.6, 39.0]) if cond.get("temp") else rng.choice([36.5, 36.7, 36.9])
    return f"BP {sys_}/{dia}, pulse {rng.randint(66, 92)}, temp {temp} C, SpO2 {rng.randint(96, 99)}%."


def bulk(model, objs):
    if not objs:
        return objs
    model.objects.bulk_create(objs, batch_size=400)
    if objs[0].pk is None:
        raise CommandError("This database can't return ids from bulk inserts (SQLite older than 3.35). Update SQLite or use PostgreSQL.")
    return objs


class Slots:
    """Hands out times that never overlap for one doctor, and never touch the clinic's lunch break or closing time."""

    def __init__(self, rng):
        self.rng, self.taken = rng, {}

    def reserve(self, doc, start, end):
        self.taken.setdefault(doc, []).append((start, end))

    def pick(self, doc, clinic, day, kind, min_start=None, fixed=None):
        length = timedelta(minutes=VISIT_MINUTES[kind])
        opens, closes = time.fromisoformat(clinic["opens"]), time.fromisoformat(clinic["closes"])
        ls, le = time.fromisoformat(clinic["lunch_s"]), time.fromisoformat(clinic["lunch_e"])
        lunch = (at(day, ls.hour, ls.minute), at(day, le.hour, le.minute))
        close = at(day, closes.hour, closes.minute)
        start, options = at(day, opens.hour, opens.minute), []
        while start + length <= close:
            end = start + length
            clash = any(start < b and a < end for a, b in self.taken.get(doc, [])) or (start < lunch[1] and lunch[0] < end)
            if not clash and (min_start is None or start > min_start):
                options.append(start)
            start += timedelta(minutes=GRID)
        if not options:
            return None
        s = self.rng.choice(options)
        self.reserve(doc, s, s + length)
        return s, s + length


class Command(BaseCommand):
    help = "Create fake demo clinics, doctors, patients, signed notes and bookings."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Wipe every clinic, user and record first, then re-seed from scratch.")

    def handle(self, *args, **opts):
        if opts["reset"]:
            with transaction.atomic():
                for m in (AuditLog, AuditHead, Addendum, SessionRecord, SlotOffer, Waitlist, Appointment, PatientEvent, Patient, Doctor):
                    m.objects.all().delete()
                User.objects.filter(Q(email__endswith="@demo.test") | Q(clinic__isnull=False)).delete()
                Clinic.objects.all().delete()
            self.stdout.write(self.style.WARNING("Wiped existing data."))
        if Clinic.objects.filter(slug="lakeview").exists():
            return self.stdout.write("Demo data already exists. Run with --reset to rebuild.")
        with transaction.atomic():
            summary = self.build()
        self.report(summary)

    # ------------------------------------------------------------------
    def build(self):
        rng, now = random.Random(2026), timezone.now()
        today = now.astimezone(TZ).date()
        pw = make_password(PASSWORD)            # hashed once; every account shares it
        slots, phone_n, used_names = Slots(rng), [712100000], set()

        def new_phone():
            phone_n[0] += 1
            return f"+254{phone_n[0]}"

        def user(username, email, phone, role, clinic):
            return User(username=username, email=email, phone=phone or new_phone(), role=role, clinic=clinic, password=pw)

        clinics = {}
        for name, slug, o, c, ls, le, *_ in CLINICS:
            clinics[slug] = Clinic.objects.create(name=name, slug=slug, opens=o, closes=c, lunch_starts=ls, lunch_ends=le)
        meta = {slug: dict(opens=c.opens, closes=c.closes, lunch_s=c.lunch_starts, lunch_e=c.lunch_ends) for slug, c in clinics.items()}

        # ---- accounts for staff and doctors
        users, doc_specs = [], []
        for name, slug, *_rest in CLINICS:
            clinic, docs = clinics[slug], _rest[4]
            for handle, dname, spec in docs:
                email, phone = FIXED_DOCTOR.get(handle, (f"{handle}@demo.test", None))
                u = user(f"dr.{handle}", email, phone, "doctor", clinic)
                users.append(u)
                doc_specs.append((slug, handle, dname, spec, u))
            r, a = FIXED.get(slug, {"reception": (f"reception.{slug}", f"reception.{slug}@demo.test", None), "admin": (f"admin.{slug}", f"admin.{slug}@demo.test", None)}).values()
            users += [user(r[0], r[1], r[2], "receptionist", clinic), user(a[0], a[1], a[2], "clinic_admin", clinic)]
        sup = User(username="superadmin", email="superadmin@demo.test", phone=new_phone(), role="superadmin", password=pw, is_staff=True, is_superuser=True)
        users.append(sup)

        # ---- patients: fixed demo ones first, then generated
        pat_specs = []   # (slug, full_name, email, phone, history flag)
        for name, slug, *_rest in CLINICS:
            for full, email, phone, hist in FIXED_PATIENTS.get(slug, []):
                used_names.add(full)
                pat_specs.append((slug, full, email, phone, hist))
            made, goal = 0, _rest[5]
            while made < goal:
                full = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
                if full in used_names:
                    continue
                used_names.add(full)
                made += 1
                email = f"{full.lower().replace(' ', '.')}.{slug[:3]}{made}@demo.test"
                pat_specs.append((slug, full, email, None, rng.random() < 0.72))
        pat_users = [user(email.split("@")[0].replace(".", "_"), email, phone, "patient", clinics[slug]) for slug, full, email, phone, _ in pat_specs]
        bulk(User, users + pat_users)

        doctors = bulk(Doctor, [Doctor(clinic=clinics[s], user=u, name=n, specialty=sp) for s, h, n, sp, u in doc_specs])
        by_clinic_docs, handle_doc = {}, {}
        for (s, h, *_), d in zip(doc_specs, doctors):
            by_clinic_docs.setdefault(s, []).append(d)
            handle_doc[h] = d
        patients, state = [], {}
        for (slug, full, email, phone, hist), u in zip(pat_specs, pat_users):
            allergy = rng.choice(ALLERGIES)
            p = Patient(clinic=clinics[slug], user=u, full_name=full, phone=u.phone, email=email, allergies=allergy,
                        consent_recorded_at=now - timedelta(days=rng.randint(30, 400)))
            patients.append(p)
        bulk(Patient, patients)
        for (slug, full, email, phone, hist), p in zip(pat_specs, patients):
            state[p.pk] = dict(slug=slug, hist=hist, done=0, patient=p)

        # ---- featured demo data: the three newer Lakeview doctors each saw five patients (a first visit and a follow-up, fully written up)
        appts, records, plan = [], [], []          # plan: (appointment, notes, meds, weeks) filled in as we go
        featured_conds = ["cough", "headache", "dermatitis"]
        feat_pats = [p for p in patients if p.email.split("@")[0] in FEATURED_PATS]
        base_past = today - timedelta(days=21)

        def add_visit(doc, patient, kind, status, s, e, cond_key=None, visit_no=0, weeks=None):
            a = Appointment(clinic=patient.clinic, doctor=doc, patient=patient, kind=kind, status=status, starts_at=s, ends_at=e)
            appts.append(a)
            if status == "completed" and cond_key:
                c = CONDITIONS[cond_key]
                if kind == "first":
                    notes = dict(c["first"]); notes.pop("bp", None); notes.pop("temp", None)
                    notes["allergies"] = patient.allergies
                    notes["exam"] = c["first"]["exam"] + " " + vitals(rng, c["first"])
                else:
                    f = c["follow"][min(visit_no - 1, len(c["follow"]) - 1)]
                    notes = {k: v for k, v in f.items() if k not in ("bp", "temp")}
                    notes["adherence"] = rng.choice(["Yes, as prescribed"] * 4 + ["Missing some doses"])
                    notes["exam"] = f["exam"] + (" " + vitals(rng, f) if f.get("bp") or f.get("temp") else "")
                plan.append((a, notes, c["meds"], weeks or c["weeks"], doc))
            return a

        for di, dh in enumerate(FEATURED_DOCS):
            doc = handle_doc[dh]
            for pi, pat in enumerate(feat_pats):
                ck = featured_conds[(di + pi) % 3]
                s1 = at(base_past + timedelta(days=pi + di), 9, 0)
                e1 = s1 + timedelta(minutes=VISIT_MINUTES["first"])
                slots.reserve(doc, s1, e1)
                add_visit(doc, pat, "first", "completed", s1, e1, ck, 0, "2")
                s2 = at(base_past + timedelta(days=14 + pi + di), 9, 0)
                e2 = s2 + timedelta(minutes=VISIT_MINUTES["follow_up"])
                slots.reserve(doc, s2, e2)
                add_visit(doc, pat, "follow_up", "completed", s2, e2, ck, 1, "4")
                state[pat.pk]["done"] += 2
        future = [(9, 0), (9, 45), (10, 30), (14, 0), (14, 45)]
        nxt = [today + timedelta(days=i) for i in range(1, 4) if (today + timedelta(days=i)).weekday() < 5][:2]
        for day in nxt:
            for di, dh in enumerate(FEATURED_DOCS):
                for pi, (h, m) in enumerate(future):
                    pat, doc = feat_pats[(di + pi) % len(feat_pats)], handle_doc[dh]
                    s = at(day, h, m)
                    e = s + timedelta(minutes=VISIT_MINUTES["follow_up"])
                    slots.reserve(doc, s, e)
                    add_visit(doc, pat, "follow_up", "booked", s, e)

        # ---- generated history: 1 to 4 signed visits per returning patient, then bookings
        left_marked = {}
        for p in patients:
            st = state[p.pk]
            if p.email.split("@")[0] in FEATURED_PATS or not st["hist"]:
                continue
            slug, docs = st["slug"], by_clinic_docs[st["slug"]]
            doc = handle_doc["wanjiru"] if p.email == "amina@demo.test" else rng.choice(docs)
            pool = BY_SPECIALTY.get(doc.specialty, GENERAL) if rng.random() < 0.8 else GENERAL
            ck, n_visits = rng.choice(pool), rng.choice([1, 2, 2, 3, 3, 4])
            gap = rng.choice([14, 21, 28, 42])
            first_day = weekday_on_or_before(today - timedelta(days=rng.randint(30 + gap * (n_visits - 1), 190)))
            for v in range(n_visits):
                day = weekday_on_or_before(first_day + timedelta(days=v * gap + rng.randint(-2, 2)))
                if day >= today:
                    break
                kind = "first" if v == 0 else "follow_up"
                d2 = doc if (v == 0 or rng.random() < 0.85) else rng.choice(docs)
                got = slots.pick(d2, meta[slug], day, kind)
                if not got:
                    continue
                status = "completed" if (v == 0 or rng.random() < 0.9) else rng.choice(["no_show", "cancelled"])
                add_visit(d2, p, kind, status, got[0], got[1], ck, v)
                if status == "completed":
                    st["done"] += 1
            if st["done"] == 0:
                st["hist"] = False
        # a couple of patients per bigger clinic have left the practice (no future bookings for them)
        for slug in ("lakeview", "riverside", "coastline", "highlands"):
            pool = [p for p in patients if state[p.pk]["slug"] == slug and state[p.pk]["done"] and p.email.split("@")[0] not in FEATURED_PATS and p.email not in ("amina@demo.test",)]
            left_marked[slug] = rng.sample(pool, min(2, len(pool)))
        left_ids = {p.pk for ps in left_marked.values() for p in ps}

        # ---- upcoming bookings: every doctor has a busy board for the next three weeks
        n_up = {}      # nobody gets more than 3 upcoming visits
        for slug, docs in by_clinic_docs.items():
            roster = [p for p in patients if state[p.pk]["slug"] == slug and p.pk not in left_ids and p.email != "brian@demo.test" and p.email != "river@demo.test"]
            for offset in range(0, 21):
                day = today + timedelta(days=offset)
                if day.weekday() >= 5:
                    continue
                busy_today = set(a.patient_id for a in appts if a.starts_at.astimezone(TZ).date() == day and a.status in ("booked", "checked_in"))
                for doc in docs:
                    for _ in range(rng.randint(1, 4) if offset < 10 else rng.randint(0, 2)):
                        cands = [p for p in roster if p.pk not in busy_today and n_up.get(p.pk, 0) < 3]
                        if not cands:
                            break
                        p = rng.choice(cands)
                        kind = "follow_up" if state[p.pk]["done"] else "first"
                        got = slots.pick(doc, meta[slug], day, kind, min_start=(now + timedelta(minutes=30)) if offset == 0 else None)
                        if not got:
                            continue
                        busy_today.add(p.pk)
                        n_up[p.pk] = n_up.get(p.pk, 0) + 1
                        a = add_visit(doc, p, kind, "booked", got[0], got[1])
                        if offset == 0 and rng.random() < 0.35 and got[0] < now + timedelta(hours=3):
                            a.status = "checked_in"

        # ---- save everything
        bulk(Appointment, appts)
        recs = []
        for a, notes, meds, weeks, doc in plan:
            recs.append(SessionRecord(appointment=a, notes_json=json.dumps(notes), meds_json=json.dumps(meds), weeks=weeks,
                                      started_at=a.starts_at, signed_at=a.ends_at, signed_by=doc.user))
        bulk(SessionRecord, recs)
        bulk(Addendum, [Addendum(record=r, text=rng.choice(ADDENDA), author=r.signed_by) for r in rng.sample(recs, max(3, len(recs) // 40))])
        events = []
        for ps in left_marked.values():
            for p in ps:
                p.status = "left"
                events.append(PatientEvent(patient=p, to_status="left", reason="Left the practice", by=None))
        Patient.objects.bulk_update([p for ps in left_marked.values() for p in ps], ["status"])
        bulk(PatientEvent, events)
        return dict(clinics=clinics, docs=by_clinic_docs, patients=len(patients), appts=len(appts), records=len(recs), pat_specs=pat_specs)

    # ------------------------------------------------------------------
    def report(self, s):
        w = self.stdout.write
        w(self.style.SUCCESS(f"Fake demo data created: {len(s['clinics'])} clinics, {sum(len(d) for d in s['docs'].values())} doctors, "
                             f"{s['patients']} patients, {s['appts']} visits ({s['records']} with signed notes). Every account's password is: {PASSWORD}"))
        w("")
        w("Sign in with the email or username (sign-in codes print in this console):")
        w("  Doctor (Lakeview):  dr.wanjiru   |  Follow-up patient: amina@demo.test   |  First-visit patient: brian@demo.test")
        w("  Front desk: reception@demo.test   |  Clinic admin: clinicadmin@demo.test   |  All-clinics overview: superadmin@demo.test")
        w("")
        for slug, clinic in s["clinics"].items():
            w(f"  {clinic.name}  ({clinic.opens[:5]}-{clinic.closes[:5]})")
            w("     doctors: " + ", ".join(f"dr.{d.user.username.split('.')[1]}" for d in s["docs"][slug]))
            fixed = FIXED.get(slug)
            w("     front desk: " + (fixed["reception"][1] if fixed else f"reception.{slug}@demo.test") + "   admin: " + (fixed["admin"][1] if fixed else f"admin.{slug}@demo.test"))
            ex = [e for sl, n, e, ph, h in s["pat_specs"] if sl == slug][:2]
            w("     patients like: " + ", ".join(ex))
