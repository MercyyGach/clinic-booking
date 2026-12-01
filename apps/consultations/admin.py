from django.contrib import admin

from .models import Consultation, FirstVisitIntake, FollowUpNote, MedicationRecord


class MedicationInline(admin.TabularInline):
    model = MedicationRecord
    extra = 0


@admin.register(Consultation)
class ConsultationAdmin(admin.ModelAdmin):
    # Deliberately minimal - clinical detail (intake/follow-up text) is
    # NOT shown in this list, consistent with "admins don't automatically
    # get unrestricted access to clinical information" (brief section 17).
    # This exists mainly for troubleshooting record existence/timing, not
    # for reading notes.
    list_display = ("id", "appointment", "is_follow_up", "started_at", "ended_at")
    list_filter = ("is_follow_up",)
    inlines = [MedicationInline]

    def has_delete_permission(self, request, obj=None):
        return False
