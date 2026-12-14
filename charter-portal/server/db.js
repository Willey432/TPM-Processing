// Storage: one SQLite file (data/portal.db). Every record (client, trip, crew member…) is a row in
// `records`; its fields are JSON, ENCRYPTED with AES-256-GCM (bound to the record's id), so the
// database file and its backups reveal nothing without the key. Every change bumps a global
// sequence number, which is how devices catch up ("everything after change #1234").
import { DatabaseSync } from 'node:sqlite';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { ENTITIES, TYPES, SYSTEM_TYPES, sensitiveFields } from '../shared/schema.js';

export const DATA_DIR = path.resolve(process.env.PORTAL_DATA_DIR || path.join(import.meta.dirname, '..', 'data'));
fs.mkdirSync(path.join(DATA_DIR, 'files'), { recursive: true, mode: 0o700 });
fs.mkdirSync(path.join(DATA_DIR, 'backups'), { recursive: true, mode: 0o700 });

// ---------- the master key ----------
// Kept OUTSIDE the data folder, so a copied data folder or backup is useless on its own.
// PORTAL_KEY (base64, 32 bytes) overrides the file, e.g. from a secrets manager.
export const KEY_FILE = path.resolve(process.env.PORTAL_KEY_FILE || path.join(os.homedir(), '.charter-portal', 'master.key'));
function loadKey() {
  if (process.env.PORTAL_KEY) return Buffer.from(process.env.PORTAL_KEY, 'base64');
  if (!fs.existsSync(KEY_FILE)) {
    if (fs.existsSync(path.join(DATA_DIR, 'portal.db'))) {
      throw new Error(`The database exists but its key ${KEY_FILE} is missing. Restore the key (see README: "Your key").`);
    }
    fs.mkdirSync(path.dirname(KEY_FILE), { recursive: true, mode: 0o700 });
    fs.writeFileSync(KEY_FILE, crypto.randomBytes(32).toString('base64'), { mode: 0o600 });
    console.log(`[security] New encryption key written to ${KEY_FILE}. Save a copy in your password manager.`);
  }
  return Buffer.from(fs.readFileSync(KEY_FILE, 'utf8').trim(), 'base64');
}
const MASTER = loadKey();
if (MASTER.length !== 32) throw new Error('The encryption key must be 32 bytes (base64)');
// Separate sub-keys for records, files and secrets.
const subKey = (label) => Buffer.from(crypto.hkdfSync('sha256', MASTER, Buffer.alloc(0), `charter-portal:${label}`, 32));
const RECORD_KEY = subKey('records');
const FILE_KEY = subKey('files');
const FIELD_KEY = subKey('fields');

function seal(key, plain, aad) {
  const iv = crypto.randomBytes(12);
  const c = crypto.createCipheriv('aes-256-gcm', key, iv);
  if (aad) c.setAAD(Buffer.from(aad));
  const ct = Buffer.concat([c.update(plain), c.final()]);
  return Buffer.concat([Buffer.from([1]), iv, c.getAuthTag(), ct]);
}
function open(key, buf, aad) {
  if (buf[0] !== 1) throw new Error('Unknown encryption format');
  const d = crypto.createDecipheriv('aes-256-gcm', key, buf.subarray(1, 13));
  if (aad) d.setAAD(Buffer.from(aad));
  d.setAuthTag(buf.subarray(13, 29));
  return Buffer.concat([d.update(buf.subarray(29)), d.final()]);
}
export const sealSecret = (s, aad) => seal(FIELD_KEY, Buffer.from(String(s)), aad).toString('base64');
export const openSecret = (s, aad) => open(FIELD_KEY, Buffer.from(s, 'base64'), aad).toString('utf8');

export const mask = (s) => {
  const v = String(s ?? '');
  return v ? '•••• ' + v.slice(-Math.min(4, Math.max(1, v.length - 3))) : '';
};

// ---------- schema ----------
export const db = new DatabaseSync(path.join(DATA_DIR, 'portal.db'));
db.exec(`
  PRAGMA journal_mode = WAL;
  PRAGMA foreign_keys = ON;
  PRAGMA secure_delete = ON;
  CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
  CREATE TABLE IF NOT EXISTS records (
    id TEXT PRIMARY KEY, type TEXT NOT NULL, parent_id TEXT, data BLOB NOT NULL,
    version INTEGER NOT NULL DEFAULT 1, seq INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, created_by TEXT, updated_by TEXT);
  CREATE INDEX IF NOT EXISTS records_seq ON records(seq);
  CREATE INDEX IF NOT EXISTS records_type ON records(type, deleted);
  CREATE INDEX IF NOT EXISTS records_parent ON records(parent_id);
  CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT, pass_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'admin', totp_secret TEXT, totp_last INTEGER NOT NULL DEFAULT 0,
    recovery TEXT NOT NULL DEFAULT '[]', disabled INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    stage TEXT NOT NULL DEFAULT 'full', device TEXT, ip TEXT, created_at TEXT NOT NULL,
    last_seen TEXT NOT NULL, last_active TEXT NOT NULL, expires_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS push_subs (
    endpoint TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id TEXT, keys TEXT NOT NULL, device TEXT, created_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, user_id TEXT, action TEXT NOT NULL,
    record_id TEXT, type TEXT, detail TEXT, ip TEXT);
`);

export const nowIso = () => new Date().toISOString();

export function getMeta(key, fallback = null) {
  const row = db.prepare('SELECT value FROM meta WHERE key = ?').get(key);
  return row ? JSON.parse(row.value) : fallback;
}
export function setMeta(key, value) {
  db.prepare('INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value').run(key, JSON.stringify(value));
}
function nextSeq() {
  const seq = getMeta('seq', 0) + 1;
  setMeta('seq', seq);
  return seq;
}
export const currentSeq = () => getMeta('seq', 0);

// Details name people and trips, so they are encrypted like everything else.
export function audit(userId, action, { recordId = null, type = null, detail = null, ip = null } = {}) {
  db.prepare('INSERT INTO audit (at, user_id, action, record_id, type, detail, ip) VALUES (?, ?, ?, ?, ?, ?, ?)')
    .run(nowIso(), userId, action, recordId, type, detail ? sealSecret(String(detail).slice(0, 300), 'audit') : null, ip);
}
export function readAudit(limit) {
  return db.prepare('SELECT a.*, u.username FROM audit a LEFT JOIN users u ON u.id = a.user_id ORDER BY a.id DESC LIMIT ?').all(limit)
    .map((r) => {
      let detail = null;
      try { detail = r.detail ? openSecret(r.detail, 'audit') : null; } catch { detail = '(unreadable)'; }
      return { ...r, detail };
    });
}

// ---------- records ----------
const ALL_TYPES = new Set([...TYPES, ...SYSTEM_TYPES]);
export const isType = (t) => ALL_TYPES.has(t);

const encData = (id, obj) => seal(RECORD_KEY, Buffer.from(JSON.stringify(obj)), id);
const decData = (row) => JSON.parse(open(RECORD_KEY, Buffer.from(row.data), row.id).toString('utf8'));

function rowToRecord(row) {
  if (!row) return null;
  if (row.deleted) return { id: row.id, type: row.type, deleted: true, seq: row.seq };
  const data = decData(row);
  const masked = {};
  for (const key of sensitiveFields(row.type)) {
    if (data[key] != null && data[key] !== '') masked[key] = mask(data[key]);
    delete data[key];
  }
  for (const key of SERVER_ONLY[row.type] || []) delete data[key];
  return {
    id: row.id, type: row.type, data, masked, version: row.version, seq: row.seq,
    createdAt: row.created_at, updatedAt: row.updated_at, updatedBy: row.updated_by,
  };
}
const SERVER_ONLY = { settings: [] };

export const getRow = (id) => db.prepare('SELECT * FROM records WHERE id = ?').get(id);
export const getRecord = (id) => rowToRecord(getRow(id));
export const typeOf = (id) => db.prepare('SELECT type FROM records WHERE id = ? AND deleted = 0').get(id)?.type ?? null;

/** Full record data, sensitive fields included — server-side use only. */
export function getPlain(id) {
  const row = getRow(id);
  return row && !row.deleted ? decData(row) : null;
}

export function listRecords(type) {
  return db.prepare('SELECT * FROM records WHERE type = ? AND deleted = 0').all(type).map(rowToRecord);
}
export function listPlain(type) {
  return db.prepare('SELECT * FROM records WHERE type = ? AND deleted = 0').all(type).map((r) => ({ id: r.id, data: decData(r) }));
}

export function changesSince(since) {
  const rows = since > 0
    ? db.prepare('SELECT * FROM records WHERE seq > ? ORDER BY seq').all(since)
    : db.prepare('SELECT * FROM records WHERE deleted = 0 ORDER BY seq').all();
  return rows.map(rowToRecord);
}

export function httpError(status, message, extra = {}) {
  return Object.assign(new Error(message), { status, ...extra });
}

function cleanData(type, incoming, previous = {}) {
  if (!incoming || typeof incoming !== 'object' || Array.isArray(incoming)) throw httpError(400, 'Record data must be an object');
  const data = {};
  for (const [k, v] of Object.entries(incoming)) {
    if (!/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(k)) continue; // no __proto__ and friends
    data[k] = v;
  }
  for (const key of sensitiveFields(type)) {
    if (!(key in incoming)) {
      // Not sent = unchanged: devices never hold the real value.
      if (previous[key] != null) data[key] = previous[key];
    } else if (incoming[key] == null || String(incoming[key]).trim() === '') {
      delete data[key];
    } else {
      data[key] = String(incoming[key]).trim().slice(0, 100);
    }
  }
  for (const key of SERVER_ONLY[type] || []) if (previous[key] != null) data[key] = previous[key];
  if (type === 'trips' && !data.tripNumber) {
    const year = new Date().getFullYear();
    const counter = getMeta(`tripCounter:${year}`, 0) + 1;
    setMeta(`tripCounter:${year}`, counter);
    data.tripNumber = `${year}-${String(counter).padStart(3, '0')}`;
  }
  if (JSON.stringify(data).length > 500_000) throw httpError(413, 'Record is too large');
  return data;
}

export function createRecord(type, incoming, userId, id = crypto.randomUUID()) {
  if (!isType(type)) throw httpError(400, `Unknown record type "${type}"`);
  if (!/^[A-Za-z0-9-]{1,64}$/.test(id)) throw httpError(400, 'Bad id');
  return tx(() => {
    if (getRow(id)) throw httpError(409, 'A record with this id already exists');
    const data = cleanData(type, incoming);
    const at = nowIso();
    db.prepare(`INSERT INTO records (id, type, parent_id, data, version, seq, created_at, updated_at, created_by, updated_by)
      VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?)`).run(id, type, data.recordId ?? null, encData(id, data), nextSeq(), at, at, userId, userId);
    audit(userId, 'create', { recordId: id, type, detail: titleOf(type, data) });
    return getRecord(id);
  });
}

export function updateRecord(id, incoming, userId, baseVersion) {
  return tx(() => {
    const row = getRow(id);
    if (!row || row.deleted) throw httpError(404, 'This record no longer exists');
    if (row.type === 'files') throw httpError(400, 'Attachments cannot be edited');
    if (baseVersion != null && Number(baseVersion) !== row.version) {
      throw httpError(409, 'This was changed on another device', { current: rowToRecord(row) });
    }
    const data = cleanData(row.type, incoming, decData(row));
    db.prepare('UPDATE records SET data = ?, version = version + 1, seq = ?, updated_at = ?, updated_by = ? WHERE id = ?')
      .run(encData(id, data), nextSeq(), nowIso(), userId, id);
    audit(userId, 'update', { recordId: id, type: row.type, detail: titleOf(row.type, data) });
    return getRecord(id);
  });
}

/** Change a few fields (scheduler, reminder completion). */
export function patchRecord(id, patch, userId = 'system') {
  return tx(() => {
    const row = getRow(id);
    if (!row || row.deleted) return null;
    const data = { ...decData(row), ...patch };
    db.prepare('UPDATE records SET data = ?, version = version + 1, seq = ?, updated_at = ?, updated_by = ? WHERE id = ?')
      .run(encData(id, data), nextSeq(), nowIso(), userId, id);
    return getRecord(id);
  });
}

export function deleteRecord(id, userId) {
  return tx(() => {
    const row = getRow(id);
    if (!row || row.deleted) return null;
    if (row.type === 'settings') throw httpError(400, 'Settings cannot be deleted');
    const title = titleOf(row.type, decData(row));
    const removed = [];
    const wipe = (rid, type) => {
      db.prepare('UPDATE records SET deleted = 1, data = ?, parent_id = NULL, seq = ?, updated_at = ?, updated_by = ? WHERE id = ?')
        .run(Buffer.alloc(0), nextSeq(), nowIso(), userId, rid);
      if (type === 'files') removeBlob(rid);
      removed.push(rid);
    };
    wipe(id, row.type);
    // Attachments go with the record they belong to.
    for (const f of db.prepare("SELECT id FROM records WHERE type = 'files' AND deleted = 0 AND parent_id = ?").all(id)) wipe(f.id, 'files');
    audit(userId, 'delete', { recordId: id, type: row.type, detail: title });
    return removed;
  });
}

function titleOf(type, data) {
  try {
    if (type === 'files') return data.name;
    if (type === 'settings') return 'Settings';
    return ENTITIES[type]?.title(data) ?? type;
  } catch { return type; }
}

let depth = 0;
export function tx(fn) {
  if (depth > 0) return fn();
  depth++;
  db.exec('BEGIN IMMEDIATE');
  try {
    const out = fn();
    db.exec('COMMIT');
    return out;
  } catch (e) {
    db.exec('ROLLBACK');
    throw e;
  } finally {
    depth--;
  }
}

// ---------- attachments (encrypted files on disk) ----------
const blobPath = (id) => path.join(DATA_DIR, 'files', `${id.replace(/[^a-z0-9-]/gi, '')}.bin`);
export function saveBlob(id, buf) { fs.writeFileSync(blobPath(id), seal(FILE_KEY, buf, id), { mode: 0o600 }); }
export function readBlob(id) { return open(FILE_KEY, fs.readFileSync(blobPath(id)), id); }
function removeBlob(id) { fs.rmSync(blobPath(id), { force: true }); }

// ---------- settings (one synced record) ----------
export const DEFAULT_SETTINGS = {
  companyName: 'Charter Portal',
  expiringDays: 90,
  dailyDigest: true,
  digestTime: '07:30',
  discreetNotifications: true,
  idleLockMinutes: 15,
};
export function ensureSettings() {
  if (!getRow('settings')) createRecord('settings', DEFAULT_SETTINGS, 'system', 'settings');
  return { ...DEFAULT_SETTINGS, ...getPlain('settings') };
}
export const settings = () => ({ ...DEFAULT_SETTINGS, ...(getPlain('settings') || {}) });

// ---------- backups (the database file is already encrypted record by record) ----------
export function backupNow() {
  const stamp = nowIso().slice(0, 16).replace(/[:T]/g, '-');
  const dir = path.join(DATA_DIR, 'backups');
  const file = path.join(dir, `portal-${stamp}.db`);
  fs.rmSync(file, { force: true });
  db.exec(`VACUUM INTO '${file.replace(/'/g, "''")}'`);
  const all = fs.readdirSync(dir).filter((f) => /^portal-.*\.db$/.test(f)).sort();
  for (const old of all.slice(0, Math.max(0, all.length - 30))) fs.rmSync(path.join(dir, old), { force: true });
  setMeta('lastBackup', nowIso());
  return file;
}
