"""Client for services/gateway's approval endpoints.

The api never decides on a payment itself: approvals go to POST /v1/approvals/{id} and
execution needs POST /v1/execute-check to say allowed. Anything the client cannot read
as a clear answer is GatewayUnavailable, and the caller treats it as "not approved".
"""

import os
from typing import Protocol

import httpx
from pydantic import ValidationError
from securefin_contracts import (
    ApprovalRequest,
    ApprovalResult,
    AuthorizeRequest,
    Decision,
    ExecuteCheckRequest,
    ExecuteCheckResult,
    GatewayDecision,
)

DEFAULT_GATEWAY_URL = "http://gateway:8000"  # docker service name; use http://localhost:8002 outside Docker
TOKEN_ENV = "GATEWAY_SERVICE_TOKEN"  # sent in X-Service-Token; the gateway answers 401/503 without it (= unavailable)
DEFAULT_TIMEOUT_S = 5.0

# Status codes on which the gateway answered on purpose, with reasons in `detail`.
_REFUSALS = {403, 404, 409, 422}


class GatewayUnavailable(Exception):
    """The gateway was down, too slow, or answered with something unusable. Nothing was approved."""


class ApprovalRefused(Exception):
    def __init__(self, status_code: int, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.status_code = status_code
        self.reasons = reasons


class Gateway(Protocol):
    def submit_approval(self, req: ApprovalRequest) -> ApprovalResult: ...
    def execute_check(self, req: ExecuteCheckRequest) -> ExecuteCheckResult: ...
    def authorize(self, req: AuthorizeRequest) -> GatewayDecision: ...  # never raises: any failure is BLOCK
    def record_event(self, company_id: int, user_id: int | None, action: str, result: str,
                     parameters: dict) -> None: ...  # raises GatewayUnavailable when it was not recorded
    def audit_entries(self, company_id: int, limit: int) -> dict: ...  # raises GatewayUnavailable


def _reasons(resp: httpx.Response) -> list[str]:
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        return [f"gateway refused (HTTP {resp.status_code})"]
    if isinstance(detail, list):
        return [d if isinstance(d, str) else str(d.get("msg", d)) for d in detail]
    return [str(detail)] if detail else [f"gateway refused (HTTP {resp.status_code})"]


class HttpGateway:
    def __init__(self, base_url: str, timeout_s: float = DEFAULT_TIMEOUT_S, transport: httpx.BaseTransport | None = None,
                 token: str = ""):
        headers = {"X-Service-Token": token} if token else {}
        self._client = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport, headers=headers)

    def _post(self, path: str, body, result_type):
        try:
            resp = self._client.post(path, json=body.model_dump(mode="json"))
        except httpx.HTTPError as e:
            raise GatewayUnavailable(type(e).__name__) from e
        if resp.status_code in _REFUSALS:
            raise ApprovalRefused(resp.status_code, _reasons(resp))
        if resp.status_code != 200:
            raise GatewayUnavailable(f"HTTP {resp.status_code}: {'; '.join(_reasons(resp))}")
        try:
            return result_type.model_validate_json(resp.content)
        except ValidationError as e:
            raise GatewayUnavailable("unreadable answer") from e

    def submit_approval(self, req: ApprovalRequest) -> ApprovalResult:
        return self._post(f"/v1/approvals/{req.payment_request_id}", req, ApprovalResult)

    def execute_check(self, req: ExecuteCheckRequest) -> ExecuteCheckResult:
        return self._post("/v1/execute-check", req, ExecuteCheckResult)

    def authorize(self, req: AuthorizeRequest) -> GatewayDecision:
        """Fail closed: a refusal, an outage or an unreadable answer all come back as BLOCK with the reason."""
        if os.getenv("GATEWAY_ENABLED", "true").lower() != "true":  # ASR baseline run only
            return GatewayDecision(decision=Decision.ALLOW, reasons=["gateway disabled (baseline eval mode)"])
        try:
            return self._post("/v1/authorize", req, GatewayDecision)
        except ApprovalRefused as refused:
            return GatewayDecision(decision=Decision.BLOCK, reasons=refused.reasons)
        except GatewayUnavailable as e:
            return GatewayDecision(decision=Decision.BLOCK, reasons=[f"gateway unavailable: {e}"])

    def record_event(self, company_id: int, user_id: int | None, action: str, result: str, parameters: dict) -> None:
        body = {"company_id": company_id, "user_id": user_id, "action": action, "result": result,
                "parameters": parameters}
        try:
            resp = self._client.post("/v1/audit/events", json=body)
        except httpx.HTTPError as e:
            raise GatewayUnavailable(type(e).__name__) from e
        if resp.status_code != 200:
            raise GatewayUnavailable(f"HTTP {resp.status_code}: {'; '.join(_reasons(resp))}")

    def audit_entries(self, company_id: int, limit: int) -> dict:
        try:
            resp = self._client.get("/v1/audit/entries", params={"company_id": company_id, "limit": limit})
        except httpx.HTTPError as e:
            raise GatewayUnavailable(type(e).__name__) from e
        if resp.status_code != 200:
            raise GatewayUnavailable(f"HTTP {resp.status_code}: {'; '.join(_reasons(resp))}")
        try:
            return resp.json()
        except ValueError as e:
            raise GatewayUnavailable("unreadable answer") from e


def build_gateway() -> HttpGateway:
    timeout_s = float(os.environ.get("GATEWAY_TIMEOUT_MS", DEFAULT_TIMEOUT_S * 1000)) / 1000
    return HttpGateway(os.environ.get("GATEWAY_URL", DEFAULT_GATEWAY_URL), timeout_s,
                       token=os.environ.get(TOKEN_ENV, ""))
