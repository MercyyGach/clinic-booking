from django.contrib import admin

from .models import Department, Doctor, DoctorLeave, DoctorSchedule, Specialty


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name",)
    search_fields = ("name",)


@admin.register(Specialty)
class SpecialtyAdmin(admin.ModelAdmin):
    list_display = ("name",)
    search_fields = ("name",)


class DoctorScheduleInline(admin.TabularInline):
    model = DoctorSchedule
    extra = 1


class DoctorLeaveInline(admin.TabularInline):
    model = DoctorLeave
    extra = 0


@admin.register(Doctor)
class DoctorAdmin(admin.ModelAdmin):
    list_display = ("user", "department", "is_accepting_patients")
    list_filter = ("department", "is_accepting_patients", "specialties")
    search_fields = ("user__username", "user__email", "user__first_name", "user__last_name")
    inlines = [DoctorScheduleInline, DoctorLeaveInline]
