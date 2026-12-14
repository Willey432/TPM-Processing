import { useEffect, useState } from 'react';
import { useSettings, updateRecord, get } from '../store.js';
import { api, post } from '../api.js';
import { Icon, Sheet, Switch, toast, confirmDialog, Empty } from '../components/ui.jsx';
import { cls } from '../lib.js';
import { EnrollSteps } from './Auth.jsx';

export function SettingsPage({ me, onLock, onSignOut }) {
  const isAdmin = me?.role === 'admin';
  return (
    <div className="page narrow">
      <div className="page-head"><div><h1>Settings</h1><div className="sub">Signed in as {me?.name} ({me?.username})</div></div></div>
      <div className="grid">
        {isAdmin && <General />}
        <Notifications />
        <Security onLock={onLock} onSignOut={onSignOut} />
        {isAdmin && <Users me={me} />}
        {isAdmin && <Backups />}
        {isAdmin && <AuditLog />}
        <InstallHelp />
      </div>
    </div>
  );
}

function SettingRow({ icon, color, title, sub, children }) {
  return (
    <div className="row">
      {icon && <div className={cls('icon-tile', color)}><Icon name={icon} size={17} /></div>}
      <div className="grow"><div className="t" style={{ whiteSpace: 'normal' }}>{title}</div>{sub && <div className="s" style={{ whiteSpace: 'normal' }}>{sub}</div>}</div>
      {children}
    </div>
  );
}

function General() {
  const s = useSettings();
  const save = async (patch) => {
    const rec = get('settings');
    try {
      await updateRecord('settings', { ...rec.data, ...patch }, rec.version);
    } catch (e) {
      toast(e.message, 'bad');
    }
  };
  return (
    <div className="card flush">
      <div className="card-title" style={{ padding: '16px 18px 0' }}>General</div>
      <SettingRow icon="Building2" title="Company name" sub="Shown on trip sheets and in your authenticator app">
        <input className="box-input" style={{ maxWidth: 220 }} defaultValue={s.companyName} onBlur={(e) => e.target.value !== s.companyName && save({ companyName: e.target.value.trim() || 'Charter Portal' })} />
      </SettingRow>
      <SettingRow icon="BadgeAlert" color="orange" title="Warn about expirations" sub="Certifications, medicals, passports and insurance show on the Overview this far ahead">
        <select className="btn small" style={{ appearance: 'none' }} value={s.expiringDays || 90} onChange={(e) => save({ expiringDays: Number(e.target.value) })}>
          {[30, 60, 90, 120, 180].map((n) => <option key={n} value={n}>{n} days</option>)}
        </select>
      </SettingRow>
      <SettingRow icon="LockKeyhole" color="red" title="Lock after inactivity" sub="Every device asks for your password again after this long without use">
        <select className="btn small" style={{ appearance: 'none' }} value={s.idleLockMinutes || 15} onChange={(e) => save({ idleLockMinutes: Number(e.target.value) })}>
          {[5, 10, 15, 30, 60, 120].map((n) => <option key={n} value={n}>{n < 60 ? `${n} min` : `${n / 60} h`}</option>)}
        </select>
      </SettingRow>
      <SettingRow icon="EyeOff" color="purple" title="Discreet notifications" sub="Lock-screen notifications never show client names or trip details">
        <Switch on={s.discreetNotifications !== false} onChange={(v) => save({ discreetNotifications: v })} label="Discreet notifications" />
      </SettingRow>
      <SettingRow icon="Sunrise" color="blue" title="Morning summary" sub="A notification with today's legs, due reminders and expirations">
        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          {s.dailyDigest !== false && <input type="time" className="box-input" style={{ width: 150, colorScheme: 'dark' }} value={s.digestTime || '07:30'} onChange={(e) => save({ digestTime: e.target.value })} />}
          <Switch on={s.dailyDigest !== false} onChange={(v) => save({ dailyDigest: v })} label="Morning summary" />
        </div>
      </SettingRow>
    </div>
  );
}

function urlB64(key) {
  const pad = '='.repeat((4 - (key.length % 4)) % 4);
  const raw = atob((key + pad).replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

function Notifications() {
  const supported = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
  const [sub, setSub] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!supported) return;
    navigator.serviceWorker.ready.then((r) => r.pushManager.getSubscription()).then(setSub).catch(() => {});
  }, [supported]);
  const enable = async () => {
    setBusy(true);
    try {
      if ((await Notification.requestPermission()) !== 'granted') throw new Error('Notifications are blocked for this site in your device settings');
      const reg = await navigator.serviceWorker.ready;
      const { key } = await api('/api/push/key');
      const s = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlB64(key) });
      await post('/api/push/subscribe', s.toJSON());
      setSub(s);
      toast('Notifications on for this device');
    } catch (e) {
      toast(e.message, 'bad');
    } finally {
      setBusy(false);
    }
  };
  const disable = async () => {
    await post('/api/push/unsubscribe', { endpoint: sub.endpoint }).catch(() => {});
    await sub.unsubscribe().catch(() => {});
    setSub(null);
  };
  const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone;
  const ios = /iPhone|iPad|Macintosh/.test(navigator.userAgent) && 'ontouchend' in document;
  return (
    <div className="card flush">
      <div className="card-title" style={{ padding: '16px 18px 0' }}>Notifications on this device</div>
      {!supported || (ios && !standalone) ? (
        <SettingRow icon="BellOff" color="orange" title="Add the portal to your Home Screen first" sub="On iPhone and iPad, notifications work once the portal is on the Home Screen: tap Share, then “Add to Home Screen”, and open it from there." />
      ) : (
        <>
          <SettingRow icon="Bell" title="Reminders and alerts" sub={sub ? 'This device gets reminder alerts, the morning summary and new sign-in warnings.' : 'Turn on to get reminder alerts on this device.'}>
            {sub ? <button className="btn small danger" onClick={disable}>Turn off</button> : <button className="btn small primary" disabled={busy} onClick={enable}>Turn on</button>}
          </SettingRow>
          {sub && <SettingRow icon="Send" title="Send a test notification"><button className="btn small" onClick={() => post('/api/push/test').then((r) => toast(`Sent to ${r.sent} device${r.sent === 1 ? '' : 's'}`)).catch((e) => toast(e.message, 'bad'))}>Test</button></SettingRow>}
        </>
      )}
    </div>
  );
}

function Security({ onLock, onSignOut }) {
  const [sessions, setSessions] = useState(null);
  const [sheet, setSheet] = useState(null);
  const load = () => api('/api/auth/sessions').then(setSessions).catch(() => {});
  useEffect(() => { load(); }, []);
  const revoke = async (s) => {
    if (!(await confirmDialog({ title: `Sign out ${s.device}?`, message: 'That device will need your password and an authenticator code to get back in.', confirm: 'Sign out' }))) return;
    await api(`/api/auth/sessions/${s.id}`, { method: 'DELETE' }).catch((e) => toast(e.message, 'bad'));
    load();
  };
  return (
    <div className="card flush">
      <div className="card-title" style={{ padding: '16px 18px 0' }}>Security</div>
      <SettingRow icon="KeyRound" title="Password" sub="Changing it signs out your other devices"><button className="btn small" onClick={() => setSheet('password')}>Change</button></SettingRow>
      <SettingRow icon="Smartphone" title="Authenticator app" sub="6-digit codes are required at every new sign-in"><button className="btn small" onClick={() => setSheet('2fa')}>Move to a new phone</button></SettingRow>
      <SettingRow icon="Lock" title="Lock now" sub="Hide everything until you enter your password"><button className="btn small" onClick={onLock}>Lock</button></SettingRow>
      <SettingRow icon="LogOut" color="red" title="Sign out of this device"><button className="btn small danger" onClick={onSignOut}>Sign out</button></SettingRow>
      <div className="card-title" style={{ padding: '18px 18px 0' }}>Signed-in devices</div>
      {sessions ? sessions.sessions.map((s) => (
        <SettingRow key={s.id} icon={/iPhone|Android/.test(s.device) ? 'Smartphone' : /iPad/.test(s.device) ? 'Tablet' : 'Laptop'} color="blue"
          title={<>{s.device}{s.id === sessions.current && <span className="pill green" style={{ marginLeft: 8 }}>This device</span>}{sessions.push.includes(s.id) && <Icon name="Bell" size={14} style={{ marginLeft: 6, verticalAlign: -2 }} color="var(--text2)" />}</>}
          sub={`Signed in ${new Date(s.created_at).toLocaleDateString()} · last seen ${new Date(s.last_seen).toLocaleString()} · ${s.ip}${s.stage !== 'full' ? ' · sign-in not finished' : ''}`}>
          {s.id !== sessions.current && <button className="btn small danger" onClick={() => revoke(s)}>Sign out</button>}
        </SettingRow>
      )) : <Empty>Loading…</Empty>}
      {sheet === 'password' && <PasswordSheet onClose={() => { setSheet(null); load(); }} />}
      {sheet === '2fa' && (
        <Sheet title="New authenticator" size="small" onClose={() => { setSheet(null); load(); }}>
          {(close) => <div className="sheet-body"><EnrollSteps needPassword onDone={close} /></div>}
        </Sheet>
      )}
    </div>
  );
}

function PasswordSheet({ onClose }) {
  const [f, setF] = useState({ current: '', next: '', again: '', code: '' });
  const [err, setErr] = useState('');
  const submit = async (close) => {
    setErr('');
    if (f.next !== f.again) return setErr('The new passwords don’t match');
    try {
      await post('/api/auth/password', { current: f.current, next: f.next, code: f.code });
      toast('Password changed. Other devices were signed out.');
      close();
    } catch (e) {
      setErr(e.message);
    }
  };
  const input = (k, label, type = 'password', extra = {}) => (
    <input className="box-input" type={type} placeholder={label} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} {...extra} />
  );
  return (
    <Sheet title="Change password" size="small" onClose={onClose}>
      {(close) => (
        <form className="sheet-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }} onSubmit={(e) => { e.preventDefault(); submit(close); }}>
          {input('current', 'Current password', 'password', { autoComplete: 'current-password' })}
          {input('next', 'New password (12+ characters)', 'password', { autoComplete: 'new-password' })}
          {input('again', 'New password again', 'password', { autoComplete: 'new-password' })}
          {input('code', 'Authenticator code', 'text', { inputMode: 'numeric', autoComplete: 'one-time-code', maxLength: 6 })}
          {err && <div className="alert bad">{err}</div>}
          <button className="btn primary block" type="submit">Change password</button>
        </form>
      )}
    </Sheet>
  );
}

function Users({ me }) {
  const [users, setUsers] = useState([]);
  const [adding, setAdding] = useState(false);
  const [action, setAction] = useState(null);
  const load = () => api('/api/users').then((r) => setUsers(r.users)).catch(() => {});
  useEffect(() => { load(); }, []);
  return (
    <div className="card flush">
      <div className="card-title" style={{ padding: '16px 18px 0' }}>People who can sign in
        <button className="more btn small plain" onClick={() => setAdding(true)}><Icon name="UserPlus" size={15} />Add</button>
      </div>
      {users.map((u) => (
        <SettingRow key={u.id} icon={u.role === 'admin' ? 'ShieldCheck' : 'UserRound'} color={u.disabled ? 'red' : undefined}
          title={<>{u.name} <span style={{ color: 'var(--text2)', fontWeight: 400 }}>({u.username})</span></>}
          sub={[u.role === 'admin' ? 'Administrator' : 'Assistant: can’t reveal passport numbers, delete records or change settings', u.has2fa ? 'Authenticator set up' : 'Will set up an authenticator at first sign-in', u.disabled && 'Disabled'].filter(Boolean).join(' · ')}>
          {u.id !== me.id && (
            <select className="btn small" style={{ appearance: 'none' }} value="" onChange={(e) => setAction({ user: u, kind: e.target.value })}>
              <option value="" disabled>Manage</option>
              <option value="password">Set a new password</option>
              <option value="reset2fa">Reset authenticator</option>
              <option value="toggle">{u.disabled ? 'Enable' : 'Disable'}</option>
            </select>
          )}
        </SettingRow>
      ))}
      {adding && <AddUserSheet onClose={() => { setAdding(false); load(); }} />}
      {action && <UserActionSheet {...action} onClose={() => { setAction(null); load(); }} />}
    </div>
  );
}

function AddUserSheet({ onClose }) {
  const [f, setF] = useState({ username: '', name: '', password: '', role: 'assistant', confirmPassword: '' });
  const [err, setErr] = useState('');
  return (
    <Sheet title="Add a person" size="small" onClose={onClose}>
      {(close) => (
        <form className="sheet-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }} onSubmit={async (e) => {
          e.preventDefault();
          try { await post('/api/users', f); toast('Added. They set up an authenticator at first sign-in.'); close(); } catch (ex) { setErr(ex.message); }
        }}>
          <input className="box-input" placeholder="Full name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
          <input className="box-input" placeholder="Username" autoCapitalize="off" value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} />
          <input className="box-input" type="password" autoComplete="new-password" placeholder="Temporary password (12+ characters)" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} />
          <div className="seg" style={{ alignSelf: 'flex-start' }}>
            <button type="button" className={cls(f.role === 'assistant' && 'on')} onClick={() => setF({ ...f, role: 'assistant' })}>Assistant</button>
            <button type="button" className={cls(f.role === 'admin' && 'on')} onClick={() => setF({ ...f, role: 'admin' })}>Administrator</button>
          </div>
          <input className="box-input" type="password" autoComplete="current-password" placeholder="Your password, to confirm" value={f.confirmPassword} onChange={(e) => setF({ ...f, confirmPassword: e.target.value })} />
          {err && <div className="alert bad">{err}</div>}
          <button className="btn primary block" type="submit">Add</button>
        </form>
      )}
    </Sheet>
  );
}

function UserActionSheet({ user, kind, onClose }) {
  const [pw, setPw] = useState('');
  const [next, setNext] = useState('');
  const [err, setErr] = useState('');
  const title = kind === 'password' ? `New password for ${user.name}` : kind === 'reset2fa' ? `Reset ${user.name}’s authenticator` : `${user.disabled ? 'Enable' : 'Disable'} ${user.name}`;
  return (
    <Sheet title={title} size="small" onClose={onClose}>
      {(close) => (
        <form className="sheet-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }} onSubmit={async (e) => {
          e.preventDefault();
          const body = { confirmPassword: pw };
          if (kind === 'password') body.newPassword = next;
          if (kind === 'reset2fa') body.reset2fa = true;
          if (kind === 'toggle') body.disabled = !user.disabled;
          try { await api(`/api/users/${user.id}`, { method: 'PATCH', body }); toast('Done'); close(); } catch (ex) { setErr(ex.message); }
        }}>
          <p style={{ margin: 0, color: 'var(--text2)', fontSize: 15 }}>
            {kind === 'reset2fa' ? 'They are signed out everywhere and set up a new authenticator at their next sign-in.' : kind === 'toggle' && !user.disabled ? 'They are signed out everywhere and can’t sign in until you enable them.' : 'They are signed out everywhere.'}
          </p>
          {kind === 'password' && <input className="box-input" type="password" autoComplete="new-password" placeholder="New password (12+ characters)" value={next} onChange={(e) => setNext(e.target.value)} />}
          <input className="box-input" type="password" autoComplete="current-password" placeholder="Your password, to confirm" value={pw} onChange={(e) => setPw(e.target.value)} />
          {err && <div className="alert bad">{err}</div>}
          <button className="btn primary block" type="submit">Confirm</button>
        </form>
      )}
    </Sheet>
  );
}

function Backups() {
  const [info, setInfo] = useState(null);
  const [asking, setAsking] = useState(false);
  useEffect(() => { api('/api/backup/info').then(setInfo).catch(() => {}); }, []);
  const download = async (password, close) => {
    const res = await fetch('/api/backup/download', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Portal': '1' }, body: JSON.stringify({ password }) });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || 'Backup failed');
    const name = /filename="([^"]+)"/.exec(res.headers.get('content-disposition') || '')?.[1] || 'portal-backup.db';
    const url = URL.createObjectURL(await res.blob());
    const a = Object.assign(document.createElement('a'), { href: url, download: name });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    close();
  };
  return (
    <div className="card flush">
      <div className="card-title" style={{ padding: '16px 18px 0' }}>Backups</div>
      <SettingRow icon="DatabaseBackup" title="Automatic backups" sub={info ? `Daily, last ${info.lastBackup ? new Date(info.lastBackup).toLocaleString() : 'never'}. Kept 30 days in ${info.dataDir}\\backups (or /backups).` : '…'} />
      <SettingRow icon="KeyRound" color="orange" title="Your encryption key" sub={info ? `Backups can only be opened with the key at ${info.keyFile}. Keep a copy in your password manager: without it, backups are unreadable — by anyone, including you.` : '…'} />
      <SettingRow icon="Download" title="Download an encrypted backup" sub="For an off-site copy (USB drive, cloud storage). Useless without your key.">
        <button className="btn small" onClick={() => setAsking(true)}>Download</button>
      </SettingRow>
      {asking && <PasswordPrompt title="Download backup" onClose={() => setAsking(false)} onSubmit={download} />}
    </div>
  );
}

function PasswordPrompt({ title, onClose, onSubmit }) {
  const [pw, setPw] = useState('');
  const [err, setErr] = useState('');
  return (
    <Sheet title={title} size="small" onClose={onClose}>
      {(close) => (
        <form className="sheet-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }} onSubmit={async (e) => { e.preventDefault(); try { await onSubmit(pw, close); } catch (ex) { setErr(ex.message); } }}>
          <input className="box-input" type="password" autoFocus autoComplete="current-password" placeholder="Your password" value={pw} onChange={(e) => setPw(e.target.value)} />
          {err && <div className="alert bad">{err}</div>}
          <button className="btn primary block" type="submit">Continue</button>
        </form>
      )}
    </Sheet>
  );
}

const AUDIT_ICON = {
  login: ['LogIn', ''], 'sign-in-failed': ['ShieldAlert', 'red'], reveal: ['Eye', 'orange'], manifest: ['FileText', 'orange'], delete: ['Trash2', 'red'],
  'backup-downloaded': ['Download', 'orange'], 'file-opened': ['FileLock2', 'blue'], create: ['Plus', ''], update: ['Pencil', 'blue'], 'sign-out': ['LogOut', ''],
  'device-signed-out': ['LogOut', 'orange'], 'password-changed': ['KeyRound', 'orange'], 'session-ended': ['ShieldAlert', 'red'], 'recovery-code-used': ['LifeBuoy', 'red'],
};
function AuditLog() {
  const [entries, setEntries] = useState(null);
  const [all, setAll] = useState(false);
  useEffect(() => { api('/api/audit?limit=300').then((r) => setEntries(r.entries)).catch(() => {}); }, []);
  const important = (e) => !['create', 'update'].includes(e.action);
  const list = (entries || []).filter((e) => all || important(e)).slice(0, 80);
  return (
    <div className="card flush">
      <div className="card-title" style={{ padding: '16px 18px 0' }}>Security log
        <div className="seg more" style={{ marginLeft: 'auto' }}><button className={cls(!all && 'on')} onClick={() => setAll(false)}>Security</button><button className={cls(all && 'on')} onClick={() => setAll(true)}>Everything</button></div>
      </div>
      {entries === null ? <Empty>Loading…</Empty> : list.length ? list.map((e) => {
        const [icon, color] = AUDIT_ICON[e.action] || ['Activity', ''];
        return (
          <SettingRow key={e.id} icon={icon} color={color}
            title={<>{e.action.replace(/-/g, ' ').replace(/^./, (c) => c.toUpperCase())}{e.detail ? <span style={{ color: 'var(--text2)', fontWeight: 400 }}> · {e.detail}</span> : null}</>}
            sub={`${new Date(e.at).toLocaleString()}${e.username ? ` · ${e.username}` : ''}${e.ip ? ` · ${e.ip}` : ''}`} />
        );
      }) : <Empty>No entries yet.</Empty>}
    </div>
  );
}

function InstallHelp() {
  return (
    <div className="card">
      <div className="card-title">Use it like an app</div>
      <div style={{ fontSize: 15, color: 'var(--text2)', display: 'grid', gap: 8 }}>
        <div><b style={{ color: 'var(--text)' }}>iPhone & iPad:</b> open the portal in Safari, tap Share <Icon name="Share" size={14} style={{ verticalAlign: -2 }} />, then “Add to Home Screen”. It opens full-screen and can send notifications.</div>
        <div><b style={{ color: 'var(--text)' }}>Windows:</b> in Edge or Chrome, use the install icon in the address bar (or ⋯ → Apps → Install).</div>
        <div><b style={{ color: 'var(--text)' }}>Shortcuts:</b> Ctrl/⌘ K searches everything.</div>
      </div>
    </div>
  );
}
