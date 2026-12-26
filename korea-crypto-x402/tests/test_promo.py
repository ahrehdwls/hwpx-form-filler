"""Promo window tests: free POST while FREE_UNTIL is future, 402 after, probes stay 402."""
import os
import time
import unittest
from dataclasses import replace

# Testnet + public facilitator so the 402 path needs no CDP keys.
os.environ.update({
    "FACILITATOR_PROVIDER": "public",
    "X402_NETWORK": "eip155:84532",
    "ALLOW_MAINNET": "false",
    "X402_PAY_TO": "0x8b1DBde7f7b6f9A11227dc96Ad5d0C30baB59FF9",
    "CDP_API_KEY_ID": "",
    "CDP_API_KEY_SECRET": "",
    "FREE_UNTIL": "2099-01-01T00:00:00Z",
})

from fastapi.testclient import TestClient  # noqa: E402

import app as app_mod  # noqa: E402
import config  # noqa: E402

FAKE = {"ok": True, "coins": [{"coin": "BTC", "premium_pct_upbit": 0.01}]}


class TestParseFreeUntil(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(config.parse_free_until(""), ("", 0.0))

    def test_z_and_naive(self):
        iso, ts = config.parse_free_until("2027-01-05T00:00:00Z")
        self.assertEqual(iso, "2027-01-05T00:00:00Z")
        self.assertGreater(ts, 0)
        iso2, ts2 = config.parse_free_until("2027-01-05")
        self.assertEqual(iso2, "2027-01-05T00:00:00Z")
        self.assertEqual(ts, ts2)

    def test_bad_raises(self):
        with self.assertRaises(config.ConfigError):
            config.parse_free_until("next tuesday")


class TestPromoWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app_mod.app)
        cls._orig = app_mod.TOOLS.get("kimchi-premium")
        app_mod.TOOLS["kimchi-premium"] = lambda data: dict(FAKE)

    @classmethod
    def tearDownClass(cls):
        if cls._orig is not None:
            app_mod.TOOLS["kimchi-premium"] = cls._orig

    def setUp(self):
        self._cfg = app_mod.cfg

    def tearDown(self):
        app_mod.cfg = self._cfg

    def test_promo_state_open(self):
        st = app_mod._promo_state()
        self.assertTrue(st["active"])
        self.assertEqual(st["free_until"], "2099-01-01T00:00:00Z")
        self.assertGreater(st["remaining_seconds"], 0)

    def test_free_post_during_promo(self):
        r = self.client.post("/v1/kimchi-premium", json={"coins": ["BTC"]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["version"], app_mod.API_VERSION)
        self.assertTrue(r.json()["promo"]["free"])
        self.assertEqual(r.headers["x-promo-active"], "true")
        self.assertEqual(r.headers["x-promo-free-until"], "2099-01-01T00:00:00Z")

    def test_expired_returns_402(self):
        app_mod.cfg = replace(self._cfg, free_until_ts=time.time() - 10)
        r = self.client.post("/v1/kimchi-premium", json={"coins": ["BTC"]})
        self.assertEqual(r.status_code, 402)
        self.assertFalse(app_mod._promo_state()["active"])

    def test_402_quote_names_post_and_free_date(self):
        # v1.0.18: a GET-only reader of the 402 sees that POST is free, until when
        r = self.client.get("/v1/kimchi-premium")
        self.assertEqual(r.status_code, 402)
        desc = r.json()["resource"]["description"]
        self.assertIn("POST calls are free without payment until 2099-01-01T00:00:00Z", desc)
        self.assertNotIn("GET /v1/promo (POST calls free while open)", desc)

    def test_probe_still_402_during_promo(self):
        r = self.client.get("/v1/kimchi-premium")
        self.assertEqual(r.status_code, 402)

    def test_promo_and_health_endpoints(self):
        r = self.client.get("/v1/promo")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["promo"]["active"])
        self.assertEqual(len(r.json()["endpoints"]), 3)
        h = self.client.get("/health").json()
        self.assertTrue(h["promo"]["active"])
        self.assertTrue(self.client.get("/v1/pricing").json()["promo"]["active"])


if __name__ == "__main__":
    unittest.main()


class TestBadBodyLogging(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app_mod.app)

    def test_400_usage_log_includes_detail(self):
        import contextlib
        import io
        import json
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            r = self.client.post("/v1/korea-ticker", content="not json",
                                 headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 400)
        usage = [json.loads(l) for l in buf.getvalue().splitlines() if l.startswith("{")]
        self.assertTrue(usage, "no usage line logged")
        self.assertEqual(usage[-1].get("status"), 400)
        self.assertIn("JSON body required", usage[-1].get("detail") or "")
