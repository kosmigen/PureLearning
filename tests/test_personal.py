"""Check personal navigation, shelf counts and optional public records."""

from html import unescape
from decimal import Decimal
import json
from pathlib import Path
import re
import unittest

from jinja2 import Environment, FileSystemLoader
from mkdocs.exceptions import ConfigurationError

from hooks.personal import _finance, _movies
from site_fixture import asset_paths, built_site


class PersonalPagesTest(unittest.TestCase):
    def test_sections(self):
        site, _ = built_site()
        about = site / "about"
        author = (about / "author/index.html").read_text()
        self.assertNotIn('href="../footprints/"', author)
        self.assertFalse((about / "footprints/index.html").exists())
        for section in ("reading", "movies", "finance"):
            self.assertIn(f'href="../{section}/"', author)
            page = asset_paths((about / section / "index.html").read_text())
            self.assertIn("assets/stylesheets/personal.css", page)
            self.assertEqual("assets/funds.css" in page, section == "finance")
            self.assertNotIn("示例基金 A", page)
            self.assertIn(f'data-collection="{section}"', page)
            self.assertNotIn('id="footer-recent"', page)
            article = page.split('<article ', 1)[1].split('</article>', 1)[0]
            self.assertNotIn('/blog/', article)
            self.assertNotIn('data-bookshelf=', article)
        self.assertIn('id="footer-recent"', author)
        reading = (about / "reading/index.html").read_text()
        data = json.loads(unescape(re.search(r'data-records="([^"]+)"', reading)[1]))
        self.assertTrue(data)
        self.assertIn(f"共读过 {len(data)} 本书", reading)
        for year in {item["year"] for item in data}:
            self.assertEqual(reading.count(f'id="{year}"'), 1)

    def render(self, section, data):
        root = Path(__file__).resolve().parents[1] / "overrides"
        env = Environment(loader=FileSystemLoader(root))
        return env.get_template("partials/personal.html").render(section=section, records=data)

    def test_finance(self):
        empty = self.render("finance", _finance({}))
        self.assertNotIn("总资产", empty)
        self.assertNotIn("持仓", empty)
        plan = self.render("finance", _finance({"monthly": 1000}))
        self.assertIn("每月计划投入 ¥1,000.00", plan)
        self.assertNotIn("总资产", plan)
        rows = [
            {"date": "2026-02-01", "total": 1000.01},
            {"date": "2026-02-05", "total": 1010.1},
            {"date": "2026-02-02", "total": 999.99},
        ]
        data = {"balances": rows, "holdings": [{"name": "测试", "code": "000012", "value": 42}]}
        html = self.render("finance", _finance(data))
        self.assertIn("000012", html)
        self.assertIn("¥42.00", html)
        self.assertIn("¥1,010.10", html)
        self.assertIn("<table>", html)
        self.assertIn("+10.11", html)
        self.assertIn("-0.02", html)
        self.assertLess(html.index("2026-02-05"), html.index("2026-02-02"))
        with self.assertRaises(ConfigurationError):
            _finance({"balances": [rows[0], rows[0]]})
        with self.assertRaises(ConfigurationError):
            _finance({"balances": [{"date": "2026-02-01", "total": 1.234}]})

    def test_optional_rating(self):
        movie = dict(title="测试", kind="电影", date="2026-03-04", post="../blog/posts/example.md")
        self.assertNotIn("post", _movies({"movies": [movie]})[0])
        self.assertNotIn("/ 10", self.render("movies", _movies({"movies": [movie]})))
        for score in (0, 8.5, 10):
            html = self.render("movies", _movies({"movies": [dict(movie, rating=score)]}))
            self.assertIn(f"{score} / 10", html)
        with self.assertRaises(ConfigurationError):
            _movies({"movies": [dict(movie, rating=11)]})

    def test_portfolio(self):
        data = _finance({"as_of": "2026-12-14", "holdings": [
            dict(name="甲", code="000123", shares=100, nav=1.23455, cost=120),
            dict(name="乙", value=76.54, cost=80, shares=100, nav=0.75),
        ]})
        first, second = data["holdings"]
        self.assertEqual(first["value"], Decimal("123.46"))
        self.assertEqual(second["value"], Decimal("76.54"))
        self.assertEqual(first["rate"], Decimal("2.88"))
        self.assertEqual(second["rate"], Decimal("-4.33"))
        self.assertEqual(first["weight"], Decimal("61.73"))
        self.assertEqual(data["funds_total"], Decimal("200.00"))
        self.assertEqual(data["funds_profit"], 0)
        self.assertIn("000123", self.render("finance", data))

    def test_partial_portfolio_and_validation(self):
        data = _finance({"holdings": [dict(name="甲", value=42, cost=0), dict(name="乙")]})
        self.assertIsNone(data["funds_total"])
        self.assertIsNone(data["funds_profit"])
        self.assertNotIn("weight", data["holdings"][0])
        self.assertNotIn("rate", data["holdings"][0])
        self.assertIn("乙", self.render("finance", data))
        zero = _finance({"holdings": [dict(name="甲", value=0)]})
        self.assertNotIn("weight", zero["holdings"][0])
        for invalid in (dict(nav=-1), dict(shares=True), dict(code=123),
                        dict(cost=1.234), dict(nav_date="2026-02-30")):
            with self.subTest(invalid=invalid), self.assertRaises(ConfigurationError):
                _finance({"holdings": [dict(name="测试", **invalid)]})
