import { useEffect, useId, useMemo, useState } from 'react';
import { ENTITIES, fieldsOf } from '../../shared/schema.js';
import { all, get, createRecord, adoptAirport } from '../store.js';
import { api } from '../api.js';
import { titleOf, subtitleOf, cls } from '../lib.js';
import { Icon, Sheet, Switch, Stars, toast, useDebounced, Avatar } from './ui.jsx';

const primaryKey = (type) => fieldsOf(type).find((f) => f.required && f.type === 'text')?.key || 'name';

// ---------- one field ----------
export function Field({ f, value, onChange, masked, record }) {
  const id = `f-${f.key}-${useId().replace(/:/g, '')}`;
  const label = (
    <label htmlFor={id}>
      {f.label}
      {f.required && <span className="req">*</span>}
      {f.sensitive && <Icon name="Lock" size={12} />}
    </label>
  );
  return (
    <div className={cls('field', f.span === 2 && 'span2')}>
      {['boolean'].includes(f.type) ? (
        <div className="switch-row"><span className="label" style={{ fontSize: 15, color: 'var(--text)' }}>{f.label}</span><Switch on={!!value} onChange={onChange} label={f.label} /></div>
      ) : (
        <>
          {label}
          <Control f={f} id={id} value={value} onChange={onChange} masked={masked} record={record} />
        </>
      )}
    </div>
  );
}

function Control({ f, id, value, onChange, masked, record }) {
  const common = { id, className: 'input', placeholder: f.placeholder || '' };
  switch (f.type) {
    case 'textarea':
      return <textarea {...common} rows={2} value={value ?? ''} onChange={(e) => onChange(e.target.value)} />;
    case 'email':
      return <input {...common} type="email" inputMode="email" autoCapitalize="off" value={value ?? ''} onChange={(e) => onChange(e.target.value)} />;
    case 'phone':
      return <input {...common} type="tel" inputMode="tel" value={value ?? ''} onChange={(e) => onChange(e.target.value)} />;
    case 'url':
      return <input {...common} type="url" inputMode="url" autoCapitalize="off" placeholder={f.placeholder || 'https://'} value={value ?? ''} onChange={(e) => onChange(e.target.value)} />;
    case 'number':
      return <input {...common} type="number" inputMode="decimal" value={value ?? ''} onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))} />;
    case 'money':
      return (
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <span style={{ color: 'var(--text2)' }}>$</span>
          <input {...common} type="number" inputMode="decimal" step="0.01" value={value ?? ''} onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))} />
        </div>
      );
    case 'date':
      return <input {...common} type="date" value={value ?? ''} onChange={(e) => onChange(e.target.value || null)} />;
    case 'datetime':
      return <input {...common} type="datetime-local" value={value ?? ''} onChange={(e) => onChange(e.target.value || null)} />;
    case 'select':
      return (
        <select {...common} value={value ?? ''} onChange={(e) => onChange(e.target.value || null)}>
          <option value="">—</option>
          {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
          {value && !f.options.includes(value) && <option value={value}>{value}</option>}
        </select>
      );
    case 'multiselect':
      return (
        <div className="chips" style={{ padding: '4px 0' }}>
          {f.options.map((o) => {
            const on = (value || []).includes(o);
            return <button type="button" key={o} className={cls('chip', on && 'on')} onClick={() => onChange(on ? value.filter((x) => x !== o) : [...(value || []), o])}>{on && <Icon name="Check" size={14} />}{o}</button>;
          })}
        </div>
      );
    case 'tags':
      return <Tags f={f} id={id} value={value || []} onChange={onChange} />;
    case 'rating':
      return <div style={{ padding: '2px 0' }}><Stars value={value || 0} onChange={onChange} size={22} /></div>;
    case 'checklist':
      return (
        <div className="checklist">
          {f.options.map((o) => {
            const on = !!(value || {})[o];
            return (
              <button type="button" key={o} className={cls('check', on && 'on')} onClick={() => onChange({ ...(value || {}), [o]: !on })}>
                <span className="box">{on && <Icon name="Check" size={14} strokeWidth={3} />}</span><span className="lbl">{o}</span>
              </button>
            );
          })}
        </div>
      );
    case 'ref':
      return <RefControl f={f} value={value} onChange={onChange} />;
    case 'refs':
      return <RefsControl f={f} value={value || []} onChange={onChange} />;
    case 'list':
      return <ListControl f={f} value={value || []} onChange={onChange} record={record} />;
    default:
      if (f.sensitive) return <SensitiveInput {...common} value={value} onChange={onChange} masked={masked} />;
      return (
        <>
          <input
            {...common} type="text" value={value ?? ''} list={f.suggestions ? `${id}-dl` : undefined}
            autoCapitalize={f.upper ? 'characters' : 'words'}
            onChange={(e) => onChange(f.upper ? e.target.value.toUpperCase() : e.target.value)}
          />
          {f.suggestions && <datalist id={`${id}-dl`}>{f.suggestions.map((s) => <option key={s} value={s} />)}</datalist>}
        </>
      );
  }
}

// Sensitive values never come to the device; the field shows the masked value and only a typed
// replacement (or an explicit clear) is sent.
function SensitiveInput({ value, onChange, masked, ...rest }) {
  const cleared = value === null;
  return (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
      <input
        {...rest} type="text" autoComplete="off" autoCorrect="off" autoCapitalize="characters" spellCheck={false}
        placeholder={cleared ? 'Will be removed' : masked ? `${masked} — type to replace` : 'Not on file'}
        value={typeof value === 'string' ? value : ''} onChange={(e) => onChange(e.target.value.toUpperCase())}
      />
      {masked && !cleared && value === undefined && <button type="button" className="btn small plain danger" onClick={() => onChange(null)}>Clear</button>}
      {(cleared || typeof value === 'string') && masked && <button type="button" className="btn small plain" onClick={() => onChange(undefined)}>Undo</button>}
    </div>
  );
}

function Tags({ f, id, value, onChange }) {
  const [text, setText] = useState('');
  const add = (t) => {
    const v = t.trim();
    if (v && !value.some((x) => x.toLowerCase() === v.toLowerCase())) onChange([...value, v]);
    setText('');
  };
  const suggestions = (f.suggestions || []).filter((s) => !value.includes(s));
  return (
    <div>
      {value.length > 0 && (
        <div className="chips" style={{ marginBottom: 8 }}>
          {value.map((t) => (
            <button type="button" key={t} className={cls('chip', f.alert && 'red')} onClick={() => onChange(value.filter((x) => x !== t))}>
              {t}<Icon name="X" size={14} className="x" />
            </button>
          ))}
        </div>
      )}
      <input
        id={id} className="input" value={text} list={suggestions.length ? `${id}-dl` : undefined}
        placeholder={f.placeholder || 'Type and press return'} enterKeyHint="done"
        onChange={(e) => {
          const v = e.target.value;
          if (v.endsWith(',')) add(v.slice(0, -1));
          else if (suggestions.includes(v)) add(v);
          else setText(v);
        }}
        onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add(text); } }}
        onBlur={() => text && add(text)}
      />
      {suggestions.length > 0 && <datalist id={`${id}-dl`}>{suggestions.map((s) => <option key={s} value={s} />)}</datalist>}
    </div>
  );
}

// ---------- linked records ----------
function RefLabel({ id }) {
  const r = get(id);
  if (!r) return <span className="ph">Removed</span>;
  return <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{titleOf(r)}</span>;
}

function RefControl({ f, value, onChange }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <button type="button" className="picker-btn" onClick={() => setOpen(true)}>
          {value ? <RefLabel id={value} /> : <span className="ph">Choose…</span>}
          <Icon name="ChevronRight" size={16} className="chev" />
        </button>
        {value && <button type="button" className="btn small plain" aria-label="Clear" onClick={() => onChange(null)}><Icon name="X" size={15} /></button>}
      </div>
      {open && <RefPicker f={f} onClose={() => setOpen(false)} onPick={(id) => { onChange(id); setOpen(false); }} />}
    </>
  );
}

function RefsControl({ f, value, onChange }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <div className="chips" style={{ padding: '3px 0' }}>
        {value.map((id) => (
          <button type="button" key={id} className="chip" onClick={() => onChange(value.filter((x) => x !== id))}>
            <RefLabel id={id} /><Icon name="X" size={14} className="x" />
          </button>
        ))}
        <button type="button" className="chip" style={{ color: 'var(--accent-hi)' }} onClick={() => setOpen(true)}><Icon name="Plus" size={15} />Add</button>
      </div>
      {open && <RefPicker f={f} exclude={value} onClose={() => setOpen(false)} onPick={(id) => { onChange([...value, id]); }} multi />}
    </>
  );
}

export function RefPicker({ f, onClose, onPick, exclude = [], multi }) {
  const [q, setQ] = useState('');
  const [remote, setRemote] = useState([]);
  const [busy, setBusy] = useState(false);
  const dq = useDebounced(q, 160);
  const types = f.ref;
  const local = useMemo(() => {
    const s = dq.trim().toLowerCase();
    const out = [];
    for (const t of types) {
      for (const r of all(t)) {
        if (exclude.includes(r.id)) continue;
        const hay = `${titleOf(r)} ${subtitleOf(r)} ${r.data.iata || ''} ${r.data.otherCodes || ''} ${r.data.city || ''}`.toLowerCase();
        if (!s || hay.includes(s)) out.push(r);
      }
    }
    return out.sort((a, b) => titleOf(a).localeCompare(titleOf(b))).slice(0, 60);
  }, [dq, types, exclude]);

  useEffect(() => {
    if (!f.airport || dq.trim().length < 2) { setRemote([]); return; }
    let live = true;
    api(`/api/airports/search?q=${encodeURIComponent(dq.trim())}`).then((r) => {
      if (live) {
        const have = new Set(all('airports').map((a) => a.data.icao));
        setRemote(r.results.filter((a) => !have.has(a.icao)));
      }
    }).catch(() => {});
    return () => { live = false; };
  }, [dq, f.airport]);

  const pick = async (fn) => {
    if (busy) return;
    setBusy(true);
    try {
      const rec = await fn();
      onPick(rec.id);
      if (multi) setQ('');
    } catch (e) {
      toast(e.message, 'bad');
    } finally {
      setBusy(false);
    }
  };
  const createType = types.find((t) => t !== 'airports');
  const singular = ENTITIES[createType]?.singular?.toLowerCase();

  return (
    <Sheet title={f.label} onClose={onClose} right={multi ? (close) => <button className="btn plain" onClick={close}>Done</button> : undefined}>
      <div style={{ padding: '12px 16px 8px' }}>
        <div className="search-input">
          <Icon name="Search" size={17} />
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder={f.airport ? 'ICAO, IATA, city or airport name' : 'Search'} />
        </div>
      </div>
      <div className="sheet-body popover-list" style={{ paddingTop: 4 }}>
        <div className="list" style={{ background: 'var(--bg2)' }}>
          {local.map((r) => (
            <button key={r.id} className="row" onClick={() => pick(async () => r)}>
              <div className="grow"><div className="t">{titleOf(r)}</div>{subtitleOf(r) && <div className="s">{subtitleOf(r)}</div>}</div>
              {types.length > 1 && <span className="pill">{ENTITIES[r.type].singular}</span>}
            </button>
          ))}
          {remote.map((a) => (
            <button key={a.icao} className="row" onClick={() => pick(() => adoptAirport(a.icao))}>
              <div className="grow"><div className="t">{a.icao}{a.iata ? ` / ${a.iata}` : ''}{a.otherCodes ? ` (${a.otherCodes.split(' ')[0]})` : ''} · {a.name}</div><div className="s">{[a.city, a.region, a.country].filter(Boolean).join(', ')} · {a.runwayFt.toLocaleString()} ft runway</div></div>
              <Icon name="Plus" size={18} color="var(--accent-hi)" />
            </button>
          ))}
          {createType && q.trim() && (
            <button className="row" onClick={() => pick(() => createRecord(createType, { [primaryKey(createType)]: q.trim() }))}>
              <Icon name="CirclePlus" size={20} color="var(--accent-hi)" />
              <div className="grow"><div className="t" style={{ color: 'var(--accent-hi)' }}>New {singular} “{q.trim()}”</div></div>
            </button>
          )}
          {!local.length && !remote.length && !q.trim() && <div className="empty">Nothing here yet. Type to search{createType ? ' or add one' : ''}.</div>}
        </div>
      </div>
    </Sheet>
  );
}

// ---------- rows of sub-fields (legs, certifications, contacts…) ----------
function ListControl({ f, value, onChange, record }) {
  const setRow = (i, key, v) => onChange(value.map((r, j) => (j === i ? { ...r, [key]: v } : r)));
  const addRow = () => {
    const row = {};
    // New legs start where the last one ended.
    if (f.key === 'legs' && value.length) {
      const last = value[value.length - 1];
      row.from = last.to;
      row.fboFrom = last.fboTo;
      row.pax = last.pax;
    }
    onChange([...value, row]);
  };
  const itemName = f.addLabel?.replace(/^Add /, '') || 'item';
  return (
    <div className="sublist">
      {value.map((row, i) => (
        <div className="subrow" key={i}>
          <div className="subrow-title">{itemName} {i + 1}</div>
          <button type="button" className="remove" aria-label={`Remove ${itemName} ${i + 1}`} onClick={() => onChange(value.filter((_, j) => j !== i))}><Icon name="Trash2" size={16} /></button>
          <div className="fields">
            {f.fields.map((sf) => <Field key={sf.key} f={sf} value={row[sf.key]} onChange={(v) => setRow(i, sf.key, v)} record={record} />)}
          </div>
        </div>
      ))}
      <button type="button" className="btn small" style={{ alignSelf: 'flex-start' }} onClick={addRow}><Icon name="Plus" size={16} />{f.addLabel || 'Add'}</button>
    </div>
  );
}

export { Avatar };
