"""Paid-route catalog: single source of truth for pricing and discovery."""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_COINS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "DOT", "TRX"]


@dataclass(frozen=True)
class PaidRoute:
    key: str
    path: str
    service_name: str
    default_price_usd: str
    description: str  # <= 500 chars (CDP Bazaar limit)
    tags: list
    example_input: dict
    input_schema: dict
    output_example: dict
    output_schema: dict

    @property
    def price_env(self) -> str:
        return f"PRICE_{self.key.upper().replace('-', '_')}_USD"


def _obj(properties: dict, required: list | None = None) -> dict:
    schema = {"type": "object", "additionalProperties": False, "properties": properties}
    if required:
        schema["required"] = required
    return schema


_COINS_SCHEMA = {
    "type": "array", "maxItems": 20,
    "items": {"type": "string", "pattern": "^[A-Za-z0-9]{2,10}$"},
    "description": "Coin symbols as listed on Upbit/Bithumb, e.g. [\"BTC\",\"ETH\"]. "
                   "Omit for the default top-10 list.",
}

ROUTES: list[PaidRoute] = [
    PaidRoute(
        key="kimchi-premium", path="/v1/kimchi-premium",
        service_name="Korea Premium (Kimchi Premium)", default_price_usd="0.005",
        description=(
            "Korea premium ('kimchi premium') for one or more coins: live KRW price "
            "on Upbit and Bithumb read side by side with a global USD price (OKX, "
            "fallback Coinbase/CoinGecko), the USD/KRW rate implied by Upbit "
            "KRW-USDT, premium_pct per exchange, and the Upbit-vs-Bithumb spread. "
            "fetched_at stamps when each venue leg (fx/upbit/bithumb/global) was "
            "read and snapshot_skew_ms is the largest gap between them (read times "
            "only, not exchange trade times; snapshot_skew_scope says so beside it). "
            "Beside the read clocks, each coin carries venue_at (the venues' own clocks: "
            "Upbit trade_timestamp, OKX ticker ts; null for Bithumb, which publishes no "
            "trade clock), venue_skew_ms and venue_clocks saying what each clock is. "
            "For crypto traders and agents watching Korea. Public endpoints, no key, "
            "not financial advice."
        ),
        tags=["crypto", "korea", "kimchi-premium", "arbitrage", "exchange-data"],
        example_input={"coins": ["BTC", "ETH", "XRP"]},
        input_schema=_obj({"coins": _COINS_SCHEMA}),
        output_example={
            "ok": True, "as_of": "2026-12-21T23:22:19Z", "usd_krw": 1357.0,
            "coins": [{"coin": "BTC", "upbit_krw": 61105000.0, "bithumb_krw": 61180000.0,
                       "global_usd": 45047.8, "global_source": "okx:USDT",
                       "venue_at": {"upbit": "2026-12-26T02:27:14.961Z", "bithumb": None,
                                    "global": "2026-12-26T02:27:16.063Z"}, "venue_skew_ms": 1102,
                       "premium_pct_upbit": -0.04, "premium_pct_bithumb": 0.08,
                       "upbit_vs_bithumb_pct": -0.12}],
            "fetched_at": {"fx": "2026-12-21T23:22:18.412Z", "upbit": "2026-12-21T23:22:18.905Z",
                           "bithumb": {"BTC": "2026-12-21T23:22:19.204Z"},
                           "global": {"BTC": "2026-12-21T23:22:19.633Z"}},
            "snapshot_skew_ms": 1221,
            "snapshot_skew_scope": "fetched_at and snapshot_skew_ms are measured on this server's read times only (when each venue leg answered); the venues' own clocks are printed separately in coins[].venue_at (see venue_clocks), and snapshot_skew_ms does not include them",
            "venue_clocks": {"upbit": "trade_timestamp — the time of the last trade at that price, as Upbit publishes it", "bithumb": "null on purpose: Bithumb's public ticker carries only `date`, which its docs define as the time the API was called, not a trade or price clock", "global": "okx:USDT = OKX ticker ts, that venue's ticker snapshot time (its docs do not call it the last trade time); coingecko:USD = last_updated_at; coinbase:USD has no timestamp in its spot response (null)"},
        },
        output_schema=_obj({
            "ok": {"type": "boolean"}, "as_of": {"type": "string"},
            "usd_krw": {"type": "number"}, "fx": {"type": "object"},
            "coins": {"type": "array", "items": {"type": "object"}},
            "fetched_at": {"type": "object"}, "snapshot_skew_ms": {"type": "integer"},
            "snapshot_skew_scope": {"type": "string"},
            "venue_clocks": {"type": "object"}, "venue_skew_scope": {"type": "string"},
            "price_unit": {"type": "string"}, "note": {"type": "string"},
            "promo": {"type": "object"},
        }),
    ),
    PaidRoute(
        key="korea-ticker", path="/v1/korea-ticker",
        service_name="Korea Exchange Ticker", default_price_usd="0.003",
        description=(
            "Live KRW ticker for coins on one Korean exchange (upbit or bithumb): "
            "last KRW price, 24h change percent, 24h traded value in KRW. Public "
            "exchange endpoints read at request time; no key, nothing stored."
        ),
        tags=["crypto", "korea", "exchange", "ticker", "upbit", "bithumb"],
        example_input={"exchange": "upbit", "coins": ["BTC", "ETH"]},
        input_schema=_obj({
            "exchange": {"type": "string", "enum": ["upbit", "bithumb"]},
            "coins": _COINS_SCHEMA,
        }),
        output_example={
            "ok": True, "as_of": "2026-12-21T23:22:19Z", "exchange": "upbit",
            "coins": [{"coin": "BTC", "krw": 61105000.0, "change_24h_pct": -3.16,
                       "volume_24h_krw": 102856175708,
                       "trade_at": "2026-12-26T02:27:14.961Z"}],
        },
        output_schema=_obj({
            "ok": {"type": "boolean"}, "as_of": {"type": "string"},
            "exchange": {"type": "string"}, "coins": {"type": "array", "items": {"type": "object"}},
            "promo": {"type": "object"},
        }),
    ),
    PaidRoute(
        key="usdkrw", path="/v1/usdkrw",
        service_name="USD/KRW (Upbit KRW-USDT)", default_price_usd="0.001",
        description=(
            "USD/KRW rate for crypto maths: the live implied USD/KRW from Upbit "
            "KRW-USDT, with the daily reference rate from open.er-api.com (labelled "
            "daily_reference_not_used_for_premium: it is a fallback only and never "
            "feeds premium_pct), its update and next-update times, implied_vs_daily_pct (how far the live "
            "implied rate sits from the daily reference — the FX fork the premium rests on) and "
            "implied_vs_daily_at (the read time of the implied leg against the reference's set time). "
            "Cheap single number for agents converting KRW amounts."
        ),
        tags=["crypto", "korea", "fx", "usdkrw", "exchange-rate"],
        example_input={},
        input_schema=_obj({}),
        output_example={
            "ok": True, "as_of": "2026-12-21T23:22:19Z", "usd_krw": 1357.0,
            "fx": {"usdt_krw_upbit": 1357.0, "daily_reference_not_used_for_premium": 1342.24,
                   "daily_reference_updated": "Mon, 21 Dec 2026 00:02:31 +0000",
                   "daily_reference_next_update": "Tue, 22 Dec 2026 00:14:21 +0000",
                   "implied_vs_daily_pct": 1.1,
                   "implied_vs_daily_at": {"implied_read_at": "2026-12-21T23:22:19.120Z",
                                           "reference_set_at": "Mon, 21 Dec 2026 00:02:31 +0000",
                                           "reference_next_update": "Tue, 22 Dec 2026 00:14:21 +0000"},
                   "usd_krw": 1357.0, "source": "upbit KRW-USDT (live implied)"},
        },
        output_schema=_obj({
            "ok": {"type": "boolean"}, "as_of": {"type": "string"},
            "usd_krw": {"type": "number"}, "fx": {"type": "object"},
            "promo": {"type": "object"},
        }),
    ),
]

ROUTES_BY_KEY = {r.key: r for r in ROUTES}


def route_prices(env: dict | None = None) -> dict:
    env = os.environ if env is None else env
    out = {}
    for r in ROUTES:
        raw = (env.get(r.price_env) or r.default_price_usd).strip()
        try:
            if float(raw) <= 0:
                raise ValueError
        except ValueError:
            raise ValueError(f"{r.price_env} must be a positive number, got {raw!r}") from None
        out[r.key] = raw
    return out
