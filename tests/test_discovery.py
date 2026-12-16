"""Check search indexing, article navigation and share previews."""

from html.parser import HTMLParser
import json
import unittest
from urllib.parse import urlsplit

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
    def test_posts_keep_navigation_without_recommendations(self):
        site, _ = built_site()
        for file in (site / "blog").rglob("index.html"):
            html = file.read_text(encoding="utf-8")
            if '<div class="kb-blog-post">' not in html:
                continue
            with self.subTest(post=file.relative_to(site)):
                self.assertNotIn('aria-label="相关文章"', html)
                self.assertIn('class="kb-blog-post-nav"', html)
                self.assertIn('data-blog-random=', html)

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
