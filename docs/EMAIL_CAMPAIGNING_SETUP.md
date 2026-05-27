# Email Campaigning Backend Setup

This document describes how the email campaigning service is set up and what the backend expects for **From**, **Schedule**, and **Audience/Segment**.

---

## 0. SMTP (sending emails) – Brevo

The service sends email via **Brevo** SMTP. Configure in `.env.email_campaigning`:

| Env variable        | Description |
|---------------------|-------------|
| `SMTP_USER`         | Your Brevo account login email. |
| `SMTP_PASSWORD`     | Your Brevo **SMTP key** (from Brevo: SMTP & API → SMTP key). |
| `SMTP_HOST`         | Default: `smtp-relay.brevo.com` |
| `SMTP_PORT`         | Default: `587` |
| `DEFAULT_FROM_EMAIL`| Fallback sender when not set per campaign |

**Brevo sender verification:** The **From** address used in each campaign (e.g. `no-reply@bol7.com`) must be **verified** in Brevo. Add and verify it under **Senders & Domains** (or **Senders, Domains & Dedicated IPs**). Otherwise you get `550 Authentication required` for that address.

---

## 1. From field (Sender)

**Source:** Stored per campaign in the backend. The UI sends `from_name` and `from_email` (and optional `sender_id`) when creating/updating a campaign.

| Field         | API key     | Description |
|---------------|-------------|-------------|
| From name     | `from_name` | Display name (e.g. "Marketing Team") |
| From email    | `from_email` | Sender email address |
| Sender ID     | `sender_id` | Optional; for provider-specific sender identity |

- **Current behaviour:** User types From name/email in the campaign form; values are saved on the Campaign model. No separate “sender identities” API yet.
- **Optional later:** You can add a `SenderIdentity` model and an endpoint like `/api/sender-identities/` so users pick from a list; campaigns would then store `sender_id` (FK) or keep free-text `from_name` / `from_email` for overrides.

---

## 2. Schedule (When to send)

**Timers:** Now, Later, or Recurring. All are supported via the same Campaign model.

| API key                 | Type   | Description |
|-------------------------|--------|-------------|
| `schedule_type`         | string | `immediate` = send now, `scheduled` = send at date/time, `recurring` = repeat |
| `scheduled_date`        | date   | Used when `schedule_type` is `scheduled` (YYYY-MM-DD) |
| `scheduled_time`        | time   | Used when `schedule_type` is `scheduled` (HH:mm) |
| `recurrence_frequency`  | string | Used when `schedule_type` is `recurring`: e.g. `daily`, `weekly`, `monthly` |
| `recurrence_time`       | time   | Time of day for each recurrence (HH:mm) |

**Suggested validation (backend):**

- If `schedule_type == 'scheduled'`: require `scheduled_date` and `scheduled_time`.
- If `schedule_type == 'recurring'`: require `recurrence_frequency` and `recurrence_time`.
- Optional: add a `timezone` field later for scheduling in a specific zone.

**Status mapping (frontend currently sends):**

- `immediate` → `status: 'sent'` (or trigger send job)
- `scheduled` → `status: 'scheduled'`
- `recurring` → `status: 'active'`

A separate **scheduler/celery task** should run periodically, find campaigns with `status='scheduled'` and `scheduled_date`/`scheduled_time` in the past (or due), and send them (and for recurring, enqueue the next run).

---

## 3. Audience / Segment

**Design:** One “audience type” plus optional segment or manual list. Extensible for future types (file upload, CRM, etc.).

| API key        | Type   | Description |
|----------------|--------|-------------|
| `audience`     | string | Source of recipients. See values below. |
| `segment`      | string | Segment id or name when `audience` is `segment`. |
| `manual_entry` | string | When `audience` is `manual`, store the list of emails here (e.g. newline- or comma-separated, or JSON array). |

**Recommended `audience` values (align with frontend):**

| Value    | Meaning           | Backend use |
|----------|-------------------|-------------|
| `manual` | Manual entry      | Use `manual_entry` for the list of emails. |
| `segment`| Segment from CDP  | Use `segment` as segment id/name; resolve recipients via CDP/segment API later. |
| `file`   | Upload CSV/Excel  | Store file reference or parsed list; can add `uploaded_file_url` or similar later. |
| `crm`    | CRM integration  | Use `segment` or a CRM-specific id; resolve via CRM API later. |

**Current focus:** Support **manual entry** first:

- Frontend sends `audience: 'manual'` and `manual_entry: 'a@x.com\nb@y.com'` (or your chosen format).
- Backend stores both; when sending, parse `manual_entry` (e.g. split by newline/comma, trim, validate email) and use as recipient list.
- **Room for others:** Keep `audience` and `segment` as generic string fields so you can add segment/file/CRM resolution later without model changes.

**Optional validation:**

- If `audience == 'manual'` and sending immediately (or when running the job), validate that `manual_entry` is non-empty and contains at least one valid email.

---

## 4. Template link

Campaigns can reference an email template:

| API key       | Type | Description |
|---------------|------|-------------|
| `template` | int or null | Id of the EmailTemplate to use for this campaign. Nullable if you allow “custom HTML” without a template. |

When sending, the backend loads `EmailTemplate` by `template`, uses its `content` (and optional merge fields), and sends to the resolved audience.

---

## 5. Quick reference: campaign create/update payload

```json
{
  "campaign_name": "Summer Sale",
  "subject": "20% off",
  "from_name": "Marketing",
  "from_email": "marketing@example.com",
  "sender_id": "",
  "template": 1,
  "audience": "manual",
  "segment": "",
  "manual_entry": "user1@example.com\nuser2@example.com",
  "schedule_type": "immediate",
  "scheduled_date": null,
  "scheduled_time": null,
  "recurrence_frequency": "",
  "recurrence_time": null,
  "track_opens": true,
  "track_clicks": true,
  "unsubscribe_link": true,
  "status": "draft"
}
```

---

## 6. What to implement next (backend)

1. **Scheduler:** A cron or Celery task that:
   - Finds campaigns with `status='scheduled'` and due `scheduled_date`/`scheduled_time`.
   - For `recurring`, finds `status='active'` and runs at `recurrence_time` with `recurrence_frequency`.
   - Resolves recipients (from `manual_entry`, segment API, or file/CRM when added).
   - Loads template by `template`, renders, and calls your email provider (SendGrid, SES, etc.).

2. **Optional:** Sender identities API (`/api/sender-identities/`) and/or validation for `from_email` (format, domain).

3. **Optional:** Segment/CDP and CRM endpoints to resolve `segment` and CRM-based audiences when you add those flows.
