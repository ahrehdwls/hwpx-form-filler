"""Korean crypto market data core (stdlib urllib only).

Sources (all public, no API key):
  KRW markets : Upbit  https://api.upbit.com/v1/ticker?markets=KRW-...
                Bithumb https://api.bithumb.com/public/ticker/<SYM>_KRW
  Global USD  : OKX (USDT ticker), fallback Coinbase (USD spot), fallback CoinGecko
  USD/KRW     : implied by Upbit KRW-USDT, and daily reference from open.er-api.com

Every response carries the fetch time and the source of each number so a reader
can re-walk it. Nothing here is financial advice.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import re
import time
import urllib.error
import urllib.request

UA = {"User-Agent": "korea-crypto-x402/0.1 (+https://github.com/ahrehdwls/korea-crypto-x402)"}
DEFAULT_COINS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "DOT", "TRX"]
SYMBOL_RE = re.compile(r"^[A-Za-z0-9]{2,10}$")
COINGECKO_IDS = {
    "BTC": "bitcoin", "ETH": "ethereum", "XRP": "ripple", "SOL": "solana",
    "DOGE": "dogecoin", "ADA": "cardano", "AVAX": "avalanche-2", "LINK": "chainlink",
    "DOT": "polkadot", "TRX": "tron", "USDT": "tether", "SUI": "sui",
}
DISCLAIMER = ("Public exchange prices read at request time. Not financial advice. "
              "Binance and Bybit block Korean IPs, so the global reference is OKX (USDT), "
              "then Coinbase (USD), then CoinGecko.")


class UpstreamError(RuntimeError):
    pass


def _get(url, timeout=8):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _iso(ts):
    """ISO-8601 UTC with milliseconds, for per-leg fetch times."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts)) + ".%03dZ" % int((ts % 1) * 1000)


def _ms(value):
    """Venue millisecond epoch -> int, or None if missing/unusable."""
    try:
        v = int(float(value))
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _iso_ms(ms):
    """Venue millisecond epoch -> ISO-8601 UTC with milliseconds (None passes through)."""
    return _iso(ms / 1000.0) if ms else None


def _timed(fn, coin):
    """Call fn(coin) and stamp the moment its answer arrived."""
    result = fn(coin)
    return result, time.time()


def _map(fn, items, workers=8):
    """Run per-item upstream calls (bithumb, global) concurrently, order kept."""
    items = list(items)
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
        return list(pool.map(fn, items))


def validate_coins(coins):
    if coins is None:
        return list(DEFAULT_COINS)
    if isinstance(coins, str):
        coins = [c.strip() for c in coins.split(",") if c.strip()]
    if not isinstance(coins, list):
        raise ValueError("coins must be an array of symbols like [\"BTC\",\"ETH\"]")
    if not coins:
        raise ValueError("coins must not be empty")
    if len(coins) > 20:
        raise ValueError("coins: at most 20 per call")
    out = []
    for c in coins:
        if not isinstance(c, str) or not SYMBOL_RE.match(c.strip()):
            raise ValueError(f"bad coin symbol: {c!r}")
        out.append(c.strip().upper())
    return list(dict.fromkeys(out))


def upbit_ticker(coins):
    """KRW prices from Upbit for a list of coin symbols."""
    markets = ",".join("KRW-" + c for c in coins)
    data = _get("https://api.upbit.com/v1/ticker?markets=" + markets)
    out = {}
    for row in data:
        sym = row["market"].split("-", 1)[1]
        out[sym] = {
            "krw": row["trade_price"],
            "change_24h_pct": round(row.get("signed_change_rate", 0) * 100, 3),
            "volume_24h_krw": round(row.get("acc_trade_price_24h", 0)),
            "trade_at_ms": _ms(row.get("trade_timestamp")),
        }
    return out


def bithumb_ticker(coin):
    """KRW price from Bithumb for one coin symbol (None if no market)."""
    try:
        j = _get("https://api.bithumb.com/public/ticker/%s_KRW" % coin)
    except (urllib.error.HTTPError, urllib.error.URLError, ValueError, TimeoutError):
        return None
    if not isinstance(j, dict) or j.get("status") != "0000" or not isinstance(j.get("data"), dict):
        return None
    d = j["data"]
    try:
        return {
            "krw": float(d["closing_price"]),
            "change_24h_pct": round(float(d.get("fluctate_rate_24H", 0)), 3),
            "volume_24h_krw": round(float(d.get("acc_trade_value_24H", 0))),
        }
    except (KeyError, TypeError, ValueError):
        return None


def global_usd(coin):
    """USD price from a global venue: OKX (USDT) -> Coinbase (USD) -> CoinGecko."""
    try:
        j = _get("https://www.okx.com/api/v5/market/ticker?instId=%s-USDT" % coin)
        last = float(j["data"][0]["last"])
        if last > 0:
            return {"usd": last, "source": "okx:USDT",
                    "venue_at_ms": _ms(j["data"][0].get("ts")), "venue_clock": "okx ticker ts"}
    except (urllib.error.HTTPError, urllib.error.URLError, ValueError, KeyError, TypeError,
            IndexError, TimeoutError):
        pass
    try:
        j = _get("https://api.coinbase.com/v2/prices/%s-USD/spot" % coin)
        amt = float(j["data"]["amount"])
        if amt > 0:
            return {"usd": amt, "source": "coinbase:USD"}
    except (urllib.error.HTTPError, urllib.error.URLError, ValueError, KeyError, TypeError,
            TimeoutError):
        pass
    cid = COINGECKO_IDS.get(coin)
    if cid:
        try:
            j = _get("https://api.coingecko.com/api/v3/simple/price?ids=%s&vs_currencies=usd"
                     "&include_last_updated_at=true" % cid)
            amt = float(j[cid]["usd"])
            if amt > 0:
                lu = _ms(j[cid].get("last_updated_at"))
                return {"usd": amt, "source": "coingecko:USD",
                        "venue_at_ms": lu * 1000 if lu else None,
                        "venue_clock": "coingecko last_updated_at"}
        except (urllib.error.HTTPError, urllib.error.URLError, ValueError, KeyError, TypeError,
                TimeoutError):
            pass
    return None


def usdkrw_rate():
    """USD/KRW: live implied rate from Upbit KRW-USDT plus a daily reference."""
    out = {}
    t_implied = None
    try:
        u = upbit_ticker(["USDT"]).get("USDT")
        if u and u.get("krw", 0) > 0:
            out["usdt_krw_upbit"] = u["krw"]
            t_implied = time.time()
            if u.get("trade_at_ms"):
                out["usdt_trade_at"] = _iso_ms(u["trade_at_ms"])
    except (urllib.error.HTTPError, urllib.error.URLError, ValueError, TimeoutError):
        pass
    try:
        j = _get("https://open.er-api.com/v6/latest/USD")
        r = (j.get("rates") or {}).get("KRW")
        if r:
            out["daily_reference_not_used_for_premium"] = round(float(r), 2)
            out["daily_reference_updated"] = j.get("time_last_update_utc")
            nxt = j.get("time_next_update_utc")
            if nxt:
                out["daily_reference_next_update"] = nxt
    except (urllib.error.HTTPError, urllib.error.URLError, ValueError, KeyError, TimeoutError):
        pass
    out["fetched_at"] = _iso(time.time())
    if "usdt_krw_upbit" in out and "daily_reference_not_used_for_premium" in out:
        d = out["daily_reference_not_used_for_premium"]
        if d:
            # How far the live implied rate sits from the daily reference, in percent.
            # This is the FX fork the premium rests on; print it beside the premium,
            # with its own at: the implied leg's read time against the day's reference.
            out["implied_vs_daily_pct"] = round((out["usdt_krw_upbit"] / d - 1) * 100, 2)
            at = {"implied_read_at": _iso(t_implied) if t_implied else out["fetched_at"],
                  "reference_set_at": out["daily_reference_updated"]}
            if out.get("daily_reference_next_update"):
                at["reference_next_update"] = out["daily_reference_next_update"]
            out["implied_vs_daily_at"] = at
    if "usdt_krw_upbit" in out:
        out["usd_krw"] = out["usdt_krw_upbit"]
        out["source"] = "upbit KRW-USDT (live implied)"
    elif "daily_reference_not_used_for_premium" in out:
        out["usd_krw"] = out["daily_reference_not_used_for_premium"]
        out["source"] = "open.er-api daily reference"
    return out


def usdkrw(_data=None):
    fx = usdkrw_rate()
    if "usd_krw" not in fx:
        raise UpstreamError("no USD/KRW source answered (upbit KRW-USDT, open.er-api)")
    return {"ok": True, "as_of": _now(), "usd_krw": fx["usd_krw"], "fx": fx,
            "disclaimer": DISCLAIMER}


def korea_ticker(data=None):
    data = data or {}
    coins = validate_coins(data.get("coins"))
    ex = (data.get("exchange") or "upbit").strip().lower()
    if ex not in ("upbit", "bithumb"):
        raise ValueError("exchange must be upbit or bithumb")
    if ex == "upbit":
        try:
            up = upbit_ticker(coins)
        except urllib.error.HTTPError:
            # Upbit rejects the whole batch (404) if any market is unknown: retry per coin
            up = {}
            for c in coins:
                try:
                    up.update(upbit_ticker([c]))
                except (urllib.error.HTTPError, ValueError):
                    pass
        except (urllib.error.URLError, TimeoutError) as exc:
            raise UpstreamError(f"upbit unreachable: {exc}") from None
        rows = [{"coin": c, **{k: v for k, v in up[c].items() if k != "trade_at_ms"},
                 "trade_at": _iso_ms(up[c].get("trade_at_ms"))} if c in up else {"coin": c, "error": "no KRW market on upbit"}
                for c in coins]
    else:
        rows = []
        for c, d in zip(coins, _map(bithumb_ticker, coins)):
            rows.append({"coin": c, **d} if d else {"coin": c, "error": "no KRW market on bithumb"})
    if not any("krw" in r for r in rows):
        raise UpstreamError("no requested coin has a KRW market on " + ex)
    return {"ok": True, "as_of": _now(), "exchange": ex, "coins": rows,
            "source": f"{ex} public ticker",
            "trade_at_note": ("trade_at is the exchange's own last-trade timestamp where it publishes one "
                              "(Upbit trade_timestamp); Bithumb's public ticker carries no trade clock, "
                              "so its rows have no trade_at"),
            "disclaimer": DISCLAIMER}


def kimchi_premium(data=None):
    data = data or {}
    coins = validate_coins(data.get("coins"))
    fx = usdkrw_rate()
    fx_t = time.time()
    rate = fx.get("usd_krw")
    if not rate:
        raise UpstreamError("no USD/KRW rate (upbit KRW-USDT and open.er-api both failed)")
    up = {}
    try:
        up = upbit_ticker(coins)
        up_t = time.time()
    except urllib.error.HTTPError as exc:
        # Upbit rejects the whole batch (404) if any market is unknown: retry per coin
        for c in coins:
            try:
                up.update(upbit_ticker([c]))
            except (urllib.error.HTTPError, urllib.error.URLError, ValueError, TimeoutError):
                pass
        up_t = time.time()
    except (urllib.error.URLError, ValueError, TimeoutError):
        up = {}
        up_t = time.time()
    rows = []
    # Per-coin Bithumb and global USD lookups run concurrently (10 coins: ~6s -> ~2s).
    # Each result is stamped with the moment its leg arrived, so the snapshot gap
    # between venues can be printed instead of inferred.
    with ThreadPoolExecutor(max_workers=min(12, max(1, len(coins) * 2))) as pool:
        b_futs = [pool.submit(_timed, bithumb_ticker, c) for c in coins]
        g_futs = [pool.submit(_timed, global_usd, c) for c in coins]
        bs = [f.result() for f in b_futs]
        gs = [f.result() for f in g_futs]
    for c, (b, _bt), (g, _gt) in zip(coins, bs, gs):
        row = {"coin": c}
        u = up.get(c)
        if u:
            row["upbit_krw"] = u["krw"]
            row["upbit_change_24h_pct"] = u["change_24h_pct"]
        if b:
            row["bithumb_krw"] = b["krw"]
            row["bithumb_change_24h_pct"] = b["change_24h_pct"]
        if g:
            row["global_usd"] = g["usd"]
            row["global_source"] = g["source"]
        # The venues' own clocks, where a venue publishes one (see venue_clocks).
        # Bithumb's public ticker has no trade clock, so its slot stays null.
        u_ms = u.get("trade_at_ms") if u else None
        g_ms = g.get("venue_at_ms") if g else None
        row["venue_at"] = {"upbit": _iso_ms(u_ms), "bithumb": None, "global": _iso_ms(g_ms)}
        both = [m for m in (u_ms, g_ms) if m]
        row["venue_skew_ms"] = (max(both) - min(both)) if len(both) == 2 else None
        if g:
            if u:
                row["premium_pct_upbit"] = round((u["krw"] / rate / g["usd"] - 1) * 100, 2)
            if b:
                row["premium_pct_bithumb"] = round((b["krw"] / rate / g["usd"] - 1) * 100, 2)
            if u and b:
                row["upbit_vs_bithumb_pct"] = round((u["krw"] / b["krw"] - 1) * 100, 2)
        if len(row) == 1:
            row["error"] = "no data from upbit/bithumb/global for this coin"
        rows.append(row)
    if all("error" in r for r in rows):
        raise UpstreamError("no data for any requested coin")
    leg_times = [fx_t, up_t] + [t for _, t in bs] + [t for _, t in gs]
    fetched_at = {
        "fx": fx.get("fetched_at") or _iso(fx_t),
        "upbit": _iso(up_t),
        "bithumb": {c: _iso(t) for c, (_, t) in zip(coins, bs)},
        "global": {c: _iso(t) for c, (_, t) in zip(coins, gs)},
    }
    skew_ms = int(round((max(leg_times) - min(leg_times)) * 1000))
    if fx.get("source", "").startswith("open.er-api"):
        unit = ("KRW for Korean venues, USD for global; premium_pct = korean_krw / usd_krw / global_usd - 1, "
                "where usd_krw FELL BACK to fx.daily_reference_not_used_for_premium (open.er-api daily reference) "
                "because Upbit KRW-USDT did not answer — read fx.source before using premium_pct; "
                "fetched_at (fx/upbit/bithumb/global) is when each leg was read, snapshot_skew_ms their max gap "
                "(read times only, not exchange trade times — see snapshot_skew_scope)")
    else:
        unit = ("KRW for Korean venues, USD for global; premium_pct = korean_krw / usd_krw / global_usd - 1, "
                "using usd_krw (live implied Upbit KRW-USDT when available) and never "
                "fx.daily_reference_not_used_for_premium; fx.implied_vs_daily_pct = how far that implied rate sits "
                "from the daily reference (the FX fork the premium rests on; fx.implied_vs_daily_at names both clocks); fetched_at "
                "(fx/upbit/bithumb/global) is when each leg was read, snapshot_skew_ms their max gap "
                "(read times only, not exchange trade times — see snapshot_skew_scope)")
    skew_scope = ("fetched_at and snapshot_skew_ms are measured on this server's read times only"
                  " (when each venue leg answered); the venues' own clocks are printed separately in"
                  " coins[].venue_at (see venue_clocks), and snapshot_skew_ms does not include them")
    venue_clocks = {
        "upbit": "trade_timestamp — the time of the last trade at that price, as Upbit publishes it",
        "bithumb": "null on purpose: Bithumb's public ticker carries only `date`, which its docs define as the time the API was called, not a trade or price clock",
        "global": "okx:USDT = OKX ticker ts, that venue's ticker snapshot time (its docs do not call it the last trade time); coingecko:USD = last_updated_at; coinbase:USD has no timestamp in its spot response (null)",
    }
    venue_skew_scope = ("venue_skew_ms is coins[].venue_at upbit vs global in milliseconds for that coin, present only"
                        " when both venues published a clock (null otherwise); the two clocks are defined in venue_clocks"
                        " and are not the same clock as snapshot_skew_ms")
    return {
        "ok": True, "as_of": _now(), "usd_krw": rate, "fx": fx, "coins": rows,
        "fetched_at": fetched_at, "snapshot_skew_ms": skew_ms, "snapshot_skew_scope": skew_scope,
        "venue_clocks": venue_clocks, "venue_skew_scope": venue_skew_scope,
        "price_unit": unit,
        "disclaimer": DISCLAIMER,
    }


TOOLS = {
    "kimchi-premium": kimchi_premium,
    "korea-ticker": korea_ticker,
    "usdkrw": usdkrw,
}
