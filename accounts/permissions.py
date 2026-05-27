"""DRF permission classes — admin gate and self-or-admin gate."""
from rest_framework.permissions import BasePermission


class IsAdmin(BasePermission):
    message = 'Admin role required.'

    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and u.is_admin)


class IsSelfOrAdmin(BasePermission):
    """Object-level: admin can act on anyone; users only on their own row."""
    def has_object_permission(self, request, view, obj):
        u = request.user
        if not (u and u.is_authenticated):
            return False
        if u.is_admin:
            return True
        if obj.__class__.__name__ == 'User':
            return obj.pk == u.pk
        owner_id = getattr(obj, 'owner_id', None) or getattr(obj, 'user_id', None)
        return owner_id == u.pk
