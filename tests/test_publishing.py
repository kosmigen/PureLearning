"""Regression checks for generated metadata, subscriptions and responsive images."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from PIL import Image

from hooks.blog_thumbnails import _responsive_html, _variants
from hooks.site_output import _description
from hooks.sitemap import _git_dates
from site_fixture import built_site


class PublishingTests(unittest.TestCase):
    def test_excerpt_and_first_paragraph(self):
        before = (
            '<h1>标题</h1><pre><code>print(42)</code></pre>'
            '<figure><img src="a.png"><figcaption>图注</figcaption></figure>'
            '<p>学习 <strong>Java</strong> &amp; Python。</p><p>第二段。</p>'
        )
        boundary = "<!-- more -->"
        self.assertEqual(_description(before), "学习 Java & Python。")
        self.assertEqual(_description(before + boundary + "<p>其他内容</p>", boundary),
                         "学习 Java & Python。 第二段。")
        self.assertEqual(_description('<p><img src="a.png"></p>' + boundary + before, boundary),
                         "学习 Java & Python。")
        self.assertEqual(_description("<p>" + "字" * 180 + "</p>"), "字" * 159 + "…")

    def test_git_dates_keep_latest_change_per_source(self):
        history = (":2026-12-02\0\n文章 A.md\0:2026-11-01\0\n文章 A.md\0notes/b.md\0")
        with patch("subprocess.check_output", side_effect=["false\n", history]):
            self.assertEqual(_git_dates("docs"), {
                "文章 A.md": "2026-12-02", "notes/b.md": "2026-11-01",
            })
        with patch("subprocess.check_output", side_effect=FileNotFoundError):
            self.assertEqual(_git_dates("docs"), {})

    def test_generated_webp_sizes_and_cached_download(self):
        source = BytesIO()
        Image.new("RGB", (1600, 900)).save(source, format="PNG")
        with TemporaryDirectory() as folder, patch(
            "hooks.blog_thumbnails._download", return_value=source.getvalue()
        ) as download:
            url = "https://example.org/cover.png"
            widths = {112, 640, 800, 1440}
            variants = _variants(url, widths, Path(folder), None)
            self.assertEqual({k: v[1:] for k, v in variants.items()}, {
                112: (112, 112), 640: (640, 360), 800: (800, 450), 1440: (1440, 810),
            })
            self.assertEqual(_variants(url, widths, Path(folder), None), variants)
            download.assert_called_once_with(url)

    def test_responsive_article_images_preserve_attributes(self):
        images = {"assets/图.png": {
            800: {"url": "assets/s.webp", "width": 800, "height": 400},
            1440: {"url": "assets/l.webp", "width": 1440, "height": 720},
        }}
        markup = '<img alt="图" loading="lazy" src="../../assets/图.png#center">'
        output = _responsive_html(markup, "blog/topic/", images)
        self.assertIn('alt="图" loading="lazy"', output)
        self.assertIn('width="1440" height="720"', output)
        self.assertIn('../../assets/s.webp#center 800w, ../../assets/l.webp#center 1440w', output)
        sized = markup.replace("<img ", '<img width="48" ')
        self.assertEqual(_responsive_html(sized, "blog/topic/", images), sized)
        self.assertEqual(_responsive_html(markup, "blog/topic/", {}), markup)

    def test_both_rss_addresses_serve_the_full_feed(self):
        site, _ = built_site()
        feed = (site / "feed_rss.xml").read_bytes()
        self.assertEqual(feed, (site / "feed_rss_created.xml").read_bytes())
        items = ElementTree.fromstring(feed).findall("channel/item")
        self.assertTrue(items)
        for item in items:
            body = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
            self.assertTrue(body)
            self.assertNotIn("<!-- more -->", body)
