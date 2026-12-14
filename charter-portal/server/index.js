// Charter Portal server. Run with `npm start`; see README.md for Tailscale setup.
import express from 'express';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import QRCode from 'qrcode';
import {
  db, DATA_DIR, KEY_FILE, changesSince, createRecord, updateRecord, deleteRecord, patchRecord, getRecord, getPlain,
  getRow, typeOf, currentSeq, audit, readAudit, httpError, saveBlob, readBlob, ensureSettings, backupNow, getMeta, listPlain,
} from './db.js';
import * as auth from './auth.js';
import * as notify from './notify.js';
import { searchAirports, airportByIcao } from './airports.js';
import { ENTITIES, sensitiveFields, nextRepeat } from '../shared/schema.js';

const PORT = Number(process.env.PORT || 8080);
// Loopback only by default: Tailscale Serve is the only way in. Never bind 0.0.0.0 on a laptop.
const HOST = process.env.PORTAL_HOST || '127.0.0.1';
// Optional: only these Tailscale logins (comma separated), e.g. "you@icloud.com".
const TS_USERS = (process.env.PORTAL_TAILSCALE_USERS || '').split(',').map((s) => s.trim().toLowerCase()).filter(Boolean);
const EXTRA_HOSTS = (process.env.PORTAL_HOSTS || '').split(',').map((s) => s.trim().toLowerCase()).filter(Boolean);
const DIST = path.join(import.meta.dirname, '..', 'dist');

ensureSettings();
auth.cleanupSessions();

const app = express();
app.disable('x-powered-by');
app.set('etag', false);
app.set('query parser', 'simple');

// ---------- 1. network gate: this computer or the tailnet only ----------
const isTailnetIp = (ip) => {
  const v4 = ip.replace(/^::ffff:/, '');
  const m = /^100\.(\d+)\./.exec(v4);
  if (m && +m[1] >= 64 && +m[1] <= 127) return true; // 100.64.0.0/10
  return /^fd7a:115c:a1e0:/i.test(ip);
};
const hostAllowed = (host) => {
  const h = String(host || '').toLowerCase().replace(/:\d+$/, '').replace(/^\[|\]$/g, '');
  return h === 'localhost' || h === '127.0.0.1' || h === '::1' || h.endsWith('.ts.net') || isTailnetIp(h) || EXTRA_HOSTS.includes(h);
};
app.use((req, res, next) => {
  const ip = String(req.socket.remoteAddress || '');
  if (!auth.isLoopback(req) && !isTailnetIp(ip)) return res.status(403).type('text').send('Forbidden');
  // Blocks DNS-rebinding: the browser must have asked for this portal by one of its own names.
  if (!hostAllowed(req.headers.host)) return res.status(421).type('text').send('Unknown host');
  if (TS_USERS.length) {
    const login = auth.isLoopback(req) ? String(req.headers['tailscale-user-login'] || '').toLowerCase() : '';
    const viaServe = auth.isLoopback(req) && req.headers['tailscale-user-login'] != null;
    const localBrowser = auth.isLoopback(req) && !req.headers['x-forwarded-for'];
    if (!(viaServe && TS_USERS.includes(login)) && !localBrowser) return res.status(403).type('text').send('This Tailscale account is not allowed');
  }
  next();
});

// ---------- 2. security headers ----------
app.use((req, res, next) => {
  res.set({
    'Content-Security-Policy': [
      "default-src 'self'", "script-src 'self'", "style-src 'self'", "img-src 'self' data: blob:",
      "font-src 'self'", "connect-src 'self'", "worker-src 'self'", "manifest-src 'self'",
      "object-src 'none'", "base-uri 'none'", "frame-ancestors 'none'", "form-action 'self'",
    ].join('; '),
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'no-referrer',
    'Cross-Origin-Opener-Policy': 'same-origin',
    'Cross-Origin-Resource-Policy': 'same-origin',
    'Permissions-Policy': 'geolocation=(), microphone=(), camera=(), payment=(), usb=(), interest-cohort=()',
    'X-Robots-Tag': 'noindex, nofollow',
  });
  if (/\.ts\.net(:\d+)?$/i.test(req.headers.host || '')) res.set('Strict-Transport-Security', 'max-age=31536000');
  next();
});

// ---------- 3. API basics: no caching, CSRF guard, session ----------
app.use('/api', (req, res, next) => {
  res.set('Cache-Control', 'no-store');
  if (!['GET', 'HEAD'].includes(req.method)) {
    // Browsers can't send a custom header cross-site without CORS (which we never allow).
    if (req.headers['x-portal'] !== '1') return res.status(403).json({ error: 'Missing request header' });
    const origin = req.headers.origin;
    if (origin) {
      let host = null;
      try { host = new URL(origin).host; } catch { /* "null" or junk */ }
      if (host !== req.headers.host) return res.status(403).json({ error: 'Cross-site request refused' });
    }
  }
  next();
});
app.use('/api', auth.loadSession);
app.use('/api', express.json({ limit: '1mb' }));

const wrap = (fn) => async (req, res, next) => {
  try {
    const out = await fn(req, res);
    if (!res.headersSent) res.json(out ?? { ok: true });
  } catch (e) {
    next(e);
  }
};

function requireFull(req, res, next) {
  const s = req.session;
  if (!s) return res.status(401).json({ error: 'Signed out', signedOut: true });
  if (s.stage !== 'full') return res.status(401).json({ error: 'Finish signing in', stage: s.stage });
  if (s.locked) return res.status(401).json({ error: 'Locked', locked: true });
  next();
}
function requireAdmin(req, res, next) {
  if (req.session?.role !== 'admin') return res.status(403).json({ error: 'Only an administrator can do this' });
  next();
}

// ---------- 4. sign-in ----------
app.get('/api/auth/state', wrap((req) => {
  const s = req.session;
  return {
    setupNeeded: auth.userCount() === 0,
    stage: s?.stage ?? null,
    locked: !!s?.locked,
    user: s ? { id: s.userId, name: s.name, username: s.username, role: s.role } : null,
    idleMinutes: auth.idleMinutes(),
  };
}));
app.post('/api/auth/setup', wrap((req, res) => auth.setupFirstUser(req, res, req.body)));
app.post('/api/auth/login', wrap((req, res) => auth.login(req, res, req.body)));
app.post('/api/auth/verify', wrap(async (req) => {
  const out = auth.verifySecondFactor(req, req.body);
  notify.pushToAll({ title: 'New sign-in', body: `${req.session.device} signed in to the portal.`, url: '/settings', tag: 'signin' }, null, { exceptSession: req.session.id }).catch(() => {});
  return out;
}));
app.post('/api/auth/enroll/start', wrap(async (req) => {
  if (req.session?.stage === 'full' && req.session.locked) throw httpError(401, 'Locked', { locked: true });
  const { secret, url } = auth.beginEnroll(req);
  const qr = await QRCode.toString(url, { type: 'svg', margin: 1, color: { dark: '#000000', light: '#ffffff' } });
  return { secret: secret.replace(/(.{4})/g, '$1 ').trim(), url, qr: `data:image/svg+xml;base64,${Buffer.from(qr).toString('base64')}` };
}));
app.post('/api/auth/enroll/confirm', wrap((req) => auth.confirmEnroll(req, req.body)));
app.post('/api/auth/unlock', wrap((req) => auth.unlock(req, req.body)));
app.post('/api/auth/logout', wrap((req, res) => {
  if (req.session) audit(req.session.userId, 'sign-out', { detail: req.session.device, ip: auth.clientIp(req) });
  auth.logout(req, res);
}));
app.post('/api/auth/active', requireFull, wrap((req) => auth.touch(req)));
app.post('/api/auth/lock', requireFull, wrap((req) => {
  db.prepare("UPDATE sessions SET last_active = '2000-01-01T00:00:00.000Z' WHERE id = ?").run(req.session.id);
  closeStreams((c) => c.sessionId === req.session.id);
}));
app.post('/api/auth/password', requireFull, wrap((req) => auth.changePassword(req, req.body)));
app.get('/api/auth/sessions', requireFull, wrap((req) => ({
  current: req.session.id,
  sessions: auth.listSessions(req.session.userId),
  push: db.prepare('SELECT session_id FROM push_subs WHERE user_id = ?').all(req.session.userId).map((r) => r.session_id),
})));
app.delete('/api/auth/sessions/:id', requireFull, wrap((req) => {
  const row = db.prepare('SELECT * FROM sessions WHERE id = ? AND user_id = ?').get(req.params.id, req.session.userId);
  if (!row) throw httpError(404, 'No such session');
  db.prepare('DELETE FROM push_subs WHERE session_id = ?').run(row.id);
  db.prepare('DELETE FROM sessions WHERE id = ?').run(row.id);
  closeStreams((c) => c.sessionId === row.id);
  audit(req.session.userId, 'device-signed-out', { detail: row.device, ip: auth.clientIp(req) });
}));

// ---------- 5. users & audit (administrators) ----------
app.get('/api/users', requireFull, requireAdmin, wrap(() => ({
  users: db.prepare('SELECT id, username, name, role, disabled, created_at, totp_secret IS NOT NULL AS has2fa FROM users ORDER BY created_at').all(),
})));
app.post('/api/users', requireFull, requireAdmin, wrap((req) => {
  auth.confirmPassword(req, req.body.confirmPassword);
  const id = auth.createUser(req.body);
  audit(req.session.userId, 'user-added', { detail: `${req.body.username} (${req.body.role || 'admin'})`, ip: auth.clientIp(req) });
  return { id };
}));
app.patch('/api/users/:id', requireFull, requireAdmin, wrap((req) => {
  auth.confirmPassword(req, req.body.confirmPassword);
  const u = db.prepare('SELECT * FROM users WHERE id = ?').get(req.params.id);
  if (!u) throw httpError(404, 'No such user');
  if (u.id === req.session.userId) throw httpError(400, 'You cannot change your own account here');
  if ('disabled' in req.body) {
    db.prepare('UPDATE users SET disabled = ? WHERE id = ?').run(req.body.disabled ? 1 : 0, u.id);
    if (req.body.disabled) {
      db.prepare('DELETE FROM sessions WHERE user_id = ?').run(u.id);
      closeStreams((c) => c.userId === u.id);
    }
    audit(req.session.userId, req.body.disabled ? 'user-disabled' : 'user-enabled', { detail: u.username, ip: auth.clientIp(req) });
  }
  if (req.body.reset2fa) {
    db.prepare("UPDATE users SET totp_secret = NULL, totp_last = 0, recovery = '[]' WHERE id = ?").run(u.id);
    db.prepare('DELETE FROM sessions WHERE user_id = ?').run(u.id);
    closeStreams((c) => c.userId === u.id);
    audit(req.session.userId, 'user-2fa-reset', { detail: u.username, ip: auth.clientIp(req) });
  }
  if (req.body.newPassword) {
    auth.checkNewPassword(req.body.newPassword, u.username);
    db.prepare('UPDATE users SET pass_hash = ? WHERE id = ?').run(auth.hashPassword(req.body.newPassword), u.id);
    db.prepare('DELETE FROM sessions WHERE user_id = ?').run(u.id);
    closeStreams((c) => c.userId === u.id);
    audit(req.session.userId, 'user-password-reset', { detail: u.username, ip: auth.clientIp(req) });
  }
}));
app.get('/api/audit', requireFull, requireAdmin, wrap((req) => {
  const limit = Math.min(Number(req.query.limit) || 200, 1000);
  return { entries: readAudit(limit) };
}));

// ---------- 6. records & live sync ----------
app.get('/api/changes', requireFull, wrap((req) => {
  const since = Math.max(0, Number(req.query.since) || 0);
  return { seq: currentSeq(), full: since === 0, records: changesSince(since) };
}));

const EDITABLE = (type) => type in ENTITIES || type === 'settings';
const assistantBlocked = (req, type) => req.session.role !== 'admin' && type === 'settings';

app.post('/api/records', requireFull, wrap((req) => {
  const { type, data, id } = req.body || {};
  if (!EDITABLE(type) || type === 'settings') throw httpError(400, 'Unknown record type');
  const rec = createRecord(type, data, req.session.userId, id || undefined);
  changed();
  return rec;
}));
app.put('/api/records/:id', requireFull, wrap((req) => {
  const type = typeOf(req.params.id);
  if (!type || !EDITABLE(type)) throw httpError(404, 'This record no longer exists');
  if (assistantBlocked(req, type)) throw httpError(403, 'Only an administrator can change settings');
  const rec = updateRecord(req.params.id, req.body?.data, req.session.userId, req.body?.baseVersion);
  changed();
  return rec;
}));
app.delete('/api/records/:id', requireFull, wrap((req) => {
  const type = typeOf(req.params.id);
  if (!type) return { removed: [] };
  if (req.session.role !== 'admin' && type !== 'reminders') throw httpError(403, 'Only an administrator can delete records');
  const removed = deleteRecord(req.params.id, req.session.userId) || [];
  changed();
  return { removed };
}));

// Reveal one sensitive value (passport number…). Logged.
app.post('/api/records/:id/reveal', requireFull, requireAdmin, wrap((req) => {
  const type = typeOf(req.params.id);
  const field = String(req.body?.field || '');
  if (!type || !sensitiveFields(type).includes(field)) throw httpError(400, 'Nothing to reveal');
  const data = getPlain(req.params.id);
  audit(req.session.userId, 'reveal', { recordId: req.params.id, type, detail: `${ENTITIES[type].title(data)}: ${field}`, ip: auth.clientIp(req) });
  return { value: data[field] ?? '' };
}));

// Passenger manifest with passport details, for the trip sheet. Logged.
app.post('/api/trips/:id/manifest', requireFull, requireAdmin, wrap((req) => {
  if (typeOf(req.params.id) !== 'trips') throw httpError(404, 'No such trip');
  const trip = getPlain(req.params.id);
  const people = {};
  for (const pid of [...(trip.passengerIds || []), ...(trip.crewIds || [])]) {
    const t = typeOf(pid);
    if (!t) continue;
    const d = getPlain(pid);
    people[pid] = Object.fromEntries(sensitiveFields(t).map((k) => [k, d[k] ?? '']));
  }
  audit(req.session.userId, 'manifest', { recordId: req.params.id, type: 'trips', detail: `${trip.tripNumber} — ${Object.keys(people).length} people`, ip: auth.clientIp(req) });
  return { people };
}));

// Complete a reminder; repeating ones move to their next date.
app.post('/api/reminders/:id/complete', requireFull, wrap((req) => {
  if (typeOf(req.params.id) !== 'reminders') throw httpError(404, 'No such reminder');
  const r = getPlain(req.params.id);
  const undo = req.body?.undo === true;
  const rec = !undo && r.repeat && r.repeat !== 'Never'
    ? patchRecord(req.params.id, { dueAt: nextRepeat(r.dueAt, r.repeat), notifiedFor: null, done: false }, req.session.userId)
    : patchRecord(req.params.id, { done: !undo, doneAt: undo ? null : new Date().toISOString() }, req.session.userId);
  changed();
  return rec;
}));

// Airport lookup (built-in list of ~9,000 jet-capable airports) and adding one to your directory.
app.get('/api/airports/search', requireFull, wrap((req) => ({ results: searchAirports(String(req.query.q || '')) })));
app.post('/api/airports/adopt', requireFull, wrap((req) => {
  const a = airportByIcao(String(req.body?.icao || ''));
  if (!a) throw httpError(404, 'Unknown airport');
  const existing = listPlain('airports').find((x) => x.data.icao === a.icao);
  if (existing) return getRecord(existing.id);
  const rec = createRecord('airports', a, req.session.userId);
  changed();
  return rec;
}));

// ---------- 7. attachments (encrypted on disk) ----------
const FILE_TYPES = {
  'application/pdf': 'pdf', 'image/jpeg': 'jpg', 'image/png': 'png', 'image/heic': 'heic', 'image/heif': 'heif', 'image/webp': 'webp',
  'text/plain': 'txt', 'text/csv': 'csv',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'xlsx',
};
const INLINE = new Set(['application/pdf', 'image/jpeg', 'image/png', 'image/webp']);
app.post('/api/files', requireFull, express.raw({ type: () => true, limit: '20mb' }), wrap((req) => {
  const recordId = String(req.query.recordId || '');
  const parentType = typeOf(recordId);
  if (!parentType || !(parentType in ENTITIES)) throw httpError(400, 'Attach files to a saved record');
  const mime = String(req.headers['content-type'] || '').split(';')[0].toLowerCase();
  if (!FILE_TYPES[mime]) throw httpError(415, 'Use PDF, photos (JPEG, PNG, HEIC), Word, Excel or text files');
  if (!Buffer.isBuffer(req.body) || !req.body.length) throw httpError(400, 'Empty file');
  const name = String(req.query.name || `file.${FILE_TYPES[mime]}`).replace(/[^\w .()-]/g, '_').slice(0, 120);
  const label = String(req.query.label || '').slice(0, 60);
  const id = crypto.randomUUID();
  saveBlob(id, req.body);
  const rec = createRecord('files', { recordId, name, mime, size: req.body.length, label }, req.session.userId, id);
  changed();
  return rec;
}));
app.get('/api/files/:id', requireFull, (req, res, next) => {
  try {
    const row = getRow(req.params.id);
    if (!row || row.deleted || row.type !== 'files') throw httpError(404, 'File not found');
    const meta = getPlain(row.id);
    const buf = readBlob(row.id);
    const inline = req.query.inline === '1' && INLINE.has(meta.mime);
    audit(req.session.userId, 'file-opened', { recordId: row.id, type: 'files', detail: meta.name, ip: auth.clientIp(req) });
    res.set({
      'Content-Type': meta.mime,
      'Content-Disposition': `${inline ? 'inline' : 'attachment'}; filename="${meta.name.replace(/"/g, '')}"`,
      'Content-Security-Policy': "sandbox; default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; plugin-types application/pdf",
      'Cache-Control': 'no-store',
    });
    res.send(buf);
  } catch (e) {
    next(e);
  }
});

// ---------- 8. notifications ----------
app.get('/api/push/key', requireFull, wrap(() => ({ key: notify.publicKey() })));
app.post('/api/push/subscribe', requireFull, wrap((req) => notify.saveSubscription(req.session, req.body, req.headers.origin)));
app.post('/api/push/unsubscribe', requireFull, wrap((req) => notify.removeSubscription(String(req.body?.endpoint || ''))));
app.post('/api/push/test', requireFull, wrap(async () => ({
  sent: await notify.pushToAll({ title: 'Notifications are on', body: 'Reminders will arrive on this device.', url: '/settings', tag: 'test' }),
})));

// ---------- 9. backups ----------
app.get('/api/backup/info', requireFull, requireAdmin, wrap(() => ({
  lastBackup: getMeta('lastBackup'), dataDir: DATA_DIR, keyFile: process.env.PORTAL_KEY ? '(from PORTAL_KEY)' : KEY_FILE,
})));
app.post('/api/backup/download', requireFull, requireAdmin, (req, res, next) => {
  try {
    auth.confirmPassword(req, req.body?.password);
    const file = backupNow();
    audit(req.session.userId, 'backup-downloaded', { detail: path.basename(file), ip: auth.clientIp(req) });
    res.set({ 'Content-Type': 'application/octet-stream', 'Content-Disposition': `attachment; filename="${path.basename(file)}"` });
    res.send(fs.readFileSync(file));
  } catch (e) {
    next(e);
  }
});

// ---------- 10. live updates (Server-Sent Events) ----------
const streams = new Set();
function changed() {
  const seq = currentSeq();
  for (const c of streams) {
    if (!auth.isSessionUsable(c.sessionId)) {
      c.res.write('event: locked\ndata: {}\n\n');
      c.res.end();
      streams.delete(c);
    } else {
      c.res.write(`event: seq\ndata: ${seq}\n\n`);
    }
  }
}
function closeStreams(match) {
  for (const c of streams) {
    if (match(c)) {
      c.res.write('event: locked\ndata: {}\n\n');
      c.res.end();
      streams.delete(c);
    }
  }
}
app.get('/api/stream', requireFull, (req, res) => {
  res.set({ 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store', Connection: 'keep-alive', 'X-Accel-Buffering': 'no' });
  res.flushHeaders();
  res.write(`retry: 3000\nevent: seq\ndata: ${currentSeq()}\n\n`);
  const client = { res, sessionId: req.session.id, userId: req.session.userId };
  streams.add(client);
  req.on('close', () => streams.delete(client));
});
setInterval(() => {
  for (const c of streams) {
    if (!auth.isSessionUsable(c.sessionId)) closeStreams((x) => x === c);
    else c.res.write(': ping\n\n');
  }
}, 20e3);

// ---------- 11. the app itself ----------
app.use('/api', (_req, res) => res.status(404).json({ error: 'Not found' }));
if (fs.existsSync(DIST)) {
  app.use('/assets', express.static(path.join(DIST, 'assets'), { immutable: true, maxAge: '1y', index: false }));
  app.use(express.static(DIST, { index: false, maxAge: 0, setHeaders: (res) => res.set('Cache-Control', 'no-cache') }));
  app.get(/^\/(?!api\/).*/, (_req, res) => res.set('Cache-Control', 'no-cache').sendFile(path.join(DIST, 'index.html')));
} else {
  app.get('/', (_req, res) => res.type('text').send('Run "npm run build" first, then restart the server.'));
}

app.use((err, req, res, _next) => {
  const status = err.status || err.statusCode || 500;
  if (status >= 500) console.error('[error]', req.method, req.path, err);
  const body = { error: status >= 500 ? 'Something went wrong on the server' : err.message };
  for (const k of ['current', 'locked', 'signedOut', 'stage']) if (err[k] !== undefined) body[k] = err[k];
  if (!res.headersSent) res.status(status).json(body);
});

// ---------- start ----------
export function start() {
  const code = auth.prepareSetupCode();
  const server = app.listen(PORT, HOST, () => {
    console.log(`\nCharter Portal is running on http://${HOST === '127.0.0.1' ? 'localhost' : HOST}:${PORT}`);
    console.log(`Data: ${DATA_DIR}`);
    console.log(`Key:  ${process.env.PORTAL_KEY ? '(PORTAL_KEY)' : KEY_FILE}`);
    if (code) {
      console.log('\n  ┌───────────────────────────────────────────┐');
      console.log(`  │  First-time setup code:  ${code.slice(0, 4)} ${code.slice(4)}        │`);
      console.log('  └───────────────────────────────────────────┘');
    }
    if (HOST !== '127.0.0.1' && HOST !== '::1' && HOST !== 'localhost') {
      console.warn(`\n[security] Listening on ${HOST}. Only Tailscale addresses are accepted, but loopback with "tailscale serve" is safer.`);
    }
    console.log('\nOpen it from your other devices with Tailscale: see README.md ("Reach it from your iPhone and iPad").\n');
  });
  server.requestTimeout = 60e3;
  server.headersTimeout = 20e3;
  notify.startScheduler(changed);
  // Daily backup, plus one at start.
  const backup = () => { try { backupNow(); } catch (e) { console.error('[backup]', e.message); } };
  backup();
  setInterval(backup, 24 * 3600e3);
  setInterval(() => auth.cleanupSessions(), 3600e3);
  return server;
}

export { app };
if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(import.meta.filename)) start();
