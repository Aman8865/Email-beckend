from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group
from django.utils.translation import gettext_lazy as _

from .models import User

# Hide Django's built-in Group admin — not used in this app.
admin.site.unregister(Group)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    """Django admin form tailored to our custom user fields."""
    ordering = ('-created_at',)
    list_display = ('email', 'user_id', 'full_name', 'phone_number', 'role', 'is_active', 'is_staff', 'created_at')
    list_filter = ('role', 'is_active', 'is_staff', 'is_superuser')
    search_fields = ('email', 'user_id', 'full_name', 'phone_number')

    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        (_('Identifiers'), {'fields': ('user_id',)}),
        (_('Personal info'), {'fields': ('full_name', 'phone_number')}),
        (_('Role & status'), {'fields': ('role', 'is_active', 'is_staff', 'is_superuser')}),
        (_('Timestamps'), {'fields': ('last_login', 'created_at', 'updated_at')}),
    )
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('email', 'full_name', 'phone_number', 'password1', 'password2', 'role', 'is_staff', 'is_superuser'),
        }),
    )
    readonly_fields = ('user_id', 'created_at', 'updated_at', 'last_login')
