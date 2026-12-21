"""Directory-probe compatibility for the paid endpoints.

Some x402 directories probe a paid URL with a plain GET/HEAD and expect a
402 with payment requirements. Our paid route is POST-only, so a GET used to
return 405 and the SDK's 402 body did not mirror the PAYMENT-REQUIRED header
(some indexers read `accepts` from the JSON body instead of the header).

This pure-ASGI middleware, outermost in the stack:
- GET/HEAD /v1/check without a payment signature is rewritten to an unpaid
  POST probe, so it returns the exact same 402 quote (accepts, resource,
  Bazaar discovery extensions) as a real unpaid POST. Nothing is charged.
- GET/HEAD with a payment signature is refused with 405 before any payment
  processing, so nobody can pay for a GET and then hit a 405 handler.
- Every 402 from /v1/check (POST included) mirrors the decoded
  PAYMENT-REQUIRED payload into the JSON body, keeping the header intact.
"""
from __future__ import annotations

import base64
import json

PAID_PATH = "/v1/check"  # legacy default; app passes all paid paths
PAYMENT_HEADERS = (b"payment-signature", b"x-payment")


def _header(headers, name: bytes):
    for key, value in headers:
        if key.lower() == name:
            return value
    return None


def _mirror_body(headers, body: bytes) -> bytes:
    """Return the decoded PAYMENT-REQUIRED payload as JSON body bytes.

    Falls back to the original body if the header is missing or undecodable,
    or if the payload has no `accepts` to mirror.
    """
    raw = _header(headers, b"payment-required")
    if not raw:
        return body
    try:
        padded = raw + b"=" * (-len(raw) % 4)
        payload = json.loads(base64.b64decode(padded))
    except Exception:
        return body
    if not isinstance(payload, dict) or "accepts" not in payload:
        return body
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _with_body_headers(headers, body: bytes):
    kept = [(k, v) for k, v in headers
            if k.lower() not in (b"content-length", b"content-type")]
    kept.append((b"content-type", b"application/json"))
    kept.append((b"content-length", str(len(body)).encode()))
    return kept


class DirectoryProbeMiddleware:
    def __init__(self, app, paid_path: str = PAID_PATH, paid_paths=None):
        self.app = app
        self.paid_paths = set(paid_paths) if paid_paths else {paid_path}

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("path") not in self.paid_paths:
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "").upper()
        if method in ("GET", "HEAD"):
            headers = scope.get("headers") or []
            if any(_header(headers, name) for name in PAYMENT_HEADERS):
                await self._send_json(
                    send, 405,
                    {"error": "method_not_allowed",
                     "detail": f"Payment is only accepted on POST "
                               f"{scope.get('path')}; this GET/HEAD probe "
                               f"was not charged."},
                    extra_headers=[(b"allow", b"POST")],
                    head_only=(method == "HEAD"))
                return
            # Rewrite to an unpaid POST probe so the quote is identical to a
            # real unpaid POST. The flag lets the rate-limit guard skip it.
            scope = dict(scope)
            scope["method"] = "POST"
            scope["x402_directory_probe"] = True
            scope["headers"] = [
                (k, v) for k, v in headers
                if k.lower() not in (b"content-length", b"content-type")
            ] + [(b"content-length", b"0"),
                 (b"content-type", b"application/json")]

            async def empty_receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            status, resp_headers, resp_body = await self._capture(
                scope, empty_receive)
            await self._replay(send, status, resp_headers, resp_body,
                               head_only=(method == "HEAD"))
            return

        if method == "POST":
            status, resp_headers, resp_body = await self._capture(scope, receive)
            await self._replay(send, status, resp_headers, resp_body,
                               head_only=False)
            return

        await self.app(scope, receive, send)

    async def _capture(self, scope, receive):
        status = 500
        headers: list = []
        chunks: list[bytes] = []

        async def capture_send(message):
            nonlocal status, headers
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers") or [])
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body") or b"")

        await self.app(scope, receive, capture_send)
        return status, headers, b"".join(chunks)

    async def _replay(self, send, status, headers, body, head_only: bool):
        if status == 402:
            body = _mirror_body(headers, body)
            headers = _with_body_headers(headers, body)
        await send({"type": "http.response.start", "status": status,
                    "headers": headers})
        await send({"type": "http.response.body",
                    "body": b"" if head_only else body})

    async def _send_json(self, send, status, payload, extra_headers=(),
                         head_only: bool = False):
        body = json.dumps(payload).encode("utf-8")
        headers = [(b"content-type", b"application/json"),
                   (b"content-length", str(len(body)).encode()),
                   *extra_headers]
        await send({"type": "http.response.start", "status": status,
                    "headers": headers})
        await send({"type": "http.response.body",
                    "body": b"" if head_only else body})
