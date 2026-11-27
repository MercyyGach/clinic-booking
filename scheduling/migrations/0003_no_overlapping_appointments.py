from django.db import migrations
from django.db.models import Q

ACTIVE = ("booked", "checked_in", "in_session")


def _constraint():
    from django.contrib.postgres.constraints import ExclusionConstraint
    from django.contrib.postgres.fields import RangeBoundary, RangeOperators

    from scheduling.pgfuncs import TsTzRange
    return ExclusionConstraint(
        name="no_overlapping_appointments",
        expressions=[("doctor", RangeOperators.EQUAL),
                     (TsTzRange("starts_at", "ends_at", RangeBoundary()), RangeOperators.OVERLAPS)],
        condition=Q(status__in=ACTIVE),
    )


def add(apps, schema_editor):
    """PostgreSQL itself refuses two active appointments for one doctor that overlap in time."""
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.add_constraint(apps.get_model("scheduling", "Appointment"), _constraint())


def remove(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.remove_constraint(apps.get_model("scheduling", "Appointment"), _constraint())


class Migration(migrations.Migration):
    dependencies = [("scheduling", "0002_initial")]
    operations = [migrations.RunPython(add, remove)]
