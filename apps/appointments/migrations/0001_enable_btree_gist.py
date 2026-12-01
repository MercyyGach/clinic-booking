"""
Enables the btree_gist PostgreSQL extension, which is required before the
ExclusionConstraint in 0002 can be created - without it, PostgreSQL has no
GiST operator class for comparing UUID equality (the "doctor" side of the
exclusion constraint), only for the range overlap side.

This migration only runs on PostgreSQL. It has no equivalent on SQLite,
which is exactly why this project doesn't support SQLite beyond throwaway
local checks - the double-booking guarantee simply doesn't exist without
this extension and the constraint that depends on it.
"""
from django.contrib.postgres.operations import BtreeGistExtension
from django.db import migrations


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        BtreeGistExtension(),
    ]
