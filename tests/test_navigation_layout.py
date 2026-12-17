"""Check rendered navigation contracts shared by desktop and mobile."""

from collections import Counter
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unittest
from urllib.parse import urljoin

from site_fixture import asset_paths, built_site


class PageNavigation(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.menus = {}
        self.stack = []
        self.link = None
        self.ids = []
        self.toc_buttons = []
        self.drawer_toc_controls = []
        self.mobile_groups = []
        self.mobile_links = []
        self.desktop_links = []
        self.stylesheets = []
        self.group = None
        self.feed(source)

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        classes = attrs.get("class", "").split()
        if tag == "link" and attrs.get("rel") == "stylesheet":
            self.stylesheets.append(attrs["href"])
        if attrs.get("id"):
            self.ids.append(attrs["id"])
        if tag == "nav":
            kind = next((name for name in (
                "kb-site-navigation", "kb-navigation--mobile", "kb-navigation--desktop"
            ) if name in classes), None)
            self.stack.append({"kind": kind, "links": []})
        if tag == "a":
            self.link = None
            if self.stack:
                menu = self.stack[-1]
                mobile = any(frame["kind"] == "kb-navigation--mobile" for frame in self.stack)
                desktop = any(frame["kind"] == "kb-navigation--desktop" for frame in self.stack)
                root_link = menu["kind"] == "kb-site-navigation" or (
                    menu["kind"] in ("kb-navigation--mobile", "kb-navigation--desktop")
                    and "md-nav__link" in classes
                )
                if root_link or ((mobile or desktop) and "md-nav__link" in classes):
                    self.link = {"href": attrs["href"], "text": "", "classes": classes}
                    if root_link:
                        menu["links"].append(self.link)
                    if mobile:
                        self.mobile_links.append(self.link)
                    if desktop:
                        self.desktop_links.append(self.link)
        if tag == "label" and "kb-mobile-section-title" in classes:
            self.group = {"attrs": attrs, "text": "", "has_icon": False}
            self.mobile_groups.append(self.group)
        if tag == "svg":
            if self.group is not None:
                self.group["has_icon"] = True
            if self.link is not None:
                self.link["has_icon"] = True
        if tag == "button" and "md-sidebar-button" in classes:
            self.toc_buttons.append(attrs)
        if tag == "label" and attrs.get("for") == "__toc" and any(
            frame["kind"] in ("kb-navigation--mobile", "kb-navigation--desktop")
            for frame in self.stack
        ):
            self.drawer_toc_controls.append(attrs)

    def handle_data(self, data):
        if self.link is not None:
            self.link["text"] += data
        if self.group is not None:
            self.group["text"] += data

    def handle_endtag(self, tag):
        if tag == "a":
            self.link = None
        if tag == "label":
            self.group = None
        if tag == "nav":
            menu = self.stack.pop()
            if menu["kind"]:
                self.menus[menu["kind"]] = menu["links"]


class NavigationLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site, cls.config = built_site()

    def test_menus_use_header_labels_order_and_targets(self):
        sections = self.config.extra["site_navigation"]
        pages = [Path("index.html"), *[
            Path(section["url"]) / "index.html" for section in sections
        ]]
        pages += [next(path.relative_to(self.site) for path in self.site.glob(
            "blog/*/*/*/*/index.html"
        ))]
        expected = [(section["title"], urljoin(self.config.site_url, section["url"]))
                    for section in sections]
        for path in pages:
            with self.subTest(page=str(path)):
                source = (self.site / path).read_text()
                page = PageNavigation(source)
                base = urljoin(self.config.site_url, path.as_posix())
                header = [(link["text"].strip(), urljoin(base, link["href"]))
                          for link in page.menus["kb-site-navigation"]]
                self.assertEqual(header, expected)
                desktop = page.menus.get("kb-navigation--desktop")
                if "kb-sidebar--desktop-hidden" in source:
                    self.assertIsNone(desktop)
                else:
                    self.assertIsNotNone(desktop)
                    self.assertEqual(
                        [(link["text"].strip(), urljoin(base, link["href"])) for link in desktop],
                        expected,
                    )
                expandable = [section for section in sections
                              if not section.get("mobile_direct_link", False)]
                self.assertEqual([group["text"].strip() for group in page.mobile_groups],
                                 [section["title"] for section in expandable])
                direct = [(link["text"].strip(), urljoin(base, link["href"]))
                          for link in page.menus["kb-navigation--mobile"]]
                self.assertEqual(direct, [
                    (section["title"], urljoin(self.config.site_url, section["url"]))
                    for section in sections if section.get("mobile_direct_link", False)
                ])
                reachable = {urljoin(base, link["href"]) for link in page.mobile_links}
                self.assertTrue({url for _, url in expected}.issubset(reachable))
                self.assertFalse(page.drawer_toc_controls)
                navigation_ids = [identifier for identifier in page.ids if identifier.startswith("__")]
                self.assertEqual(len(navigation_ids), len(set(navigation_ids)))

    def test_mobile_sections_expand_or_link_directly_as_configured(self):
        page = PageNavigation((self.site / "index.html").read_text())
        sections = self.config.extra["site_navigation"]
        expandable = [section for section in sections
                      if not section.get("mobile_direct_link", False)]
        self.assertEqual(len(page.mobile_groups), len(expandable))
        for group in page.mobile_groups:
            self.assertFalse(group["has_icon"])
            self.assertNotIn("href", group["attrs"])
            self.assertTrue(group["attrs"]["for"].startswith("__mobile_nav_"))
            self.assertEqual(Counter(page.ids)[group["attrs"]["for"]], 1)
        direct = page.menus["kb-navigation--mobile"]
        self.assertEqual([link["text"].strip() for link in direct],
                         [section["title"] for section in sections
                          if section.get("mobile_direct_link", False)])
        for link in direct:
            self.assertFalse(link.get("has_icon"))

    def test_mobile_tree_reuses_the_published_desktop_links(self):
        home = (self.site / "index.html").read_text()
        name = re.search(r'data-mobile-tree="([^"]+)"', home)[1]
        fragments = json.loads((self.site / "assets" / name).read_text())
        placeholders = re.findall(r'data-mobile-branch="([^"]+)"', home)
        self.assertEqual(set(placeholders), set(fragments))
        self.assertNotIn("notes/Python/01-language/", home)
        self.assertLess(len(home.encode()), 70 * 1024)
        menu = PageNavigation('<nav class="kb-navigation--mobile">' + "".join(fragments.values()) + "</nav>")
        self.assertFalse(set(menu.ids) & set(PageNavigation(home).ids))
        self.assertEqual(len(menu.ids), len(set(menu.ids)))
        for link in menu.mobile_links:
            self.assertFalse(link["href"].startswith("/"))
        links = {urljoin(self.config.site_url, link["href"]) for link in menu.mobile_links}
        links.update(urljoin(self.config.site_url, link["href"]) for link in PageNavigation(home).mobile_links)
        overview = PageNavigation((self.site / "notes/overview/index.html").read_text())
        base = urljoin(self.config.site_url, "notes/overview/")
        desktop = {urljoin(base, link["href"]) for link in overview.desktop_links}
        notes = urljoin(self.config.site_url, "notes/")
        self.assertEqual({url for url in links if url.startswith(notes)},
                         {url for url in desktop if url.startswith(notes)})

    def test_mobile_direct_links_stay_active_across_their_section(self):
        history = PageNavigation(next(
            path.read_text() for path in self.site.glob("now/*/*/index.html")
        ))
        now = next(link for link in history.menus["kb-navigation--mobile"]
                   if link["text"].strip() == "Now")
        self.assertIn("md-nav__link--active", now["classes"])

    def test_article_toc_has_its_own_accessible_button(self):
        paths = [Path("notes/overview/index.html")]
        paths += [path.relative_to(self.site)
                  for path in self.site.glob("blog/*/*/*/*/index.html")
                  if 'data-md-component="toc"' in path.read_text()]
        for path in paths:
            with self.subTest(page=str(path)):
                page = PageNavigation((self.site / path).read_text())
                self.assertEqual(len(page.toc_buttons), 1)
                button = page.toc_buttons[0]
                self.assertEqual(button["type"], "button")
                self.assertEqual(button["aria-label"], "On this page")
                self.assertEqual(button["aria-expanded"], "false")
                self.assertEqual(Counter(page.ids)[button["aria-controls"]], 1)

    def test_pages_only_load_their_own_feature_styles(self):
        stylesheet_groups = {
            "index.html": {"home"},
            "blog/index.html": {"blog"},
            "blog/tags/index.html": {"blog"},
            "projects/index.html": {"projects"},
            "now/index.html": {"now"},
            "now/archive/index.html": {"now"},
            "about/author/index.html": {"author-skills", "bending-marquee", "hometown-globe"},
            "notes/overview/index.html": set(),
            "404.html": {"not-found"},
        }
        feature_styles = set().union(*stylesheet_groups.values())
        for path, expected in stylesheet_groups.items():
            with self.subTest(page=path):
                page = PageNavigation((self.site / path).read_text())
                self.assertEqual({Path(asset_paths(href)).stem for href in page.stylesheets} & feature_styles,
                                 expected)

    def test_only_the_error_template_outputs_a_404_page(self):
        error_page = (self.site / "404.html").read_text()
        self.assertIn('content="noindex"', error_page)
        self.assertIn('title="腾讯公益 404"', error_page)
        self.assertFalse((self.site / "404/index.html").exists())

    def test_pages_without_toc_have_no_floating_control(self):
        for path in ("index.html", "projects/index.html", "404.html"):
            with self.subTest(page=path):
                page = PageNavigation((self.site / path).read_text())
                self.assertFalse(page.toc_buttons)
