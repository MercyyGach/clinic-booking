"""
The append-only audit log guarantee (brief section 18: "audit logs should
be protected from unauthorized modification"). This is enforced by a
Postgres trigger, not application code - so this test deliberately tries
to break it via raw SQL AND the ORM's own .delete(), not just the "nice"
path.
"""
import pytest
from django.db import DatabaseError, connection, transaction

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import log_action


@pytest.mark.django_db
def test_audit_log_cannot_be_updated_via_raw_sql():
    user = User.objects.create_user(username="audit_sql_user", password="x", role=User.Role.PATIENT)
    log_action(actor=user, action="test_action", resource_type="test", resource_id="1")
    entry = AuditLog.objects.get(action="test_action")

    # transaction.atomic() creates a savepoint here - when the trigger
    # raises and we catch it, Django rolls back to that savepoint rather
    # than needing a manual connection.rollback(), which isn't legal
    # inside the outer atomic block pytest-django already wraps this test in.
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("UPDATE audit_auditlog SET action = 'tampered' WHERE id = %s", [str(entry.id)])

    entry.refresh_from_db()
    assert entry.action == "test_action"


@pytest.mark.django_db
def test_audit_log_cannot_be_deleted_via_orm():
    user = User.objects.create_user(username="audit_orm_user", password="x", role=User.Role.PATIENT)
    log_action(actor=user, action="test_delete", resource_type="test", resource_id="1")
    entry = AuditLog.objects.get(action="test_delete")

    with pytest.raises(DatabaseError):
        with transaction.atomic():
            AuditLog.objects.filter(pk=entry.pk).delete()

    assert AuditLog.objects.filter(pk=entry.pk).exists()


@pytest.mark.django_db
def test_failed_login_logs_username_without_creating_a_user_record():
    from django.test import Client
    c = Client()
    c.post("/login/", {"username": "someone_who_doesnt_exist", "password": "wrong"})

    entry = AuditLog.objects.filter(action="login_failed", username_attempted="someone_who_doesnt_exist").first()
    assert entry is not None
    assert entry.user is None
