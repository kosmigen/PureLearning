"""Build the personal sections before indexing, using only their Markdown sources."""

from datetime import date
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP
from html import unescape
import json
import re
from urllib.parse import urljoin, urlsplit

from mkdocs.exceptions import ConfigurationError
from mkdocs.plugins import event_priority
from mkdocs.utils import get_relative_url


def _records(meta, key, *required):
    rows = meta.get(key, [])
    if not isinstance(rows, list):
        raise ConfigurationError(f"{key} 必须是列表")
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or any(
            not isinstance(row.get(k), str) or not row[k].strip() for k in required
        ):
            raise ConfigurationError(f"{key} 第 {i} 项需要文本字段 {', '.join(required)}")
    return [row.copy() for row in rows]


def _dated(rows):
    for row in rows:
        try:
            row["date"] = date.fromisoformat(str(row.get("date")))
        except ValueError as error:
            raise ConfigurationError("日期请按 YYYY-MM-DD 填写") from error
    return sorted(rows, key=lambda row: row["date"], reverse=True)


def _number(row, key, places=2):
    value = row.get(key)
    if type(value) not in (int, float):
        raise ConfigurationError(f"{key} 需要填写数字")
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -places:
        raise ConfigurationError(f"{key} 需要非负数字，最多 {places} 位小数")
    return amount


def _optional_date(row, key):
    if key not in row:
        return None
    try:
        return date.fromisoformat(str(row[key]))
    except ValueError as error:
        raise ConfigurationError(f"{key} 请按 YYYY-MM-DD 填写") from error


def _percentage(part, total):
    return (100 * part / total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _holding(row):
    fund = _select(row, "name", "code", "type")
    if "code" in fund and not isinstance(fund["code"], str):
        raise ConfigurationError("基金代码请加引号，保留前导零")
    if "type" in fund and not isinstance(fund["type"], str):
        raise ConfigurationError("基金类型 type 请填写文本")
    for key in ("nav", "shares", "cost", "value"):
        if key in row:
            fund[key] = _number(row, key, 6 if key in ("nav", "shares") else 2)
    if "nav_date" in row:
        fund["nav_date"] = _optional_date(row, "nav_date")
    if "value" not in fund and "shares" in fund and "nav" in fund:
        fund["value"] = (fund["shares"] * fund["nav"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if "value" in fund and "cost" in fund:
        fund["profit"] = fund["value"] - fund["cost"]
        if fund["cost"]:
            fund["rate"] = _percentage(fund["profit"], fund["cost"])
    return fund


def _money(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _track(row, group, quotes, as_of):
    """Return display fields and a dated ledger. Pre-entry prices are chart data only."""
    plan = group == "investments"
    code = row.get("code")
    if code is not None and (not isinstance(code, str) or not re.fullmatch("[0-9]{6}", code)):
        raise ConfigurationError('基金代码需要六位数字并加引号，例如 "022334"')
    # A named plan can record a manual snapshot until its share class is known.
    manual = plan and code is None and isinstance(row.get("name"), str) and row["name"].strip()
    if not (code or manual) or "cost" not in row or "value" not in row:
        if plan or not isinstance(row.get("name"), str) or not row["name"].strip():
            raise ConfigurationError(f"{group} 需要 code、cost 和 value")
        return _holding(row), {}
    quote = quotes.get(code, {})
    fund = _holding(row)
    fund["name"] = quote.get("name") or row.get("name") or f"基金 {code}"
    fund["type"] = quote.get("type") or row.get("type", "")
    if plan:
        fund["daily"] = _number(row, "daily")
        if fund["daily"] <= 0:
            raise ConfigurationError("daily 需要大于零")
    start = _optional_date(row, "as_of") or as_of or _optional_date(quote, "start")
    if manual:
        if not start:
            raise ConfigurationError("无基金代码的定投需要填写手动记录日期 as_of")
        fund.update(manual=True, start=start)
        return fund, {start: (fund["value"], fund["cost"], 0)}
    prices = {date.fromisoformat(d): Decimal(str(v)) for d, v in sorted(quote.get("prices", {}).items())}
    if not prices or not start or start not in prices:
        fund["pending"] = True
        return fund, {}
    shares = fund.get("shares", fund["value"] / prices[start])
    if abs(_money(shares * prices[start]) - fund["value"]) > Decimal("0.01"):
        raise ConfigurationError(f"{code} 的份额和录入市值不匹配，请核对 as_of 或移除 shares")
    cost = fund["cost"]
    ledger = {}
    for day, nav in prices.items():
        if day < start:
            continue
        payment = fund["daily"] if plan and day > start else Decimal(0)
        shares += payment / nav
        cost += payment
        ledger[day] = (_money(shares * nav), cost, payment)
    last = max(ledger)
    value, cost, _ = ledger[last]
    fund.update(nav=prices[last], nav_date=last, shares=shares.quantize(Decimal("0.000001")),
                cost=cost, value=value, profit=value - cost, start=start,
                estimated=plan or "shares" not in row,
                trend=list(prices.items())[-90:])
    if cost:
        fund["rate"] = _percentage(value - cost, cost)
    if len(prices) > 1:
        prev = list(prices.values())[-2]
        fund["nav_change"] = _percentage(prices[last] - prev, prev)
    return fund, ledger


def _history(ledgers):
    # Use the last disclosed NAV on staggered publication days. No invented
    # zeroes before the final position's starting snapshot.
    if not ledgers or not all(ledgers):
        return []
    current = {}
    rows = []
    for day in sorted(set().union(*ledgers)):
        payment = 0
        for i, ledger in enumerate(ledgers):
            if day in ledger:
                value, cost, paid = ledger[day]
                current[i] = (value, cost)
                payment += paid
        if len(current) == len(ledgers):
            total = sum(v for v, c in current.values())
            cost = sum(c for v, c in current.values())
            change = total - rows[-1]["total"] - payment if rows else None
            rows.append(dict(date=day, total=total, cost=cost, change=change))
    return rows


def _replay(funds):
    """Revalue today's positions at older NAVs without adding synthetic ledger entries."""
    if not funds or any(not f.get("trend") for f in funds):
        return []
    positions = []
    for f in funds:
        positions.append({day: (_money(f["value"] * nav / f["nav"]), 0, 0)
                          for day, nav in f["trend"]})
    return [dict(date=r["date"], total=r["total"]) for r in _history(positions)][-90:]


def _backtest(plans, quotes):
    """Simulate each daily plan from zero for the current NAV year, separately from holdings."""
    if not plans or any(not f.get("trend") for f in plans):
        return []
    prices = {f["code"]: quotes[f["code"]]["prices"] for f in plans}
    last = max(f["nav_date"] for f in plans)
    start = max(f"{last.year}-01-01", *(min(series) for series in prices.values()))
    dates = sorted({d for series in prices.values() for d in series if d >= start})
    shares = {code: Decimal(0) for code in prices}
    values = {}
    cost = Decimal(0)
    rows = []
    for day in dates:
        paid = Decimal(0)
        for fund in plans:
            code = fund["code"]
            if day not in prices[code]:
                continue
            nav = Decimal(str(prices[code][day]))
            paid += fund["daily"]
            shares[code] += fund["daily"] / nav
            values[code] = _money(shares[code] * nav)
        cost += paid
        rows.append(dict(date=day, paid=paid, cost=cost, total=sum(values.values())))
    return rows


def _finance(meta, quotes=None):
    if quotes is None:
        path = Path(__file__).resolve().parents[1] / "data/funds.json"
        quotes = json.loads(path.read_text()) if path.exists() else {}
    as_of = _optional_date(meta, "as_of")
    groups = {"holdings": [], "investments": []}
    ledgers, plans, payments, codes = [], [], {}, set()
    for group, entries in groups.items():
        for row in _records(meta, group):
            fund, ledger = _track(row, group, quotes, as_of)
            code = fund.get("code")
            if code and code in codes:
                raise ConfigurationError(f"{code} 重复，请合并持仓，定投本金中包含已有份额")
            codes.add(code)
            entries.append(fund)
            ledgers.append(ledger)
            if group == "investments":
                plans.append(ledger)
                for day, (_, _, payment) in ledger.items():
                    if payment:
                        payments[day] = payments.get(day, 0) + payment
    holdings = groups["holdings"] + groups["investments"]
    # A partially disclosed portfolio has no reliable total or weights.
    total = profit = None
    if holdings and all("value" in fund for fund in holdings):
        total = sum(fund["value"] for fund in holdings)
        if total:
            for fund in holdings:
                fund["weight"] = _percentage(fund["value"], total)
        if all("profit" in fund for fund in holdings):
            profit = sum(fund["profit"] for fund in holdings)

    balances = _dated(_records(meta, "balances"))
    for entry in balances:
        entry["total"] = _number(entry, "total")
    for current, previous in zip(balances, balances[1:]):
        if current["date"] == previous["date"]:
            raise ConfigurationError(f"资产记录日期重复 {current['date']}")
        current["change"] = current["total"] - previous["total"]
    targets = meta.get("targets", [])
    if not isinstance(targets, list) or not all(isinstance(t, str) for t in targets):
        raise ConfigurationError("targets 必须是文本列表")
    return dict(
        monthly=_number(meta, "monthly") if "monthly" in meta else None,
        targets=targets,
        as_of=as_of, **groups, history=_history(ledgers),
        plan_history=_history(plans), payments=sorted(payments.items()),
        replay=_replay(holdings), backtest=_backtest(groups["investments"], quotes),
        funds_total=total,
        funds_profit=profit,
        balances=[_select(row, "date", "total", "change") for row in balances],
    )


def _select(row, *keys):
    return {key: row[key] for key in keys if key in row}


def _movies(meta):
    movies = _dated(_records(meta, "movies", "title", "kind"))
    for movie in movies:
        if "note" in movie and not isinstance(movie["note"], str):
            raise ConfigurationError("观影短评请填写文本或省略 note")
        score = movie.get("rating")
        if score is not None and (type(score) not in (int, float) or not 0 <= score <= 10):
            raise ConfigurationError(f"{movie['title']} 的评分应为 0 到 10 之间的数字")
    return [_select(m, "title", "kind", "date", "cover", "rating", "note") for m in movies]


def _books(html):
    # Read the validated bookshelf output, keeping the same data source as ordinary shelves.
    books = []
    year = None
    seen = set()
    for match in re.finditer(
        r'<h2 id="[^"]+">(\d{4})\s*年|<div class="kb-bookshelf" data-bookshelf="([^"]+)">',
        html,
    ):
        label, items = match.groups()
        if label:
            if label in seen:
                raise ConfigurationError(f"书架年份重复 {label}")
            seen.add(label)
            year = label
        elif year:
            books.extend(dict(book, year=year) for book in json.loads(unescape(items)))
        else:
            raise ConfigurationError("书架前请写二级标题，如 ## 2026 年")
    return books


def _picture(source, page):
    if not source:
        return ""
    if not isinstance(source, str) or urlsplit(source).scheme not in ("", "http", "https"):
        raise ConfigurationError("图片需要使用站内路径或 HTTP(S) 地址")
    if urlsplit(source).netloc:
        return source
    path = urljoin(page.file.src_uri, source) if source.startswith(".") else source
    return get_relative_url(path, page.url)


_SECTIONS = {
    "about/reading.md": ("reading", _books),
    "about/movies.md": ("movies", _movies),
    "about/finance.md": ("finance", _finance),
}


@event_priority(50)
def on_page_content(html, *, page, config, files):
    section = _SECTIONS.get(page.file.src_uri)
    if not section:
        return
    name, prepare = section
    page.meta["personal_section"] = name
    records = prepare(html if name == "reading" else page.meta)
    if name != "finance":
        for row in records:
            row["image"] = _picture(row.pop("cover", None), page)
    template = config.theme.get_env().get_template("partials/personal.html")
    return template.render(
        section=name, title=page.title, description=page.meta.get("description", ""),
        records=records,
        payload=json.dumps(records, ensure_ascii=False, default=str),
    )
