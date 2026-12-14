import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';
import * as L from '../icons.js';
import { cls, initials } from '../lib.js';

export const Icon = ({ name, size = 20, ...p }) => {
  const C = L[name] || L.Circle;
  if (!C) return null;
  return <C size={size} strokeWidth={2} {...p} />;
};

// ---------- sheets ----------
export function Sheet({ title, onClose, children, footer, left, right, size, className, closeOnOverlay = true }) {
  const [closing, setClosing] = useState(false);
  const close = () => {
    if (closing) return;
    setClosing(true);
    setTimeout(onClose, 200);
  };
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') close(); };
    document.addEventListener('keydown', onKey);
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = '';
    };
  });
  return createPortal(
    <div className={cls('overlay', closing && 'closing', className)} onMouseDown={(e) => { if (closeOnOverlay && e.target === e.currentTarget) close(); }}>
      <div className={cls('sheet', size)} role="dialog" aria-modal="true" aria-label={title}>
        {title !== undefined && (
          <div className="sheet-head">
            {left !== undefined ? left : <button className="btn plain" onClick={close}>Close</button>}
            <h3>{title}</h3>
            {right !== undefined ? (typeof right === 'function' ? right(close) : right) : <span style={{ minWidth: 70 }} />}
          </div>
        )}
        {typeof children === 'function' ? children(close) : children}
        {footer && <div className="sheet-foot">{typeof footer === 'function' ? footer(close) : footer}</div>}
      </div>
    </div>,
    document.body,
  );
}

// ---------- toasts ----------
let toasts = [];
const tl = new Set();
let tid = 0;
export function toast(text, kind) {
  const id = ++tid;
  toasts = [...toasts, { id, text, kind }];
  tl.forEach((l) => l());
  setTimeout(() => { toasts = toasts.filter((t) => t.id !== id); tl.forEach((l) => l()); }, kind === 'bad' ? 4500 : 2400);
}
export function Toasts() {
  const list = useSyncExternalStore((f) => { tl.add(f); return () => tl.delete(f); }, () => toasts);
  return (
    <div className="toast-wrap" aria-live="polite">
      {list.map((t) => (
        <div key={t.id} className={cls('toast', t.kind)}>
          {t.kind === 'bad' ? <Icon name="CircleAlert" size={18} /> : <Icon name="CircleCheck" size={18} color="var(--accent-hi)" />}
          {t.text}
        </div>
      ))}
    </div>
  );
}

// ---------- confirm ----------
let confirmState = null;
const cl = new Set();
export function confirmDialog({ title, message, confirm = 'Delete', danger = true }) {
  return new Promise((resolve) => {
    confirmState = { title, message, confirm, danger, resolve };
    cl.forEach((l) => l());
  });
}
export function ConfirmHost() {
  const st = useSyncExternalStore((f) => { cl.add(f); return () => cl.delete(f); }, () => confirmState);
  if (!st) return null;
  const done = (v) => { confirmState = null; cl.forEach((l) => l()); st.resolve(v); };
  return (
    <Sheet size="small" onClose={() => done(false)}>
      {(close) => (
        <div className="sheet-body" style={{ textAlign: 'center', paddingTop: 26 }}>
          <h3 style={{ margin: '0 0 8px', fontSize: 19 }}>{st.title}</h3>
          {st.message && <p style={{ color: 'var(--text2)', margin: '0 0 20px' }}>{st.message}</p>}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <button className={cls('btn block', st.danger ? 'danger solid' : 'primary')} onClick={() => { close(); setTimeout(() => done(true), 0); }}>{st.confirm}</button>
            <button className="btn block" onClick={() => { close(); }}>Cancel</button>
          </div>
        </div>
      )}
    </Sheet>
  );
}

// ---------- small pieces ----------
export const Switch = ({ on, onChange, label }) => (
  <button type="button" role="switch" aria-checked={!!on} aria-label={label} className={cls('switch', on && 'on')} onClick={() => onChange(!on)} />
);

export const Avatar = ({ name, size, square, grey, icon }) => (
  <div className={cls('avatar', size, square && 'sq', grey && 'grey')}>{icon ? <Icon name={icon} size={size === 'lg' ? 34 : 20} /> : initials(name)}</div>
);

export function Stars({ value = 0, onChange, size = 16 }) {
  return (
    <span className="stars">
      {[1, 2, 3, 4, 5].map((n) => (
        <button key={n} type="button" disabled={!onChange} onClick={() => onChange?.(value === n ? 0 : n)} aria-label={`${n} stars`} style={{ cursor: onChange ? 'pointer' : 'default' }}>
          <Icon name="Star" size={size} className={n <= value ? '' : 'off'} fill={n <= value ? 'currentColor' : 'none'} />
        </button>
      ))}
    </span>
  );
}

export const Empty = ({ icon = 'Inbox', children }) => (
  <div className="empty"><Icon name={icon} size={26} /><div>{children}</div></div>
);

export function useDebounced(value, ms = 150) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export function AutoFocus({ children }) {
  const ref = useRef(null);
  useEffect(() => {
    // Not on phones: the keyboard covering the sheet is jarring.
    if (matchMedia('(min-width: 721px)').matches) ref.current?.querySelector('input,textarea')?.focus();
  }, []);
  return <div ref={ref}>{children}</div>;
}

export const STATUS_COLOR = {
  Inquiry: '', Quoted: 'blue', Booked: 'purple', Confirmed: 'green', 'In Progress': 'orange', Completed: '', Cancelled: 'red',
  Active: 'green', VIP: 'purple', Prospect: 'blue', Inactive: '', Freelance: 'blue', Available: 'green', 'In maintenance': 'orange',
};
export const StatusPill = ({ status }) => (status ? <span className={cls('pill', STATUS_COLOR[status])}>{status}</span> : null);
