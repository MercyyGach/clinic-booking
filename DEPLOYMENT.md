# Deployment Guide

This covers dev → staging → production, backup/disaster recovery, and
the checklist to run through before real patient data ever touches this
system. It assumes the reader has followed README.md to get the project
running locally first.

## Environments

**Development** - your machine. SQLite is not supported beyond the
quickest of checks (see below); use a local Postgres or a Neon dev
branch. Synthetic data only - never production patient data, per the
project's own rule.

**Staging** - a separate deployment, separate database, real-ish data
volumes, used to catch issues (migration problems, security header
regressions, Celery/Channels config drift) before they reach production.
Should mirror production's settings module (`config.settings.staging`)
and security posture as closely as possible.

**Production** - `config.settings.prod`. Real patient data. Every
relaxed flag from dev is tightened here (see `config/settings/prod.py`).

### Why SQLite isn't a supported target beyond local smoke tests

The double-booking guarantee is a Postgres `EXCLUDE USING gist`
constraint on `(doctor, time_range)`, requiring the `btree_gist`
extension. SQLite has no equivalent. Every migration involving
`Appointment` will simply fail against SQLite - this is intentional,
not an oversight, and is documented in Milestone 4's design notes.

## Required infrastructure

- **PostgreSQL 14+** with the `btree_gist` extension enabled
  (`CREATE EXTENSION IF NOT EXISTS btree_gist;` - the first migration
  does this automatically if the connecting role has permission; a
  managed Postgres provider may require enabling it via their console
  instead).
- **Redis** - used for two independent things: the Channels layer
  (real-time queue updates) and the Celery broker (notifications,
  reminders). A single Redis instance can serve both in a small
  deployment; split them if either becomes a bottleneck.
- **An ASGI server** (Daphne or Uvicorn) - `manage.py runserver` is
  dev-only. Channels requires a real ASGI server in staging/prod.
- **A Celery worker process**, separate from the web process, plus
  **Celery beat** for the scheduled appointment-reminder task
  (`config/celery.py` defines the schedule).

### Example systemd units (adapt paths/venv as needed)

```ini
# /etc/systemd/system/clinique-asgi.service
[Service]
WorkingDirectory=/opt/clinique
Environment=DJANGO_SETTINGS_MODULE=config.settings.prod
ExecStart=/opt/clinique/venv/bin/daphne -b 0.0.0.0 -p 8000 config.asgi:application
Restart=always

# /etc/systemd/system/clinique-celery-worker.service
[Service]
WorkingDirectory=/opt/clinique
Environment=DJANGO_SETTINGS_MODULE=config.settings.prod
ExecStart=/opt/clinique/venv/bin/celery -A config worker -l info
Restart=always

# /etc/systemd/system/clinique-celery-beat.service
[Service]
WorkingDirectory=/opt/clinique
Environment=DJANGO_SETTINGS_MODULE=config.settings.prod
ExecStart=/opt/clinique/venv/bin/celery -A config beat -l info
Restart=always
```

## Deployment steps (staging or production)

1. Provision Postgres, enable `btree_gist`, provision Redis.
2. Set every variable in `.env.example` with real values - especially
   `SECRET_KEY`, `MFA_ENCRYPTION_KEY` (generate with
   `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
   - **never** reuse `SECRET_KEY` for this), `DATABASE_URL`,
   `REDIS_URL`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` (full scheme,
   e.g. `https://hospital.example.co.ke`), and real SMTP credentials.
3. `python manage.py migrate` - review the migration list first; the
   `appointments` and `audit` apps both carry raw-SQL migrations
   (the exclusion constraint and the append-only trigger respectively)
   that are safe to re-run but worth reading before a production apply.
4. `python manage.py collectstatic`.
5. `python manage.py createsuperuser` once, to get the first admin
   account - every subsequent staff account should be created through
   the in-app "Add staff account" flow (Milestone 3), not the shell.
6. Start the ASGI server, Celery worker, and Celery beat as separate
   long-running processes (see systemd units above).
7. Confirm `python manage.py check --deploy` reports no issues.
8. Smoke-test the actual flows: register a test patient, verify email
   arrives, log in, book an appointment, confirm a doctor login is
   correctly forced through MFA setup.

## Backup and disaster recovery

**What needs backing up:** the Postgres database (everything - patient
records, audit logs, consultations). Nothing else is stateful; the
application and Redis (a cache/broker, not a source of truth) are not
part of the backup surface.

**Recommended approach:**
- Automated daily full backups plus continuous WAL archiving if your
  Postgres provider supports point-in-time recovery (Neon, RDS, and most
  managed providers do).
- Backups encrypted at rest and access-restricted - a backup is a full
  copy of every patient record in the system and must be treated with
  the same sensitivity as the live database.
- Periodic **restore drills** - an untested backup is not a backup.
  Quarterly is a reasonable minimum cadence for a system this sensitive.

**Recovery targets** (these are starting recommendations, not
regulatory requirements - confirm against your actual SLA/compliance
obligations):
- **RPO (Recovery Point Objective):** ≤ 15 minutes, achievable with
  WAL-based point-in-time recovery rather than daily-snapshot-only
  backups - a full day's appointments and clinical notes lost to a
  daily-only backup is not acceptable for a hospital system.
- **RTO (Recovery Time Objective):** ≤ 4 hours to restore service from
  a clean backup on new infrastructure - depends heavily on your
  hosting provider's restore tooling; test this number, don't assume it.

**What backups do NOT replace:** the append-only audit trigger
(Milestone 7). A backup restore does not need to "protect" audit
integrity retroactively - the trigger already guarantees no row was
ever altered or deleted in the live database in the first place.

## Kenya Data Protection Act - before going live with real patient data

Flagged throughout the build, consolidated here as a pre-launch
checklist. **None of this is legal advice** - confirm each item with
actual legal counsel before processing real patient data:

- [ ] Register as a Data Controller/Processor with the Office of the
      Data Protection Commissioner.
- [ ] Confirm data residency: check which region your chosen Postgres
      provider actually hosts in (see Milestone 1's Neon-vs-managed-
      Postgres decision - production should be on a provider with a
      confirmed Kenya/Africa region, or documented justification for
      cross-border transfer).
- [ ] Complete a Data Protection Impact Assessment before processing
      sensitive personal data (health data) at scale.
- [ ] Confirm the consent flow (Milestone 2's `consent_given` capture
      at patient registration) reflects your actual lawful basis for
      processing.
- [ ] Establish and document a data retention policy - how long
      records are kept, and the process for the patient-lifecycle
      statuses (`deceased`, `left_facility`) that this system already
      supports without ever auto-deleting a record.
- [ ] Establish a data breach response procedure - who is notified,
      within what timeframe, and how affected patients are informed.

## Security items still flagged for pre-production review

Collected from notes left throughout the build - none of these block
staging/testing, all of them should be resolved before real patient
data is processed:

- **MFA secret encryption key management** (`apps/accounts/crypto.py`):
  currently a single `MFA_ENCRYPTION_KEY` environment variable. Move to
  a proper secrets manager/KMS before production.
- **Rate limiting cache backend**: `django-ratelimit` currently uses
  Django's local-memory cache (fine for a single process). A multi-
  worker production deployment needs a shared cache (Redis) or limits
  won't be enforced consistently across workers.
- **CSP policy** (`config/middleware.py`): currently `'self'` +
  `'unsafe-inline'` for scripts/styles - loosen deliberately (CDN
  origins, nonces) only as the real frontend build requires it, never
  by default-allowing everything to make an error go away.
- **SMS provider**: `apps/notifications/providers.py`'s `ConsoleSMSProvider`
  only logs - swap in a real gateway (e.g. Africa's Talking) before SMS
  reminders are relied upon.
- **Break-glass clinical access**: there is currently no elevated-access
  path for admins to reach clinical records in an emergency (by design -
  see Milestone 6). If one is needed operationally, it must be its own
  audited, time-limited feature - not a quiet permissions change.
