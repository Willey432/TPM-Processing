// Security and sync tests. Run: npm test
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'portal-test-'));
process.env.PORTAL_DATA_DIR = path.join(tmp, 'data');
process.env.PORTAL_KEY_FILE = path.join(tmp, 'key', 'master.key');

let server, base, db, auth, totp;
const PASSWORD = 'correct-horse-battery';

function client() {
  let cookie = '';
  const call = async (method, p, body, headers = {}) => {
    const res = await fetch(base + p, {
      method,
      headers: { 'Content-Type': 'application/json', 'X-Portal': '1', ...(cookie ? { Cookie: cookie } : {}), ...headers },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const set = res.headers.get('set-cookie');
    if (set) cookie = set.split(';')[0];
    const json = await res.json().catch(() => null);
    return { status: res.status, body: json, headers: res.headers };
  };
  return { call, get cookie() { return cookie; } };
}
const nowCode = (secret, offset = 0) => totp.codeAt(secret, Math.floor(Date.now() / 30000) + offset);

let owner, secret;
before(async () => {
  ({ db } = await import('../server/db.js'));
  auth = await import('../server/auth.js');
  totp = await import('../server/totp.js');
  const { app } = await import('../server/index.js');
  auth.prepareSetupCode();
  await new Promise((r) => { server = app.listen(0, '127.0.0.1', r); });
  base = `http://localhost:${server.address().port}`;
});
after(() => {
  server?.close();
  fs.rmSync(tmp, { recursive: true, force: true });
  setTimeout(() => process.exit(0), 50).unref();
});

test('TOTP matches the RFC 6238 test vector', () => {
  const s = totp.base32Encode(Buffer.from('12345678901234567890'));
  assert.equal(totp.codeAt(s, 1), '287082'); // T = 59 s
  assert.equal(totp.codeAt(s, Math.floor(1111111109 / 30)), '081804');
});

test('unknown Host headers are refused (DNS rebinding)', async () => {
  const http = await import('node:http');
  const status = await new Promise((resolve, reject) => {
    http.get({ host: '127.0.0.1', port: server.address().port, path: '/api/auth/state', headers: { Host: 'evil.example.com' } }, (res) => { res.resume(); resolve(res.statusCode); }).on('error', reject);
  });
  assert.equal(status, 421);
});

test('changes need the X-Portal header and a same-site Origin', async () => {
  const c = client();
  assert.equal((await c.call('POST', '/api/auth/login', { username: 'a', password: 'b' }, { 'X-Portal': '' })).status, 403);
  assert.equal((await c.call('POST', '/api/auth/login', { username: 'a', password: 'b' }, { Origin: 'https://evil.example.com' })).status, 403);
});

test('security headers are set', async () => {
  const res = await fetch(base + '/api/auth/state');
  assert.match(res.headers.get('content-security-policy'), /frame-ancestors 'none'/);
  assert.equal(res.headers.get('x-frame-options'), 'DENY');
  assert.equal(res.headers.get('cache-control'), 'no-store');
});

test('the first account needs the setup code', async () => {
  const c = client();
  const bad = await c.call('POST', '/api/auth/setup', { setupCode: '00000000', username: 'owner', name: 'Owner', password: PASSWORD });
  assert.equal(bad.status, 403);
  const code = /(\d{8})/.exec(fs.readFileSync(path.join(process.env.PORTAL_DATA_DIR, 'SETUP-CODE.txt'), 'utf8'))[1];
  const weak = await c.call('POST', '/api/auth/setup', { setupCode: code, username: 'owner', name: 'Owner', password: 'short' });
  assert.equal(weak.status, 400);
  const ok = await c.call('POST', '/api/auth/setup', { setupCode: code, username: 'owner', name: 'Owner', password: PASSWORD });
  assert.equal(ok.status, 200);
  assert.ok(!fs.existsSync(path.join(process.env.PORTAL_DATA_DIR, 'SETUP-CODE.txt')), 'setup code file is removed');
  // No data until the authenticator is set up.
  assert.equal((await c.call('GET', '/api/changes?since=0')).status, 401);
  const start = await c.call('POST', '/api/auth/enroll/start', {});
  secret = start.body.secret.replace(/\s/g, '');
  assert.equal((await c.call('POST', '/api/auth/enroll/confirm', { code: '000000' })).status, 400);
  const conf = await c.call('POST', '/api/auth/enroll/confirm', { code: nowCode(secret) });
  assert.equal(conf.status, 200);
  assert.equal(conf.body.recoveryCodes.length, 10);
  assert.equal((await c.call('GET', '/api/changes?since=0')).status, 200);
  owner = c;
  // Setup can't be repeated.
  assert.equal((await client().call('POST', '/api/auth/setup', { setupCode: code, username: 'x2', password: PASSWORD + 'x' })).status, 403);
});

test('passport numbers are encrypted at rest and masked on devices', async () => {
  const created = await owner.call('POST', '/api/records', { type: 'clients', data: { name: 'Testy McTestface', passportNumber: 'X12345678', allergies: ['Peanuts'] } });
  assert.equal(created.status, 200);
  assert.equal(created.body.data.passportNumber, undefined);
  assert.equal(created.body.masked.passportNumber, '•••• 5678');
  const all = await owner.call('GET', '/api/changes?since=0');
  assert.ok(!JSON.stringify(all.body).includes('X12345678'));
  // Nothing readable in the database file itself — not even names.
  db.exec('PRAGMA wal_checkpoint(TRUNCATE)');
  const raw = fs.readFileSync(path.join(process.env.PORTAL_DATA_DIR, 'portal.db'));
  assert.ok(!raw.includes('X12345678'), 'passport number not in the DB file');
  assert.ok(!raw.includes('McTestface'), 'names not in the DB file');
  assert.ok(!raw.includes('Peanuts'), 'allergies not in the DB file');
  // Reveal works and is logged.
  const rev = await owner.call('POST', `/api/records/${created.body.id}/reveal`, { field: 'passportNumber' });
  assert.equal(rev.body.value, 'X12345678');
  const log = await owner.call('GET', '/api/audit');
  assert.ok(log.body.entries.some((e) => e.action === 'reveal'));
  // An edit that doesn't send the passport number keeps it.
  const upd = await owner.call('PUT', `/api/records/${created.body.id}`, { data: { name: 'Testy McTestface', company: 'ACME' }, baseVersion: created.body.version });
  assert.equal(upd.body.masked.passportNumber, '•••• 5678');
  // A stale edit is refused rather than silently overwriting.
  const stale = await owner.call('PUT', `/api/records/${created.body.id}`, { data: { name: 'Old' }, baseVersion: created.body.version });
  assert.equal(stale.status, 409);
});

test('sign-in needs password AND authenticator code; guessing is throttled', async () => {
  const c = client();
  assert.equal((await c.call('POST', '/api/auth/login', { username: 'owner', password: 'wrong-password-123' })).status, 401);
  const ok = await c.call('POST', '/api/auth/login', { username: 'owner', password: PASSWORD });
  assert.equal(ok.body.stage, 'password');
  assert.equal((await c.call('GET', '/api/changes?since=0')).status, 401, 'password alone gives no data');
  let tries = 0;
  while ((await c.call('POST', '/api/auth/verify', { code: '000001' })).status === 401) tries++;
  assert.ok(tries <= 6, `throttled after ${tries} wrong codes`);
  assert.equal((await c.call('POST', '/api/auth/verify', { code: nowCode(secret) })).status, 429, 'even the right code waits out the lockout');
  auth.resetThrottle();
  assert.equal((await c.call('POST', '/api/auth/verify', { code: nowCode(secret, 1) })).status, 200);
  assert.equal((await c.call('POST', '/api/auth/verify', { code: nowCode(secret, 1) })).status, 400, 'a session is upgraded once');
});

test('idle sessions lock and unlock with the password', async () => {
  const row = db.prepare("SELECT id FROM sessions WHERE stage = 'full' ORDER BY created_at LIMIT 1").get();
  db.prepare("UPDATE sessions SET last_active = '2000-01-01T00:00:00.000Z' WHERE id = ?").run(row.id);
  const res = await owner.call('GET', '/api/changes?since=0');
  assert.equal(res.status, 401);
  assert.equal(res.body.locked, true);
  // The throttle from the previous test is per address; clear it for this one.
  assert.equal((await owner.call('POST', '/api/auth/unlock', { password: 'not-the-password' })).status, 401);
  const un = await owner.call('POST', '/api/auth/unlock', { password: PASSWORD });
  assert.equal(un.status, 200);
  assert.equal((await owner.call('GET', '/api/changes?since=0')).status, 200);
});

test('attachments are encrypted on disk', async () => {
  const rec = (await owner.call('POST', '/api/records', { type: 'clients', data: { name: 'File Person' } })).body;
  const res = await fetch(`${base}/api/files?recordId=${rec.id}&name=scan.txt`, {
    method: 'POST', headers: { 'Content-Type': 'text/plain', 'X-Portal': '1', Cookie: owner.cookie }, body: 'PASSPORT SCAN SECRET',
  });
  const file = await res.json();
  const onDisk = fs.readFileSync(path.join(process.env.PORTAL_DATA_DIR, 'files', `${file.id}.bin`));
  assert.ok(!onDisk.includes('PASSPORT SCAN SECRET'));
  const back = await fetch(`${base}/api/files/${file.id}`, { headers: { Cookie: owner.cookie } });
  assert.equal(await back.text(), 'PASSPORT SCAN SECRET');
  assert.match(back.headers.get('content-disposition'), /^attachment/);
  // Deleting the record removes the attachment too.
  await owner.call('DELETE', `/api/records/${rec.id}`);
  assert.ok(!fs.existsSync(path.join(process.env.PORTAL_DATA_DIR, 'files', `${file.id}.bin`)));
});

test('signed-out requests get nothing', async () => {
  const c = client();
  for (const p of ['/api/changes?since=0', '/api/audit', '/api/users', '/api/stream', '/api/airports/search?q=teb']) {
    assert.equal((await c.call('GET', p)).status, 401, p);
  }
});
