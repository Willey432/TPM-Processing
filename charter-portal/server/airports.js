// Built-in airport list (OurAirports, public domain): airports with a paved runway of 3,000 ft or
// more. Row: [icao, iata, name, city, region, country, lat, lon, elevationFt, longestRunwayFt,
// "other codes"] — other codes keep renamed airports findable by their old codes (KPBI, PBI…).
import fs from 'node:fs';
import path from 'node:path';

const ROWS = JSON.parse(fs.readFileSync(path.join(import.meta.dirname, 'data', 'airports.json'), 'utf8'));
const toObj = (r) => ({
  icao: r[0], iata: r[1], name: r[2], city: r[3], region: (r[4] || '').replace(/^[A-Z]{2}-/, ''), country: r[5],
  lat: r[6], lon: r[7], elevationFt: r[8], runwayFt: r[9], ...(r[10] ? { otherCodes: r[10] } : {}),
});
const byCode = new Map();
for (const r of ROWS) {
  byCode.set(r[0], r);
  for (const a of (r[10] || '').split(' ').filter(Boolean)) if (!byCode.has(a)) byCode.set(a, r);
}
const norm = (s) => String(s).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
const index = ROWS.map((r) => ({ r, text: norm(`${r[2]} ${r[3]}`), aliases: (r[10] || '').split(' ').filter(Boolean) }));

export const airportByIcao = (code) => {
  const r = byCode.get(String(code).toUpperCase());
  return r ? toObj(r) : null;
};

export function searchAirports(q) {
  const s = norm(q.trim());
  if (s.length < 2) return [];
  const up = s.toUpperCase();
  const scored = [];
  for (const { r, text, aliases } of index) {
    let score = 0;
    if (r[0] === up) score = 100;
    else if (aliases.includes(up)) score = 95;
    else if (r[1] && r[1] === up) score = 90;
    else if (r[0].startsWith(up)) score = 60;
    else if (text.startsWith(s)) score = 40;
    else if (text.includes(' ' + s)) score = 30;
    else if (s.length >= 3 && text.includes(s)) score = 20;
    if (score) scored.push([score + Math.min(r[9] / 2000, 8), r]);
  }
  return scored.sort((a, b) => b[0] - a[0]).slice(0, 12).map(([, r]) => toObj(r));
}
