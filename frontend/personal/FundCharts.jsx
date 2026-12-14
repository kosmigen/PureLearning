import { useMemo, useState } from 'react';
import { ThemeProvider } from '@coinbase/cds-web/system/ThemeProvider';
import { defaultTheme } from '@coinbase/cds-web/themes/defaultTheme';
import { LineChart } from '@coinbase/cds-web/visualizations/chart/line/LineChart';
import { Scrubber } from '@coinbase/cds-web/visualizations/chart/scrubber/Scrubber';
import { ActivityCalendar } from 'react-activity-calendar';
import {
  CartesianGrid, Line, LineChart as RechartsLineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';

const amount = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' });
export const money = n => amount.format(n);
export const signed = (n, format = money) =>
  (n > 0 ? '+' : n < 0 ? '−' : '') + format(Math.abs(n));
export const percent = n => Number(n).toFixed(2) + '%';
const nav = n => Number(n).toFixed(4);

// Quiet monochromatic ink-wash palette for the DCA calendar matrix.
const palette = {
  light: ['#eef0f3', '#2e3440'],
  dark: ['#242830', '#bcc6d6'],
};

const tooltipStyle = {
  background: 'var(--color-paper)',
  border: '1px solid var(--color-rule-strong)',
  borderRadius: '2px',
  boxShadow: '0 8px 24px -12px rgba(0, 0, 0, 0.22)',
  fontSize: '0.7rem',
  padding: '0.45rem 0.65rem',
};

// Adapted from Tremor Raw SparkLineChart v1 (Apache-2.0).
// A single NAV series with muted mineral gain/loss tones.
export function SparkLineChart({ data }) {
  const up = +data.at(-1)[1] >= +data[0][1];
  return <div className="fund-spark" aria-hidden="true" tremor-id="tremor-raw">
    <ResponsiveContainer>
      <RechartsLineChart accessibilityLayer={false} data={data} margin={{ top: 2, right: 1, left: 1, bottom: 2 }}>
        <XAxis hide dataKey={0}/>
        <YAxis hide domain={['dataMin', 'dataMax']}/>
        <Line type="linear" dataKey={1} dot={false} strokeWidth={1.4}
          stroke={up ? 'var(--gain)' : 'var(--loss)'} strokeLinejoin="round"
          strokeLinecap="round" isAnimationActive={false}/>
      </RechartsLineChart>
    </ResponsiveContainer>
  </div>;
}

export function Trend({ history, fund, mode, label, showLabel = true, masked = false }) {
  const [range, setRange] = useState(fund ? 30 : 90);
  const [cursor, setCursor] = useState();
  const prices = !!fund;
  const rows = useMemo(() => {
    const all = prices ? fund.trend.map(([date, total]) => ({ date, total })) : history;
    const from = Date.parse(all.at(-1).date) - range * 86400000;
    const visible = range ? all.filter(row => Date.parse(row.date) >= from) : all;
    return visible.length > 1 ? visible : all.slice(-2);
  }, [fund, history, range, prices]);
  const series = useMemo(() => [{
    id: 'value',
    data: rows.map(row => +row.total),
    color: mode === 'dark' ? '#cbd4e3' : '#2f3a4a',
  }], [rows, mode]);
  const selected = rows[cursor] || rows.at(-1);
  const format = prices ? nav : masked ? () => '••••' : money;
  const caption = prices ? '单位净值' : showLabel ? label : '';
  return <div className="fund-trend">
    <div className="fund-between fund-trend-meta">
      <small>
        {caption}
        {(prices || selected !== rows.at(-1)) && <>
          {caption && ' · '}
          <span className="kc-mono">{selected.date.replaceAll('-', '.')}</span>
          {'　'}
          <b>{format(selected.total)}</b>
        </>}
      </small>
    </div>
    <ThemeProvider activeColorScheme={mode} theme={defaultTheme}>
      <LineChart height={prices ? 168 : 228} animate={false} enableScrubbing onScrubberPositionChange={setCursor}
        accessibilityLabel={prices ? fund.name + '单位净值走势' : label + '走势'}
        series={series} strokeWidth={1.5} showArea>
        <Scrubber hideBeaconLabels accessibilityLabel={i => rows[i] && rows[i].date + ' ' + format(rows[i].total)}/>
      </LineChart>
    </ThemeProvider>
    <div className="fund-axis">
      <small className="kc-mono">{rows[0].date.slice(5).replace('-', '.')}</small>
      <div className="fund-range" aria-label="显示范围" role="group">
        {[[7, '近一周'], [30, '近一月'], [90, '近三月'], [0, '全部']].map(([days, text]) =>
          <button key={days} type="button" aria-pressed={range === days} onClick={() => {
            setCursor(undefined); setRange(days);
          }}>{text}</button>)}
      </div>
      <small className="kc-mono">{rows.at(-1).date.slice(5).replace('-', '.')}</small>
    </div>
  </div>;
}

// Adapted from shadcn/ui chart-line-multiple (MIT), styled with unified Swiss ledger tones.
export function PlanTrend({ rows, simulation }) {
  const values = rows.map(row => ({ date: row.date, total: +row.total, cost: +row.cost }));
  const last = values.at(-1);
  const series = simulation ? '市值' : '估算市值';
  return <div className="fund-plan-chart">
    <div className="fund-key">
      <span>{series}　<b>{money(last.total)}</b></span>
      <span>本金　<b>{money(last.cost)}</b></span>
    </div>
    <ResponsiveContainer width="100%" height={180}>
      <RechartsLineChart data={values} margin={{ left: 10, right: 10, top: 10, bottom: 0 }}>
        <CartesianGrid vertical={false} stroke="var(--color-rule)" strokeDasharray="2 4"/>
        <XAxis dataKey="date" tickLine={false} axisLine={false} minTickGap={44} tickMargin={10}
          tickFormatter={date => date.slice(5).replace('-', '.')}
          tick={{ fill: 'var(--color-muted)', fontSize: 10, fontFamily: 'var(--font-display)' }}/>
        <YAxis hide domain={['auto', 'auto']}/>
        <Tooltip formatter={money} isAnimationActive={false} contentStyle={tooltipStyle}/>
        <Line dataKey="cost" name="本金" type="linear" stroke="var(--color-muted)" strokeDasharray="3 3"
          strokeWidth={1.25} dot={false} isAnimationActive={false}/>
        <Line dataKey="total" name={series} type="linear" stroke="var(--fund-series)"
          strokeWidth={1.75} dot={false} isAnimationActive={false}/>
      </RechartsLineChart>
    </ResponsiveContainer>
  </div>;
}

export function Calendar({ payments, mode }) {
  const years = [...new Set(payments.map(([date]) => date.slice(0, 4)))];
  const [year, setYear] = useState(years.at(-1));
  const days = payments.filter(([date]) => date.startsWith(year));
  const max = Math.max(...days.map(([, value]) => +value));
  const data = days.map(([date, value]) => ({ date, count: +value, level: Math.max(1, Math.round(value / max * 4)) }));
  for (const end of ['01-01', '12-31']) {
    const date = year + '-' + end;
    if (!data.some(day => day.date === date)) data.push({ date, count: 0, level: 0 });
  }
  data.sort((a, b) => a.date.localeCompare(b.date));
  return <div className="fund-calendar">
    <div className="fund-between">
      <small className="kc-mono">{year} · {days.length} 交易日</small>
      {years.length > 1 && <select value={year} aria-label="定投年份" onChange={e => setYear(e.target.value)}>
        {years.map(y => <option key={y}>{y}</option>)}
      </select>}
    </div>
    <ActivityCalendar data={data} blockSize={9} blockRadius={2} blockMargin={3.5} fontSize={10}
      weekStart={1} colorScheme={mode} theme={palette} showTotalCount={false} showColorLegend={false}
      labels={{ months: Array.from({ length: 12 }, (_, i) => (i + 1) + '月') }}
      tooltips={{ activity: { text: day => day.date + (day.count ? ' · ' + money(day.count) : '') } }}/>
  </div>;
}
