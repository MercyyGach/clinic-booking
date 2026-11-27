from django.contrib.postgres.operations import BtreeGistExtension
from django.db import migrations


class Migration(migrations.Migration):
    """Lets PostgreSQL compare 'same doctor' and 'overlapping time' in one constraint.
    Does nothing on SQLite."""
    dependencies = []
    operations = [BtreeGistExtension()]
