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
