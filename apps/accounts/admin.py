from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    # Extends Django's built-in UserAdmin rather than replacing it, so we
    # keep the battle-tested password-change form and permission widgets,
    # and only add our own 'role' field on top.
    list_display = ("username", "email", "role", "is_active", "is_staff")
    list_filter = ("role", "is_active", "is_staff")
    fieldsets = UserAdmin.fieldsets + (("Role", {"fields": ("role", "mfa_enabled")}),)
