# Clinique: booking, dashboards, doctor patient records and PDF reports, front desk, clinic admin, waitlist

Multi-clinic appointment scheduling for Kenyan clinics. Python/Django, PostgreSQL, ORM only (no raw SQL in the app).
**Use fake data only until hosting and legal questions are settled.**

## Quick start on Windows (Command Prompt)
    tar -xf clinic_booking.zip
    cd clinic_booking
    python -m venv .venv
    .venv\Scripts\activate
    pip install -r requirements.txt
    copy .env.example .env          (then open .env in Notepad and fill it in; see below)
    python manage.py migrate
    python manage.py seed_demo
    python manage.py runserver
Needs Python 3.12 or newer. In `.env` set `DJANGO_DEBUG=1`, and `DATABASE_URL` to your Neon **direct** connection string
(leave it empty to use a local SQLite file, which works for a quick look but does not include the no-double-booking rule).
Sign-in codes appear in the Command Prompt window that is running the server.

## Try it
    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    export DJANGO_DEBUG=1
    # optional: use PostgreSQL / Neon (fake data only; use Neon's DIRECT connection string)
    # export DATABASE_URL="postgresql://USER:PASS@HOST/DB?sslmode=require"
    python manage.py migrate
    python manage.py seed_demo
    python manage.py runserver
Open http://127.0.0.1:8000. **Sign-in codes are printed in the terminal running the server** until real email is configured.
All demo passwords: `Demo-Pass-2026!`

Every screen shows **Clinique — <the clinic you belong to>** at the top, and every role opens on a dashboard of cards.
`seed_demo` now creates six clinics (Lakeview, Riverside, Coastline, Highlands, Savannah, Mount Kenya), 22 doctors, ~170 patients
and ~800 visits (about 290 with signed notes). Each clinic has `reception.<slug>@demo.test`, `admin.<slug>@demo.test` and
doctors `dr.<handle>`; `python manage.py seed_demo --reset` wipes and rebuilds. The seed prints every login when it finishes.

| Who | Sign in with | Sees |
|---|---|---|
| Doctor | `dr.wanjiru`, `wanjiru@demo.test` or `+254700100100` | Dashboard, Visits, My patients (search + filters + full history), Reports (PDF) |
| Follow-up patient | `amina@demo.test` or `0700 200 001` | booking page, 45-minute visits |
| New patient | `brian@demo.test` | booking page, 60-minute visits |
| Front desk | `reception@demo.test` | /staff/: today's board, check-in, cancel, book for patients, register patients |
| Clinic admin | `clinicadmin@demo.test` | everything front desk has, plus Team and Reports |
| Other clinics | `dr.ruth`, `river@demo.test`, `dr.salim`, `dr.kiprotich`, ... | only their own clinic (isolation check) |
| Superadmin | `superadmin@demo.test` | counts per clinic, never patient notes |

## Tests
    DJANGO_DEBUG=1 python manage.py test            # 107 tests; run once on SQLite and once with DATABASE_URL on PostgreSQL
The database-level no-overlap rule is only tested (and only exists) on PostgreSQL.

## Doctor tools
- **My patients**: every patient you have seen or booked (not only today's), with search (name, phone, email), filters (status,
  upcoming / none, seen before / not yet, last seen) and sorting. Click one for details, medicines and every visit's full notes.
- **View full patient history** on any visit opens the same complete history without leaving the visit.
- **Reports**: PDF for one patient or all of your patients (summary list or full records). Downloads are audit-logged.
- Doctors still only reach their own patients; asking for anyone else's returns "not found".

## Speed
One request now loads the doctor's first screen; sessions no longer write to the database on every click (the 15-minute idle
sign-out still works); doctor/clinic cards use a fixed number of queries; indexes added (migration 0006); pages are compressed;
polling pauses while the tab is hidden. On a remote database (Neon) the biggest remaining cost is the network round trip: host
the app in the same region as the database and keep `DATABASE_URL` on the direct or pooled string you already use.

## Security built in
- Sign-in: email / username / phone + password (Argon2), then a 6-digit emailed code (10 minutes, 5 tries, single use, stored hashed).
- Lock for 15 minutes after 5 wrong passwords; same message for wrong password and unknown account; per-address rate limit.
- Signed out after 15 minutes of inactivity (timer renewed at most once a minute); secure cookies and HTTPS enforcement when DEBUG is off.
- The doctor is always the signed-in person, never a request parameter. A doctor reaches only their own patients; patients only their own bookings; clinics cannot see each other.
- Clinical text (notes, medicines, follow-up, addenda, allergies) is encrypted in the database (`FIELD_ENCRYPTION_KEYS`).
- Signed notes cannot be saved again; corrections are addenda. Discharge records who, when, and why.
- Audit log of sign-ins, record views and clinical actions, hash-chained (`audit.verify_chain()` detects edits and deletions).
- PostgreSQL itself refuses overlapping appointments for one doctor (migration 0003).
- Staff register patients with a recorded consent (who, when). Patients and staff choose their own password from an emailed
  single-use link (3 days); staff never see or set it.
- Front desk and clinic admin screens return counts, names, phones and times only: never notes, medicines or allergies.
  Only the clinic admin can add team members or see reports.
- Waitlist: a cancelled time is held 15 minutes for the doctor to offer it to the next person in line (or leave it open);
  the patient then has 30 minutes to accept. If nobody answers in time it returns to everyone. A freed time is only offered
  to someone whose visit length fits.

## SMS and reminders (Africa's Talking)
1. Create an account at https://account.africastalking.com/ (email signup), then create a Team and an App. The app's name is your `AT_USERNAME`.
2. In the app: Settings, then API Key, create a key. For testing use the **sandbox** app: `AT_USERNAME=sandbox` with the sandbox key.
3. For live sending you need an approved sender name (SMS, then Alphanumerics). Ask Africa's Talking support to register one and
   ask them how appointment reminders and codes should be routed, because some Safaricom customers block promotional messages.
4. Put the values in your environment (see `.env.example`): `AT_USERNAME`, `AT_API_KEY`, `AT_SENDER_ID`.
5. Check it: `python manage.py sms_test 0712345678`. It says whether Africa's Talking accepted the message.
6. Reminders: schedule `python manage.py send_reminders` every 10 minutes, for example with cron:
   `*/10 * * * * cd /path/to/clinic_booking && python manage.py send_reminders`
   Each visit gets one reminder the day before (only if it was booked more than 26 hours ahead) and one 2 hours before,
   by email and SMS, never twice, never for cancelled visits or discharged patients.

Where messages go: sign-in codes and activation links go to email, and fall back to SMS only if the person has no email.
Booking, cancellation, offer and reminder messages go by email and SMS. SMS never contains notes or diagnoses, only the
clinic, doctor and time. A failed SMS never blocks a booking, code or cancellation. Each SMS costs money, so decide who pays per clinic.

## Before real patient data (not done yet)
- Production: set `DJANGO_SECRET_KEY`, `FIELD_ENCRYPTION_KEYS`, real email settings, `DJANGO_ALLOWED_HOSTS`; back up the encryption keys separately from the database.
- Database role for the app should have INSERT/SELECT only on the audit table (no UPDATE/DELETE), so tampering is blocked as well as detected.
- Behind a proxy, the client address comes from the proxy header; configure it so audit IPs and rate limits are correct. Use a shared cache (not per-process memory) for rate limits.
- Row-level security per clinic in PostgreSQL (clinic separation is currently enforced in application code and tested).
- Hosting location and Data Protection Act obligations: lawyer to confirm. Neon has no Africa region.

## Next
"Forgot password" and "resend invitation" (an activation link
can only be sent when staff register someone, so there is no recovery path yet), break-glass access with a visible reason,
per-doctor working hours and leave, superadmin screens to onboard clinics (today: `python manage.py shell`).
