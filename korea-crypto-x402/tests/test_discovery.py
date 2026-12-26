"""Discovery endpoints: /openapi.json (x402scan format) and /.well-known/x402."""
import os
import unittest

os.environ.update({
    "FACILITATOR_PROVIDER": "public",
    "X402_NETWORK": "eip155:84532",
    "ALLOW_MAINNET": "false",
    "X402_PAY_TO": "0x8b1DBde7f7b6f9A11227dc96Ad5d0C30baB59FF9",
    "CDP_API_KEY_ID": "",
    "CDP_API_KEY_SECRET": "",
    "FREE_UNTIL": "2099-01-01T00:00:00Z",
    "PUBLIC_BASE_URL": "https://korea-crypto-x402.onrender.com",
})

from fastapi.testclient import TestClient  # noqa: E402

import app as app_mod  # noqa: E402
from catalog import ROUTES  # noqa: E402


class TestDiscovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app_mod.app)

    def test_openapi_paid_operations(self):
        r = self.client.get("/openapi.json")
        self.assertEqual(r.status_code, 200)
        doc = r.json()
        self.assertEqual(doc["info"]["contact"]["email"], "ahrehdwls1@nate.com")
        for route in ROUTES:
            op = doc["paths"][route.path]["post"]
            info = op["x-payment-info"]
            self.assertEqual(info["price"]["mode"], "fixed")
            self.assertEqual(info["price"]["currency"], "USD")
            self.assertEqual(info["price"]["amount"], app_mod.cfg.prices[route.key])
            self.assertEqual(info["protocols"], [{"x402": {}}])
            self.assertIn("402", op["responses"])
            self.assertIn("requestBody", op)

    def test_openapi_ownership_and_promo(self):
        doc = self.client.get("/openapi.json").json()
        self.assertEqual(doc["x-discovery"]["ownershipProofs"], [app_mod.cfg.pay_to])
        self.assertIn("Launch promo", doc["paths"]["/v1/kimchi-premium"]["post"]["description"])
        self.assertIn("/v1/sample", doc["paths"])
        self.assertTrue(doc["info"]["x-guidance"].startswith("Korean crypto market data over x402"))

    def test_openapi_free_ops_marked_no_security(self):
        doc = self.client.get("/openapi.json").json()
        for path in ("/health", "/v1/promo", "/v1/pricing", "/v1/sample", "/llms.txt"):
            self.assertEqual(doc["paths"][path]["get"].get("security"), [])
            self.assertNotIn("x-payment-info", doc["paths"][path]["get"])

    def test_health_reports_version(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["version"], app_mod.API_VERSION)

    def test_true402_service_manifest_and_favicon(self):
        r = self.client.get("/.well-known/x402-service.json")
        self.assertEqual(r.status_code, 200)
        m = r.json()
        self.assertEqual(m["x402"], "1.0")
        self.assertEqual(m["pricing"]["currency"], "USDC")
        self.assertEqual(m["pricing"]["base"], app_mod.cfg.prices["kimchi-premium"])
        self.assertEqual(m["payment"]["address"], app_mod.cfg.pay_to)
        self.assertEqual(m["endpoint"], "https://korea-crypto-x402.onrender.com/v1/kimchi-premium")
        self.assertLessEqual(len(m["description"]), 256)
        f = self.client.get("/favicon.ico")
        self.assertEqual(f.status_code, 200)
        self.assertEqual(f.headers["content-type"], "image/x-icon")

    def test_well_known_x402(self):
        r = self.client.get("/.well-known/x402")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["version"], 1)
        self.assertEqual(len(body["resources"]), len(ROUTES))
        self.assertTrue(all(u.startswith("https://korea-crypto-x402.onrender.com/v1/")
                            for u in body["resources"]))
        self.assertEqual(body["ownershipProofs"], [app_mod.cfg.pay_to])

    def test_well_known_x402_json(self):
        r = self.client.get("/.well-known/x402.json")
        self.assertEqual(r.status_code, 200)
        m = r.json()
        self.assertEqual(m["protocols"], ["x402"])
        self.assertEqual(m["payment"]["address"], app_mod.cfg.pay_to)
        self.assertEqual(m["payment"]["network"], app_mod.cfg.network)
        self.assertEqual(m["primaryResource"], "/v1/kimchi-premium")
        by_path = {x["path"]: x for x in m["resources"]}
        for route in ROUTES:
            item = by_path[route.path]
            self.assertEqual(item["method"], "POST")
            self.assertEqual(item["price"], "$" + app_mod.cfg.prices[route.key])
            self.assertTrue(item["description"])
        self.assertEqual(by_path["/v1/sample"]["price"], "$0.00")
        self.assertIn("disclosure", m)
        self.assertIn("promo", m)

    def test_skill_md_and_changelog(self):
        r = self.client.get("/skill.md")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["content-type"].startswith("text/markdown"))
        body = r.text
        self.assertIn("KoreaCryptoX402", body)
        self.assertIn(app_mod.API_VERSION, body)
        for route in ROUTES:
            self.assertIn("POST https://korea-crypto-x402.onrender.com" + route.path, body)
            self.assertIn("$" + app_mod.cfg.prices[route.key], body)
        self.assertIn("Launch promo is ACTIVE", body)
        c = self.client.get("/changelog")
        self.assertEqual(c.status_code, 200)
        self.assertTrue(c.headers["content-type"].startswith("text/markdown"))
        self.assertIn("v" + app_mod.API_VERSION, c.text)
        self.assertIn("/skill.md", self.client.get("/robots.txt").text)
        doc = self.client.get("/openapi.json").json()
        for path in ("/skill.md", "/changelog"):
            self.assertEqual(doc["paths"][path]["get"].get("security"), [])

    def test_trust_pages_and_security_txt(self):
        for path in ("/about", "/contact", "/privacy", "/terms"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertTrue(r.headers["content-type"].startswith("text/html"), path)
            self.assertIn("KoreaCryptoX402", r.text)
            self.assertIn("ahrehdwls1@nate.com", self.client.get("/contact").text)
        sec = self.client.get("/.well-known/security.txt")
        self.assertEqual(sec.status_code, 200)
        self.assertIn("Contact: mailto:ahrehdwls1@nate.com", sec.text)
        self.assertIn("Expires: 2027-12-31T00:00:00Z", sec.text)
        self.assertIn("Canonical: https://korea-crypto-x402.onrender.com/.well-known/security.txt", sec.text)
        self.assertIn("/about", self.client.get("/robots.txt").text)
        self.assertIn("/about", self.client.get("/skill.md").text)
        doc = self.client.get("/openapi.json").json()
        for path in ("/about", "/contact", "/privacy", "/terms"):
            self.assertEqual(doc["paths"][path]["get"].get("security"), [])
        # 1.0.14: A2A agent-card files are intentionally absent
        self.assertEqual(self.client.get("/.well-known/agent-card.json").status_code, 404)

    def test_about_json_pins_scope_to_release(self):
        r = self.client.get("/about.json")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["version"], app_mod.API_VERSION)
        sc = d["attestation_scope"]
        self.assertEqual(sc["pinned_to_release"], app_mod.API_VERSION)
        for k in ("signer", "artifact", "proves", "does_not_prove", "superseded_by", "schema_note"):
            self.assertTrue(sc.get(k), k)
        doc = self.client.get("/openapi.json").json()
        self.assertEqual(doc["paths"]["/about.json"]["get"].get("security"), [])
        self.assertIn("/about.json", self.client.get("/llms.txt").text)

    def test_head_on_get_routes(self):
        # v1.0.16: HEAD answers like GET without a body (was 405 on every page)
        for path in ("/about", "/about.json", "/changelog", "/skill.md", "/terms",
                     "/v1/pricing", "/v1/sample", "/v1/promo", "/llms.txt",
                     "/robots.txt", "/sitemap.xml", "/health"):
            h = self.client.head(path)
            self.assertEqual(h.status_code, 200, path)
            self.assertEqual(h.content, b"", path)
            g = self.client.get(path)
            self.assertEqual(h.headers.get("content-type"), g.headers.get("content-type"), path)
            # Static pages must match byte for byte; /v1/sample and /health are live reads
            # whose price digits can change between the HEAD and the GET.
            if path not in ("/health", "/v1/sample"):
                self.assertEqual(int(h.headers["content-length"]), len(g.content), path)
            else:
                self.assertGreater(int(h.headers["content-length"]), 0, path)
        self.assertEqual(self.client.head("/no-such-page").status_code, 404)

    def test_sitemap_xml(self):
        r = self.client.get("/sitemap.xml")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["content-type"].startswith("application/xml"))
        self.assertIn("<loc>https://korea-crypto-x402.onrender.com/about</loc>", r.text)
        self.assertIn("Sitemap: https://korea-crypto-x402.onrender.com/sitemap.xml",
                      self.client.get("/robots.txt").text)
        doc = self.client.get("/openapi.json").json()
        self.assertEqual(doc["paths"]["/sitemap.xml"]["get"].get("security"), [])

    def test_paid_probe_still_402(self):
        self.assertEqual(self.client.get("/v1/usdkrw").status_code, 402)
        self.assertEqual(self.client.post("/v1/usdkrw", json={}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
