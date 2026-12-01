from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    # Read-only, full stop - no add/change/delete through the admin UI.
    # The database trigger (migration 0002) is the real enforcement; this
    # just keeps the admin from even offering buttons that would fail.
    list_display = ("created_at", "user", "username_attempted", "action", "resource_type", "resource_id", "ip_address")
    list_filter = ("action", "resource_type")
    search_fields = ("user__username", "username_attempted", "resource_id")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
