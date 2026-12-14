// Notifications: Web Push to every device that turned them on (iPhone/iPad: add the portal to the
// Home Screen first, iOS 16.4+). Payloads are end-to-end encrypted to each device by the Web Push
// standard; with "Discreet notifications" on (the default) they carry no names at all, so nothing
// sensitive shows on a lock screen. A scheduler fires due reminders and the morning summary.
import * as webpush from 'web-push';
import { db, getMeta, setMeta, nowIso, listPlain, patchRecord, settings, typeOf, getPlain, sealSecret, openSecret } from './db.js';
import { ENTITIES, NOTIFY_OFFSET_MIN, parseLocal, fieldsOf, toLocalString } from '../shared/schema.js';

// The signing key for notifications is stored encrypted like everything else.
let vapid = getMeta('vapid');
if (typeof vapid === 'string') vapid = JSON.parse(openSecret(vapid, 'vapid'));
if (!vapid) {
  vapid = webpush.generateVAPIDKeys();
  setMeta('vapid', sealSecret(JSON.stringify(vapid), 'vapid'));
}
export const publicKey = () => vapid.publicKey;

export function saveSubscription(session, sub, origin) {
  if (!sub?.endpoint || !/^https:\/\//.test(sub.endpoint) || !sub.keys?.p256dh || !sub.keys?.auth) throw Object.assign(new Error('Bad subscription'), { status: 400 });
  db.prepare(`INSERT INTO push_subs (endpoint, user_id, session_id, keys, device, created_at) VALUES (?, ?, ?, ?, ?, ?)
    ON CONFLICT(endpoint) DO UPDATE SET user_id = excluded.user_id, session_id = excluded.session_id, keys = excluded.keys, device = excluded.device`)
    .run(String(sub.endpoint).slice(0, 1000), session.userId, session.id, JSON.stringify({ p256dh: sub.keys.p256dh, auth: sub.keys.auth }), session.device, nowIso());
  // Apple's push service wants a real https: or mailto: contact in the signed token.
  if (origin && /^https:\/\/[^/]+$/.test(origin)) setMeta('vapidSubject', origin);
}

export const removeSubscription = (endpoint) => db.prepare('DELETE FROM push_subs WHERE endpoint = ?').run(endpoint);

/** payload: { title, body, url, tag } ; discreet: { title, body } used when discreet mode is on. */
export async function pushToAll(payload, discreet, { exceptSession } = {}) {
  const subject = getMeta('vapidSubject', 'mailto:portal@localhost.invalid');
  const useDiscreet = settings().discreetNotifications !== false && discreet;
  const body = JSON.stringify(useDiscreet ? { ...payload, ...discreet } : payload);
  // Only devices whose session is still signed in.
  const subs = db.prepare('SELECT p.* FROM push_subs p JOIN sessions s ON s.id = p.session_id WHERE s.expires_at > ?').all(nowIso())
    .filter((s) => s.session_id !== exceptSession);
  let sent = 0;
  await Promise.all(subs.map(async (s) => {
    try {
      await webpush.sendNotification({ endpoint: s.endpoint, keys: JSON.parse(s.keys) }, body, {
        vapidDetails: { subject, publicKey: vapid.publicKey, privateKey: vapid.privateKey },
        TTL: 3600, urgency: 'high', timeout: 10000,
      });
      sent++;
    } catch (e) {
      if (e.statusCode === 404 || e.statusCode === 410) removeSubscription(s.endpoint);
      else console.warn('[push] failed:', e.statusCode || '', e.body || e.message);
    }
  }));
  return sent;
}

// ---------- scheduler ----------
export function startScheduler(onChange) {
  let running = false;
  const tick = async () => {
    if (running) return;
    running = true;
    try {
      await fireReminders(onChange);
      await morningDigest();
    } catch (e) {
      console.error('[scheduler]', e);
    } finally {
      running = false;
    }
  };
  setTimeout(tick, 3000);
  return setInterval(tick, 30e3);
}

async function fireReminders(onChange) {
  const now = Date.now();
  for (const { id, data: d } of listPlain('reminders')) {
    if (d.done || d.notify === false || !d.dueAt || d.notifiedFor === d.dueAt) continue;
    const due = parseLocal(d.dueAt);
    if (!due) continue;
    const fireAt = due.getTime() - (NOTIFY_OFFSET_MIN[d.notifyBefore] || 0) * 60e3;
    if (fireAt > now) continue;
    patchRecord(id, { notifiedFor: d.dueAt });
    onChange();
    if (now - fireAt > 6 * 3600e3) continue; // long past (computer was off): don't ping now
    const aboutType = d.relatedId ? typeOf(d.relatedId) : null;
    const about = aboutType && ENTITIES[aboutType] ? ENTITIES[aboutType].title(getPlain(d.relatedId)) : '';
    const when = due.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
    await pushToAll(
      { title: d.title || 'Reminder', body: [d.kind, about, `due ${when}`].filter(Boolean).join(' · '), url: `/calendar?reminder=${id}`, tag: `reminder-${id}` },
      { title: `${d.kind || 'Reminder'} reminder`, body: `Due ${when}. Open the portal for details.` },
    );
  }
}

async function morningDigest() {
  const s = settings();
  if (s.dailyDigest === false) return;
  const now = new Date();
  const today = toLocalString(now, false);
  const [h, m] = String(s.digestTime || '07:30').split(':').map(Number);
  if (getMeta('lastDigest') === today || now.getHours() * 60 + now.getMinutes() < h * 60 + (m || 0)) return;
  setMeta('lastDigest', today);

  let legs = 0;
  for (const { data: t } of listPlain('trips')) {
    if (t.status === 'Cancelled') continue;
    for (const l of t.legs || []) if ((l.departs || '').startsWith(today)) legs++;
  }
  const tasks = listPlain('reminders').filter(({ data: r }) => !r.done && r.dueAt && r.dueAt.slice(0, 10) <= today).length;
  const soon = countExpiring(14);
  const parts = [];
  if (legs) parts.push(`${legs} leg${legs > 1 ? 's' : ''} today`);
  if (tasks) parts.push(`${tasks} reminder${tasks > 1 ? 's' : ''} due`);
  if (soon) parts.push(`${soon} expiring within 2 weeks`);
  if (!parts.length) return;
  const msg = { title: 'Today', body: parts.join(' · '), url: '/', tag: 'digest' };
  await pushToAll(msg, msg); // counts only: no names, fine in discreet mode
}

function countExpiring(days) {
  const today = toLocalString(new Date(), false);
  const limit = toLocalString(new Date(Date.now() + days * 86400e3), false);
  const inRange = (v) => typeof v === 'string' && v >= today && v <= limit;
  let n = 0;
  for (const type of ['clients', 'passengers', 'crew', 'aircraft', 'operators']) {
    const fields = fieldsOf(type);
    for (const { data } of listPlain(type)) {
      for (const f of fields) {
        if (f.expiry && inRange(data[f.key])) n++;
        if (f.type === 'list') for (const row of data[f.key] || []) for (const sf of f.fields) if (sf.expiry && inRange(row[sf.key])) n++;
      }
    }
  }
  return n;
}
