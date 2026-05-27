"""Simple {{variable}} substitution for email templates. MVP."""
import html
import re

TEXT_VARS = {'first_name', 'last_name', 'email'}
URL_VARS = {'unsubscribe_link', 'cta_link'}

_VAR_RE = re.compile(r'\{\{(\w+)\}\}')


def _safe_url(value):
    v = (value or '').strip()
    low = v.lower()
    if low.startswith('javascript:') or low.startswith('data:') or low.startswith('vbscript:'):
        return '#'
    if v and not (low.startswith('http://') or low.startswith('https://')
                  or low.startswith('mailto:') or low.startswith('#')):
        return '#'
    return v


def render_variables(content, context):
    """Replace {{var}} in content. Unknown vars and missing values both -> ''."""
    if not content:
        return content

    def _sub(m):
        key = m.group(1)
        value = context.get(key, '')
        if key in TEXT_VARS:
            return html.escape(str(value), quote=True)
        if key in URL_VARS:
            return html.escape(_safe_url(str(value)), quote=True)
        return ''

    return _VAR_RE.sub(_sub, content)
