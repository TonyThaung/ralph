# SEO Onboarding Automation PRD

## Summary
Build a production-grade SEO onboarding automation system using n8n + Postgres. The system standardizes intake, access, tracking verification, baseline snapshots, and roadmap setup with strict idempotency rules, outbox leasing, per-item access tracking, deterministic PM adapter IDs, and explicit payload contracts.

## Goals
- Prevent duplicate side effects (emails, webhooks, PM tasks).
- Prevent half-failed runs (state updates without notifications or vice versa).
- Ensure deterministic dedupe for internal and external events.
- Track access per item with accurate reminders and escalations.
- Provide a reusable scaffold with schemas, SQL, and workflow JSON.

## Non-Goals
- Full production OAuth flows.
- Bidirectional PM sync (PM is projection only).
- CRM connectors beyond webhook-only v1.

## Scope
- n8n workflows for orchestrator, intake, reminders, notification hub, PM adapters, tracking verification, baseline snapshot, roadmap generator.
- Postgres schema for clients, events, outbox, access items, external refs, baseline snapshots.
- Schemas, templates, validation scripts, and registries.

## States and Events
- State naming: `state.<noun_or_adjective>`
- Event naming: `event.<verb_past_tense_or_completed>`

## Event Envelope
- correlation_id optional for external events; orchestrator fills from onboarding_clients if missing

## Timezone
- All stored timestamps are UTC.
- Optional client_timezone is display only.

## Versioning
- schema_version: onboarding record schema
- event_schema_version: event envelope schema
- event_version: event-type payload version
- outbox_payload_version: outbox payload version per kind

## Idempotency Rules
- Internal events: require event_id (UUID), unique index.
- External events: require dedupe_key and stable_source_id, unique index.
- dedupe_key = sha256(client_id + event_type + stable_source_id + canonical_payload_subset)

### Canonical payload subset
1) Remove keys matching: timestamp, sent_at, received_at, nonce, signature, attempt, retry_count
2) Normalize arrays (sort when order does not matter)
3) Trim whitespace; normalize casing for IDs/emails where applicable
4) Normalize numeric strings to numbers where schema expects numeric
5) Normalize timestamps to ISO 8601 UTC
6) JSON serialize with sorted keys and stable separators

## Outbox Pattern
- Orchestrator writes outbox rows only.
- Consumers select rows where status in (pending, failed) and next_retry_at <= now().
- Lease: set status=sending, locked_at, lock_owner, lock_expires_at = now + lease_seconds.
- Recovery: expired sending rows return to pending.
- Failure: status=failed, attempts++, next_retry_at set via backoff formula.
- Success: status=sent, sent_at set.

### Backoff defaults
- lease_seconds = 300
- backoff_base_seconds = 30
- backoff_cap_seconds = 3600
- backoff_jitter_seconds = 30
- delay = min(backoff_base_seconds * 2^attempt, backoff_cap_seconds) + rand(0, backoff_jitter_seconds)
- attempts start at 0 and increment before scheduling next retry

## Side-effect Idempotency
- body_hash = sha256(UTF-8 JSON with sorted keys and stable separators) of the actual body sent
- side_effect_key = sha256(kind + client_id + side_effect_scope)
- side_effect_scope by kind:
  - email: template_key|to|scope_tag (scope_tag required for recurring sends, e.g. reminder_seq)
  - webhook: url|body_hash
  - pm_task: system|internal_object_id|action
  - internal_alert: severity|message_hash

## Downstream Idempotency
- webhook: Idempotency-Key, X-Correlation-Id, X-Event-Id headers required.
- pm_task: upsert via onboarding_external_refs.
- email: Message-ID derived from side_effect_key and X-Idempotency-Key; store provider message id if available.

## Access Items
- access_item_keys.json is the source of truth.
- On intake or state.signed, create access items for all keys with status=missing.
- due_at = next_reminder_at (moves after each reminder).
- escalation_at is fixed.
- Stop reminders once verified_at set or status is complete.

## Source of Truth
- Database is canonical. PM tools are projections only.

## External Client ID Rule
- External events must include system-issued client_id.

## Success Metrics
- Time-to-access
- SLA hit rate
- Duplicate side-effect rate
- Manual intervention rate
- Stuck rate

## Deliverables
- automation/ scaffolding with schemas, SQL, templates, workflows, validators
- prd.json with user stories
