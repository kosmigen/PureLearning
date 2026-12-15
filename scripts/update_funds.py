"""Refresh public NAV data. No trading credentials, portfolio values or remote JS execution."""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
import json
from math import isfinite
from pathlib import Path
import re
import sys
from time import sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import yaml

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data/funds.json"
CHINA = timezone(timedelta(hours=8))
ORIGIN = "https://fund.eastmoney.com"


def download(path):
    request = Request(ORIGIN + path, headers={"Referer": ORIGIN + "/", "User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=7) as response:
                return response.read(16_000_000).decode("utf-8-sig")
        except (OSError, HTTPException) as error:
            if isinstance(error, HTTPError):
                error.close()
                if error.code not in (408, 429, 500, 502, 503, 504):
                    raise
            if attempt == 2:
                raise
            sleep(2 ** attempt)


def check_age(code, record, today):
    latest = date.fromisoformat(max(record["prices"]))
    if latest > today:
        raise ValueError("净值日期晚于今天")
    # Calendar days, not an assertion of missing trading sessions.
    if (today - latest).days > 10:
        print(f"::warning::{code} 最新净值为 {latest}，超过 10 天未更新，请核对休市及披露时间。")


def variable(text, key):
    match = re.search(r"\bvar\s+" + re.escape(key) + r"\s*=\s*", text)
    if not match:
        raise ValueError(f"缺少 {key}")
    return json.JSONDecoder().raw_decode(text, match.end())[0]


def update(code, source, previous, kind, anchor=None, *, plan=False):
    if variable(source, "fS_code") != code:
        raise ValueError("代码不匹配")
    name = variable(source, "fS_name")
    prices = {}
    for point in variable(source, "Data_netWorthTrend"):
        day = datetime.fromtimestamp(point["x"] / 1000, CHINA).date().isoformat()
        nav = point["y"]
        if type(nav) not in (int, float) or not isfinite(nav) or nav <= 0:
            raise ValueError("单位净值异常")
        prices[day] = nav
    if not prices or max(prices) < max(previous.get("prices", {}), default=""):
        raise ValueError("净值为空或数据源回退")
    prices = dict(sorted({**previous.get("prices", {}), **prices}.items()))
    start = str(anchor or previous.get("start") or max(prices))
    # Keep the full starting year for the separate recurring-investment backtest.
    cutoff = start[:4] + "-01-01" if plan else start
    days = [d for d in prices if d < cutoff][-90:] + [d for d in prices if d >= cutoff]
    return dict(name=name, type=kind or previous.get("type", ""), start=start,
                prices={d: prices[d] for d in days})


def needs_refresh(codes, records, now):
    """A push can catch up missing quotes. Only the provider decides actual NAV dates."""
    if set(codes) != set(records):
        return True
    day = now.date()
    if now.hour < 20:
        day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    # QDII disclosures can trail domestic funds. Scheduled checks always query all codes.
    previous = day - timedelta(days=3 if day.weekday() == 0 else 1)
    for record in records.values():
        target = previous if "QDII" in record.get("name", "").upper() else day
        if max(record.get("prices", {}), default="") < target.isoformat():
            return True
    return False


def main(*, if_stale=False):
    meta = yaml.safe_load((ROOT / "docs/about/finance.md").read_text().split("---", 2)[1])
    rows = meta.get("holdings", []) + meta.get("investments", [])
    plans = {row.get("code") for row in meta.get("investments", [])}
    codes = {row["code"]: row.get("as_of", meta.get("as_of")) for row in rows
             if "code" in row and "cost" in row and "value" in row}
    if any(not isinstance(c, str) or not re.fullmatch("[0-9]{6}", c) for c in codes):
        raise ValueError("基金代码需要六位数字字符串")
    old = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    if if_stale and not needs_refresh(codes, old, datetime.now(CHINA)):
        print("已有近期净值，跳过本次推送补查。")
        return
    fresh = {}
    kinds = {}
    if codes:
        try:
            kinds = {item[0]: item[3] for item in variable(download("/js/fundcode_search.js"), "r")}
        except (OSError, HTTPException, ValueError, IndexError, TypeError) as error:
            print(f"基金分类暂不可用，沿用已有分类 ({error})", file=sys.stderr)
    failures = []
    for code, anchor in codes.items():
        try:
            record = update(code, download(f"/pingzhongdata/{code}.js"),
                            old.get(code, {}), kinds.get(code), anchor, plan=code in plans)
            check_age(code, record, datetime.now(CHINA).date())
            fresh[code] = record
            print(code, max(record["prices"]))
        except (OSError, HTTPException, ValueError, KeyError, TypeError, OverflowError) as error:
            failures.append(code)
            print(f"{code} 沿用上次数据 ({error})", file=sys.stderr)
            if code in old:
                fresh[code] = old[code]
    CACHE.parent.mkdir(exist_ok=True)
    temporary = CACHE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(fresh, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    temporary.replace(CACHE)
    dates = Counter(max(record["prices"]) for record in fresh.values())
    print("最新净值日分布", ", ".join(f"{day} ({n} 只)" for day, n in sorted(dates.items())))
    if failures:
        sys.exit("未更新 " + ", ".join(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--if-stale", action="store_true", help="仅在推送时检查是否需要补抓净值")
    main(if_stale=parser.parse_args().if_stale)
