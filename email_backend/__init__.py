"""Django project package for email_backend_service"""
from .celery import app as celery_app

__all__ = ('celery_app',)
