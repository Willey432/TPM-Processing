import { useMemo, useState } from 'react';
import { ENTITIES, sensitiveFields } from '../../shared/schema.js';
import { createRecord, updateRecord, deleteRecord, get } from '../store.js';
import { Sheet, toast, confirmDialog, AutoFocus } from './ui.jsx';
import { Field } from './fields.jsx';
import { titleOf } from '../lib.js';

function defaults(type) {
  const out = {};
  for (const s of ENTITIES[type].sections) for (const f of s.fields) if (f.default !== undefined) out[f.key] = f.default;
  if (type === 'trips') out.legs = [{}];
  return out;
}

/** Add or edit any record. `record` null = new; `initial` pre-fills a new one. */
export function EditSheet({ type, record, initial, onClose, onSaved, onDeleted }) {
  const e = ENTITIES[type];
  const isNew = !record;
  const [data, setData] = useState(() => (isNew ? { ...defaults(type), ...initial } : structuredClone(record.data)));
  // Sensitive values: undefined = unchanged, null = clear, string = replace.
  const [secrets, setSecrets] = useState({});
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [baseVersion, setBaseVersion] = useState(record?.version);
  const sensitive = useMemo(() => sensitiveFields(type), [type]);

  const set = (key, v) => {
    if (sensitive.includes(key)) setSecrets((s) => ({ ...s, [key]: v }));
    else setData((d) => ({ ...d, [key]: v }));
  };

  const save = async (close) => {
    setErr(null);
    for (const s of e.sections) {
      for (const f of s.fields) {
        if (f.required && (data[f.key] == null || data[f.key] === '' || (Array.isArray(data[f.key]) && !data[f.key].length))) {
          setErr(`${f.label} is required`);
          return;
        }
      }
    }
    const payload = { ...data };
    for (const k of sensitive) {
      delete payload[k];
      if (secrets[k] !== undefined) payload[k] = secrets[k] === null ? '' : secrets[k];
    }
    setBusy(true);
    try {
      const rec = isNew ? await createRecord(type, payload) : await updateRecord(record.id, payload, baseVersion);
      toast(isNew ? `${e.singular} added` : 'Saved');
      close();
      onSaved?.(rec);
    } catch (ex) {
      if (ex.status === 409 && ex.body.current) {
        const keep = await confirmDialog({
          title: 'Changed on another device',
          message: 'Someone saved this record on another device while you were editing. Save your version over theirs?',
          confirm: 'Save mine', danger: false,
        });
        if (keep) {
          setBaseVersion(ex.body.current.version);
          setErr('Press Save again to keep your version.');
        } else {
          close();
        }
      } else {
        setErr(ex.message);
      }
    } finally {
      setBusy(false);
    }
  };

  const remove = async (close) => {
    const ok = await confirmDialog({
      title: `Delete ${titleOf(record)}?`,
      message: 'This removes it from every device, with its attachments. This cannot be undone.',
    });
    if (!ok) return;
    try {
      await deleteRecord(record.id);
      toast('Deleted');
      close();
      onDeleted?.();
    } catch (ex) {
      toast(ex.message, 'bad');
    }
  };

  const masked = record ? get(record.id)?.masked || {} : {};
  return (
    <Sheet
      title={isNew ? `New ${e.singular.toLowerCase()}` : `Edit ${e.singular.toLowerCase()}`}
      size={type === 'trips' ? 'wide' : undefined}
      closeOnOverlay={false}
      left={<button className="btn plain" onClick={onClose}>Cancel</button>}
      right={(close) => <button className="btn plain" style={{ fontWeight: 700 }} disabled={busy} onClick={() => save(close)}>{busy ? 'Saving…' : isNew ? 'Add' : 'Save'}</button>}
    >
      {(close) => (
        <div className="sheet-body">
          <AutoFocus>
            {e.sections.map((s) => (
              <div className="form-section" key={s.title}>
                <h4>{s.title}</h4>
                <div className="fields">
                  {s.fields.map((f) => (
                    <Field
                      key={f.key} f={f} record={record}
                      value={f.sensitive ? secrets[f.key] : data[f.key]}
                      masked={masked[f.key]}
                      onChange={(v) => set(f.key, v)}
                    />
                  ))}
                </div>
              </div>
            ))}
          </AutoFocus>
          {err && <div className="alert bad form-error">{err}</div>}
          <div style={{ display: 'flex', gap: 10, marginTop: 22 }}>
            {!isNew && <button className="btn danger" onClick={() => remove(close)}>Delete {e.singular.toLowerCase()}</button>}
            <button className="btn primary" style={{ marginLeft: 'auto' }} disabled={busy} onClick={() => save(close)}>{isNew ? `Add ${e.singular.toLowerCase()}` : 'Save changes'}</button>
          </div>
        </div>
      )}
    </Sheet>
  );
}
