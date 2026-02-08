-- Required for sha256/digest used by dedupe_key/side_effect_key helpers.
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS onboarding_clients (
  id UUID PRIMARY KEY,
  client_name TEXT NOT NULL,
  primary_contact_name TEXT,
  primary_contact_email TEXT,
  primary_domain TEXT,
  delivery_owner_name TEXT,
  delivery_owner_email TEXT,
  scope_doc_url TEXT,
  sow_url TEXT,
  billing_terms_summary TEXT,
  billing_terms_url TEXT,
  deliverables_json JSONB,
  credential_vault_ref TEXT,
  schema_version TEXT NOT NULL,
  state_machine_version TEXT NOT NULL,
  correlation_id TEXT NOT NULL,
  current_state TEXT NOT NULL,
  state_entered_at TIMESTAMPTZ NOT NULL,
  next_action_at TIMESTAMPTZ,
  last_event_at TIMESTAMPTZ,
  client_timezone TEXT,
  ready_to_deliver BOOLEAN NOT NULL DEFAULT false,
  ready_to_deliver_blockers JSONB NOT NULL DEFAULT '[]'::jsonb,
  ready_to_deliver_checked_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS onboarding_clients_correlation_id_uq
  ON onboarding_clients(correlation_id);

CREATE INDEX IF NOT EXISTS onboarding_clients_state_next_action_idx
  ON onboarding_clients(current_state, next_action_at);

CREATE TABLE IF NOT EXISTS onboarding_events (
  id BIGSERIAL PRIMARY KEY,
  event_id UUID,
  dedupe_key TEXT,
  correlation_id TEXT,
  event_type TEXT NOT NULL,
  client_id UUID NOT NULL REFERENCES onboarding_clients(id),
  source_type TEXT NOT NULL,
  source TEXT,
  stable_source_id TEXT,
  event_schema_version TEXT NOT NULL,
  event_version TEXT NOT NULL,
  occurred_at TIMESTAMPTZ NOT NULL,
  received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  processed_at TIMESTAMPTZ,
  canonical_payload JSONB,
  payload JSONB,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS onboarding_events_event_id_uq
  ON onboarding_events(event_id)
  WHERE event_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS onboarding_events_dedupe_key_uq
  ON onboarding_events(dedupe_key)
  WHERE dedupe_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS onboarding_outbox (
  id BIGSERIAL PRIMARY KEY,
  event_id UUID,
  client_id UUID NOT NULL REFERENCES onboarding_clients(id),
  kind TEXT NOT NULL,
  payload JSONB NOT NULL,
  outbox_payload_version TEXT NOT NULL,
  status TEXT NOT NULL,
  attempts INT NOT NULL DEFAULT 0,
  next_retry_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  sent_at TIMESTAMPTZ,
  last_error TEXT,
  last_error_at TIMESTAMPTZ,
  side_effect_key TEXT,
  lock_owner TEXT,
  locked_at TIMESTAMPTZ,
  lock_expires_at TIMESTAMPTZ,
  priority INT NOT NULL DEFAULT 0
);

CREATE UNIQUE INDEX IF NOT EXISTS onboarding_outbox_side_effect_uq
  ON onboarding_outbox(side_effect_key)
  WHERE side_effect_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS onboarding_outbox_status_next_retry_idx
  ON onboarding_outbox(status, next_retry_at);

CREATE INDEX IF NOT EXISTS onboarding_outbox_lock_exp_idx
  ON onboarding_outbox(lock_expires_at);

CREATE TABLE IF NOT EXISTS onboarding_access_items (
  client_id UUID NOT NULL REFERENCES onboarding_clients(id),
  item_key TEXT NOT NULL,
  status TEXT NOT NULL,
  requested_at TIMESTAMPTZ,
  due_at TIMESTAMPTZ,
  escalation_at TIMESTAMPTZ,
  last_reminded_at TIMESTAMPTZ,
  reminder_count INT NOT NULL DEFAULT 0,
  client_confirmed_at TIMESTAMPTZ,
  client_confirmed_by TEXT,
  verified_at TIMESTAMPTZ,
  notes TEXT,
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now(),
  PRIMARY KEY (client_id, item_key),
  CHECK (item_key ~ '^[a-z0-9_]+$')
);

CREATE INDEX IF NOT EXISTS onboarding_access_due_idx
  ON onboarding_access_items(due_at);

-- One-click confirmation tokens (stable per client + item).
-- Used by email "Mark Done" links. Token is unguessable (UUID) and expires.
CREATE TABLE IF NOT EXISTS onboarding_access_tokens (
  client_id UUID NOT NULL REFERENCES onboarding_clients(id),
  item_key TEXT NOT NULL,
  token UUID UNIQUE NOT NULL DEFAULT gen_random_uuid(),
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ,
  revoked_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now(),
  PRIMARY KEY (client_id, item_key),
  CHECK (item_key ~ '^[a-z0-9_]+$')
);

CREATE INDEX IF NOT EXISTS onboarding_access_tokens_expires_idx
  ON onboarding_access_tokens(expires_at);

CREATE TABLE IF NOT EXISTS onboarding_external_refs (
  client_id UUID NOT NULL REFERENCES onboarding_clients(id),
  system TEXT NOT NULL,
  internal_object_type TEXT NOT NULL,
  internal_object_id TEXT NOT NULL,
  external_object_id TEXT NOT NULL,
  updated_at TIMESTAMPTZ DEFAULT now(),
  PRIMARY KEY (client_id, system, internal_object_type, internal_object_id)
);

CREATE TABLE IF NOT EXISTS baseline_snapshots (
  id BIGSERIAL PRIMARY KEY,
  client_id UUID NOT NULL REFERENCES onboarding_clients(id),
  source TEXT NOT NULL,
  captured_at TIMESTAMPTZ NOT NULL,
  payload JSONB NOT NULL
);

-- Idempotent upgrade helpers (safe to re-run on existing installs)
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS primary_contact_name TEXT;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS primary_contact_email TEXT;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS primary_domain TEXT;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS delivery_owner_name TEXT;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS delivery_owner_email TEXT;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS scope_doc_url TEXT;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS sow_url TEXT;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS billing_terms_summary TEXT;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS billing_terms_url TEXT;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS deliverables_json JSONB;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS credential_vault_ref TEXT;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS ready_to_deliver BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS ready_to_deliver_blockers JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE onboarding_clients ADD COLUMN IF NOT EXISTS ready_to_deliver_checked_at TIMESTAMPTZ;

ALTER TABLE onboarding_access_items ADD COLUMN IF NOT EXISTS client_confirmed_at TIMESTAMPTZ;
ALTER TABLE onboarding_access_items ADD COLUMN IF NOT EXISTS client_confirmed_by TEXT;

ALTER TABLE onboarding_access_tokens ADD COLUMN IF NOT EXISTS revoked_at TIMESTAMPTZ;
