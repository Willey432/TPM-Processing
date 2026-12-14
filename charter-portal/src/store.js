// Live data, held in memory only (never written to the device's storage). Catches up from the
// server's change sequence and listens for changes made on other devices.
import { useSyncExternalStore, useMemo } from 'react';
import { api, post } from './api.js';

const records = new Map(); // id -> { id, type, data, masked, version, updatedAt }
let seq = 0;
let version = 0;
let status = 'idle'; // idle | loading | live | offline
let es = null;
let catching = null;
const listeners = new Set();
let byTypeCache = new Map();

function emit() {
  version++;
  byTypeCache = new Map();
  for (const l of listeners) l();
}
const subscribe = (fn) => {
  listeners.add(fn);
  return () => listeners.delete(fn);
};

function apply(list) {
  for (const r of list) {
    if (r.deleted) records.delete(r.id);
    else {
      const cur = records.get(r.id);
      if (!cur || cur.seq <= r.seq) records.set(r.id, r);
    }
  }
}

async function catchUp() {
  if (catching) return catching;
  catching = (async () => {
    try {
      const res = await api(`/api/changes?since=${seq}`);
      if (res.full) records.clear();
      apply(res.records);
      seq = Math.max(seq, res.seq);
      status = 'live';
      emit();
    } finally {
      catching = null;
    }
  })();
  return catching;
}

export async function startSync() {
  stopSync();
  status = 'loading';
  emit();
  await catchUp();
  es = new EventSource('/api/stream');
  es.addEventListener('seq', (e) => {
    const n = Number(e.data);
    if (n > seq) catchUp().catch(() => {});
    if (status !== 'live') { status = 'live'; emit(); }
  });
  es.addEventListener('locked', () => {
    stopSync();
    window.dispatchEvent(new Event('portal:recheck-auth'));
  });
  es.onerror = () => {
    if (status !== 'offline') { status = 'offline'; emit(); }
  };
}

export function stopSync() {
  if (es) es.close();
  es = null;
}

/** Forget everything (sign-out or lock). */
export function wipe() {
  stopSync();
  records.clear();
  seq = 0;
  status = 'idle';
  emit();
}

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && es) catchUp().catch(() => {});
});

// ---------- reading ----------
export function useStoreVersion() {
  return useSyncExternalStore(subscribe, () => version);
}
export function useSyncStatus() {
  return useSyncExternalStore(subscribe, () => status);
}
export function all(type) {
  if (!byTypeCache.has(type)) byTypeCache.set(type, [...records.values()].filter((r) => r.type === type));
  return byTypeCache.get(type);
}
export const get = (id) => (id ? records.get(id) : undefined);

export function useRecords(type) {
  const v = useStoreVersion();
  return useMemo(() => all(type), [type, v]); // eslint-disable-line react-hooks/exhaustive-deps
}
export function useRecord(id) {
  useStoreVersion();
  return get(id);
}
export function useSettings() {
  useStoreVersion();
  return records.get('settings')?.data || {};
}

// ---------- writing ----------
function put(rec) {
  if (rec && !rec.deleted) {
    records.set(rec.id, rec);
    emit();
  }
  return rec;
}
export const createRecord = async (type, data) => put(await post('/api/records', { type, data }));
export const updateRecord = async (id, data, baseVersion) => put(await api(`/api/records/${id}`, { method: 'PUT', body: { data, baseVersion } }));
export async function deleteRecord(id) {
  const res = await api(`/api/records/${id}`, { method: 'DELETE' });
  for (const rid of res.removed || []) records.delete(rid);
  emit();
}
export const completeReminder = async (id, undo = false) => put(await post(`/api/reminders/${id}/complete`, { undo }));
export const adoptAirport = async (icao) => put(await post('/api/airports/adopt', { icao }));

export async function uploadFile(recordId, file, label = '') {
  const q = new URLSearchParams({ recordId, name: file.name, label });
  return put(await api(`/api/files?${q}`, { method: 'POST', raw: file, headers: { 'Content-Type': file.type || 'application/octet-stream' } }));
}
