// Formatting and the calculations the Overview, Calendar and Trip pages share.
import { ENTITIES, fieldsOf, parseLocal, toLocalString, firstLegDate, lastLegDate } from '../shared/schema.js';
import { all, get } from './store.js';

export const todayStr = () => toLocalString(new Date(), false);
export const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
export const dayStr = (d) => toLocalString(d, false);

export function titleOf(rec) {
  if (!rec) return '';
  const e = ENTITIES[rec.type];
  try { return e ? e.title(rec.data) : rec.data?.name || ''; } catch { return ''; }
}
export function subtitleOf(rec) {
  const e = ENTITIES[rec?.type];
  try { return e?.subtitle ? e.subtitle(rec.data) : ''; } catch { return ''; }
}

const fmt = (opts) => new Intl.DateTimeFormat(undefined, opts);
const F = {
  date: fmt({ month: 'short', day: 'numeric', year: 'numeric' }),
  dateNoYear: fmt({ weekday: 'short', month: 'short', day: 'numeric' }),
  long: fmt({ weekday: 'long', month: 'long', day: 'numeric' }),
  time: fmt({ hour: 'numeric', minute: '2-digit' }),
  month: fmt({ month: 'long', year: 'numeric' }),
};
export function fmtDate(s, { weekday = false } = {}) {
  const d = parseLocal(s);
  if (!d) return '';
  if (weekday) return F.dateNoYear.format(d) + (d.getFullYear() !== new Date().getFullYear() ? `, ${d.getFullYear()}` : '');
  return F.date.format(d);
}
export const fmtTime = (s) => (s && s.length > 10 ? F.time.format(parseLocal(s)) : '');
export const fmtDateTime = (s) => [fmtDate(s, { weekday: true }), fmtTime(s)].filter(Boolean).join(' · ');
export const fmtLong = (d) => F.long.format(d);
export const fmtMonth = (d) => F.month.format(d);

export function relDay(s) {
  const d = parseLocal(s);
  if (!d) return '';
  const a = new Date(); a.setHours(0, 0, 0, 0);
  const b = new Date(d); b.setHours(0, 0, 0, 0);
  const n = Math.round((b - a) / 86400e3);
  if (n === 0) return 'Today';
  if (n === 1) return 'Tomorrow';
  if (n === -1) return 'Yesterday';
  if (n > 1 && n < 7) return `In ${n} days`;
  if (n < 0 && n > -7) return `${-n} days ago`;
  return fmtDate(s, { weekday: true });
}
export function daysUntil(s) {
  const d = parseLocal(s);
  if (!d) return null;
  const a = new Date(); a.setHours(0, 0, 0, 0);
  return Math.round((d - a) / 86400e3);
}

export function money(n, { cents = false } = {}) {
  if (n == null || n === '' || Number.isNaN(Number(n))) return '';
  return new Intl.NumberFormat(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: cents ? 2 : 0 }).format(Number(n));
}
export const num = (n) => (n == null || n === '' ? '' : new Intl.NumberFormat().format(Number(n)));

export function age(dob) {
  const d = parseLocal(dob);
  if (!d) return null;
  const now = new Date();
  let a = now.getFullYear() - d.getFullYear();
  if (now.getMonth() < d.getMonth() || (now.getMonth() === d.getMonth() && now.getDate() < d.getDate())) a--;
  return a;
}

export const initials = (name) => String(name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join('');

// ---------- airports & distances ----------
export function airportCode(id) {
  const a = get(id);
  return a ? a.data.icao || a.data.iata || '?' : '';
}
export function distanceNm(fromId, toId) {
  const a = get(fromId)?.data, b = get(toId)?.data;
  if (!a?.lat || !b?.lat) return null;
  const R = 3440.065, rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad, dLon = (b.lon - a.lon) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLon / 2) ** 2;
  return Math.round(2 * R * Math.asin(Math.sqrt(h)));
}
/** Rough block time: great-circle distance at cruise speed, plus 20 min for taxi/climb/descent. */
export function estFlightMinutes(nm, cruiseKts) {
  if (!nm) return null;
  return Math.round((nm / (cruiseKts || 430)) * 60 + 20);
}
export const fmtDuration = (min) => (min == null ? '' : `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, '0')}m`);

// ---------- trips ----------
export const tripStart = (t) => firstLegDate(t.data);
export const tripEnd = (t) => lastLegDate(t.data);
export function tripRoute(t) {
  const legs = t.data.legs || [];
  if (!legs.length) return '';
  const codes = [airportCode(legs[0].from)];
  for (const l of legs) codes.push(airportCode(l.to));
  return codes.filter(Boolean).join(' → ');
}
export function tripMoney(t) {
  const d = t.data;
  const price = Number(d.quotePrice) || 0;
  const cost = (Number(d.operatorCost) || 0) + (Number(d.otherCosts) || 0);
  return { price, cost, margin: price - cost, marginPct: price ? ((price - cost) / price) * 100 : null, balance: price - (Number(d.amountPaid) || 0) };
}
export const ACTIVE_STATUSES = ['Inquiry', 'Quoted', 'Booked', 'Confirmed', 'In Progress'];

export function upcomingTrips(days = 60) {
  const now = toLocalString(new Date());
  const limit = dayStr(addDays(new Date(), days));
  return all('trips')
    .filter((t) => t.data.status !== 'Cancelled' && t.data.status !== 'Completed')
    .filter((t) => { const e = tripEnd(t) || tripStart(t); const s = tripStart(t); return s && s.slice(0, 10) <= limit && (e || s) >= now.slice(0, 10); })
    .sort((a, b) => tripStart(a).localeCompare(tripStart(b)));
}

/** People on a trip: client + passengers. */
export function tripPeople(t) {
  const ids = [...new Set([...(t.data.passengerIds || [])])];
  return ids.map(get).filter(Boolean);
}

/** Things that need attention on a trip. */
export function tripWarnings(t) {
  const out = [];
  const start = tripStart(t);
  if (!start) return out;
  const end = tripEnd(t) || start;
  const sixMonths = dayStr(addDays(parseLocal(end), 183));
  const d = t.data;
  if (d.international) {
    for (const p of tripPeople(t)) {
      const exp = p.data.passportExpiry;
      if (!exp) out.push({ level: 'warn', text: `${titleOf(p)}: no passport expiry on file` });
      else if (exp < end.slice(0, 10)) out.push({ level: 'bad', text: `${titleOf(p)}: passport expires before the trip ends (${fmtDate(exp)})` });
      else if (exp < sixMonths) out.push({ level: 'warn', text: `${titleOf(p)}: passport valid less than 6 months after travel (${fmtDate(exp)})` });
    }
  }
  for (const id of d.crewIds || []) {
    const c = get(id);
    if (!c) continue;
    for (const ex of expiriesOf(c)) {
      if (ex.date < todayStr()) out.push({ level: 'bad', text: `${titleOf(c)}: ${ex.label} expired ${fmtDate(ex.date)}` });
      else if (ex.date <= end.slice(0, 10)) out.push({ level: 'bad', text: `${titleOf(c)}: ${ex.label} expires ${fmtDate(ex.date)}, before the trip ends` });
    }
  }
  const allergies = tripPeople(t).flatMap((p) => p.data.allergies || []);
  if (allergies.length && !(d.catering || []).length && ACTIVE_STATUSES.includes(d.status)) {
    out.push({ level: 'warn', text: `Allergies on board (${[...new Set(allergies)].join(', ')}) and no catering order yet` });
  }
  const days = daysUntil(start);
  if (days != null && days >= 0 && days <= 3 && ACTIVE_STATUSES.includes(d.status)) {
    for (const c of d.catering || []) if (c.status === 'Needed') out.push({ level: 'warn', text: 'Catering still needs ordering' });
    for (const g of d.ground || []) if (g.status === 'Needed') out.push({ level: 'warn', text: 'Ground transport still needs booking' });
    if (!d.aircraftId) out.push({ level: 'warn', text: 'No aircraft assigned' });
  }
  return out;
}

// ---------- expirations ----------
const EXPIRY_TYPES = ['crew', 'clients', 'passengers', 'aircraft', 'operators'];
export function expiriesOf(rec) {
  const out = [];
  for (const f of fieldsOf(rec.type)) {
    if (f.expiry && rec.data[f.key]) out.push({ label: f.label.replace(/ expires?$/i, '').replace(/ expiry$/i, ''), date: rec.data[f.key] });
    if (f.type === 'list') {
      for (const row of rec.data[f.key] || []) {
        for (const sf of f.fields) {
          if (sf.expiry && row[sf.key]) out.push({ label: [row.name, row.detail].filter(Boolean).join(' — ') || f.label, date: row[sf.key] });
        }
      }
    }
  }
  return out;
}
export function allExpiries(days) {
  const limit = dayStr(addDays(new Date(), days));
  const out = [];
  for (const type of EXPIRY_TYPES) {
    for (const rec of all(type)) {
      if (rec.data.status === 'Inactive') continue;
      for (const e of expiriesOf(rec)) if (e.date <= limit) out.push({ ...e, rec, days: daysUntil(e.date) });
    }
  }
  return out.sort((a, b) => a.date.localeCompare(b.date));
}

// ---------- birthdays ----------
export function birthdaysBetween(from, to) {
  const out = [];
  for (const type of ['clients', 'passengers', 'crew']) {
    for (const rec of all(type)) {
      const dob = parseLocal(rec.data.dob);
      if (!dob) continue;
      for (let y = from.getFullYear(); y <= to.getFullYear(); y++) {
        const d = new Date(y, dob.getMonth(), dob.getDate());
        if (d >= from && d <= to) out.push({ rec, date: dayStr(d), turning: y - dob.getFullYear() });
      }
    }
  }
  return out.sort((a, b) => a.date.localeCompare(b.date));
}

export function cls(...xs) {
  return xs.filter(Boolean).join(' ');
}
