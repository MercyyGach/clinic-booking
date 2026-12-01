"""
The actual append-only guarantee. A trigger function that raises on any
UPDATE or DELETE against audit_auditlog - enforced by Postgres itself,
so it holds even against a raw SQL statement, a bug in application code,
or a future developer who didn't know about this rule and wrote
AuditLog.objects.filter(...).delete() somewhere. INSERT is untouched;
that's the only operation this table should ever see.
"""
from django.db import migrations

CREATE_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION audit_log_prevent_modification()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'audit_auditlog is append-only: % is not permitted', TG_OP;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER audit_log_no_update
    BEFORE UPDATE ON audit_auditlog
    FOR EACH ROW EXECUTE FUNCTION audit_log_prevent_modification();

CREATE TRIGGER audit_log_no_delete
    BEFORE DELETE ON audit_auditlog
    FOR EACH ROW EXECUTE FUNCTION audit_log_prevent_modification();
"""

DROP_TRIGGER_SQL = """
DROP TRIGGER IF EXISTS audit_log_no_update ON audit_auditlog;
DROP TRIGGER IF EXISTS audit_log_no_delete ON audit_auditlog;
DROP FUNCTION IF EXISTS audit_log_prevent_modification();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_TRIGGER_SQL, reverse_sql=DROP_TRIGGER_SQL),
    ]
