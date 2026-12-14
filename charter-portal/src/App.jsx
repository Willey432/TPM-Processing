import { useCallback, useEffect, useRef, useState } from 'react';
import { ENTITIES } from '../shared/schema.js';
import { api, post, setAuthLostHandler } from './api.js';
import { startSync, wipe, useSyncStatus, useSettings, all, useStoreVersion } from './store.js';
import { useRoute, match, linkProps, navigate } from './router.js';
import { cls } from './lib.js';
import { Icon, Toasts, ConfirmHost } from './components/ui.jsx';
import { Setup, Login, SecondFactor, Enroll, LockScreen } from './pages/Auth.jsx';
import { Overview } from './pages/Overview.jsx';
import { CalendarPage } from './pages/Calendar.jsx';
import { EntityList, EntityDetail } from './pages/Entities.jsx';
import { TripDetail, TripSheet } from './pages/Trip.jsx';
import { SettingsPage } from './pages/Settings.jsx';
import { TasksPage, MorePage, SearchSheet, NAV, useDueCount } from './pages/Misc.jsx';

export default function App() {
  const [auth, setAuth] = useState(null);
  const refresh = useCallback(async () => {
    try {
      setAuth(await api('/api/auth/state', { quiet: true }));
    } catch (e) {
      setAuth((a) => a || { error: e.message });
    }
  }, []);
  useEffect(() => {
    refresh();
    setAuthLostHandler(() => { wipe(); refresh(); });
    const recheck = () => refresh();
    window.addEventListener('portal:recheck-auth', recheck);
    return () => window.removeEventListener('portal:recheck-auth', recheck);
  }, [refresh]);

  const signOut = async () => {
    await post('/api/auth/logout', {}, { quiet: true }).catch(() => {});
    wipe();
    refresh();
  };

  if (!auth) return <div className="auth" />;
  if (auth.error) return <div className="auth"><div className="auth-card"><h1>Can’t reach the portal</h1><p className="lead">{auth.error}</p><button className="btn primary block" onClick={refresh}>Try again</button></div></div>;
  if (auth.setupNeeded) return <Setup onDone={refresh} />;
  if (!auth.stage) return <Login onDone={refresh} />;
  if (auth.stage === 'password') return <SecondFactor onDone={refresh} onCancel={signOut} />;
  if (auth.stage === 'enroll') return <Enroll onDone={refresh} />;
  if (auth.locked) return <LockScreen user={auth.user} onDone={refresh} onSignOut={signOut} />;
  return <Shell me={auth.user} idleMinutes={auth.idleMinutes} onLock={async () => { await post('/api/auth/lock', {}, { quiet: true }).catch(() => {}); wipe(); refresh(); }} onSignOut={signOut} />;
}

function Shell({ me, idleMinutes, onLock, onSignOut }) {
  const route = useRoute();
  const status = useSyncStatus();
  const [ready, setReady] = useState(false);
  const [searching, setSearching] = useState(false);
  const settings = useSettings();
  useStoreVersion();
  const due = useDueCount();

  useEffect(() => {
    startSync().then(() => setReady(true)).catch(() => setReady(true));
    return () => wipe();
  }, []);

  // Activity: tell the server (so the session stays unlocked) and lock here when idle.
  const lastActive = useRef(Date.now());
  const lastPing = useRef(0);
  useEffect(() => {
    const mins = Number(settings.idleLockMinutes) || idleMinutes || 15;
    const activity = () => {
      lastActive.current = Date.now();
      if (Date.now() - lastPing.current > 60e3) {
        lastPing.current = Date.now();
        post('/api/auth/active').catch(() => {});
      }
    };
    const events = ['pointerdown', 'keydown', 'wheel', 'touchstart'];
    events.forEach((e) => window.addEventListener(e, activity, { passive: true }));
    const timer = setInterval(() => { if (Date.now() - lastActive.current > mins * 60e3) onLock(); }, 15e3);
    return () => { events.forEach((e) => window.removeEventListener(e, activity)); clearInterval(timer); };
  }, [settings.idleLockMinutes, idleMinutes, onLock]);

  useEffect(() => {
    const onKey = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setSearching(true); }
    };
    window.addEventListener('keydown', onKey);
    const onMsg = (e) => { if (e.data?.type === 'navigate') navigate(e.data.url); };
    navigator.serviceWorker?.addEventListener('message', onMsg);
    return () => { window.removeEventListener('keydown', onKey); navigator.serviceWorker?.removeEventListener('message', onMsg); };
  }, []);

  const path = route.path;
  let page;
  let m;
  if (!ready) page = <div className="page"><div className="empty-big">Loading…</div></div>;
  else if (path === '/') page = <Overview userName={me?.name} />;
  else if (path === '/calendar') page = <CalendarPage />;
  else if (path === '/tasks') page = <TasksPage />;
  else if (path === '/more') page = <MorePage />;
  else if (path === '/settings') page = <SettingsPage me={me} onLock={onLock} onSignOut={onSignOut} />;
  else if ((m = match('/trips/:id/sheet', path))) page = <TripSheet id={m.id} />;
  else if ((m = match('/trips/:id', path))) page = <TripDetail id={m.id} />;
  else if ((m = match('/:type/:id', path)) && ENTITIES[m.type]) page = <EntityDetail type={m.type} id={m.id} />;
  else if ((m = match('/:type', path)) && ENTITIES[m.type]) page = <EntityList type={m.type} />;
  else page = <div className="page"><div className="empty-big"><h3>Page not found</h3><a {...linkProps('/')}>Go to Overview</a></div></div>;

  const isActive = (p) => (p === '/' ? path === '/' : path === p || path.startsWith(p + '/'));
  const tabs = [
    { path: '/', label: 'Overview', icon: 'LayoutGrid' },
    { path: '/calendar', label: 'Calendar', icon: 'CalendarDays' },
    { path: '/trips', label: 'Trips', icon: 'Plane' },
    { path: '/clients', label: 'Clients', icon: 'Users' },
    { path: '/more', label: 'More', icon: 'Ellipsis' },
  ];
  const inTabs = tabs.slice(0, 4).some((t) => isActive(t.path));

  return (
    <>
      <div className="app">
        <nav className="sidebar" aria-label="Main">
          <div className="brand"><div className="brand-mark"><Icon name="Plane" size={18} color="#fff" /></div>{settings.companyName || 'Charter Portal'}</div>
          <button className="search-btn" onClick={() => setSearching(true)}><Icon name="Search" size={16} />Search<kbd>{/Mac|iPhone|iPad/.test(navigator.platform) ? '⌘K' : 'Ctrl K'}</kbd></button>
          {NAV.map((g, i) => (
            <div key={i} style={{ display: 'contents' }}>
              {g.group && <div className="nav-group">{g.group}</div>}
              {g.items.map((it) => (
                <a key={it.path} className={cls('nav-item', isActive(it.path) && 'active')} {...linkProps(it.path)}>
                  <Icon name={it.icon} size={19} />{it.label}
                  {it.badge && due > 0 ? <span className="badge">{due}</span> : it.type ? <span className="count">{all(it.type).length || ''}</span> : null}
                </a>
              ))}
            </div>
          ))}
          <div className="sidebar-foot">
            <a className={cls('nav-item', isActive('/settings') && 'active')} {...linkProps('/settings')}><Icon name="Settings" size={19} />Settings</a>
            <button className="nav-item" onClick={onLock}><Icon name="Lock" size={19} />Lock</button>
            <span className={cls('sync-dot', status === 'offline' && 'offline')}>{status === 'offline' ? 'Reconnecting…' : 'Live · synced on all devices'}</span>
          </div>
        </nav>
        <main className="main" key={route.path}>{page}</main>
        <nav className="tabbar" aria-label="Tabs">
          {tabs.map((t) => (
            <a key={t.path} className={cls((t.path === '/more' ? !inTabs : isActive(t.path)) && 'active')} {...linkProps(t.path)}>
              <Icon name={t.icon} size={23} />{t.label}
              {t.path === '/more' && due > 0 && <span className="badge">{due}</span>}
            </a>
          ))}
        </nav>
      </div>
      {searching && <SearchSheet onClose={() => setSearching(false)} />}
    </>
  );
}

export function Root() {
  return (
    <>
      <App />
      <Toasts />
      <ConfirmHost />
      <div className="privacy-cover" aria-hidden="true"><Icon name="Lock" size={34} color="var(--text3)" /></div>
    </>
  );
}
