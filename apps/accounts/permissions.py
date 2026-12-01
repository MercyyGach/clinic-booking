"""
Role-based access control building blocks. Every later app's views import
from here rather than checking request.user.role inline - one place to
get the logic right, per the brief's "least-privilege access control" and
"authorization must be enforced on the server" requirements (section 17).

This module deliberately does NOT include object-level checks (e.g. "is
this doctor allowed to see THIS specific patient") - those depend on each
domain's own relationships and belong in that app (doctors, consultations)
once those models exist. This is role-level only: which roles may reach
a view at all.
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission


def role_required(*allowed_roles):
    """
    Decorator for function-based Django views.

    Usage:
        @role_required("doctor", "admin")
        def some_view(request):
            ...

    Denies with 403 rather than redirecting to login for an authenticated
    user with the wrong role - redirecting would leak that the URL exists
    and just needs a different account, which is its own small information
    disclosure.
    """
    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if request.user.role not in allowed_roles:
                raise PermissionDenied("You do not have access to this page.")
            return view_func(request, *args, **kwargs)
        return wrapped
    return decorator


class HasRole(BasePermission):
    """
    DRF permission class factory. Usage in a view:

        permission_classes = [HasRole.for_roles("doctor", "admin")]
    """
    allowed_roles = ()

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.role in self.allowed_roles
        )

    @classmethod
    def for_roles(cls, *roles):
        return type("HasRoleScoped", (cls,), {"allowed_roles": roles})
