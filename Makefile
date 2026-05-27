.PHONY: init install project app mg cs rn all clean help up-email up-worker up-beat up-celery down down-worker down-beat down-celery restart restart-worker restart-beat status logs-email logs-worker logs-beat redeploy-email collectstatic-email migrate-email shell-email

# ------------------------
# Variables
# ------------------------
PYTHON          := python
UV              := uv
DJANGO_ADMIN    := django-admin
MANAGE          := $(UV) run python manage.py

PROJECT_NAME    := email_backend
APP_NAME        := campaigns
PORT            := 8006

# Docker Variables
DOCKER          := docker
EMAIL_CAMPAIGN_IMAGE := email_backend_noauth:latest
EMAIL_CAMPAIGN_CONTAINER := email_backend_noauth
EMAIL_WORKER_CONTAINER := email_backend_noauth-worker
EMAIL_BEAT_CONTAINER := email_backend_noauth-beat
EMAIL_CAMPAIGN_PORT := 8006
EMAIL_CAMPAIGN_ENV := .env

STATIC_DIR := /var/www/email_backend_noauth_static
MEDIA_DIR  := /var/www/email_backend_noauth_media

# Django command inside Docker container
# Do not use "uv run" here. Dependencies are already installed during Docker build.
DOCKER_MANAGE := python manage.py

# ------------------------
# Local Targets
# ------------------------

init:
	$(UV) init

install:
	$(UV) add django djangorestframework gunicorn django-cors-headers
	$(UV) lock

project:
	$(UV) run $(DJANGO_ADMIN) startproject $(PROJECT_NAME) .

app:
	$(MANAGE) startapp $(APP_NAME)

mg:
	$(MANAGE) makemigrations
	$(MANAGE) migrate

cs:
	$(MANAGE) createsuperuser

rn:
	$(MANAGE) runserver $(PORT)

all: init install project app mg cs

clean:
	rm -rf __pycache__ */__pycache__

# ------------------------
# Docker Targets
# ------------------------

up-email:
	-$(DOCKER) rm -f $(EMAIL_CAMPAIGN_CONTAINER)

	sudo mkdir -p $(STATIC_DIR) $(MEDIA_DIR)
	sudo chown -R $$(id -u):$$(id -g) $(STATIC_DIR) $(MEDIA_DIR)

	$(DOCKER) run -d \
		--name $(EMAIL_CAMPAIGN_CONTAINER) \
		--restart unless-stopped \
		--env-file $(EMAIL_CAMPAIGN_ENV) \
		--add-host=host.docker.internal:host-gateway \
		-p 127.0.0.1:$(EMAIL_CAMPAIGN_PORT):8000 \
		-v $(STATIC_DIR):/app/staticfiles \
		-v $(MEDIA_DIR):/app/media \
		$(EMAIL_CAMPAIGN_IMAGE)

	$(DOCKER) exec $(EMAIL_CAMPAIGN_CONTAINER) \
		$(DOCKER_MANAGE) collectstatic --noinput

collectstatic-email:
	$(DOCKER) exec $(EMAIL_CAMPAIGN_CONTAINER) \
		$(DOCKER_MANAGE) collectstatic --noinput

migrate-email:
	$(DOCKER) exec $(EMAIL_CAMPAIGN_CONTAINER) \
		$(DOCKER_MANAGE) migrate --noinput

shell-email:
	$(DOCKER) exec -it $(EMAIL_CAMPAIGN_CONTAINER) sh

up-worker:
	-$(DOCKER) rm -f $(EMAIL_WORKER_CONTAINER)
	$(DOCKER) run -d \
		--name $(EMAIL_WORKER_CONTAINER) \
		--restart unless-stopped \
		--env-file $(EMAIL_CAMPAIGN_ENV) \
		--add-host=host.docker.internal:host-gateway \
		$(EMAIL_CAMPAIGN_IMAGE) \
		celery -A email_backend worker \
			--loglevel=info \
			--pool=threads \
			--concurrency=20 \
			--queues=email_send,email_scheduler \
			-n email_worker@%h

up-beat:
	-$(DOCKER) rm -f $(EMAIL_BEAT_CONTAINER)
	$(DOCKER) run -d \
		--name $(EMAIL_BEAT_CONTAINER) \
		--restart unless-stopped \
		--env-file $(EMAIL_CAMPAIGN_ENV) \
		--add-host=host.docker.internal:host-gateway \
		$(EMAIL_CAMPAIGN_IMAGE) \
		celery -A email_backend beat --loglevel=info

up-celery: up-worker up-beat

down-worker:
	-$(DOCKER) rm -f $(EMAIL_WORKER_CONTAINER)

down-beat:
	-$(DOCKER) rm -f $(EMAIL_BEAT_CONTAINER)

down-celery: down-worker down-beat

down:
	-$(DOCKER) rm -f $(EMAIL_CAMPAIGN_CONTAINER)
	-$(DOCKER) rm -f $(EMAIL_WORKER_CONTAINER)
	-$(DOCKER) rm -f $(EMAIL_BEAT_CONTAINER)

restart:
	$(DOCKER) restart $(EMAIL_CAMPAIGN_CONTAINER)

restart-worker:
	$(DOCKER) restart $(EMAIL_WORKER_CONTAINER)

restart-beat:
	$(DOCKER) restart $(EMAIL_BEAT_CONTAINER)

status:
	$(DOCKER) ps

logs-email:
	$(DOCKER) logs -f $(EMAIL_CAMPAIGN_CONTAINER)

logs-worker:
	$(DOCKER) logs -f $(EMAIL_WORKER_CONTAINER)

logs-beat:
	$(DOCKER) logs -f $(EMAIL_BEAT_CONTAINER)

redeploy-email:
	$(MAKE) down
	$(DOCKER) build --no-cache -t $(EMAIL_CAMPAIGN_IMAGE) ./
	$(MAKE) up-email
	$(MAKE) up-worker
	$(MAKE) up-beat
	sudo systemctl reload nginx

# ------------------------
# Help Command
# ------------------------

help:
	@echo ""
	@echo "Available commands:"
	@echo "  make init                  Initialize uv project"
	@echo "  make install               Install base dependencies"
	@echo "  make project               Create Django project"
	@echo "  make app                   Create Django app"
	@echo "  make mg                    Make migrations and migrate locally"
	@echo "  make cs                    Create Django superuser locally"
	@echo "  make rn                    Run local Django server"
	@echo "  make clean                 Remove pycache files"
	@echo "  make up-email              Start email campaign web service"
	@echo "  make up-worker             Start celery worker container"
	@echo "  make up-beat               Start celery beat scheduler container"
	@echo "  make up-celery             Start both worker and beat"
	@echo "  make down                  Stop web + worker + beat containers"
	@echo "  make down-worker           Stop only celery worker"
	@echo "  make down-beat             Stop only celery beat"
	@echo "  make down-celery           Stop both worker and beat"
	@echo "  make restart               Restart web container"
	@echo "  make restart-worker        Restart celery worker"
	@echo "  make restart-beat          Restart celery beat"
	@echo "  make status                Show running containers"
	@echo "  make logs-email            Tail web service logs"
	@echo "  make logs-worker           Tail celery worker logs"
	@echo "  make logs-beat             Tail celery beat logs"
	@echo "  make collectstatic-email   Run collectstatic inside container"
	@echo "  make migrate-email         Run migrate inside container"
	@echo "  make shell-email           Open shell inside container"
	@echo "  make redeploy-email        Rebuild and restart web + worker + beat"