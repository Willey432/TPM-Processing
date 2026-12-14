// Fills a FRESH portal with made-up sample data (for trying it out and screenshots).
// Usage: start the server with an empty PORTAL_DATA_DIR, then:
//   node scripts/demo-seed.mjs http://localhost:8080 <data-dir>
// Creates the user "demo" / "Sample-Portal-2026" and prints the authenticator secret and a session
// cookie. Never run this against your real portal.
import fs from 'node:fs';
import path from 'node:path';
import { codeAt } from '../server/totp.js';

const [, , BASE = 'http://localhost:8080', DATA_DIR] = process.argv;
let cookie = '';
async function call(method, p, body) {
  const res = await fetch(BASE + p, {
    method, headers: { 'Content-Type': 'application/json', 'X-Portal': '1', Cookie: cookie }, body: body ? JSON.stringify(body) : undefined,
  });
  const set = res.headers.get('set-cookie');
  if (set) cookie = set.split(';')[0];
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(`${method} ${p}: ${json.error}`);
  return json;
}

const setupCode = /(\d{8})/.exec(fs.readFileSync(path.join(DATA_DIR, 'SETUP-CODE.txt'), 'utf8'))[1];
await call('POST', '/api/auth/setup', { setupCode, name: 'Jordan Avery', username: 'demo', password: 'Sample-Portal-2026' });
const { secret } = await call('POST', '/api/auth/enroll/start');
const raw = secret.replace(/\s/g, '');
await call('POST', '/api/auth/enroll/confirm', { code: codeAt(raw, Math.floor(Date.now() / 30000)) });

const rec = async (type, data) => (await call('POST', '/api/records', { type, data })).id;
const airport = async (icao) => (await call('POST', '/api/airports/adopt', { icao })).id;
const p2 = (n) => String(n).padStart(2, '0');
const day = (n, time) => {
  const d = new Date();
  d.setDate(d.getDate() + n);
  const s = `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
  return time ? `${s}T${time}` : s;
};
const yearsAgo = (y, m, d) => `${new Date().getFullYear() - y}-${p2(m)}-${p2(d)}`;

await call('PUT', '/api/records/settings', { data: { companyName: 'Avery Air Partners', expiringDays: 90, dailyDigest: true, digestTime: '07:30', discreetNotifications: true, idleLockMinutes: 15 } });

const [TEB, PBI, VNY, ASE, LTN, MIA, HPN, SBA] = await Promise.all(['KTEB', 'KPBI', 'KVNY', 'KASE', 'EGGW', 'KMIA', 'KHPN', 'KSBA'].map(airport));

const summit = await rec('operators', { name: 'Summit Air Charter', certificate: 'SUMA135Q', baseId: TEB, rating: 5, dispatchPhone: '(201) 555-0142', email: 'dispatch@summitair.example', safetyRatings: ['ARGUS Platinum', 'Wyvern Wingman', 'IS-BAO Stage 3'], auditExpiry: day(41), insuranceCarrier: 'Global Aerospace', liabilityLimit: 300000000, insuranceExpiry: day(180) });
const bluewater = await rec('operators', { name: 'Bluewater Jet Group', certificate: 'BWJG215K', baseId: VNY, rating: 4, dispatchPhone: '(818) 555-0199', safetyRatings: ['ARGUS Gold+', 'Wyvern Registered'], auditExpiry: day(210), insuranceExpiry: day(26) });

const g650 = await rec('aircraft', { tailNumber: 'N650AV', operatorId: summit, make: 'Gulfstream', model: 'G650ER', category: 'Ultra Long Range', status: 'Available', year: 2019, refurbYear: 2024, homeBaseId: TEB, seats: 14, sleeps: 6, seating: 'Forward 4-seat club, 4-seat conference group, aft 3-place divan and private stateroom', lavatory: 'Enclosed, private', flightAttendant: 'Always', wifi: 'Starlink', cabinHeightFt: 6.4, amenities: ['Stand-up cabin', 'Hot galley', 'Espresso', 'Private bedroom', 'Divan (lie-flat)', 'Club seating', 'Conference table', 'Pets allowed', 'Baggage accessible in flight'], rangeNm: 7500, cruiseKts: 488, baggageCuFt: 195, hourlyRate: 14500 });
const cl350 = await rec('aircraft', { tailNumber: 'N350BW', operatorId: bluewater, make: 'Bombardier', model: 'Challenger 350', category: 'Super Midsize Jet', status: 'Available', year: 2021, homeBaseId: VNY, seats: 9, sleeps: 3, seating: '4-seat club, 2-seat facing, 3-place divan', lavatory: 'Enclosed', flightAttendant: 'On request', wifi: 'Ka-band', cabinHeightFt: 6.0, amenities: ['Stand-up cabin', 'Club seating', 'Divan (lie-flat)', 'Pets allowed'], rangeNm: 3200, cruiseKts: 459, baggageCuFt: 106, hourlyRate: 7900 });
await rec('aircraft', { tailNumber: 'N525SA', operatorId: summit, make: 'Cessna', model: 'Citation CJ4', category: 'Light Jet', status: 'In maintenance', year: 2017, homeBaseId: HPN, seats: 7, lavatory: 'Partially enclosed', wifi: 'Gogo Avance', rangeNm: 1900, cruiseKts: 451, hourlyRate: 4600, insuranceExpiry: day(12) });

const crew = {};
crew.reyes = await rec('crew', { name: 'Daniel Reyes', role: 'Captain', operatorId: summit, status: 'Active', phone: '(201) 555-0110', email: 'dreyes@summitair.example', homeBaseId: TEB, languages: ['English', 'Spanish'], rating: 5, aircraftTypes: ['G650', 'GV'], certificate: 'ATP', certificateNumber: '3349981', medicalClass: 'First class', medicalExpiry: day(19), totalHours: 11240, picHours: 8120, dob: yearsAgo(48, 3, 9), passportNumber: '581204477', passportExpiry: day(900), certifications: [{ name: 'Recurrent (simulator)', detail: 'G650 — FlightSafety', issued: day(-340), expires: day(25) }, { name: 'Part 135 checkride (135.293)', issued: day(-200), expires: day(165) }, { name: 'International procedures', issued: day(-300), expires: day(65) }] });
crew.nair = await rec('crew', { name: 'Priya Nair', role: 'First Officer', operatorId: summit, status: 'Active', phone: '(201) 555-0123', homeBaseId: TEB, aircraftTypes: ['G650'], certificate: 'ATP', certificateNumber: '4410276', medicalClass: 'First class', medicalExpiry: day(140), totalHours: 4310, rating: 5, certifications: [{ name: 'Recurrent (simulator)', detail: 'G650', issued: day(-90), expires: day(275) }, { name: 'CRM', issued: day(-370), expires: day(-5) }] });
crew.bennett = await rec('crew', { name: 'Chloe Bennett', role: 'Flight Attendant', operatorId: summit, status: 'Active', phone: '(646) 555-0187', languages: ['English', 'French'], rating: 5, dayRate: 1100, certifications: [{ name: 'Flight attendant recurrent', issued: day(-250), expires: day(115) }, { name: 'CPR / AED', issued: day(-700), expires: day(30) }, { name: 'Food safety (ServSafe)', issued: day(-400), expires: day(1000) }] });
crew.okafor = await rec('crew', { name: 'Samuel Okafor', role: 'Captain', operatorId: bluewater, status: 'Freelance', phone: '(818) 555-0164', homeBaseId: VNY, aircraftTypes: ['CL-350', 'CL-300'], certificate: 'ATP', medicalClass: 'First class', medicalExpiry: day(76), totalHours: 9030, rating: 4, dayRate: 2200 });

const whitmore = await rec('clients', { name: 'Eleanor Whitmore', company: 'Whitmore Capital', status: 'VIP', tags: ['Family office', 'Prefers G650'], phone: '(212) 555-0101', email: 'eleanor@whitmore.example', preferredContact: 'Text', assistantName: 'Grace Lin', assistantPhone: '(212) 555-0102', assistantEmail: 'grace@whitmore.example', dob: yearsAgo(56, new Date().getMonth() + 1, Math.min(28, new Date().getDate() + 9)), gender: 'Female', nationality: 'United States', passportNumber: '593118042', passportCountry: 'United States', passportExpiry: day(1400), knownTraveler: 'TT8820415', weightLbs: 130, homeAirportId: TEB, aircraftCategories: ['Heavy Jet', 'Ultra Long Range'], preferredAircraft: 'N650AV with Summit; Chloe as cabin attendant', allergies: ['Shellfish'], dietary: ['Pescatarian', 'Gluten-free'], catering: 'Sushi platter (no shellfish), fresh berries, Greek yogurt', beverages: 'Oat-milk flat white. Sancerre. Still water at room temperature.', cabin: 'Cabin at 70°F. The Financial Times and the WSJ on board.', billingName: 'Whitmore Capital LLC', paymentTerms: 'Wire before departure', referralSource: 'Marcus Hale' });
const hale = await rec('clients', { name: 'Marcus Hale', company: 'Hale Ventures', status: 'Active', phone: '(310) 555-0144', email: 'marcus@haleventures.example', preferredContact: 'Call', dob: yearsAgo(44, 8, 21), nationality: 'United States', passportNumber: '488123990', passportExpiry: day(700), homeAirportId: VNY, aircraftCategories: ['Super Midsize Jet'], allergies: ['Peanuts', 'Tree nuts'], dietary: ['Keto'], catering: 'Grilled chicken, steak salad, no bread. Nut-free kitchen only.', beverages: 'Black coffee, sparkling water, Japanese whisky', pets: 'Golden retriever “Bodie” (65 lb) on ski trips', paymentTerms: 'Card on file' });
const castellanos = await rec('clients', { name: 'Sofia Castellanos', company: 'Castellanos Group', status: 'Active', phone: '(305) 555-0177', email: 'sofia@castellanos.example', preferredContact: 'WhatsApp', dob: yearsAgo(39, 2, 14), nationality: 'Spain', passportNumber: 'PAB771204', passportCountry: 'Spain', passportExpiry: day(115), homeAirportId: MIA, dietary: ['Vegetarian'], catering: 'Mediterranean mezze, fruit plate, dark chocolate', beverages: 'Green tea, Cava' });
await rec('clients', { name: 'Theodore Park', company: 'Park & Lowell LLP', status: 'Prospect', phone: '(617) 555-0150', email: 'tpark@parklowell.example', notes: 'Met at the NBAA convention. Interested in a jet card alternative, 50 hours a year.' });

const pax = {};
pax.james = await rec('passengers', { name: 'James Whitmore', clientIds: [whitmore], relationship: 'Spouse', dob: yearsAgo(58, 11, 2), nationality: 'United States', passportNumber: '593118043', passportExpiry: day(1300), weightLbs: 185, allergies: ['Penicillin'], beverages: 'Diet Coke, no ice' });
pax.ava = await rec('passengers', { name: 'Ava Whitmore', clientIds: [whitmore], relationship: 'Child', dob: yearsAgo(14, 5, 30), passportNumber: '593118044', passportExpiry: day(600), weightLbs: 105, allergies: ['Peanuts', 'Sesame'], dietary: ['Vegetarian'], catering: 'Pasta with marinara, fruit. EpiPen in her bag.' });
pax.grace = await rec('passengers', { name: 'Grace Lin', clientIds: [whitmore], relationship: 'Assistant', phone: '(212) 555-0102', dob: yearsAgo(31, 7, 12), passportNumber: '601223871', passportExpiry: day(2000), weightLbs: 120 });
pax.nina = await rec('passengers', { name: 'Nina Hale', clientIds: [hale], relationship: 'Spouse', dob: yearsAgo(41, new Date().getMonth() + 1, Math.min(28, new Date().getDate() + 3)), passportNumber: '488123991', passportExpiry: day(950), dietary: ['Gluten-free'] });
pax.diego = await rec('passengers', { name: 'Diego Castellanos', clientIds: [castellanos], relationship: 'Partner', nationality: 'Spain', passportNumber: 'PAC118790', passportExpiry: day(1500) });

const sigTEB = await rec('fbos', { name: 'Meridian Teterboro', airportId: TEB, chain: 'Independent', phone: '(201) 555-0300', hours: '24/7', rating: 5, amenities: ['Crew lounge', 'Hangar', 'Customs on site', 'Car-to-plane access'] });
const atlPBI = await rec('fbos', { name: 'Palm Aviation Center', airportId: PBI, chain: 'Independent', phone: '(561) 555-0310', hours: '24/7', rating: 4, amenities: ['Crew cars', 'Showers', 'Car-to-plane access'] });
const aseFBO = await rec('fbos', { name: 'Aspen Base Operation', airportId: ASE, phone: '(970) 555-0320', hours: '07:00–22:00', rating: 5, amenities: ['De-icing', 'Hangar', 'Car-to-plane access'], fees: 'Peak-season handling fee $1,250; hangar by reservation.' });
const vnyFBO = await rec('fbos', { name: 'Valley Jet Center', airportId: VNY, phone: '(818) 555-0330', hours: '24/7', rating: 4 });
const ltnFBO = await rec('fbos', { name: 'Harrow Executive Terminal', airportId: LTN, phone: '+44 1582 555 0340', hours: '24/7', amenities: ['Customs on site', 'Conference room'] });

const cater1 = await rec('caterers', { name: 'Sky Table Inflight Cuisine', airportIds: [TEB, HPN], city: 'Teterboro', phone: '(201) 555-0400', email: 'orders@skytable.example', leadTimeHours: 24, rating: 5, specialties: ['Sushi', 'Kosher', 'Fine dining'], dietary: ['Gluten-free', 'Kosher', 'Vegan'] });
const cater2 = await rec('caterers', { name: 'Alpine Provisions', airportIds: [ASE], city: 'Aspen', phone: '(970) 555-0410', leadTimeHours: 36, rating: 4, specialties: ['Breakfast', 'Comfort food'], dietary: ['Gluten-free', 'Vegetarian'] });
const cater3 = await rec('caterers', { name: 'Golden Coast Galley', airportIds: [VNY], city: 'Van Nuys', phone: '(818) 555-0420', leadTimeHours: 24, rating: 5, specialties: ['Nut-free kitchen', 'Healthy'] });
const cars = await rec('transport', { name: 'Meridian Executive Cars', kinds: ['Sedan', 'SUV', 'Sprinter', 'Executive protection'], airportIds: [TEB, HPN], city: 'New York', dispatchPhone: '(212) 555-0500', rating: 5 });
const carsWest = await rec('transport', { name: 'Coastline Chauffeured', kinds: ['SUV', 'Sprinter'], airportIds: [VNY, ASE], dispatchPhone: '(310) 555-0510', rating: 4 });
await rec('hotels', { name: 'The Harrow Arms', airportIds: [LTN], city: 'Luton', phone: '+44 1582 555 0600', crewRate: 210, rating: 4 });

// ---------- trips ----------
const t1 = await call('POST', '/api/records', { type: 'trips', data: {
  name: 'Palm Beach holiday', clientId: whitmore, status: 'Confirmed', tripType: 'One way',
  legs: [{ from: TEB, to: PBI, departs: day(2, '10:00'), arrives: day(2, '12:45'), fboFrom: sigTEB, fboTo: atlPBI, pax: 4 }],
  aircraftId: g650, operatorId: summit, crewIds: [crew.reyes, crew.nair, crew.bennett], passengerIds: [whitmore, pax.james, pax.ava, pax.grace],
  catering: [{ vendorId: cater1, leg: '1', deliverBy: day(2, '08:30'), status: 'Ordered', items: 'Shellfish-free sushi, fruit, kids pasta (peanut & sesame free)', cost: 1450 }],
  ground: [{ vendorId: cars, pickup: day(2, '08:45'), status: 'Confirmed', details: 'Escalade, 740 Park Ave → Meridian TEB', cost: 420 }],
  quotePrice: 68500, operatorCost: 55200, otherCosts: 1870, amountPaid: 68500, paymentStatus: 'Paid in full', invoiceNumber: 'INV-1042',
  checklist: { 'Quote sent': true, 'Contract signed': true, 'Deposit received': true, 'Aircraft confirmed': true, 'Crew confirmed': true, 'Passenger manifest sent': true, 'Catering ordered': true, 'Ground transport booked': true, 'Paid in full': true },
  notes: 'Car to plane at both ends. Ava carries an EpiPen.' } });
const t2 = await call('POST', '/api/records', { type: 'trips', data: {
  name: 'Aspen ski week', clientId: hale, status: 'Booked', tripType: 'Round trip',
  legs: [{ from: VNY, to: ASE, departs: day(5, '08:30'), arrives: day(5, '11:40'), fboFrom: vnyFBO, fboTo: aseFBO, pax: 2 }, { from: ASE, to: VNY, departs: day(11, '15:00'), arrives: day(11, '16:20'), fboFrom: aseFBO, fboTo: vnyFBO, pax: 2 }],
  aircraftId: cl350, operatorId: bluewater, crewIds: [crew.okafor], passengerIds: [hale, pax.nina],
  catering: [{ vendorId: cater3, leg: '1', deliverBy: day(5, '07:30'), status: 'Needed', items: 'Nut-free: steak salad, grilled chicken, GF snacks' }],
  ground: [{ vendorId: carsWest, pickup: day(5, '11:45'), status: 'Needed', details: 'SUV with ski rack, ASE → the chalet' }],
  quotePrice: 41800, operatorCost: 33900, otherCosts: 600, amountPaid: 12000, paymentStatus: 'Deposit paid', paymentDue: day(3),
  checklist: { 'Quote sent': true, 'Contract signed': true, 'Deposit received': true, 'Aircraft confirmed': true },
  notes: 'Bodie the dog flies with them (65 lb). Ski bags: 4.' } });
const t3 = await call('POST', '/api/records', { type: 'trips', data: {
  name: 'London — New Year', clientId: castellanos, status: 'Quoted', tripType: 'Round trip', international: true,
  legs: [{ from: MIA, to: LTN, departs: day(16, '19:00'), arrives: day(17, '08:40'), fboTo: ltnFBO, pax: 2 }, { from: LTN, to: MIA, departs: day(22, '12:00'), arrives: day(22, '16:30'), fboFrom: ltnFBO, pax: 2 }],
  aircraftId: g650, operatorId: summit, crewIds: [crew.reyes, crew.nair, crew.bennett], passengerIds: [castellanos, pax.diego],
  quotePrice: 196000, operatorCost: 171000, otherCosts: 4200, paymentStatus: 'Not invoiced',
  checklist: { 'Quote sent': true } } });
await call('POST', '/api/records', { type: 'trips', data: {
  name: 'Thanksgiving', clientId: whitmore, status: 'Completed', tripType: 'Round trip',
  legs: [{ from: TEB, to: SBA, departs: day(-22, '09:00'), arrives: day(-22, '12:10'), pax: 3 }, { from: SBA, to: TEB, departs: day(-17, '13:00'), arrives: day(-17, '21:05'), pax: 3 }],
  aircraftId: g650, operatorId: summit, crewIds: [crew.reyes, crew.nair], passengerIds: [whitmore, pax.james, pax.ava],
  quotePrice: 112000, operatorCost: 93500, otherCosts: 2100, amountPaid: 112000, paymentStatus: 'Paid in full' } });
await call('POST', '/api/records', { type: 'trips', data: {
  name: 'Board meeting', clientId: hale, status: 'Inquiry', tripType: 'One way',
  legs: [{ from: VNY, to: HPN, departs: day(24, '07:00'), pax: 1 }], passengerIds: [hale] } });

// ---------- reminders ----------
const now = new Date();
const later = (h) => { const d = new Date(now.getTime() + h * 3600e3); return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}T${p2(d.getHours())}:00`; };
await rec('reminders', { title: 'Order nut-free catering for the Aspen trip', dueAt: day(1, '10:00'), kind: 'Catering', relatedId: t2.id, notify: true, notifyBefore: 'At time' });
await rec('reminders', { title: 'Call Eleanor about New Year’s plans', dueAt: later(3), kind: 'Call', relatedId: whitmore, notify: true, notifyBefore: '15 min before' });
await rec('reminders', { title: 'Chase balance on the Aspen trip', dueAt: day(-1, '16:00'), kind: 'Payment', relatedId: t2.id, notify: true });
await rec('reminders', { title: 'Book crew hotel in London', dueAt: day(6, '11:00'), kind: 'Other', relatedId: t3.id, notify: true });
await rec('reminders', { title: 'Sofia: passport renewal before London?', dueAt: day(0, '17:30'), kind: 'Documents', relatedId: castellanos, notify: true });
await rec('reminders', { title: 'Weekly check-in with Summit dispatch', dueAt: day(3, '09:00'), kind: 'Call', relatedId: summit, repeat: 'Weekly', notify: true });
await rec('reminders', { title: 'Send Thanksgiving thank-you note', dueAt: day(-12, '10:00'), kind: 'Follow-up', relatedId: whitmore, done: true });

console.log(JSON.stringify({ cookie, secret: raw }));
