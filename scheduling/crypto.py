"""Field-level encryption for clinical text (on top of the database's own encryption at rest)."""
from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings
from django.db import models


def _fernet():
    # Several keys can be listed (newest first) so keys can be rotated without losing old notes.
    return MultiFernet([Fernet(k.strip()) for k in settings.FIELD_ENCRYPTION_KEYS])


class EncryptedTextField(models.TextField):
    def from_db_value(self, value, expression, connection):
        return None if value is None else _fernet().decrypt(value.encode()).decode()

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return None if value is None else _fernet().encrypt(str(value).encode()).decode()
