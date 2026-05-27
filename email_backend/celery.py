"""
Celery Configuration for Email Campaign Service.

Pattern adapted from RCS/rcs/celery.py — but app name is `email_backend`,
broker is dedicated Redis on port 6380 (RCS uses 6379).
"""
import os
from celery import Celery

# Default Django settings
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'email_backend.settings')

app = Celery('email_backend')

# Load CELERY_* config from Django settings
app.config_from_object('django.conf:settings', namespace='CELERY')

# Auto-discover tasks from installed Django apps (e.g. campaigns/tasks.py)
app.autodiscover_tasks()


@app.task(bind=True)
def debug_task(self):
    print(f'Request: {self.request!r}')
