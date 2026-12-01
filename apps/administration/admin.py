from django.contrib import admin

from .models import FacilitySettings, Holiday


@admin.register(FacilitySettings)
class FacilitySettingsAdmin(admin.ModelAdmin):
    list_display = ("opening_time", "closing_time", "lunch_start", "lunch_end", "updated_at")

    def has_add_permission(self, request):
        # Singleton - block adding a second row once one exists (see the
        # model's own pk=1 enforcement; this just keeps the admin UI from
        # offering a misleading "Add" button).
        return not FacilitySettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Holiday)
class HolidayAdmin(admin.ModelAdmin):
    list_display = ("date", "name")
    ordering = ("date",)
