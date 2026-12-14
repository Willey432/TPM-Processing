// Read-only display of record fields, attachments and reminders on detail pages.
import { useEffect, useRef, useState } from 'react';
import { ENTITIES } from '../../shared/schema.js';
import { get, useRecords, uploadFile, deleteRecord, completeReminder } from '../store.js';
import { post } from '../api.js';
import { linkProps } from '../router.js';
import { titleOf, fmtDate, fmtDateTime, money, num, age, daysUntil, cls, relDay } from '../lib.js';
import { Icon, Stars, toast, confirmDialog, Empty, Sheet } from './ui.jsx';
import { EditSheet } from './EditSheet.jsx';

export const recordPath = (rec) => (rec ? `/${rec.type}/${rec.id}` : '#');

export function RefLink({ id }) {
  const r = get(id);
  if (!r) return <span className="muted">—</span>;
  return <a {...linkProps(recordPath(r))}>{titleOf(r)}</a>;
}

export function isEmpty(v) {
  return v == null || v === '' || (Array.isArray(v) && !v.length) || (typeof v === 'object' && !Array.isArray(v) && !Object.values(v).some(Boolean));
}

export function Value({ f, v, rec }) {
  switch (f.type) {
    case 'date': {
      if (f.key === 'dob') return <>{fmtDate(v)} <span style={{ color: 'var(--text2)' }}>· age {age(v)}</span></>;
      if (f.expiry) return <Expiry date={v} />;
      return fmtDate(v);
    }
    case 'datetime': return fmtDateTime(v);
    case 'money': return money(v, { cents: Number(v) % 1 !== 0 });
    case 'number': return num(v);
    case 'boolean': return v ? 'Yes' : 'No';
    case 'email': return <a href={`mailto:${v}`}>{v}</a>;
    case 'phone': return <a href={`tel:${String(v).replace(/[^\d+]/g, '')}`}>{v}</a>;
    case 'url': return <a href={/^https?:\/\//.test(v) ? v : `https://${v}`} target="_blank" rel="noopener noreferrer">{v.replace(/^https?:\/\//, '')}</a>;
    case 'rating': return <Stars value={v} />;
    case 'multiselect':
    case 'tags': return <div className="chips">{v.map((t) => <span key={t} className={cls('chip', f.alert && 'red')}>{t}</span>)}</div>;
    case 'ref': return <RefLink id={v} />;
    case 'refs': return <div className="chips">{v.map((id) => <a key={id} className="chip" {...linkProps(recordPath(get(id)))}>{titleOf(get(id)) || '—'}</a>)}</div>;
    case 'checklist': return `${Object.values(v).filter(Boolean).length} of ${f.options.length} done`;
    case 'list': return <ListValue f={f} rows={v} />;
    default:
      if (f.sensitive) return <Secret rec={rec} field={f.key} />;
      return String(v);
  }
}

export function Expiry({ date }) {
  const d = daysUntil(date);
  const color = d < 0 ? 'red' : d <= 30 ? 'red' : d <= 90 ? 'orange' : '';
  return (
    <span style={{ display: 'inline-flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
      {fmtDate(date)}
      {color && <span className={cls('pill', color)}>{d < 0 ? `Expired ${-d}d ago` : d === 0 ? 'Expires today' : `${d} days`}</span>}
    </span>
  );
}

function ListValue({ f, rows }) {
  return (
    <div>
      {rows.map((row, i) => {
        const shown = f.fields.filter((sf) => !isEmpty(row[sf.key]));
        return (
          <div className="subcard" key={i}>
            <div className="kv">
              {shown.map((sf) => (
                <div className={cls('item', sf.type === 'textarea' && 'span2')} key={sf.key}>
                  <div className="k">{sf.label}</div><div className="v"><Value f={sf} v={row[sf.key]} /></div>
                </div>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** Masked sensitive value; Reveal asks the server (logged) and hides it again after 30 s. */
export function Secret({ rec, field }) {
  const [shown, setShown] = useState(null);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  const masked = rec?.masked?.[field];
  if (!masked) return <span className="muted">Not on file</span>;
  const reveal = async () => {
    try {
      const { value } = await post(`/api/records/${rec.id}/reveal`, { field });
      setShown(value);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setShown(null), 30000);
    } catch (e) {
      toast(e.message, 'bad');
    }
  };
  return (
    <span className="secret">
      <span>{shown ?? masked}</span>
      {shown ? (
        <>
          <button onClick={() => { navigator.clipboard?.writeText(shown); toast('Copied'); }}><Icon name="Copy" size={14} />Copy</button>
          <button onClick={() => setShown(null)}><Icon name="EyeOff" size={14} />Hide</button>
        </>
      ) : (
        <button onClick={reveal}><Icon name="Eye" size={14} />Reveal</button>
      )}
    </span>
  );
}

/** One schema section as a card of label/value pairs; hidden when empty. */
export function SectionCard({ section, rec }) {
  const title = titleOf(rec);
  const shown = section.fields.filter((f) => !isEmpty(f.sensitive ? rec.masked?.[f.key] : rec.data[f.key]))
    // Don't repeat what the page heading already says (name, tail number, status pill).
    .filter((f) => !(f.type === 'text' && rec.data[f.key] === title) && f.key !== 'status');
  if (!shown.length) return null;
  return (
    <div className="card">
      <div className="card-title">{section.title}</div>
      <div className="kv">
        {shown.map((f) => (
          <div className={cls('item', (f.span === 2 || f.type === 'list' || f.type === 'textarea') && 'span2')} key={f.key}>
            {f.type !== 'list' && <div className="k">{f.label}</div>}
            <div className="v"><Value f={f} v={rec.data[f.key]} rec={rec} /></div>
          </div>
        ))}
      </div>
    </div>
  );
}

// ---------- attachments ----------
const FILE_ICON = (mime) => (mime?.startsWith('image/') ? 'Image' : mime === 'application/pdf' ? 'FileText' : 'File');
export function Attachments({ rec }) {
  const files = useRecords('files').filter((f) => f.data.recordId === rec.id);
  const input = useRef(null);
  const [busy, setBusy] = useState(false);
  const [viewing, setViewing] = useState(null);
  useEffect(() => () => viewing && URL.revokeObjectURL(viewing.url), [viewing]);
  const upload = async (list) => {
    setBusy(true);
    try {
      for (const file of list) await uploadFile(rec.id, file);
      toast(list.length > 1 ? `${list.length} files added` : 'File added');
    } catch (e) {
      toast(e.message, 'bad');
    } finally {
      setBusy(false);
      if (input.current) input.current.value = '';
    }
  };
  const remove = async (f) => {
    if (await confirmDialog({ title: `Delete ${f.data.name}?`, message: 'It is removed from every device.' })) {
      await deleteRecord(f.id).catch((e) => toast(e.message, 'bad'));
    }
  };
  return (
    <div className="card flush">
      <div className="card-title" style={{ padding: '16px 18px 0' }}>
        <Icon name="Paperclip" size={15} />Documents
        <button className="more btn small plain" disabled={busy} onClick={() => input.current?.click()}><Icon name="Upload" size={15} />{busy ? 'Uploading…' : 'Add'}</button>
      </div>
      <input ref={input} type="file" multiple hidden accept="application/pdf,image/*,.docx,.xlsx,.txt,.csv" onChange={(e) => e.target.files?.length && upload([...e.target.files])} />
      {files.length ? files.map((f) => (
        <div className="row" key={f.id}>
          <div className="icon-tile"><Icon name={FILE_ICON(f.data.mime)} size={17} /></div>
          <button className="grow" style={{ color: 'var(--text)', textAlign: 'left' }} onClick={() => openFile(f, setViewing)}>
            <div className="t">{f.data.name}</div>
            <div className="s">{(f.data.size / 1024 / 1024).toFixed(f.data.size > 1e6 ? 1 : 2)} MB · {fmtDate(f.createdAt.slice(0, 10))} · encrypted</div>
          </button>
          <button className="btn small plain danger" aria-label="Delete file" onClick={() => remove(f)}><Icon name="Trash2" size={16} /></button>
        </div>
      )) : <Empty icon="FileLock2">Passport scans, contracts, insurance certificates… stored encrypted.</Empty>}
      {viewing && (
        <Sheet title={viewing.name} size="wide" onClose={() => setViewing(null)}
          right={<a className="btn plain" href={viewing.url} download={viewing.name}>Save</a>}>
          <div className="sheet-body" style={{ display: 'grid', placeItems: 'center' }}>
            <img src={viewing.url} alt={viewing.name} style={{ maxWidth: '100%', maxHeight: '75dvh', borderRadius: 12 }} />
          </div>
        </Sheet>
      )}
    </div>
  );
}

// Files are fetched with the session (never a plain link), so they open inside the app on iPhone
// too; images show in a viewer, other files are handed to the device to open or save.
async function openFile(f, setViewing) {
  try {
    const res = await fetch(`/api/files/${f.id}`, { credentials: 'same-origin', cache: 'no-store' });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || 'Could not open the file');
    const url = URL.createObjectURL(await res.blob());
    if (/^image\/(jpeg|png|webp)$/.test(f.data.mime)) {
      setViewing({ url, name: f.data.name });
    } else {
      const a = document.createElement('a');
      a.href = url;
      a.download = f.data.name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    }
  } catch (e) {
    toast(e.message, 'bad');
  }
}

// ---------- reminders ----------
export function ReminderRow({ r, showAbout = true }) {
  const [edit, setEdit] = useState(false);
  const d = r.data;
  const overdue = !d.done && d.dueAt && d.dueAt < new Date().toISOString().slice(0, 16) && daysUntil(d.dueAt) <= 0;
  return (
    <>
      <div className="row">
        <button className={cls('check', d.done && 'on')} style={{ padding: 0 }} aria-label={d.done ? 'Mark not done' : 'Mark done'}
          onClick={() => completeReminder(r.id, d.done).then(() => !d.done && toast(d.repeat && d.repeat !== 'Never' ? 'Done — next one scheduled' : 'Done')).catch((e) => toast(e.message, 'bad'))}>
          <span className="box">{d.done && <Icon name="Check" size={14} strokeWidth={3} />}</span>
        </button>
        <button className="grow" style={{ textAlign: 'left', color: 'var(--text)' }} onClick={() => setEdit(true)}>
          <div className="t" style={d.done ? { color: 'var(--text2)', textDecoration: 'line-through' } : undefined}>{d.title}</div>
          <div className="s">
            <span style={overdue ? { color: 'var(--red)' } : undefined}>{relDay(d.dueAt)}{d.dueAt?.length > 10 ? ` · ${fmtDateTime(d.dueAt).split(' · ').pop()}` : ''}</span>
            {d.kind ? ` · ${d.kind}` : ''}
            {showAbout && d.relatedId && get(d.relatedId) ? ` · ${titleOf(get(d.relatedId))}` : ''}
            {d.repeat && d.repeat !== 'Never' ? ` · repeats ${d.repeat.toLowerCase()}` : ''}
          </div>
        </button>
        {d.notify !== false && !d.done && <Icon name="Bell" size={15} color="var(--text3)" />}
      </div>
      {edit && <EditSheet type="reminders" record={r} onClose={() => setEdit(false)} />}
    </>
  );
}

export function RemindersCard({ rec }) {
  const [adding, setAdding] = useState(false);
  const list = useRecords('reminders').filter((r) => r.data.relatedId === rec.id).sort((a, b) => (a.data.done - b.data.done) || (a.data.dueAt || '').localeCompare(b.data.dueAt || ''));
  return (
    <div className="card flush">
      <div className="card-title" style={{ padding: '16px 18px 0' }}>
        <Icon name="BellRing" size={15} />Reminders
        <button className="more btn small plain" onClick={() => setAdding(true)}><Icon name="Plus" size={15} />Add</button>
      </div>
      {list.length ? list.slice(0, 8).map((r) => <ReminderRow key={r.id} r={r} showAbout={false} />) : <Empty icon="BellPlus">No reminders for this {ENTITIES[rec.type].singular.toLowerCase()}.</Empty>}
      {adding && <EditSheet type="reminders" record={null} initial={{ relatedId: rec.id }} onClose={() => setAdding(false)} />}
    </div>
  );
}
