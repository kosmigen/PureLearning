"""Verify latest selection, permanent snapshots and unpublished Now drafts."""

from html.parser import HTMLParser
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urljoin

from mkdocs.commands.build import build
from mkdocs.config import load_config
from mkdocs.exceptions import ConfigurationError


class NowLinks(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.targets = []
        self.feed(html)

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag in ("a", "img"):
            self.targets.append(attrs.get("href", attrs.get("src", "")))


class NowTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.docs = self.root / "docs"
        self.now = self.docs / "now"
        self.now.mkdir(parents=True)
        self.site = self.root / "site"
        (self.docs / "index.md").write_text("# Home")
        (self.docs / "reading.md").write_text("# Reading")
        (self.now / "index.md").write_text("---\ntitle: Now\n---\n\nNo updates yet.")
        (self.now / "archive.md").write_text("# 近况归档\n")
        (self.now / ".nav.yml").write_text("append_unmatched: true\nnav:\n  - index.md\n")
        (self.now / ".meta.yml").write_text("intro: Shared introduction\n")
        (self.now / "picture.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        repository = Path(__file__).resolve().parents[1]
        self.config = load_config(
            str(repository / "mkdocs.yml"), strict=True,
            docs_dir=str(self.docs), site_dir=str(self.site),
            plugins=["search", "awesome-nav", "meta"],
            extra={"site_navigation": [{
                "id": "now", "title": "Now", "title_en": "Now", "url": "now/", "paths": ["now/"]
            }]},
        )

    def write_entry(self, day, text, *, draft=False, directory=""):
        folder = self.now / directory
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{day}.md").write_text(
            f'---\ntitle: "{day}"\ndraft: {str(draft).lower()}\n---\n\n{text}'
        )

    def read(self, path):
        return (self.site / path).read_text()

    def test_latest_body_history_and_relative_links_are_rendered_on_both_urls(self):
        self.write_entry("2026-11-09", "## Focus\nLATEST_BODY\n\n![Example](picture.svg)\n"
                         "[Reading](../reading.md)\n[Earlier](2026-11-03.md#focus)")
        self.write_entry("2026-11-03", "## Focus\nEARLIER_BODY")
        self.write_entry("2099-01-01", "PRIVATE_DRAFT", draft=True)
        build(self.config)

        latest = self.read("now/index.html")
        earlier = self.read("now/2026-11-03/index.html")
        self.assertIn("LATEST_BODY", latest)
        self.assertNotIn("EARLIER_BODY", latest)
        self.assertIn("EARLIER_BODY", earlier)
        self.assertNotIn("LATEST_BODY", earlier)
        history = latest.split('<details class="kb-now-history">', 1)[1].split("</details>", 1)[0]
        self.assertIn("<summary>Past updates <span>2</span></summary>", history)
        self.assertIn('datetime="2026-11-03"', history)
        self.assertNotIn('datetime="2026-11-09"', history)
        self.assertIn('<li><a class="kb-now-archive-link" href="archive/">View archive', history)
        self.assertIn('class="kb-now-back"', earlier)
        for path in ("now/index.html", "now/2026-11-09/index.html"):
            with self.subTest(path=path):
                base = urljoin(self.config.site_url, path)
                targets = {urljoin(base, target) for target in NowLinks(self.read(path)).targets}
                for target in ("now/picture.svg", "reading/", "now/2026-11-03/#focus"):
                    self.assertIn(urljoin(self.config.site_url, target), targets)
        self.assertFalse((self.site / "now/2099-01-01/index.html").exists())
        search = self.read("search/search_index.json")
        self.assertNotIn("PRIVATE_DRAFT", search)
        indexed = json.loads(search)["docs"]
        latest_matches = [doc["location"] for doc in indexed if "LATEST_BODY" in doc["text"]]
        self.assertEqual(latest_matches, ["now/#focus"])
        self.assertTrue(any(doc["location"].startswith("now/2026-11-03/") for doc in indexed))

    def test_year_folders_keep_dates_links_and_shared_intro_on_latest_and_archive(self):
        self.write_entry("2025-12-31", "## Focus\nPREVIOUS_YEAR", directory="2025")
        self.write_entry("2026-2-10", "FEBRUARY_BODY", directory="2026")
        self.write_entry("2026-11-9", "## Focus\nNOVEMBER_BODY\n\n"
                         "![Local image](picture.svg)\n![Shared image](../picture.svg)\n"
                         "[Earlier](../2025/2025-12-31.md#focus)\n"
                         "[Reading][reference]\n[Local anchor](#focus)\n"
                         "[External](https://example.com/path?q=1#section)\n\n"
                         "`[unchanged](picture.svg)`\n\n"
                         "[reference]: ../../reading.md?mode=now#reading\n", directory="2026")
        self.write_entry("2099-1-1", "NESTED_PRIVATE_DRAFT", draft=True, directory="2099")
        (self.now / "2026/picture.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        build(self.config)

        latest = self.read("now/index.html")
        self.assertIn("NOVEMBER_BODY", latest)
        self.assertNotIn("FEBRUARY_BODY", latest)
        archive = self.read("now/archive/index.html")
        self.assertLess(archive.index('id="now-year-2026"'), archive.index('id="now-year-2025"'))
        self.assertLess(archive.index('datetime="2026-11-09"'), archive.index('datetime="2026-02-10"'))
        self.assertLess(archive.index('datetime="2026-02-10"'), archive.index('datetime="2025-12-31"'))
        self.assertIn('<details class="kb-now-history" open>\n            <summary>11 月', archive)
        self.assertEqual(archive.count('<details class="kb-now-history" open>'), 1)
        self.assertNotIn("2099", archive)
        for path in ("now/index.html", "now/2026/2026-11-9/index.html"):
            with self.subTest(path=path):
                html = self.read(path)
                base = urljoin(self.config.site_url, path)
                targets = {urljoin(base, target) for target in NowLinks(html).targets}
                self.assertIn('<p class="kb-now-intro">Shared introduction</p>', html)
                self.assertIn('<code>[unchanged](picture.svg)</code>', html)
                for target in ("now/2026/picture.svg", "now/picture.svg",
                               "now/2025/2025-12-31/#focus", "reading/?mode=now#reading"):
                    self.assertIn(urljoin(self.config.site_url, target), targets)
                self.assertIn(urljoin(base, "#focus"), targets)
                self.assertIn("https://example.com/path?q=1#section", targets)
        self.assertFalse((self.site / "now/2099/2099-1-1/index.html").exists())
        self.assertNotIn("NESTED_PRIVATE_DRAFT", self.read("search/search_index.json"))

        self.write_entry("2026-11-9", "WITHDRAWN", draft=True, directory="2026")
        build(self.config)
        self.assertIn("FEBRUARY_BODY", self.read("now/index.html"))
        self.assertNotIn("NOVEMBER_BODY", self.read("now/index.html"))
        self.assertFalse((self.site / "now/2026/2026-11-9/index.html").exists())

    def test_duplicate_published_dates_fail_even_with_different_zero_padding(self):
        self.write_entry("2026-11-09", "PUBLISHED")
        self.write_entry("2026-11-9", "PRIVATE", draft=True, directory="2026")
        build(self.config)
        self.assertIn("PUBLISHED", self.read("now/index.html"))
        self.write_entry("2026-11-9", "DUPLICATE", directory="2026")
        with self.assertRaisesRegex(ConfigurationError, "Now 日期重复"):
            build(self.config)

    def test_history_stays_short_while_archive_includes_every_post(self):
        for day in range(1, 7):
            self.write_entry(f"2026-11-{day:02}", "Now update")
        build(self.config)

        for path, recent in (("now/index.html", (5, 4, 3)), ("now/2026-11-01/index.html", (6, 5, 4))):
            with self.subTest(path=path):
                history = self.read(path).split('<details class="kb-now-history">', 1)[1].split("</details>", 1)[0]
                self.assertIn("<summary>Past updates <span>6</span></summary>", history)
                self.assertEqual(history.count("<time datetime="), 3)
                positions = [history.index(f'datetime="2026-11-{day:02}"') for day in recent]
                self.assertEqual(positions, sorted(positions))

        archive = self.read("now/archive/index.html")
        self.assertEqual(archive.count("<time datetime="), 6)
        for day in range(1, 7):
            self.assertIn(f'href="../2026-11-{day:02}/"', archive)

    def test_rebuilding_after_unpublishing_chooses_previous_then_empty_state(self):
        self.write_entry("2026-11-03", "EARLIER_BODY")
        self.write_entry("2026-11-09", "LATEST_BODY")
        build(self.config)
        self.assertIn("LATEST_BODY", self.read("now/index.html"))
        self.write_entry("2026-11-09", "PRIVATE_DRAFT", draft=True)
        build(self.config)
        self.assertIn("EARLIER_BODY", self.read("now/index.html"))
        self.assertNotIn("LATEST_BODY", self.read("now/index.html"))
        self.assertFalse((self.site / "now/2026-11-09/index.html").exists())
        self.write_entry("2026-11-03", "ALSO_PRIVATE", draft=True)
        build(self.config)
        self.assertIn("No updates yet.", self.read("now/index.html"))
        self.assertNotIn('class="kb-now-history"', self.read("now/index.html"))
        self.assertIn("还没有发布近况。", self.read("now/archive/index.html"))
        search = json.loads(self.read("search/search_index.json"))
        self.assertFalse(any("PRIVATE" in doc["text"] for doc in search["docs"]))

    def test_invalid_date_and_non_boolean_draft_fail_clearly(self):
        for filename, metadata, expected in (
            ("2026-02-30.md", "", "YYYY-MM-DD.md"),
            ("2026-11-09.md", 'draft: "false"', "draft 必须是 true 或 false"),
        ):
            with self.subTest(filename=filename):
                path = self.now / filename
                path.write_text(f"---\n{metadata}\n---\n\nText")
                with self.assertRaisesRegex(ConfigurationError, expected):
                    build(self.config)
                path.unlink()
