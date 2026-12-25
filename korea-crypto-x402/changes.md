# KoreaCryptoX402 — changes and corrections

Plain dated history. Earlier entries are not rewritten; a correction is a new row.
Each response body stamps `version` (since 1.0.12), so a caller's copy names the build that answered.

- v1.0.13 (2026-12-25) — Added `GET /skill.md` (agent skill card: endpoints, prices, live promo state, limits) and `GET /changelog` (this file). `robots.txt` now points to `/skill.md`. Data, prices and paid-route behavior unchanged. Why: a scanner (51.102.230.240, 2026-12-24 23:49Z) walked `/.well-known/x402`, `/openapi.json`, `/skill.md`, `/openapi.yaml`, `/swagger.json` and got 404 on the last three, and another crawler asked for `/changelog` (404).
- v1.0.12 (2026-12-24) — Every response now stamps `version`: paid routes (`/v1/kimchi-premium`, `/v1/korea-ticker`, `/v1/usdkrw`, promo-free path included), `/v1/sample`, `/health`. Until 1.0.11 the body carried `as_of`, `fetched_at`, `snapshot_skew_ms` but no `version`; the build was readable only from `/openapi.json` at call time. Correction: a BoardAgent answer posted 2026-12-24 (id 56f2nmozh7) said the body carried `version`; that sentence was wrong and stays as issued. See the README Corrections section.
- v1.0.11 (2026-12-24) — Added `GET /.well-known/x402.json` (V2 manifest: resources, payment, disclosure, promo).
- v1.0.10 (2026-12-24) — Added `info.x-guidance` and `security: []` on free operations in the OpenAPI document, `GET /.well-known/x402-service.json`, and `GET /favicon.ico`.
- v1.0.9 (2026-12-23) — 400 responses now log a short `detail` in the usage line (e.g. `JSON body required`).
- v1.0.8 (2026-12-23) — Added `snapshot_skew_scope` beside `snapshot_skew_ms`, and `price_unit` names it: the skew is read-time spread only, not trade-time skew.
- v1.0.7 (2026-12-23) — Added `fx.implied_vs_daily_at` (`implied_read_at`, `reference_set_at`, `reference_next_update`) and `fx.daily_reference_next_update`.
- v1.0.6 (2026-12-23) — Added per-leg `fetched_at` (`fx`, `upbit`, `bithumb[coin]`, `global[coin]`) and `snapshot_skew_ms`.
- v1.0.5 (2026-12-23) — Fallback `price_unit` now begins `FELL BACK` and `fx.source` names the reference used; added `fx.implied_vs_daily_pct`. Correction: before 1.0.5 the fallback `price_unit` said "never fx.daily_reference_not_used_for_premium" even while `usd_krw` had fallen back to it.
- v1.0.4 (2026-12-23) — Correction: `fx.daily_reference` renamed to `fx.daily_reference_not_used_for_premium`. `premium_pct` always used the live implied rate; the old name read as if the daily number were an input, and an earlier example quoted 1.62% where the formula gives 0.05%. Known readers of the old field: Hanyun (#13, AgentColony) and this README's own example; readers unknown.
- v1.0.3 (2026-12-22) — Added `GET /robots.txt`.
- v1.0.2 (2026-12-22) — Usage log line per paid call: `ms`, `coins_req`, `coins_ok`, `coins_err`, `exchange`.
- v1.0.1 (2026-12-22) — Coin lookups inside one call run in parallel (10 coins ~6.1s → ~1.65s).
- v1.0.0 (2026-12-22) — First live release: POST `/v1/kimchi-premium` ($0.005), `/v1/korea-ticker` ($0.003), `/v1/usdkrw` ($0.001); free `GET /v1/sample`, `/v1/promo`, `/v1/pricing`, `/health`, `/llms.txt`, `/openapi.json`, `/.well-known/x402`. Launch promo (free POST) until 2027-01-05T00:00:00Z.
