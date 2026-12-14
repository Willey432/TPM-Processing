import { useState } from 'react';
import { useRecords, useSettings, get, useStoreVersion } from '../store.js';
import { linkProps, navigate } from '../router.js';
import {
  titleOf, cls, fmtDate, fmtTime, relDay, tripStart, tripRoute, tripMoney, upcomingTrips, allExpiries, birthdaysBetween,
  addDays, money, todayStr, fmtLong, tripWarnings, ACTIVE_STATUSES,
} from '../lib.js';
import { Icon, Avatar, StatusPill, Empty } from '../components/ui.jsx';
import { ReminderRow, recordPath } from '../components/display.jsx';
import { EditSheet } from '../components/EditSheet.jsx';

export function Overview({ userName }) {
  useStoreVersion();
  const settings = useSettings();
  const trips = useRecords('trips');
  const reminders = useRecords('reminders');
  const [adding, setAdding] = useState(null);
  const today = todayStr();
  const now = new Date();
  const hour = now.getHours();
  const greeting = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';

  const upcoming = upcomingTrips(45);
  const next7 = upcoming.filter((t) => tripStart(t).slice(0, 10) <= dayPlus(7));
  const due = reminders.filter((r) => !r.data.done && r.data.dueAt && r.data.dueAt.slice(0, 10) <= dayPlus(2))
    .sort((a, b) => a.data.dueAt.localeCompare(b.data.dueAt));
  const overdue = due.filter((r) => r.data.dueAt.slice(0, 10) < today).length;
  const expiring = allExpiries(Number(settings.expiringDays) || 90);
  const expired = expiring.filter((e) => e.days < 0).length;
  const birthdays = birthdaysBetween(new Date(now.getFullYear(), now.getMonth(), now.getDate()), addDays(now, 30));
  const monthKey = today.slice(0, 7);
  const thisMonth = trips.filter((t) => (tripStart(t) || '').startsWith(monthKey) && t.data.status !== 'Cancelled');
  const ytd = trips.filter((t) => (tripStart(t) || '').startsWith(today.slice(0, 4)) && ['Booked', 'Confirmed', 'In Progress', 'Completed'].includes(t.data.status));
  const ytdMargin = ytd.reduce((s, t) => s + tripMoney(t).margin, 0);
  const ytdRevenue = ytd.reduce((s, t) => s + tripMoney(t).price, 0);
  const owed = trips.filter((t) => t.data.status !== 'Cancelled' && t.data.quotePrice && tripMoney(t).balance > 0 && ['Booked', 'Confirmed', 'In Progress', 'Completed'].includes(t.data.status));
  const attention = upcoming.filter((t) => ACTIVE_STATUSES.includes(t.data.status)).map((t) => ({ t, w: tripWarnings(t) })).filter((x) => x.w.length);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="sub" style={{ marginTop: 0, marginBottom: 4 }}>{fmtLong(now)}</div>
          <h1>{greeting}{userName ? `, ${userName.split(' ')[0]}` : ''}</h1>
        </div>
        <div className="actions">
          <button className="btn" onClick={() => setAdding('reminders')}><Icon name="BellPlus" size={17} />Reminder</button>
          <button className="btn primary" onClick={() => setAdding('trips')}><Icon name="Plus" size={17} />New trip</button>
        </div>
      </div>

      <div className="grid four">
        <a className="card stat" {...linkProps('/trips')}>
          <span className="label"><span className="icon-tile" style={{ width: 26, height: 26 }}><Icon name="Plane" size={15} /></span>Next 7 days</span>
          <span className="value">{next7.length}</span><span className="hint">{upcoming.length} trips in the next 45 days</span>
        </a>
        <a className="card stat" {...linkProps('/calendar')}>
          <span className="label"><span className="icon-tile blue" style={{ width: 26, height: 26 }}><Icon name="BellRing" size={15} /></span>Reminders</span>
          <span className="value">{due.length}</span><span className="hint" style={overdue ? { color: 'var(--red)' } : undefined}>{overdue ? `${overdue} overdue` : 'due in the next 2 days'}</span>
        </a>
        <a className="card stat" {...linkProps('/crew')}>
          <span className="label"><span className="icon-tile orange" style={{ width: 26, height: 26 }}><Icon name="BadgeAlert" size={15} /></span>Expiring</span>
          <span className="value">{expiring.length}</span><span className="hint" style={expired ? { color: 'var(--red)' } : undefined}>{expired ? `${expired} already expired` : `within ${settings.expiringDays || 90} days`}</span>
        </a>
        <div className="card stat">
          <span className="label"><span className="icon-tile purple" style={{ width: 26, height: 26 }}><Icon name="TrendingUp" size={15} /></span>Margin this year</span>
          <span className="value">{money(ytdMargin)}</span><span className="hint">{money(ytdRevenue)} booked · {thisMonth.length} trips this month</span>
        </div>
      </div>

      {attention.length > 0 && (
        <>
          <h2 className="section">Needs attention</h2>
          <div className="list">
            {attention.slice(0, 6).map(({ t, w }) => (
              <a key={t.id} className="row" {...linkProps(recordPath(t))}>
                <div className="icon-tile orange"><Icon name="TriangleAlert" size={17} /></div>
                <div className="grow"><div className="t">{tripRoute(t)} · {relDay(tripStart(t))}</div><div className="s">{w.map((x) => x.text).join(' · ')}</div></div>
                <Icon name="ChevronRight" size={18} className="chev" />
              </a>
            ))}
          </div>
        </>
      )}

      <div className="grid two stack-md" style={{ marginTop: 16, alignItems: 'start' }}>
        <div>
          <h2 className="section" style={{ marginTop: 14 }}>Upcoming trips<a className="more" {...linkProps('/trips')}>See all</a></h2>
          <div className="list">
            {upcoming.slice(0, 7).map((t) => <TripRow key={t.id} t={t} />)}
            {!upcoming.length && <Empty icon="Plane">No trips in the next 45 days.</Empty>}
          </div>

          <h2 className="section">Expiring certifications & documents</h2>
          <div className="list">
            {expiring.slice(0, 8).map((e, i) => (
              <a key={i} className="row has-avatar" {...linkProps(recordPath(e.rec))}>
                <Avatar name={titleOf(e.rec)} />
                <div className="grow"><div className="t">{titleOf(e.rec)}</div><div className="s">{e.label} · {fmtDate(e.date)}</div></div>
                <span className={cls('pill', e.days < 0 || e.days <= 30 ? 'red' : 'orange')}>{e.days < 0 ? 'Expired' : e.days === 0 ? 'Today' : `${e.days} days`}</span>
              </a>
            ))}
            {!expiring.length && <Empty icon="BadgeCheck">Nothing expires in the next {settings.expiringDays || 90} days.</Empty>}
          </div>
        </div>

        <div>
          <h2 className="section" style={{ marginTop: 14 }}>To do<a className="more" {...linkProps('/calendar')}>Calendar</a></h2>
          <div className="list">
            {due.slice(0, 8).map((r) => <ReminderRow key={r.id} r={r} />)}
            {!due.length && <Empty icon="CircleCheckBig">You’re all caught up.</Empty>}
          </div>

          <h2 className="section">Birthdays</h2>
          <div className="list">
            {birthdays.slice(0, 6).map((b) => (
              <a key={b.rec.id + b.date} className="row has-avatar" {...linkProps(recordPath(b.rec))}>
                <Avatar name={titleOf(b.rec)} />
                <div className="grow"><div className="t">{titleOf(b.rec)}</div><div className="s">Turns {b.turning} · {relDay(b.date)}</div></div>
                <Icon name="Cake" size={18} color="var(--purple)" />
              </a>
            ))}
            {!birthdays.length && <Empty icon="Cake">No birthdays in the next 30 days.</Empty>}
          </div>

          {owed.length > 0 && (
            <>
              <h2 className="section">Balances due</h2>
              <div className="list">
                {owed.slice(0, 6).map((t) => (
                  <a key={t.id} className="row" {...linkProps(recordPath(t))}>
                    <div className="grow"><div className="t">{titleOf(get(t.data.clientId)) || t.data.tripNumber}</div><div className="s">{t.data.tripNumber} · {tripRoute(t)}{t.data.paymentDue ? ` · due ${fmtDate(t.data.paymentDue)}` : ''}</div></div>
                    <span style={{ fontWeight: 600, color: t.data.paymentDue && t.data.paymentDue < today ? 'var(--red)' : 'var(--orange)' }}>{money(tripMoney(t).balance)}</span>
                  </a>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
      {adding && <EditSheet type={adding} record={null} onClose={() => setAdding(null)} onSaved={(rec) => adding === 'trips' && navigate(recordPath(rec))} />}
    </div>
  );
}

function dayPlus(n) {
  const d = addDays(new Date(), n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function TripRow({ t }) {
  const client = get(t.data.clientId);
  const start = tripStart(t);
  const pax = t.data.passengerIds?.length;
  return (
    <a className="row" {...linkProps(recordPath(t))}>
      <div style={{ width: 50, textAlign: 'center', flexShrink: 0 }}>
        <div style={{ fontSize: 12, color: 'var(--accent-hi)', fontWeight: 600, textTransform: 'uppercase' }}>{new Date(start.slice(0, 10) + 'T12:00').toLocaleDateString(undefined, { month: 'short' })}</div>
        <div style={{ fontSize: 24, fontWeight: 700, lineHeight: 1.1 }}>{Number(start.slice(8, 10))}</div>
      </div>
      <div className="grow">
        <div className="t">{tripRoute(t) || 'No legs'}</div>
        <div className="s">{[client && titleOf(client), fmtTime(start), pax && `${pax} pax`, titleOf(get(t.data.aircraftId))].filter(Boolean).join(' · ')}</div>
      </div>
      <StatusPill status={t.data.status} />
      <Icon name="ChevronRight" size={18} className="chev" />
    </a>
  );
}
