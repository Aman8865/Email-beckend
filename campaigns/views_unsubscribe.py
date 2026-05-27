"""
Public unsubscribe endpoint.

Two flows are supported through the same `/unsubscribe/<token>/` URL:

1. Browser click (GET → confirm page → POST → success page).
   A confirm step prevents accidental opt-outs from automated link
   previewers (corporate proxies, security scanners, Apple's
   "Protect Mail Activity").

2. Gmail one-click (POST without prior GET, no CSRF token).
   RFC 8058 mandates a single POST with no user interaction. The
   `List-Unsubscribe-Post` header on outgoing mail tells Gmail/Outlook
   they may invoke this directly. CSRF must be exempt for that to work.

The endpoint is intentionally public and stateless — the token itself
carries everything we need (`email`, `campaign_id`).
"""
import logging

from django.db import IntegrityError
from django.shortcuts import render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from .models import UnsubscribedEmail
from .unsubscribe_token import verify_unsubscribe_token

logger = logging.getLogger(__name__)


def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR') or None


@method_decorator(csrf_exempt, name='dispatch')
class UnsubscribeView(View):
    """Render the confirm page on GET; record the opt-out on POST."""

    template_name = 'unsubscribe.html'

    def get(self, request, token):
        payload = verify_unsubscribe_token(token)
        if not payload:
            return render(request, self.template_name, {'state': 'invalid'}, status=400)
        return render(request, self.template_name, {
            'state': 'confirm',
            'email': payload['email'],
        })

    def post(self, request, token):
        payload = verify_unsubscribe_token(token)
        if not payload:
            return render(request, self.template_name, {'state': 'invalid'}, status=400)

        # Heuristic: Gmail/Outlook one-click POSTs arrive without a CSRF cookie
        # and without the form button submission. Track so we can split metrics.
        is_one_click = not request.POST.get('csrfmiddlewaretoken')
        source = 'gmail-oneclick' if is_one_click else 'link'

        try:
            UnsubscribedEmail.objects.create(
                email       = payload['email'],
                campaign_id = payload.get('campaign_id', ''),
                source      = source,
                user_agent  = request.META.get('HTTP_USER_AGENT', '')[:255],
                ip_address  = _client_ip(request),
            )
            logger.info('[UNSUBSCRIBE] %s opted out (source=%s)',
                        payload['email'], source)
        except IntegrityError:
            # Already unsubscribed — idempotent success.
            logger.info('[UNSUBSCRIBE] %s already opted out', payload['email'])
        except Exception as e:
            logger.exception('[UNSUBSCRIBE] insert failed for %s: %s', payload['email'], e)
            # Still show success — never reveal storage errors to the user;
            # the recipient must walk away believing they're unsubscribed.

        return render(request, self.template_name, {
            'state': 'done',
            'email': payload['email'],
        })
