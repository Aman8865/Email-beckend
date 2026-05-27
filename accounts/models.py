import uuid

from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import PermissionsMixin
from django.db import models

from .managers import UserManager


class UserRole(models.TextChoices):
    ADMIN = 'admin', 'Admin'
    USER  = 'user',  'User'


class User(AbstractBaseUser, PermissionsMixin):
    """Custom user — email is the login identifier.

    Two identifiers:
      - `id` : auto-increment integer PK used internally (FKs, admin, JWT subject).
      - `user_id` : opaque UUID4 surfaced in APIs / external integrations.
    """
    # `id` stays as Django's BigAutoField primary key (implicit).
    user_id       = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    email         = models.EmailField(unique=True)
    full_name     = models.CharField(max_length=150)
    phone_number  = models.CharField(max_length=20, unique=True)
    role          = models.CharField(max_length=10, choices=UserRole.choices, default=UserRole.USER)
    is_active     = models.BooleanField(default=True)
    is_staff      = models.BooleanField(default=False)
    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['full_name', 'phone_number']

    objects = UserManager()

    class Meta:
        db_table = 'auth_user'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.full_name} <{self.email}>'

    @property
    def is_admin(self):
        return self.role == UserRole.ADMIN or self.is_superuser
