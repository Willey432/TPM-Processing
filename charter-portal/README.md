# Charter Portal

A private operations portal for a charter and brokerage business: clients and their usual
passengers, crew and certifications, aircraft, operators, airports, FBOs, catering, ground
transportation and hotels, trips, a calendar with reminders, and an overview of what's coming up.

It runs on your Windows laptop and is reachable **only** from your own devices through
[Tailscale](https://tailscale.com). A change made on one device appears on the others at once.

| Laptop | iPad | iPhone |
|---|---|---|
| ![](docs/screenshots/laptop-overview.png) | ![](docs/screenshots/ipad-trip.png) | ![](docs/screenshots/iphone-client.png) |

*(Screenshots use made-up sample data.)*

---

## What's in it

- **Overview**: trips in the next 7 and 45 days, reminders due or overdue, certifications and
  documents expiring (window set in Settings), margin booked this year, trips that need attention
  (missing catering, passports valid for less than 6 months after travel, crew certs expiring before
  the trip), birthdays in the next 30 days, balances still owed.
- **Calendar**: month or list view of legs, reminders, catering deliveries and car pickups,
  birthdays and expirations, with a filter for one client (to see their past and upcoming trips).
  Tap a day to add a reminder.
- **Reminders**: call, email, catering, payment, document follow-ups. Each can notify your phone
  (at the time, or 15 min / 1 hour / 1 day before) and repeat daily, weekly, monthly or yearly.
  A morning summary notification lists the day's legs, due reminders and expirations.
- **Trips**: legs with airports, times, FBOs, distance and estimated flight time; aircraft,
  operator and crew; passengers, with everyone's **allergies and dietary needs gathered on the
  trip** next to the catering orders; ground transport and hotels; price, costs, margin and
  balance due; a booking checklist; a printable **trip sheet** (itinerary and manifest; passport
  numbers only if you choose to include them, and that is logged).
- **Clients and passengers**: contact details, assistant, passport, date of birth, Known Traveler
  number, weight (for weight and balance), allergies, dietary needs, catering, drinks, cabin
  preferences, pets, billing. Passengers are linked to the clients they travel with.
- **Crew**: role, type ratings, certificate, medical, hours, and any number of certifications
  with expiry dates (recurrent, 135 checkrides, CRM, CPR…), passport.
- **Aircraft and operators**: tail number, category, cabin and seating, features, Wi-Fi,
  range and speed, hourly rate, insurance; operator safety ratings (ARGUS, Wyvern, IS-BAO), audit
  and insurance expiry.
- **Directory**: airports (pick from about 9,200 airports with a 3,000 ft or longer paved
  runway, by ICAO, IATA or city), FBOs, caterers, transportation companies, hotels.
- **Documents** on any record (passport scans, contracts, insurance certificates), encrypted.
- **Search everything** with Ctrl K / ⌘ K or the Search button.

## Security

The portal holds sensitive personal data about high-profile people, so it is built to keep it
private even if something goes wrong:

| Layer | What it does |
|---|---|
| **Network** | The server only listens on the laptop itself (`127.0.0.1`). Tailscale Serve publishes it over HTTPS to devices on *your* tailnet. It is never on the open internet, and any request not from the laptop or your tailnet is refused. Unknown host names are refused (stops DNS-rebinding attacks). Optionally, only named Tailscale accounts are let in. |
| **Sign-in** | Password (12+ characters, scrypt-hashed) **and** a 6-digit authenticator code, always. Ten one-time recovery codes. Wrong passwords and codes lock out further attempts for 15 minutes. The first account can only be created with a one-time code shown on the laptop. |
| **Sessions** | Random token in a Secure, HttpOnly, SameSite=Strict cookie (only its hash is stored). Each device **locks after 15 minutes without use** (adjustable) and needs the password again; 5 wrong passwords at the lock screen sign it out. Sessions end after 30 days. Settings lists every signed-in device; sign out a lost phone from any other device. A new sign-in sends a notification to your other devices. |
| **Encryption at rest** | Every record (names, passports, allergies, everything), every attachment, the activity log and the notification key are encrypted with AES-256-GCM. The database file and its backups are unreadable without the key, and **the key is stored outside the data folder**. |
| **Passport and ID numbers** | Never sent to your devices; shown as `•••• 1234` until you tap **Reveal** (hides again after 30 s). Every reveal is logged. |
| **Devices** | Client data is held in memory only: nothing is saved in the browser's storage, so a lost phone holds no client data. The screen is covered when the app goes to the background (iPhone app switcher). |
| **Notifications** | Encrypted end-to-end by the Web Push standard. *Discreet notifications* (on by default) never put names or trip details on a lock screen. |
| **Browser hardening** | Strict Content-Security-Policy, no framing, no referrers, no caching of data, CSRF protection on every change. |
| **Audit** | Settings → Security log: sign-ins, failed attempts, reveals, manifests, opened files, deletions, backups, device sign-outs. |
| **People** | Add an assistant with the *Assistant* role: they can work on trips and records but can't reveal passport numbers, delete records or change settings. |

**Two things only you can do:**

1. **Turn on BitLocker** on the laptop (Windows Settings → Privacy & security → Device encryption /
   BitLocker). If the laptop is stolen, this protects the key file along with everything else.
2. **Save your key.** The key file is `C:\Users\<you>\.charter-portal\master.key`. Copy its
   contents into your password manager. Without it, the backups can't be opened, by you or
   anyone else.

Tailscale settings worth turning on in the [admin console](https://login.tailscale.com/admin):
*Device approval* (new devices need your OK), *Tailnet lock*, and keep *Funnel* **off**. If others
share your tailnet, add an access rule so only your devices can reach the laptop.

## Set it up on the Windows laptop

1. Install **Node.js 22 LTS** (or newer) from [nodejs.org](https://nodejs.org).
2. Install **Tailscale** from [tailscale.com/download](https://tailscale.com/download) and sign in.
   In the Tailscale admin console, under **DNS**, turn on **MagicDNS** and **HTTPS certificates**.
3. Copy the `charter-portal` folder somewhere permanent, e.g. `C:\CharterPortal`.
4. Double-click **`start-portal.bat`**. The first run installs and builds (a minute or two), then
   shows a box with the **first-time setup code**.
5. Double-click **`install-autostart.bat`**. This starts the portal whenever you sign in to Windows
   and publishes it to your tailnet. It prints your address, like
   `https://your-laptop.tail1234.ts.net`.
6. Open that address on the laptop, enter the setup code, create your account and connect an
   authenticator app (the iPhone's built-in Passwords app works). **Save the recovery codes.**

Set the laptop to not sleep while it's plugged in (Settings → System → Power), or the portal is
unreachable while it sleeps.

### Your iPhone and iPad

1. Install Tailscale from the App Store and sign in with the same account.
2. Open your portal address in **Safari** and sign in.
3. Tap **Share → Add to Home Screen**. Open it from the Home Screen icon: it runs full-screen like
   an app.
4. In **Settings → Notifications on this device**, tap **Turn on** to get reminders.

On the laptop, Edge or Chrome can also install it as an app (install icon in the address bar).

### Backups

A backup is made every day (and at each start) in `data\backups`; the last 30 are kept. For an
off-site copy, use **Settings → Backups → Download** (asks for your password) and keep the file
on a USB drive or in cloud storage. It's encrypted; restoring it needs your key.

To restore: stop the portal, replace `data\portal.db` with the backup file (renamed to
`portal.db`), make sure the key file is in place, and start the portal again.

## Options

Environment variables (set them in `start-portal.bat` with `set NAME=value`):

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8080` | Port on the laptop (change `tailscale serve` to match). |
| `PORTAL_TAILSCALE_USERS` | *(anyone on your tailnet)* | Comma-separated Tailscale logins allowed in, e.g. `you@icloud.com`. |
| `PORTAL_DATA_DIR` | `charter-portal\data` | Where the database, attachments and backups live. |
| `PORTAL_KEY_FILE` | `%USERPROFILE%\.charter-portal\master.key` | The encryption key. |
| `PORTAL_KEY` | — | The key itself (base64), instead of the file. |

## For developers

```
npm install
npm run dev:server     # API on :8080
npm run dev            # app with hot reload on :5173
npm test               # security and sync tests
```

`shared/schema.js` defines every record type and field: adding a field there adds it to the
forms, the detail pages and search. The server (`server/`) is Express 5 with Node's built-in
SQLite; the app (`src/`) is React 19 built with Vite.

To try it with sample data: start the server with an empty `PORTAL_DATA_DIR`, then run
`node scripts/demo-seed.mjs http://localhost:8080 <that data dir>`. Never run that against your real
portal.

Airport data: [OurAirports](https://ourairports.com/data/) (public domain).
