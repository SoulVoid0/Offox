"""Tests of the Offox Wikipedia downloader against a fake Kiwix server.

    python3 -m unittest discover -s offox/companion/tests -v
"""

import hashlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from offox_wiki import catalog, library  # noqa: E402
from offox_wiki.download import Downloader, DownloadError, Stopped, parse_metalink  # noqa: E402
from offox_wiki.jobs import download_edition  # noqa: E402

FILE = "wikipedia_xx_all_nopic_2026-11.zim"
OLD = "wikipedia_xx_all_nopic_2026-10.zim"


def write(path, data):
    with open(path, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)


def read_json(path):
    with open(path) as f:
        return json.load(f)


def fake_zim(size, seed=1):
    body = bytearray((72173914).to_bytes(4, "little"))
    block = hashlib.sha256(str(seed).encode()).digest() * 64
    while len(body) < size - 16:
        body += block
    body = bytes(body[: size - 16])
    return body + hashlib.md5(body).digest()


class FakeKiwix:
    """library.kiwix.org + download.kiwix.org + a mirror, on localhost."""

    def __init__(self):
        self.files = {FILE: fake_zim(3 * 1024 * 1024 + 123)}
        self.ranges = []
        self.drop_after = None  # close the connection after this many bytes, once
        self.no_ranges = False
        self.bad_sha = False
        self.opds_fails = False
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                server.handle(self)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def opds(self):
        entries = ""
        for name, data in self.files.items():
            entries += f"""
  <entry>
    <id>urn:uuid:{hashlib.md5(name.encode()).hexdigest()}</id>
    <title>Wikipedia</title>
    <summary>The free encyclopedia</summary>
    <language>xxx</language>
    <name>{name.rsplit('_', 2)[0]}</name>
    <flavour>nopic</flavour>
    <category>wikipedia</category>
    <articleCount>1234</articleCount>
    <mediaCount>5</mediaCount>
    <link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim"
          href="{self.base}/zim/wikipedia/{name}.meta4" length="{len(data)}" />
  </entry>"""
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opds="https://specs.opds.io/opds-1.2">
  <title>Filtered Entries</title>
  <totalResults>{len(self.files)}</totalResults>
  <startIndex>0</startIndex>{entries}
</feed>""".encode()

    def handle(self, h):
        path = h.path.split("?")[0]
        if path.startswith("/catalog/v2/entries"):
            if self.opds_fails:
                return self.send(h, 500, b"broken")
            return self.send(h, 200, self.opds(), "application/atom+xml")
        if path == "/zim/wikipedia/":
            rows = "".join(
                f'<a href="{n}">{n}</a>                2026-11-02 10:00  3.0M\n' for n in self.files
            )
            return self.send(h, 200, f"<pre>{rows}</pre>".encode(), "text/html")
        name = path.rsplit("/", 1)[-1]
        if path.endswith(".meta4"):
            name = name[: -len(".meta4")]
            data = self.files[name]
            sha = "0" * 64 if self.bad_sha else hashlib.sha256(data).hexdigest()
            meta = f"""<?xml version="1.0" encoding="UTF-8"?>
<metalink xmlns="urn:ietf:params:xml:ns:metalink">
  <file name="{name}">
    <size>{len(data)}</size>
    <hash type="md5">{hashlib.md5(data).hexdigest()}</hash>
    <hash type="sha-256">{sha}</hash>
    <url location="xx" priority="1">{self.base}/mirror/{name}</url>
  </file>
</metalink>"""
            return self.send(h, 200, meta.encode(), "application/metalink4+xml")
        if path.startswith("/mirror/") or path.startswith("/zim/wikipedia/"):
            data = self.files.get(name)
            if data is None:
                return self.send(h, 404, b"not found")
            rng = h.headers.get("Range")
            self.ranges.append(rng)
            start = 0
            if rng and not self.no_ranges:
                start = int(rng.split("=")[1].split("-")[0])
                h.send_response(206)
                h.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            else:
                h.send_response(200)
            h.send_header("Content-Length", str(len(data) - start))
            h.end_headers()
            body = data[start:]
            if self.drop_after is not None:
                cut, self.drop_after = self.drop_after, None
                h.wfile.write(body[:cut])
                h.wfile.flush()
                h.close_connection = True
                return
            h.wfile.write(body)
            return
        self.send(h, 404, b"not found")

    def send(self, h, status, body, ctype="text/plain"):
        h.send_response(status)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)


class Base(unittest.TestCase):
    def setUp(self):
        self.kiwix = FakeKiwix()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "Offox Sites")
        os.makedirs(self.root)
        with open(os.path.join(self.root, library.ROOT_MANIFEST), "w") as f:
            f.write('{"offox": 1}')

    def tearDown(self):
        self.kiwix.close()
        self.tmp.cleanup()

    def edition(self):
        editions = catalog.fetch(self.kiwix.base, self.kiwix.base + "/zim/wikipedia/")
        self.assertEqual(len(editions), 1)
        return editions[0]


class CatalogTests(Base):
    def test_opds(self):
        e = self.edition()
        self.assertEqual((e.lang, e.subset, e.flavour, e.date), ("xx", "all", "nopic", "2026-11"))
        self.assertEqual(e.filename, FILE)
        self.assertEqual(e.size, len(self.kiwix.files[FILE]))
        self.assertEqual(e.articles, 1234)
        self.assertEqual(e.domain, "xx.wikipedia.org")
        self.assertTrue(e.url.endswith(".meta4"))

    def test_listing_fallback(self):
        self.kiwix.opds_fails = True
        messages = []
        e = catalog.fetch(self.kiwix.base, self.kiwix.base + "/zim/wikipedia/", log=messages.append)[0]
        self.assertTrue(messages)
        self.assertEqual(e.filename, FILE)
        self.assertEqual(e.size, 3 * 1024 * 1024)

    def test_newest_and_names(self):
        a = catalog.Edition("wikipedia_en_all", "en", "all", "maxi", "2026-10", "u/a.zim")
        b = catalog.Edition("wikipedia_en_all", "en", "all", "maxi", "2026-11", "u/b.zim")
        c = catalog.Edition("wikipedia_en_all", "en", "all", "mini", "2026-09", "u/c.zim")
        self.assertEqual([e.url for e in catalog.newest([a, b, c])], ["u/b.zim", "u/c.zim"])
        self.assertEqual(catalog.parse_filename("wikipedia_en_all_maxi_2026-11.zim")["name"], "wikipedia_en_all")
        self.assertEqual(catalog.guess_domain("wiktionary_fr_all_nopic_2026-01.zim"), "fr.wiktionary.org")
        self.assertEqual(catalog.wiki_domain("simple"), "simple.wikipedia.org")
        meta = parse_metalink(b'<metalink xmlns="urn:ietf:params:xml:ns:metalink"><file name="a"><size>5</size>'
                              b'<hash type="sha-256">AB</hash><url priority="2">http://b</url><url priority="1">http://a</url></file></metalink>')
        self.assertEqual((meta.urls, meta.size, meta.sha256), (["http://a", "http://b"], 5, "ab"))


class DownloadTests(Base):
    def test_resumes_after_connection_drop(self):
        self.kiwix.drop_after = 1024 * 1024 + 7
        dest = os.path.join(self.root, FILE)
        Downloader(self.edition().url, dest, retry_delay=0.01).run()
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), self.kiwix.files[FILE])
        self.assertEqual(self.kiwix.ranges[-1], f"bytes={1024 * 1024 + 7}-")
        self.assertFalse(os.path.exists(dest + ".part"))

    def test_pause_and_resume(self):
        dest = os.path.join(self.root, FILE)
        stop = threading.Event()

        def progress(p):
            if p.phase == "downloading" and p.done > 1024 * 1024:
                stop.set()

        url = self.edition().url
        d = Downloader(url, dest, stop=stop, on_progress=progress)
        d._report = lambda p, force=False: progress(p)
        with self.assertRaises(Stopped):
            d.run()
        part = os.path.getsize(dest + ".part")
        self.assertGreater(part, 1024 * 1024)
        self.assertLess(part, len(self.kiwix.files[FILE]))
        phases = []
        d = Downloader(url, dest)
        d._report = lambda p, force=False: phases.append(p.phase)
        d.run()
        self.assertIn("checking", phases)
        self.assertEqual(self.kiwix.ranges[-1], f"bytes={part}-")
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), self.kiwix.files[FILE])

    def test_bad_checksum_is_deleted(self):
        self.kiwix.bad_sha = True
        dest = os.path.join(self.root, FILE)
        with self.assertRaises(DownloadError):
            Downloader(self.edition().url, dest).run()
        self.assertFalse(os.path.exists(dest))
        self.assertFalse(os.path.exists(dest + ".part"))

    def test_corrupt_zim_is_rejected(self):
        data = bytearray(self.kiwix.files[FILE])
        data[100] ^= 0xFF
        self.kiwix.files[FILE] = bytes(data)
        dest = os.path.join(self.root, FILE)
        with self.assertRaisesRegex(DownloadError, "own checksum"):
            Downloader(self.kiwix.base + "/mirror/" + FILE, dest).run()

    def test_server_without_ranges(self):
        dest = os.path.join(self.root, FILE)
        with open(dest + ".part", "wb") as f:
            f.write(self.kiwix.files[FILE][:5000])
        self.kiwix.no_ranges = True
        Downloader(self.edition().url, dest).run()
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), self.kiwix.files[FILE])

    def test_missing_file(self):
        with self.assertRaises(DownloadError):
            Downloader(self.kiwix.base + "/mirror/nope.zim", os.path.join(self.root, "nope.zim"), retry_delay=0.01).run()


class LibraryTests(Base):
    def test_install_and_update(self):
        e = self.edition()
        folder = download_edition(e, self.root, [self.root])
        manifest = read_json(os.path.join(folder, library.SITE_MANIFEST))
        self.assertEqual(manifest["template"], "zim")
        self.assertEqual(manifest["zim"], FILE)
        self.assertEqual(manifest["domain"], "xx.wikipedia.org")
        self.assertIn("xx.m.wikipedia.org", manifest["aliases"])
        self.assertFalse(os.path.exists(os.path.join(folder, library.DOWNLOAD_STATE)))
        wikis = library.installed([self.root])
        self.assertEqual([(w.domain, w.date) for w in wikis], [("xx.wikipedia.org", "2026-11")])

        # A newer month replaces the older file in the same folder.
        newer = "wikipedia_xx_all_nopic_2026-12.zim"
        self.kiwix.files = {newer: fake_zim(200000, seed=2)}
        folder2 = download_edition(self.edition(), self.root, [self.root])
        self.assertEqual(folder, folder2)
        self.assertEqual(sorted(n for n in os.listdir(folder) if n.endswith(".zim")), [newer])
        self.assertEqual(read_json(os.path.join(folder, library.SITE_MANIFEST))["created"], manifest["created"])

    def test_conflict_with_other_site(self):
        other = os.path.join(self.root, "Mine")
        os.makedirs(other)
        write(os.path.join(other, library.SITE_MANIFEST), json.dumps({"domain": "xx.wikipedia.org", "template": "wiki"}))
        with self.assertRaises(library.SiteConflict):
            download_edition(self.edition(), self.root, [self.root])

    def test_unfinished_listing(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Stopped):
            download_edition(self.edition(), self.root, [self.root], stop=stop)
        pending = library.unfinished([self.root])
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["filename"], FILE)
        e = library.edition_from_state(pending[0])
        self.assertEqual((e.key, e.date), ("wikipedia_xx_all_nopic", "2026-11"))
        download_edition(e, self.root, [self.root])
        self.assertEqual(library.unfinished([self.root]), [])

    def test_finds_roots_from_offox_prefs(self):
        profiles = os.path.join(self.tmp.name, "profiles")
        normal = os.path.join(profiles, "abc.default-release")
        portable = os.path.join(self.tmp.name, "USB", "Offox", "Data", "profile")
        os.makedirs(normal)
        os.makedirs(portable)
        roots = json.dumps([self.root, "app:Sites"])
        pref = 'user_pref("offox.storage.roots", %s);\n' % json.dumps(roots)
        write(os.path.join(normal, "prefs.js"), pref)
        write(os.path.join(portable, "prefs.js"), pref)
        os.environ["OFFOX_PROFILES"] = os.pathsep.join([profiles, os.path.join(self.tmp.name, "USB", "Offox", "Data")])
        try:
            found = library.find_roots()
        finally:
            del os.environ["OFFOX_PROFILES"]
        self.assertEqual(found[0], self.root)
        self.assertIn(os.path.join(self.tmp.name, "USB", "Offox", "Sites"), found)

    def test_import(self):
        path = os.path.join(self.tmp.name, "wiktionary_fr_all_nopic_2026-01.zim")
        write(path, fake_zim(1000))
        folder = library.import_file(self.root, [self.root], path)
        m = read_json(os.path.join(folder, library.SITE_MANIFEST))
        self.assertEqual((m["domain"], m["zim"]), ("fr.wiktionary.org", "wiktionary_fr_all_nopic_2026-01.zim"))
        self.assertTrue(os.path.exists(path))
        bad = os.path.join(self.tmp.name, "x.zim")
        write(bad, b"nope")
        with self.assertRaises(ValueError):
            library.import_file(self.root, [self.root], bad)


class CommandLineTests(Base):
    def run_cli(self, *args):
        env = dict(os.environ, OFFOX_KIWIX_LIBRARY=self.kiwix.base, OFFOX_KIWIX_DOWNLOADS=self.kiwix.base + "/zim/wikipedia/",
                   OFFOX_PROFILES=os.path.join(self.tmp.name, "none"), HOME=self.tmp.name)
        return subprocess.run([sys.executable, "-m", "offox_wiki", "--folder", self.root, *args], cwd=os.path.dirname(HERE),
                              env=env, capture_output=True, text=True, timeout=120)

    def test_catalog_download_list_remove(self):
        out = self.run_cli("catalog")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("wikipedia_xx_all_nopic_2026-11", out.stdout)
        out = self.run_cli("download", "xx", "-y")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("https://xx.wikipedia.org/", out.stdout)
        out = self.run_cli("list")
        self.assertIn("https://xx.wikipedia.org/", out.stdout)
        out = self.run_cli("remove", "xx.wikipedia.org", "-y")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(library.installed([self.root]), [])


if __name__ == "__main__":
    unittest.main()
