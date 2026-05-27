from django.utils import timezone as dj_tz
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import EmailTemplate, EmailSender
from .serializers import CampaignSerializer, EmailTemplateSerializer, EmailSenderSerializer
from .clickhouse_models import EmailCampaignCH, EmailMessageInCH, EmailMessageOutCH
from .send_campaign import parse_emails_from_manual_entry, parse_recipients_from_csv_data
from .sender_smtp_test import verify_smtp
from .sender_crypto import decrypt
from .tasks import send_campaign_async


class CampaignViewSet(viewsets.ViewSet):
    """
    API for email campaigns. Master records live in ClickHouse (email_db.email_campaigns).
    Async sends dispatched via Celery (campaigns.tasks.send_campaign_async).

    No-auth backend: all endpoints are open. No tenant scoping.
    """

    # -------- LIST --------
    def list(self, request):
        page = int(request.query_params.get('page', 1) or 1)
        page_size = int(request.query_params.get('page_size', 50) or 50)
        offset = max((page - 1) * page_size, 0)

        filters = {}
        if request.query_params.get('status'):
            filters['status'] = request.query_params['status']
        # Per-user isolation: non-admins see only their own campaigns.
        u = request.user
        if u.is_authenticated and not u.is_admin:
            filters['owner_id'] = u.id

        rows = EmailCampaignCH.list(filters=filters, limit=page_size, offset=offset)
        total = EmailCampaignCH.count(filters=filters)
        return Response({
            'count': total,
            'page': page,
            'page_size': page_size,
            'results': rows,
        })

    # -------- CREATE --------
    def create(self, request):
        print('\n' + '*' * 70, flush=True)
        print('[VIEW] CampaignViewSet.create() called', flush=True)
        print(f'  schedule_type : {request.data.get("schedule_type")!r}', flush=True)
        print(f'  manual_entry  : {len(request.data.get("manual_entry") or "")}', flush=True)
        csv_in = request.data.get('csv_data')
        if csv_in and isinstance(csv_in, dict):
            print(f'  csv_data rows : {len(csv_in.get("rows", []))}', flush=True)
        print('*' * 70, flush=True)

        raw_manual_entry = request.data.get('manual_entry') or ''
        raw_csv_data = request.data.get('csv_data')

        serializer = CampaignSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)

        # Resolve body_html from template if not provided directly.
        if not data.get('body_html'):
            tid = data.get('template_id') or 0
            if tid:
                tpl = EmailTemplate.objects.filter(id=tid).only('content').first()
                if tpl:
                    data['body_html'] = tpl.content or ''

        # Default status logic.
        if data.get('schedule_type') == 'scheduled' and data.get('scheduled_at'):
            data['status'] = 'scheduled'
        elif data.get('schedule_type') == 'immediate':
            data['status'] = 'queued'
        else:
            data['status'] = data.get('status', 'draft')

        # Pin owner — non-admins get isolated to their own campaigns on list().
        # owner_id is the internal numeric PK; user_id is the public UUID.
        data['owner_id'] = request.user.id
        data['user_id']  = request.user.user_id

        campaign = EmailCampaignCH.create(data)
        print(f'[VIEW] Campaign created in ClickHouse: id={campaign["id"]}, status={campaign["status"]}', flush=True)

        # Resolve recipients then bulk-insert into email_messagein.
        if raw_csv_data:
            recipients, invalid_emails = parse_recipients_from_csv_data(raw_csv_data)
        elif raw_manual_entry:
            valid_emails, invalid_emails = parse_emails_from_manual_entry(raw_manual_entry)
            recipients = [{'email': e, 'first_name': '', 'last_name': ''} for e in valid_emails]
        else:
            recipients, invalid_emails = [], []

        if not recipients and not invalid_emails:
            EmailCampaignCH.update(campaign['id'], {'status': 'failed'})
            campaign = EmailCampaignCH.get(campaign['id'])
            print(f'[VIEW] No recipients resolved → campaign marked failed', flush=True)
            return Response(campaign, status=status.HTTP_201_CREATED)

        # Pre-render text variables per recipient so email_messagein.body_html stores
        # the final personalized HTML. The worker re-renders late-bound vars (unsubscribe_link).
        from .variable_renderer import render_variables
        raw_body = data.get('body_html', '') or ''
        raw_subject = campaign.get('subject', '') or ''
        rows = []
        for r in recipients:
            ctx = {
                'email': r['email'],
                'first_name': r.get('first_name', '') or '',
                'last_name': r.get('last_name', '') or '',
            }
            rows.append({
                'campaign_id': campaign['id'],
                'recipient_email': r['email'],
                'subject': render_variables(raw_subject, ctx),
                'body_html': render_variables(raw_body, ctx),
                'from_email': campaign.get('from_email', ''),
                'from_name': campaign.get('from_name', ''),
            })
        n_inserted = EmailMessageInCH.bulk_insert_recipients(rows) if rows else 0
        print(f'[VIEW] Bulk-inserted {n_inserted} recipients into email_messagein', flush=True)

        # Invalid addresses go directly to email_messageout as failed.
        for bad in invalid_emails:
            try:
                EmailMessageOutCH.insert_send_result({
                    'campaign_id': campaign['id'],
                    'recipient_email': bad,
                    'subject': render_variables(raw_subject, {'email': bad, 'first_name': '', 'last_name': ''}),
                    'body_html': '',
                    'from_email': campaign.get('from_email', ''),
                    'from_name': campaign.get('from_name', ''),
                    'status': 'failed',
                    'error_message': 'Invalid email format',
                })
            except Exception as e:
                print(f'[VIEW] Failed to record invalid email {bad!r}: {e}', flush=True)
        if invalid_emails:
            print(f'[VIEW] Recorded {len(invalid_emails)} invalid addresses in email_messageout', flush=True)

        total_recipients = n_inserted + len(invalid_emails)
        update_payload = {'email_count': total_recipients}
        if n_inserted == 0:
            update_payload['status'] = 'failed'
        EmailCampaignCH.update(campaign['id'], update_payload)
        campaign = EmailCampaignCH.get(campaign['id'])

        result_extra = {}
        if data.get('schedule_type') == 'immediate' and n_inserted > 0:
            try:
                send_campaign_async.delay(campaign['id'])
                print(f'[VIEW] Dispatched send_campaign_async.delay({campaign["id"]})', flush=True)
                result_extra['dispatched'] = True
            except Exception as e:
                print(f'[VIEW] Failed to dispatch: {e}', flush=True)
                result_extra['dispatched'] = False
                result_extra['dispatch_error'] = str(e)

        response_data = {**campaign, **result_extra}
        return Response(response_data, status=status.HTTP_201_CREATED)

    # -------- helper: 404 unless this user can see the campaign --------
    def _owned(self, request, pk):
        c = EmailCampaignCH.get(pk)
        if not c:
            return None
        u = request.user
        if u.is_authenticated and not u.is_admin:
            if int(c.get('owner_id') or 0) != u.id:
                return None
        return c

    # -------- RETRIEVE --------
    def retrieve(self, request, pk=None):
        campaign = self._owned(request, pk)
        if not campaign:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(campaign)

    # -------- UPDATE / PARTIAL UPDATE --------
    def update(self, request, pk=None):
        return self._update(request, pk, partial=False)

    def partial_update(self, request, pk=None):
        return self._update(request, pk, partial=True)

    def _update(self, request, pk, partial):
        existing = self._owned(request, pk)
        if not existing:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = CampaignSerializer(data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        payload = dict(serializer.validated_data)
        # owner is immutable from the client
        payload.pop('owner_id', None)
        updated = EmailCampaignCH.update(pk, payload)
        return Response(updated)

    # -------- DESTROY (soft delete) --------
    def destroy(self, request, pk=None):
        existing = self._owned(request, pk)
        if not existing:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        EmailCampaignCH.delete(pk)
        return Response(status=status.HTTP_204_NO_CONTENT)

    # -------- AGGREGATE STATS for a campaign --------
    @action(detail=True, methods=['get'], url_path='stats')
    def campaign_stats(self, request, pk=None):
        """Aggregate send-status counts for the whole campaign (not just one page)."""
        campaign = self._owned(request, pk)
        if not campaign:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(EmailMessageOutCH.stats_by_campaign(pk))

    # -------- DELIVERY REPORT --------
    @action(detail=True, methods=['get'], url_path='sent-messages')
    def sent_messages(self, request, pk=None):
        """Per-recipient delivery rows.

        GET /api/campaigns/{id}/sent-messages/?page=1&page_size=50
        """
        campaign = self._owned(request, pk)
        if not campaign:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)

        try:
            page = max(int(request.query_params.get('page', 1) or 1), 1)
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = int(request.query_params.get('page_size', 50) or 50)
        except (TypeError, ValueError):
            page_size = 50
        page_size = max(min(page_size, 500), 1)

        data, total = EmailMessageOutCH.list_paginated_by_campaign(pk, page=page, page_size=page_size)
        total_pages = (total + page_size - 1) // page_size if total else 0
        return Response({
            'status': 'success',
            'data': data,
            'total': total,
            'page': page,
            'page_size': page_size,
            'total_pages': total_pages,
        })


class EmailTemplateViewSet(viewsets.ModelViewSet):
    """
    API for email templates. Stored in PostgreSQL.
    Scoped per-owner; admins see all.
    """
    serializer_class = EmailTemplateSerializer
    queryset = EmailTemplate.objects.all().order_by('-created_at')

    def get_queryset(self):
        qs = super().get_queryset()
        u = self.request.user
        if u.is_authenticated and not u.is_admin:
            qs = qs.filter(owner=u)
        return qs

    def perform_create(self, serializer):
        u = self.request.user
        serializer.save(owner=u, user_id=u.user_id)


class EmailSenderViewSet(viewsets.ModelViewSet):
    """
    SMTP sender credentials. Stored in PostgreSQL with the password encrypted at rest.
    Scoped per-owner; admins see all.
    """
    serializer_class = EmailSenderSerializer
    queryset = EmailSender.objects.all().order_by('-is_default', '-created_at')

    def get_queryset(self):
        qs = super().get_queryset()
        u = self.request.user
        if u.is_authenticated and not u.is_admin:
            qs = qs.filter(owner=u)
        return qs

    def perform_create(self, serializer):
        u = self.request.user
        instance = serializer.save(owner=u, user_id=u.user_id)
        if self.request.data.get('verify'):
            ok, err = verify_smtp(
                host=instance.smtp_host,
                port=instance.smtp_port,
                username=instance.smtp_username,
                password=decrypt(instance.smtp_password_enc),
                use_tls=instance.smtp_use_tls,
                use_ssl=instance.smtp_use_ssl,
            )
            instance.verified = ok
            instance.last_verified_at = dj_tz.now() if ok else instance.last_verified_at
            instance.save(update_fields=['verified', 'last_verified_at'])
            if not ok:
                instance._smtp_error = err

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        instance = serializer.instance
        out = self.get_serializer(instance).data
        smtp_err = getattr(instance, '_smtp_error', None)
        if smtp_err:
            out['smtp_verification_error'] = smtp_err
        headers = self.get_success_headers(out)
        return Response(out, status=status.HTTP_201_CREATED, headers=headers)

    @action(detail=True, methods=['post'], url_path='verify')
    def verify_connection(self, request, pk=None):
        """Re-test SMTP login on demand."""
        sender = self.get_object()
        password = decrypt(sender.smtp_password_enc)
        ok, err = verify_smtp(
            host=sender.smtp_host,
            port=sender.smtp_port,
            username=sender.smtp_username,
            password=password,
            use_tls=sender.smtp_use_tls,
            use_ssl=sender.smtp_use_ssl,
        )
        sender.verified = ok
        if ok:
            sender.last_verified_at = dj_tz.now()
        sender.save(update_fields=['verified', 'last_verified_at'])
        return Response({
            'ok': ok,
            'error': err if not ok else '',
            'verified_at': sender.last_verified_at.isoformat() if sender.last_verified_at else None,
        })

    @action(detail=True, methods=['post'], url_path='set-default')
    def set_default(self, request, pk=None):
        """Mark this sender as the global default; unset all others atomically."""
        sender = self.get_object()
        from django.db import transaction
        with transaction.atomic():
            EmailSender.objects.filter(is_default=True).exclude(pk=sender.pk).update(is_default=False)
            sender.is_default = True
            sender.save(update_fields=['is_default'])
        return Response(self.get_serializer(sender).data)
