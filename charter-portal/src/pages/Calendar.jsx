import { useMemo, useState, useEffect } from 'react';
import { useRecords, useStoreVersion, get, all } from '../store.js';
import { navigate, useRoute } from '../router.js';
import { parseLocal } from '../../shared/schema.js';
import {
  titleOf, cls, fmtTime, fmtMonth, fmtLong, airportCode, dayStr, addDays, todayStr, allExpiries, birthdaysBetween, relDay,
} from '../lib.js';
import { Icon, Empty } from '../components/ui.jsx';
import { EditSheet } from '../components/EditSheet.jsx';
import { recordPath } from '../components/display.jsx';

const KINDS = [
  { key: 'trip', label: 'Trips', icon: 'Plane' },
  { key: 'reminder', label: 'Reminders', icon: 'BellRing' },
  { key: 'catering', label: 'Catering & cars', icon: 'UtensilsCrossed' },
  { key: 'birthday', label: 'Birthdays', icon: 'Cake' },
  { key: 'expiry', label: 'Expirations', icon: 'BadgeAlert' },
];

function buildEvents(from, to, clientId) {
  const out = [];
  const lo = dayStr(from), hi = dayStr(to);
  const inRange = (s) => s && s.slice(0, 10) >= lo && s.slice(0, 10) <= hi;
  const tripMatches = (t) => !clientId || t.data.clientId === clientId || (t.data.passengerIds || []).includes(clientId);
  for (const t of all('trips')) {
    if (t.data.status === 'Cancelled' || !tripMatches(t)) continue;
    const who = titleOf(get(t.data.clientId));
    (t.data.legs || []).forEach((l, i) => {
      if (inRange(l.departs)) out.push({ kind: 'trip', at: l.departs, title: `${airportCode(l.from) || '?'} → ${airportCode(l.to) || '?'}`, sub: [who, t.data.tripNumber, `leg ${i + 1}`, l.positioning && 'empty leg'].filter(Boolean).join(' · '), go: recordPath(t), done: t.data.status === 'Completed' });
    });
    for (const c of t.data.catering || []) if (inRange(c.deliverBy)) out.push({ kind: 'catering', at: c.deliverBy, title: `Catering: ${titleOf(get(c.vendorId)) || 'not chosen'}`, sub: [who, c.status].filter(Boolean).join(' · '), go: recordPath(t) });
    for (const g of t.data.ground || []) if (inRange(g.pickup)) out.push({ kind: 'catering', at: g.pickup, title: `Car: ${titleOf(get(g.vendorId)) || 'not chosen'}`, sub: [who, g.details].filter(Boolean).join(' · '), go: recordPath(t) });
  }
  for (const r of all('reminders')) {
    const d = r.data;
    if (!inRange(d.dueAt)) continue;
    if (clientId) {
      const rel = get(d.relatedId);
      if (!rel || (rel.id !== clientId && !(rel.type === 'trips' && tripMatches(rel)))) continue;
    }
    out.push({ kind: 'reminder', at: d.dueAt, title: d.title, sub: [d.kind, titleOf(get(d.relatedId))].filter(Boolean).join(' · '), reminder: r, done: d.done });
  }
  if (!clientId) {
    for (const b of birthdaysBetween(from, to)) out.push({ kind: 'birthday', at: b.date, title: `${titleOf(b.rec)} turns ${b.turning}`, sub: 'Birthday', go: recordPath(b.rec) });
    for (const e of allExpiries(3650)) if (inRange(e.date)) out.push({ kind: 'expiry', at: e.date, title: `${titleOf(e.rec)}: ${e.label}`, sub: 'Expires', go: recordPath(e.rec) });
  }
  return out.sort((a, b) => a.at.localeCompare(b.at));
}

export function CalendarPage() {
  useStoreVersion();
  const route = useRoute();
  const clients = useRecords('clients');
  const [cursor, setCursor] = useState(() => { const d = new Date(); d.setDate(1); return d; });
  const [sel, setSel] = useState(todayStr());
  const [view, setView] = useState('month');
  const [shown, setShown] = useState(() => new Set(KINDS.map((k) => k.key)));
  const [clientId, setClientId] = useState('');
  const [editing, setEditing] = useState(null); // reminder record, or { new: date }

  useEffect(() => {
    const id = route.query.reminder;
    const r = id && get(id);
    if (r) setEditing(r);
  }, [route.query.reminder]);

  const gridStart = useMemo(() => {
    const d = new Date(cursor);
    const offset = (d.getDay() + 6) % 7; // weeks start on Monday
    d.setDate(d.getDate() - offset);
    return d;
  }, [cursor]);
  const days = Array.from({ length: 42 }, (_, i) => addDays(gridStart, i));
  const rangeFrom = view === 'month' ? gridStart : new Date(new Date().setHours(0, 0, 0, 0));
  const rangeTo = view === 'month' ? addDays(gridStart, 41) : addDays(new Date(), 90);
  const events = buildEvents(rangeFrom, rangeTo, clientId).filter((e) => shown.has(e.kind));
  const byDay = new Map();
  for (const e of events) {
    const k = e.at.slice(0, 10);
    if (!byDay.has(k)) byDay.set(k, []);
    byDay.get(k).push(e);
  }
  const today = todayStr();
  const month = cursor.getMonth();
  const selEvents = byDay.get(sel) || [];
  const toggle = (k) => setShown((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  const move = (n) => setCursor((c) => new Date(c.getFullYear(), c.getMonth() + n, 1));
  const open = (e) => (e.reminder ? setEditing(e.reminder) : e.go && navigate(e.go));

  return (
    <div className="page">
      <div className="page-head">
        <div><h1>Calendar</h1><div className="sub">Trips, reminders, catering, birthdays and expirations</div></div>
        <div className="actions">
          <div className="seg"><button className={cls(view === 'month' && 'on')} onClick={() => setView('month')}>Month</button><button className={cls(view === 'list' && 'on')} onClick={() => setView('list')}>List</button></div>
          <button className="btn primary" onClick={() => setEditing({ new: sel })}><Icon name="BellPlus" size={17} />Reminder</button>
        </div>
      </div>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 16, alignItems: 'center' }}>
        <div className="chips">
          {KINDS.map((k) => <button key={k.key} className={cls('chip', shown.has(k.key) && 'on')} onClick={() => toggle(k.key)}><Icon name={k.icon} size={14} />{k.label}</button>)}
        </div>
        <select className="btn small" style={{ marginLeft: 'auto', appearance: 'none', color: clientId ? 'var(--text)' : undefined }} value={clientId} onChange={(e) => setClientId(e.target.value)} aria-label="Show one client">
          <option value="">All clients</option>
          {[...clients].sort((a, b) => titleOf(a).localeCompare(titleOf(b))).map((c) => <option key={c.id} value={c.id}>{titleOf(c)}</option>)}
        </select>
      </div>

      {view === 'month' ? (
        <div className="cal">
          <div className="card" style={{ padding: '14px 12px' }}>
            <div className="cal-head">
              <h2>{fmtMonth(cursor)}</h2>
              <button className="btn small" onClick={() => { const d = new Date(); d.setDate(1); setCursor(d); setSel(today); }}>Today</button>
              <button className="btn icon small" aria-label="Previous month" onClick={() => move(-1)}><Icon name="ChevronLeft" size={18} /></button>
              <button className="btn icon small" aria-label="Next month" onClick={() => move(1)}><Icon name="ChevronRight" size={18} /></button>
            </div>
            <div className="month">
              {['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((d) => <div key={d} className="dow">{d}</div>)}
              {days.map((d) => {
                const k = dayStr(d);
                const evs = byDay.get(k) || [];
                return (
                  <button key={k} className={cls('day', d.getMonth() !== month && 'other', k === today && 'today', k === sel && 'sel')} onClick={() => setSel(k)} onDoubleClick={() => setEditing({ new: k })}>
                    <span className="n">{d.getDate()}</span>
                    {evs.slice(0, 3).map((e, i) => <span key={i} className={cls('ev', e.kind, e.done && 'done')} title={`${e.at.length > 10 ? fmtTime(e.at) + ' · ' : ''}${e.title}`}>{e.title}</span>)}
                    {evs.length > 3 && <span className="ev-more">+{evs.length - 3} more</span>}
                    <span className="dots">{[...new Set(evs.map((e) => e.kind))].slice(0, 4).map((k2) => <i key={k2} className={k2} />)}</span>
                  </button>
                );
              })}
            </div>
          </div>
          <div className="card">
            <div className="card-title" style={{ textTransform: 'none', letterSpacing: 0, fontSize: 17, color: 'var(--text)' }}>
              {fmtLong(parseLocal(sel))}
              <button className="more btn small plain" onClick={() => setEditing({ new: sel })}><Icon name="Plus" size={15} />Add</button>
            </div>
            {selEvents.length ? selEvents.map((e, i) => <AgendaItem key={i} e={e} onClick={() => open(e)} />) : <Empty icon="CalendarCheck">Nothing on this day.</Empty>}
          </div>
        </div>
      ) : (
        <div className="card">
          {[...byDay.keys()].sort().map((k) => (
            <div key={k} style={{ marginBottom: 18 }}>
              <div style={{ fontWeight: 600, marginBottom: 8, color: k === today ? 'var(--accent-hi)' : undefined }}>{relDay(k)} <span style={{ color: 'var(--text2)', fontWeight: 400 }}>· {fmtLong(parseLocal(k))}</span></div>
              {byDay.get(k).map((e, i) => <AgendaItem key={i} e={e} onClick={() => open(e)} />)}
            </div>
          ))}
          {!byDay.size && <Empty icon="CalendarCheck">Nothing in the next 90 days.</Empty>}
        </div>
      )}
      {editing && (
        <EditSheet
          type="reminders" record={editing.new ? null : editing}
          initial={editing.new ? { dueAt: `${editing.new}T09:00` } : undefined}
          onClose={() => { setEditing(null); if (route.query.reminder) navigate('/calendar', { replace: true }); }}
        />
      )}
    </div>
  );
}

function AgendaItem({ e, onClick }) {
  return (
    <button className={cls('agenda-item', e.kind)} onClick={onClick}>
      <span className="bar" />
      <span className="time">{e.at.length > 10 ? fmtTime(e.at) : 'All day'}</span>
      <span style={{ minWidth: 0, flex: 1 }}>
        <span style={{ display: 'block', fontWeight: 500, textDecoration: e.done ? 'line-through' : undefined, color: e.done ? 'var(--text2)' : undefined }}>{e.title}</span>
        {e.sub && <span style={{ display: 'block', fontSize: 13, color: 'var(--text2)' }}>{e.sub}</span>}
      </span>
    </button>
  );
}
