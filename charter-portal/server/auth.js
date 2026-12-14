// Sign-in and sessions.
//
// * Passwords: scrypt hashes. Second factor: authenticator code (TOTP), always required, with
//   ten one-time recovery codes.
// * Sessions: a random token in an HttpOnly, SameSite=Strict, Secure cookie; only its SHA-256 is
//   stored. A session is 'enroll' (must set up the authenticator), 'password' (must enter the code)
//   or 'full'. Full sessions end 30 days after sign-in and LOCK after the idle time set in Settings
//   (unlocked with the password; 5 wrong tries end the session).
// * The first account can only be made with the one-time setup code shown on the server's screen.
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { db, nowIso, audit, httpError, settings, sealSecret, openSecret, getMeta, setMeta, DATA_DIR } from './db.js';
import * as totp from './totp.js';

const COOKIE = 'cp_session';
const SESSION_DAYS = 30;
const PENDING_MIN = 10;
const SCRYPT = { N: 32768, r: 8, p: 1, maxmem: 64 * 1024 * 1024 };
const DUMMY_HASH = hashPassword(crypto.randomBytes(16).toString('hex'));

export function hashPassword(password) {
  const salt = crypto.randomBytes(16);
  const hash = crypto.scryptSync(String(password), salt, 64, SCRYPT);
  return `scrypt$${salt.toString('base64')}$${hash.toString('base64')}`;
}

export function verifyPassword(password, stored) {
  const [, salt, hash] = String(stored).split('$');
  if (!salt || !hash) return false;
  const expected = Buffer.from(hash, 'base64');
  const actual = crypto.scryptSync(String(password ?? ''), Buffer.from(salt, 'base64'), expected.length, SCRYPT);
  return crypto.timingSafeEqual(expected, actual);
}

export function checkNewPassword(pw, username = '') {
  if (typeof pw !== 'string' || pw.length < 12) throw httpError(400, 'Use at least 12 characters for the password');
  if (pw.length > 200) throw httpError(400, 'That password is too long');
  if (username && pw.toLowerCase().includes(String(username).toLowerCase())) throw httpError(400, 'The password must not contain the username');
  if (/^(.)\1+$/.test(pw) || /^(password|123456|qwerty)/i.test(pw)) throw httpError(400, 'That password is too easy to guess');
}

const sha = (t) => crypto.createHash('sha256').update(t).digest('hex');
export const userCount = () => db.prepare('SELECT COUNT(*) AS n FROM users').get().n;

// ---------- first-run setup code ----------
let setupCode = null;
const SETUP_FILE = path.join(DATA_DIR, 'SETUP-CODE.txt');
export function prepareSetupCode() {
  if (userCount() > 0) {
    fs.rmSync(SETUP_FILE, { force: true });
    return null;
  }
  setupCode = crypto.randomInt(0, 1e8).toString().padStart(8, '0');
  fs.writeFileSync(SETUP_FILE, `Setup code for the first account: ${setupCode}\nThis file is deleted once the account exists.\n`, { mode: 0o600 });
  return setupCode;
}
function useSetupCode(code) {
  if (!setupCode || userCount() > 0) throw httpError(403, 'Setup is already done');
  const ok = crypto.timingSafeEqual(Buffer.from(sha(String(code || '').replace(/\D/g, ''))), Buffer.from(sha(setupCode)));
  if (!ok) throw httpError(403, 'That setup code is not right. It is shown in the server window on the computer running the portal.');
}

// ---------- users ----------
export function createUser({ username, name, password, role = 'admin' }) {
  username = String(username || '').trim();
  if (!/^[a-z0-9._@-]{2,64}$/i.test(username)) throw httpError(400, 'Usernames use letters, numbers and . _ @ -');
  checkNewPassword(password, username);
  if (db.prepare('SELECT 1 FROM users WHERE username = ?').get(username)) throw httpError(409, 'That username is taken');
  const id = crypto.randomUUID();
  db.prepare('INSERT INTO users (id, username, name, pass_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)')
    .run(id, username, String(name || username).slice(0, 100), hashPassword(password), role === 'assistant' ? 'assistant' : 'admin', nowIso());
  return id;
}

export function setupFirstUser(req, res, { setupCode: code, username, name, password }) {
  checkThrottle(req);
  try { useSetupCode(code); } catch (e) { noteFailure(req, 'setup'); throw e; }
  const id = createUser({ username, name, password, role: 'admin' });
  setupCode = null;
  fs.rmSync(SETUP_FILE, { force: true });
  audit(id, 'setup', { detail: 'First account created', ip: clientIp(req) });
  startSession(req, res, id, 'enroll');
}

export function login(req, res, { username, password }) {
  checkThrottle(req, username);
  const user = db.prepare('SELECT * FROM users WHERE username = ?').get(String(username || '').trim());
  // Same work whether or not the user exists.
  const ok = verifyPassword(password, user ? user.pass_hash : DUMMY_HASH) && user && !user.disabled;
  if (!ok) {
    noteFailure(req, username);
    throw httpError(401, 'Wrong username or password');
  }
  startSession(req, res, user.id, user.totp_secret ? 'password' : 'enroll');
  return { stage: user.totp_secret ? 'password' : 'enroll' };
}

/** Second step: authenticator code or a recovery code. */
export function verifySecondFactor(req, { code, recoveryCode }) {
  const s = req.session;
  if (!s || s.stage !== 'password') throw httpError(400, 'Sign in with your password first');
  checkThrottle(req, s.username);
  const user = db.prepare('SELECT * FROM users WHERE id = ?').get(s.userId);
  let ok = false;
  if (recoveryCode) {
    const list = JSON.parse(user.recovery);
    const h = sha(String(recoveryCode).replace(/[^a-z0-9]/gi, '').toUpperCase());
    if (list.includes(h)) {
      db.prepare('UPDATE users SET recovery = ? WHERE id = ?').run(JSON.stringify(list.filter((x) => x !== h)), user.id);
      audit(user.id, 'recovery-code-used', { detail: `${list.length - 1} left`, ip: clientIp(req) });
      ok = true;
    }
  } else {
    const step = totp.verify(openSecret(user.totp_secret, user.id), code, user.totp_last);
    if (step) {
      db.prepare('UPDATE users SET totp_last = ? WHERE id = ?').run(step, user.id);
      ok = true;
    }
  }
  if (!ok) {
    noteFailure(req, s.username);
    throw httpError(401, recoveryCode ? 'That recovery code is not valid' : 'That code is not right. Check the time on your phone, then try the newest code.');
  }
  clearFailures(req);
  upgradeSession(s.id);
  audit(user.id, 'login', { detail: s.device, ip: clientIp(req) });
  return { recoveryLeft: JSON.parse(db.prepare('SELECT recovery FROM users WHERE id = ?').get(user.id).recovery).length };
}

// ---------- authenticator enrollment ----------
export function beginEnroll(req) {
  const s = req.session;
  if (!s || !['enroll', 'full'].includes(s.stage)) throw httpError(401, 'Sign in first');
  const secret = totp.newSecret();
  setMeta(`pendingTotp:${s.id}`, sealSecret(secret, s.id));
  const issuer = settings().companyName || 'Charter Portal';
  return { secret, url: totp.otpauthUrl(secret, s.username, issuer) };
}

export function confirmEnroll(req, { code, password }) {
  const s = req.session;
  if (!s || !['enroll', 'full'].includes(s.stage)) throw httpError(401, 'Sign in first');
  const pending = getMeta(`pendingTotp:${s.id}`);
  if (!pending) throw httpError(400, 'Start again: no authenticator set-up is in progress');
  const user = db.prepare('SELECT * FROM users WHERE id = ?').get(s.userId);
  if (s.stage === 'full' && !verifyPassword(password, user.pass_hash)) throw httpError(401, 'Wrong password');
  const secret = openSecret(pending, s.id);
  const step = totp.verify(secret, code, 0);
  if (!step) throw httpError(400, 'That code is not right. Enter the 6-digit code your authenticator app shows now.');
  const codes = Array.from({ length: 10 }, () => crypto.randomBytes(5).toString('hex').toUpperCase().replace(/(.{5})/, '$1-'));
  db.prepare('UPDATE users SET totp_secret = ?, totp_last = ?, recovery = ? WHERE id = ?')
    .run(sealSecret(secret, user.id), step, JSON.stringify(codes.map((c) => sha(c.replace('-', '')))), user.id);
  db.prepare('DELETE FROM meta WHERE key = ?').run(`pendingTotp:${s.id}`);
  if (s.stage === 'full') db.prepare('DELETE FROM sessions WHERE user_id = ? AND id != ?').run(user.id, s.id);
  upgradeSession(s.id);
  audit(user.id, s.stage === 'full' ? 'authenticator-changed' : 'authenticator-set-up', { ip: clientIp(req) });
  return { recoveryCodes: codes };
}

// ---------- unlock after idle ----------
export function unlock(req, { password }) {
  const s = req.session;
  if (!s || s.stage !== 'full') throw httpError(401, 'Sign in again');
  checkThrottle(req, s.username);
  const user = db.prepare('SELECT * FROM users WHERE id = ?').get(s.userId);
  if (!verifyPassword(password, user.pass_hash)) {
    noteFailure(req, s.username);
    const tries = (getMeta(`unlockFails:${s.id}`, 0) || 0) + 1;
    setMeta(`unlockFails:${s.id}`, tries);
    if (tries >= 5) {
      db.prepare('DELETE FROM sessions WHERE id = ?').run(s.id);
      audit(user.id, 'session-ended', { detail: '5 wrong passwords at the lock screen', ip: clientIp(req) });
      throw httpError(401, 'Too many wrong passwords. Sign in again.', { signedOut: true });
    }
    throw httpError(401, 'Wrong password');
  }
  db.prepare('DELETE FROM meta WHERE key = ?').run(`unlockFails:${s.id}`);
  db.prepare('UPDATE sessions SET last_active = ? WHERE id = ?').run(nowIso(), s.id);
  clearFailures(req);
}

export function changePassword(req, { current, next, code }) {
  const s = req.session;
  const user = db.prepare('SELECT * FROM users WHERE id = ?').get(s.userId);
  if (!verifyPassword(current, user.pass_hash)) throw httpError(401, 'Your current password is not right');
  const step = totp.verify(openSecret(user.totp_secret, user.id), code, user.totp_last);
  if (!step) throw httpError(401, 'The authenticator code is not right');
  checkNewPassword(next, user.username);
  db.prepare('UPDATE users SET pass_hash = ?, totp_last = ? WHERE id = ?').run(hashPassword(next), step, user.id);
  db.prepare('DELETE FROM sessions WHERE user_id = ? AND id != ?').run(user.id, s.id);
  audit(user.id, 'password-changed', { detail: 'Other devices signed out', ip: clientIp(req) });
}

/** For sensitive actions (backup download, user changes): password again. */
export function confirmPassword(req, password) {
  checkThrottle(req, req.session.username);
  const user = db.prepare('SELECT pass_hash FROM users WHERE id = ?').get(req.session.userId);
  if (!verifyPassword(password, user.pass_hash)) {
    noteFailure(req, req.session.username);
    throw httpError(401, 'Wrong password');
  }
}

// ---------- sessions ----------
function startSession(req, res, userId, stage) {
  const token = crypto.randomBytes(32).toString('base64url');
  const id = crypto.randomBytes(12).toString('base64url');
  const at = nowIso();
  const minutes = stage === 'full' ? SESSION_DAYS * 1440 : PENDING_MIN;
  const expires = new Date(Date.now() + minutes * 60e3).toISOString();
  // A new sign-in replaces this browser's previous session.
  const old = readCookie(req);
  if (old) db.prepare('DELETE FROM sessions WHERE token_hash = ?').run(sha(old));
  db.prepare(`INSERT INTO sessions (id, token_hash, user_id, stage, device, ip, created_at, last_seen, last_active, expires_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`).run(id, sha(token), userId, stage, describeDevice(req), clientIp(req), at, at, at, expires);
  setCookie(res, token, SESSION_DAYS * 86400);
}

function upgradeSession(id) {
  const at = nowIso();
  db.prepare("UPDATE sessions SET stage = 'full', last_active = ?, expires_at = ? WHERE id = ?")
    .run(at, new Date(Date.now() + SESSION_DAYS * 86400e3).toISOString(), id);
}

export function logout(req, res) {
  const token = readCookie(req);
  if (token) db.prepare('DELETE FROM sessions WHERE token_hash = ?').run(sha(token));
  setCookie(res, '', 0);
}

export function idleMinutes() {
  const m = Number(settings().idleLockMinutes);
  return Number.isFinite(m) && m >= 1 ? Math.min(m, 720) : 15;
}

/** Express middleware: req.session = { id, userId, username, name, role, stage, locked, device }. */
export function loadSession(req, _res, next) {
  const token = readCookie(req);
  if (token) {
    const row = db.prepare(`SELECT s.*, u.username, u.name, u.role, u.disabled FROM sessions s
      JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?`).get(sha(token));
    if (row && row.expires_at > nowIso() && !row.disabled) {
      const locked = row.stage === 'full' && Date.now() - Date.parse(row.last_active) > idleMinutes() * 60e3;
      req.session = {
        id: row.id, userId: row.user_id, username: row.username, name: row.name, role: row.role,
        stage: row.stage, locked, device: row.device,
      };
      if (Date.now() - Date.parse(row.last_seen) > 60e3) db.prepare('UPDATE sessions SET last_seen = ?, ip = ? WHERE id = ?').run(nowIso(), clientIp(req), row.id);
    } else if (row) {
      db.prepare('DELETE FROM sessions WHERE id = ?').run(row.id);
    }
  }
  next();
}

/** Mark the user as active (they touched the screen); keeps the session from locking. */
export function touch(req) {
  if (req.session?.stage === 'full' && !req.session.locked) db.prepare('UPDATE sessions SET last_active = ? WHERE id = ?').run(nowIso(), req.session.id);
}

export function isSessionUsable(sessionId) {
  const row = db.prepare('SELECT s.stage, s.last_active, s.expires_at, u.disabled FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.id = ?').get(sessionId);
  if (!row || row.disabled || row.stage !== 'full' || row.expires_at <= nowIso()) return false;
  return Date.now() - Date.parse(row.last_active) <= idleMinutes() * 60e3;
}

export function listSessions(userId) {
  return db.prepare('SELECT id, device, ip, created_at, last_seen, stage FROM sessions WHERE user_id = ? ORDER BY last_seen DESC').all(userId);
}

export function cleanupSessions() {
  db.prepare('DELETE FROM sessions WHERE expires_at <= ?').run(nowIso());
  db.prepare("DELETE FROM meta WHERE key LIKE 'pendingTotp:%' AND substr(key, 13) NOT IN (SELECT id FROM sessions)").run();
  db.prepare("DELETE FROM meta WHERE key LIKE 'unlockFails:%' AND substr(key, 13) NOT IN (SELECT id FROM sessions)").run();
}

// ---------- throttling: per address and per username ----------
const failures = new Map(); // key -> { count, first }
const WINDOW = 15 * 60e3;
const LIMIT = 6;
function recent(key) {
  const f = failures.get(key);
  return f && Date.now() - f.first < WINDOW ? f : null;
}
export function checkThrottle(req, username) {
  for (const key of [`ip:${clientIp(req)}`, username ? `user:${String(username).toLowerCase()}` : null]) {
    const f = key && recent(key);
    if (f && f.count >= LIMIT) {
      const mins = Math.ceil((WINDOW - (Date.now() - f.first)) / 60e3);
      throw httpError(429, `Too many wrong attempts. Try again in ${mins} min.`);
    }
  }
}
export function noteFailure(req, username) {
  for (const key of [`ip:${clientIp(req)}`, username ? `user:${String(username).toLowerCase()}` : null]) {
    if (!key) continue;
    const f = recent(key);
    if (!f) failures.set(key, { count: 1, first: Date.now() });
    else f.count++;
  }
  audit(null, 'sign-in-failed', { detail: String(username || '').slice(0, 64), ip: clientIp(req) });
}
const clearFailures = (req) => failures.delete(`ip:${clientIp(req)}`);
export const resetThrottle = () => failures.clear(); // tests only

// ---------- helpers ----------
export function clientIp(req) {
  const direct = String(req.socket.remoteAddress || '');
  // X-Forwarded-For is only believed from a proxy on this machine (tailscale serve).
  const loopback = /^(::1|127\.|::ffff:127\.)/.test(direct);
  return loopback && req.headers['x-forwarded-for'] ? String(req.headers['x-forwarded-for']).split(',')[0].trim() : direct;
}

function setCookie(res, value, maxAge) {
  // Always Secure: browsers accept Secure cookies on https:// and on http://localhost only.
  res.append('Set-Cookie', `${COOKIE}=${value}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=${maxAge}`);
}

function readCookie(req) {
  const m = new RegExp(`(?:^|;\\s*)${COOKIE}=([A-Za-z0-9_-]{20,})`).exec(req.headers.cookie || '');
  return m ? m[1] : null;
}

function describeDevice(req) {
  const ua = String(req.headers['user-agent'] || '');
  const os = /iPhone/.test(ua) ? 'iPhone' : /iPad/.test(ua) ? 'iPad' : /Macintosh/.test(ua) ? 'Mac'
    : /Windows/.test(ua) ? 'Windows' : /Android/.test(ua) ? 'Android' : /Linux/.test(ua) ? 'Linux' : 'Device';
  const browser = /Edg\//.test(ua) ? 'Edge' : /CriOS|Chrome\//.test(ua) ? 'Chrome' : /FxiOS|Firefox\//.test(ua) ? 'Firefox' : /Safari\//.test(ua) ? 'Safari' : '';
  const tsUser = isLoopback(req) ? req.headers['tailscale-user-login'] : null;
  return ([os, browser].filter(Boolean).join(' · ') + (tsUser ? ` — ${tsUser}` : '')).slice(0, 120);
}

export const isLoopback = (req) => /^(::1|127\.|::ffff:127\.)/.test(String(req.socket.remoteAddress || ''));
