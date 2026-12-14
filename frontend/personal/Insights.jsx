import { useState } from 'react';
import {
  Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ResponsiveContainer,
  Tooltip, Treemap, XAxis, YAxis,
} from 'recharts';
import { money, percent, signed } from './FundCharts.jsx';

const total = (rows, key) => rows.reduce((n, f) => n + Number(f[key]), 0);
const order = (a, b) => b.value - a.value;
const pct = value => signed(value, percent);

function shortName(name) {
  const label = name.replace(/[(（]QDII[)）]|人民币/g, '');
  return label.length > 9 ? label.slice(0, 7) + '…' + label.slice(-1) : label;
}

function tileLabel(name, width) {
  const clean = name
    .replace(/[(（]QDII[)）]|人民币|发起式/g, '')
    .replace(/ETF联接/g, 'ETF');
  const max = width > 130 ? 9 : width > 96 ? 7 : 5;
  return clean.length > max ? clean.slice(0, max - 1) + '…' : clean;
}

const tooltip = {
  background: 'var(--color-paper)',
  border: '1px solid var(--color-rule-strong)',
  borderRadius: '2px',
  boxShadow: '0 8px 24px -12px rgba(0, 0, 0, 0.22)',
  fontSize: '0.7rem',
  padding: '0.45rem 0.65rem',
};
const tone = n => n > 0 ? 'positive' : n < 0 ? 'negative' : '';

function Gauge({ title, value }) {
  const arc = 'M6 54a48 48 0 0 1 96 0';
  return <div className="fund-gauge">
    <small>{title}</small>
    <svg viewBox="0 0 108 60" fill="none" strokeWidth="3" strokeLinecap="round" aria-hidden="true">
      <path d={arc} stroke="var(--color-rule)"/>
      <path d={arc} stroke="var(--fund-series)" pathLength="100" strokeDasharray={value + ' 100'}/>
    </svg>
    <b className="kc-mono">{percent(value)}</b>
  </div>;
}

function Tile({ x, y, width, height, fund, open, daily }) {
  if (!fund) return null;
  const rate = daily ? fund.nav_change : fund.rate;
  const label = fund.name + ' · ' + money(fund.value) + (rate != null ? ' · ' + pct(rate) : '');
  const opacity = Math.min(0.36, 0.12 + Math.abs(Number(rate || 0)) / (daily ? 11 : 62));
  const showName = width > 78 && height > 44;
  const showCode = !showName && width > 52 && height > 34;
  return <g className={'fund-tile ' + tone(rate)} role="button" tabIndex={0} aria-label={label}
    onClick={() => open(fund)} onKeyDown={e => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(fund); }
    }}>
    <title>{label}</title>
    <rect x={x + 1.5} y={y + 1.5} width={Math.max(0, width - 3)} height={Math.max(0, height - 3)} rx="2"
      fill="currentColor" fillOpacity={opacity} stroke="var(--color-paper)" strokeWidth="1.5"/>
    {(showName || showCode) && <text x={x + width / 2} y={y + height / 2 - 3} textAnchor="middle" fill="var(--color-ink)">
      {showName ? tileLabel(fund.name, width) : fund.code}
      <tspan x={x + width / 2} dy="15" className="fund-tile-rate">
        {rate == null ? '—' : pct(rate)}
      </tspan>
    </text>}
  </g>;
}

export function Allocation({ funds, open }) {
  const [daily, setDaily] = useState(false);
  const rows = funds.filter(f => f.value > 0).sort(order);
  const sum = total(rows, 'value');
  const groups = new Map();
  for (const f of rows) {
    const type = f.type || '其他';
    groups.set(type, (groups.get(type) || 0) + Number(f.value));
  }
  const weight = list => total(list, 'value') * 100 / sum;
  return <section className="fund-section">
    <h2>持仓配置<small className="kc-mono">{money(sum)}</small></h2>
    <div className="fund-gauges">
      <Gauge title="普通持仓" value={weight(rows.filter(f => !f.daily))}/>
      <Gauge title="定投" value={weight(rows.filter(f => f.daily))}/>
      <Gauge title="前五大持仓" value={weight(rows.slice(0, 5))}/>
    </div>
    <div className="fund-breakdown">
      <section className="fund-block">
        <h3>
          <span>市值分布</span>
          <div className="fund-range">
            {['持有收益率', '净值涨跌'].map((v, i) =>
              <button key={v} type="button" aria-pressed={daily === !!i} onClick={() => setDaily(!!i)}>{v}</button>)}
          </div>
        </h3>
        <div className="fund-treemap">
          <ResponsiveContainer width="100%" height={320}>
            <Treemap data={rows.map(fund => ({ fund, size: +fund.value }))} dataKey="size" isAnimationActive={false}
              content={<Tile open={open} daily={daily}/>}/>
          </ResponsiveContainer>
        </div>
      </section>
      <section className="fund-block">
        <h3><span>基金类型</span></h3>
        <div className="fund-bars">
          {[...groups].sort((a, b) => b[1] - a[1]).map(([type, value]) =>
            <div className="fund-top" key={type}>
              <span>{type}</span>
              <small className="kc-mono">{percent(100 * value / sum)}</small>
              <span className="fund-track"><span style={{ width: percent(100 * value / sum) }}/></span>
            </div>)}
        </div>
      </section>
    </div>
  </section>;
}

// Compare NAV movement on shared publication dates, independent of deposits.
export function Performance({ funds }) {
  const choices = funds.filter(f => f.trend?.length > 1).sort(order);
  const [first, setFirst] = useState(0);
  const [second, setSecond] = useState(choices.length > 1 ? 1 : -1);
  const [days, setDays] = useState(0);
  const a = choices[first], b = choices[second];
  const other = new Map(b?.trend);
  const common = a.trend.filter(([date]) => !b || other.has(date));
  const end = Date.parse(common.at(-1)?.[0]);
  const range = common.filter(([d]) => !days || end - Date.parse(d) <= days * 86400000);
  const rows = range.map(([date, v]) => ({
    date,
    a: 100 * (v / range[0][1] - 1),
    b: b ? 100 * (other.get(date) / other.get(range[0][0]) - 1) : null,
  }));
  const last = rows.at(-1);
  return <section className="fund-section">
    <h2>
      <span>净值涨幅</span>
      <div className="fund-range">
        {[7, 30, 90, 0].map(n =>
          <button key={n} type="button" aria-pressed={days === n} onClick={() => setDays(n)}>
            {n ? n + '天' : '全部'}
          </button>)}
      </div>
    </h2>
    <div className="fund-compare">
      {[a, b].map((f, i) => <div key={i} className="fund-compare-item">
        <i className={i ? 'fund-swatch fund-swatch--alt' : 'fund-swatch'} aria-hidden="true"/>
        <select aria-label={i ? '对比基金' : '基准基金'} value={i ? second : first}
          onChange={e => (i ? setSecond : setFirst)(Number(e.target.value))}>
          {i === 1 && <option value={-1}>不对比</option>}
          {choices.map((item, index) =>
            <option value={index} key={index} disabled={index === (i ? first : second)}>{item.name}</option>)}
        </select>
        {last && f && <b className={'kc-mono ' + tone(i ? last.b : last.a)}>{pct(i ? last.b : last.a)}</b>}
      </div>)}
    </div>
    {rows.length < 2 ? <small>共同净值日期不足</small> : <section className="fund-chart fund-block">
      <small className="kc-mono">{rows[0].date.replaceAll('-', '.')} — {last.date.replaceAll('-', '.')}</small>
      <ResponsiveContainer width="100%" height={330}>
        <LineChart data={rows} margin={{ top: 18, right: 24, bottom: 8, left: 0 }}>
          <CartesianGrid vertical={false} stroke="var(--color-rule)" strokeDasharray="2 4"/>
          <XAxis dataKey="date" tickLine={false} axisLine={false} tickMargin={10}
            tickFormatter={d => d.slice(5).replace('-', '.')} minTickGap={34}
            tick={{ fill: 'var(--color-muted)', fontSize: 10, fontFamily: 'var(--font-display)' }}/>
          <YAxis tickLine={false} axisLine={false} tickFormatter={v => v + '%'} width={44}
            tick={{ fill: 'var(--color-muted)', fontSize: 10, fontFamily: 'var(--font-display)' }}/>
          <Tooltip formatter={pct} contentStyle={tooltip} isAnimationActive={false}/>
          <Line dataKey="a" name={a.name} stroke="var(--fund-series)" dot={false} strokeWidth={1.75} isAnimationActive={false}/>
          {b && <Line dataKey="b" name={b.name} stroke="var(--fund-series-alt)" dot={false} strokeWidth={1.6} strokeDasharray="4 3" isAnimationActive={false}/>}
        </LineChart>
      </ResponsiveContainer>
    </section>}
  </section>;
}

export function Earnings({ funds }) {
  const rows = funds.filter(f => f.profit != null).map(f => ({ ...f, profit: +f.profit })).sort((a, b) => b.profit - a.profit);
  return <section className="fund-section">
    <h2>持有盈亏</h2>
    <div className="fund-kpis">
      {['合计', '盈利', '亏损'].map((label, i) => {
        const value = total(rows.filter(f => !i || (i === 1 ? f.profit > 0 : f.profit < 0)), 'profit');
        return <div className="fund-kpi" key={label}>
          <small>{label}</small>
          <b className={tone(value)}>{signed(value)}</b>
        </div>;
      })}
    </div>
    <div className="fund-chart fund-block">
      <ResponsiveContainer width="100%" height={Math.max(180, rows.length * 32)}>
        <BarChart data={rows} layout="vertical" margin={{ right: 12, left: 0, top: 4, bottom: 4 }}>
          <CartesianGrid horizontal={false} stroke="var(--color-rule)" strokeDasharray="2 4"/>
          <XAxis type="number" tickLine={false} axisLine={false} tickFormatter={v => '¥' + v}
            tick={{ fill: 'var(--color-muted)', fontSize: 10, fontFamily: 'var(--font-display)' }}/>
          <YAxis type="category" dataKey="name" width={122} interval={0} tickLine={false} axisLine={false}
            tick={{ fontSize: 11, fill: 'var(--color-muted)' }} tickFormatter={shortName}/>
          <Tooltip formatter={n => signed(n)} contentStyle={tooltip} cursor={{ fill: 'var(--color-surface)' }}/>
          <Bar dataKey="profit" name="持有盈亏" barSize={11} radius={[0, 2, 2, 0]} isAnimationActive={false}>
            {rows.map((r, i) => <Cell key={i} fill={r.profit < 0 ? 'var(--loss)' : 'var(--gain)'}/>)}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  </section>;
}
