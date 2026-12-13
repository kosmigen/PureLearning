"""Check search indexing, article recommendations and share previews."""

from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from types import SimpleNamespace
import unittest
from urllib.parse import urlsplit

from hooks.blog_metadata import _related_posts
from site_fixture import built_site


class Head(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.meta = {}
        self.canonical = None
        self.feed(html.partition("</head>")[0])

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            self.meta[attrs.get("property") or attrs.get("name")] = attrs.get("content")
        elif tag == "link" and attrs.get("rel") == "canonical":
            self.canonical = attrs["href"]


class DiscoveryTests(unittest.TestCase):
    def test_related_posts_prefer_shared_tags_then_recent_dates(self):
        def post(day, tags, draft=False):
            date = SimpleNamespace(created=datetime(2026, 1, day, tzinfo=timezone.utc))
            config = SimpleNamespace(categories=tags, draft=draft, date=date)
            return SimpleNamespace(url=f"blog/{day}/", config=config)

        page = post(1, ["技术", "Java"])
        candidates = [page, post(2, ["技术"]), post(3, ["Java", "技术"]),
                      post(4, ["Java"]), post(5, ["技术"]), post(6, ["生活"]),
                      post(7, ["技术", "Java"], draft=True)]
        result = _related_posts(page, candidates)
        self.assertEqual([entry.url for entry, tags in result], ["blog/3/", "blog/5/", "blog/4/"])
        self.assertEqual(result[0][1], ["Java", "技术"])
        self.assertEqual(_related_posts(post(8, []), candidates), [])

    def test_search_content_and_fields(self):
        site, _ = built_site()
        index = json.loads((site / "search/search_index.json").read_text(encoding="utf-8"))
        fields = index["config"]["fields"]
        self.assertGreater(fields["title"]["boost"], fields["text"]["boost"])
        self.assertTrue((site / "assets/javascripts/workers/scoped.js").is_file())
        self.assertTrue(any("<code>" in entry["text"] for entry in index["docs"]))
        for entry in index["docs"]:
            self.assertNotIn("<pre>", entry["text"])
            self.assertFalse(entry["location"].startswith(("blog/archive/", "blog/tags/")))

    def test_share_metadata_reuses_canonical_and_description(self):
        site, config = built_site()
        origin = config.extra["canonical_origin"]
        for file in site.rglob("index.html"):
            with self.subTest(page=file.relative_to(site)):
                head = Head(file.read_text(encoding="utf-8"))
                meta = head.meta
                self.assertTrue(meta["og:title"])
                self.assertEqual(meta["og:title"], meta["twitter:title"])
                self.assertEqual(meta["og:url"], head.canonical)
                self.assertTrue(meta["og:url"].startswith(origin))
                self.assertEqual(meta["og:description"], meta["description"])
                self.assertEqual(meta["twitter:description"], meta["description"])
                self.assertEqual(meta["twitter:card"], "summary_large_image")
                self.assertEqual(meta["og:image"], meta["twitter:image"])
                image = urlsplit(meta["og:image"])
                self.assertEqual(image.scheme, "https")
                if image.netloc == urlsplit(origin).netloc:
                    self.assertTrue((site / image.path.lstrip("/")).is_file())
