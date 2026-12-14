// A small router with animated page changes (View Transitions where the browser has them, a CSS
// fade-and-slide otherwise).
import { useSyncExternalStore } from 'react';
import { flushSync } from 'react-dom';

const listeners = new Set();
let current = read();
let direction = 'forward';

function read() {
  return { path: location.pathname, query: Object.fromEntries(new URLSearchParams(location.search)), key: history.state?.key ?? 0 };
}

function update(dir) {
  direction = dir;
  document.documentElement.dataset.nav = dir;
  const swap = () => {
    current = read();
    for (const l of listeners) l();
  };
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (document.startViewTransition && !reduced && document.visibilityState === 'visible') {
    document.startViewTransition(() => flushSync(swap));
  } else {
    swap();
  }
}

let keyCounter = Date.now();
export function navigate(to, { replace = false } = {}) {
  if (to === location.pathname + location.search) return;
  const state = { key: ++keyCounter };
  if (replace) history.replaceState(state, '', to);
  else history.pushState(state, '', to);
  window.scrollTo(0, 0);
  const depth = (p) => p.split('/').filter(Boolean).length;
  update(depth(to.split('?')[0]) < depth(current.path) ? 'back' : 'forward');
}

export function back(fallback = '/') {
  if (history.state?.key && history.length > 1) history.back();
  else navigate(fallback, { replace: true });
}

window.addEventListener('popstate', () => update('back'));

export function useRoute() {
  return useSyncExternalStore((fn) => { listeners.add(fn); return () => listeners.delete(fn); }, () => current);
}
export const navDirection = () => direction;

/** Matches "/clients/:id" against a path; returns params or null. */
export function match(pattern, path) {
  const p = pattern.split('/').filter(Boolean);
  const s = path.split('/').filter(Boolean);
  if (p.length !== s.length) return null;
  const params = {};
  for (let i = 0; i < p.length; i++) {
    if (p[i].startsWith(':')) params[p[i].slice(1)] = decodeURIComponent(s[i]);
    else if (p[i] !== s[i]) return null;
  }
  return params;
}

/** <a> that navigates without reloading. */
export function linkProps(to) {
  return {
    href: to,
    onClick: (e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button === 1) return;
      e.preventDefault();
      navigate(to);
    },
  };
}
