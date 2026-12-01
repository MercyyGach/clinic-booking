from django.contrib import admin

from .models import Patient


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    # Deliberately minimal columns - this is an operational admin list,
    # not a place to browse clinical detail (brief section 17: admins
    # don't get unrestricted access to clinical information by default).
    list_display = ("user", "status", "phone_number", "created_at")
    list_filter = ("status",)
    search_fields = ("user__username", "user__email", "phone_number")
