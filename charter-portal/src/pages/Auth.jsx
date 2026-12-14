import { useEffect, useState } from 'react';
import { post } from '../api.js';
import { Icon } from '../components/ui.jsx';

function Card({ icon = 'Plane', title, lead, children }) {
  return (
    <div className="auth">
      <div className="auth-card">
        <div className="logo"><Icon name={icon} size={30} color="#fff" /></div>
        <h1>{title}</h1>
        {lead && <p className="lead">{lead}</p>}
        {children}
      </div>
    </div>
  );
}

function useSubmit(fn) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const run = async (e) => {
    e?.preventDefault();
    setBusy(true);
    setErr('');
    try {
      await fn();
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setBusy(false);
    }
  };
  return { busy, err, run };
}

export function Setup({ onDone }) {
  const [f, setF] = useState({ setupCode: '', name: '', username: '', password: '', again: '' });
  const { busy, err, run } = useSubmit(async () => {
    if (f.password !== f.again) throw new Error('The passwords don’t match');
    await post('/api/auth/setup', f, { quiet: true });
    onDone();
  });
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  return (
    <Card icon="ShieldCheck" title="Set up your portal" lead="Create the owner account. The setup code is shown in the server window on the computer running the portal.">
      <form className="stack" onSubmit={run}>
        <input className="box-input" placeholder="Setup code" inputMode="numeric" autoComplete="off" value={f.setupCode} onChange={set('setupCode')} />
        <input className="box-input" placeholder="Your name" autoComplete="name" value={f.name} onChange={set('name')} />
        <input className="box-input" placeholder="Username" autoCapitalize="off" autoComplete="username" value={f.username} onChange={set('username')} />
        <input className="box-input" type="password" placeholder="Password (12+ characters)" autoComplete="new-password" value={f.password} onChange={set('password')} />
        <input className="box-input" type="password" placeholder="Password again" autoComplete="new-password" value={f.again} onChange={set('again')} />
        {err && <div className="alert bad">{err}</div>}
        <button className="btn primary block" disabled={busy}>Continue</button>
      </form>
      <div className="auth-foot">Next you’ll connect an authenticator app for two-step sign-in.</div>
    </Card>
  );
}

export function Login({ onDone }) {
  const [f, setF] = useState({ username: '', password: '' });
  const { busy, err, run } = useSubmit(async () => {
    await post('/api/auth/login', f, { quiet: true });
    onDone();
  });
  return (
    <Card title="Charter Portal" lead="Private. Sign in to continue.">
      <form className="stack" onSubmit={run}>
        <input className="box-input" placeholder="Username" autoCapitalize="off" autoComplete="username" value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} />
        <input className="box-input" type="password" placeholder="Password" autoComplete="current-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} />
        {err && <div className="alert bad">{err}</div>}
        <button className="btn primary block" disabled={busy || !f.username || !f.password}>Sign in</button>
      </form>
    </Card>
  );
}

export function SecondFactor({ onDone, onCancel }) {
  const [code, setCode] = useState('');
  const [recovery, setRecovery] = useState(false);
  const [notice, setNotice] = useState('');
  const { busy, err, run } = useSubmit(async () => {
    const r = await post('/api/auth/verify', recovery ? { recoveryCode: code } : { code }, { quiet: true });
    if (recovery) setNotice(`Signed in. You have ${r.recoveryLeft} recovery codes left — set up your authenticator again in Settings.`);
    onDone();
  });
  useEffect(() => {
    if (!recovery && code.length === 6) run();
  }, [code]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Card icon="Smartphone" title="Enter your code" lead={recovery ? 'Type one of your recovery codes.' : 'Open your authenticator app and type the 6-digit code for Charter Portal.'}>
      <form className="stack" onSubmit={run}>
        <input
          className="box-input code" autoFocus value={code} placeholder={recovery ? 'XXXXX-XXXXX' : '000000'}
          inputMode={recovery ? 'text' : 'numeric'} autoComplete="one-time-code" maxLength={recovery ? 11 : 6}
          onChange={(e) => setCode(recovery ? e.target.value.toUpperCase() : e.target.value.replace(/\D/g, ''))}
          style={recovery ? { letterSpacing: '.1em', fontSize: 22 } : undefined}
        />
        {err && <div className="alert bad">{err}</div>}
        {notice && <div className="alert">{notice}</div>}
        <button className="btn primary block" disabled={busy}>Verify</button>
      </form>
      <div className="auth-foot">
        <button className="btn plain small" onClick={() => { setRecovery(!recovery); setCode(''); }}>{recovery ? 'Use the authenticator app' : 'Lost your phone? Use a recovery code'}</button>
        <br />
        <button className="btn plain small" style={{ color: 'var(--text2)' }} onClick={onCancel}>Cancel</button>
      </div>
    </Card>
  );
}

/** QR code → confirm a code → show recovery codes. Used at first sign-in and from Settings. */
export function EnrollSteps({ needPassword, onDone }) {
  const [info, setInfo] = useState(null);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [codes, setCodes] = useState(null);
  const [showKey, setShowKey] = useState(false);
  const [saved, setSaved] = useState(false);
  useEffect(() => { post('/api/auth/enroll/start', {}, { quiet: true }).then(setInfo).catch((e) => setInfo({ error: e.message })); }, []);
  const { busy, err, run } = useSubmit(async () => {
    const r = await post('/api/auth/enroll/confirm', { code, password }, { quiet: true });
    setCodes(r.recoveryCodes);
  });
  if (codes) {
    return (
      <div className="stack" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div className="alert info"><Icon name="LifeBuoy" size={18} />Save these recovery codes in your password manager. Each one gets you in once if you lose your phone.</div>
        <div className="recovery">{codes.map((c) => <span key={c}>{c}</span>)}</div>
        <button className="btn block" onClick={() => { navigator.clipboard?.writeText(codes.join('\n')); setSaved(true); }}><Icon name="Copy" size={17} />{saved ? 'Copied' : 'Copy codes'}</button>
        <button className="btn primary block" onClick={onDone}>I’ve saved them</button>
      </div>
    );
  }
  if (!info) return <div style={{ textAlign: 'center', color: 'var(--text2)' }}>Preparing…</div>;
  if (info.error) return <div className="alert bad">{info.error}</div>;
  return (
    <form className="stack" style={{ display: 'flex', flexDirection: 'column', gap: 10 }} onSubmit={run}>
      <ol style={{ margin: '0 0 6px', paddingLeft: 20, color: 'var(--text2)', fontSize: 15, display: 'grid', gap: 6 }}>
        <li>Open an authenticator app (the iPhone’s Passwords app, Google Authenticator, Microsoft Authenticator, 1Password…).</li>
        <li>Scan this code, or on the same phone tap <a href={info.url}>add to authenticator</a>.</li>
        <li>Type the 6-digit code it shows.</li>
      </ol>
      <img className="qr" src={info.qr} alt="Authenticator QR code" />
      {showKey ? <div className="secret-code">{info.secret}</div> : <button type="button" className="btn plain small" onClick={() => setShowKey(true)}>Can’t scan? Show the setup key</button>}
      <input className="box-input code" inputMode="numeric" autoComplete="one-time-code" placeholder="000000" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} />
      {needPassword && <input className="box-input" type="password" autoComplete="current-password" placeholder="Your password" value={password} onChange={(e) => setPassword(e.target.value)} />}
      {err && <div className="alert bad">{err}</div>}
      <button className="btn primary block" disabled={busy || code.length !== 6}>Confirm</button>
    </form>
  );
}

export function Enroll({ onDone }) {
  return (
    <Card icon="Smartphone" title="Two-step sign-in" lead="Your clients’ details need more than a password. Connect an authenticator app.">
      <EnrollSteps onDone={onDone} />
    </Card>
  );
}

export function LockScreen({ user, onDone, onSignOut }) {
  const [pw, setPw] = useState('');
  const { busy, err, run } = useSubmit(async () => {
    try {
      await post('/api/auth/unlock', { password: pw }, { quiet: true });
    } catch (e) {
      if (e.body?.signedOut) onSignOut();
      throw e;
    }
    onDone();
  });
  return (
    <Card icon="Lock" title="Locked" lead={`${user?.name || 'Your session'} — locked after inactivity. Enter your password to continue.`}>
      <form className="stack" onSubmit={run}>
        <input type="text" name="username" autoComplete="username" value={user?.username || ''} readOnly hidden />
        <input className="box-input" type="password" autoFocus placeholder="Password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} />
        {err && <div className="alert bad">{err}</div>}
        <button className="btn primary block" disabled={busy || !pw}>Unlock</button>
      </form>
      <div className="auth-foot"><button className="btn plain small" style={{ color: 'var(--text2)' }} onClick={onSignOut}>Sign out</button></div>
    </Card>
  );
}
