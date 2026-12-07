"""The in-environment control panel: certificates, DNS records, and payloads."""
import http.client
import ipaddress
import json
import random
import tempfile
import unittest
from pathlib import Path

from hollownet import __main__ as cli
from hollownet import pki
from hollownet.control import ControlRouter, ControlStore, parse_multipart, parse_urlencoded
from hollownet.dns import Resolver
from hollownet.pki import Issuer
from hollownet.server import App


def _multipart(fields, files, boundary="X"):
    out = b""
    for name, value in fields.items():
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                f"{value}\r\n").encode()
    for name, (filename, data) in files.items():
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; "
                f"filename=\"{filename}\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode()
        out += data + b"\r\n"
    return out + f"--{boundary}--\r\n".encode()


class ControlStoreUnit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        pki.init(root / "pki")
        self.store = ControlStore(root / "control", Issuer(root / "pki"))

    def test_dns_record_add_and_remove(self):
        self.assertIsNone(self.store.add_dns("intranet.example", "10.9.1.50"))
        self.assertEqual(self.store.dns_records()["intranet.example"], "10.9.1.50")
        self.store.remove_dns("intranet.example")
        self.assertNotIn("intranet.example", self.store.dns_records())

    def test_dns_record_rejects_bad_input(self):
        self.assertIsNotNone(self.store.add_dns("not a host", "10.0.0.1"))
        self.assertIsNotNone(self.store.add_dns("ok.example", "not-an-ip"))
        self.assertEqual(self.store.dns_records(), {})

    def test_payload_round_trip_and_weight_clamped(self):
        self.assertIsNone(self.store.add_payload("update.bin", b"MZ\x90payload", 150, "application/octet-stream"))
        meta = self.store.payloads()["update.bin"]
        self.assertEqual(meta["weight"], 100)  # clamped from 150
        self.assertEqual(self.store.payload_bytes("update.bin")[0], b"MZ\x90payload")

    def test_payload_name_is_path_safe(self):
        self.assertIsNotNone(self.store.add_payload("../escape", b"x", 10, "application/octet-stream"))
        self.assertIsNotNone(self.store.add_payload("a/b", b"x", 10, "application/octet-stream"))
        self.assertIsNone(self.store.payload_bytes("../../etc/passwd"))

    def test_page_links_follow_weight(self):
        self.store.add_payload("always.bin", b"x", 100, "application/octet-stream")
        self.store.add_payload("never.bin", b"x", 0, "application/octet-stream")
        links = self.store.page_links(random.Random(1))
        hrefs = [h for h, _ in links]
        self.assertIn("/_hn/dl/always.bin", hrefs)
        self.assertNotIn("/_hn/dl/never.bin", hrefs)

    def test_cert_issue_and_read(self):
        self.assertTrue(self.store.issue("shop.internal.example"))
        cert = self.store.cert_text("shop.internal.example", "cert")
        key = self.store.cert_text("shop.internal.example", "key")
        self.assertIn("BEGIN CERTIFICATE", cert)
        self.assertIn("PRIVATE KEY", key)

    def test_multipart_parser(self):
        body = _multipart({"name": "p.bin", "weight": "40"}, {"file": ("p.bin", b"\x00\x01\x02")})
        fields, files = parse_multipart(body, "X")
        self.assertEqual(fields["weight"], "40")
        self.assertEqual(files["file"], ("p.bin", b"\x00\x01\x02"))

    def test_urlencoded_parser(self):
        self.assertEqual(parse_urlencoded(b"name=a.example&address=10.0.0.1"),
                         {"name": "a.example", "address": "10.0.0.1"})

    def test_router_post_dispatch(self):
        router = ControlRouter(self.store, "hollownet.net", "")
        router.handle_post("/dns", "application/x-www-form-urlencoded", b"name=x.example&address=10.9.1.7")
        self.assertEqual(self.store.dns_records()["x.example"], "10.9.1.7")
        body = _multipart({"name": "d.bin", "weight": "25"}, {"file": ("d.bin", b"data")})
        router.handle_post("/payload", "multipart/form-data; boundary=X", body)
        self.assertEqual(self.store.payload_bytes("d.bin")[0], b"data")

    def test_resolver_honors_control_pins_live(self):
        resolver = Resolver("10.9.1.2", control_dns=self.store.dns_path)
        self.assertEqual(resolver.address("anything.example"), ipaddress.ip_address("10.9.1.2"))
        self.store.add_dns("pinned.example", "10.9.1.99")
        resolver._control_checked = 0.0  # skip the 3s reread window for the test
        self.assertEqual(resolver.address("pinned.example"), ipaddress.ip_address("10.9.1.99"))


class ControlService(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        pki.init(root / "pki")
        cls.app = App(root / "pki", bind="127.0.0.1", http_port=0, https_port=0, access_log=None,
                      redirect_http=False, control_host="hollownet.net", control_dir=root / "control")
        cls.app.start()

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls.tmp.cleanup()

    def http(self, host, target, method="GET", body=None, ctype=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.app.http_port, timeout=5)
        headers = {"Host": host}
        if ctype:
            headers["Content-Type"] = ctype
        conn.request(method, target, body=body, headers=headers)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response, data

    def test_panel_served_on_control_host_only(self):
        response, body = self.http("hollownet.net", "/")
        self.assertEqual(response.status, 200)
        self.assertIn(b"Hollownet Control", body)
        # Another host gets a generated page, not the panel.
        response, body = self.http("cnn.com", "/")
        self.assertNotIn(b"Hollownet Control", body)

    def test_cert_request_then_download(self):
        self.http("hollownet.net", "/cert", "POST", "host=api.internal.example",
                  "application/x-www-form-urlencoded")
        response, body = self.http("hollownet.net", "/cert/download?host=api.internal.example&which=cert")
        self.assertEqual(response.status, 200)
        self.assertIn(b"BEGIN CERTIFICATE", body)
        self.assertIn("attachment", response.getheader("Content-Disposition"))

    def test_payload_upload_download_and_injection(self):
        body = _multipart({"name": "beacon.bin", "weight": "100"}, {"file": ("beacon.bin", b"PAYLOAD-BYTES")})
        self.http("hollownet.net", "/payload", "POST", body, "multipart/form-data; boundary=X")
        # Reachable on any host for a crawling bot.
        response, data = self.http("cnn.com", "/_hn/dl/beacon.bin")
        self.assertEqual((response.status, data), (200, b"PAYLOAD-BYTES"))
        # A weight of 100 means every generated page carries the link.
        _, page = self.http("cnn.com", "/")
        self.assertIn(b"/_hn/dl/beacon.bin", page)


class ControlToken(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        pki.init(root / "pki")
        self.store = ControlStore(root / "control", Issuer(root / "pki"))
        self.router = ControlRouter(self.store, "hollownet.net", "", token="s3cret")

    def test_panel_shows_prompt_without_token(self):
        # The prompt is a single password form; the real panel carries the action forms.
        status, body, _ctype, _extra = self.router.handle_get("/", {})
        self.assertEqual(status, 200)
        self.assertIn(b'type="password"', body)
        self.assertNotIn(b'action="/payload"', body)

    def test_panel_opens_and_sets_cookie_with_token(self):
        status, body, _ctype, extra = self.router.handle_get("/", {"token": "s3cret"})
        self.assertEqual(status, 200)
        self.assertIn(b'action="/payload"', body)
        self.assertIn("hn_control=s3cret", extra.get("Set-Cookie", ""))

    def test_cookie_authenticates_later_requests(self):
        status, body, _ctype, _extra = self.router.handle_get("/", {}, cookie="hn_control=s3cret")
        self.assertEqual(status, 200)
        self.assertIn(b'action="/payload"', body)

    def test_wrong_token_is_rejected(self):
        status, body, _ctype, _extra = self.router.handle_get("/", {"token": "nope"})
        self.assertEqual(status, 200)
        self.assertNotIn(b'action="/payload"', body)

    def test_cert_download_gated_by_token(self):
        self.store.issue("api.internal.example")
        denied = self.router.handle_get("/cert/download", {"host": "api.internal.example", "which": "cert"})
        self.assertEqual(denied[0], 403)
        allowed = self.router.handle_get("/cert/download",
                                         {"host": "api.internal.example", "which": "cert", "token": "s3cret"})
        self.assertEqual(allowed[0], 200)
        self.assertIn(b"BEGIN CERTIFICATE", allowed[1])

    def test_post_without_token_changes_nothing_and_is_logged(self):
        self.router.handle_post("/dns", "application/x-www-form-urlencoded", b"name=x.example&address=10.9.1.7")
        self.assertEqual(self.store.dns_records(), {})
        actions = [e["action"] for e in self.store.recent_audit()]
        self.assertIn("denied", actions)

    def test_post_with_token_field_applies_and_is_logged(self):
        self.router.handle_post("/dns", "application/x-www-form-urlencoded",
                                b"name=x.example&address=10.9.1.7&token=s3cret")
        self.assertEqual(self.store.dns_records()["x.example"], "10.9.1.7")
        last = self.store.recent_audit(1)[0]
        self.assertEqual(last["action"], "dns_add")
        self.assertTrue(last["ok"])

    def test_reading_a_payload_is_never_gated(self):
        # A token guards the panel and changes, not payload pickup, so bots still crawl.
        self.store.add_payload("beacon.bin", b"X", 100, "application/octet-stream")
        self.assertEqual(self.store.payload_bytes("beacon.bin")[0], b"X")

    def test_audit_records_client_and_is_newest_first(self):
        self.router.handle_post("/dns", "application/x-www-form-urlencoded",
                                b"name=a.example&address=10.0.0.1&token=s3cret", client="10.9.1.5")
        self.router.handle_post("/dns", "application/x-www-form-urlencoded",
                                b"name=b.example&address=10.0.0.2&token=s3cret", client="10.9.1.6")
        recent = self.store.recent_audit()
        self.assertEqual(recent[0]["target"], "b.example -> 10.0.0.2")
        self.assertEqual(recent[0]["client"], "10.9.1.6")


class MetricsEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        pki.init(root / "pki")
        cls.app = App(root / "pki", bind="127.0.0.1", http_port=0, https_port=0, access_log=None,
                      redirect_http=False, control_host="hollownet.net", control_dir=root / "control")
        cls.app.start()

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls.tmp.cleanup()

    def http(self, host, target):
        conn = http.client.HTTPConnection("127.0.0.1", self.app.http_port, timeout=5)
        conn.request("GET", target, headers={"Host": host})
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response, data

    def metrics(self):
        import json as _json
        response, data = self.http("hollownet.net", "/_hn/metrics")
        self.assertEqual(response.status, 200)
        return _json.loads(data)

    def test_requests_and_site_hits_counted(self):
        before = self.metrics()
        self.http("cnn.com", "/")
        self.http("cnn.com", "/")
        self.http("bbc.co.uk", "/")
        after = self.metrics()
        self.assertGreaterEqual(after["requests"], before["requests"] + 3)
        self.assertGreaterEqual(after["sites"].get("cnn.com", 0), 2)
        self.assertGreaterEqual(after["sites"].get("bbc.co.uk", 0), 1)

    def test_utility_paths_do_not_count_as_site_hits(self):
        self.http("hollownet.net", "/_hn/metrics")
        snap = self.metrics()
        self.assertNotIn("hollownet.net", snap["sites"])

    def test_payload_pickups_counted(self):
        body = _multipart({"name": "grab.bin", "weight": "0"}, {"file": ("grab.bin", b"DATA")})
        conn = http.client.HTTPConnection("127.0.0.1", self.app.http_port, timeout=5)
        conn.request("POST", "/payload", body=body,
                     headers={"Host": "hollownet.net", "Content-Type": "multipart/form-data; boundary=X"})
        conn.getresponse().read()
        conn.close()
        self.http("cnn.com", "/_hn/dl/grab.bin")
        self.http("cnn.com", "/_hn/dl/grab.bin")
        snap = self.metrics()
        self.assertGreaterEqual(snap["payloads"].get("grab.bin", 0), 2)


class ConfigFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.captured = {}

        def fake_serve(args):
            self.captured["args"] = args
            return 0

        self._orig = cli._serve
        cli._serve = fake_serve
        self.addCleanup(lambda: setattr(cli, "_serve", self._orig))

    def _write(self, data):
        path = self.dir / "config.json"
        path.write_text(json.dumps(data))
        return str(path)

    def test_config_values_become_defaults(self):
        path = self._write({"control_host": "panel.lab", "dns_port": 5353, "control_token": "abc"})
        self.assertEqual(cli.main(["serve", "--config", path]), 0)
        args = self.captured["args"]
        self.assertEqual(args.control_host, "panel.lab")
        self.assertEqual(args.dns_port, 5353)
        self.assertEqual(args.control_token, "abc")

    def test_command_line_overrides_config(self):
        path = self._write({"control_host": "panel.lab", "dns_port": 5353})
        cli.main(["serve", "--config", path, "--control-host", "cli.lab"])
        args = self.captured["args"]
        self.assertEqual(args.control_host, "cli.lab")  # flag wins
        self.assertEqual(args.dns_port, 5353)           # config still applies

    def test_unknown_key_is_rejected(self):
        path = self._write({"not_a_real_option": 1})
        with self.assertRaises(SystemExit):
            cli.main(["serve", "--config", path])

    def test_missing_file_is_rejected(self):
        with self.assertRaises(SystemExit):
            cli.main(["serve", "--config", str(self.dir / "nope.json")])

    def test_bad_json_is_rejected(self):
        path = self.dir / "bad.json"
        path.write_text("{ not json")
        with self.assertRaises(SystemExit):
            cli.main(["serve", "--config", str(path)])
