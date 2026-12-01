from django.contrib import admin

from .models import Appointment, AppointmentType


@admin.register(AppointmentType)
class AppointmentTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "default_duration_minutes", "is_active")


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ("id", "patient", "doctor", "appointment_type", "start_time", "status")
    list_filter = ("status", "doctor")
    date_hierarchy = "start_time"
    # Appointments are never deleted through the admin - cancellation is a
    # status change that preserves history (brief section 10).
    def has_delete_permission(self, request, obj=None):
        return False
