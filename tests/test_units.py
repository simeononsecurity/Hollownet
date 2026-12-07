"""Unit tests for each module's edges. No network beyond loopback, no browser."""
import datetime as dt
import io
import json
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID

from hollownet import __main__ as cli
from hollownet import lists, pki
from hollownet.catalog import CATEGORIES, Catalog
from hollownet.dns import DnsServer, Resolver, answer
from hollownet.packs import PackStore, key_of, stub_for
from hollownet.render import PHRASES, SECTIONS, TOPICS, Renderer, css, svg

ROOT = Path(__file__).resolve().parent.parent


class PkiDetails(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name) / "pki"
        cls.info = pki.init(cls.dir, org="Unit Lab")
        cls.issuer = pki.Issuer(cls.dir)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def load(self, path):
        return x509.load_pem_x509_certificates(Path(path).read_bytes())

    def test_init_refuses_to_overwrite(self):
        with self.assertRaises(FileExistsError):
            pki.init(self.dir)

    def test_force_makes_a_different_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = pki.init(Path(tmp))["root_cn"]
            before = (Path(tmp) / "root" / "root.crt").read_bytes()
            pki.init(Path(tmp), force=True)
            self.assertNotEqual(before, (Path(tmp) / "root" / "root.crt").read_bytes())
            self.assertTrue(first.startswith("Hollownet Lab Root CA"))

    def test_ca_constraints(self):
        root = self.load(self.dir / "root" / "root.crt")[0]
        issuing = self.load(self.dir / "issuing" / "issuing.crt")[0]
        self.assertEqual(root.subject, root.issuer)
        self.assertEqual(issuing.issuer, root.subject)
        self.assertEqual(root.extensions.get_extension_for_class(x509.BasicConstraints).value.path_length, 1)
        constraints = issuing.extensions.get_extension_for_class(x509.BasicConstraints).value
        self.assertTrue(constraints.ca)
        self.assertEqual(constraints.path_length, 0)
        self.assertIn("Unit Lab", root.subject.rfc4514_string())

    def test_leaf_profile(self):
        chain, key = self.issuer.ensure("shop.example.com")
        leaf, issuing = self.load(chain)
        names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
        self.assertEqual(sorted(names), ["example.com", "shop.example.com", "www.example.com"])
        self.assertFalse(leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
        usage = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        self.assertEqual(list(usage), [ExtendedKeyUsageOID.SERVER_AUTH])
        lifetime = leaf.not_valid_after_utc - leaf.not_valid_before_utc
        self.assertLessEqual(lifetime, dt.timedelta(days=pki.LEAF_DAYS + pki.BACKDATE_DAYS))
        self.assertLess(leaf.not_valid_before_utc, dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1))
        self.assertEqual(leaf.issuer, issuing.subject)
        self.assertEqual(key.stat().st_mode & 0o077, 0)

    def test_known_name_does_not_reissue(self):
        chain, _ = self.issuer.ensure("stable.example.net")
        serial = self.load(chain)[0].serial_number
        for covered in ("www.example.net", "example.net", "STABLE.example.net."):
            self.issuer.ensure(covered)
        self.assertEqual(self.load(chain)[0].serial_number, serial)
        self.issuer.ensure("new.example.net")  # an uncovered name reissues the site certificate
        self.assertNotEqual(self.load(chain)[0].serial_number, serial)

    def test_two_sites_two_keys(self):
        _, key_a = self.issuer.ensure("alpha.test")
        _, key_b = self.issuer.ensure("beta.test")
        self.assertNotEqual(key_a.read_bytes(), key_b.read_bytes())

    def test_ip_address_certificate(self):
        chain, _ = self.issuer.ensure("127.0.0.1")
        san = self.load(chain)[0].extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertEqual([str(a) for a in san.get_values_for_type(x509.IPAddress)], ["127.0.0.1"])

    def test_chain_verifies_only_under_the_root(self):
        chain, key = self.issuer.ensure("verify.test")
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(chain, key)
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]

        def handshake(client_context, name):
            import threading

            def serve():
                conn, _ = listener.accept()
                try:
                    server.wrap_socket(conn, server_side=True).close()
                except (ssl.SSLError, OSError):
                    conn.close()

            thread = threading.Thread(target=serve)
            thread.start()
            try:
                with client_context.wrap_socket(socket.create_connection(("127.0.0.1", port)), server_hostname=name):
                    return True
            finally:
                thread.join()

        trusted = ssl.create_default_context(cafile=str(self.dir / "root" / "root.crt"))
        trusted.minimum_version = ssl.TLSVersion.TLSv1_2
        self.assertTrue(handshake(trusted, "verify.test"))
        with self.assertRaises(ssl.SSLCertVerificationError):
            handshake(trusted, "other-name.test")
        listener.close()

    def test_site_grouping_table(self):
        cases = {"example.com": "example.com", "a.b.c.example.com": "example.com", "EXAMPLE.com.": "example.com",
                 "www.bbc.co.uk": "bbc.co.uk", "x.y.com.au": "y.com.au", "single": "single", "192.168.1.9": "192.168.1.9"}
        for host, site in cases.items():
            self.assertEqual(pki.site_of(host), site, host)


class DnsPackets(unittest.TestCase):
    def setUp(self):
        self.resolver = Resolver("10.9.0.2")

    def packet(self, name, qtype=1, qclass=1, flags=0x0100, ident=0x1234):
        body = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
        return struct.pack("!HHHHHH", ident, flags, 1, 0, 0, 0) + body + struct.pack("!HH", qtype, qclass)

    def test_a_answer_fields(self):
        reply = answer(self.resolver, self.packet("Example.COM"))
        ident, flags, questions, answers = struct.unpack("!HHHH", reply[:8])
        self.assertEqual((ident, questions, answers), (0x1234, 1, 1))
        self.assertTrue(flags & 0x8000 and flags & 0x0400 and flags & 0x0100)
        self.assertEqual(flags & 0x000F, 0)
        self.assertEqual(reply[-4:], socket.inet_aton("10.9.0.2"))
        self.assertEqual(struct.unpack("!I", reply[-10:-6])[0], 300)

    def test_other_types_are_empty_noerror(self):
        for qtype in (28, 15, 16, 2, 6, 12, 255):
            reply = answer(self.resolver, self.packet("example.com", qtype))
            self.assertEqual(struct.unpack("!HHHH", reply[:8])[3], 0, qtype)
            self.assertEqual(struct.unpack("!H", reply[2:4])[0] & 0x000F, 0)

    def test_non_internet_class_gets_no_address(self):
        self.assertEqual(struct.unpack("!HHHH", answer(self.resolver, self.packet("example.com", qclass=3))[:8])[3], 0)

    def test_junk_is_dropped_or_formerr(self):
        self.assertIsNone(answer(self.resolver, b""))
        self.assertIsNone(answer(self.resolver, b"\x00" * 11))
        self.assertIsNone(answer(self.resolver, self.packet("x.test", flags=0x8000)))  # a response, not a query
        two_questions = bytearray(self.packet("x.test"))
        two_questions[4:6] = b"\x00\x02"
        self.assertIsNone(answer(self.resolver, bytes(two_questions)))
        truncated = self.packet("example.com")[:-6]
        self.assertEqual(struct.unpack("!H", answer(self.resolver, truncated)[2:4])[0] & 0x000F, 1)
        compressed = struct.pack("!HHHHHH", 1, 0x0100, 1, 0, 0, 0) + b"\xc0\x0c" + struct.pack("!HH", 1, 1)
        self.assertEqual(struct.unpack("!H", answer(self.resolver, compressed)[2:4])[0] & 0x000F, 1)

    def test_recursion_flag_is_echoed_not_invented(self):
        reply = answer(self.resolver, self.packet("example.com", flags=0))
        self.assertFalse(struct.unpack("!H", reply[2:4])[0] & 0x0100)

    def test_tcp_transport(self):
        server = DnsServer(self.resolver, "127.0.0.1", 0)
        server.start()
        try:
            query = self.packet("tcp.example.com")
            with socket.create_connection(("127.0.0.1", server.port), 3) as sock:
                sock.sendall(struct.pack("!H", len(query)) + query)
                size = struct.unpack("!H", sock.recv(2))[0]
                reply = sock.recv(size)
            self.assertEqual(reply[-4:], socket.inet_aton("10.9.0.2"))
        finally:
            server.stop()

    def test_plan_addresses_stay_inside_pools(self):
        import ipaddress
        with tempfile.TemporaryDirectory() as tmp:
            plan = Path(tmp) / "plan.json"
            plan.write_text(json.dumps({"pools": ["198.18.0.0/24", "203.0.113.0/28"]}))
            resolver = Resolver("10.9.0.2", plan)
            pools = [ipaddress.ip_network("198.18.0.0/24"), ipaddress.ip_network("203.0.113.0/28")]
            for index in range(300):
                address = resolver.address(f"site{index}.example")
                pool = next(p for p in pools if address in p)
                self.assertNotIn(address, (pool.network_address, pool.broadcast_address))


class Rendering(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog()
        self.renderer = Renderer(self.catalog)

    def test_every_category_has_text_and_sections(self):
        self.assertEqual(set(CATEGORIES), set(TOPICS))
        self.assertEqual(set(CATEGORIES), set(SECTIONS))
        self.assertEqual(set(CATEGORIES), set(PHRASES))

    def test_phrase_banks_are_complete_and_templates_resolve(self):
        import random
        for category, bank in PHRASES.items():
            for key in ("who", "did", "what", "tail", "more", "heads"):
                self.assertGreaterEqual(len(bank[key]), 5, (category, key))
            for template in bank["heads"]:
                template.format(who="a", did="b", what="c", Who="A", What="C")
            rng = random.Random(category)
            seen = {self.renderer._sentence(rng, category) for _ in range(200)}
            self.assertGreater(len(seen), 120, category)  # text must not repeat itself much
            for text in list(seen)[:40]:
                self.assertTrue(text[0].isupper() and text.endswith("."), text)
                self.assertNotIn("{", text)

    def test_every_catalog_site_renders_every_page_kind(self):
        for host in self.catalog.hosts:
            for path, kind in (("/", None), ("/s/anything", "section"), ("/a/some-item-123456", "item"), ("/search?q=x", "search")):
                page, got = self.renderer.page(host, path)
                if kind:
                    self.assertEqual(got, kind, (host, path))
                self.assertTrue(page.startswith("<!doctype html>"))
                self.assertIn("</html>", page)
                self.assertGreaterEqual(page.count("<a "), 10, (host, path))

    def test_cross_links_never_point_at_the_same_site(self):
        for host in ("cnn.com", "google.com", "calder-bank.com"):
            page, _ = self.renderer.page(host, "/")
            aside = page[page.index("<aside>"):page.index("</aside>")]
            self.assertNotIn(f"https://{host}/", aside)

    def test_catalog_file_is_well_formed(self):
        rows = json.loads((ROOT / "hollownet" / "data" / "sites.json").read_text())["sites"]
        self.assertEqual(len({r["host"] for r in rows}), len(rows))
        for row in rows:
            self.assertIn(row["category"], CATEGORIES)
            self.assertEqual(row["host"], row["host"].lower())
            self.assertTrue(row["title"])
        self.assertGreaterEqual(sum(1 for r in rows if not r["real"]), 30)

    def test_export_has_every_site(self):
        exported = self.catalog.export(":8443")
        self.assertEqual(len(exported), len(self.catalog.hosts))
        self.assertTrue(all(row["url"].endswith(":8443/") for row in exported))

    def test_svg_is_bounded_and_stable(self):
        huge = svg("seed", "name", 10**6, 10**6)
        self.assertIn('width="1920" height="1080"', huge)
        self.assertIn('width="16" height="16"', svg("seed", "name", 0, 0))
        self.assertEqual(svg("seed", "a", 64, 64), svg("seed", "a", 64, 64))
        self.assertNotEqual(svg("seed", "a", 64, 64), svg("seed", "b", 64, 64))

    def test_css_varies_by_category(self):
        self.assertIn("Georgia", css(10, "news"))
        self.assertNotIn("Georgia", css(10, "shop"))
        self.assertIn("#101114", css(10, "video"))

    def test_home_title_is_not_doubled(self):
        page, _ = self.renderer.page("cnn.com", "/")
        self.assertIn("<title>CNN</title>", page)
        self.assertIn(" | CNN</title>", self.renderer.page("cnn.com", "/s/world")[0])

    def test_titles_are_escaped(self):
        page, _ = self.renderer.page("x.test", "/a/%3Cb%3Ebold")
        self.assertNotIn("<b>bold", page)


class PackHelpers(unittest.TestCase):
    def test_key_normalization(self):
        self.assertEqual(key_of("https://WWW.Example.com:8443/a/b?x=1#frag"), "www.example.com/a/b?x=1")
        self.assertEqual(key_of("https://example.com"), "example.com/")
        self.assertEqual(key_of("//example.com/p"), "example.com/p")

    def test_stub_table(self):
        self.assertEqual(stub_for("/x", "image")[1], "image/gif")
        self.assertEqual(stub_for("/x.PNG", "")[1], "image/gif")
        self.assertEqual(stub_for("/x", "style")[1], "text/css")
        self.assertEqual(stub_for("/x.woff2", "")[1], "font/woff2")
        self.assertEqual(stub_for("/x.json", "")[2], b"{}")
        self.assertEqual(stub_for("/x", "video")[0], 404)
        self.assertEqual(stub_for("/x", "empty")[0], 204)
        self.assertIsNone(stub_for("/page", ""))
        self.assertIsNone(stub_for("/page.js", "document"))

    def test_missing_folder_and_corrupt_manifest(self):
        self.assertEqual(PackStore(None).packs, {})
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(PackStore(Path(tmp) / "absent").packs, {})
            bad = Path(tmp) / "bad.test"
            bad.mkdir()
            (bad / "manifest.json").write_text("{not json")
            empty = Path(tmp) / "empty.test"
            empty.mkdir()
            (empty / "manifest.json").write_text(json.dumps({"site": "empty.test", "start": "https://empty.test/", "entries": {}}))
            store = PackStore(Path(tmp))
            self.assertEqual(store.packs, {})
            self.assertIsNone(store.find("bad.test", "/"))
            self.assertIsNone(store.site_for("empty.test"))


class ListParsing(unittest.TestCase):
    def test_ranking_formats(self):
        self.assertEqual(lists.read_ranking("1,a.com\n2,b.com\n"), [(1, "a.com"), (2, "b.com")])
        self.assertEqual(lists.read_ranking("domain\nA.com\n\nb.com\n"), [(1, "a.com"), (3, "b.com")])
        self.assertEqual(lists.read_ranking("rank,domain\n7,x.org\n"), [(7, "x.org")])
        self.assertEqual(lists.read_ranking(""), [])
        self.assertEqual(len(lists.read_ranking("1,a.com\n2,b.com\n3,c.com\n", limit=2)), 2)

    def test_fetch_unpacks_zip_and_trims(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("top-1m.csv", "".join(f"{i},site{i}.com\n" for i in range(1, 50)))

        class Reply(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with tempfile.TemporaryDirectory() as tmp, mock.patch("urllib.request.urlopen", return_value=Reply(archive.getvalue())):
            path = lists.fetch("tranco", Path(tmp), limit=10)
            self.assertEqual(path.read_text().splitlines()[-1], "10,site10.com")

    def test_sources_are_https(self):
        self.assertTrue(all(url.startswith("https://") for url in lists.SOURCES.values()))


class CommandLine(unittest.TestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_pki_then_issue_then_plan_and_lists(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = str(Path(tmp) / "state")
            code, out, _ = self.run_cli("pki", "init", "--state", state, "--org", "Cli Lab")
            self.assertEqual(code, 0)
            self.assertIn("Cli Lab Root CA", json.loads(out)["root_cn"])
            code, out, _ = self.run_cli("pki", "issue", "one.test", "two.test", "--state", state)
            self.assertEqual((code, len(out.split())), (0, 2))
            code, out, _ = self.run_cli("plan", "--packs", str(Path(tmp) / "none"), "--mode", "reserved",
                                        "--out", str(Path(tmp) / "plan.json"), "--print-routes")
            self.assertEqual(code, 0)
            self.assertIn("ip route replace local 198.18.0.0/15 dev lo", out)
            folder = Path(tmp) / "lists"
            self.assertEqual(self.run_cli("lists", "merge", "--dir", str(folder))[0], 2)
            folder.mkdir()
            (folder / "a.csv").write_text("1,a.com\n2,b.com\n")
            (folder / "b.csv").write_text("1,b.com\n2,c.com\n")
            code, out, _ = self.run_cli("lists", "merge", "--dir", str(folder), "--top", "2")
            self.assertEqual((code, json.loads(out)["in_every_list"]), (0, 1))
            self.assertTrue((folder / "merged.diff.json").exists())

    def test_serve_without_pki_explains(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = self.run_cli("serve", "--state", tmp)
            self.assertEqual(code, 2)
            self.assertIn("pki init", err)

    def test_catalog_and_version(self):
        code, out, _ = self.run_cli("catalog")
        self.assertEqual(len(json.loads(out)), len(Catalog().hosts))
        with self.assertRaises(SystemExit):
            self.run_cli("--version")

    def test_module_entry_point(self):
        done = subprocess.run([sys.executable, "-m", "hollownet", "--version"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0)
        self.assertRegex(done.stdout.strip(), r"^\d+\.\d+\.\d+$")


class CustomOverlay(unittest.TestCase):
    def store(self, tmp):
        from hollownet.custom import CustomStore
        return CustomStore(Path(tmp))

    def test_file_by_path_and_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "files.example.com").mkdir(parents=True)
            (root / "files.example.com" / "readme.txt").write_text("hello")
            (root / "login.test").mkdir()
            (root / "login.test" / "index.html").write_text("<h1>Sign in</h1>")
            store = self.store(tmp)
            body, ctype, status, _ = store.find("files.example.com", "/readme.txt")
            self.assertEqual((body, status), (b"hello", 200))
            self.assertTrue(ctype.startswith("text/plain"))
            self.assertEqual(store.find("login.test", "/")[0], b"<h1>Sign in</h1>")
            self.assertIsNone(store.find("files.example.com", "/missing"))
            self.assertIsNone(store.find("not-listed.test", "/"))

    def test_routes_control_type_status_download_and_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "payloads").mkdir(parents=True)
            (root / "payloads" / "stage1.bin").write_bytes(b"\x4d\x5a payload bytes")
            (root / "routes.json").write_text(json.dumps({
                "files.example.com/update.bin": {
                    "file": "payloads/stage1.bin", "type": "application/octet-stream",
                    "download": "update.bin", "status": 200, "headers": {"X-Scenario": "phish-01"}},
                "gone.test/old": {"file": "payloads/stage1.bin", "status": 410}}))
            store = self.store(tmp)
            body, ctype, status, headers = store.find("files.example.com", "/update.bin?v=2")
            self.assertEqual((body[:2], ctype, status), (b"\x4d\x5a", "application/octet-stream", 200))
            self.assertEqual(headers["Content-Disposition"], 'attachment; filename="update.bin"')
            self.assertEqual(headers["X-Scenario"], "phish-01")
            self.assertEqual(store.find("gone.test", "/old")[2], 410)

    def test_eicar_is_served_verbatim(self):
        # The operator drops a standard antivirus test file; the service serves the exact bytes.
        eicar = r"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "mal.test").mkdir()
            (Path(tmp) / "mal.test" / "eicar.com").write_text(eicar)
            body, ctype, status, _ = self.store(tmp).find("mal.test", "/eicar.com")
            self.assertEqual((body.decode(), status), (eicar, 200))  # served byte for byte

    def test_file_cannot_escape_the_custom_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "secret.txt").write_text("secret")
            (root / "routes.json").write_text(json.dumps({"evil.test/x": {"file": "../secret.txt"}}))
            store = self.store(tmp)
            self.assertIsNone(store.find("evil.test", "/x"))
            self.assertIsNone(store.find("evil.test", "/../secret.txt"))
            self.assertIsNone(store.find("evil.test", "/..%2fsecret.txt"))

    def test_html_routes_appear_in_the_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bank.test").mkdir()
            (root / "bank.test" / "index.html").write_text("<h1>Bank</h1>")
            urls = [row["url"] for row in self.store(tmp).start_urls()]
            self.assertIn("https://bank.test/", urls)


class RandomHostUnit(unittest.TestCase):
    def test_match_exact_and_subtree_and_file(self):
        from hollownet.server import RandomHosts
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "random-hosts.txt"
            rh = RandomHosts(["bot.lab", ".fuzz.lab"], path)
            self.assertTrue(rh.match("bot.lab") and rh.match("bot.lab:8443"))
            self.assertTrue(rh.match("fuzz.lab") and rh.match("a.b.fuzz.lab"))
            self.assertFalse(rh.match("bot.labx") or rh.match("example.com"))
            path.write_text("# comment\nchaos.lab\n.swarm.lab\n\n")
            rh._reload(force=True)
            self.assertTrue(rh.match("chaos.lab") and rh.match("x.swarm.lab"))
            self.assertEqual(rh.names, {"bot.lab", ".fuzz.lab", "chaos.lab", ".swarm.lab"})

    def test_random_page_differs_each_call(self):
        renderer = Renderer(Catalog())
        pages = {renderer.random_page("bot.lab", "/") for _ in range(8)}
        self.assertEqual(len(pages), 8)  # every call is a new page
        for page in pages:
            self.assertTrue(page.startswith("<!doctype html>"))
            self.assertGreaterEqual(page.count("<a "), 10)


class ConnectivityChecks(unittest.TestCase):
    def test_known_probes(self):
        from hollownet.connectivity import check
        self.assertEqual(check("www.msftconnecttest.com", "/connecttest.txt"), (200, "text/plain", b"Microsoft Connect Test"))
        self.assertEqual(check("www.msftncsi.com", "/ncsi.txt")[2], b"Microsoft NCSI")
        self.assertEqual(check("connectivitycheck.gstatic.com", "/generate_204"), (204, "text/plain", b""))
        self.assertEqual(check("www.google.com", "/generate_204")[0], 204)
        self.assertEqual(check("detectportal.firefox.com", "/success.txt")[2], b"success\n")
        self.assertIn(b"Success", check("captive.apple.com", "/hotspot-detect.html")[2])
        self.assertEqual(check("connectivity-check.ubuntu.com", "/")[0], 204)
        self.assertIsNone(check("cnn.com", "/"))
        self.assertIsNone(check("www.google.com", "/search"))  # only the probe path

    def test_ncsi_dns_pin(self):
        from hollownet.dns import Resolver
        self.assertEqual(str(Resolver("10.9.0.2").address("dns.msftncsi.com")), "131.107.255.255")


class RouterTopology(unittest.TestCase):
    def setUp(self):
        from hollownet import router
        self.router = router
        self.plan = {"mode": "real", "pools": ["198.18.0.0/15"],
                     "hosts": {"a.test": "93.184.216.34", "b.test": "151.101.1.69",
                               "c.test": "23.209.188.5", "d.test": "93.184.216.99"}, "routes": []}

    def test_topology_shape_and_bgp_mesh(self):
        topo = self.router.build(self.plan, "10.9.0.2", transit_count=3, content_count=4)
        self.assertEqual(len(topo["routers"]), 8)
        edge = topo["routers"]["edge"]
        self.assertEqual(sorted(p[0] for p in edge["peers"]), ["transit1", "transit2", "transit3"])
        self.assertIn("0.0.0.0/0", edge["networks"])
        # Every transit peers with every content; AS numbers are unique and private.
        asns = [r["asn"] for r in topo["routers"].values()]
        self.assertEqual(len(asns), len(set(asns)))
        self.assertTrue(all(64512 <= a < 65535 for a in asns))
        for t in ("transit1", "transit2", "transit3"):
            self.assertEqual(sorted(p[0] for p in topo["routers"][t]["peers"] if p[0].startswith("content")),
                             ["content1", "content2", "content3", "content4"])
        originated = sum((topo["routers"][f"content{i}"]["networks"] for i in range(1, 5)), [])
        for host_ip in self.plan["hosts"].values():
            self.assertTrue(any(__import__("ipaddress").ip_address(host_ip) in __import__("ipaddress").ip_network(n)
                                for n in originated), host_ip)

    def test_frr_config_has_neighbors_networks_and_service_routes(self):
        topo = self.router.build(self.plan, "10.9.0.2", 2, 2)
        content = self.router.frr_config(topo["routers"]["content1"], "10.9.0.2")
        self.assertIn("router bgp", content)
        self.assertIn("remote-as", content)
        self.assertIn("ip route", content)
        self.assertIn("10.9.0.2", content)
        edge = self.router.frr_config(topo["routers"]["edge"], "10.9.0.2")
        self.assertIn("network 0.0.0.0/0", edge)

    def test_write_produces_one_folder_per_router(self):
        with tempfile.TemporaryDirectory() as tmp:
            topo = self.router.build(self.plan, "10.9.0.2", 2, 2)
            written = self.router.write(topo, Path(tmp))
            self.assertEqual(len(written), len(topo["routers"]))
            for name in topo["routers"]:
                self.assertTrue((Path(tmp) / name / "frr.conf").exists())
                self.assertTrue((Path(tmp) / name / "daemons").read_text().startswith("bgpd=yes"))
            self.assertTrue((Path(tmp) / "topology.json").exists())

    def test_reserved_plan_uses_pool_prefixes(self):
        topo = self.router.build({"mode": "reserved", "pools": ["198.18.0.0/15"], "hosts": {}, "routes": []},
                                 "10.9.0.2", 2, 2)
        nets = sum((topo["routers"][f"content{i}"]["networks"] for i in range(1, 3)), [])
        self.assertTrue(any("198.18" in n for n in nets))


class ReleaseCheck(unittest.TestCase):
    def test_flags_planted_secrets_and_passes_clean_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "tools").mkdir()
            (repo / "tools" / "release_check.py").write_text((ROOT / "tools" / "release_check.py").read_text())
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            (repo / "ok.txt").write_text("nothing to see\n")

            def run():
                return subprocess.run([sys.executable, "tools/release_check.py"], cwd=repo, capture_output=True, text=True)

            self.assertEqual(run().returncode, 0)
            marker = "-----BEGIN " + "PRIVATE KEY-----"
            (repo / "leak.txt").write_text(marker + "\nhost box." + "example-tailnet.ts" + ".net\n")
            (repo / ".local").mkdir()
            (repo / ".local" / "denylist.txt").write_text("forbiddenword\n")
            (repo / ".gitignore").write_text("/.local/\n")
            (repo / "note.md").write_text("mentions ForbiddenWord here\n")
            result = run()
            self.assertEqual(result.returncode, 1)
            self.assertIn("private key", result.stdout)
            self.assertIn("tailnet name", result.stdout)
            self.assertIn("denied term", result.stdout)


if __name__ == "__main__":
    unittest.main()
