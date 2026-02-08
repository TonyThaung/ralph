# SEO Onboarding Automation

This scaffold defines a production-grade onboarding state machine for SEO agencies.

## Directory Layout
- config/: state machine and defaults
- schemas/: JSON schema contracts
- sql/: Postgres DDL
- templates/: email and payload templates, registries
- workflows/: n8n workflow JSON
- scripts/: validation scripts


## Import into n8n
- In n8n, use "Import from file" and select the JSON file in automation/workflows/.
- Validate node configuration and replace credential placeholders.
- Keep workflows inactive until environment variables and Postgres schema are applied.

## Email Delivery (Gmail OAuth, SMTP, or Resend)
The default `workflows/notify_email_webhook.json` sends email using the n8n Gmail node (OAuth2).

If you cannot or do not want to use Gmail OAuth:
- SMTP can work, but many cloud hosts block outbound SMTP (ports 25/465/587).
- Resend is usually the lowest-friction option on hosted platforms.

Resend env vars (optional):
- `RESEND_API_KEY`
- `RESEND_FROM` (must be a verified sender in Resend)

## Core Rules
- Database is source of truth; PM tools are projections only.
- All timestamps stored in UTC.
- Internal events use event_id for dedupe; external events use dedupe_key.
- All side effects are written to outbox; no direct external sends from orchestrator.
- Postgres schema enables `pgcrypto` for sha256/digest helpers.

## Event Envelope
- event_id required for internal events
- dedupe_key required for external events
- correlation_id optional for external events; orchestrator fills from onboarding_clients if missing
- occurred_at is real-world event time

## Canonical Payload Subset
1) Remove keys: timestamp, sent_at, received_at, nonce, signature, attempt, retry_count
2) Normalize arrays (sort when order is irrelevant)
3) Trim whitespace; normalize casing for IDs/emails
4) Normalize numeric strings to numbers when schema expects numeric
5) Normalize timestamps to ISO 8601 UTC
6) JSON serialize with sorted keys and stable separators

## Stable Source ID Examples
- typeform:submission:<id>
- hubspot:deal:<id>
- manual:<uuid>
- crm_webhook:<external_event_id>

## Outbox Pattern
- Consumers select rows where status IN ('pending','failed') and next_retry_at <= now().
- Lease: set status=sending, locked_at, lock_owner, lock_expires_at = now + lease_seconds.
- Recovery: expired sending rows return to pending.
- Failure: set status=failed, attempts++, next_retry_at with backoff.
- Success: set status=sent and sent_at.

### Retry Defaults (env.example)
- lease_seconds = 300
- backoff_base_seconds = 30
- backoff_cap_seconds = 3600
- backoff_jitter_seconds = 30
- delay = min(base * 2^attempt, cap) + rand(0, jitter)
- attempts start at 0 and increment before scheduling next retry

### Unknown Outbox Version
- Unknown outbox_payload_version -> status=dead and emit internal_alert

## Side-effect Idempotency
- side_effect_key = sha256(kind + client_id + side_effect_scope)
- side_effect_scope by kind:
  - email: template_key|to|scope_tag (scope_tag required for recurring sends, e.g. reminder_seq)
  - webhook: url|body_hash
  - pm_task: system|internal_object_id|action
  - internal_alert: severity|message_hash

### Webhook body_hash
- sha256(UTF-8 JSON with sorted keys and stable separators) of the actual body sent

## Downstream Idempotency
- webhook: Idempotency-Key, X-Correlation-Id, X-Event-Id headers
- pm_task: upsert with onboarding_external_refs
- email: best-effort only (an outbox crash after send, before mark-sent can still duplicate)

## External Client ID Rule
- External events must include system-issued client_id.

## Access Items
- Registry: templates/access_item_keys.json
- On intake, create access items for all keys with status=missing.
- due_at is the next reminder time; move it after each reminder.
- escalation_at is fixed.
- Stop reminders when verified_at is set or status is complete.

## One-Click "Mark Done" Links (No Portal)
Clients can confirm they granted access by clicking "Mark Done" links inside the email checklist.

How it works:
- `notify_email_webhook` upserts stable tokens in `onboarding_access_tokens` for each missing access item.
- The email includes one "Mark Done" link per item:
  - `/webhook/onboarding/access/confirm?token=<uuid>`
- Clicking the link:
  - marks that item complete (`verified_at` set)
  - updates `onboarding_clients.next_action_at`
  - when all items are complete, triggers `event.access_completed`

Important:
- This confirms completion (client-reported). It does not automatically verify permissions.
- Tokens expire (default 30 days). Resending the email extends expiry without rotating tokens.

## PM Task Routing
- pm_task consumer routes strictly by payload.system.

## PM Adapters (Current Scaffold Behavior)
The adapter workflows in `workflows/adapters/` are safe defaults for E2E testing:
- They generate a deterministic mock `external_object_id` and upsert `onboarding_external_refs`.
- They do not call Notion/ClickUp/Asana APIs yet.

When you are ready, replace the “mock upsert” Code node with real API upserts and keep the external ref upsert unchanged.

## Task and Access Key Registries
- task_keys.json and access_item_keys.json are append-only without migrations.
- Validators fail if templates reference unknown keys.

## Metrics
- Time-to-access
- SLA hit rate
- Duplicate side-effect rate
- Manual intervention rate = any internal_alert(severity=error) OR any outbox row in dead
- Stuck rate = any outbox row in sending past lease recovery > 3 times OR access item overdue > 7 days

## ASCII Flow
signed -> intake_received -> access_complete -> tracking_verified -> baseline_done -> roadmap_delivered -> execution_started
        |
        +-> access_checklist_sent -> reminder_sent -> escalation_sent

## SQL Queries

### Stuck Outbox
```sql
SELECT * FROM onboarding_outbox
WHERE status='sending' AND lock_expires_at < now();
```

### Dead Outbox
```sql
SELECT * FROM onboarding_outbox WHERE status='dead';
```

### Overdue Access Items
```sql
SELECT * FROM onboarding_access_items
WHERE status != 'complete' AND escalation_at < now();
```

## Replay Procedures

### Replay Event
Insert a new event row and let the orchestrator process it. Ensure dedupe rules are respected.

### Requeue Dead Outbox Row
```sql
UPDATE onboarding_outbox
SET status='pending', attempts=0, next_retry_at=now()
WHERE id = <id>;
```

## Validation
```bash
python3 -m venv .venv
.venv/bin/pip install -r automation/scripts/requirements.txt
.venv/bin/python automation/scripts/validate_schemas.py
.venv/bin/python automation/scripts/validate_workflows.py
```

## E2E Runner
Import `automation/workflows/seo_onboarding_e2e_runner.json`.

Defaults:
- Uses `N8N_BASE_URL` to call the intake + orchestrator webhooks.
- If `NOTIFY_WORKFLOW_ID` is set, it executes the notify workflow twice for deterministic outbox processing.
- If `NOTIFY_WORKFLOW_ID` is not set, it falls back to waiting for the scheduled notify run.

## Test Harness
Import `automation/workflows/test_harness.json` and set `N8N_BASE_URL` if your n8n base URL differs.
Run the workflow to:
- POST a sample intake payload
- Wait 5 seconds
- Query Postgres to confirm client and access items were created
