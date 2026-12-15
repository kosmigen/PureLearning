"""Fund accounting and quote ingestion without network or brokerage access."""
from datetime import date, datetime
from decimal import Decimal
import json
import unittest

from mkdocs.exceptions import ConfigurationError

from hooks.personal import _finance
from scripts.update_funds import CHINA, needs_refresh, update


def source(points):
    return ('var fS_code = "000001"; var fS_name = "测试"; var Data_netWorthTrend = '
            + json.dumps([dict(x=x, y=y) for x, y in points]) + ';')


class QuotesTest(unittest.TestCase):
    def test_push_catches_missed_monday_without_requiring_monday_qdii(self):
        records = {
            "000001": dict(name="指数", prices={"2026-12-11": 1}),
            "000002": dict(name="指数(QDII)", prices={"2026-12-10": 2}),
        }
        codes = list(records)
        for day in (12, 13, 14):
            self.assertFalse(needs_refresh(codes, records, datetime(2026, 12, day, 10, tzinfo=CHINA)))
        self.assertTrue(needs_refresh(codes, records, datetime(2026, 12, 14, 22, tzinfo=CHINA)))
        morning = datetime(2026, 12, 15, 8, tzinfo=CHINA)
        self.assertTrue(needs_refresh(codes, records, morning))
        records["000001"]["prices"]["2026-12-14"] = 1.1
        self.assertTrue(needs_refresh(codes, records, morning))
        records["000002"]["prices"]["2026-12-11"] = 2.2
        self.assertFalse(needs_refresh(codes, records, morning))
        self.assertTrue(needs_refresh([*codes, "000003"], records, morning))

    def test_shanghai_dates_and_stable_anchor(self):
        first = update("000001", source([(1704038400000, 2)]), {}, "指数型")
        self.assertEqual(first["start"], "2024-01-01")
        feed = source([(1704124800000, 2.1)])
        second = update("000001", feed, first, None)
        self.assertEqual(second["start"], first["start"])
        self.assertEqual(second["prices"], {"2024-01-01": 2, "2024-01-02": 2.1})
        self.assertEqual(update("000001", feed, second, None), second)
        with self.assertRaises(ValueError):
            update("000001", source([(1704038400000, 2)]), second, None)

    def test_malformed_source(self):
        for feed in [source([]), source([(1704038400000, -1)]),
                     source([(1704038400000, 1)]).replace('000001', '000002'),
                     'var fS_code = alert(1);']:
            with self.subTest(feed=feed), self.assertRaises(ValueError):
                update("000001", feed, {}, None)


class FundAccountingTest(unittest.TestCase):
    holding = dict(code="000001", value=100, cost=90)
    plan = dict(code="000002", value=50, cost=55, daily=10)
    quotes = {
        "000001": dict(name="甲", start="2026-12-04", prices={
            "2026-12-03": 1.9, "2026-12-04": 2, "2026-12-07": 2.1, "2026-12-08": 2.2,
        }),
        "000002": dict(name="乙", start="2026-12-04", prices={
            "2026-12-04": 1, "2026-12-07": 1.1, "2026-12-09": 1.21,
        }),
    }

    def test_history_and_staggered_disclosures(self):
        data = _finance(dict(holdings=[self.holding], investments=[self.plan]), self.quotes)
        self.assertEqual(data["holdings"][0]["shares"], 50)
        self.assertEqual(data["investments"][0]["cost"], 75)
        self.assertEqual(data["payments"], [(date(2026, 12, 7), 10), (date(2026, 12, 9), 10)])
        self.assertEqual([r["total"] for r in data["history"]], [150, 170, 175, Decimal("191.50")])
        self.assertEqual([r["change"] for r in data["history"]], [None, 10, 5, Decimal("6.50")])
        self.assertEqual(data["funds_profit"], Decimal("26.50"))
        self.assertEqual(data["plan_history"][-1]["total"], Decimal("81.50"))

    def test_later_entry_and_exact_shares(self):
        exact = dict(self.holding, as_of="2026-12-07", value=105, shares=50)
        data = _finance(dict(holdings=[exact], investments=[self.plan]), self.quotes)
        self.assertEqual(data["history"][0]["date"], date(2026, 12, 7))
        self.assertFalse(data["holdings"][0]["estimated"])
        self.assertEqual(data["holdings"][0]["value"], 110)

    def test_named_plan_without_code_keeps_its_recorded_value(self):
        manual = dict(name="标普 500", cost=70, value=69.14, daily=20, as_of="2026-12-04")
        data = _finance(dict(investments=[self.plan, manual]), self.quotes)
        self.assertTrue(data["investments"][1]["manual"])
        self.assertEqual(data["funds_total"], Decimal("150.64"))
        self.assertEqual(data["history"][-1]["total"], data["funds_total"])
        self.assertEqual(sum(x for _, x in data["payments"]), 20)
        self.assertEqual(data["history"][-1]["change"], Decimal("6.50"))
        del manual["as_of"]
        with self.assertRaises(ConfigurationError):
            _finance(dict(investments=[manual]), self.quotes)

    def test_first_day_charts_do_not_add_transactions(self):
        quotes = {code: dict(q, start=max(q["prices"])) for code, q in self.quotes.items()}
        data = _finance(dict(holdings=[self.holding], investments=[self.plan]), quotes)
        self.assertEqual(len(data["history"]), 1)
        self.assertEqual(len(data["plan_history"]), 1)
        self.assertEqual(data["payments"], [])
        self.assertEqual(data["funds_total"], 150)
        self.assertEqual(data["funds_profit"], 5)
        self.assertEqual(len(data["replay"]), 4)
        self.assertEqual(data["replay"][-1]["total"], data["funds_total"])
        self.assertEqual(data["replay"][0]["total"], Decimal("132.23"))
        self.assertEqual([r["cost"] for r in data["backtest"]], [10, 20, 30])
        self.assertEqual(data["backtest"][-1]["total"], Decimal("33.10"))

    def test_backtest_skips_missing_nav_and_excludes_previous_year(self):
        plans = [dict(self.holding, daily=5), self.plan]
        quotes = {k: dict(v, prices={"2025-12-31": 1, **v["prices"]}) for k,v in self.quotes.items()}
        data = _finance(dict(investments=plans), quotes)
        self.assertEqual([r["paid"] for r in data["backtest"]], [5, 15, 15, 5, 10])
        self.assertEqual(data["backtest"][0]["date"], "2026-12-03")
        self.assertEqual(data["backtest"][-1]["cost"], 50)
        self.assertEqual(_finance(dict(investments=[self.plan]), {})["backtest"], [])

    def test_pending_and_invalid_positions(self):
        data = _finance(dict(holdings=[self.holding]), {})
        self.assertEqual(data["funds_total"], 100)
        self.assertTrue(data["holdings"][0]["pending"])
        self.assertEqual(data["history"], [])
        for meta in [dict(holdings=[self.holding], investments=[dict(self.holding, daily=2)]),
                     dict(holdings=[dict(self.holding, shares=400)]),
                     dict(holdings=[dict(self.holding, code="abc123")]),
                     dict(investments=[dict(self.plan, daily=0)]),
                     dict(investments=[self.holding])]:
            with self.subTest(meta=meta), self.assertRaises(ConfigurationError):
                _finance(meta, self.quotes)
