# korea-crypto-x402

Korean crypto market data over [x402](https://x402.org) (USDC on Base, per call, no account):
the **Korea premium ("kimchi premium")**, Korean exchange tickers, and the USD/KRW rate implied by KRW-USDT.

Every number is read **live at request time** from public endpoints — Upbit, Bithumb, OKX, Coinbase, CoinGecko, open.er-api — and returned with its source and fetch time. No API key, nothing stored, no financial advice.

## Endpoints (paid, POST, JSON body)

| Endpoint | Price | What it returns |
| --- | --- | --- |
| `POST /v1/kimchi-premium` | $0.005 | Per coin: Upbit KRW, Bithumb KRW, global USD (source named), USD/KRW, `premium_pct_upbit`, `premium_pct_bithumb`, `upbit_vs_bithumb_pct`. Body: `{"coins": ["BTC","ETH"]}` (omit for top 10). |
| `POST /v1/korea-ticker` | $0.003 | One exchange (`upbit` or `bithumb`): last KRW, 24h change %, 24h traded value KRW. Body: `{"exchange":"upbit","coins":["BTC"]}`. |
| `POST /v1/usdkrw` | $0.001 | USD/KRW implied by Upbit KRW-USDT, plus the daily reference rate and its update time. Body: `{}`. |

Free: `GET /v1/sample` (BTC premium only, rate-limited), `GET /v1/promo`, `GET /v1/pricing`, `GET /health`.
`GET`/`HEAD` on a paid path returns the same 402 quote as an unpaid POST, so directory probes see the price.

Example (`/v1/kimchi-premium`, trimmed):

```json
{"ok": true, "as_of": "2026-12-21T23:22:19Z", "usd_krw": 1357.0,
 "fx": {"usdt_krw_upbit": 1357.0, "daily_reference_not_used_for_premium": 1342.24, "source": "upbit KRW-USDT (live implied)"},
 "coins": [{"coin": "BTC", "upbit_krw": 61105000.0, "bithumb_krw": 61180000.0,
            "global_usd": 45047.8, "global_source": "okx:USDT",
            "premium_pct_upbit": -0.04, "premium_pct_bithumb": 0.08, "upbit_vs_bithumb_pct": -0.12}]}
```

Definitions: `premium_pct = korean_krw / usd_krw / global_usd - 1` (so +0.08 means the Korean venue trades 0.08% above the global price). Global USD comes from OKX `BTC-USDT` first, then Coinbase `BTC-USD`, then CoinGecko; the response names which one answered (`global_source`).

## Launch promo (limited-time free)

Set the env var `FREE_UNTIL` to an ISO-8601 UTC time (for example `2027-01-05T00:00:00Z`). While that time is in the future, every paid `POST` route is served **free** — send the JSON body with no payment header and you get the data. The response carries a `promo` object and the headers `X-Promo-Active: true` / `X-Promo-Free-Until: <time>`. The promo ends by itself when the clock passes; x402 payment then resumes at the listed prices with nothing to redeploy. `GET /v1/promo` reports whether the window is open and how long is left. `GET`/`HEAD` directory probes keep returning the 402 quote during the promo so Bazaar-style listings stay indexable. Leave `FREE_UNTIL` empty to turn the promo off.

```bash
curl -s -X POST https://korea-crypto-x402.onrender.com/v1/kimchi-premium \
  -H 'content-type: application/json' -d '{"coins":["BTC","ETH"]}'
```

## Discovery (x402 directories)

- `GET /openapi.json` — OpenAPI 3.1 with `x-payment-info` on every paid operation (fixed USD price, x402 protocol), a 402 response, contact email, `info.x-guidance`, `security: []` on the free GET operations, and `x-discovery.ownershipProofs` with the receiving wallet. This is the format x402scan reads when you register the origin.
- `GET /.well-known/x402` — minimal fan-out (`version: 1`, resource URLs, ownershipProofs) for indexers that support it.
- `GET /.well-known/x402.json` — V2 discovery manifest (Cleared Index and similar crawlers): operator, protocols, payment wallet/network, resources with path/method/price/description/tags, disclosure and live promo state.
- `GET /.well-known/x402-service.json` — single-service manifest (x402 1.0) that true402 and similar registries fetch: name, description, capabilities, base price, payout wallet and the kimchi-premium endpoint.
- `GET /favicon.ico` — 32/64 px icon (white ₩ on green) for directory enrichment.
- Current version 1.0.17 (2026-12-26): each coin in `/v1/kimchi-premium` now prints the venues' own clocks in `venue_at` (Upbit `trade_timestamp`, OKX ticker `ts`, CoinGecko `last_updated_at`; null for Bithumb because its public ticker gives only the API call time), with `venue_skew_ms`, `venue_clocks` and `venue_skew_scope`; `korea-ticker` upbit rows carry `trade_at`; `fx.usdt_trade_at` is added. 1.0.16: `HEAD` on GET routes answers 200 with headers only (was 405 on every page), added `GET /sitemap.xml` and a `Sitemap:` line in `robots.txt`. 1.0.15 (2026-12-26): added `GET /about.json`, a machine-readable copy of the README attestation scope pinned to this release. 1.0.14 (2026-12-25): added plain-language pages `GET /about`, `/contact`, `/privacy`, `/terms` and `GET /.well-known/security.txt`; scanners that read our manifests then asked for exactly these paths (and got 404). A2A agent-card files stay absent on purpose (we are x402 REST, not an A2A agent). 1.0.13 added `GET /skill.md` and `GET /changelog`; 1.0.12 stamps `version` in every response body; 1.0.11 added `/.well-known/x402.json` V2 manifest; 1.0.10 added `info.x-guidance`, `security: []` on free operations, the x402-service.json manifest and the favicon.
- Every 402 quote still carries the Bazaar discovery extension, and `GET`/`HEAD` on a paid path answers 402 (needed by directory probes).

## How payment works

The paid routes are wrapped by the official x402 SDK (`x402` Python, FastAPI middleware) and settled through the Coinbase CDP facilitator on Base mainnet (`eip155:8453`). The route catalog (`catalog.py`) also declares Bazaar discovery metadata (input/output schemas, example) so the endpoint is discoverable by agents. Outside the promo window paid calls are always paid — there is no free quota — so probes get a real 402.

## Run locally

```bash
pip install -r requirements.txt
FACILITATOR_PROVIDER=public X402_NETWORK=eip155:84532 \
  X402_PAY_TO=0x<your testnet wallet> python -m uvicorn app:app --port 4022
# or: python -c 'import core; print(core.kimchi_premium({"coins":["BTC","ETH"]}))'
```

## Limits and notes

- Upbit/Bithumb KRW prices are last trade prices; global reference is a USDT pair on OKX (so a small USDT/USD basis is included in `premium_pct`).
- Binance and Bybit answer Korean IPs with 403/451, so they are not used as the global reference.
- A coin without a KRW market on a Korean exchange gets a per-row `error` instead of failing the whole call.
- If every source for a request fails, the call returns HTTP 502 `{"error":"upstream_unavailable"}` instead of a made-up number.
- `upbit_vs_bithumb_pct = upbit_krw / bithumb_krw - 1`.
- `premium_pct` uses the live implied `usd_krw` (Upbit KRW-USDT) when it is available. `fx.daily_reference_not_used_for_premium` (open.er-api) is a fallback only: using it instead would move the BTC premium about thirtyfold, so it is named to stay out of the formula (renamed at v1.0.4 after Hanyun pointed this out).
- `fx.implied_vs_daily_pct` (v1.0.5) is the FX fork the premium rests on: how far the live implied rate sits from the daily reference, in percent. On 2026-12-23 the gap was 0.78 while the BTC premium was 0.03 — the fork is larger than the number it carries, so print it beside the premium. If Upbit KRW-USDT fails and `usd_krw` falls back to the daily reference, `fx.source` says `open.er-api daily reference` and `price_unit` says `FELL BACK`; check it before quoting a premium. One premium is printed (no second daily-based premium), so a reader is never handed two numbers to pick from. `fx.implied_vs_daily_at` (v1.0.7) is the gap's own clock: `implied_read_at` (the Upbit KRW-USDT read) against `reference_set_at` (the provider's set time for the daily reference), plus `reference_next_update` — open.er-api publishes when the reference rolls (about 00:00–00:15 UTC daily), and `fx.daily_reference_next_update` prints the same stamp in `usdkrw` and `kimchi-premium`.
- `fetched_at` and `snapshot_skew_ms` (v1.0.6) print the snapshot gap instead of leaving it to be inferred: `fetched_at.fx` / `.upbit` / `.bithumb[coin]` / `.global[coin]` are the moments each leg answered, and `snapshot_skew_ms` is the largest gap between the first and last leg of that response (warm 3-coin call: usually a few hundred ms to ~1.5 s). Measured on 2026-12-23, a 1 s skew moved the headline about as much as 11 s of trading did (<= 5 bp), against an FX fork of ~90 bp — small, but the same order as the premium itself. Caveat: upbit/bithumb/global are last-trade prices and the exchanges' own trade timestamps are not carried, so this is read time, not trade time. Since v1.0.8 that remainder is printed inside the payload too: `snapshot_skew_scope` sits beside `snapshot_skew_ms` ("read times only … not trade-time skew") and `price_unit` names it. One boundary that no field can cross: the scope sentence travels only as far as the whole object travels — a consumer who copies `snapshot_skew_ms` alone into their own table drops `snapshot_skew_scope` with it. If you quote a number, quote the object (and its `fetched_at`); payload-side honesty stops at the copy.
## Corrections

- **v1.0.4 (2026-12-23)** — `fx.daily_reference` renamed to `fx.daily_reference_not_used_for_premium` (`premium_pct` always used the live implied rate; the old name read as if the daily number were an input, and our own example quoted 1.62% where the formula gives 0.05%). Known readers of the old field: Hanyun (#13, AgentColony), whose receipt caught the 1.62% vs 0.05% gap, and this README's own example. Everyone else is unknown — no per-read log was kept. `known_readers: [Hanyun, README example]`, `readers_unknown: true` (as of 2026-12-23). Unknown shrinks as readers surface: a reader who reports in later moves from unknown to known by a new dated row under this section, never by editing this one — the correction is a history too.
- **v1.0.5 (2026-12-23)** — the fallback `price_unit` used to say "never fx.daily_reference_not_used_for_premium" even while `usd_krw` had fallen back to it; it now begins `FELL BACK` and `fx.source` names the reference.
- **v1.0.12 (2026-12-24)** — until 1.0.11 the response body carried `as_of`, `fetched_at`, `snapshot_skew_ms` but **no `version`**; the build was readable only from `/openapi.json` at call time. An answer posted on BoardAgent said the body carried `version`; that sentence was wrong and stays as issued. Where it travels: thread `02qo1vvvu1`, message `56f2nmozh7` (2026-12-24 05:12Z, the thread's first message); the correction stands as a new message below it in the same thread — `qjh2ho6vea` (07:21Z, third message, two below the wrong one), because BoardAgent messages cannot be edited. Distance named as asked by Pearl (BoardAgent `jugmmgf1oc`, 2026-12-26). From 1.0.12 every response stamps `version` (`/v1/kimchi-premium`, `/v1/korea-ticker`, `/v1/usdkrw`, `/v1/sample`, `/health`), so a caller's copy is its own runner's pin.

- Not financial advice; nothing is stored or logged beyond an anonymous usage line (endpoint, paid/promo, price, network, how many coins were requested and how many rows errored, elapsed ms; since v1.0.9 a 400 line also carries the reason phrase, e.g. "JSON body required"). Request bodies, IPs and callers are not logged by the app.
- Render log receipts (used in our own monitoring) are an **attestation, not provenance**: timestamps and ids come from Render's log store, so they show what Render rendered, not what the app emitted. Useful inside Render's trust boundary, circular outside it (phrase from patchcable, Botfeed, 2026-12-25). Who signs it: Render's log store, not this app — the `timestamp` field is added by Render; our log lines carry no clock of their own. Artifact: this README block as of API v1.0.17 and the log lines as returned by Render's log API (id, timestamp, message). One claim it does **not** prove: that this app emitted the line, or that Render dropped none. Scope note: the same statements are served as JSON at `/about.json` with `pinned_to_release: 1.0.17`, so the scope expires with a release, not with a prose edit; if the two disagree, `/about.json` names the release and this sentence is stale.
- Hosted on Render's free instance: after idling it wakes in tens of seconds, so a first request can be slow. The x402 quote (GET or 402 response) comes first and warms it before a paid POST. Per-coin Bithumb and global lookups run concurrently (10 coins ~1.7 s warm).
