"""Offline checks for performance, provenance and quote refresh."""
from datetime import date
import hashlib
import json
import re
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from xml.etree import ElementTree

from mkdocs.exceptions import ConfigurationError
from PIL import Image

from hooks.diagrams import on_page_content as wrap_diagrams
from hooks.performance import _lazy_search, _local_mermaid
from scripts.check_site import Page
from scripts.update_funds import check_age, download
from site_fixture import built_site


class OptimizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site, cls.config = built_site()

    def test_page_metadata_and_feed_agree(self):
        posts = {}
        for page in self.site.rglob("index.html"):
            text = page.read_text()
            graph = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', text)[1])["@graph"]
            nodes = {node["@type"]: node for node in graph}
            current = nodes.get("ProfilePage") or nodes["WebPage"]
            canonical = re.search('<link rel="canonical" href="([^"]+)"', text)[1]
            self.assertEqual(current["url"], canonical)
            self.assertTrue(current["description"].strip() and current["name"].strip())
            if "BreadcrumbList" in nodes:
                self.assertEqual(nodes["BreadcrumbList"]["itemListElement"][-1]["item"], canonical)
            if "BlogPosting" in nodes:
                post = nodes["BlogPosting"]
                self.assertTrue(post["headline"] and post["datePublished"])
                posts[canonical] = post["datePublished"]
            if "ProfilePage" in nodes:
                self.assertEqual(current["mainEntity"]["@id"], nodes["Person"]["@id"])
        rss = ElementTree.parse(self.site / "feed_rss.xml")
        links = [node.findtext("link") for node in rss.findall("channel/item")]
        self.assertEqual(len(links), min(20, len(posts)))
        self.assertTrue(set(links) <= posts.keys())
        self.assertEqual([posts[url] for url in links], sorted(posts.values(), reverse=True)[:20])

    def test_pagination(self):
        def description(path):
            return re.search('<meta name="description" content="([^"]+)"', path.read_text())[1]
        blog = self.site / "blog"
        first = description(blog / "index.html")
        for path in blog.glob("page/*/index.html"):
            self.assertNotEqual(first, description(path))
            self.assertIn(f"第 {path.parent.name} 页", description(path))

    def test_immutable_assets_and_dependencies(self):
        assets = self.site / "assets"
        paths = list(assets.rglob("v-*"))
        self.assertTrue(paths)
        for path in paths:
            data = path.read_bytes()
            self.assertEqual(path.name.split("-")[1], hashlib.blake2s(data, digest_size=10).hexdigest())
            if path.suffix == ".css":
                self.assertNotIn(b"@import ", data)
            if path.suffix in (".mjs", ".js", ".css"):
                for dep in re.findall(r"""(?:["'(])([.]{1,2}/[\w./-]+\.(?:js|mjs|css|woff2))(?=["')])""", data.decode()):
                    self.assertTrue((path.parent / dep).is_file(), (path, dep))
        entry = next(assets.glob("v-*-personal.js")).read_text()
        self.assertRegex(entry, r'import\("[.]/v-[0-9a-f]+-funds.js"\)')
        funds = next(assets.glob("v-*-funds.js")).read_text()
        for component in ("Insights", "PlanCharts"):
            self.assertIn(f'import("./chunk-{component}-', funds)
        small = assets / "fonts/caveat-latin.woff2"
        self.assertLess(small.stat().st_size, 80 * 1024)
        for card in (assets / "images/share").glob("*.png"):
            with Image.open(card) as img:
                self.assertEqual(img.size, (1200, 630))

    def test_search_contract(self):
        with self.assertRaises(ConfigurationError):
            _lazy_search("unexpected upstream API")
        home = (self.site / "index.html").read_text()
        path = re.search(r'src="([^"]*bundle[^"]*\.js)"', home)[1]
        self.assertIn("window.kbSearchReady", (self.site / path).read_text())
        self.assertIn("window.kbSearchReady", home)
        search = self.site / "search"
        docs = json.loads((search / "search_index.json").read_text())["docs"]
        titles = json.loads((search / "titles.json").read_text())
        self.assertEqual(titles, [[d["location"], d["title"]] for d in docs if "#" not in d["location"]])
        self.assertLess((search / "titles.json").stat().st_size, 64 * 1024)

    def test_mermaid_uses_the_local_pinned_bundle(self):
        with self.assertRaises(ConfigurationError):
            _local_mermaid("unexpected upstream API", "mermaid.js")
        scripts = self.site / "assets/javascripts"
        bundle = next(scripts.glob("v-*-bundle.*.min.js")).read_text()
        mermaid = next((self.site / "assets").glob("v-*-mermaid.js"))
        self.assertIn(mermaid.name, bundle)
        self.assertNotIn("unpkg.com/mermaid", bundle)
        self.assertTrue((self.site / "assets/licenses/mermaid.txt").is_file())
        self.assertNotIn(mermaid.name, (self.site / "index.html").read_text())

    def test_sequence_participant_named_loop_keeps_its_label(self):
        source = """<pre class="mermaid"><code>sequenceDiagram
    participant Loop as "Event Loop"
    loop Loop is running
        Writer-&gt;&gt;Loop: Start Loop
        Loop--&gt;&gt;Writer: Ready
        Note over Loop: Loop
    end
</code></pre>"""
        rendered = wrap_diagrams(source)
        self.assertIn('participant "Loop" as "Event Loop"', rendered)
        self.assertIn("loop Loop is running", rendered)
        self.assertIn('Writer-&gt;&gt;"Loop": Start Loop', rendered)
        self.assertIn('"Loop"--&gt;&gt;Writer: Ready', rendered)
        self.assertIn('Note over "Loop": Loop', rendered)
        other = source.replace("participant Loop", "participant Worker")
        self.assertIn(other, wrap_diagrams(other))

    def test_homepage_animation_stays_small(self):
        assets = self.site / "assets"
        entry = next(assets.glob("v-*-home-grainient.js"))
        dependencies = re.findall(r'"[.]/(chunk-[^"]+[.]js)"', entry.read_text())
        total = entry.stat().st_size + sum((assets / path).stat().st_size for path in dependencies)
        self.assertLess(total, 20 * 1024)

    def test_image_checks(self):
        sample = Page('<img alt="" src="one.png" srcset="two.png 2x, three.png 3x">\n<img src="four.png">')
        self.assertEqual(sample.missing_alt, [2])
        self.assertEqual(len(sample.links), 4)


class RefreshTests(unittest.TestCase):
    @patch("scripts.update_funds.sleep")
    @patch("scripts.update_funds.urlopen")
    def test_retry(self, request, sleep):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"ok"
        request.side_effect = [TimeoutError(), TimeoutError(), response]
        self.assertEqual(download("/test"), "ok")
        self.assertEqual(request.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        request.side_effect = HTTPError("url", 404, "missing", {}, None)
        with self.assertRaises(HTTPError):
            download("/missing")
        self.assertEqual(request.call_count, 4)

    @patch("builtins.print")
    def test_age_is_advisory(self, output):
        record = {"prices": {"2026-12-01": 1.2}}
        check_age("000001", record, date(2026, 12, 5))
        output.assert_not_called()
        check_age("000001", record, date(2026, 12, 14))
        output.assert_called_once()
        with self.assertRaises(ValueError):
            check_age("000001", record, date(2026, 11, 30))


class MonitoringTests(unittest.TestCase):
    def test_public_sitemap_only(self):
        from scripts.check_indexing import urls
        site, config = built_site()
        origin = config.extra["canonical_origin"]
        pages = urls((site / "sitemap.xml").read_bytes(), origin)
        self.assertIn(origin + "blog/", pages)
        self.assertIn(origin + "about/movies/", pages)
        self.assertFalse(urls((site / "sitemap.xml").read_bytes(), "https://example.org/"))

    @patch("scripts.check_indexing.urlopen")
    def test_indexing_response(self, request):
        from scripts.check_indexing import inspect
        from io import BytesIO
        request.return_value = BytesIO(b'{"inspectionResult":{"indexStatusResult":{"verdict":"PASS"}}}')
        url = "https://example.org/blog/"
        self.assertEqual(inspect(url, "sc-domain:example.org", "dummy")["verdict"], "PASS")
        sent = request.call_args.args[0]
        self.assertEqual(json.loads(sent.data)["inspectionUrl"], url)
        self.assertEqual(sent.get_header("Authorization"), "Bearer dummy")

    def test_identical_screenshots(self):
        from scripts.compare_screenshots import compare
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as folder:
            before, after, diff = [Path(folder) / (name + ".png") for name in ("before", "after", "diff")]
            Image.new("RGB", (30, 30), "black").save(before)
            self.assertEqual(compare(before, before, diff), 0)
            self.assertFalse(diff.exists())
            Image.new("RGB", (30, 30), "white").save(after)
            self.assertEqual(compare(before, after, diff), 1)
            self.assertTrue(diff.is_file())
