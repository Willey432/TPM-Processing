import { useEffect, useMemo, useState } from 'react';
import { ENTITIES, TYPES } from '../../shared/schema.js';
import { useRecords, all, useStoreVersion } from '../store.js';
import { navigate, linkProps } from '../router.js';
import { titleOf, subtitleOf, todayStr, cls, tripRoute } from '../lib.js';
import { Icon, Sheet, Avatar, Empty, useDebounced } from '../components/ui.jsx';
import { ReminderRow, recordPath } from '../components/display.jsx';
import { EditSheet } from '../components/EditSheet.jsx';

export const NAV = [
  { group: null, items: [{ path: '/', label: 'Overview', icon: 'LayoutGrid' }, { path: '/calendar', label: 'Calendar', icon: 'CalendarDays' }, { path: '/tasks', label: 'Reminders', icon: 'BellRing', badge: true }] },
  ...['Operations', 'People', 'Fleet', 'Directory'].map((g) => ({
    group: g,
    items: TYPES.filter((t) => ENTITIES[t].group === g && !ENTITIES[t].hidden).map((t) => ({ path: `/${t}`, label: ENTITIES[t].label, icon: ENTITIES[t].icon, type: t })),
  })),
];

export function useDueCount() {
  const reminders = useRecords('reminders');
  const today = todayStr();
  return reminders.filter((r) => !r.data.done && r.data.dueAt && r.data.dueAt.slice(0, 10) <= today).length;
}

export function TasksPage() {
  const reminders = useRecords('reminders');
  const [adding, setAdding] = useState(false);
  const [showDone, setShowDone] = useState(false);
  const today = todayStr();
  const open = reminders.filter((r) => !r.data.done).sort((a, b) => (a.data.dueAt || '9').localeCompare(b.data.dueAt || '9'));
  const groups = [
    ['Overdue', open.filter((r) => r.data.dueAt && r.data.dueAt.slice(0, 10) < today)],
    ['Today', open.filter((r) => r.data.dueAt?.slice(0, 10) === today)],
    ['Upcoming', open.filter((r) => !r.data.dueAt || r.data.dueAt.slice(0, 10) > today)],
  ];
  const done = reminders.filter((r) => r.data.done).sort((a, b) => (b.data.doneAt || '').localeCompare(a.data.doneAt || '')).slice(0, 30);
  return (
    <div className="page narrow">
      <div className="page-head">
        <div><h1>Reminders</h1><div className="sub">{open.length} open</div></div>
        <div className="actions"><button className="fab" aria-label="New reminder" onClick={() => setAdding(true)}><Icon name="Plus" size={22} /></button></div>
      </div>
      {groups.map(([label, list]) => list.length > 0 && (
        <div key={label}>
          <h3 className="group-title" style={label === 'Overdue' ? { color: 'var(--red)' } : undefined}>{label}</h3>
          <div className="list">{list.map((r) => <ReminderRow key={r.id} r={r} />)}</div>
        </div>
      ))}
      {!open.length && (
        <div className="empty-big"><div className="ico"><Icon name="CircleCheckBig" size={30} /></div><h3>All caught up</h3><p>Add reminders to book catering, call clients back or chase payments. They can notify your phone.</p></div>
      )}
      {done.length > 0 && (
        <>
          <button className="btn plain" style={{ marginTop: 18 }} onClick={() => setShowDone(!showDone)}>{showDone ? 'Hide' : 'Show'} completed ({done.length})</button>
          {showDone && <div className="list" style={{ marginTop: 8 }}>{done.map((r) => <ReminderRow key={r.id} r={r} />)}</div>}
        </>
      )}
      {adding && <EditSheet type="reminders" record={null} onClose={() => setAdding(false)} />}
    </div>
  );
}

/** iPhone: everything that isn't in the tab bar. */
export function MorePage() {
  useStoreVersion();
  return (
    <div className="page narrow">
      <div className="page-head"><h1>More</h1></div>
      {NAV.map((g, i) => (
        <div key={i}>
          {g.group && <h3 className="group-title">{g.group}</h3>}
          <div className="list" style={!g.group ? { marginBottom: 6 } : undefined}>
            {g.items.map((it) => (
              <a key={it.path} className="row" {...linkProps(it.path)}>
                <div className="icon-tile"><Icon name={it.icon} size={17} /></div>
                <div className="grow"><div className="t">{it.label}</div></div>
                {it.type && <span className="end">{all(it.type).length}</span>}
                <Icon name="ChevronRight" size={18} className="chev" />
              </a>
            ))}
          </div>
        </div>
      ))}
      <h3 className="group-title">Portal</h3>
      <div className="list">
        <a className="row" {...linkProps('/settings')}><div className="icon-tile"><Icon name="Settings" size={17} /></div><div className="grow"><div className="t">Settings & security</div></div><Icon name="ChevronRight" size={18} className="chev" /></a>
      </div>
    </div>
  );
}

/** Search everything (Ctrl/⌘ K). */
export function SearchSheet({ onClose }) {
  const [q, setQ] = useState('');
  const dq = useDebounced(q, 80);
  const [sel, setSel] = useState(0);
  const results = useMemo(() => {
    const s = dq.trim().toLowerCase();
    if (!s) return [];
    const out = [];
    for (const t of TYPES) {
      const e = ENTITIES[t];
      for (const r of all(t)) {
        const extra = t === 'trips' ? tripRoute(r) : '';
        const hay = [titleOf(r), subtitleOf(r), extra, ...e.searchKeys.map((k) => [].concat(r.data[k] ?? []).join(' '))].join(' ').toLowerCase();
        const idx = hay.indexOf(s);
        if (idx >= 0) out.push({ r, score: (titleOf(r).toLowerCase().startsWith(s) ? 0 : 1) + (idx > 40 ? 1 : 0) });
      }
    }
    return out.sort((a, b) => a.score - b.score).slice(0, 40).map((x) => x.r);
  }, [dq]);
  useEffect(() => setSel(0), [dq]);
  const go = (r, close) => { close(); setTimeout(() => navigate(r.type === 'reminders' ? `/calendar?reminder=${r.id}` : recordPath(r)), 120); };
  return (
    <Sheet className="cmdk" size="small" onClose={onClose}>
      {(close) => (
        <>
          <div className="search-input">
            <Icon name="Search" size={20} />
            <input autoFocus value={q} placeholder="Search clients, trips, tails, crew, airports…" onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'ArrowDown') { e.preventDefault(); setSel((s) => Math.min(s + 1, results.length - 1)); }
                if (e.key === 'ArrowUp') { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)); }
                if (e.key === 'Enter' && results[sel]) go(results[sel], close);
              }} />
            <button className="btn plain small" onClick={close}>Cancel</button>
          </div>
          <div className="popover-list" style={{ padding: 8 }}>
            {results.map((r, i) => {
              const e = ENTITIES[r.type];
              return (
                <button key={r.id} className={cls('row')} style={{ borderRadius: 12, background: i === sel ? 'var(--fill2)' : undefined }} onMouseEnter={() => setSel(i)} onClick={() => go(r, close)}>
                  {e.person ? <Avatar name={titleOf(r)} /> : <Avatar square grey icon={e.icon} />}
                  <div className="grow"><div className="t">{r.type === 'trips' ? `${tripRoute(r) || titleOf(r)}` : titleOf(r)}</div><div className="s">{r.type === 'trips' ? r.data.tripNumber : subtitleOf(r)}</div></div>
                  <span className="pill">{e.singular}</span>
                </button>
              );
            })}
            {dq.trim() && !results.length && <Empty icon="SearchX">No matches for “{dq}”.</Empty>}
            {!dq.trim() && <Empty icon="Search">Search names, companies, tail numbers, trip numbers, airports, allergies…</Empty>}
          </div>
        </>
      )}
    </Sheet>
  );
}
