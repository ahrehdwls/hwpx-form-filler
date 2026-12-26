"""Offline unit tests for core.py (no network)."""
import unittest
from unittest import mock

import core


class TestValidateCoins(unittest.TestCase):
    def test_default(self):
        self.assertEqual(len(core.validate_coins(None)), 10)
        self.assertEqual(core.validate_coins("btc,eth"), ["BTC", "ETH"])
        self.assertEqual(core.validate_coins(["btc", "BTC"]), ["BTC"])

    def test_errors(self):
        for bad in ([], ["B T"], ["x"], ["A"] * 21, "not a list?" * 0):
            with self.assertRaises(ValueError):
                core.validate_coins(bad)


class TestKimchi(unittest.TestCase):
    @mock.patch.object(core, "global_usd", side_effect=lambda c: {"usd": 100.0, "source": "okx:USDT"})
    @mock.patch.object(core, "bithumb_ticker", side_effect=lambda c: {"krw": 139000.0, "change_24h_pct": 1.0, "volume_24h_krw": 1})
    @mock.patch.object(core, "upbit_ticker", side_effect=lambda cs: {c: {"krw": 140000.0, "change_24h_pct": 2.0, "volume_24h_krw": 1} for c in cs})
    @mock.patch.object(core, "usdkrw_rate", side_effect=lambda: {"usd_krw": 1350.0, "source": "test"})
    def test_premium_math(self, *_):
        r = core.kimchi_premium({"coins": ["BTC"]})
        c = r["coins"][0]
        self.assertEqual(c["premium_pct_upbit"], round((140000 / 1350 / 100 - 1) * 100, 2))
        self.assertEqual(c["premium_pct_bithumb"], round((139000 / 1350 / 100 - 1) * 100, 2))
        self.assertEqual(c["upbit_vs_bithumb_pct"], round((140000 / 139000 - 1) * 100, 2))
        self.assertEqual(c["global_source"], "okx:USDT")

    @mock.patch.object(core, "usdkrw_rate", side_effect=lambda: {})
    def test_no_fx_raises(self, *_):
        with self.assertRaises(core.UpstreamError):
            core.kimchi_premium({"coins": ["BTC"]})

    @mock.patch.object(core, "global_usd", side_effect=lambda c: {"usd": 100.0, "source": "okx:USDT"})
    @mock.patch.object(core, "bithumb_ticker", side_effect=lambda c: {"krw": 139000.0, "change_24h_pct": 1.0})
    @mock.patch.object(core, "upbit_ticker", side_effect=lambda cs: {c: {"krw": 140000.0, "change_24h_pct": 2.0} for c in cs})
    @mock.patch.object(core, "usdkrw_rate", side_effect=lambda: {"usd_krw": 1337.54, "source": "open.er-api daily reference"})
    def test_fallback_price_unit_says_so(self, *_):
        r = core.kimchi_premium({"coins": ["BTC"]})
        self.assertIn("FELL BACK", r["price_unit"])


class TestUsdkrwFork(unittest.TestCase):
    @mock.patch.object(core, "_get", side_effect=lambda url: {"rates": {"KRW": 1337.54}, "time_last_update_utc": "t"})
    @mock.patch.object(core, "upbit_ticker", side_effect=lambda cs: {"USDT": {"krw": 1348.0}})
    def test_implied_vs_daily_pct(self, *_):
        fx = core.usdkrw_rate()
        self.assertEqual(fx["usd_krw"], 1348.0)
        self.assertEqual(fx["implied_vs_daily_pct"], round((1348.0 / 1337.54 - 1) * 100, 2))
        self.assertEqual(fx["implied_vs_daily_pct"], 0.78)
        at = fx["implied_vs_daily_at"]
        self.assertEqual(at["reference_set_at"], "t")
        self.assertRegex(at["implied_read_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        self.assertNotIn("reference_next_update", at)


    @mock.patch.object(core, "_get", side_effect=lambda url: {"rates": {"KRW": 1337.54}, "time_last_update_utc": "t",
                                                             "time_next_update_utc": "n"})
    @mock.patch.object(core, "upbit_ticker", side_effect=lambda cs: {"USDT": {"krw": 1348.0}})
    def test_gap_carries_next_reference_time(self, *_):
        fx = core.usdkrw_rate()
        self.assertEqual(fx["daily_reference_next_update"], "n")
        self.assertEqual(fx["implied_vs_daily_at"]["reference_next_update"], "n")


class TestSnapshotStamps(unittest.TestCase):
    @mock.patch.object(core, "global_usd", side_effect=lambda c: {"usd": 100.0, "source": "okx:USDT"})
    @mock.patch.object(core, "bithumb_ticker", side_effect=lambda c: {"krw": 139000.0, "change_24h_pct": 1.0})
    @mock.patch.object(core, "upbit_ticker", side_effect=lambda cs: {c: {"krw": 140000.0, "change_24h_pct": 2.0} for c in cs})
    @mock.patch.object(core, "usdkrw_rate", side_effect=lambda: {"usd_krw": 1350.0, "source": "test",
                                                                  "fetched_at": "2026-12-23T05:00:00.000Z"})
    def test_fetched_at_shape(self, *_):
        r = core.kimchi_premium({"coins": ["BTC", "ETH"]})
        fa = r["fetched_at"]
        self.assertEqual(fa["fx"], "2026-12-23T05:00:00.000Z")
        self.assertRegex(fa["upbit"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        self.assertEqual(set(fa["bithumb"]), {"BTC", "ETH"})
        self.assertEqual(set(fa["global"]), {"BTC", "ETH"})
        self.assertGreaterEqual(r["snapshot_skew_ms"], 0)
        self.assertLess(r["snapshot_skew_ms"], 60000)
        self.assertIn("read times only", r["snapshot_skew_scope"])
        self.assertIn("does not include them", r["snapshot_skew_scope"])
        self.assertIn("snapshot_skew_scope", r["price_unit"])
        # Venue clocks sit beside the read-time stamps, null where a venue gives none.
        for row in r["coins"]:
            self.assertEqual(set(row["venue_at"]), {"upbit", "bithumb", "global"})
            self.assertIsNone(row["venue_at"]["bithumb"])
        self.assertIn("called", r["venue_clocks"]["bithumb"])
        self.assertIn("venue_at", r["venue_skew_scope"])

    @mock.patch.object(core, "global_usd", side_effect=lambda c: {"usd": 100.0, "source": "okx:USDT",
                                                                   "venue_at_ms": 1798251976000})
    @mock.patch.object(core, "bithumb_ticker", side_effect=lambda c: {"krw": 139000.0, "change_24h_pct": 1.0})
    @mock.patch.object(core, "upbit_ticker", side_effect=lambda cs: {c: {"krw": 140000.0, "change_24h_pct": 2.0,
                                                                        "trade_at_ms": 1798251970000} for c in cs})
    @mock.patch.object(core, "usdkrw_rate", side_effect=lambda: {"usd_krw": 1350.0, "source": "test",
                                                                  "fetched_at": "2026-12-23T05:00:00.000Z"})
    def test_venue_clocks_are_printed_per_coin(self, *_):
        r = core.kimchi_premium({"coins": ["BTC"]})
        row = r["coins"][0]
        self.assertRegex(row["venue_at"]["upbit"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        self.assertRegex(row["venue_at"]["global"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        self.assertEqual(row["venue_skew_ms"], 6000)

    @mock.patch.object(core, "global_usd", side_effect=lambda c: {"usd": 100.0, "source": "coinbase:USD"})
    @mock.patch.object(core, "bithumb_ticker", side_effect=lambda c: {"krw": 139000.0, "change_24h_pct": 1.0})
    @mock.patch.object(core, "upbit_ticker", side_effect=lambda cs: {c: {"krw": 140000.0, "change_24h_pct": 2.0,
                                                                        "trade_at_ms": 1798251970000} for c in cs})
    @mock.patch.object(core, "usdkrw_rate", side_effect=lambda: {"usd_krw": 1350.0, "source": "test",
                                                                  "fetched_at": "2026-12-23T05:00:00.000Z"})
    def test_venue_skew_null_when_only_one_clock(self, *_):
        r = core.kimchi_premium({"coins": ["BTC"]})
        row = r["coins"][0]
        self.assertIsNone(row["venue_at"]["global"])
        self.assertIsNone(row["venue_skew_ms"])


class TestKoreaTicker(unittest.TestCase):
    def test_bad_exchange(self):
        with self.assertRaises(ValueError):
            core.korea_ticker({"exchange": "binance"})

    @mock.patch.object(core, "bithumb_ticker", side_effect=lambda c: None)
    def test_all_unknown_raises(self, *_):
        with self.assertRaises(core.UpstreamError):
            core.korea_ticker({"exchange": "bithumb", "coins": ["BTC"]})


if __name__ == "__main__":
    unittest.main()
