#!/usr/bin/env python3
"""
Core-pass end-to-end test runner for the SEO onboarding automation.

This script targets a live n8n + Postgres environment and verifies:
- Intake creates client + access items + intake event + access-request outbox row
- Outbox consumer (notify_email_webhook) processes the email row and generates access tokens
- Scanner-safe access confirmation flow (GET read-only, POST mutating)
- Orchestrator-owned gating: access must be VERIFIED before access_complete; ready_to_deliver blocks execution
- State machine happy path transitions through execution_started

Secrets are read from env or local files in /tmp (do not print them).
"""

from __future__ import annotations

import json
import os
import random
import string
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

import psycopg


def _read_secret_file(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _rand_suffix(n: int = 8) -> str:
    return "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(n))


@dataclass(frozen=True)
class Env:
    n8n_base_url: str
    n8n_api_key: str
    database_url: str

    workflow_id_intake: str
    workflow_id_orchestrator: str
    workflow_id_notify: str

    # webhook paths
    path_intake: str
    path_orchestrator: str
    path_confirm_get: str
    path_confirm_submit: str
    path_verify: str


def load_env() -> Env:
    n8n_base_url = os.environ.get("N8N_BASE_URL") or "https://dockern8nion8nion8n11225-production.up.railway.app"
    n8n_api_key = os.environ.get("N8N_API_KEY") or _read_secret_file("/tmp/n8n_public_api_jwt.txt") or ""
    database_url = os.environ.get("DATABASE_URL") or _read_secret_file("/tmp/seo_onboarding_db_url.txt") or ""

    if not n8n_api_key:
        raise RuntimeError("Missing N8N_API_KEY (env) and /tmp/n8n_public_api_jwt.txt not found.")
    if not database_url:
        raise RuntimeError("Missing DATABASE_URL (env) and /tmp/seo_onboarding_db_url.txt not found.")

    # Defaults from current deployed environment (override via env if needed)
    workflow_id_intake = os.environ.get("WORKFLOW_ID_INTAKE") or "ztBlltYHFV1rNQl4"
    workflow_id_orchestrator = os.environ.get("WORKFLOW_ID_ORCHESTRATOR") or "q1OjTpx1JRfcEzeD"
    workflow_id_notify = os.environ.get("WORKFLOW_ID_NOTIFY") or "p1YyOpgc14CbN7DS"

    return Env(
        n8n_base_url=n8n_base_url.rstrip("/"),
        n8n_api_key=n8n_api_key,
        database_url=database_url,
        workflow_id_intake=workflow_id_intake,
        workflow_id_orchestrator=workflow_id_orchestrator,
        workflow_id_notify=workflow_id_notify,
        path_intake="onboarding/intake",
        path_orchestrator="onboarding/event",
        path_confirm_get="onboarding/access/confirm",
        path_confirm_submit="onboarding/access/confirm/submit",
        path_verify="onboarding/access/verify",
    )


def http_request(
    method: str,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[bytes] = None,
    timeout_s: int = 30,
) -> Tuple[int, Dict[str, str], bytes]:
    req = urllib.request.Request(url, method=method.upper())
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if body is not None:
        req.data = body
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            data = resp.read()
            return status, resp_headers, data
    except urllib.error.HTTPError as e:
        status = e.code
        resp_headers = {k.lower(): v for k, v in e.headers.items()}
        data = e.read()
        return status, resp_headers, data


def http_json(method: str, url: str, payload: Any, headers: Dict[str, str]) -> Tuple[int, Dict[str, str], Any]:
    body = json.dumps(payload).encode("utf-8")
    h = dict(headers)
    h["Content-Type"] = "application/json"
    status, resp_headers, data = http_request(method, url, headers=h, body=body)
    try:
        decoded = json.loads(data.decode("utf-8") or "null")
    except Exception:
        decoded = data.decode("utf-8", errors="replace")
    return status, resp_headers, decoded


def activate_workflow(env: Env, workflow_id: str) -> None:
    url = f"{env.n8n_base_url}/api/v1/workflows/{workflow_id}/activate"
    status, _, data = http_request(
        "POST",
        url,
        headers={"X-N8N-API-KEY": env.n8n_api_key, "Content-Type": "application/json"},
        body=b"{}",
        timeout_s=30,
    )
    if status not in (200, 204):
        raise RuntimeError(f"Failed to activate workflow {workflow_id}: status={status} body={data[:400]!r}")


def webhook_url(env: Env, path: str) -> str:
    # Production webhooks use /webhook/<path>
    return f"{env.n8n_base_url}/webhook/{path.lstrip('/')}"


def db_connect(env: Env) -> psycopg.Connection:
    # Railway often needs sslmode=require; keep whatever DATABASE_URL includes.
    return psycopg.connect(env.database_url)


def db_one(conn: psycopg.Connection, sql: str, params: Tuple[Any, ...] = ()) -> Any:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        return row


def db_all(conn: psycopg.Connection, sql: str, params: Tuple[Any, ...] = ()) -> list:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


class TestFailure(Exception):
    pass


def assert_true(cond: bool, msg: str) -> None:
    if not cond:
        raise TestFailure(msg)


def wait_for(
    fn,
    *,
    timeout_s: int,
    interval_s: float = 5.0,
    desc: str,
) -> Any:
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(interval_s)
    raise TestFailure(f"Timeout waiting for: {desc}. Last={last!r}")


def main() -> int:
    env = load_env()

    # Ensure the core workflows are active so production webhooks + schedules run.
    for wf in (env.workflow_id_orchestrator, env.workflow_id_intake, env.workflow_id_notify):
        activate_workflow(env, wf)

    # Step 1: Intake (positive path).
    corr = f"corepass-{int(time.time())}-{_rand_suffix(6)}"
    contact_email = f"corepass+{_rand_suffix(6)}@example.com"
    intake_payload: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "state_machine_version": "1.0.0",
        "correlation_id": corr,
        "client_name": f"CorePass Client {corr}",
        "primary_contact": {"name": "CorePass Contact", "email": contact_email},
        "delivery_owner": {"name": "Owner", "email": "owner@example.com"},
        # Ready-to-deliver checklist fields (we satisfy these immediately; access verification remains pending).
        "scope_doc_url": "https://docs.google.com/document/d/EXAMPLE",
        "billing_terms_summary": "Monthly retainer; net 15",
        "deliverables": ["audit", "roadmap", "reporting"],
        "credential_vault_ref": "1password:shared-vault:client-corepass",
    }
    status, _, intake_resp = http_json(
        "POST",
        webhook_url(env, env.path_intake),
        intake_payload,
        headers={},
    )
    assert_true(status == 200, f"Intake webhook failed: status={status} resp={intake_resp!r}")
    assert_true(isinstance(intake_resp, dict), f"Unexpected intake response: {type(intake_resp)} {intake_resp!r}")
    client_id = intake_resp.get("client_id")
    if not (client_id and isinstance(client_id, str)):
        # Some deployments respond with orchestrator stats (inserted/updated) instead of the Insert Client row.
        # Use correlation_id as the stable lookup.
        with db_connect(env) as conn:
            r = db_one(conn, "SELECT id::text FROM onboarding_clients WHERE correlation_id=%s", (corr,))
        assert_true(r and r[0], f"Could not resolve client_id by correlation_id={corr!r}. intake_resp={intake_resp!r}")
        client_id = r[0]

    # Step 1b: Intake negative path (ownership required).
    # Some n8n deployments always respond 200 for webhooks even when RespondToWebhook sets another code.
    # We enforce the hard gate by asserting the client row is NOT created and the body contains errors.
    bad_corr = corr + "-bad-owner"
    bad_payload = dict(intake_payload)
    bad_payload.pop("delivery_owner", None)
    bad_payload["correlation_id"] = bad_corr
    status_bad, _, bad_resp = http_json("POST", webhook_url(env, env.path_intake), bad_payload, headers={})
    assert_true(status_bad == 200, f"Unexpected HTTP status for bad intake (expected 200 in this env): {status_bad}")
    assert_true(isinstance(bad_resp, dict), f"Unexpected bad intake response type: {type(bad_resp)}")
    assert_true(bad_resp.get("_has_errors") is True, f"Expected _has_errors=true for bad intake; got {bad_resp!r}")
    errs = bad_resp.get("_errors") or []
    assert_true(any("delivery_owner.email" in str(e) for e in errs), f"Expected owner error in _errors; got {errs!r}")
    with db_connect(env) as conn:
        rbad = db_one(conn, "SELECT COUNT(*) FROM onboarding_clients WHERE correlation_id=%s", (bad_corr,))
    assert_true(rbad and rbad[0] == 0, "Bad intake must not create onboarding_clients row.")

    with db_connect(env) as conn:
        # Confirm client inserted and is in intake_received state.
        row = db_one(
            conn,
            "SELECT current_state, ready_to_deliver, ready_to_deliver_blockers FROM onboarding_clients WHERE id=%s::uuid",
            (client_id,),
        )
        assert_true(row is not None, "Client not found in onboarding_clients after intake.")
        current_state, ready_to_deliver, blockers = row
        assert_true(current_state in ("state.signed", "state.intake_received"), f"Unexpected state after intake: {current_state}")
        # We intentionally expect not-ready (access not verified yet).
        assert_true(ready_to_deliver is False, f"Expected ready_to_deliver=false after intake; got {ready_to_deliver}")
        assert_true(isinstance(blockers, list), f"ready_to_deliver_blockers should be JSON array; got {blockers!r}")
        assert_true(any(str(b).startswith("access_unverified:") for b in blockers), f"Expected access_unverified blockers; got {blockers!r}")

        # Ensure access items exist.
        items = db_all(
            conn,
            "SELECT item_key, status, client_confirmed_at, verified_at FROM onboarding_access_items WHERE client_id=%s::uuid ORDER BY item_key",
            (client_id,),
        )
        assert_true(len(items) >= 5, f"Expected >=5 access items; got {len(items)}")

        # Step 2: Gate test. execution_started must be blocked while not ready.
        exec_event = {
            "event_id": None,
            "dedupe_key": None,
            "event_type": "event.execution_started",
            "client_id": client_id,
            "correlation_id": None,
            "source_type": "external",
            "source": "core_pass_test",
            "stable_source_id": f"core_pass:execution_attempt_not_ready:{client_id}",
            "occurred_at": _utc_now_iso(),
            "received_at": _utc_now_iso(),
            "event_schema_version": "1.0.0",
            "event_version": "1.0.0",
            "canonical_payload": {"note": "attempt before ready"},
            "payload": {"note": "attempt before ready"},
        }
        status_evt, _, _ = http_json("POST", webhook_url(env, env.path_orchestrator), exec_event, headers={})
        assert_true(status_evt == 200, f"Orchestrator webhook failed: status={status_evt}")

        row2 = db_one(conn, "SELECT current_state FROM onboarding_clients WHERE id=%s::uuid", (client_id,))
        assert_true(row2 and row2[0] != "state.execution_started", "execution_started should be blocked when not ready.")

        # Access gate test: access_completed should be blocked until verified.
        access_completed = dict(exec_event)
        access_completed["event_type"] = "event.access_completed"
        access_completed["stable_source_id"] = f"core_pass:access_completed_not_verified:{client_id}"
        access_completed["canonical_payload"] = {"note": "attempt access_complete before verification"}
        access_completed["payload"] = {"note": "attempt access_complete before verification"}
        status_ac, _, _ = http_json("POST", webhook_url(env, env.path_orchestrator), access_completed, headers={})
        assert_true(status_ac == 200, f"access_completed attempt failed to POST: status={status_ac}")
        row3 = db_one(conn, "SELECT current_state FROM onboarding_clients WHERE id=%s::uuid", (client_id,))
        assert_true(row3 and row3[0] != "state.access_complete", "access_complete must be blocked until access is verified.")

    # Step 3: Wait for outbox email to be processed and tokens to exist.
    def _outbox_access_request_sent() -> Optional[dict]:
        with db_connect(env) as conn:
            r = db_one(
                conn,
                """
                SELECT status, attempts, last_error
                FROM onboarding_outbox
                WHERE client_id=%s::uuid
                  AND kind='email'
                  AND payload->>'template_key'='access_request'
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (client_id,),
            )
            if not r:
                return None
            status, attempts, last_error = r
            if status == "sent":
                return {"status": status, "attempts": attempts, "last_error": last_error}
            if status in ("failed", "dead"):
                raise TestFailure(f"Outbox email ended in {status} attempts={attempts} err={last_error!r}")
            return None

    wait_for(_outbox_access_request_sent, timeout_s=240, interval_s=10, desc="access_request email to be sent")

    def _tokens_ready() -> Optional[int]:
        with db_connect(env) as conn:
            r = db_one(conn, "SELECT COUNT(*) FROM onboarding_access_tokens WHERE client_id=%s::uuid", (client_id,))
            if not r:
                return None
            if r[0] >= 5:
                return int(r[0])
            return None

    wait_for(_tokens_ready, timeout_s=180, interval_s=10, desc="access tokens to exist (created by notify consumer)")

    with db_connect(env) as conn:
        tok_row = db_one(
            conn,
            "SELECT token::text, used_at FROM onboarding_access_tokens WHERE client_id=%s::uuid AND item_key='ga4_access'",
            (client_id,),
        )
        assert_true(tok_row is not None, "Missing ga4_access token row.")
        token, used_at_before = tok_row
        assert_true(used_at_before is None, f"Expected token unused; used_at={used_at_before}")

        ai_row = db_one(
            conn,
            "SELECT status, client_confirmed_at, verified_at FROM onboarding_access_items WHERE client_id=%s::uuid AND item_key='ga4_access'",
            (client_id,),
        )
        assert_true(ai_row is not None, "Missing ga4_access access item row.")
        status_before, client_conf_before, verified_before = ai_row
        assert_true(status_before in ("missing", "requested"), f"Unexpected initial access status: {status_before}")
        assert_true(client_conf_before is None and verified_before is None, "Access item unexpectedly already confirmed/verified.")

    # Step 4: Scanner safety. GET must not mutate.
    confirm_get_url = webhook_url(env, env.path_confirm_get) + "?" + urllib.parse.urlencode({"token": token})
    status_get, hdrs_get, body_get = http_request("GET", confirm_get_url, headers={}, timeout_s=30)
    assert_true(status_get == 200, f"Confirm GET failed: status={status_get}")
    ct = hdrs_get.get("content-type", "")
    assert_true("text/html" in ct, f"Confirm GET should return HTML; content-type={ct!r}")
    assert_true(b"<form" in body_get.lower(), "Confirm GET page should include a <form> for POST submit.")

    with db_connect(env) as conn:
        tok_row2 = db_one(
            conn,
            "SELECT used_at FROM onboarding_access_tokens WHERE client_id=%s::uuid AND item_key='ga4_access'",
            (client_id,),
        )
        ai_row2 = db_one(
            conn,
            "SELECT status, client_confirmed_at, verified_at FROM onboarding_access_items WHERE client_id=%s::uuid AND item_key='ga4_access'",
            (client_id,),
        )
        assert_true(tok_row2 and tok_row2[0] is None, "GET confirm must not mark token used.")
        assert_true(ai_row2 and ai_row2[0] == status_before, "GET confirm must not mutate access item.")

    # Step 5: POST submit (mutating).
    submit_url = webhook_url(env, env.path_confirm_submit)
    form = urllib.parse.urlencode({"token": token}).encode("utf-8")
    status_post, hdrs_post, body_post = http_request(
        "POST",
        submit_url,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body=form,
        timeout_s=30,
    )
    assert_true(status_post == 200, f"Confirm submit POST failed: status={status_post} body={body_post[:300]!r}")
    ct2 = hdrs_post.get("content-type", "")
    assert_true("text/html" in ct2 or "text/plain" in ct2, f"Submit should return HTML/text; content-type={ct2!r}")

    with db_connect(env) as conn:
        used_at_after = db_one(
            conn,
            "SELECT used_at FROM onboarding_access_tokens WHERE client_id=%s::uuid AND item_key='ga4_access'",
            (client_id,),
        )[0]
        assert_true(used_at_after is not None, "POST submit must mark token used_at.")
        st, client_conf_at, ver_at = db_one(
            conn,
            "SELECT status, client_confirmed_at, verified_at FROM onboarding_access_items WHERE client_id=%s::uuid AND item_key='ga4_access'",
            (client_id,),
        )
        assert_true(st == "client_confirmed", f"Expected status client_confirmed after submit; got {st}")
        assert_true(client_conf_at is not None and ver_at is None, "Submit should set client_confirmed_at but not verified_at.")

    # Step 6: Verify all access items (simulated verifier).
    access_keys = ["ga4_access", "gsc_access", "gtm_access", "cms_access", "dns_access"]
    for k in access_keys:
        status_v, _, resp_v = http_json(
            "POST",
            webhook_url(env, env.path_verify),
            {"client_id": client_id, "item_key": k, "verified_by": "core_pass_test"},
            headers={},
        )
        assert_true(status_v == 200, f"Verify webhook failed for {k}: status={status_v} resp={resp_v!r}")

    with db_connect(env) as conn:
        rows = db_all(
            conn,
            "SELECT item_key, status, verified_at FROM onboarding_access_items WHERE client_id=%s::uuid ORDER BY item_key",
            (client_id,),
        )
        bad = [(k, s, v) for (k, s, v) in rows if v is None or s != "verified"]
        assert_true(not bad, f"Expected all access items verified; bad={bad!r}")

        st_client, ready, blockers = db_one(
            conn,
            "SELECT current_state, ready_to_deliver, ready_to_deliver_blockers FROM onboarding_clients WHERE id=%s::uuid",
            (client_id,),
        )
        assert_true(st_client == "state.access_complete", f"Expected state.access_complete after all verified; got {st_client}")
        assert_true(ready is True, f"Expected ready_to_deliver=true after all verified and required fields; blockers={blockers!r}")
        assert_true(blockers == [], f"Expected no blockers when ready_to_deliver=true; got {blockers!r}")

    # Step 7: State machine happy path through execution_started.
    def post_event(event_type: str, stable_source_id: str) -> None:
        evt = {
            "event_id": None,
            "dedupe_key": None,
            "event_type": event_type,
            "client_id": client_id,
            "correlation_id": None,
            "source_type": "external",
            "source": "core_pass_test",
            "stable_source_id": stable_source_id,
            "occurred_at": _utc_now_iso(),
            "received_at": _utc_now_iso(),
            "event_schema_version": "1.0.0",
            "event_version": "1.0.0",
            "canonical_payload": {"event_type": event_type},
            "payload": {"event_type": event_type},
        }
        s, _, _ = http_json("POST", webhook_url(env, env.path_orchestrator), evt, headers={})
        assert_true(s == 200, f"Failed to POST {event_type}: status={s}")

    post_event("event.tracking_verification_completed", f"core_pass:tracking:{client_id}")
    post_event("event.baseline_snapshot_completed", f"core_pass:baseline:{client_id}")
    post_event("event.roadmap_delivered", f"core_pass:roadmap:{client_id}")
    post_event("event.execution_started", f"core_pass:execution:{client_id}")

    with db_connect(env) as conn:
        st_final = db_one(conn, "SELECT current_state FROM onboarding_clients WHERE id=%s::uuid", (client_id,))[0]
        assert_true(st_final == "state.execution_started", f"Expected final state.execution_started; got {st_final}")

    # Step 8: Idempotency spot-check: replay the same execution_started event, state unchanged.
    post_event("event.execution_started", f"core_pass:execution:{client_id}")
    with db_connect(env) as conn:
        st_final2 = db_one(conn, "SELECT current_state FROM onboarding_clients WHERE id=%s::uuid", (client_id,))[0]
        assert_true(st_final2 == "state.execution_started", f"Replay should not change state; got {st_final2}")

    print(json.dumps({"status": "PASS", "client_id": client_id, "correlation_id": corr}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except TestFailure as e:
        print(json.dumps({"status": "FAIL", "error": str(e)}, indent=2))
        raise SystemExit(2)
    except Exception as e:
        print(json.dumps({"status": "ERROR", "error": str(e)}, indent=2))
        raise SystemExit(3)
