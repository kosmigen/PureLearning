import './funds.css';
import * as Tabs from '@radix-ui/react-tabs';
import { motion } from 'motion/react';
import { Component, lazy, Suspense, useEffect, useId, useRef, useState } from 'react';
import { Trend, money, signed, percent } from './FundCharts.jsx';

const insights = () => import('./Insights.jsx');
const plans = () => import('./PlanCharts.jsx');
const chart = (load, name) => lazy(async () => ({ default: (await load())[name] }));
const Allocation = chart(insights, 'Allocation');
const Performance = chart(insights, 'Performance');
const Earnings = chart(insights, 'Earnings');
const Calendar = chart(plans, 'Calendar');
const PlanTrend = chart(plans, 'PlanTrend');
const SparkLineChart = chart(plans, 'SparkLineChart');

class ChartBoundary extends Component {
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (this.state?.failed) return <button onClick={() => location.reload()}>重新加载图表</button>;
    return <Suspense fallback={null}>{this.props.children}</Suspense>;
  }
}

const scheme = () => document.body.dataset.mdColorScheme === 'slate' ? 'dark' : 'light';
const sign = n => n > 0 ? 'positive' : n < 0 ? 'negative' : '';

function SymbolIcon({ name }) {
  const paths = {
    eye: 'M2 12Q12-4 22 12Q12 28 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
    hidden: 'M3 3l18 18M9 5q8-1 13 7l-3 4M5 8l-3 4q5 8 13 7',
    search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6',
    next: 'M9 6l6 6-6 6',
  };
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]}/></svg>;
}

function Result({ profit, rate }) {
  if (profit == null) return null;
  return <span className={'fund-return ' + sign(profit)}>
    <span className="fund-number">{signed(profit)}</span>
    {rate != null && <span className="kc-mono">{signed(rate, percent)}</span>}
  </span>;
}

function Account({ title, funds, onClick }) {
  if (!funds.length) return null;
  const sum = key => funds.every(f => f[key] != null) ? funds.reduce((n, f) => n + Number(f[key]), 0) : null;
  const total = sum('value'), cost = sum('cost'), profit = sum('profit');
  return <button type="button" className="fund-account" onClick={onClick}>
    <span className="fund-account-label">
      {title}
      <small className="kc-mono">{funds.length} 只</small>
    </span>
    <span className="fund-right">
      <span className="fund-number fund-account-total">{total != null && money(total)}</span>
      <Result profit={profit} rate={cost > 0 ? profit * 100 / cost : null}/>
    </span>
    <SymbolIcon name="next"/>
  </button>;
}

function Summary({ data, mode, navigate, all }) {
  const { funds_total: total, funds_profit: profit, history, replay } = data;
  const [view, setView] = useState(history.length > 1 || replay.length < 2 ? '市值记录' : '当前份额回溯');
  const [masked, setMasked] = useState(false);
  const canSwitch = history.length > 1 && replay.length > 1;
  const rows = view === '市值记录' ? history : replay;
  const top = all.filter(f => f.weight != null).sort((a, b) => b.value - a.value).slice(0, 5);
  return <div className={'fund-overview' + (masked ? ' masked' : '')}>
    {total != null && <div className="fund-summary">
      <div className="fund-kicker-row">
        <small className="fund-kicker">{profit != null ? '基金估值' : '基金市值'}</small>
        {history.length > 0 && <small className="kc-mono">{history.at(-1).date.replaceAll('-', '.')}</small>}
      </div>
      <div className="fund-balance">
        <span className="fund-number">{money(total)}</span>
        <button type="button" aria-label={masked ? '显示总览金额' : '隐藏总览金额'} onClick={() => setMasked(!masked)}>
          <SymbolIcon name={masked ? 'hidden' : 'eye'}/>
        </button>
      </div>
      <div className="fund-performance">
        <Result profit={profit} rate={total - profit > 0 ? profit * 100 / (total - profit) : null}/>
        {profit != null && <small>持有收益</small>}
        {profit != null && <small className="fund-meta-sep">本金 <span className="fund-number kc-mono">{money(total - profit)}</span></small>}
      </div>
    </div>}
    {canSwitch && <div className="fund-view-switch">
      <Choice label="市值走势" options={['市值记录', '当前份额回溯']} value={view} onChange={setView}/>
    </div>}
    {rows.length > 1 && <Trend key={view} history={rows} label={view} showLabel={!canSwitch} mode={mode} masked={masked}/>}
    <div className="fund-columns">
      <section className="fund-col">
        <h2><span>账户构成</span><small className="kc-mono">{all.length} 项</small></h2>
        <div className="fund-accounts">
          <Account title="普通持仓" funds={data.holdings} onClick={() => navigate('持仓', '普通持仓')}/>
          <Account title="定投计划" funds={data.investments} onClick={() => navigate('定投')}/>
        </div>
        {!!history.length && <Ledger rows={history.slice().reverse()} estimated/>}
        {!!data.balances.length && <Ledger rows={data.balances}/>}
      </section>
      {!!top.length && <section className="fund-col">
        <h2>
          <span>前五大持仓</span>
          <button type="button" className="fund-more" onClick={() => navigate('配置')} aria-label="查看持仓配置">
            配置 <SymbolIcon name="next"/>
          </button>
        </h2>
        <div className="fund-bars">
          {top.map(f =>
            <button type="button" className="fund-top" key={all.indexOf(f)} onClick={() => navigate('持仓', '全部', f)}>
              <span className="fund-name">{f.name}</span>
              <small className="kc-mono">{percent(f.weight)}</small>
              <span className="fund-track"><span style={{ width: percent(f.weight) }}/></span>
            </button>)}
        </div>
      </section>}
    </div>
  </div>;
}

function Holdings({ all, initialGroup, selected, mode }) {
  const [group, setGroup] = useState(initialGroup);
  const [query, setQuery] = useState('');
  const rows = all.filter(f => (group === '全部' || (group === '定投') === !!f.daily)
    && [f.name, f.code].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
    .sort((a, b) => Number(b.value) - Number(a.value));
  return <>
    <div className="fund-between fund-tools">
      <Choice label="持仓分类" options={['全部', '普通持仓', '定投']} value={group} onChange={setGroup}/>
      <label className="fund-search">
        <SymbolIcon name="search"/>
        <input type="search" aria-label="搜索基金名称或代码" placeholder="名称或代码…"
          value={query} onChange={e => setQuery(e.target.value)}/>
      </label>
    </div>
    <section className="fund-list fund-table">
      <div className="fund-head" aria-hidden="true">
        <span>基金</span><span>份额</span><span>单位净值</span><span>市值</span><span>持有收益</span><i/>
      </div>
      {rows.map(f => <Fund key={all.indexOf(f)} fund={f} mode={mode} table initialOpen={selected === f}/>)}
      {!rows.length && <small className="fund-empty">没有匹配的基金</small>}
    </section>
  </>;
}

function Choice({ label, options, value, onChange }) {
  return <div className="fund-range" role="group" aria-label={label}>
    {options.map(option => <button key={option} type="button" aria-pressed={value === option}
      onClick={() => onChange(option)}>{option}</button>)}
  </div>;
}

function Fund({ fund: f, mode, table = false, initialOpen = false }) {
  const [open, setOpen] = useState(initialOpen);
  const item = useRef(null);
  useEffect(() => {
    if (initialOpen) item.current.scrollIntoView({ block: 'nearest' });
  }, [initialOpen]);
  const plot = f.trend?.length > 1;
  const details = [
    ['持仓成本', f.cost != null && money(f.cost)],
    [f.estimated ? '估算份额' : '持有份额', f.shares != null && Number(f.shares).toFixed(2)],
    ['持有收益', f.profit != null && signed(f.profit)],
    ['市值占比', f.weight != null && percent(f.weight)],
    ['单位净值', !plot && f.nav != null && Number(f.nav).toFixed(4)],
    ['净值日期', !plot && f.nav_date],
    ['净值涨跌', f.nav_change != null && signed(f.nav_change, percent)],
    ['起始日期', f.start],
  ].filter(([, v]) => v);
  return <details ref={item} open={open} className="fund-item" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>
      <span>
        {f.name}
        <small>
          {[f.code, !f.daily && f.type, f.manual && '手动记录', f.pending && '待更新', f.daily && '每交易日 ' + money(f.daily)].filter(Boolean).join(' · ')}
        </small>
      </span>
      {table && <>
        <span className="fund-units kc-mono">{f.shares == null ? '—' : Number(f.shares).toFixed(2)}</span>
        <span className="fund-price">
          <span className="kc-mono">{f.nav == null ? '—' : Number(f.nav).toFixed(4)}</span>
          {f.nav_change != null && <small className={'kc-mono ' + sign(f.nav_change)}>{signed(f.nav_change, percent)}</small>}
        </span>
        <span>
          <span className="kc-mono">{f.value == null ? '—' : money(f.value)}</span>
          {f.weight != null && <small className="kc-mono">{percent(f.weight)}</small>}
        </span>
      </>}
      {!table && plot && <SparkLineChart data={f.trend.slice(-30).map(([d, v]) => [d, +v])}/>}
      <span className="fund-right">
        {table
          ? <span className={'kc-mono ' + sign(f.profit)}>{f.profit == null ? '—' : signed(f.profit)}</span>
          : f.value != null && <span className="kc-mono">{money(f.value)}</span>}
        {f.rate != null && <small className={'kc-mono ' + sign(f.rate)}>{signed(f.rate, percent)}</small>}
      </span>
      <i aria-hidden="true"/>
    </summary>
    {open && <div className="fund-drawer">
      <dl>{details.map(([key, value]) => <div key={key}><dt>{key}</dt><dd className="kc-mono">{value}</dd></div>)}</dl>
      {plot && <Trend fund={f} mode={mode}/>}
    </div>}
  </details>;
}

function Ledger({ rows, estimated = false }) {
  const [page, setPage] = useState(0);
  return <details className="fund-ledger">
    <summary>{estimated ? '每日市值' : '收盘总资产'}<span className="kc-mono">{rows.length} 天</span></summary>
    <table>
      <thead><tr><th>日期</th><th>{estimated ? '基金市值' : '总资产'}</th><th>{estimated ? '当日盈亏' : '较上次'}</th></tr></thead>
      <tbody>{rows.slice(page * 7, page * 7 + 7).map(row => <tr key={row.date}>
        <td className="kc-mono">{row.date.replaceAll('-', '.')}</td>
        <td><span className="fund-number kc-mono">{money(row.total)}</span></td>
        <td className={sign(row.change)}><span className="fund-number kc-mono">{row.change == null ? '—' : signed(row.change)}</span></td>
      </tr>)}</tbody>
    </table>
    {rows.length > 7 && <div className="fund-between fund-pager">
      <button type="button" disabled={!page} onClick={() => setPage(page - 1)}>上一页</button>
      <small className="kc-mono">{page + 1} / {Math.ceil(rows.length / 7)}</small>
      <button type="button" disabled={(page + 1) * 7 >= rows.length} onClick={() => setPage(page + 1)}>下一页</button>
    </div>}
  </details>;
}

function Plan({ data, mode }) {
  const { monthly, targets, investments, plan_history: history, payments, backtest } = data;
  const [view, setView] = useState(history.length > 1 ? '定投记录' : '定投回测');
  if (!investments.length && monthly == null && !targets.length) return null;
  const daily = investments.reduce((sum, f) => sum + +f.daily, 0);
  const simulation = view === '定投回测';
  const rows = simulation ? backtest : history;
  const days = simulation ? backtest.map(row => [row.date, row.paid]) : payments;
  return <section className="fund-section">
    <h2><span>定投计划</span>{daily > 0 && <small className="kc-mono">每交易日 {money(daily)}</small>}</h2>
    {!investments.length && <div className="fund-between fund-targets">
      <span>{targets.join('　/　')}</span>{monthly != null && <span className="kc-mono">每月 {money(monthly)}</span>}
    </div>}
    {!!investments.length && <div className="fund-list fund-plan-list">
      {investments.map(f => <Fund key={f.code || f.name} fund={f} mode={mode}/>)}
    </div>}
    {(rows.length > 1 || days.length > 0) && <div className="fund-analysis">
      <div className="fund-between fund-analysis-head">
        {backtest.length > 1 && history.length > 1
          ? <Choice label="定投走势" options={['定投记录', '定投回测']} value={view} onChange={setView}/>
          : <h3>{view}</h3>}
      </div>
      {rows.length > 1 && <PlanTrend rows={rows} simulation={simulation}/>}
      {!!days.length && <Calendar key={view} payments={days} mode={mode}/>}
    </div>}
  </section>;
}

export default function Finance({ data, description = '' }) {
  const [mode, setMode] = useState(scheme);
  useEffect(() => {
    const observer = new MutationObserver(() => setMode(scheme()));
    observer.observe(document.body, { attributes: true, attributeFilter: ['data-md-color-scheme'] });
    return () => observer.disconnect();
  }, []);
  const [page, setPage] = useState('总览');
  const [group, setGroup] = useState('全部');
  const [selected, setSelected] = useState(null);
  const root = useRef(null);
  const tabId = useId();
  const all = [...data.holdings, ...data.investments];
  function navigate(next, filter = '全部', fund = null) {
    setGroup(filter);
    setSelected(fund);
    setPage(next);
    if (root.current.getBoundingClientRect().top < 0) root.current.scrollIntoView();
  }
  const pages = ['总览', '持仓'];
  if (all.some(f => f.weight > 0)) pages.push('配置');
  if (all.some(f => f.trend?.length > 1)) pages.push('收益');
  if (all.some(f => f.profit != null)) pages.push('盈亏');
  if (data.investments.length || data.monthly != null || data.targets.length) pages.push('定投');
  const latestDate = data.history.at(-1)?.date || data.as_of || '';
  return <div className="funds" ref={root}>
    <header className="fund-masthead">
      <div className="fund-masthead-row">
        <h1>理财</h1>
        {all.length > 0 && <small className="kc-mono">
          {all.length} 只{latestDate && ' · ' + String(latestDate).replaceAll('-', '.')}
        </small>}
      </div>
      {description && <p className="kc-lead">{description}</p>}
    </header>
    <Tabs.Root className="fund-workspace" value={page} onValueChange={navigate}>
      <Tabs.List className="kc-tabs fund-tabs" aria-label="理财">
        {pages.map(name => <Tabs.Trigger key={name} value={name}>
          {name}
          {page === name && <motion.span className="kc-line" layoutId={tabId} transition={{ duration: 0.24 }}/>}
        </Tabs.Trigger>)}
      </Tabs.List>
      <ChartBoundary key={page}>
        <Tabs.Content value="配置"><Allocation funds={all} open={f => navigate('持仓', '全部', f)}/></Tabs.Content>
        <Tabs.Content value="收益"><Performance funds={all}/></Tabs.Content>
        <Tabs.Content value="盈亏"><Earnings funds={all}/></Tabs.Content>
        <Tabs.Content value="总览"><Summary data={data} all={all} mode={mode} navigate={navigate}/></Tabs.Content>
        <Tabs.Content value="持仓"><Holdings all={all} mode={mode} initialGroup={group} selected={selected}/></Tabs.Content>
        <Tabs.Content value="定投"><Plan data={data} mode={mode}/></Tabs.Content>
      </ChartBoundary>
    </Tabs.Root>
  </div>;
}
