#!/usr/bin/env python3
"""Korea crypto x402 API: FastAPI + official x402 SDK middleware.

Paid routes are declared in catalog.py (per-route pricing); payment verification
and settlement are delegated to a facilitator:
- FACILITATOR_PROVIDER=cdp    -> Coinbase CDP Facilitator (needs API keys)
- FACILITATOR_PROVIDER=public -> https://x402.org/facilitator (TESTNET ONLY)

Paid routes are always paid in production (no free quota) so unpaid probes and
the CDP Bazaar indexer see a real 402. GET /v1/sample is a free, rate-limited
preview (one coin). Nothing is stored; responses are computed from public
exchange endpoints at request time.
"""
from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse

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
            description=route.description,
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


app = FastAPI(title="KoreaCryptoX402", version="0.1.0", description=DESCRIPTION,
              docs_url=None, redoc_url=None)

_hits: dict[str, deque] = defaultdict(deque)


def _log_usage(event: dict) -> None:
    print(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **event},
                     ensure_ascii=False), flush=True)


_middleware_cls, _routes, _server = _payment_middleware()
app.add_middleware(_middleware_cls, routes=_routes, server=_server)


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


# Outermost: directory GET/HEAD probes get the same 402 quote as an unpaid POST.
from probe import DirectoryProbeMiddleware  # noqa: E402

app.add_middleware(DirectoryProbeMiddleware, paid_paths={r.path for r in ROUTES})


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
    return {"service": "KoreaCryptoX402", "status": "ok", "network": cfg.network,
            "facilitator": cfg.facilitator_provider,
            "paid_endpoints": {r.path: cfg.prices[r.key] for r in ROUTES}}


@app.get("/v1/pricing")
async def pricing():
    return {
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
    return {"sample": True, "as_of": r["as_of"], "usd_krw": r["usd_krw"], "BTC": c,
            "note": "Free sample, BTC only. Paid POST /v1/kimchi-premium takes up to 20 coins "
                    "with both Korean exchanges and the Upbit/Bithumb spread."}


def _paid_handler(key: str):
    fn = TOOLS[key]

    async def handler(request: Request):
        # Reached only after the x402 middleware settled payment.
        data, error = await _read_json(request)
        if error:
            return error
        try:
            result = fn(data)
        except ValueError as exc:
            return _bad(str(exc))
        except UpstreamError as exc:
            return JSONResponse({"error": "upstream_unavailable", "detail": str(exc)},
                                status_code=502)
        _log_usage({"endpoint": key, "paid": True, "price_usd": cfg.prices[key],
                    "network": cfg.network})
        return result

    return handler


for _route in ROUTES:
    app.post(_route.path)(_paid_handler(_route.key))


@app.get("/llms.txt")
async def llms_txt():
    path = BASE / "llms.txt"
    if not path.exists():
        return JSONResponse({"error": "not_found"}, status_code=404)
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/plain")
