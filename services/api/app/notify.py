"""Signed decision events for n8n's notification workflow (n8n/README.md, contract 2).

The api sends them right after it stores the gateway's decision: it is the service that knows the payment request
id (the gateway's authorize runs before the request exists). Four events:

    hold                    a new payment request needs two approvers (high or unknown risk, above the threshold)
    needs_second_approval   the first of two approvals is in
    block                   the gateway refused to execute an approved-looking request
    bank_change_pending     a vendor's new bank account is on hold

Fire and forget: a background thread with a 2 s timeout. A failure is logged and never changes a decision.
Off unless N8N_DECISION_WEBHOOK_URL and N8N_WEBHOOK_HMAC_SECRET (32+ characters) are both set.

Privacy: the event carries ids and stable reason codes only. The gateway's reason texts can name amounts, so they are
mapped to codes here and never forwarded.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime

log = logging.getLogger("api.notify")
TIMEOUT_SECONDS = 2
EVENT_TYPES = ("hold", "block", "needs_second_approval", "bank_change_pending")
# Gateway refusal texts (approvals.py) -> codes; anything else is EXECUTION_REFUSED.
_BLOCK_CODES = (("maker-checker", "MAKER_CHECKER"), ("tampering", "APPROVAL_DETAILS_CHANGED"),
                ("valid approval", "NOT_ENOUGH_APPROVALS"), ("rejected", "REJECTED_BY_APPROVER"),
                ("expired", "APPROVAL_EXPIRED"), ("different company", "WRONG_COMPANY"))
_HOLD_CODES = (("high risk score", "HIGH_RISK_SCORE"), ("risk service unavailable", "RISK_SERVICE_UNAVAILABLE"),
               ("currency", "FOREIGN_CURRENCY"), ("dual-approval threshold", "AMOUNT_ABOVE_DUAL_APPROVAL_THRESHOLD"))


def configured() -> tuple[str, str] | None:
    url = os.environ.get("N8N_DECISION_WEBHOOK_URL", "").strip()
    secret = os.environ.get("N8N_WEBHOOK_HMAC_SECRET", "")
    # http(s) only: urlopen would also read file:// or ftp:// if the setting were wrong
    return (url, secret) if url.lower().startswith(("http://", "https://")) and len(secret) >= 32 else None


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """sha256=<hex HMAC-SHA256(secret, "<timestamp>.<raw body>")>: the timestamp is signed, so no replay later."""
    return "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def block_codes(reasons: list[str]) -> list[str]:
    codes = [code for text in reasons for needle, code in _BLOCK_CODES if needle in text.lower()]
    return list(dict.fromkeys(codes)) or ["EXECUTION_REFUSED"]


def hold_codes(reasons: list[str], rule_hits: list[str] | None = None) -> list[str]:
    """Why two approvers are needed (gateway main._decide texts), then the risk rules that fired: at most 3."""
    codes = [code for text in reasons for needle, code in _HOLD_CODES if needle in text.lower()]
    return list(dict.fromkeys([*codes, *(rule_hits or [])]))[:3] or ["TWO_APPROVERS_REQUIRED"]


def _deliver(url: str, secret: str, body: bytes) -> None:
    ts = str(int(time.time()))
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "X-SecureFin-Timestamp": ts, "X-SecureFin-Signature": sign(secret, ts, body)})
    try:
        # the URL is from configured(): http(s) only
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 # nosec B310
            if response.status != 202:
                log.warning("decision event answered %s", response.status)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        log.warning("decision event not delivered: %s", type(error).__name__)


def send(event_type: str, company_id: int, *, payment_request_id: int | None = None, vendor_id: int | None = None,
         reasons: list[str] | None = None, expires_at: datetime | None = None) -> dict | None:
    """Queue one event; returns it (for tests and logs) or None when notifications are off. Never raises."""
    try:
        target = configured()
        if target is None or event_type not in EVENT_TYPES:
            return None
        event = {"event_id": str(uuid.uuid4()), "event_type": event_type, "company_id": company_id,
                 "payment_request_id": payment_request_id, "vendor_id": vendor_id, "reasons": (reasons or [])[:3],
                 "expires_at": expires_at.isoformat(timespec="seconds") if expires_at else None}
        body = json.dumps(event).encode()
        threading.Thread(target=_deliver, args=(*target, body), daemon=True, name="decision-event").start()
        return event
    except Exception:  # a notification must never break the request that triggered it
        log.exception("decision event failed")
        return None
