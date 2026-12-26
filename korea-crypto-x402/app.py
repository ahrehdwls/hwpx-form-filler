#!/usr/bin/env python3
"""Korea crypto x402 API: FastAPI + official x402 SDK middleware.

Paid routes are declared in catalog.py (per-route pricing); payment verification
and settlement are delegated to a facilitator:
- FACILITATOR_PROVIDER=cdp    -> Coinbase CDP Facilitator (needs API keys)
- FACILITATOR_PROVIDER=public -> https://x402.org/facilitator (TESTNET ONLY)

Paid routes are paid in production, so unpaid probes and the CDP Bazaar indexer
see a real 402. Optional launch promo: while FREE_UNTIL (ISO-8601 UTC) is in the
future, POST calls to the paid routes are served free without any payment header
(response carries a "promo" object and X-Promo-* headers); GET/HEAD directory
probes still get the 402 quote so the listings stay indexable. When the time
passes the promo ends on its own. GET /v1/sample is a free, rate-limited preview
(one coin). Nothing is stored; responses are computed from public exchange
endpoints at request time.
"""
from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

from catalog import ROUTES, ROUTES_BY_KEY
from config import DESCRIPTION, Config, load_config
from core import TOOLS, UpstreamError, kimchi_premium

BASE = Path(__file__).parent
cfg: Config = load_config()  # raises ConfigError -> process refuses to start


def _facilitator_client():
    from x402.http import FacilitatorConfig, HTTPFacilitatorClient

    if cfg.facilitator_provider == "cdp":
        from cdp.x402 import create_facilitator_config

        return HTTPFacilitatorClient(
            create_facilitator_config(cfg.cdp_api_key_id, cfg.cdp_api_key_secret))
    return HTTPFacilitatorClient(FacilitatorConfig(url="https://x402.org/facilitator"))


def _payment_middleware():
    from x402.extensions.bazaar import (OutputConfig,
                                        bazaar_resource_server_extension,
                                        declare_discovery_extension)
    from x402.http import PaymentOption
    from x402.http.middleware.fastapi import PaymentMiddlewareASGI
    from x402.http.types import RouteConfig
    from x402.mechanisms.evm.exact import ExactEvmServerScheme
    from x402.server import x402ResourceServer

    server = x402ResourceServer(_facilitator_client())
    server.register(cfg.network, ExactEvmServerScheme())
    server.register_extension(bazaar_resource_server_extension)
    routes = {
        f"POST {route.path}": RouteConfig(
            accepts=[PaymentOption(
                scheme="exact",
                pay_to=cfg.pay_to,
                price=f"${cfg.prices[route.key]}",
                network=cfg.network,
            )],
            description=route.description + " " + PROMO_DISCOVERY_LINE,
            mime_type="application/json",
            service_name=route.service_name,
            tags=route.tags,
            extensions=declare_discovery_extension(
                input=route.example_input,
                input_schema=route.input_schema,
                body_type="json",
                output=OutputConfig(example=route.output_example,
                                    schema=route.output_schema),
            ),
        )
        for route in ROUTES
    }
    return PaymentMiddlewareASGI, routes, server


def _promo_discovery_line() -> str:
    """Sentence carried in every 402 quote so a GET-only client learns that POST is free (v1.0.18)."""
    if cfg.free_until:
        return (f"Launch promo: POST calls are free without payment until {cfg.free_until}, "
                f"then x402 payment applies; live state at GET /v1/promo.")
    return "POST calls need x402 payment; prices and state: GET /v1/pricing."


PROMO_DISCOVERY_LINE = _promo_discovery_line()
CONTACT_EMAIL = "ahrehdwls1@nate.com"
API_VERSION = "1.0.18"

app = FastAPI(title="KoreaCryptoX402", version=API_VERSION, description=DESCRIPTION,
              docs_url=None, redoc_url=None, openapi_url=None)

_hits: dict[str, deque] = defaultdict(deque)


def _log_usage(event: dict) -> None:
    print(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **event},
                     ensure_ascii=False), flush=True)


_middleware_cls, _routes, _server = _payment_middleware()


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method == "POST" and not request.scope.get("x402_directory_probe"):
        length = int(request.headers.get("content-length") or 0)
        if length > cfg.max_body_bytes:
            return JSONResponse({"error": "body_too_large"}, status_code=413)
        ip = request.client.host if request.client else "unknown"
        now = time.time()
        bucket = _hits[ip]
        while bucket and bucket[0] < now - 60:
            bucket.popleft()
        if len(bucket) >= cfg.rate_limit_per_minute:
            return JSONResponse({"error": "rate_limited"}, status_code=429,
                                headers={"Retry-After": "60"})
        bucket.append(now)
    return await call_next(request)


from probe import DirectoryProbeMiddleware  # noqa: E402

PAID_PATHS = {r.path for r in ROUTES}
PROMO_NOTE = ("Launch promo: POST calls to the paid endpoints are free right now, no "
              "payment header needed. When the window closes, x402 payment resumes "
              "automatically at the listed prices.")


def _promo_state() -> dict:
    now = time.time()
    active = bool(cfg.free_until_ts) and now < cfg.free_until_ts
    return {"active": active, "free_until": cfg.free_until or None,
            "remaining_seconds": max(0, int(cfg.free_until_ts - now)) if cfg.free_until_ts else 0,
            "note": PROMO_NOTE if active else None}


def _base_url() -> str:
    return (cfg.public_base_url or "https://korea-crypto-x402.onrender.com").rstrip("/")


def _openapi_doc() -> dict:
    """OpenAPI 3.1 with x402scan discovery metadata (x-payment-info)."""
    promo = _promo_state()
    info_desc = DESCRIPTION
    if promo["active"]:
        info_desc += (f" Launch promo active until {promo['free_until']}: POST calls are "
                      "free without a payment header; see GET /v1/promo.")
    free_ops = {
        "/health": {"get": {"summary": "Service health and promo state",
                              "security": [],
                              "responses": {"200": {"description": "OK"}}}},
        "/v1/promo": {"get": {"summary": "Launch promo state and per-endpoint prices",
                               "security": [],
                               "responses": {"200": {"description": "OK"}}}},
        "/v1/pricing": {"get": {"summary": "Prices and payment network",
                                 "security": [],
                                 "responses": {"200": {"description": "OK"}}}},
        "/v1/sample": {"get": {"summary": "Free sample: BTC Korea premium only",
                                 "security": [],
                                 "responses": {"200": {"description": "OK"}}}},
        "/llms.txt": {"get": {"summary": "Plain-text guide for agents",
                              "security": [],
                              "responses": {"200": {"description": "OK",
                                                      "content": {"text/plain": {"schema": {"type": "string"}}}}}}},
        "/skill.md": {"get": {"summary": "Agent skill card (how to call, prices, promo)",
                              "security": [],
                              "responses": {"200": {"description": "OK",
                                                      "content": {"text/markdown": {"schema": {"type": "string"}}}}}}},
        "/changelog": {"get": {"summary": "Version history and corrections (markdown)",
                               "security": [],
                               "responses": {"200": {"description": "OK",
                                                       "content": {"text/markdown": {"schema": {"type": "string"}}}}}}},
        "/about": {"get": {"summary": "What this service is and who runs it",
                           "security": [],
                           "responses": {"200": {"description": "OK",
                                                   "content": {"text/html": {"schema": {"type": "string"}}}}}}},
        "/about.json": {"get": {"summary": "Machine-readable scope of the README attestation statement",
                                "security": [],
                                "responses": {"200": {"description": "OK"}}}},
        "/sitemap.xml": {"get": {"summary": "Public pages (XML sitemap; GET and HEAD)",
                                 "security": [],
                                 "responses": {"200": {"description": "OK",
                                                       "content": {"application/xml": {"schema": {"type": "string"}}}}}}},
        "/contact": {"get": {"summary": "How to reach the operator",
                             "security": [],
                             "responses": {"200": {"description": "OK",
                                                     "content": {"text/html": {"schema": {"type": "string"}}}}}}},
        "/privacy": {"get": {"summary": "What is collected and what is not",
                             "security": [],
                             "responses": {"200": {"description": "OK",
                                                     "content": {"text/html": {"schema": {"type": "string"}}}}}}},
        "/terms": {"get": {"summary": "Plain-language terms of use",
                           "security": [],
                           "responses": {"200": {"description": "OK",
                                                   "content": {"text/html": {"schema": {"type": "string"}}}}}}},
    }
    paths = dict(free_ops)
    for r in ROUTES:
        op_desc = r.description
        if promo["active"]:
            op_desc += (f" Launch promo: free without payment until {promo['free_until']}; "
                        "when it closes x402 payment resumes at the listed price.")
        paths[r.path] = {"post": {
            "summary": r.service_name,
            "description": op_desc,
            "tags": r.tags,
            "requestBody": {"required": True, "content": {
                "application/json": {"schema": r.input_schema}}},
            "x-payment-info": {
                "price": {"mode": "fixed", "currency": "USD",
                          "amount": cfg.prices[r.key]},
                "protocols": [{"x402": {}}],
            },
            "responses": {
                "200": {"description": "JSON result", "content": {
                    "application/json": {"schema": r.output_schema}}},
                "402": {"description": "Payment Required (x402 quote in the Payment-Required header)"},
            },
        }}
    guidance = ("Korean crypto market data over x402. POST /v1/kimchi-premium for the Korea "
                "premium (Upbit and Bithumb KRW vs global USD, implied USD/KRW), POST "
                "/v1/korea-ticker for KRW tickers on one exchange, POST /v1/usdkrw for the "
                "USD/KRW rate implied by KRW-USDT. USDC on Base, pay per call, no API key. "
                "Free sample: GET /v1/sample. Prices and promo state: GET /v1/promo. Guide: "
                "GET /llms.txt. During the launch promo unpaid POST calls return 200; GET/HEAD "
                "probes on paid routes return the usual 402 quote.")
    return {
        "openapi": "3.1.0",
        "info": {"title": "KoreaCryptoX402", "version": API_VERSION,
                 "description": info_desc,
                 "x-guidance": guidance,
                 "contact": {"name": "KoreaCryptoX402", "email": CONTACT_EMAIL}},
        "servers": [{"url": _base_url()}],
        "x-discovery": {"ownershipProofs": [cfg.pay_to]},
        "paths": paths,
    }


@app.get("/openapi.json", include_in_schema=False)
async def openapi_json():
    return JSONResponse(_openapi_doc())


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    path = BASE / "favicon.ico"
    if not path.exists():
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return Response(content=path.read_bytes(), media_type="image/x-icon",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/.well-known/x402-service.json", include_in_schema=False)
async def well_known_x402_service():
    base = _base_url()
    return {
        "x402": "1.0",
        "name": "KoreaCryptoX402",
        "description": ("Korean crypto over x402 on Base: live kimchi premium (Upbit & "
                        "Bithumb KRW vs global USD, implied USD/KRW), KRW tickers, USD/KRW. "
                        "No API key. Free promo until 2027-01-05."),
        "capabilities": ["crypto", "korea", "kimchi-premium", "upbit", "bithumb",
                         "krw-ticker", "usd-krw", "x402"],
        "pricing": {"currency": "USDC", "base": cfg.prices[ROUTES_BY_KEY["kimchi-premium"].key],
                    "unit": "request"},
        "payment": {"address": cfg.pay_to, "chain": "base",
                    "facilitator": "https://api.cdp.coinbase.com/platform/v2/x402"},
        "endpoint": base + ROUTES_BY_KEY["kimchi-premium"].path,
    }


@app.get("/.well-known/x402", include_in_schema=False)
async def well_known_x402():
    base = _base_url()
    return {"version": 1,
            "resources": [base + r.path for r in ROUTES],
            "ownershipProofs": [cfg.pay_to],
            "instructions": ("All paid routes are POST with a JSON body and return HTTP 402 "
                             "with a PAYMENT-REQUIRED header when unpaid. Prices and the "
                             "current launch promo: GET /v1/promo. Free sample: GET /v1/sample. "
                             "Guide: GET /llms.txt.")}


@app.get("/.well-known/x402.json", include_in_schema=False)
async def well_known_x402_json():
    """V2 discovery manifest read by Cleared Index and similar crawlers."""
    promo = _promo_state()
    resources = [{
        "name": r.service_name,
        "path": r.path,
        "method": "POST",
        "price": "$" + cfg.prices[r.key],
        "description": r.description,
        "tags": r.tags,
        "input": r.example_input,
    } for r in ROUTES]
    resources.append({
        "name": "Sample preview",
        "path": "/v1/sample",
        "method": "GET",
        "price": "$0.00",
        "description": "Free, rate-limited one-coin preview of the kimchi premium payload.",
        "tags": ["crypto", "korea", "kimchi-premium", "sample", "free"],
    })
    resources.append({
        "name": "Promo status",
        "path": "/v1/promo",
        "method": "GET",
        "price": "$0.00",
        "description": "Current launch promo status: free_until, active, remaining_seconds.",
        "tags": ["x402", "promo", "free"],
    })
    return {
        "name": "KoreaCryptoX402",
        "operator": "rium",
        "description": ("Live Korean crypto data over x402 on Base: kimchi premium "
                        "(Upbit & Bithumb KRW vs global USD, implied USD/KRW), KRW "
                        "tickers, USD/KRW. Public exchange endpoints, no key, nothing "
                        "stored; not financial advice."),
        "version": "1.0",
        "protocols": ["x402"],
        "primaryResource": ROUTES_BY_KEY["kimchi-premium"].path,
        "wellKnownAliases": ["/.well-known/x402.json", "/.well-known/x402",
                             "/.well-known/x402-service.json"],
        "payment": {"currency": "USDC", "network": cfg.network, "network_name": "Base",
                    "address": cfg.pay_to},
        "disclosure": ("All values are read live from public exchange endpoints at request "
                       "time and stamped with fetched_at; missing legs are reported as "
                       "FELL BACK or null, never invented. Not financial advice."),
        "promo": {"active": promo["active"],
                  "free_until": promo.get("free_until"),
                  "note": ("Launch promo: unpaid POST calls to the paid endpoints are free "
                           "until free_until; GET probes still receive HTTP 402.")},
        "resources": resources,
    }


class PromoMiddleware:
    """While the free window is open, send unpaid POSTs on paid paths to the
    plain FastAPI app (flag x402_promo_free=True) instead of the x402 payment
    middleware, so callers pay nothing. Directory GET/HEAD probes keep going to
    the payment middleware so they still receive a 402 quote."""

    def __init__(self, app, free_app, paid_paths):
        self.app = app
        self.free_app = free_app
        self.paid_paths = set(paid_paths)

    async def __call__(self, scope, receive, send):
        if (scope.get("type") == "http"
                and scope.get("method", "").upper() == "POST"
                and scope.get("path") in self.paid_paths
                and not scope.get("x402_directory_probe")
                and _promo_state()["active"]
                and not any(k.lower() in (b"payment-signature", b"x-payment")
                            for k, _ in (scope.get("headers") or []))):
            scope = dict(scope)
            scope["x402_promo_free"] = True
            await self.free_app(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _bad(detail: str, status: int = 400):
    return JSONResponse({"error": "bad_request", "detail": detail}, status_code=status)


async def _read_json(request: Request):
    try:
        data = await request.json()
    except Exception:
        return None, _bad("JSON body required (send {} for a no-argument call)")
    if not isinstance(data, dict):
        return None, _bad("JSON object required")
    return data, None


@app.get("/")
@app.get("/health")
async def health():
    return {"service": "KoreaCryptoX402", "version": API_VERSION, "status": "ok",
            "network": cfg.network, "facilitator": cfg.facilitator_provider,
            "paid_endpoints": {r.path: cfg.prices[r.key] for r in ROUTES},
            "promo": _promo_state()}


@app.get("/v1/promo")
async def promo():
    st = _promo_state()
    return {"promo": st,
            "endpoints": [{"path": r.path, "method": "POST",
                           "price_usd_after_promo": cfg.prices[r.key],
                           "example_body": r.example_input} for r in ROUTES],
            "free_forever": {"path": "/v1/sample", "method": "GET",
                             "limits": "BTC only, rate limited"}}


@app.get("/v1/pricing")
async def pricing():
    return {
        "promo": _promo_state(),
        "sample": {"path": "/v1/sample", "method": "GET", "price_usd": "0",
                   "limits": "one coin (BTC), BTC premium only"},
        "paid": {r.key: {"path": r.path, "method": "POST",
                         "price_usd": cfg.prices[r.key],
                         "payment": f"x402 exact, USDC on {cfg.network}"}
                 for r in ROUTES},
    }


@app.get("/v1/sample")
async def sample():
    # Free preview: one coin, no caller-chosen symbols.
    try:
        r = kimchi_premium({"coins": ["BTC"]})
    except UpstreamError as exc:
        return JSONResponse({"error": "upstream_unavailable", "detail": str(exc)}, status_code=502)
    c = r["coins"][0]
    return {"sample": True, "version": API_VERSION, "as_of": r["as_of"], "usd_krw": r["usd_krw"], "BTC": c,
            "note": "Free sample, BTC only. Paid POST /v1/kimchi-premium takes up to 20 coins "
                    "with both Korean exchanges and the Upbit/Bithumb spread."}


def _usage_extra(key: str, data: dict, result: dict, elapsed: float) -> dict:
    """Small summary of what a call asked for, without logging the raw body."""
    extra = {"ms": int(elapsed * 1000)}
    rows = result.get("coins") if isinstance(result, dict) else None
    if isinstance(rows, list):
        extra["coins_req"] = len(data.get("coins") or []) or "default"
        extra["coins_ok"] = sum(1 for r in rows if r.get("error") is None)
        extra["coins_err"] = sum(1 for r in rows if r.get("error") is not None)
    if key == "korea-ticker" and isinstance(data.get("exchange"), str):
        extra["exchange"] = data["exchange"].lower()[:12]
    return extra


def _paid_handler(key: str):
    fn = TOOLS[key]

    async def handler(request: Request):
        # Reached after the x402 middleware settled payment, or free during the promo.
        free = bool(request.scope.get("x402_promo_free"))
        t0 = time.perf_counter()
        data, error = await _read_json(request)
        if error:
            try:
                detail = json.loads(error.body).get("detail")
            except Exception:
                detail = None
            _log_usage({"endpoint": key, "paid": False, "promo": False, "status": error.status_code,
                        "detail": detail, "network": cfg.network})
            return error
        try:
            result = fn(data)
        except ValueError as exc:
            _log_usage({"endpoint": key, "paid": False, "promo": False, "status": 400,
                        "detail": str(exc)[:300], "network": cfg.network})
            return _bad(str(exc))
        except UpstreamError as exc:
            _log_usage({"endpoint": key, "paid": False, "promo": False, "status": 502,
                        "error": "upstream_unavailable", "network": cfg.network})
            return JSONResponse({"error": "upstream_unavailable", "detail": str(exc)},
                                status_code=502)
        result = {"version": API_VERSION, **result}
        extra = _usage_extra(key, data, result, time.perf_counter() - t0)
        if free:
            st = _promo_state()
            body = dict(result)
            body["promo"] = {"free": True, "free_until": st["free_until"],
                             "note": PROMO_NOTE}
            _log_usage({"endpoint": key, "paid": False, "promo": True,
                        "price_usd": "0", "network": cfg.network, **extra})
            return JSONResponse(body, headers={"X-Promo-Active": "true",
                                               "X-Promo-Free-Until": st["free_until"] or ""})
        _log_usage({"endpoint": key, "paid": True, "price_usd": cfg.prices[key],
                    "network": cfg.network, **extra})
        return result

    return handler


for _route in ROUTES:
    app.post(_route.path)(_paid_handler(_route.key))


SITEMAP_PATHS = ["/", "/about", "/contact", "/privacy", "/terms", "/changelog",
                 "/skill.md", "/llms.txt", "/openapi.json"]


@app.get("/sitemap.xml", include_in_schema=False)
async def sitemap_xml():
    base = _base_url()
    urls = "".join(f"<url><loc>{base}{p}</loc></url>" for p in SITEMAP_PATHS)
    return Response('<?xml version="1.0" encoding="UTF-8"?>'
                    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    + urls + "</urlset>",
                    media_type="application/xml",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/robots.txt", include_in_schema=False)
async def robots_txt():
    return PlainTextResponse("User-agent: *\nAllow: /\n\n# Agent-readable index: /llms.txt\n# Agent skill card: /skill.md\n# Machine-readable spec: /openapi.json  / .well-known/x402\n# About, contact, privacy, terms: /about  /contact  /privacy  /terms\n"
                             f"Sitemap: {_base_url()}/sitemap.xml\n")


@app.get("/llms.txt")
async def llms_txt():
    path = BASE / "llms.txt"
    if not path.exists():
        return JSONResponse({"error": "not_found"}, status_code=404)
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/plain")


@app.get("/skill.md", include_in_schema=False)
async def skill_md():
    """Agent skill card: what it is, how to call, prices, current promo, limits."""
    base = _base_url()
    promo = _promo_state()
    lines = [
        "# KoreaCryptoX402",
        "",
        "Korean crypto market data over x402 (USDC on Base). No account, no API key. "
        f"Version {API_VERSION}. Not financial advice.",
        "",
        "## Paid endpoints (POST, JSON body)",
        "",
    ]
    for r in ROUTES:
        lines.append(f"- POST {base}{r.path} — ${cfg.prices[r.key]} — {r.description}")
        lines.append(f"  body: {json.dumps(r.example_input, ensure_ascii=False)}")
    lines += [
        "",
        "## Right now",
        "",
    ]
    if promo["active"]:
        lines.append(f"Launch promo is ACTIVE until {promo['free_until']}: send the same POST "
                     "with no payment header and it is served free (response carries a \"promo\" "
                     "object and X-Promo-* headers). GET/HEAD probes of paid paths still return "
                     "the 402 quote. When the window closes, x402 payment resumes at the prices above.")
    else:
        lines.append("Launch promo is not active. An unpaid POST (or GET/HEAD probe of a paid "
                     "path) returns HTTP 402 with a PAYMENT-REQUIRED header (x402 \"exact\", "
                     f"USDC on {cfg.network} to {cfg.pay_to}).")
    lines += [
        "",
        "## Free",
        "",
        f"- GET {base}/v1/sample — BTC Korea premium only (rate limited)",
        f"- GET {base}/v1/promo — promo state and prices",
        f"- GET {base}/v1/pricing — prices and payment network",
        f"- GET {base}/health — status and version",
        "",
        "## Discovery",
        "",
        f"- OpenAPI: {base}/openapi.json",
        f"- x402 fan-out list: {base}/.well-known/x402",
        f"- x402 V2 manifest: {base}/.well-known/x402.json",
        f"- Guide: {base}/llms.txt",
        f"- Changes and corrections: {base}/changelog",
        f"- About / contact / privacy / terms: {base}/about  {base}/contact  {base}/privacy  {base}/terms",
        f"- About, machine-readable (attestation scope): {base}/about.json",
        "",
        "## Limits, stated plainly",
        "",
        "- Values are read live from public exchange endpoints at request time; each response "
        "carries fetched_at per leg and snapshot_skew_ms (read-time spread, not trade-time skew; "
        "see snapshot_skew_scope).",
        "- Beside those read clocks, coins[].venue_at holds the venues' own clocks where a venue "
        "publishes one (Upbit trade_timestamp, OKX ticker ts); Bithumb's public ticker has no "
        "trade clock, so that slot is null on purpose. venue_clocks defines each and "
        "venue_skew_ms is the upbit-vs-global gap for that coin when both exist.",
        "- Missing legs are reported as null or FELL BACK, never invented.",
        "- Input: up to 20 coins on the premium endpoint. Nothing is stored.",
        "",
    ]
    return PlainTextResponse("\n".join(lines), media_type="text/markdown; charset=utf-8")


@app.get("/changelog", include_in_schema=False)
async def changelog():
    path = BASE / "changes.md"
    if not path.exists():
        return JSONResponse({"error": "not_found"}, status_code=404)
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")


def _html_page(title: str, intro: str, sections: list) -> HTMLResponse:
    esc = _html_escape
    body = [f"<h1>{esc(title)}</h1>", f"<p class=\"lead\">{esc(intro)}</p>"]
    for head, paras in sections:
        body.append(f"<h2>{esc(head)}</h2>")
        for p in paras:
            body.append(f"<p>{esc(p)}</p>")
    base = esc(_base_url())
    body.append(f"<p class=\"foot\">KoreaCryptoX402 · v{esc(API_VERSION)} · <a href=\"{base}/about\">about</a> · "
                f"<a href=\"{base}/contact\">contact</a> · <a href=\"{base}/privacy\">privacy</a> · "
                f"<a href=\"{base}/terms\">terms</a> · <a href=\"{base}/openapi.json\">openapi</a></p>")
    html = ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{esc(title)} — KoreaCryptoX402</title><style>"
            "body{font:16px/1.6 system-ui,sans-serif;max-width:44rem;margin:2rem auto;padding:0 1rem;color:#1b1b1b}"
            "h1{font-size:1.5rem}h2{font-size:1.05rem;margin-top:1.6rem}.lead{color:#444}"
            ".foot{margin-top:2.4rem;font-size:.9rem;color:#666}a{color:#0a6b3d}</style></head><body>"
            + "".join(body) + "</body></html>")
    return HTMLResponse(html, headers={"Cache-Control": "public, max-age=300"})


def _html_escape(text: str) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


@app.get("/about", include_in_schema=False)
async def about_page():
    base = _base_url()
    return _html_page(
        "About KoreaCryptoX402",
        "A pay-per-call REST API for Korean crypto market data — kimchi premium, KRW tickers "
        "on Upbit and Bithumb, and the USD/KRW rate implied by KRW-USDT.",
        [
            ("What it does", [
                "POST /v1/kimchi-premium: for the coins you ask for, the Korea premium — Upbit and Bithumb "
                "KRW prices against global USD prices, converted at the implied USD/KRW rate.",
                "POST /v1/korea-ticker: last price, 24h change and volume for up to 20 coins on one exchange.",
                "POST /v1/usdkrw: the USD/KRW rate implied by the Upbit KRW-USDT pair.",
                "Values are read from public exchange endpoints at request time. Each response carries "
                "fetched_at per leg and snapshot_skew_ms. It is market data, not financial advice.",
            ]),
            ("Who runs it", [
                "An independent developer. One operator, reachable by email; no company behind it and no "
                "account system in front of it.",
                f"Contact: {CONTACT_EMAIL} — see {base}/contact.",
            ]),
            ("How it is paid", [
                "Per call, in USDC on Base, through the x402 protocol. No sign-up, no API key, no invoice. "
                "While the launch promo is open, POST calls are free; GET /v1/promo says whether it is.",
            ]),
            ("Built for agents", [
                f"OpenAPI: {base}/openapi.json · x402 manifests: {base}/.well-known/x402 and {base}/.well-known/x402.json · "
                f"skill card: {base}/skill.md · guide: {base}/llms.txt · changes: {base}/changelog · "
                f"machine-readable about: {base}/about.json",
            ]),
        ])


ATTESTATION_SCOPE = {
    "document": "README.md - Limits: Render log receipts",
    "pinned_to_release": "1.0.18",
    "pinned_when": "2026-12-26",
    "superseded_by": "the next release (API_VERSION change) or a changes.md entry that says so",
    "signer": "Render's log store - the timestamp on each log line is added by Render, not by this app",
    "artifact": "the log lines as returned by Render's log API (id, timestamp, message), and the README block at the commit named there",
    "proves": "the lines we read were served by Render's log API at read time with the ids and timestamps recorded beside them",
    "does_not_prove": "that this app emitted a line, or that Render dropped none",
    "schema_note": "pinned_to_release names the release, not a frozen schema: fields may be added within a release; every response body stamps version (since 1.0.12) and every change is listed in /changes.md.",
}


@app.get("/about.json", include_in_schema=False)
async def about_json():
    return {"service": "KoreaCryptoX402", "version": API_VERSION,
            "attestation_scope": ATTESTATION_SCOPE, "contact": CONTACT_EMAIL,
            "notes": "Machine-readable copy of the scope of the README attestation statement. "
                     "This is documentation of our own monitoring practice, not a claim about callers."}


@app.get("/contact", include_in_schema=False)
async def contact_page():
    return _html_page(
        "Contact",
        "The operator of KoreaCryptoX402 reads email sent to the address below.",
        [
            ("Email", [CONTACT_EMAIL]),
            ("Good to include", [
                "For a data question: the endpoint, the coin or exchange, the time (UTC) and the version "
                "string from the response body.",
                "For a billing question: the network, the transaction hash and the wallet address that paid.",
                "For a security report: what you found and how to reproduce it. Please do not send funds "
                "or run destructive tests.",
            ]),
            ("Response", [
                "This is a single-operator side project, so replies can take a few days. There is no phone "
                "line and no chat support.",
            ]),
        ])


@app.get("/privacy", include_in_schema=False)
async def privacy_page():
    return _html_page(
        "Privacy",
        "The short version: there are no accounts, no cookies and no tracking, request bodies are not stored, "
        "and the only personal data involved is what any web server sees — an IP address in the host's logs — "
        "and what you choose to send by email.",
        [
            ("What is not collected", [
                "No accounts, no sign-ups, no API keys, no cookies, no analytics scripts, no advertising.",
                "Request bodies (coin lists, exchange names) are used to compute the answer and are not stored.",
            ]),
            ("What appears in logs", [
                "One usage line per paid or promo call, kept in the application log: UTC time, endpoint, "
                "response time in ms, coins requested and returned, exchange, whether the call was paid or "
                "promo, and the listed price. No request body is written there.",
                "The host (Render) keeps ordinary HTTP access logs, which include the caller's IP address and "
                "the path requested. Logs are kept for a limited period for debugging and abuse prevention.",
                "If an email is sent to the contact address, the address and message are kept only to answer it.",
            ]),
            ("Payments", [
                "Payments settle on Base (USDC) through a facilitator. Wallet addresses and amounts are public "
                "on the blockchain; they are not personal data we control. We do not link them to names.",
            ]),
            ("Third parties", [
                "Render (hosting), Coinbase CDP facilitator (x402 payment verification and settlement), the "
                "public exchange APIs the data is read from, and the email provider used for the contact "
                "address.",
            ]),
            ("Requests about data", [
                f"Write to {CONTACT_EMAIL}. If you want a log line that holds your IP removed, say which day "
                "and approximate time (UTC) and it will be deleted where the log still exists.",
            ]),
        ])


@app.get("/terms", include_in_schema=False)
async def terms_page():
    base = _base_url()
    return _html_page(
        "Terms of use",
        "Plain-language terms for using KoreaCryptoX402.",
        [
            ("The service", [
                "Market data read from public exchange endpoints at request time and passed through. It may "
                "be delayed, incomplete or wrong, and exchange endpoints themselves fail or change without "
                "notice. When a leg is missing the response says so (null or FELL BACK); it is never invented.",
                "Nothing here is financial advice or a recommendation. Do not trade on it without checking "
                "the exchange yourself.",
            ]),
            ("Payment and prices", [
                "Paid endpoints cost the amount listed at the time of the call (GET /v1/pricing). Calls are "
                "settled per request in USDC on Base. A launch promotion can make POST calls free until a "
                "stated time; the promotion may be changed or ended, and its current state is always at "
                "GET /v1/promo.",
            ]),
            ("Fair use", [
                "Requests are rate limited (30 calls a minute per IP). The operator may block traffic that "
                "abuses the service or breaks the law. No uptime level is promised.",
            ]),
            ("Liability", [
                "The service is offered as it is. To the extent the law allows, the operator is not liable "
                "for losses from using it or from gaps in the data; if a call failed to deliver what was "
                "paid for, the remedy is a refund of that call's price.",
            ]),
            ("Changes", [
                f"Changes to these terms and to the API are recorded at {base}/changelog. Questions go to "
                f"{CONTACT_EMAIL}.",
            ]),
        ])


@app.get("/.well-known/security.txt", include_in_schema=False)
async def security_txt():
    base = _base_url()
    text = (f"Contact: mailto:{CONTACT_EMAIL}\n"
            f"Expires: 2027-12-31T00:00:00Z\n"
            "Preferred-Languages: en, ko\n"
            f"Canonical: {base}/.well-known/security.txt\n"
            f"Policy: {base}/about\n")
    return PlainTextResponse(text, media_type="text/plain; charset=utf-8")


class HeadAsGet:
    """Answer HEAD on GET routes. FastAPI routes accept only GET, so until 1.0.15
    a HEAD request on any page returned 405. Rewrite the method to GET inside the
    chain (paid-path HEAD probes are answered with the 402 quote before this) and
    send the headers only, as HEAD requires."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("method", "").upper() == "HEAD":
            scope = dict(scope)
            scope["method"] = "GET"

            async def send_headers_only(message):
                if message["type"] == "http.response.body":
                    message = dict(message)
                    message["body"] = b""
                    message["more_body"] = False
                await send(message)

            await self.inner(scope, receive, send_headers_only)
            return
        await self.inner(scope, receive, send)


# ASGI chain, innermost -> outermost:
#   FastAPI (routes + guard rate limit) -> HeadAsGet -> x402 payment middleware
#   -> PromoMiddleware (free window bypass) -> DirectoryProbeMiddleware (402 quote)
_paid_app = _middleware_cls(HeadAsGet(app), routes=_routes, server=_server)
app = DirectoryProbeMiddleware(PromoMiddleware(_paid_app, app, PAID_PATHS),
                               paid_paths=PAID_PATHS)
