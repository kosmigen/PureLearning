"""Keep reader UI on article pages and out of feeds and site navigation."""

import unittest

from site_fixture import asset_paths, built_site


class ReaderTests(unittest.TestCase):
    def test_reader_scope_and_assets(self):
        site, _ = built_site()
        for path in ("assets/javascripts/reader.mjs", "assets/javascripts/image-viewer.mjs",
                     "assets/stylesheets/reader.css"):
            self.assertTrue((site / path).is_file(), path)

        for file in site.rglob("index.html"):
            path = file.relative_to(site).as_posix()
            html = file.read_text(encoding="utf-8")
            article = path.startswith("notes/") or '<div class="kb-blog-post">' in html
            with self.subTest(path=path):
                self.assertEqual(html.count("<template data-reader>"), int(article))
                self.assertEqual(asset_paths(html).count("assets/stylesheets/reader.css"), int(article))
                self.assertEqual(html.count('class="kb-viewer"'), int(article))

    def test_feed_excludes_reader_controls(self):
        site, _ = built_site()
        feed = (site / "feed_rss.xml").read_text(encoding="utf-8")
        self.assertNotIn("data-reader", feed)
        self.assertNotIn("kb-viewer", feed)
