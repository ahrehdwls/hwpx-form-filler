"""Configuration with payment safety switches (pure stdlib).

The app refuses to start (ConfigError) instead of accepting a payment it
cannot settle: placeholder wallet, missing facilitator keys, public testnet
facilitator on mainnet, or mainnet without explicit opt-in.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone

TESTNET = "eip155:84532"  # Base Sepolia
MAINNET = "eip155:8453"   # Base
ZERO_ADDRESS = "0x" + "0" * 40
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")

DESCRIPTION = (
    "Korean crypto market data over x402: the Korea premium (Upbit / Bithumb KRW "
    "price vs global USD, implied USD/KRW), Korean exchange tickers, and the "
    "USD/KRW rate implied by KRW-USDT. Prices are read live from public Upbit, "
    "Bithumb, OKX, Coinbase and CoinGecko endpoints; no API key, nothing stored. "
    "Not financial advice."
)
TAGS = ["crypto", "korea", "kimchi-premium", "exchange-data", "fx"]


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    facilitator_provider: str  # "cdp" | "public"
    network: str
    allow_mainnet: bool
    pay_to: str
    cdp_api_key_id: str
    cdp_api_key_secret: str
    prices: dict  # route key -> USD price string (see catalog.py)
    rate_limit_per_minute: int
    max_body_bytes: int
    public_base_url: str
    free_until: str  # canonical ISO-8601 UTC string, "" when the promo is off
    free_until_ts: float  # epoch seconds, 0.0 when off

    @property
    def is_mainnet(self) -> bool:
        return self.network == MAINNET


def load_config(env: dict | None = None) -> Config:
    env = os.environ if env is None else env
    get = lambda k, d="": (env.get(k) or d).strip()

    provider = get("FACILITATOR_PROVIDER", "cdp").lower()
    network = get("X402_NETWORK", MAINNET)
    allow_mainnet = get("ALLOW_MAINNET", "false").lower() in ("1", "true", "yes")
    pay_to = get("X402_PAY_TO")
    key_id = get("CDP_API_KEY_ID")
    key_secret = get("CDP_API_KEY_SECRET")

    from catalog import route_prices
    try:
        prices = route_prices(env)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None

    if provider not in ("cdp", "public"):
        raise ConfigError(f"FACILITATOR_PROVIDER must be cdp or public, got {provider!r}")
    if network not in (TESTNET, MAINNET):
        raise ConfigError(f"X402_NETWORK must be {TESTNET} or {MAINNET}, got {network!r}")
    if not ADDRESS_RE.match(pay_to) or pay_to.lower() == ZERO_ADDRESS:
        raise ConfigError("X402_PAY_TO must be a real receiving wallet address")
    if network == MAINNET and not allow_mainnet:
        raise ConfigError("Mainnet refused: set ALLOW_MAINNET=true")
    if provider == "public" and network == MAINNET:
        raise ConfigError("Public x402.org facilitator is testnet-only; use cdp for mainnet")
    if provider == "cdp" and not (key_id and key_secret):
        raise ConfigError("CDP_API_KEY_ID and CDP_API_KEY_SECRET are required for cdp")

    free_raw = get("FREE_UNTIL")
    free_until, free_until_ts = parse_free_until(free_raw)

    return Config(
        facilitator_provider=provider,
        network=network,
        allow_mainnet=allow_mainnet,
        pay_to=pay_to,
        cdp_api_key_id=key_id,
        cdp_api_key_secret=key_secret,
        prices=prices,
        rate_limit_per_minute=int(get("RATE_LIMIT_PER_MINUTE", "30")),
        max_body_bytes=int(get("MAX_BODY_BYTES", "16384")),
        public_base_url=get("PUBLIC_BASE_URL").rstrip("/"),
        free_until=free_until,
        free_until_ts=free_until_ts,
    )


def parse_free_until(raw: str) -> tuple[str, float]:
    """Parse FREE_UNTIL ("2027-01-05T00:00:00Z" or "2027-01-05") -> (iso, epoch).

    Empty -> ("", 0.0) = promo off. Unparseable -> ConfigError so a typo never
    silently keeps a paid API free forever.
    """
    raw = (raw or "").strip()
    if not raw:
        return "", 0.0
    text = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        raise ConfigError(
            f"FREE_UNTIL must be ISO-8601 like 2027-01-05T00:00:00Z, got {raw!r}") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), dt.timestamp()
