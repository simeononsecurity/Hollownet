"""Tests for latency profiles and the extended connectivity checks."""
import random
import unittest

from hollownet import latency
from hollownet.connectivity import check


class LatencyProfiles(unittest.TestCase):
    def test_named_profiles_exist_and_are_ordered(self):
        for name in ("none", "lan", "broadband", "dsl", "mobile", "dialup", "satellite"):
            self.assertIn(name, latency.PROFILES)
        low, high = latency.PROFILES["satellite"]
        self.assertLess(latency.PROFILES["lan"][1], low)
        self.assertLessEqual(low, high)

    def test_base_delay_stable_and_in_band(self):
        a = latency.base_delay_ms("shop.example", 20, 60)
        b = latency.base_delay_ms("shop.example", 20, 60)
        self.assertEqual(a, b)
        self.assertGreaterEqual(a, 20)
        self.assertLessEqual(a, 60)

    def test_zero_max_means_no_delay(self):
        self.assertEqual(latency.base_delay_ms("x", 0, 0), 0)
        self.assertEqual(latency.delay_ms("x", 0, 0), 0)

    def test_vary_pins_a_profile_per_site_and_spreads(self):
        band = latency.site_band("news.example", 0, 0, vary=True)
        self.assertIn(band, set(latency.PROFILES.values()))
        self.assertEqual(band, latency.site_band("news.example", 0, 0, vary=True))
        bands = {latency.site_band(f"s{i}.example", 0, 0, vary=True) for i in range(60)}
        self.assertGreaterEqual(len(bands), 2)

    def test_jitter_is_bounded_and_never_negative(self):
        rng = random.Random(1)
        for _ in range(200):
            d = latency.delay_ms("a.example", 10, 10, jitter_ms=5, rng=rng)
            self.assertGreaterEqual(d, 0)
            self.assertLessEqual(d, 15)

    def test_no_jitter_equals_base(self):
        self.assertEqual(
            latency.delay_ms("a.example", 30, 90),
            latency.base_delay_ms("a.example", 30, 90),
        )


class ConnectivityExtras(unittest.TestCase):
    def test_apple_alternate_captive_hosts(self):
        for host in ("www.itools.info", "www.ibook.info", "www.airport.us", "www.thinkdifferent.us"):
            status, ctype, body = check(host, "/")
            self.assertEqual(status, 200)
            self.assertIn(b"Success", body)

    def test_more_google_generate_204_hosts(self):
        for host in ("clients1.google.com", "clients4.google.com", "android.clients.google.com"):
            self.assertEqual(check(host, "/generate_204"), (204, "text/plain", b""))

    def test_unknown_host_returns_none(self):
        self.assertIsNone(check("example.com", "/"))

    def test_host_port_is_ignored(self):
        self.assertIsNotNone(check("captive.apple.com:80", "/hotspot-detect.html"))


if __name__ == "__main__":
    unittest.main()
