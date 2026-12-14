import { useMemo, useState } from 'react';
import { ThemeProvider } from '@coinbase/cds-web/system/ThemeProvider';
import { defaultTheme } from '@coinbase/cds-web/themes/defaultTheme';
import { LineChart } from '@coinbase/cds-web/visualizations/chart/line/LineChart';
import { Scrubber } from '@coinbase/cds-web/visualizations/chart/scrubber/Scrubber';

const amount = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' });
export const money = n => amount.format(n);
export const signed = (n, format = money) =>
  (n > 0 ? '+' : n < 0 ? '−' : '') + format(Math.abs(n));
export const percent = n => Number(n).toFixed(2) + '%';
const nav = n => Number(n).toFixed(4);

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
