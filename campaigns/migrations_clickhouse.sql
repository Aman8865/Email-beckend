-- ===========================================================================
-- ClickHouse Schema for No-Auth Email Campaign Backend
-- Database: email_noauth_db
-- All timestamps: DateTime64(3, 'UTC') — millisecond precision, UTC explicit
--
-- No-auth backend: no user_id column anywhere (single global bucket).
-- Naming convention:
--   - email_campaigns uses `campaign_id` as primary identifier (not `id`)
--   - email_messagein / email_messageout have NO separate `id` column;
--     row identity is the composite (campaign_id, recipient_email).
-- ===========================================================================

CREATE DATABASE IF NOT EXISTS email_noauth_db;

-- ---------------------------------------------------------------------------
-- Table 1: email_campaigns — Campaign master records
-- Engine: ReplacingMergeTree(version) — handles updates by keeping latest version
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS email_noauth_db.email_campaigns (
    campaign_id         UUID DEFAULT generateUUIDv4(),
    campaign_name       String,
    subject             String,
    template_id         Int64 DEFAULT 0,
    from_name           String DEFAULT '',
    from_email          String DEFAULT '',
    reply_to            String DEFAULT '',
    sender_id           String DEFAULT '',
    schedule_type       Enum8('immediate'=1, 'scheduled'=2, 'recurring'=3) DEFAULT 'immediate',
    scheduled_at        Nullable(DateTime64(3, 'UTC')),
    status              Enum8('draft'=1, 'queued'=2, 'sending'=3, 'complete'=4, 'failed'=5, 'scheduled'=6, 'deleted'=7) DEFAULT 'draft',
    owner_id            Int64 DEFAULT 0,
    user_id             UUID DEFAULT toUUID('00000000-0000-0000-0000-000000000000'),
    email_count         UInt32 DEFAULT 0,
    created_at          DateTime64(3, 'UTC') DEFAULT toDateTime64(now('UTC'), 3, 'UTC'),
    updated_at          DateTime64(3, 'UTC') DEFAULT toDateTime64(now('UTC'), 3, 'UTC'),
    version             UInt64 DEFAULT 1,
    INDEX idx_status status TYPE set(0) GRANULARITY 4
)
ENGINE = ReplacingMergeTree(version)
ORDER BY (campaign_id, created_at);

-- ---------------------------------------------------------------------------
-- Table 2: email_messageout — Per-recipient send archive (final results).
-- Composite identity: (campaign_id, recipient_email). No separate `id`.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS email_noauth_db.email_messageout (
    campaign_id         UUID,
    recipient_email     String,
    subject             String DEFAULT '',
    body_html           String DEFAULT '',
    from_email          String DEFAULT '',
    from_name           String DEFAULT '',
    status              Enum8('queued'=1, 'sent'=2, 'failed'=3, 'bounced'=4, 'retrying'=5, 'skipped'=6) DEFAULT 'queued',
    error_message       String DEFAULT '',
    created_at          DateTime64(3, 'UTC') DEFAULT toDateTime64(now('UTC'), 3, 'UTC'),
    sent_at             Nullable(DateTime64(3, 'UTC')),
    INDEX idx_email recipient_email TYPE bloom_filter GRANULARITY 4,
    INDEX idx_status status TYPE set(0) GRANULARITY 4
)
ENGINE = MergeTree()
ORDER BY (campaign_id, created_at, recipient_email)
PARTITION BY toYYYYMM(created_at);

-- ---------------------------------------------------------------------------
-- Table 3: email_messagein — Live PENDING queue for outbound recipients.
-- Composite identity: (campaign_id, recipient_email). No separate `id`.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS email_noauth_db.email_messagein (
    campaign_id         UUID,
    recipient_email     String,
    subject             String DEFAULT '',
    body_html           String DEFAULT '',
    from_email          String DEFAULT '',
    from_name           String DEFAULT '',
    status              Enum8('PENDING'=1, 'PROCESSING'=2, 'RETRYING'=9) DEFAULT 'PENDING',
    retry_count         UInt8 DEFAULT 0,
    created_at          DateTime64(3, 'UTC') DEFAULT toDateTime64(now('UTC'), 3, 'UTC'),
    INDEX idx_email recipient_email TYPE bloom_filter GRANULARITY 4,
    INDEX idx_status status TYPE set(0) GRANULARITY 4
)
ENGINE = MergeTree()
ORDER BY (campaign_id, created_at)
PARTITION BY toYYYYMM(created_at);
