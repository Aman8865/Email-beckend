"""
Celery tasks for Email Campaign Service.

Tasks:
  send_campaign_async(campaign_id)       — entry point, fans out per-recipient sends
  send_single_email(...)                 — sends one email, retries on SMTP failure
  process_scheduled_campaigns()          — beat task, picks up scheduled campaigns

Pattern adapted from RCS/omni_rcs/tasks.py.
"""
import logging
from celery import shared_task
from django.utils.module_loading import import_string

from django.conf import settings

from .clickhouse_models import EmailCampaignCH, EmailMessageInCH, EmailMessageOutCH
from .send_campaign import user_friendly_smtp_error
from .variable_renderer import render_variables
from .email_sender import send_campaign_email
from .sender_crypto import decrypt
from .unsubscribe_token import generate_unsubscribe_token
from .quota import check_and_reserve, QuotaExceeded

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_template_html(template_id):
    """Load the EmailTemplate.content from PostgreSQL by id (still in PG)."""
    if not template_id:
        return ''
    try:
        from .models import EmailTemplate
        tpl = EmailTemplate.objects.filter(id=template_id).first()
        return (tpl.content or '').strip() if tpl else ''
    except Exception as e:
        logger.warning('Failed to load template %s: %s', template_id, e)
        return ''


def _build_sender_config(sender):
    config = {
        'host':     sender.smtp_host,
        'port':     sender.smtp_port,
        'username': sender.smtp_username,
        'password': decrypt(sender.smtp_password_enc),
        'use_tls':  sender.smtp_use_tls,
        'use_ssl':  sender.smtp_use_ssl,
    }
    meta = {'id': sender.id, 'daily_limit': sender.daily_limit}
    return config, sender.email_address, meta


def _pick_default_sender():
    from .models import EmailSender
    sender = EmailSender.objects.filter(is_default=True, verified=True).first()
    if sender:
        return sender
    return EmailSender.objects.filter(verified=True).order_by('-created_at').first()


def _unsubscribed_emails_all():
    """Return a set of lowercased emails on the global opt-out list."""
    try:
        from .models import UnsubscribedEmail
        return {
            e.lower()
            for e in UnsubscribedEmail.objects.values_list('email', flat=True)
        }
    except Exception as e:
        logger.warning('Unsubscribed lookup failed: %s', e)
        return set()


def _build_unsubscribe_url(recipient_email, campaign_id):
    """Generate the per-recipient unsubscribe URL injected into outgoing mail."""
    base = getattr(settings, 'UNSUBSCRIBE_BASE_URL', '').rstrip('/')
    if not base:
        return ''
    try:
        token = generate_unsubscribe_token(recipient_email, campaign_id)
    except Exception as e:
        logger.warning('unsubscribe token generation failed for %s: %s', recipient_email, e)
        return ''
    return f'{base}/unsubscribe/{token}/'


def _load_sender_config(sender_id):
    """Look up an EmailSender row and build the dict that send_campaign_email
    expects. Returns (sender_config_dict_or_None, sender_email_or_None).

    Resolution order:
      1. Explicit sender_id from the campaign:
         - DB lookup error → re-raise (caller's retry will handle transients).
         - Sender not found → raise ValueError (no silent fallback).
         - Sender found → use it.
      2. No sender_id given → try default verified sender; then any sender.
      3. Nothing found and no sender_id given → (None, None) so caller can fall
         back to env Brevo SMTP. We only allow this fallback when the campaign
         did NOT explicitly pin a sender — otherwise the caller could end up
         silently sending from the wrong account.
    """
    from .models import EmailSender

    if sender_id:
        try:
            sid = int(str(sender_id).strip())
        except (TypeError, ValueError):
            raise ValueError(f'Invalid sender_id: {sender_id!r}')
        # Let DB exceptions propagate — Celery will retry the task. Catching
        # them here was the bug: gevent/threads mismatch raised "blocks
        # forever", lookup returned None, and the task silently used the env
        # Brevo creds (which were empty → "Please authenticate first").
        sender = EmailSender.objects.filter(pk=sid).first()
        if sender:
            return _build_sender_config(sender)
        raise ValueError(
            f'EmailSender id={sender_id} not found — refusing to fall back to '
            f'env-default; campaign asked for a specific sender.'
        )

    # No explicit sender_id — safe to fall back to default/env.
    try:
        default_sender = _pick_default_sender()
    except Exception as e:
        logger.warning('Default EmailSender lookup failed: %s', e)
        default_sender = None
    if default_sender:
        logger.info('Using default EmailSender id=%s (%s)',
                    default_sender.id, default_sender.email_address)
        return _build_sender_config(default_sender)

    return None, None, None


def _finalize_campaign_if_done(campaign_id):
    """
    Called by send_single_email after each recipient reaches a terminal state.

    New flow logic: a campaign is done when there are no remaining rows in
    email_messagein for it. Counters and final status come from email_messageout
    aggregates (the historical archive).
    """
    try:
        campaign = EmailCampaignCH.get(campaign_id)
        if not campaign:
            return
        if campaign.get('status') in ('complete', 'failed', 'deleted'):
            return

        pending = EmailMessageInCH.count_pending_by_campaign(campaign_id)
        if pending > 0:
            # Still in flight
            return

        # No pending rows left → campaign is done. Compute final status from messageout.
        # stats['sent'] = per-recipient SMTP success, 'skipped' = unsubscribed bypass.
        # Campaign 'complete' when at least one recipient was processed (sent or skipped);
        # 'failed' only if every recipient hit a hard error.
        stats = EmailMessageOutCH.stats_by_campaign(campaign_id)
        processed = stats.get('sent', 0) + stats.get('skipped', 0)
        final_status = 'complete' if processed > 0 else 'failed'

        EmailCampaignCH.update(campaign_id, {
            'status': final_status,
        })
        print(f'[FINALIZE] Campaign {campaign_id} → {final_status} '
              f'(sent={stats["sent"]}, failed={stats["failed"]}, '
              f'skipped={stats["skipped"]}, bounced={stats["bounced"]})',
              flush=True)
    except Exception as e:
        logger.warning('Finalize check failed for campaign %s: %s', campaign_id, e)


# ===========================================================================
# Task 1: send_campaign_async — entry point
# ===========================================================================

@shared_task(
    name='campaigns.tasks.send_campaign_async',
    bind=True,
    max_retries=3,
    default_retry_delay=30,
    acks_late=True,
)
def send_campaign_async(self, campaign_id):
    """
    Main entry — called from CampaignViewSet.create() via .delay(id).

    New flow (RCS-style):
      1. Load campaign from ClickHouse
      2. SELECT pending rows from email_messagein (already inserted by the view)
      3. Mark campaign status='sending'
      4. Fan out one send_single_email task per pending row (identified by recipient_email)
    """
    print(f'\n[TASK] send_campaign_async(campaign_id={campaign_id}) START', flush=True)

    campaign = EmailCampaignCH.get(campaign_id)
    if not campaign:
        logger.error('Campaign not found: %s', campaign_id)
        return {'status': 'error', 'reason': 'campaign_not_found'}

    pending = EmailMessageInCH.list_pending_by_campaign(campaign_id)
    print(f'[TASK] {len(pending)} pending rows from email_messagein for campaign {campaign_id}',
          flush=True)

    if not pending:
        EmailCampaignCH.update(campaign_id, {
            'status': 'failed',
        })
        return {'status': 'failed', 'sent': 0, 'reason': 'no_pending_recipients'}

    # Mark sending. Don't touch email_count — the view already set it to the
    # full submitted total (valid + invalid). Overwriting here with len(pending)
    # would hide invalid addresses from the recipient count even though they're
    # archived in email_messageout.
    EmailCampaignCH.update(campaign_id, {
        'status': 'sending',
    })

    # body_html lives per-recipient on email_messagein now (RCS pattern).
    # Fallback chain for legacy rows that don't have it: campaign.body_html → template lookup.
    fallback_html = campaign.get('body_html') or ''
    if not fallback_html:
        fallback_html = _load_template_html(campaign.get('template_id') or 0)

    sender_id = campaign.get('sender_id', '') or ''
    unsubbed = _unsubscribed_emails_all()
    if unsubbed:
        print(f'[TASK] {len(unsubbed)} unsubscribed addresses on file (global)',
              flush=True)

    queued = 0
    skipped = 0
    for row in pending:
        recipient = row['recipient_email']
        if recipient and recipient.lower() in unsubbed:
            # Recipient previously opted out — archive as 'skipped' and drop
            # from the queue without ever hitting the SMTP server.
            # Archive and delete are independent: even if archive fails we
            # MUST drop the queue row, otherwise the campaign never finalizes.
            try:
                EmailMessageOutCH.insert_send_result({
                    'campaign_id':     str(campaign_id),
                    'recipient_email': recipient,
                    'subject':         row.get('subject', '') or campaign.get('subject', '') or '',
                    'body_html':       row.get('body_html', '') or '',
                    'from_email':      campaign.get('from_email', '') or '',
                    'from_name':       campaign.get('from_name', '') or '',
                    'status':          'skipped',
                    'error_message':   'unsubscribed',
                })
            except Exception as e:
                logger.warning('Failed to archive skipped recipient %s: %s', recipient, e)
            try:
                EmailMessageInCH.delete_recipient(str(campaign_id), recipient)
            except Exception as e:
                logger.warning('Failed to delete queue row for %s: %s', recipient, e)
            skipped += 1
            continue

        per_recipient_html = row.get('body_html') or fallback_html or '<p>No content.</p>'
        send_single_email.delay(
            campaign_id=str(campaign_id),
            recipient_email=recipient,
            first_name=row.get('first_name', ''),
            last_name=row.get('last_name', ''),
            subject_template=campaign.get('subject', '') or '(No subject)',
            html_template=per_recipient_html,
            from_email=campaign.get('from_email', '') or None,
            from_name=campaign.get('from_name', '') or None,
            sender_id=sender_id,
            reply_to=campaign.get('reply_to', '') or '',
        )
        queued += 1

    print(f'[TASK] Queued {queued} send_single_email tasks for campaign {campaign_id} '
          f'(skipped {skipped} unsubscribed)', flush=True)

    # If no actual sends were dispatched (all recipients were unsubscribed),
    # send_single_email's per-row finalize will never fire — finalize here.
    if queued == 0:
        _finalize_campaign_if_done(campaign_id)

    return {
        'status': 'queued',
        'recipients': len(pending),
        'queued_tasks': queued,
        'skipped_unsubscribed': skipped,
    }


# ===========================================================================
# Task 2: send_single_email — one recipient
# ===========================================================================

@shared_task(
    name='campaigns.tasks.send_single_email',
    bind=True,
    max_retries=3,
    default_retry_delay=30,
    acks_late=True,
)
def send_single_email(
    self,
    campaign_id,
    recipient_email,
    first_name='',
    last_name='',
    subject_template='(No subject)',
    html_template='',
    from_email=None,
    from_name=None,
    project_id=0,
    sender_id='',
    reply_to='',
):
    """
    Send one email to one recipient.

    Flow:
      - Render variables, send via SMTP (per-sender or env-default).
      - On success: INSERT into email_messageout (status='sent'), DELETE messagein row.
      - On final failure: INSERT into email_messageout (status='failed'), DELETE messagein row.
      - On retryable failure: leave messagein row, mark RETRYING, raise self.retry.

    Retries up to 3 times with 30s delay on SMTP failure.
    """
    unsubscribe_url = _build_unsubscribe_url(recipient_email, campaign_id)

    ctx = {
        'email': recipient_email,
        'first_name': first_name or '',
        'last_name': last_name or '',
        'unsubscribe_link': unsubscribe_url or '#',
        'cta_link': '#',          # MVP placeholder
    }
    rendered_subject = render_variables(subject_template, ctx)
    rendered_html = render_variables(html_template, ctx)

    # Resolved inside the try-block so DB lookup errors (e.g. transient gevent
    # hub blocks) flow through the same retry path as SMTP failures, instead
    # of crashing the task or silently falling back to env-default.
    sender_config = None
    sender_email = None
    sender_meta = None

    try:
        sender_config, sender_email, sender_meta = _load_sender_config(sender_id)
        effective_from_email = sender_email or from_email

        # Daily rate limit (per-sender). Atomically reserves a slot in Redis.
        # Reservation happens BEFORE SMTP connect so concurrent workers can't
        # all squeeze past the limit. If the SMTP send later fails, we don't
        # roll the counter back — a failed attempt still hit the upstream
        # provider's quota.
        quota_reserved = False
        if sender_meta and sender_meta.get('id') and sender_meta.get('daily_limit'):
            try:
                check_and_reserve(sender_meta['id'], sender_meta['daily_limit'])
                quota_reserved = True
            except QuotaExceeded as q:
                logger.warning('Quota hit for sender %s: %s', sender_meta['id'], q)
                EmailMessageOutCH.insert_send_result({
                    'campaign_id': campaign_id,
                    'recipient_email': recipient_email,
                    'subject': rendered_subject,
                    'body_html': rendered_html,
                    'from_email': from_email or '',
                    'from_name': from_name or '',
                    'status': 'skipped',
                    'failure_reason': f'daily quota reached ({q.sent}/{q.limit})',
                })
                EmailMessageInCH.delete_recipient(campaign_id, recipient_email)
                _finalize_campaign_if_done(campaign_id)
                return {'status': 'skipped', 'to': recipient_email, 'reason': 'quota'}
        _ = quota_reserved  # reserved for future rollback hook

        print(f'[TASK] send_single_email → {recipient_email} '
              f'(campaign={campaign_id}, retry={self.request.retries}, '
              f'sender={"id="+str(sender_id) if sender_config else "env-default"})',
              flush=True)

        send_campaign_email(
            to_emails=[recipient_email],
            subject=rendered_subject,
            html_content=rendered_html,
            from_email=effective_from_email,
            from_name=from_name,
            reply_to=[reply_to] if reply_to else None,
            sender_config=sender_config,
            unsubscribe_url=unsubscribe_url,
        )
        # Archive in messageout (final SENT record)
        EmailMessageOutCH.insert_send_result({
            'campaign_id': campaign_id,
            'recipient_email': recipient_email,
            'subject': rendered_subject,
            'body_html': rendered_html,
            'from_email': from_email or '',
            'from_name': from_name or '',
            'status': 'sent',
        })
        # Drop the queue row — done with this recipient
        EmailMessageInCH.delete_recipient(campaign_id, recipient_email)
        # If this was the last pending row, flip campaign status to 'sent'
        _finalize_campaign_if_done(campaign_id)

        return {'status': 'sent', 'to': recipient_email}

    except Exception as exc:
        err = str(exc)
        friendly = user_friendly_smtp_error(err)
        logger.exception('send_single_email failed for %s: %s', recipient_email, err)

        # gevent's "blocks forever" / pool errors are infrastructure-level
        # transients — almost always succeed on retry once the hub clears.
        # The original substring scan flagged them as permanent because gevent
        # Hub addresses like `0x7553...` contain the substring "553". Force-
        # retry these so we don't silently drop mail on a DB hiccup.
        exc_module = getattr(exc.__class__, '__module__', '') or ''
        is_gevent_block = (
            exc.__class__.__name__ == 'LoopExit'
            or 'gevent' in exc_module
            or 'block forever' in err
        )

        # Detect permanent (no-point-retrying) failures — 5xx SMTP codes mean
        # syntax/policy errors. Match codes only when they appear as the
        # actual SMTP response code (start of message or after `(` / space)
        # rather than as a substring of an unrelated number like a memory
        # address — that was the false-positive bug.
        import re as _re
        permanent_code_re = _re.compile(r'(^|[\s(])(?:5(?:01|50|53|54|55))\b')
        is_permanent = (
            not is_gevent_block
            and (
                bool(permanent_code_re.search(err))
                or 'SenderRefused' in err
                or 'RecipientsRefused' in err
                or 'DataError' in err
            )
        )

        if self.request.retries < self.max_retries and not is_permanent:
            # Transient failure → keep in queue for retry
            try:
                EmailMessageInCH.mark_retrying(campaign_id, recipient_email, self.request.retries + 1)
            except Exception as e:
                logger.warning('mark_retrying failed: %s', e)
            raise self.retry(exc=exc)

        if is_permanent:
            print(f'[TASK] Permanent error ({err[:100]}) — skipping retries for {recipient_email}', flush=True)

        # Final failure (retries exhausted) — archive in messageout, drop from queue
        EmailMessageOutCH.insert_send_result({
            'campaign_id': campaign_id,
            'recipient_email': recipient_email,
            'subject': rendered_subject,
            'body_html': rendered_html,
            'from_email': from_email or '',
            'from_name': from_name or '',
            'status': 'failed',
            'error_message': friendly or err[:500],
        })
        EmailMessageInCH.delete_recipient(campaign_id, recipient_email)

        _finalize_campaign_if_done(campaign_id)

        return {'status': 'failed', 'to': recipient_email, 'error': friendly}


# ===========================================================================
# Task 3: process_scheduled_campaigns — beat task (every 30s)
# ===========================================================================

@shared_task(
    name='campaigns.tasks.process_scheduled_campaigns',
    bind=True,
    ignore_result=True,
)
def process_scheduled_campaigns(self):
    """
    Beat task — runs every 30 seconds.
    Two responsibilities:
      1. Launch scheduled campaigns whose `scheduled_at` is due.
      2. Backstop finalizer — sweep any campaigns stuck in 'sending' state
         (e.g. if the last finalize check missed due to a race) and mark them
         done if all recipients have actually finished.
    """
    # 1. Scheduled launcher
    due = EmailCampaignCH.find_scheduled_due()
    launched = 0
    for c in due:
        cid = c['id']
        EmailCampaignCH.update(cid, {'status': 'queued'})
        send_campaign_async.delay(cid)
        launched += 1
        print(f'[BEAT] Launched scheduled campaign {cid}', flush=True)

    # 2. Finalize-stuck sweep — campaigns in 'sending' for a while
    finalized = 0
    try:
        sending = EmailCampaignCH.list(filters={'status': 'sending'}, limit=200)
        for c in sending:
            before = c.get('status')
            _finalize_campaign_if_done(c['id'])
            after = EmailCampaignCH.get(c['id'])
            if after and after.get('status') != before:
                finalized += 1
    except Exception as e:
        logger.warning('Finalize sweep failed: %s', e)

    return {'launched': launched, 'finalized': finalized}
