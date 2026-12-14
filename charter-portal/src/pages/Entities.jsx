import { useMemo, useState } from 'react';
import { ENTITIES, TRIP_STATUSES } from '../../shared/schema.js';
import { useRecords, useRecord, get } from '../store.js';
import { navigate, linkProps, back } from '../router.js';
import {
  titleOf, subtitleOf, cls, fmtDate, relDay, tripStart, tripRoute, expiriesOf, daysUntil, upcomingTrips, money, tripMoney, todayStr,
} from '../lib.js';
import { Icon, Avatar, StatusPill, Empty } from '../components/ui.jsx';
import { EditSheet } from '../components/EditSheet.jsx';
import { SectionCard, Attachments, RemindersCard, recordPath } from '../components/display.jsx';

// ---------- list ----------
export function EntityList({ type }) {
  const e = ENTITIES[type];
  const items = useRecords(type);
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState(type === 'trips' ? 'Upcoming' : 'All');
  const [adding, setAdding] = useState(false);

  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    let list = items.filter((r) => {
      if (!s) return true;
      const hay = [titleOf(r), subtitleOf(r), ...e.searchKeys.map((k) => [].concat(r.data[k] ?? []).join(' '))];
      if (type === 'trips') hay.push(tripRoute(r), titleOf(get(r.data.clientId)));
      return hay.join(' ').toLowerCase().includes(s);
    });
    if (type === 'trips') {
      const today = todayStr();
      if (filter === 'Upcoming') list = list.filter((t) => !['Completed', 'Cancelled'].includes(t.data.status) && (!tripStart(t) || tripStart(t).slice(0, 10) >= today || t.data.status === 'In Progress'));
      else if (filter === 'Past') list = list.filter((t) => t.data.status === 'Completed' || (tripStart(t) && tripStart(t).slice(0, 10) < today && t.data.status !== 'In Progress'));
      else if (filter !== 'All') list = list.filter((t) => t.data.status === filter);
      const asc = filter === 'Upcoming';
      return list.sort((a, b) => (asc ? 1 : -1) * (tripStart(a) || '9').localeCompare(tripStart(b) || '9'));
    }
    if (e.filters && filter !== 'All') list = list.filter((r) => r.data[e.filters.key] === filter);
    return list.sort(e.sort || ((a, b) => titleOf(a).localeCompare(titleOf(b))));
  }, [items, q, filter, type, e]);

  const filterOptions = type === 'trips' ? ['Upcoming', 'Past', 'All', ...TRIP_STATUSES.filter((s) => !['Completed'].includes(s))] : e.filters ? ['All', ...e.filters.options] : null;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>{e.label}</h1>
          <div className="sub">{items.length} {items.length === 1 ? e.singular.toLowerCase() : e.label.toLowerCase()}</div>
        </div>
        <div className="actions">
          <button className="fab" aria-label={`New ${e.singular}`} onClick={() => setAdding(true)}><Icon name="Plus" size={22} /></button>
        </div>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12, marginBottom: 16 }}>
        <div className="search-input"><Icon name="Search" size={17} /><input value={q} onChange={(ev) => setQ(ev.target.value)} placeholder={`Search ${e.label.toLowerCase()}`} />{q && <button onClick={() => setQ('')}><Icon name="CircleX" size={17} /></button>}</div>
        {filterOptions && (
          <div className="chips" style={{ flexWrap: 'nowrap', overflowX: 'auto', scrollbarWidth: 'none', paddingBottom: 2 }}>
            {filterOptions.map((o) => <button key={o} className={cls('chip', filter === o && 'on')} onClick={() => setFilter(o)}>{o}</button>)}
          </div>
        )}
      </div>
      {shown.length ? (
        <div className="list">
          {shown.map((r) => <ListRow key={r.id} r={r} />)}
        </div>
      ) : items.length ? (
        <div className="list"><Empty icon="SearchX">Nothing matches.</Empty></div>
      ) : (
        <div className="empty-big">
          <div className="ico"><Icon name={e.icon} size={30} /></div>
          <h3>No {e.label.toLowerCase()} yet</h3>
          <p>Add your first {e.singular.toLowerCase()} and it appears on all your devices at once.</p>
          <button className="btn primary" onClick={() => setAdding(true)}><Icon name="Plus" size={18} />New {e.singular.toLowerCase()}</button>
        </div>
      )}
      {adding && <EditSheet type={type} record={null} onClose={() => setAdding(false)} onSaved={(rec) => navigate(recordPath(rec))} />}
    </div>
  );
}

function ListRow({ r }) {
  const e = ENTITIES[r.type];
  if (r.type === 'trips') {
    const start = tripStart(r);
    const client = get(r.data.clientId);
    return (
      <a className="row" {...linkProps(recordPath(r))}>
        <div className="icon-tile" style={{ width: 42, height: 42, borderRadius: 12 }}><Icon name="Plane" size={20} /></div>
        <div className="grow">
          <div className="t">{tripRoute(r) || r.data.name || 'No legs yet'}</div>
          <div className="s">{[r.data.tripNumber, client ? titleOf(client) : null, r.data.name].filter(Boolean).join(' · ')}</div>
        </div>
        <div className="end">
          <div style={{ color: 'var(--text)' }}>{start ? relDay(start) : '—'}</div>
          <div style={{ marginTop: 3 }}><StatusPill status={r.data.status} /></div>
        </div>
        <Icon name="ChevronRight" size={18} className="chev" />
      </a>
    );
  }
  const soon = expiriesOf(r).map((x) => daysUntil(x.date)).filter((d) => d != null && d <= 60).sort((a, b) => a - b)[0];
  const allergies = r.data.allergies?.length;
  return (
    <a className={cls('row', 'has-avatar')} {...linkProps(recordPath(r))}>
      {e.person ? <Avatar name={titleOf(r)} /> : <Avatar square grey icon={e.icon} />}
      <div className="grow">
        <div className="t">{titleOf(r)}</div>
        {subtitleOf(r) && <div className="s">{subtitleOf(r)}</div>}
      </div>
      <div className="end" style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
        {allergies ? <span className="pill red" title="Allergies"><Icon name="TriangleAlert" size={13} />{allergies}</span> : null}
        {soon != null && <span className={cls('pill', soon < 0 || soon <= 30 ? 'red' : 'orange')}>{soon < 0 ? 'Expired' : `Expires ${soon}d`}</span>}
        {r.data.status && ['VIP', 'Prospect', 'Inactive', 'In maintenance'].includes(r.data.status) && <StatusPill status={r.data.status} />}
      </div>
      <Icon name="ChevronRight" size={18} className="chev" />
    </a>
  );
}

// ---------- detail ----------
export function EntityDetail({ type, id }) {
  const rec = useRecord(id);
  const e = ENTITIES[type];
  const [editing, setEditing] = useState(false);
  if (!rec || rec.type !== type) {
    return (
      <div className="page narrow">
        <button className="backlink" onClick={() => back(`/${type}`)}><Icon name="ChevronLeft" size={22} />{e.label}</button>
        <div className="empty-big"><h3>Not found</h3><p>This {e.singular.toLowerCase()} was deleted or doesn’t exist.</p></div>
      </div>
    );
  }
  const d = rec.data;
  const phone = d.phone || d.dispatchPhone;
  const email = d.email;
  return (
    <div className="page narrow">
      <button className="backlink" onClick={() => back(`/${type}`)}><Icon name="ChevronLeft" size={22} />{e.label}</button>
      <div className="hero">
        {e.person ? <Avatar name={titleOf(rec)} size="lg" /> : <Avatar size="lg" square grey icon={e.icon} />}
        <div style={{ minWidth: 0 }}>
          <h1>{titleOf(rec)}</h1>
          <div className="sub" style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            {subtitleOf(rec)}{d.status && <StatusPill status={d.status} />}
          </div>
        </div>
        <div className="actions"><button className="btn" onClick={() => setEditing(true)}><Icon name="Pencil" size={16} />Edit</button></div>
      </div>
      {(phone || email) && (
        <div className="quick">
          {phone && <a href={`tel:${phone.replace(/[^\d+]/g, '')}`}><Icon name="Phone" size={20} />Call</a>}
          {phone && <a href={`sms:${phone.replace(/[^\d+]/g, '')}`}><Icon name="MessageCircle" size={20} />Message</a>}
          {email && <a href={`mailto:${email}`}><Icon name="Mail" size={20} />Email</a>}
          {d.assistantPhone && <a href={`tel:${d.assistantPhone.replace(/[^\d+]/g, '')}`}><Icon name="UserRoundCog" size={20} />Assistant</a>}
        </div>
      )}
      {d.allergies?.length > 0 && (
        <div className="allergy-banner" style={{ marginBottom: 16 }}><Icon name="TriangleAlert" size={20} />Allergies: {d.allergies.join(', ')}</div>
      )}
      <div className="grid">
        {e.sections.map((s) => <SectionCard key={s.title} section={s} rec={rec} />)}
        {(e.related || []).map((rel) => <RelatedCard key={rel.type + rel.field} rec={rec} rel={rel} />)}
        {type !== 'airports' && <RemindersCard rec={rec} />}
        {type !== 'airports' && <Attachments rec={rec} />}
        <div style={{ color: 'var(--text3)', fontSize: 13, textAlign: 'center', padding: '6px 0' }}>
          Added {fmtDate(rec.createdAt.slice(0, 10))} · last changed {new Date(rec.updatedAt).toLocaleString()}
        </div>
      </div>
      {editing && <EditSheet type={type} record={rec} onClose={() => setEditing(false)} onDeleted={() => navigate(`/${type}`, { replace: true })} />}
    </div>
  );
}

function RelatedCard({ rec, rel }) {
  const items = useRecords(rel.type).filter((r) => {
    const v = r.data[rel.field];
    return Array.isArray(v) ? v.includes(rec.id) : v === rec.id;
  });
  const [adding, setAdding] = useState(false);
  const e = ENTITIES[rel.type];
  const relField = e.sections.flatMap((s) => s.fields).find((f) => f.key === rel.field);
  const initial = relField?.type === 'refs' ? { [rel.field]: [rec.id] } : { [rel.field]: rec.id };
  const sorted = rel.type === 'trips' ? [...items].sort((a, b) => (tripStart(b) || '').localeCompare(tripStart(a) || '')) : items;
  const up = new Set(upcomingTrips(3650).map((t) => t.id));
  return (
    <div className="card flush">
      <div className="card-title" style={{ padding: '16px 18px 0' }}>
        <Icon name={e.icon} size={15} />{rel.label}<span style={{ color: 'var(--text3)' }}>{items.length || ''}</span>
        {rel.type !== 'airports' && <button className="more btn small plain" onClick={() => setAdding(true)}><Icon name="Plus" size={15} />Add</button>}
      </div>
      {sorted.length ? sorted.slice(0, 25).map((r) => (
        <a key={r.id} className="row" {...linkProps(recordPath(r))}>
          <div className="grow">
            <div className="t">{rel.type === 'trips' ? tripRoute(r) || titleOf(r) : titleOf(r)}</div>
            <div className="s">{rel.type === 'trips' ? [r.data.tripNumber, tripStart(r) && fmtDate(tripStart(r), { weekday: true }), r.data.quotePrice && money(tripMoney(r).price)].filter(Boolean).join(' · ') : subtitleOf(r)}</div>
          </div>
          {rel.type === 'trips' && <span className={cls('pill', up.has(r.id) && 'green')}>{up.has(r.id) ? 'Upcoming' : r.data.status}</span>}
          {r.data.allergies?.length > 0 && <span className="pill red"><Icon name="TriangleAlert" size={13} />{r.data.allergies.join(', ')}</span>}
          <Icon name="ChevronRight" size={18} className="chev" />
        </a>
      )) : <Empty icon={e.icon}>None yet.</Empty>}
      {adding && <EditSheet type={rel.type} record={null} initial={initial} onClose={() => setAdding(false)} />}
    </div>
  );
}
