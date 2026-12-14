import { createRoot } from 'react-dom/client';
import { Root } from './App.jsx';
import './styles.css';

createRoot(document.getElementById('root')).render(<Root />);

// Cover the screen when the app goes to the background, so the iPhone/iPad app switcher and
// screen sharing never show client details.
const cover = (on) => document.documentElement.classList.toggle('privacy', on);
document.addEventListener('visibilitychange', () => cover(document.visibilityState === 'hidden'));
window.addEventListener('pagehide', () => cover(true));
window.addEventListener('pageshow', () => cover(false));
window.addEventListener('focus', () => cover(false));

if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) {
  navigator.serviceWorker.register('/sw.js').catch(() => {});
}
