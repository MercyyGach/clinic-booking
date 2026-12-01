"""
The one function every other app calls to write an audit entry. Kept
deliberately trivial - callers should never need to think about the
model's fields directly, just what happened.

request is optional so this works identically from a background job
(no request object) or a view (where we can capture an IP). Nothing here
ever logs a password, a full session token, or free-text clinical notes -
metadata should carry identifiers and short descriptions, not the
content itself (a "medical note modified" entry logs WHICH note and WHO,
not what the new text says - the note itself already has its own
updated_at for that).
"""
from .models import AuditLog


def _client_ip(request):
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def log_action(*, actor=None, username_attempted="", action, resource_type="", resource_id="", metadata=None, request=None):
    AuditLog.objects.create(
        user=actor if (actor is not None and getattr(actor, "is_authenticated", False)) else None,
        username_attempted=username_attempted,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id else "",
        metadata=metadata or {},
        ip_address=_client_ip(request),
    )
