import { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Modal, Picture, Switcher } from './Shared.jsx';
import * as Dialog from '@radix-ui/react-dialog';
import { motion, MotionConfig } from 'motion/react';
import FlipCard from '../bookshelf/FlipCard.jsx';

function Book({ item, eager }) {
  const [showNote, setShowNote] = useState(false);
  const cover = <span className="kc-cover"><Picture item={item} eager={eager} /></span>;
  return <div className="kc-card">
    {item.note ? <FlipCard
      ariaLabel={showNote ? '翻回《' + item.title + '》封面。' + item.note : '翻开《' + item.title + '》'}
      onFlipChange={setShowNote}
      draggable={false}
      tilt={false}
      glare={false}
      shadow={false}
      hoverScale={1}
      radius={4}
      background="var(--color-surface)"
      color="var(--color-ink)"
      front={cover}
      back={<div className="kc-note">
        {item.image && <Picture item={item} />}
        <span>{item.note}</span>
      </div>}
    /> : cover}
    <strong>{item.title}</strong>
    <small>{item.author}</small>
  </div>;
}

function Library({ items }) {
  const options = ['全部', ...new Set(items.map(item => item.year))];
  const initial = () => options.includes(location.hash.slice(1)) ? location.hash.slice(1) : '全部';
  const [filter, setFilter] = useState(initial);
  useEffect(() => {
    const sync = () => setFilter(initial());
    window.addEventListener('hashchange', sync);
    return () => window.removeEventListener('hashchange', sync);
  }, [items]);

  function change(next) {
    setFilter(next);
    const url = new URL(location.href);
    url.hash = next === '全部' ? '' : next;
    history.replaceState(history.state, '', url);
  }

  const visible = filter === '全部' ? items : items.filter(item => item.year === filter);
  return <>
    <header><h1>书架</h1>
      <small aria-live="polite">{visible.length} 本</small>
    </header>
    <Switcher label="阅读年份" options={options} value={filter} onChange={change}>
      <motion.div className="kc-books" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: .22 }}>
        {visible.map((item, i) => <Book key={i} item={item} eager={i < 4}/>)}
      </motion.div>
    </Switcher>
  </>;
}

function Film({ item, number, eager }) {
  const { title, date, kind, note, rating } = item;
  const archiveNo = 'No. ' + String(number).padStart(2, '0');
  const metadata = <span className="kc-credit">
    <time className="kc-mono" dateTime={date}>{date.replaceAll('-', '.')}</time>
    <span>{kind}</span>
    {rating != null && <span className="kc-mono">{rating} / 10</span>}
  </span>;
  return <Modal className="kc-film" label={`查看《${title}》 · ${date}`} trigger={<>
    <span className="kc-still" data-framing={item.framing}>
      <Picture item={item} eager={eager}/>
    </span>
    <span className={note ? 'kc-caption' : 'kc-caption kc-caption--solo'}>
      <span className="kc-placard-meta">
        <span className="kc-placard-rail">
          <span className="kc-index kc-mono">{archiveNo}</span>
          {metadata}
        </span>
        <strong>{title}</strong>
      </span>
      {note && <span className="kc-review">{note}</span>}
    </span>
  </>}>
    <div className="kc-film-detail">
      <div className="kc-film-stage">
        <Picture item={item} eager/>
      </div>
      <div className={note ? 'kc-caption' : 'kc-caption kc-caption--solo'}>
        <div className="kc-placard-meta">
          <div className="kc-placard-rail">
            <span className="kc-index kc-mono">{archiveNo}</span>
            {metadata}
          </div>
          <Dialog.Title>{title}</Dialog.Title>
        </div>
        {note && <p className="kc-review">{note}</p>}
      </div>
    </div>
  </Modal>;
}

function Cinema({ items, description = '' }) {
  const [filter, setFilter] = useState('全部');
  const [wall, setWall] = useState(false);
  const options = ['全部', ...new Set(items.map(item => item.kind))];
  const numbered = items.map((item, i) => ({ item, number: items.length - i }));
  const visible = filter === '全部' ? numbered : numbered.filter(({ item }) => item.kind === filter);
  const layoutSwitch = <div className="kc-layout" role="group" aria-label="观影布局">
    {['观影日记', '剧照墙'].map((name, i) =>
      <button key={name} type="button" title={name} aria-label={name} aria-pressed={wall === !!i} onClick={() => setWall(!!i)}>
        <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.5" fill="none" strokeLinejoin="round">
          <path d={i ? 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z' : 'M3 4h18v11H3zM3 19.5h8M14 19.5h7'}/>
        </svg>
      </button>)}
  </div>;
  return <div className="kc-journal">
    <header className="kc-journal-head">
      <div className="kc-head-row">
        <h1>观影</h1>
        <small className="kc-mono" aria-live="polite">{String(visible.length).padStart(2, '0')} 部</small>
      </div>
      {description && <p className="kc-lead">{description}</p>}
    </header>
    <Switcher label="作品类型" options={options} value={filter} onChange={setFilter} aside={layoutSwitch}>
      <motion.div className={wall ? 'kc-movies kc-wall' : 'kc-movies'}
        key={filter + '-' + (wall ? 'wall' : 'journal')}
        initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: .22 }}>
        {visible.map(({ item, number }, i) =>
          <Film key={item.date + item.title + i} item={item} number={number} eager={i < 2}/>)}
      </motion.div>
    </Switcher>
  </div>;
}

// Keep the static content visible until the relevant chunk is ready.
let active;
async function sync() {
  const el = document.querySelector('[data-collection]');
  if (active?.el === el) return;
  active?.root.unmount();
  active = null;
  if (!el) return;
  const data = JSON.parse(el.dataset.records);
  const section = el.dataset.collection;
  const description = el.dataset.description || '';
  if (Array.isArray(data) && !data.length) return;
  el.querySelectorAll('[data-item]').forEach((row, i) => {
    const img = row.querySelector('img');
    if (!img) return;
    if (section === 'movies' && img.hasAttribute('width') && img.hasAttribute('height')) {
      const ratio = Number(img.getAttribute('width')) / Number(img.getAttribute('height'));
      // Keep portraits intact and limit cropping on group photos.
      data[i].framing = ratio >= 1.8 ? 'scope' : ratio >= 1.5 ? 'wide' : 'original';
    }
    data[i].image = img.getAttribute('src');
    data[i].srcSet = img.srcset;
    data[i].sizes = section === 'reading' ? '180px' : img.sizes || undefined;
  });
  let view;
  if (section === 'finance') {
    const { default: Finance } = await import('./Finance.jsx');
    view = <Finance data={data} description={description}/>;
  } else {
    view = section === 'movies'
      ? <Cinema items={data} description={description}/>
      : <Library items={data}/>;
  }
  if (!el.isConnected || active?.el === el) return;
  const root = createRoot(el);
  active = { el, root };
  root.render(<MotionConfig reducedMotion="user">{view}</MotionConfig>);
}

function update() {
  sync().catch(error => console.error('Personal collection could not load', error));
}

if (window.document$?.subscribe) window.document$.subscribe(update);
else update();
