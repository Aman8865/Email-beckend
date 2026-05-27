import os
from pathlib import Path
import environ
from datetime import timedelta

BASE_DIR = Path(__file__).resolve().parent.parent

# Initialize environment variables
env = environ.Env()
env_file_path = os.path.join(BASE_DIR, '.env')
env.read_env(env_file_path)

SECRET_KEY = env('DJANGO_SECRET_KEY', default='replace-me-with-secure-key')

DEBUG = env.bool('DEBUG', default=True)

# Fernet symmetric encryption key — used only for SMTP password encryption at rest.
# (Previously also wrapped JWT tokens; this backend has no JWT layer.)
FIRNET_KEY = env('SMTP_FERNET_KEY', default=env('FIRNET_KEY', default=''))

ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['*'])
CORS_ALLOWED_ORIGINS = env.list('CORS_ALLOWED_ORIGINS', default=['http://localhost:5173', 'http://localhost:5174', 'http://localhost:3000','https://testing1.bol7.com'])
CSRF_TRUSTED_ORIGINS = env.list('CSRF_TRUSTED_ORIGINS', default=['http://localhost:5173', 'http://localhost:5174', 'http://localhost:3000','https://testing1.bol7.com'])
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_ALL_ORIGINS = True

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True
# Cookies-over-HTTPS only in production. Local HTTP dev needs them False
# otherwise admin login + session don't persist (browser drops the cookie).
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_SECURE = not DEBUG

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'accounts',
    'campaigns',
]

# Custom user model — email is USERNAME_FIELD.
AUTH_USER_MODEL = 'accounts.User'

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'email_backend.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'email_backend.wsgi.application'

DATABASES = {
    'default': {
        # Standard psycopg2 backend — pairs cleanly with Celery's --pool=threads.
        # Earlier we used django_db_geventpool, which requires gevent greenlets
        # in the calling code; under threads it raised "operation would block
        # forever" intermittently and silently dropped sender lookups.
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': env('DATABASE_NAME', default='email_noauth'),
        'USER': env('DATABASE_USER', default='aisales'),
        'PASSWORD': env('DATABASE_PASSWORD', default='1234'),
        'HOST': env('DATABASE_HOST', default='localhost'),
        'PORT': env('DATABASE_PORT', default='5432'),
        'CONN_MAX_AGE': 60,
        'CONN_HEALTH_CHECKS': True,
        'OPTIONS': {
            'client_encoding': 'UTF8',
        },
    }
}

AUTH_PASSWORD_VALIDATORS = []

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True

# FORCE_SCRIPT_NAME = "/emailcampaign"


# No FORCE_SCRIPT_NAME - service runs independently on port 8005
STATIC_URL = '/emailcampaign/static/'
MEDIA_URL = '/emailcampaign/media/'

STATIC_ROOT = BASE_DIR / '/app/staticfiles'
MEDIA_ROOT = BASE_DIR / '/app/media'

# JWT-protected backend.
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=30),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'ALGORITHM': 'HS256',
    'AUTH_HEADER_TYPES': ('Bearer',),
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'user_id',
    'TOKEN_OBTAIN_SERIALIZER': 'accounts.serializers.CustomTokenObtainPairSerializer',
}

# Brevo SMTP (formerly Sendinblue) – active
# https://www.brevo.com – Host: smtp-relay.brevo.com, Port: 587 (TLS), User: your Brevo login email, Password: SMTP key
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = env('SMTP_HOST', default='smtp-relay.brevo.com')
EMAIL_PORT = env.int('SMTP_PORT', default=587)
EMAIL_USE_TLS = env.bool('SMTP_USE_TLS', default=True)
EMAIL_USE_SSL = env.bool('SMTP_USE_SSL', default=False)
EMAIL_HOST_USER = env('SMTP_USER', default='')
EMAIL_HOST_PASSWORD = env('SMTP_PASSWORD', default='')
DEFAULT_FROM_EMAIL = env('DEFAULT_FROM_EMAIL', default='noreply@example.com')
SERVER_EMAIL = env('SERVER_EMAIL', default='noreply@example.com')

# Public base URL where /unsubscribe/<token>/ is reachable from email clients.
# In production set this to the externally-resolvable host (e.g.
# https://api.bol7.com); locally we default to the dev runserver port.
UNSUBSCRIBE_BASE_URL = env('UNSUBSCRIBE_BASE_URL', default='http://localhost:8006').rstrip('/')

# Autosend SMTP – commented out (uncomment and set AUTOSEND_API_KEY to switch back)
# EMAIL_HOST = env('SMTP_HOST', default='smtp.autosend.com')
# EMAIL_PORT = env.int('SMTP_PORT', default=587)
# EMAIL_HOST_USER = env('SMTP_USER', default='autosend')
# EMAIL_HOST_PASSWORD = env('AUTOSEND_API_KEY', default='')


# ==================== CELERY + REDIS (new no-auth backend) ====================
# No-auth backend Redis runs on port 6381 (existing email backend uses 6380, RCS uses 6379).
CELERY_BROKER_URL = env('CELERY_BROKER_URL', default='redis://:email_noauth_pass@localhost:6381/0')
CELERY_RESULT_BACKEND = env('CELERY_RESULT_BACKEND', default='redis://:email_noauth_pass@localhost:6381/1')

# Serialization
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'

# UTC everywhere — both Django and Celery use UTC
CELERY_TIMEZONE = 'UTC'
CELERY_ENABLE_UTC = True

# Python 3.13 compatibility (matches RCS pattern)
CELERY_TASK_ALWAYS_EAGER = False
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_WORKER_SEND_TASK_EVENTS = False
CELERY_TASK_SEND_SENT_EVENT = False
CELERY_TASK_TRACK_STARTED = False

# Reliability
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_REJECT_ON_WORKER_LOST = True

# Timeouts
CELERY_TASK_TIME_LIMIT = 30 * 60        # 30 minutes hard
CELERY_TASK_SOFT_TIME_LIMIT = 25 * 60   # 25 minutes soft

# Retries
CELERY_TASK_MAX_RETRIES = 3
CELERY_TASK_DEFAULT_RETRY_DELAY = 60

# Connection robustness
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_CONNECTION_MAX_RETRIES = 10

# Queues — alag from RCS (RCS uses high_priority/campaign_processor/scheduler)
CELERY_TASK_ROUTES = {
    'campaigns.tasks.send_campaign_async':         {'queue': 'email_send'},
    'campaigns.tasks.send_single_email':           {'queue': 'email_send'},
    'campaigns.tasks.process_scheduled_campaigns': {'queue': 'email_scheduler'},
}

# Beat schedule — periodic tasks
CELERY_BEAT_SCHEDULE = {
    'process-scheduled-email-campaigns': {
        'task': 'campaigns.tasks.process_scheduled_campaigns',
        'schedule': 30.0,  # every 30 seconds
        'options': {'queue': 'email_scheduler', 'ignore_result': True},
    },
}

# Worker pool
CELERY_WORKER_POOL = 'prefork'           # threads pool decided at start command (--pool=threads)
CELERY_WORKER_CONCURRENCY = 10
CELERY_WORKER_MAX_TASKS_PER_CHILD = 1000

# Logging
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_WORKER_LOG_FORMAT = "[%(levelname)s] %(asctime)s %(processName)s %(message)s"
CELERY_WORKER_TASK_LOG_FORMAT = "[%(levelname)s] %(asctime)s %(processName)s %(task_name)s[%(task_id)s] %(message)s"


# ==================== CLICKHOUSE (new no-auth backend) ====================
# No-auth backend ClickHouse runs on port 9002 (native) + 8125 (HTTP),
# database 'email_noauth_db'. Existing email backend uses 9001/8124; RCS uses 9000/8123.
CLICKHOUSE_HOST = env('CLICKHOUSE_HOST', default='localhost')
CLICKHOUSE_PORT = env.int('CLICKHOUSE_PORT', default=9002)
CLICKHOUSE_HTTP_PORT = env.int('CLICKHOUSE_HTTP_PORT', default=8125)
CLICKHOUSE_USER = env('CLICKHOUSE_USER', default='email_noauth_user')
CLICKHOUSE_PASSWORD = env('CLICKHOUSE_PASSWORD', default='')
CLICKHOUSE_DB = env('CLICKHOUSE_DB', default='email_noauth_db')
CLICKHOUSE_TIMEZONE = env('CLICKHOUSE_TIMEZONE', default='UTC')
