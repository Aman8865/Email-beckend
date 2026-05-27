"""
Custom user manager — `create_user` / `create_superuser` for email-based login.
Django's built-in UserManager assumes a `username` field; ours uses `email`.
"""
from django.contrib.auth.base_user import BaseUserManager


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, full_name, phone_number, password, **extra_fields):
        if not email:
            raise ValueError('Email is required')
        if not full_name:
            raise ValueError('Full name is required')
        if not phone_number:
            raise ValueError('Phone number is required')
        email = self.normalize_email(email).lower()
        user = self.model(
            email=email,
            full_name=full_name.strip(),
            phone_number=str(phone_number).strip(),
            **extra_fields,
        )
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, full_name, phone_number, password=None, **extra_fields):
        extra_fields.setdefault('role', 'user')
        extra_fields.setdefault('is_staff', False)
        extra_fields.setdefault('is_superuser', False)
        return self._create_user(email, full_name, phone_number, password, **extra_fields)

    def create_superuser(self, email, full_name, phone_number, password=None, **extra_fields):
        extra_fields.setdefault('role', 'admin')
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        if extra_fields.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')
        return self._create_user(email, full_name, phone_number, password, **extra_fields)
