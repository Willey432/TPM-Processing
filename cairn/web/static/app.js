/* TPM Processing for phones and tablets. Plain script, no libraries: talks to cairn/web/server.py. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const h = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };

const S = { me: "", users: [], surveys: [], version: "" };

// ------------------------------------------------------------------ theme (same choice as the desktop: dark or light)
function applyTheme() {
  const t = localStorage.getItem("tpm_theme") || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  document.documentElement.dataset.theme = t;
  $('meta[name="theme-color"]').content = t === "light" ? "#ffffff" : "#1c1c1e";
  if (MAP.on) MAP.draw();
}
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue("--" + v).trim();

// ------------------------------------------------------------------ server calls
class ApiError extends Error { constructor(msg, code) { super(msg); this.code = code; } }
async function api(path, body, signal) {
  const opt = body === undefined ? { signal } :
    { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json", "X-TPM": "1" }, signal };
  const r = await fetch(path, opt);
  let d = {};
  try { d = await r.json(); } catch (e) { /* empty */ }
  if (r.status === 401) { showLogin(); throw new ApiError("Please sign in.", 401); }
  if (!r.ok) throw new ApiError(d.error || `Error ${r.status}`, r.status);
  return d;
}

function toast(msg, ms = 2600) {
  const t = h(`<div class="toast">${esc(msg)}</div>`);
  document.body.appendChild(t);
  setTimeout(() => t.remove(), ms);
}
function busy(msg, onCancel) {
  const b = h(`<div class="busy"><div class="card"><div class="spin"></div><div>${esc(msg)}</div>
    ${onCancel ? '<button class="btn">Cancel</button>' : ""}</div></div>`);
  if (onCancel) $("button", b).onclick = () => { onCancel(); b.remove(); };
  document.body.appendChild(b);
  return () => b.remove();
}
function sheet(title, bodyHtml, actions) {
  return new Promise((resolve) => {
    const v = h(`<div class="veil"><div class="sheet"><h2>${esc(title)}</h2><div class="body"></div><div class="acts"></div></div></div>`);
    const body = $(".body", v);
    if (typeof bodyHtml === "string") body.innerHTML = bodyHtml; else if (bodyHtml) body.appendChild(bodyHtml);
    const close = (val) => { v.remove(); resolve(val); };
    for (const [label, val, cls] of actions || [["Close", null]]) {
      const b = h(`<button class="btn ${cls || ""}">${esc(label)}</button>`);
      b.onclick = () => close(typeof val === "function" ? val(v) : val);
      $(".acts", v).appendChild(b);
    }
    v.addEventListener("click", (e) => { if (e.target === v) close(null); });
    document.body.appendChild(v);
    const f = $("input", v); if (f) setTimeout(() => f.focus(), 50);
  });
}
const confirmSheet = (title, text, yes = "OK", cls = "primary") => sheet(title, `<p>${esc(text)}</p>`, [["Cancel", false], [yes, true, cls]]);

// ------------------------------------------------------------------ sign in
async function boot() {
  applyTheme();
  matchMedia("(prefers-color-scheme: light)").addEventListener("change", applyTheme);
  let d;
  try { d = await api("/api/hello"); } catch (e) { document.body.textContent = "The server is not answering."; return; }
  S.users = d.users; S.version = d.version;
  if (d.me) { S.me = d.me; startApp(); } else showLogin(d.first);
}

function showLogin(first) {
  $("#app").classList.add("hidden");
  const L = $("#login");
  L.classList.remove("hidden");
  let newUser = !!first || !S.users.length;
  let pick = localStorage.getItem("tpm_user") || S.users[0] || "";
  const render = () => {
    L.innerHTML = `<div class="card">
      <h1>TPM Processing</h1>
      <div class="sub" style="text-align:center">${newUser ? "Add yourself: your name goes on what you do." : "Who is working?"}</div>
      ${newUser ? `
        <label class="f">Your name</label><input type="text" id="lname" autocomplete="name">
        <label class="f">Password (at least 4 characters)</label><input type="password" id="lpw" autocomplete="new-password">
        <label class="f">Password again</label><input type="password" id="lpw2" autocomplete="new-password">` : `
        <div class="who">${S.users.map((u) => `<button data-u="${esc(u)}" class="${u === pick ? "on" : ""}">${esc(u)}</button>`).join("")}</div>
        <label class="f">Password</label><input type="password" id="lpw" autocomplete="current-password">`}
      <div class="err" id="lerr"></div>
      <div class="row" style="margin-top:10px">
        ${S.users.length ? `<button class="btn" id="lswap">${newUser ? "Back" : "New person"}</button>` : ""}
        <span class="spacer"></span>
        <button class="btn primary big" id="lgo">${newUser ? "Add and sign in" : "Sign in"}</button>
      </div></div>`;
    L.querySelectorAll(".who button").forEach((b) => b.onclick = () => { pick = b.dataset.u; render(); $("#lpw").focus(); });
    if ($("#lswap")) $("#lswap").onclick = () => { newUser = !newUser; render(); };
    const go = async () => {
      const err = $("#lerr"); err.textContent = "";
      try {
        let d;
        if (newUser) {
          if ($("#lpw").value !== $("#lpw2").value) { err.textContent = "The two passwords are not the same."; return; }
          d = await api("/api/users", { name: $("#lname").value, password: $("#lpw").value });
        } else {
          if (!pick) { err.textContent = "Pick your name."; return; }
          d = await api("/api/login", { name: pick, password: $("#lpw").value });
        }
        S.me = d.me; localStorage.setItem("tpm_user", d.me);
        L.classList.add("hidden");
        startApp();
      } catch (e) { err.textContent = e.message; }
    };
    $("#lgo").onclick = go;
    L.querySelectorAll("input").forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); }));
    setTimeout(() => (newUser ? $("#lname") : $("#lpw")).focus(), 30);
  };
  render();
}

// ------------------------------------------------------------------ shell
const ICONS = {
  status: '<rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="9.5" y="4" width="5" height="11" rx="1.5"/><rect x="16" y="4" width="5" height="7" rx="1.5"/>',
  projects: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  reports: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/><path d="M9 13h6M9 17h6"/>',
  send: '<path d="M12 16V4"/><path d="M7 9l5-5 5 5"/><path d="M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/>',
};
const NAV = [["status", "Status"], ["projects", "Projects"], ["send", "Send photos"], ["reports", "Check & export"]];

function startApp() {
  $("#login").classList.add("hidden");
  $("#app").classList.remove("hidden");
  $("#username").textContent = S.me;
  $("#avatar").textContent = (S.me || "?").trim().slice(0, 1).toUpperCase();
  const mk = (key, label) => `<button class="nav" data-k="${key}"><svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICONS[key]}</svg><span>${label}</span></button>`;
  $("#navlist").innerHTML = NAV.map(([k, l]) => mk(k, l)).join("");
  $("#tabs").innerHTML = NAV.map(([k, l]) => mk(k, l)).join("") +
    `<button class="nav" data-k="me"><span class="avatar" style="width:20px;height:20px;font-size:11px">${esc(S.me.slice(0, 1).toUpperCase())}</span><span>${esc(S.me)}</span></button>`;
  document.querySelectorAll(".nav").forEach((b) => b.onclick = () => (b.dataset.k === "me" ? userMenu() : go(b.dataset.k)));
  $("#userbtn").onclick = userMenu;
  window.onhashchange = route;
  route();
}

function go(hash) { if (location.hash.slice(1) === hash) route(); else location.hash = hash; }

async function userMenu() {
  const t = document.documentElement.dataset.theme;
  const m = h(`<div class="menu">
    <div class="muted small" style="padding:0 10px 8px">Signed in as <b>${esc(S.me)}</b> · version ${esc(S.version)}</div>
    <button class="mi" data-a="theme">${t === "dark" ? "Light" : "Dark"} appearance</button>
    <button class="mi" data-a="pw">Change password</button>
    <button class="mi" data-a="upd">Update the server</button>
    <button class="mi" data-a="out">Switch person / sign out</button></div>`);
  let pickA = null;
  m.querySelectorAll(".mi").forEach((b) => b.onclick = () => { pickA = b.dataset.a; m.closest(".veil").click(); });
  await sheet(S.me, m, [["Close", null]]);
  if (pickA === "theme") { localStorage.setItem("tpm_theme", t === "dark" ? "light" : "dark"); applyTheme(); }
  if (pickA === "upd") return updateServer();
  if (pickA === "out") { await api("/api/logout", {}); S.me = ""; const d = await api("/api/hello"); S.users = d.users; showLogin(); }
  if (pickA === "pw") {
    const r = await sheet("Change password", `<label class="f">Current password</label><input type="password" id="pw0">
      <label class="f">New password</label><input type="password" id="pw1"><label class="f">New password again</label><input type="password" id="pw2">`,
      [["Cancel", null], ["Change", (v) => [$("#pw0", v).value, $("#pw1", v).value, $("#pw2", v).value], "primary"]]);
    if (!r) return;
    if (r[1] !== r[2]) return toast("The two new passwords are not the same.");
    try { await api("/api/password", { old: r[0], new: r[1] }); toast("Password changed."); } catch (e) { toast(e.message); }
  }
}

async function updateServer() {
  let st = await api("/api/update");
  if (st.auto) return autoUpdate(st);
  const last = st.last && st.last.tried ? `<p class="small muted">Last update: ${esc(st.last.message || "")}</p>` : "";
  const body = h(`<div><p>The server runs version <b>${esc(st.version)}</b>.</p>${last}
    ${st.can_update ? `<p class="small">Pick the update file (TPM_Processing_update_….zip) from Files, e.g. the one saved from an email or Downloads.
      The server waits until it isn't busy, installs it and restarts by itself (about a minute); surveys already processing carry on.
      If the new version doesn't start, it goes back to this one.</p>
      <input type="file" id="uf" accept=".zip,application/zip" class="hidden">
      <button class="btn primary" id="ub">Choose the update…</button>
      <div id="up" class="small" style="margin-top:10px"></div>
      <div style="height:6px;border-radius:3px;background:var(--surface2);margin-top:6px"><div id="ubar" style="height:6px;border-radius:3px;background:var(--accent);width:0"></div></div>`
      : `<p>${esc(st.why || "")}</p>`}</div>`);
  const say = (t, pc) => { $("#up", body).innerHTML = t; if (pc != null) $("#ubar", body).style.width = `${pc}%`; };
  if (st.can_update) {
    $("#ub", body).onclick = () => $("#uf", body).click();
    $("#uf", body).onchange = async () => {
      const f = $("#uf", body).files[0];
      if (!f) return;
      $("#ub", body).disabled = true;
      try {
        await new Promise((ok, bad) => {
          const x = new XMLHttpRequest();
          x.open("POST", "/api/update");
          x.setRequestHeader("X-TPM", "1");
          x.setRequestHeader("Content-Type", "application/zip");
          x.upload.onprogress = (e) => say(`Sending ${f.name}… ${Math.round(100 * e.loaded / Math.max(e.total, 1))}%`, Math.round(50 * e.loaded / Math.max(e.total, 1)));
          x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText); } catch (e) { /* */ } x.status < 300 ? ok(d) : bad(new Error(d.error || `Error ${x.status}`)); };
          x.onerror = () => bad(new Error("The connection to the server was lost. Try again."));
          x.send(f);
        });
        const t0 = Date.now(); let gone = false, want = null;
        while (Date.now() - t0 < 15 * 60000) {
          await new Promise((ok) => setTimeout(ok, 3000));
          try { st = await api("/api/update"); } catch (e) { gone = true; say("The server is restarting…", 85); continue; }
          if (!want && st.state !== "idle") want = (st.message.match(/[Vv]ersion (\S+?)[ .]/) || [])[1];
          if (st.state === "failed") throw new Error(st.message);
          if (gone && st.last && Date.now() / 1000 - st.last.t < 900) {
            if (!st.last.ok) throw new Error(st.last.message);
            say(`<b>Updated.</b> The server runs version ${esc(st.version)}.`, 100);
            S.version = st.version; toast("Server updated"); return;
          }
          say(esc(st.message || "Installing…"), 50 + Math.round((st.progress || 0) * 0.4));
        }
        say("It will install as soon as the server is free. You can close this.");
      } catch (e) { say(`<span style="color:var(--critical)">${esc(e.message)}</span>`); $("#ub", body).disabled = false; }
    };
  }
  await sheet("Update the server", body, [["Close", null]]);
}

// The Server app updates itself from GitHub: the pop-up stays open while it checks, and offers Install Now.
async function autoUpdate(st) {
  const was = st.version;
  const body = h(`<div><p>The server runs version <b id="uv">${esc(st.version)}</b> and updates itself from GitHub when it isn't busy.</p>
    <div id="um" class="small" style="display:flex;gap:8px;align-items:flex-start;min-height:22px"></div>
    <div id="uw" class="small muted" style="margin-top:6px"></div>
    <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap">
      <button class="btn" id="uc">Check now</button>
      <button class="btn primary hidden" id="ui">Install Now</button></div></div>`);
  let phase = "";           // "", "checking", "installing", "restarting", "done"
  const show = (spin, html, warn = "") => {
    $("#um", body).innerHTML = (spin ? `<span class="spin" style="width:14px;height:14px;border-width:2px;flex:none;margin-top:1px"></span>` : "") + `<span>${html}</span>`;
    $("#uw", body).innerHTML = warn;
  };
  const render = () => {
    const ready = st.ready && !st.installing && phase === "";
    $("#ui", body).classList.toggle("hidden", !ready);
    $("#ui", body).textContent = ready ? `Install Now (version ${st.ready})` : "Install Now";
    $("#uc", body).disabled = phase !== "" || !!st.checking;
    if (phase === "done") return;
    if (phase === "restarting") return show(true, "The new version is installing and the server restarts by itself (about a minute). Keep this open to see when it's back.");
    if (st.checking) {
      const pc = st.progress != null ? ` ${st.progress}%` : "";
      return show(true, /^Downloading/.test(st.message || "") ? esc(st.message) + pc : "Checking GitHub for updates…");
    }
    if (st.installing || phase === "installing") return show(true, st.installing ? esc(st.message || `Installing version ${st.ready}…`) : `Starting the install of version ${esc(st.ready)}…`);
    if (ready) return show(false, `<b>Version ${esc(st.ready)} is ready to install.</b>`,
      st.busy ? `The server is busy: ${esc(st.busy)}. It would install by itself once that finishes; Install Now doesn't wait (processing in Docker carries on).`
              : "Installing restarts the server (about a minute); processing in Docker carries on.");
    show(false, esc(st.message || ""));
  };
  const watch = async () => {               // poll while the pop-up is open and something is happening
    const t0 = Date.now();
    while (body.isConnected && Date.now() - t0 < 20 * 60000) {
      await new Promise((ok) => setTimeout(ok, 1500));
      if (!body.isConnected) return;
      try { st = await api("/api/update"); } catch (e) {
        if (phase === "installing" || phase === "restarting" || st.installing) { phase = "restarting"; render(); continue; }
        show(false, `<span style="color:var(--critical)">${esc(e.message)}</span>`); phase = ""; render(); return;
      }
      if (st.version !== was) {
        phase = "done"; render(); $("#uv", body).textContent = st.version;
        show(false, `<b>Updated.</b> The server runs version ${esc(st.version)}.`);
        S.version = st.version; toast("Server updated"); return;
      }
      if (st.installing && phase !== "restarting") phase = "installing";
      render();
      const settling = st.state === "ready" && !st.ready;          // downloaded: the app is taking it in
      if (phase === "checking" && !st.checking && !st.installing && !settling) { phase = ""; render(); return; }
    }
  };
  $("#uc", body).onclick = async () => {
    phase = "checking"; st = { ...st, checking: true, progress: null }; render();
    try { st = await api("/api/update/check", {}); } catch (e) { phase = ""; render(); return show(false, `<span style="color:var(--critical)">${esc(e.message)}</span>`); }
    st.checking = true; render(); watch();
  };
  $("#ui", body).onclick = async () => {
    $("#ui", body).disabled = true;
    try { st = await api("/api/update/install", {}); } catch (e) { $("#ui", body).disabled = false; return show(false, `<span style="color:var(--critical)">${esc(e.message)}</span>`); }
    phase = "installing"; st.installing = true; render(); watch();
  };
  render();
  if (st.checking || st.installing) { phase = st.installing ? "installing" : "checking"; render(); watch(); }
  await sheet("Update the server", body, [["Close", null]]);
}

async function route() {
  const hash = decodeURIComponent(location.hash.slice(1)) || "status";
  const [view, ...rest] = hash.split("/");
  if (view !== "survey") S.lastList = hash;
  if (MAP.on && view !== "survey") closeSurvey();
  document.querySelectorAll(".nav").forEach((b) => b.classList.toggle("on", b.dataset.k === view ||
    (view === "survey" && b.dataset.k === "projects")));
  const main = $("#main");
  main.classList.toggle("full", view === "survey");
  if (view === "survey") return openSurvey(rest.join("/"));
  const show = () => {
    if (view === "projects") viewProjects(rest);
    else if (view === "reports") viewReports();
    else if (view === "send") viewSend();
    else viewStatus();
  };
  const at = location.hash;
  if (S.surveys.length) {
    // Show what we already have straight away, then quietly bring it up to date: no blank "Loading…" between
    // pages. Only redrawn if something actually changed (and the person hasn't moved on).
    show();
    const was = JSON.stringify(S.surveys);
    try {
      await loadSurveys();
      if (location.hash === at && !MAP.on && JSON.stringify(S.surveys) !== was) keepScroll(show);
    } catch (e) { /* the page shown is still right enough; tries again next time */ }
    return;
  }
  if (!main.children.length) main.innerHTML = `<div class="muted">Loading…</div>`;
  try { await loadSurveys(); if (location.hash === at) show(); }
  catch (e) { if (e.code !== 401) main.innerHTML = `<div class="err">${esc(e.message)}</div>`; }
}

function keepScroll(fn) { const y = window.scrollY, m = $("#main").scrollTop; fn(); window.scrollTo(0, y); $("#main").scrollTop = m; }

async function loadSurveys(fresh) { S.surveys = (await api("/api/surveys" + (fresh ? "?fresh=1" : ""))).surveys; }
const place = (s) => [s.customer, s.site].filter(Boolean).join(" · ") || s.name;
const pill = (s) => `<span class="pill ${esc(s.tone)}">${esc(s.stage_label)}</span>`;
const openS = (id) => go("survey/" + id);

// ------------------------------------------------------------------ Status
// A survey waiting in a computer's queue can be paused (put on hold) and let go again. The computer whose
// queue it is does it the next time it looks, so until then the button says what was asked.
function holdRow(s) {
  const q = s.queue;
  if (!q) return "";
  const who = q.device ? esc(q.device) : "its computer";
  if (q.want) return `<div class="row small" style="margin-top:6px"><button class="btn hold${q.want === "held" ? "" : " on"}" disabled>${q.want === "held" ? "Pausing…" : "Resuming…"}</button>
    <span class="muted" style="margin-left:8px">Waiting for ${who} to pick it up</span></div>`;
  const held = q.status === "held";
  return `<div class="row small" style="margin-top:6px"><button class="btn hold${held ? " on" : ""}" aria-pressed="${held}"
    title="${held ? "Put it back in line on " + who : "Keep it out of the queue on " + who + " until you resume it"}">${held ? "▶ Resume" : "⏸ Pause"}</button>
    ${held ? `<span class="muted" style="margin-left:8px">Paused: it won't start until you resume it</span>` : ""}</div>`;
}

async function holdSurvey(s, hold) {
  try {
    const r = await api("/api/queue/hold", { id: s.id, hold });
    if (r.survey) Object.assign(s, r.survey);
    toast(hold ? "Pausing: it will stay out of the queue until you resume it" : "Resuming: it goes back in line");
  } catch (e) { toast(e.message, 4000); try { await loadSurveys(); } catch (e2) { /* shown below */ } }
  keepScroll(viewStatus);
}

function viewStatus() {
  const COLS = [
    ["In the queue", ["needs_processing", "queued", "processing"], "Photos waiting to be made into point clouds (start them on a computer)"],
    ["Needs measuring", ["needs_piles"], "Point cloud done: measure it"],
    ["Needs report", ["needs_report"], "Measured: make the report"],
    ["Ready to send", ["ready"], "Report made: send it to the customer"],
  ];
  const main = $("#main");
  main.innerHTML = `<div class="row"><h1>Status</h1><span class="spacer"></span><button class="btn" id="rf">Refresh</button></div>
    <div class="sub">Every survey that still needs something, oldest first. Tap one to open it.</div><div class="board"></div>`;
  $("#rf").onclick = async () => { const d = busy("Looking through the projects folder…"); try { await loadSurveys(true); viewStatus(); } finally { d(); } };
  const board = $(".board", main);
  for (const [title, stages, tip] of COLS) {
    const items = S.surveys.filter((s) => stages.includes(s.stage)).sort((a, b) => (a.date > b.date ? 1 : -1));
    const col = h(`<div class="col"><h3>${esc(title)}<span class="n">${items.length}</span></h3></div>`);
    col.title = tip;
    if (!items.length) col.appendChild(h(`<div class="muted small" style="padding:6px 6px 10px">Nothing here.</div>`));
    for (const s of items) {
      const c = h(`<div class="scard"><div class="t">${esc(place(s))}</div>
        <div class="row small" style="margin-top:3px"><span class="muted">${esc(s.section)} · ${esc(s.date)}</span><span class="spacer"></span>
        ${s.work_label && s.stage !== "needs_processing" ? `<span class="pill">${esc(s.work_label)}</span>` : ""}${pill(s)}</div>
        ${s.live ? `<div class="l" style="color:var(--accent-text)">${esc(s.live)}</div>` : ""}
        ${s.step ? `<div class="l step" title="The part of the processing it is on now">Now: <b>${esc(s.step)}</b></div>` : ""}
        ${s.live_progress != null ? `<div style="height:4px;border-radius:2px;background:var(--surface2);margin-top:5px"><div style="height:4px;border-radius:2px;background:var(--accent);width:${Number(s.live_progress)}%"></div></div>` : ""}
        ${s.last ? `<div class="l">${esc(s.last)}</div>` : ""}${holdRow(s)}</div>`);
      c.onclick = () => openS(s.id);
      const hb = $(".hold", c);
      if (hb) hb.onclick = (e) => { e.stopPropagation(); holdSurvey(s, !hb.classList.contains("on")); };
      col.appendChild(c);
    }
    board.appendChild(col);
  }
  // keep the progress moving while something is being processed and this page is showing
  clearTimeout(S.statusTimer);
  if (S.surveys.some((s) => s.live || (s.queue && s.queue.want))) S.statusTimer = setTimeout(async () => {
    if (location.hash.replace("#", "") !== "status" && location.hash !== "") return;
    if (document.hidden || MAP.on) return;
    try { const was = JSON.stringify(S.surveys); await loadSurveys(); if (!MAP.on && JSON.stringify(S.surveys) !== was) keepScroll(viewStatus); } catch (e) { /* tries again next time */ }
  }, 20000);
}

// ------------------------------------------------------------------ Projects (Customer › Site › Section › date)
function viewProjects(path) {
  const [cust, site, sec] = path;
  const main = $("#main");
  const crumbs = [["Projects", "projects"]];
  if (cust) crumbs.push([cust, `projects/${cust}`]);
  if (site) crumbs.push([site, `projects/${cust}/${site}`]);
  if (sec) crumbs.push([sec, `projects/${cust}/${site}/${sec}`]);
  main.innerHTML = `<div class="crumbs">${crumbs.map(([l, hsh], i) => i === crumbs.length - 1 ? `<b style="color:var(--ink)">${esc(l)}</b>` :
    `<button data-h="${esc(hsh)}">${esc(l)}</button> ›`).join(" ")}</div>
    <div class="row"><h1>${esc(crumbs[crumbs.length - 1][0])}</h1><span class="spacer"></span>
    ${cust ? "" : '<input type="search" id="q" placeholder="Search customers and sites" style="max-width:280px">'}</div>
    <div class="list" id="lst" style="margin-top:12px"></div>`;
  main.querySelectorAll(".crumbs button").forEach((b) => b.onclick = () => go(b.dataset.h));
  const L = $("#lst");
  const add = (title, sub, right, onclick) => {
    const it = h(`<div class="item"><div style="min-width:0"><div class="t">${esc(title)}</div>${sub ? `<div class="muted small">${sub}</div>` : ""}</div>
      <span class="spacer"></span>${right || ""}<span class="chev">›</span></div>`);
    it.onclick = onclick; L.appendChild(it);
  };
  const group = (key, list) => { const m = new Map(); for (const s of list) { const k = s[key] || "(none)"; if (!m.has(k)) m.set(k, []); m.get(k).push(s); } return [...m].sort((a, b) => a[0].localeCompare(b[0])); };
  const open = (list) => list.filter((s) => !["sent", "ready"].includes(s.stage)).length;
  const sv = S.surveys;
  if (!cust) {
    const draw = (q) => {
      L.innerHTML = "";
      const rows = group("customer", sv).filter(([c, l]) => !q || c.toLowerCase().includes(q) || l.some((s) => s.site.toLowerCase().includes(q)));
      if (!rows.length) L.outerHTML = `<div class="empty" id="lst">No projects found.</div>`;
      for (const [c, l] of rows) add(c, `${group("site", l).length} sites · ${l.length} surveys`, open(l) ? `<span class="pill warning">${open(l)} to do</span>` : "", () => go(`projects/${c}`));
    };
    draw("");
    $("#q").oninput = (e) => draw(e.target.value.trim().toLowerCase());
  } else if (!site) {
    for (const [st, l] of group("site", sv.filter((s) => s.customer === cust))) add(st, `${l.length} surveys · latest ${esc(l.map((s) => s.date).sort().pop())}`, open(l) ? `<span class="pill warning">${open(l)} to do</span>` : "", () => go(`projects/${cust}/${st}`));
  } else if (!sec) {
    for (const [se, l] of group("section", sv.filter((s) => s.customer === cust && s.site === site))) add(se, `${l.length} surveys`, "", () => go(`projects/${cust}/${site}/${se}`));
  } else {
    const l = sv.filter((s) => s.customer === cust && s.site === site && s.section === sec).sort((a, b) => (a.date < b.date ? 1 : -1));
    for (const s of l) {
      const extra = [s.n_piles ? `${s.n_piles} piles` : "", s.reports.length ? `${s.reports.length} report files` : ""].filter(Boolean).join(" · ");
      add(s.date, `${esc(extra)}${s.last ? `${extra ? "<br>" : ""}${esc(s.last)}` : ""}`, pill(s), () => openS(s.id));
    }
  }
}

// ------------------------------------------------------------------ Check & export (finished reports waiting to go out)
// ------------------------------------------------------------------ Send photos (to the server, to process)
const SEND = { files: [], busy: false, lock: null };
const PRESET_LABELS = [["volumetric", "Volumetric (for stockpiles)"], ["standard", "Standard"], ["draft", "Draft (quick look)"], ["max", "Maximum detail (slow)"]];
const gb = (n) => n >= 1e9 ? `${(n / 1e9).toFixed(2)} GB` : `${Math.max(0.1, n / 1e6).toFixed(1)} MB`;

function viewSend() {
  const main = $("#main");
  const sv = S.surveys;
  const custs = [...new Set(sv.map((s) => s.customer).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  const last = JSON.parse(localStorage.getItem("tpm_send") || "{}");
  main.innerHTML = `<h1>Send photos</h1>
    <div class="sub">Send a flight's photos to the processing server from here: it makes the point cloud, and the survey
    shows up in Projects with its results, on every device.</div>
    <div class="card" style="margin-top:12px;max-width:560px">
      <label class="f">Customer</label><select id="sc"></select>
      <input type="text" id="scn" class="hidden" placeholder="New customer's name" style="margin-top:6px">
      <label class="f">Site</label><select id="ss"></select>
      <input type="text" id="ssn" class="hidden" placeholder="New site's name" style="margin-top:6px">
      <label class="f">Section</label><select id="se"></select>
      <label class="f">Point cloud quality</label><select id="sq">${PRESET_LABELS.map(([k, l]) => `<option value="${k}" ${k === (last.preset || "volumetric") ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>
      <label class="f">Photos</label>
      <input type="file" id="sf" multiple accept=".jpg,.jpeg,.JPG,.JPEG,.tif,.tiff,image/jpeg,image/tiff" class="hidden">
      <button class="btn" id="spick" style="width:100%">Choose the flight's photos…</button>
      <div class="muted small" id="sinfo" style="margin-top:6px">Pick them in <b>Browse</b> (the Files app), e.g. straight from the
      drone's SD card with a card reader, not from Photos: Photos takes the GPS location off the pictures.</div>
      <div id="sprog" class="hidden" style="margin-top:12px">
        <div class="small" id="stxt"></div>
        <div style="height:6px;border-radius:3px;background:var(--surface2);margin-top:6px"><div id="sbar" style="height:6px;border-radius:3px;background:var(--accent);width:0%"></div></div>
      </div>
      <div class="err" id="serr"></div>
      <div class="row" style="margin-top:12px"><span class="spacer"></span><button class="btn primary big" id="sgo" disabled>Send to the server</button></div>
    </div>`;
  const sc = $("#sc"), ss = $("#ss"), se = $("#se");
  const opt = (v, l, sel) => `<option value="${esc(v)}" ${sel ? "selected" : ""}>${esc(l ?? v)}</option>`;
  sc.innerHTML = opt("", "Pick a customer…") + custs.map((c) => opt(c, c, c === last.customer)).join("") + opt("+", "New customer…");
  const fillSites = () => {
    const c = sc.value;
    $("#scn").classList.toggle("hidden", c !== "+");
    const sites = [...new Set(sv.filter((s) => s.customer === c).map((s) => s.site).filter(Boolean))].sort();
    ss.innerHTML = (sites.length ? "" : opt("", "Pick a site…")) + sites.map((x) => opt(x, x, x === last.site)).join("") + opt("+", "New site…");
    fillSecs();
  };
  const fillSecs = () => {
    $("#ssn").classList.toggle("hidden", ss.value !== "+");
    const secs = [...new Set(sv.filter((s) => s.customer === sc.value && s.site === ss.value).map((s) => s.section).filter(Boolean))];
    if (!secs.includes("Stockpiles")) secs.unshift("Stockpiles");
    se.innerHTML = secs.map((x) => opt(x, x, x === last.section)).join("");
  };
  sc.onchange = fillSites; ss.onchange = fillSecs;
  fillSites();
  const ready = () => { $("#sgo").disabled = SEND.busy || !SEND.files.length; };
  $("#spick").onclick = () => {
    // iPhone and iPad copy every picked photo into the browser before handing them over: hundreds of drone
    // photos take minutes, with nothing on screen. Say so when the picker closes.
    const waiting = () => {
      window.removeEventListener("focus", waiting);
      setTimeout(() => { if (!SEND.picked) $("#sinfo").innerHTML = `<span class="spin"></span> <b>Getting the photos ready…</b> Your phone copies each photo
        before the page can see them: for a whole flight this can take several minutes. Keep this page open.`; }, 400);
    };
    SEND.picked = false;
    window.addEventListener("focus", waiting);
    $("#sf").value = "";
    $("#sf").click();
  };
  $("#sf").onchange = (e) => {
    SEND.picked = true;
    SEND.files = [...e.target.files].filter((f) => /\.(jpe?g|tiff?)$/i.test(f.name));
    const size = SEND.files.reduce((a, f) => a + f.size, 0);
    $("#sinfo").innerHTML = SEND.files.length ? `<b>${SEND.files.length} photos</b> · ${gb(size)}` +
      (SEND.files.length < e.target.files.length ? ` (${e.target.files.length - SEND.files.length} other files left out)` : "") :
      "No JPG or TIF photos in what was picked.";
    ready();
  };
  $("#sgo").onclick = () => sendPhotos().catch((e) => { $("#serr").textContent = e.message; SEND.busy = false; ready(); unlockScreen(); });
  ready();
}

async function lockScreen() { try { SEND.lock = await navigator.wakeLock.request("screen"); } catch (e) { SEND.lock = null; } }
function unlockScreen() { try { SEND.lock && SEND.lock.release(); } catch (e) { /* gone */ } SEND.lock = null; }

async function sendPhotos() {
  $("#serr").textContent = "";
  const sc = $("#sc"), ss = $("#ss");
  const customer = sc.value === "+" ? $("#scn").value.trim() : sc.value;
  const site = ss.value === "+" ? $("#ssn").value.trim() : ss.value;
  if (!customer || !site) throw new Error("Pick the customer and the site.");
  const form = { customer, site, section: $("#se").value, preset: $("#sq").value };
  localStorage.setItem("tpm_send", JSON.stringify(form));
  SEND.busy = true; $("#sgo").disabled = true;
  $("#sprog").classList.remove("hidden");
  const say = (t, pc) => { $("#stxt").innerHTML = t; if (pc != null) $("#sbar").style.width = `${pc}%`; };
  await lockScreen();
  // the same flight again (the upload was cut off): carry on with that upload, only the missing photos go up
  const key = `${customer}|${site}|${form.section}|${SEND.files.length}|${SEND.files[0].name}`;
  let id = localStorage.getItem("tpm_send_id:" + key), have = {};
  if (id) { try { const st = await api("/api/send?id=" + encodeURIComponent(id)); if (st.state === "receiving") have = st.photos || {}; else id = null; } catch (e) { id = null; } }
  if (!id) { id = (await api("/api/send/new", form)).id; localStorage.setItem("tpm_send_id:" + key, id); }
  const todo = SEND.files.filter((f) => have[f.name] !== f.size);
  const total = SEND.files.reduce((a, f) => a + f.size, 0);
  let sent = SEND.files.filter((f) => have[f.name] === f.size).reduce((a, f) => a + f.size, 0), n = SEND.files.length - todo.length;
  const t0 = Date.now(), sent0 = sent;
  const show = () => {
    const rate = (sent - sent0) / Math.max(1, (Date.now() - t0) / 1000);
    const left = rate > 0 ? Math.round((total - sent) / rate / 60) : null;
    say(`Sending <b>${n} of ${SEND.files.length}</b> photos · ${gb(sent)} of ${gb(total)}${left != null && n < SEND.files.length ? ` · about ${left < 1 ? "1" : left} min left` : ""}<br>
      <span class="muted">Keep this page open and the phone unlocked until it is done.</span>`, Math.round(90 * sent / Math.max(total, 1)));
  };
  show();
  let next = 0;
  const one = async () => {
    while (next < todo.length) {
      const f = todo[next++];
      for (let tries = 0; ; tries++) {
        try {
          const r = await fetch(`/api/send/photo?id=${encodeURIComponent(id)}&name=${encodeURIComponent(f.name)}`,
            { method: "POST", body: f, headers: { "X-TPM": "1", "Content-Type": "application/octet-stream" } });
          if (r.status === 401) { showLogin(); throw new ApiError("Please sign in.", 401); }
          if (!r.ok) { let d = {}; try { d = await r.json(); } catch (e) { /* */ } throw new ApiError(d.error || `Error ${r.status}`, r.status); }
          break;
        } catch (e) {
          if (e.code === 400 || e.code === 401 || tries >= 4) throw e;
          say(`Connection lost: trying again… (${n} of ${SEND.files.length} sent)`);
          await new Promise((ok) => setTimeout(ok, 2000 * (tries + 1)));
        }
      }
      sent += f.size; n += 1; show();
    }
  };
  await Promise.all([one(), one(), one()]);
  say("All photos are on the server. Starting the run…", 92);
  let st = await api("/api/send/start", { id });
  while (["preparing", "sending"].includes(st.state)) {
    say(esc(st.message || "Working…"), 90 + Math.round((st.progress || 0) / 10));
    await new Promise((ok) => setTimeout(ok, 1500));
    st = await api("/api/send?id=" + encodeURIComponent(id));
  }
  unlockScreen();
  SEND.busy = false;
  if (st.state === "failed") throw new Error(st.message);
  localStorage.removeItem("tpm_send_id:" + key);
  say(`<b>Sent.</b> ${esc(st.message || "")}`, 100);
  SEND.files = [];
  toast("Processing on the server");
  loadSurveys(true).catch(() => {});
}

function viewReports() {
  const main = $("#main");
  const rows = S.surveys.filter((s) => s.reports.length).sort((a, b) => (b.report_time || 0) - (a.report_time || 0));
  const showSent = localStorage.getItem("tpm_showsent") === "1";
  const list = rows.filter((s) => showSent || !s.sent.sent_on);
  main.innerHTML = `<div class="row"><h1>Check &amp; export</h1><span class="spacer"></span>
    <div class="seg"><button data-v="0" class="${showSent ? "" : "on"}">Waiting</button><button data-v="1" class="${showSent ? "on" : ""}">All</button></div></div>
    <div class="sub">Finished reports, newest first. Open a file to check it, then mark it sent.</div>
    ${list.length ? `<table class="t"><thead><tr><th>Customer</th><th>Site</th><th>Work</th><th>Survey</th><th>Report made</th><th>Files</th><th>Sent</th></tr></thead><tbody></tbody></table>`
      : `<div class="empty">No reports waiting to be sent.</div>`}`;
  main.querySelectorAll(".seg button").forEach((b) => b.onclick = () => { localStorage.setItem("tpm_showsent", b.dataset.v); viewReports(); });
  const tb = $("tbody", main);
  for (const s of list) {
    const made = s.report_time ? new Date(s.report_time * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";
    const sent = s.sent.sent_on ? `Sent by ${esc(s.sent.by || "?")}, ${esc(new Date(s.sent.sent_on).toLocaleDateString())}` : "";
    const tr = h(`<table><tbody><tr>
      <td data-k="Customer"><b>${esc(s.customer)}</b></td><td data-k="Site"><a href="#survey/${esc(s.id)}">${esc(s.site)}</a> <span class="muted small">${esc(s.section)}</span></td>
      <td data-k="Work">${esc(s.work_label)}</td><td data-k="Survey">${esc(s.date)}</td><td data-k="Report made">${esc(made)}</td>
      <td data-k="Files" class="files">${s.reports.map((f) => `<a href="#" data-file="${esc(s.id)}" data-name="${esc(f)}">${esc(f)}</a>`).join("")}</td>
      <td data-k="Sent">${sent ? `<div class="small">${sent}</div><button class="btn" data-a="unsend">Not sent</button>` : '<button class="btn primary" data-a="send">Mark sent</button>'}</td>
      </tr></tbody></table>`).querySelector("tr");
    tr.querySelectorAll("button[data-a]").forEach((b) => b.onclick = async () => {
      const on = b.dataset.a === "send";
      if (on && !(await confirmSheet("Mark sent", `Mark the ${s.site} report (${s.date}) as sent to ${s.customer}?`, "Mark sent"))) return;
      await api("/api/sent", { id: s.id, sent: on });
      await loadSurveys(true); viewReports();
    });
    tb.appendChild(tr);
  }
}

// ------------------------------------------------------------------ Survey: map + piles
const MAP = {
  on: false, sv: null, canvas: null, ctx: null, cx: 0, cy: 0, s: 1, W: 0, H: 0, dpr: 1,
  tiles: new Map(), mode: "select", sel: null, edit: null, editIdx: -1, editSel: [], box: null, found: null, draft: null, force: false,
  layer: localStorage.getItem("tpm.layer") === "elev" ? "elev" : "photo",     // the map under the piles: photo or elevation

  w2s(x, y) { return [(x - this.cx) * this.s + this.W / 2, (this.cy - y) * this.s + this.H / 2]; },
  s2w(px, py) { return [this.cx + (px - this.W / 2) / this.s, this.cy - (py - this.H / 2) / this.s]; },

  fit(b) {
    const [x0, y0, x1, y1] = b;
    this.cx = (x0 + x1) / 2; this.cy = (y0 + y1) / 2;
    this.s = Math.min(this.W / (x1 - x0), this.H / (y1 - y0)) * 0.92;
  },
  resize() {
    const r = this.canvas.parentElement.getBoundingClientRect();
    this.dpr = window.devicePixelRatio || 1;
    this.W = r.width; this.H = r.height;
    this.canvas.width = Math.round(r.width * this.dpr); this.canvas.height = Math.round(r.height * this.dpr);
    this.draw();
  },
  elev() { return this.layer === "elev" && !!(this.sv && this.sv.map && this.sv.map.elev); },
  tkey(z, x, y) { return `${this.elev() ? "e" : "p"}${z}/${x}/${y}`; },
  tile(z, x, y) {
    const k = this.tkey(z, x, y);
    let t = this.tiles.get(k);
    if (!t) {
      t = { img: new Image(), ok: false };
      t.img.onload = () => { t.ok = true; this.draw(); };
      t.img.src = `/api/tile?id=${encodeURIComponent(this.sv.id)}&z=${z}&x=${x}&y=${y}` + (this.elev() ? "&layer=elev" : "");
      this.tiles.set(k, t);
    }
    return t;
  },
  draw() {
    if (!this.on || !this.ctx) return;
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => { this._raf = 0; this._draw(); });
  },
  _draw() {
    const c = this.ctx, sv = this.sv;
    c.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    c.fillStyle = css("plot-bg"); c.fillRect(0, 0, this.W, this.H);
    if (sv.map) {
      const { bounds: [x0, , , y1], side, zmax } = sv.map;
      const want = Math.max(0, Math.min(zmax, Math.ceil(Math.log2(side * this.s * this.dpr / 256))));
      const [wx0, wy1] = this.s2w(0, 0), [wx1, wy0] = this.s2w(this.W, this.H);
      for (let z = Math.max(0, want - 3); z <= want; z++) {
        const ts = side / 2 ** z, n = 2 ** z;
        const ix0 = Math.max(0, Math.floor((wx0 - x0) / ts)), ix1 = Math.min(n - 1, Math.floor((wx1 - x0) / ts));
        const iy0 = Math.max(0, Math.floor((y1 - wy1) / ts)), iy1 = Math.min(n - 1, Math.floor((y1 - wy0) / ts));
        if ((ix1 - ix0 + 1) * (iy1 - iy0 + 1) > 120) continue;
        for (let ix = ix0; ix <= ix1; ix++) for (let iy = iy0; iy <= iy1; iy++) {
          const t = z === want ? this.tile(z, ix, iy) : this.tiles.get(this.tkey(z, ix, iy));
          if (!t || !t.ok) continue;
          const [px, py] = this.w2s(x0 + ix * ts, y1 - iy * ts);
          const sz = ts * this.s;
          c.drawImage(t.img, px, py, sz + 0.5, sz + 0.5);
        }
      }
    }
    const path = (poly) => { c.beginPath(); poly.forEach(([x, y], i) => { const [px, py] = this.w2s(x, y); i ? c.lineTo(px, py) : c.moveTo(px, py); }); c.closePath(); };
    const labels = [];
    for (const p of sv.piles) {
      const poly = this.edit && this.edit.id === p.id ? this.edit.poly : p.polygon;
      path(poly);
      const on = this.sel === p.id;
      c.fillStyle = p.color + (on ? "55" : "2e"); c.fill();
      c.lineWidth = on ? 3 : 2; c.strokeStyle = on ? css("accent") : p.color; c.stroke();
      labels.push([p, poly, on]);
    }
    // names (and volumes where there is room), never on top of each other; the selected pile's first
    c.font = "600 12px Inter, system-ui"; c.textAlign = "center"; c.textBaseline = "middle";
    const taken = [];
    labels.sort((a, b) => b[2] - a[2]);
    for (const [p, poly, on] of labels) {
      const [cx, cy] = this.w2s(...centroid(poly));
      for (const label of [p.name + (p.volume ? `  ${p.volume}` : ""), p.name]) {
        const w = c.measureText(label).width + 12, r = [cx - w / 2, cy - 10, cx + w / 2, cy + 10];
        if (!on && taken.some((t) => r[0] < t[2] + 3 && r[2] > t[0] - 3 && r[1] < t[3] + 2 && r[3] > t[1] - 2)) continue;
        taken.push(r);
        c.fillStyle = on ? css("accent") : "rgba(0,0,0,.6)"; roundRect(c, r[0], r[1], w, 20, 10); c.fill();
        c.fillStyle = "#fff"; c.fillText(label, cx, cy + 0.5);
        break;
      }
    }
    // bunker walls: a heavy grey line along the three walls
    for (const p of sv.piles) if ((p.bunker || []).length === 4) {
      c.beginPath(); p.bunker.forEach(([x, y], i) => { const [px, py] = this.w2s(x, y); i ? c.lineTo(px, py) : c.moveTo(px, py); });
      c.lineWidth = 7; c.strokeStyle = "rgba(0,0,0,.55)"; c.stroke(); c.lineWidth = 4; c.strokeStyle = "#c9ccd1"; c.stroke();
    }
    if (this.bunk && this.bunk.pts.length) {
      c.beginPath(); this.bunk.pts.forEach(([x, y], i) => { const [px, py] = this.w2s(x, y); i ? c.lineTo(px, py) : c.moveTo(px, py); });
      c.lineWidth = 4; c.strokeStyle = "#c9ccd1"; c.stroke();
      for (const [x, y] of this.bunk.pts) { const [px, py] = this.w2s(x, y); c.beginPath(); c.arc(px, py, 8, 0, 7); c.fillStyle = "#fff"; c.fill(); c.lineWidth = 3; c.strokeStyle = css("accent"); c.stroke(); }
    }
    // the toe a tree hides: dashed white along the outline, assumed rather than measured
    for (const p of sv.piles) for (const hl of p.hidden || []) {
      c.beginPath(); hl.forEach(([x, y], i) => { const [px, py] = this.w2s(x, y); i ? c.lineTo(px, py) : c.moveTo(px, py); });
      c.setLineDash([7, 5]); c.lineWidth = 5; c.strokeStyle = "rgba(0,0,0,.55)"; c.stroke();
      c.lineWidth = 3; c.strokeStyle = "#fff"; c.stroke(); c.setLineDash([]);
    }
    if (this.hide) for (const [x, y] of this.hide.pts) {
      const [px, py] = this.w2s(x, y);
      c.beginPath(); c.arc(px, py, 8, 0, 7); c.fillStyle = "#fff"; c.fill(); c.lineWidth = 3; c.strokeStyle = css("accent"); c.stroke();
    }
    const gc = this.gc;
    if (gc && !this.edit) for (const p of sv.piles) {
      const r = gc.piles[String(p.id)];
      if (!r || (!r.high && !r.low)) continue;
      for (const t of r.points) {
        if (t.status !== "high" && t.status !== "low") continue;
        const [px, py] = this.w2s(t.x, t.y);
        c.beginPath(); c.arc(px, py, 5, 0, 7); c.fillStyle = TOE_CSS[t.status] || TOE_CSS.unknown; c.fill();
        c.lineWidth = 1.5; c.strokeStyle = "#fff"; c.stroke();
      }
    }
    if (this.edit) {
      const pts = this.edit.poly;
      c.lineWidth = 2;
      pts.forEach(([x, y], i) => {
        const [px, py] = this.w2s(x, y), [qx, qy] = this.w2s(...pts[(i + 1) % pts.length]);
        c.beginPath(); c.arc((px + qx) / 2, (py + qy) / 2, 5, 0, 7); c.fillStyle = css("surface"); c.globalAlpha = 0.75; c.fill(); c.globalAlpha = 1;
        c.strokeStyle = css("accent"); c.stroke();
        const on = this.editSel.includes(i);
        c.beginPath(); c.arc(px, py, on || i === this.editIdx ? 11 : 8, 0, 7);
        c.fillStyle = on ? "#ff3b30" : i === this.editIdx ? css("accent") : "#fff"; c.fill(); c.strokeStyle = on ? "#fff" : css("accent"); c.stroke();
      });
    }
    if (this.found) {
      for (const f of this.found) {
        path(f.polygon);
        if (f.replaces != null && !f.pick) {
          c.setLineDash([6, 4]); c.fillStyle = "rgba(91,192,235,.12)"; c.fill();
          c.lineWidth = 2; c.strokeStyle = "#5bc0eb"; c.stroke(); c.setLineDash([]);
          continue;
        }
        c.setLineDash(f.pick ? [] : [6, 4]);
        c.fillStyle = f.pick ? css("status-good") + "55" : "rgba(242,193,78,.12)"; c.fill();
        c.lineWidth = f.pick ? 3 : 2; c.strokeStyle = f.pick ? css("status-good") : "#f2c14e"; c.stroke();
        c.setLineDash([]);
        for (const hl of f.hidden || []) {         // its toe under a tree's branch: assumed, dashed white
          c.beginPath(); hl.forEach(([x, y], i) => { const [px, py] = this.w2s(x, y); i ? c.lineTo(px, py) : c.moveTo(px, py); });
          c.setLineDash([7, 5]); c.lineWidth = 3; c.strokeStyle = "#fff"; c.stroke(); c.setLineDash([]);
        }
      }
    }
    if (this.box) {
      const [ax, ay] = this.box[0], [bx, by] = this.box[1];
      c.setLineDash([6, 4]); c.lineWidth = 2; c.strokeStyle = css("accent"); c.fillStyle = css("accent") + "22";
      c.fillRect(ax, ay, bx - ax, by - ay); c.strokeRect(ax, ay, bx - ax, by - ay); c.setLineDash([]);
    }
    if (this.draft && this.draft.length) {
      c.beginPath(); this.draft.forEach(([x, y], i) => { const [px, py] = this.w2s(x, y); i ? c.lineTo(px, py) : c.moveTo(px, py); });
      c.lineWidth = 2; c.strokeStyle = css("accent"); c.stroke();
      for (const [x, y] of this.draft) { const [px, py] = this.w2s(x, y); c.beginPath(); c.arc(px, py, 6, 0, 7); c.fillStyle = "#fff"; c.fill(); c.stroke(); }
    }
  },
};
function roundRect(c, x, y, w, hh, r) { c.beginPath(); c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + hh, r); c.arcTo(x + w, y + hh, x, y + hh, r); c.arcTo(x, y + hh, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath(); }
function centroid(poly) { let x = 0, y = 0; for (const p of poly) { x += p[0]; y += p[1]; } return [x / poly.length, y / poly.length]; }
function inside([x, y], poly) {
  let r = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) r = !r;
  }
  return r;
}

async function openSurvey(id) {
  const main = $("#main");
  main.innerHTML = `<div class="muted" style="padding:20px">Opening…</div>`;
  let sv;
  try { sv = await api("/api/survey?id=" + encodeURIComponent(id)); } catch (e) { main.innerHTML = `<div class="err" style="padding:20px">${esc(e.message)}</div>`; return; }
  Object.assign(MAP, { on: true, sv, tiles: new Map(), mode: "select", sel: null, edit: null, editIdx: -1, editSel: [], box: null, found: null, draft: null, force: false });
  main.innerHTML = `<div id="survey">
    <div class="shead"><button class="btn" id="back">‹ Back</button>
      <div style="min-width:0"><div class="t">${esc(place(sv))}</div><div class="s">${esc(sv.section)} · ${esc(sv.date)}</div></div>
      <span class="spacer"></span><span id="stagepill"></span></div>
    <div class="sbody">
      <div class="mapwrap"><canvas></canvas>
        <div class="tools"><div class="seg" id="modes">
          <button data-m="select" class="on">Select</button><button data-m="find">Find piles</button><button data-m="draw">Draw</button></div>
          <div class="seg"><button id="fitb" title="Whole site">⤢</button><button id="b3d" title="3D view">3D</button></div>
          ${sv.map && sv.map.elev ? `<div class="seg"><button id="elevb" data-f="elev" title="Show the ground's elevation in colour (tap again for the photo)">Elevation</button></div>` : ""}
          <div class="seg"><button id="focusb" title="Hide the menu: just the map and Find, Edit toe, Delete">Hide menu</button></div></div>
        ${focusBar("f2", sv.map && sv.map.elev)}
        <div class="elegend hidden" id="elegend"></div>
        <div class="hint hidden" id="hint"></div></div>
      <div class="panel" id="panel"></div></div></div>`;
  $("#back").onclick = () => go(S.lastList || "projects");
  MAP.canvas = $("canvas", main); MAP.ctx = MAP.canvas.getContext("2d");
  MAP.resize();
  if (sv.map) MAP.fit(sv.map.bounds); else if (sv.piles.length) MAP.fit(bboxOf(sv.piles.flatMap((p) => p.polygon)));
  MAP.draw();
  if (!MAP._ro) { MAP._ro = new ResizeObserver(() => MAP.on && MAP.resize()); }
  MAP._ro.observe(MAP.canvas.parentElement);
  $("#fitb").onclick = () => { if (sv.map) MAP.fit(MAP.sv.map.bounds); MAP.draw(); };
  $("#b3d").onclick = () => open3D(MAP.sel);
  $("#focusb").onclick = () => setFocus(true);
  if ($("#elevb")) $("#elevb").onclick = () => setLayer(MAP.elev() ? "photo" : "elev");
  syncLayer();
  bindFocusBar(main, "f2");
  setFocus(localStorage.getItem("tpm.focus") === "1");
  loadGround();
  main.querySelectorAll("#modes button").forEach((b) => b.onclick = () => setMode(b.dataset.m));
  bindGestures(MAP.canvas);
  renderPanel();
  if (sv.locked_by) {
    const ok = await sheet("Someone is editing this survey", `<p><b>${esc(sv.locked_by)}</b> has it open for editing.</p>
      <p class="muted">Changes made in two places at once overwrite each other. You can look at it here, or edit anyway if they have finished.</p>`,
      [["Just look", false], ["Edit anyway", true, "primary"]]);
    MAP.force = !!ok;
  }
  if (!sv.map) toast("This survey has no map yet: it needs processing on a computer first.", 4000);
}
function bboxOf(pts) { const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]); return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]; }

function closeSurvey() {
  document.body.classList.remove("focus");
  if (MAP.sv) api("/api/close", { id: MAP.sv.id }).catch(() => {});
  MAP.on = false; MAP.sv = null; MAP.ctx = null;
  if (MAP._ro) MAP._ro.disconnect();
}

function readOnly() { return MAP.sv.locked_by && !MAP.force; }
async function change(path, body, msg) {
  if (readOnly()) { toast(`${MAP.sv.locked_by} is editing this survey: open it again and pick "Edit anyway" to change it.`, 4000); return false; }
  const done = busy(msg || "Saving…");
  try {
    const sv = await api(path, Object.assign({ id: MAP.sv.id, force: MAP.force }, body));
    MAP.sv = sv;
    S.surveys = [];          // lists are read again next time
    renderPanel(); MAP.draw();
    loadGround();
    return true;
  } catch (e) { toast(e.message, 4000); return false; } finally { done(); }
}

// ---- "Hide menu": the map (or 3D) on its own, with just Find stockpiles, Edit toe and Delete stockpile
function focusBar(k, elev) {
  return `<div class="fbar" id="${k}bar"><button class="btn" data-f="find">Find stockpiles</button><button class="btn" data-f="edit">Edit toe</button>
    <button class="btn danger" data-f="del">Delete stockpile</button>${elev ? '<button class="btn felev" data-f="elev" title="Show the ground\'s elevation in colour">Elevation</button>' : ""}<button class="btn fmenu" data-f="menu" title="Show the menu again">☰</button></div>`;
}
// the map under the piles: the photo, or the ground's elevation in colour (kept for next time)
function setLayer(layer) {
  MAP.layer = layer === "elev" ? "elev" : "photo";
  localStorage.setItem("tpm.layer", MAP.layer);
  syncLayer();
  MAP.draw();
}
async function syncLayer() {
  const on = MAP.elev();
  document.querySelectorAll('[data-f="elev"]').forEach((b) => b.classList.toggle("on", on));
  const lg = $("#elegend");
  if (!lg) return;
  lg.classList.toggle("hidden", !on);
  if (!on || lg.dataset.id === MAP.sv.id) return;
  try {
    const e = await api("/api/elevation?id=" + encodeURIComponent(MAP.sv.id));
    lg.dataset.id = MAP.sv.id;
    lg.innerHTML = `<div class="et">${esc(e.title)}</div><div class="eb"><div class="ebar" style="background:linear-gradient(to top, ${e.colors.join(",")})"></div>
      <div class="eticks">${e.ticks.map(([p, v]) => `<span style="bottom:${(p * 100).toFixed(1)}%">${esc(v)}</span>`).join("")}</div></div>`;
  } catch (err) { lg.classList.add("hidden"); }
}
function setFocus(on) {
  document.body.classList.toggle("focus", !!on);
  localStorage.setItem("tpm.focus", on ? "1" : "0");
  if (MAP.on && MAP.canvas) MAP.resize();
  syncFocusBar();
}
function bindFocusBar(root, k) {
  const bar = $(`#${k}bar`, root);
  if (!bar) return;
  bar.querySelectorAll("button").forEach((b) => b.onclick = () => {
    const f = b.dataset.f, q = MAP.sv && MAP.sv.piles.find((p) => p.id === MAP.sel);
    if (f === "menu") return setFocus(false);
    if (f === "elev") return setLayer(MAP.elev() ? "photo" : "elev");
    if (V3.el && k === "f3") return focus3D(f, q);
    if (f === "find") return setMode(MAP.mode === "find" ? "select" : "find");
    if (f === "edit") { if (!q) return toast("Tap a pile first, then Edit toe."); return MAP.edit ? null : startEdit(q); }
    if (f === "del") { if (!q) return toast("Tap a pile first, then Delete stockpile."); return deletePile(q); }
  });
}
function syncFocusBar() {
  const q = MAP.sv && MAP.sv.piles.find((p) => p.id === MAP.sel);
  for (const bar of document.querySelectorAll(".fbar")) {
    const in3d = bar.id === "f3bar";
    const finding = in3d ? !!(V3.find) : MAP.mode === "find";
    const editing = in3d ? !!(V3.editing) : !!MAP.edit;
    bar.querySelector('[data-f="find"]').classList.toggle("on", finding);
    bar.querySelector('[data-f="edit"]').classList.toggle("on", editing);
    bar.querySelector('[data-f="edit"]').classList.toggle("dim", !q);
    bar.querySelector('[data-f="del"]').classList.toggle("dim", !q);
  }
}
function startEdit(q) {
  setMode("select"); MAP.sel = q.id; MAP.edit = { id: q.id, poly: thin(q.polygon) }; MAP.editIdx = -1; MAP.editSel = [];
  zoomTo(q, 0.6); renderPanel(); hint(); MAP.draw();
}
async function deletePile(q) {
  if (!(await confirmSheet("Delete stockpile", `Delete pile ${q.name}?`, "Delete", "danger"))) return false;
  MAP.sel = null; MAP.edit = null; MAP.editSel = [];
  return change("/api/pile/delete", { pile: q.id });
}
// the shorter way round a closed outline from point i to point j (both kept), by length along it
function ringBetween(pts, i, j) {
  const n = pts.length;
  if (!n) return [];
  if (i === j) return [i];
  const walk = (step) => {
    const out = [i]; let len = 0, k = i;
    while (k !== j) { const nk = (k + step + n) % n; len += Math.hypot(pts[nk][0] - pts[k][0], pts[nk][1] - pts[k][1]); out.push(nk); k = nk; }
    return [len, out];
  };
  const a = walk(1), b = walk(-1);
  return (Math.abs(a[0] - b[0]) < 1e-9 ? a[1].length <= b[1].length : a[0] < b[0]) ? a[1] : b[1];
}
// edit: a tap on a point adds it to the points selected (or takes it out); Shift-tap selects every point from the
// last one tapped, the shorter way round
function tapVertex(i, range) {
  const sel = MAP.editSel;
  if (range && sel.length) {
    for (const k of ringBetween(MAP.edit.poly, sel[sel.length - 1], i)) if (!sel.includes(k)) sel.push(k);
    MAP.editSel = sel.filter((k) => k !== i).concat([i]);
  } else MAP.editSel = sel.includes(i) ? sel.filter((k) => k !== i) : sel.concat([i]);
  hint(); MAP.draw();
}
function deletePoints() {
  const e = MAP.edit, gone = new Set(MAP.editSel);
  if (!e || !gone.size || e.poly.length - gone.size < 3) return;
  e.poly = e.poly.filter((_, k) => !gone.has(k));
  MAP.editSel = []; MAP.editIdx = -1; hint(); MAP.draw();
}

function setMode(m) {
  MAP.split = null; MAP.hide = null; MAP.bunk = null;
  MAP.mode = m; MAP.box = null; MAP.draft = m === "draw" ? [] : null; MAP.found = null;
  if (m !== "select") { MAP.edit = null; MAP.editIdx = -1; MAP.editSel = []; }
  document.querySelectorAll("#modes button").forEach((b) => b.classList.toggle("on", b.dataset.m === m));
  hint();
  MAP.draw();
}

function hint() {
  syncFocusBar();
  const el = $("#hint");
  if (!el) return;
  const set = (html, binds) => { el.innerHTML = html; el.classList.toggle("hidden", !html); for (const [id, fn] of Object.entries(binds || {})) $("#" + id, el).onclick = fn; };
  if (MAP.mode === "find" && MAP.found) {
    const n = MAP.found.filter((f) => f.pick).length;
    const re = MAP.found.filter((f) => f.replaces != null);
    const what = re.length ? ` ${re.length === MAP.found.length ? (re.length === 1 ? "It is" : "They are") : re.length === 1 ? "One is" : `${re.length} are`} already outlined (blue): tap to use the outline found instead.` : "";
    const add = MAP.found.filter((f) => f.pick && f.replaces == null).length, swap = n - add;
    const label = [add ? `Add ${add} pile${add === 1 ? "" : "s"}` : "", swap ? `Outline ${swap} again` : ""].filter(Boolean).join(", ") || "Add 0 piles";
    return set(`<span>${MAP.found.length ? `Found ${MAP.found.length}. Tap the piles to add (tap or drag again to find more).${what}` : "No new piles found there."}</span>
      <button class="btn" id="hc">Cancel</button>${MAP.found.length ? `<button class="btn primary" id="ha" ${n ? "" : "disabled"}>${label}</button>` : ""}`,
      Object.assign({ hc: () => setMode("find") }, MAP.found.length ? { ha: addFound } : {}));
  }
  if (MAP.mode === "find") return set(`<span>Tap a pile to find it, or drag a box around several. Two fingers move and zoom.</span><button class="btn" id="hx">Done</button>`, { hx: () => setMode("select") });
  if (MAP.mode === "draw") {
    const n = MAP.draft.length;
    return set(`<span>${n < 3 ? "Tap around the pile's foot to outline it." : `${n} points`}</span>
      <button class="btn" id="hu" ${n ? "" : "disabled"}>Undo</button><button class="btn" id="hx">Cancel</button>
      <button class="btn primary" id="hf" ${n >= 3 ? "" : "disabled"}>Add pile</button>`,
      { hu: () => { MAP.draft.pop(); hint(); MAP.draw(); }, hx: () => setMode("select"), hf: finishDraw });
  }
  if (MAP.split) {
    const n = MAP.split.pts.length;
    return set(`<span>${n < 2 ? "Tap on one side of the pile, then the other, to draw the dividing line (e.g. along the low point between them)." : `${n} points on the line`}</span>
      <button class="btn" id="hu" ${n ? "" : "disabled"}>Undo</button><button class="btn" id="hx">Cancel</button>
      <button class="btn primary" id="hs" ${n >= 2 ? "" : "disabled"}>Split here</button>`,
      { hu: () => { MAP.split.pts.pop(); hint(); MAP.draw(); }, hx: () => { MAP.split = null; MAP.draft = null; hint(); MAP.draw(); },
        hs: async () => { const sp = MAP.split; MAP.split = null; MAP.draft = null; hint();
          if (await change("/api/pile/split", { pile: sp.id, line: sp.pts }, "Splitting it and working out both volumes…")) toast("Split into two piles"); } });
  }
  if (MAP.bunk) {
    const n = MAP.bunk.pts.length;
    const say = ["Tap the open end of one side wall (where the bunker opens)…", "…then the back corner along that wall…",
      "…the other back corner…", "…and the open end of the other side wall.", "Those are the bunker's three walls."][n];
    return set(`<span>${say}</span>
      <button class="btn" id="hu" ${n ? "" : "disabled"}>Undo</button><button class="btn" id="hx">Cancel</button>
      <button class="btn primary" id="hb" ${n === 4 ? "" : "disabled"}>Square to these walls</button>`,
      { hu: () => { MAP.bunk.pts.pop(); hint(); MAP.draw(); }, hx: () => { MAP.bunk = null; hint(); MAP.draw(); },
        hb: async () => { const bk = MAP.bunk; MAP.bunk = null; hint();
          if (await change("/api/pile", { pile: bk.id, bunker: bk.pts }, "Squaring it to the walls…")) toast("Squared to the bunker's walls"); } });
  }
  if (MAP.hide) {
    const n = MAP.hide.pts.length;
    return set(`<span>${n === 0 ? "Tap the outline where the hidden toe starts (where the tree begins to cover it)…" : n === 1 ? "…then where it ends." : "The toe between the two points is assumed."}</span>
      <button class="btn" id="hu" ${n ? "" : "disabled"}>Undo</button><button class="btn" id="hx">Cancel</button>
      <button class="btn primary" id="hh" ${n === 2 ? "" : "disabled"}>Mark hidden toe</button>`,
      { hu: () => { MAP.hide.pts.pop(); hint(); MAP.draw(); }, hx: () => { MAP.hide = null; hint(); MAP.draw(); },
        hh: async () => { const hd = MAP.hide; MAP.hide = null; hint();
          if (await change("/api/pile", { pile: hd.id, hidden: { from: hd.pts[0], to: hd.pts[1] } }, "Working out the volume…")) toast("Hidden toe marked: the pile under the cover is assumed"); } });
  }
  if (MAP.edit) {
    const n = MAP.editSel.length, ok = n > 0 && MAP.edit.poly.length - n >= 3;
    return set(`<span>${n ? `${n} point${n === 1 ? "" : "s"} selected${n >= 2 ? "" : ": tap another, then Between for all the points between"}`
        : "Drag the points · tap points to select them · tap a small dot to add one"}</span>
      ${n >= 2 ? '<button class="btn" id="hb2">Between</button>' : ""}
      <button class="btn danger" id="hd" ${ok ? "" : "disabled"}>Delete point${n === 1 ? "" : "s"}</button>
      <button class="btn" id="hx">Cancel</button><button class="btn primary" id="hs">Save outline</button>`,
      { hd: deletePoints,
        hx: () => { MAP.edit = null; MAP.editIdx = -1; MAP.editSel = []; hint(); MAP.draw(); },
        hs: async () => { const e = MAP.edit; if (await change("/api/pile", { pile: e.id, polygon: e.poly }, "Working out the volume…")) { MAP.edit = null; MAP.editIdx = -1; MAP.editSel = []; hint(); } },
        ...(n >= 2 ? { hb2: () => { const [a, b] = MAP.editSel.slice(-2); for (const k of ringBetween(MAP.edit.poly, a, b)) if (!MAP.editSel.includes(k)) MAP.editSel.push(k); hint(); MAP.draw(); } } : {}) });
  }
  set("");
}

async function finishDraw() {
  const poly = MAP.draft.slice();
  if (await change("/api/piles/add", { polygons: [poly] }, "Adding the pile…")) { setMode("select"); MAP.sel = MAP.sv.piles[MAP.sv.piles.length - 1]?.id ?? null; renderPanel(); }
}
async function addFound() {
  const picked = MAP.found.filter((f) => f.pick);
  const fresh = picked.filter((f) => f.replaces == null);
  const polys = fresh.map((f) => f.polygon), bunkers = fresh.map((f) => f.bunker || []), hidden = fresh.map((f) => f.hidden || []);
  const replace = picked.filter((f) => f.replaces != null).map((f) => [f.replaces, f.polygon, f.bunker || [], f.hidden || []]);
  const words = [polys.length ? `${polys.length} pile${polys.length === 1 ? "" : "s"} added` : "",
    ...picked.filter((f) => f.replaces != null).map((f) => `pile ${f.replaces_name} outlined again`)].filter(Boolean).join(", ");
  if (await change("/api/piles/add", { polygons: polys, bunkers, hidden, replace }, "Saving…")) { toast(words.charAt(0).toUpperCase() + words.slice(1) + "."); setMode("select"); }
}
async function findIn(rect) {
  const [[ax, ay], [bx, by]] = rect;
  if (Math.abs(bx - ax) < 12 || Math.abs(by - ay) < 12) return;
  const [x0, y0] = MAP.s2w(Math.min(ax, bx), Math.max(ay, by)), [x1, y1] = MAP.s2w(Math.max(ax, bx), Math.min(ay, by));
  const ctl = new AbortController();
  const done = busy("Looking for piles in the box…", () => ctl.abort());
  try {
    const d = await api("/api/detect", { id: MAP.sv.id, area: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]] }, ctl.signal);
    addToFound(d.found, false);
  } catch (e) { if (e.name !== "AbortError") toast(e.message, 4000); } finally { done(); MAP.box = null; hint(); MAP.draw(); }
}
// found piles are kept as more are found (a second box, a tap): one that is already in the list is not added again
function addToFound(list, pick) {
  const have = MAP.found || [];
  for (const f of list) {
    const c = centroid(f.polygon);
    if (have.some((g) => inside(c, g.polygon) || inside(centroid(g.polygon), f.polygon))) continue;
    have.push(Object.assign(f, { pick }));
  }
  MAP.found = have;
  if (V3.view && V3.find) V3.view.setFound(MAP.found);
}
async function findArea(area) {
  const ctl = new AbortController();
  const done = busy("Looking for piles in the box…", () => ctl.abort());
  try { addToFound((await api("/api/detect", { id: MAP.sv.id, area }, ctl.signal)).found, false); }
  catch (e) { if (e.name !== "AbortError") toast(e.message, 4000); } finally { done(); hint(); MAP.draw(); }
}
async function findAt(w) {
  const f = (MAP.found || []).find((g) => inside(w, g.polygon));
  if (f) { f.pick = !f.pick; if (V3.view && V3.find) V3.view.setFound(MAP.found); hint(); MAP.draw(); return; }
  const ctl = new AbortController();
  const done = busy("Finding the pile there…", () => ctl.abort());
  try {
    const d = await api("/api/detect", { id: MAP.sv.id, at: w }, ctl.signal);
    if (!d.found.length) toast(d.missed || "No pile found there.", 3500);
    addToFound(d.found, true);                       // (tapped on purpose: picked to add)
  } catch (e) { if (e.name !== "AbortError") toast(e.message, 4000); } finally { done(); hint(); MAP.draw(); }
}

// ---- touch: one finger pans (or drags a point / box / draws), two fingers zoom; mouse wheel zooms
function bindGestures(cv) {
  const P = new Map();
  let g = null;
  const pos = (e) => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  cv.onpointerdown = (e) => {
    cv.setPointerCapture(e.pointerId);
    P.set(e.pointerId, pos(e));
    if (P.size === 2) { const [a, b] = [...P.values()]; g = { pinch: true, d: Math.hypot(a[0] - b[0], a[1] - b[1]), m: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], s: MAP.s, c: [MAP.cx, MAP.cy] }; MAP.box = null; return; }
    const p = pos(e);
    g = { start: p, last: p, moved: false, kind: "pan" };
    if (MAP.edit) {
      const i = MAP.edit.poly.findIndex(([x, y]) => { const [px, py] = MAP.w2s(x, y); return Math.hypot(px - p[0], py - p[1]) < 22; });
      if (i >= 0) { g.kind = "vertex"; g.vi = i; MAP.editIdx = i; MAP.draw(); }
    }
    if (MAP.mode === "find") g.kind = "box";          // one finger: a box (or a tap); two fingers move and zoom
  };
  cv.onpointermove = (e) => {
    if (!P.has(e.pointerId) || !g) return;
    P.set(e.pointerId, pos(e));
    if (g.pinch && P.size >= 2) {
      const [a, b] = [...P.values()];
      const d = Math.hypot(a[0] - b[0], a[1] - b[1]), m = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      MAP.s = Math.max(1e-4, g.s * d / g.d);
      // keep the world point under the first midpoint under the fingers
      const wx = g.c[0] + (g.m[0] - MAP.W / 2) / g.s, wy = g.c[1] - (g.m[1] - MAP.H / 2) / g.s;
      MAP.cx = wx - (m[0] - MAP.W / 2) / MAP.s; MAP.cy = wy + (m[1] - MAP.H / 2) / MAP.s;
      MAP.draw(); return;
    }
    const p = pos(e);
    if (Math.hypot(p[0] - g.start[0], p[1] - g.start[1]) > 6) g.moved = true;
    if (g.kind === "vertex") { if (g.moved) { MAP.edit.poly[g.vi] = MAP.s2w(...p); MAP.draw(); } }
    else if (g.kind === "box") { if (g.moved) { MAP.box = [g.start, p]; MAP.draw(); } }
    else { MAP.cx -= (p[0] - g.last[0]) / MAP.s; MAP.cy += (p[1] - g.last[1]) / MAP.s; MAP.draw(); }
    g.last = p;
  };
  const up = (e) => {
    if (!P.has(e.pointerId)) return;
    P.delete(e.pointerId);
    if (!g) return;
    if (g.pinch) { if (!P.size) g = null; return; }
    const p = pos(e);
    if (g.kind === "box" && g.moved) findIn([g.start, p]);
    else if (g.kind === "vertex" && !g.moved) tapVertex(g.vi, e.shiftKey);
    else if (!g.moved) tap(p);
    if (g.kind === "vertex") { MAP.editIdx = -1; MAP.draw(); }
    g = null;
  };
  cv.onpointerup = up; cv.onpointercancel = up;
  cv.onwheel = (e) => {
    e.preventDefault();
    const p = pos(e), w = MAP.s2w(...p);
    MAP.s *= Math.exp(-e.deltaY * 0.0015);
    MAP.cx = w[0] - (p[0] - MAP.W / 2) / MAP.s; MAP.cy = w[1] + (p[1] - MAP.H / 2) / MAP.s;
    MAP.draw();
  };
}

function tap(p) {
  const w = MAP.s2w(...p);
  if (MAP.mode === "draw") { MAP.draft.push(w); hint(); MAP.draw(); return; }
  if (MAP.split) { MAP.split.pts.push(w); MAP.draft = MAP.split.pts; hint(); MAP.draw(); return; }
  if (MAP.bunk) { if (MAP.bunk.pts.length < 4) MAP.bunk.pts.push(w); hint(); MAP.draw(); return; }
  if (MAP.hide) { if (MAP.hide.pts.length < 2) MAP.hide.pts.push(w); hint(); MAP.draw(); return; }
  if (MAP.mode === "find") { findAt(w); return; }
  if (MAP.edit) {
    const pts = MAP.edit.poly;
    for (let i = 0; i < pts.length; i++) {
      const [px, py] = MAP.w2s(...pts[i]), [qx, qy] = MAP.w2s(...pts[(i + 1) % pts.length]);
      if (Math.hypot((px + qx) / 2 - p[0], (py + qy) / 2 - p[1]) < 16) { pts.splice(i + 1, 0, MAP.s2w((px + qx) / 2, (py + qy) / 2)); MAP.editIdx = -1; MAP.editSel = []; hint(); MAP.draw(); return; }
    }
    MAP.editIdx = -1; hint(); MAP.draw(); return;
  }
  const hit = MAP.sv.piles.slice().reverse().find((q) => inside(w, q.polygon));
  selectPile(hit ? hit.id : null);
}

function selectPile(id, center) {
  MAP.sel = id; MAP.edit = null; MAP.editIdx = -1; MAP.editSel = [];
  if (center && id != null) zoomTo(MAP.sv.piles.find((q) => q.id === id), 0.35);
  renderPanel(); hint(); MAP.draw();
  const el = $(`.pile[data-id="${id}"]`); if (el && !center) el.scrollIntoView({ block: "nearest" });
}

// fewer points to drag with a finger: keep the corners that shape the outline (Douglas-Peucker)
function thin(poly) {
  const pts = poly.map((p) => p.slice());
  if (pts.length <= 12) return pts;
  const [x0, y0, x1, y1] = bboxOf(pts), tol = Math.hypot(x1 - x0, y1 - y0) * 0.01;
  const dist = (p, a, b) => { const dx = b[0] - a[0], dy = b[1] - a[1], L = Math.hypot(dx, dy) || 1e-9;
    return Math.abs(dy * p[0] - dx * p[1] + b[0] * a[1] - b[1] * a[0]) / L; };
  const keep = new Array(pts.length).fill(false);
  const far = pts.reduce((best, p, i) => (Math.hypot(p[0] - pts[0][0], p[1] - pts[0][1]) > Math.hypot(pts[best][0] - pts[0][0], pts[best][1] - pts[0][1]) ? i : best), 0);
  const dp = (i, j) => {
    let m = -1, k = -1;
    for (let t = i + 1; t < j; t++) { const d = dist(pts[t], pts[i], pts[j % pts.length]); if (d > m) { m = d; k = t; } }
    if (m > tol) { keep[k] = true; dp(i, k); dp(k, j); }
  };
  keep[0] = keep[far] = true;
  dp(0, far); dp(far, pts.length);
  const out = pts.filter((_, i) => keep[i]);
  return out.length >= 4 ? out : pts;
}

function zoomTo(q, share) {
  const [x0, y0, x1, y1] = bboxOf(q.polygon);
  MAP.cx = (x0 + x1) / 2; MAP.cy = (y0 + y1) / 2;
  const want = Math.min(MAP.W * share / Math.max(x1 - x0, 1e-6), MAP.H * share / Math.max(y1 - y0, 1e-6));
  if (want > MAP.s) MAP.s = want;
}

function renderPanel() {
  const sv = MAP.sv, P = $("#panel");
  if (!P) return;
  const st = S.surveys.find((s) => s.id === sv.id);
  const done = sv.piles_checked === "yes";
  $("#stagepill").innerHTML = sv.reports.length ? (sv.sent.sent_on ? '<span class="pill">Sent</span>' : '<span class="pill good">Report ready to send</span>')
    : done ? '<span class="pill serious">Needs report</span>' : '<span class="pill warning">Needs measuring</span>';
  const q = sv.piles.find((q) => q.id === MAP.sel);
  P.innerHTML = `
    ${sv.locked_by && !MAP.force ? `<div class="banner small">${esc(sv.locked_by)} is editing this survey. You can look but not change it.</div>` : ""}
    <div class="row"><div><div class="muted small">${sv.piles.length} piles</div><div class="kpi">${esc(sv.total)}</div></div><span class="spacer"></span>
      <button class="btn ${done ? "" : "primary"}" id="pdone">${done ? "✓ Stockpiles done" : "Stockpiles done"}</button></div>
    ${sv.reprocessing ? `<div class="banner small" style="margin-bottom:10px">⟳ ${esc(sv.reprocessing.message)}</div>` : ""}
    <div class="row" style="margin-top:10px"><button class="btn primary big" id="prep" style="flex:1" ${sv.piles.length ? "" : "disabled"}>${sv.reports.length ? "Make the report again" : "Make the report"}</button></div>
    ${q ? `<h2>Pile ${esc(q.id)}</h2><div class="card">
      <label class="f" style="margin-top:0">Name</label><input type="text" id="qn" value="${esc(q.name)}">
      <label class="f">Material</label><select id="qm">${sv.materials.map((m) => `<option ${m === q.material ? "selected" : ""}>${esc(m)}</option>`).join("")}</select>
      <div class="row" style="margin-top:10px"><div><div class="muted small">Volume</div><b>${esc(q.volume || "—")}</b></div>
        <div style="margin-left:18px"><div class="muted small">Weight</div><b>${esc(q.mass || "—")}</b></div></div>
      ${baseCard(q)}
      ${toeCard(q)}
      ${bunkerCard(q)}
      ${hiddenCard(q)}
      <div class="row" style="margin-top:12px"><button class="btn" id="qe">Edit outline</button><button class="btn" id="q3" style="margin-left:8px">3D</button><span class="spacer"></span><button class="btn danger" id="qd">Delete</button></div></div>` : ""}
    <h2>Piles</h2>
    ${sv.piles.length ? `<div class="list">${sv.piles.map((p) => `<div class="pile ${p.id === MAP.sel ? "on" : ""}" data-id="${p.id}">
      <span class="sw" style="background:${esc(p.color)}"></span><div style="min-width:0"><div><b>${esc(p.name)}</b></div><div class="muted small">${esc(p.material)}</div></div>
      <div class="v"><div>${esc(p.volume || "—")}</div><div class="muted small">${esc(p.mass)}</div></div></div>`).join("")}</div>`
      : `<div class="empty">No piles yet. Use <b>Find piles</b> and drag a box over them, or <b>Draw</b> one.</div>`}
    ${sv.map ? `<h2>Send an example</h2><div class="card small">Save this survey's surface, photo map and pile outlines as one zip
      file (to the Files app), then attach it where you were asked for it.
      <div class="row" style="margin-top:8px;flex-wrap:wrap;gap:6px">
        <button class="btn" data-sample="/api/sample?id=${encodeURIComponent(sv.id)}">Whole site</button>
        ${q ? `<button class="btn" data-sample="/api/sample?id=${encodeURIComponent(sv.id)}&pile=${q.id}">Around ${esc(q.name)}</button>` : ""}</div></div>` : ""}
    <div class="row" style="margin-top:14px"><button class="btn" id="preproc" style="flex:1" ${sv.reprocessing ? "disabled" : ""}>Point cloud doesn't look right? Process again…</button></div>
    ${sv.reports.length ? `<h2>Report files</h2><div class="card files">${sv.reports.map((f) => `<a href="#" data-file="${esc(sv.id)}" data-name="${esc(f)}">${esc(f)}</a>`).join("")}
      <div class="row" style="margin-top:8px">${sv.sent.sent_on ? `<span class="muted small">Sent by ${esc(sv.sent.by || "?")}, ${esc(new Date(sv.sent.sent_on).toLocaleDateString())}</span>` : '<button class="btn" id="psent">Mark sent</button>'}</div></div>` : ""}
    <h2>History</h2>
    ${sv.history.length ? `<table class="t hist small"><tbody>${sv.history.slice(0, 15).map((e) => `<tr><td>${esc(whenText(e.when))}</td><td><b>${esc(e.who)}</b> · ${esc(LABELS[e.what] || e.what)}${e.detail ? ` <span class="muted">${esc(e.detail)}</span>` : ""}</td></tr>`).join("")}</tbody></table>` : '<div class="muted small">Nothing yet.</div>'}`;
  void st;
  $("#pdone").onclick = () => change("/api/done", { on: !done }, done ? "Reopening…" : "Saving…");
  document.querySelectorAll("[data-sample]").forEach((b) => b.onclick = () => saveSample(b.dataset.sample));
  $("#preproc").onclick = async () => {
    const r = await sheet("Process again", `<p>The server makes the point cloud, surface and map again from this survey's photos.
      The ones you see now stay until the new ones are ready (a while: like the first time, or longer).</p>
      <label class="f">Point cloud quality</label><select id="rq">${PRESET_LABELS.map(([k, l]) => `<option value="${k}" ${k === "volumetric" ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>
      <label class="f" style="margin-top:10px">Alignment</label>
      <select id="ra"><option value="1" selected>Careful (slower; fixes a doubled or upside-down site)</option><option value="0">Fast (as before)</option></select>
      <p class="small muted">Stockpiles you drew stay; they are measured again on the new surface.</p>`,
      [["Cancel", null], ["Process again", (v) => ({ preset: $("#rq", v).value, careful: $("#ra", v).value === "1" }), "primary"]]);
    if (!r) return;
    const done = busy("Sending it to processing…");
    try { MAP.sv = await api("/api/reprocess", Object.assign({ id: MAP.sv.id }, r)); S.surveys = []; renderPanel(); toast("Processing again on the server"); }
    catch (e) { toast(e.message, 6000); } finally { done(); }
  };
  $("#prep").onclick = async () => {
    if (!done && !(await confirmSheet("Make the report", "This also marks the stockpiles done. Make the report now?", "Make the report"))) return;
    if (await change("/api/report", {}, "Making the report (PDF, Excel, CSV, map)…")) toast("Report saved in the survey's Report folder.");
  };
  P.querySelectorAll(".pile").forEach((el) => el.onclick = () => selectPile(Number(el.dataset.id), true));
  if (q) {
    $("#qn").onchange = (e) => change("/api/pile", { pile: q.id, name: e.target.value });
    $("#qm").onchange = (e) => change("/api/pile", { pile: q.id, material: e.target.value });
    $("#qe").onclick = () => startEdit(q);
    $("#q3").onclick = () => open3D(q.id);
    $("#qb").onchange = (e) => change("/api/pile", { pile: q.id, base: e.target.value }, "Working out the volume…");
    $("#qsplit").onclick = () => { setMode("select"); MAP.sel = q.id; MAP.split = { id: q.id, pts: [] }; MAP.draft = MAP.split.pts; zoomTo(q, 0.6); hint(); MAP.draw(); };
    P.querySelectorAll("[data-join]").forEach((b) => b.onclick = async () => {
      const o = MAP.sv.piles.find((x) => x.id === Number(b.dataset.join));
      if (o && await confirmSheet("One pile, not two", `Join ${q.name} and ${o.name} into one pile? It keeps ${q.name}'s name and material.`, "Join them"))
        change("/api/pile/merge", { pile: q.id, other: o.id }, "Joining them…");
    });
    if ($("#qsnap")) $("#qsnap").onclick = () => snapToes(q);
    $("#qbfind").onclick = () => change("/api/pile", { pile: q.id, bunker: "find" }, "Looking for the bunker's walls…").then((ok) => ok && toast("Squared to the bunker's walls"));
    $("#qbtap").onclick = () => { setMode("select"); MAP.sel = q.id; MAP.bunk = { id: q.id, pts: [] }; zoomTo(q, 0.5); hint(); MAP.draw(); };
    if ($("#qbclear")) $("#qbclear").onclick = () => change("/api/pile", { pile: q.id, bunker: null }, "Working out the volume…");
    $("#qhide").onclick = () => { setMode("select"); MAP.sel = q.id; MAP.hide = { id: q.id, pts: [] }; zoomTo(q, 0.6); hint(); MAP.draw(); };
    if ($("#qunhide")) $("#qunhide").onclick = () => change("/api/pile", { pile: q.id, hidden: null }, "Working out the volume…");
    $("#qd").onclick = () => deletePile(q);
  }
  if ($("#psent")) $("#psent").onclick = async () => {
    if (!(await confirmSheet("Mark sent", `Mark this report as sent to ${sv.customer}?`, "Mark sent"))) return;
    await api("/api/sent", { id: sv.id, sent: true });
    MAP.sv = await api("/api/survey?id=" + encodeURIComponent(sv.id)); S.surveys = []; renderPanel();
  };
}

const LABELS = { processing: "Processing started", processed: "Point cloud made", piles: "Piles changed", piles_done: "Stockpiles done",
  report: "Report made", sent: "Sent to customer", edited: "Edited", work: "Work chosen" };
function whenText(iso) {
  const d = new Date(iso); if (isNaN(d)) return iso || "";
  const t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const today = new Date(); const y = new Date(); y.setDate(today.getDate() - 1);
  if (d.toDateString() === today.toDateString()) return `today ${t}`;
  if (d.toDateString() === y.toDateString()) return `yesterday ${t}`;
  return d.toLocaleDateString([], { day: "numeric", month: "short", year: d.getFullYear() === today.getFullYear() ? undefined : "numeric" }) + " " + t;
}

window.addEventListener("pagehide", () => { if (MAP.sv) navigator.sendBeacon && fetch("/api/close", { method: "POST", keepalive: true, headers: { "Content-Type": "application/json", "X-TPM": "1" }, body: JSON.stringify({ id: MAP.sv.id }) }); });
boot();


// ------------------------------------------------------------------ report viewer (with a way out)
document.addEventListener("click", (e) => {
  const a = e.target.closest && e.target.closest("a[data-file]");
  if (!a) return;
  e.preventDefault();
  openFile(a.dataset.file, a.dataset.name);
});
window.addEventListener("popstate", () => { if (VIEWER.el) closeFile(true); if (V3.el) close3D(true); });
const TOE_CSS = { ok: "#2fbf71", high: "#f2a53a", low: "#4a90e2", shared: "#b07cf2", wall: "#8a6d5a", hidden: "#ffffff", unknown: "#9a9a9a" };
const TOE_WORDS = { ok: "at ground level", high: "above the ground", low: "below the ground", shared: "on the line to the next pile", wall: "on a wall or structure", hidden: "assumed (hidden under a tree)", unknown: "no ground to compare" };

// how far a toe point is off the ground, in the survey's length unit (feet or metres)
function offText(t) {
  if (t.dz_m == null) return "no ground nearby to compare";
  const u = MAP.sv.units || {}, k = u.m_per_length || 1, name = u.length || "m";
  const v = Math.abs(t.dz_m) / k;
  if (t.status === "wall") return `on a wall or structure, ${(t.dz_m / k).toFixed(2)} ${name} above the ground (the volume is measured down to the ground, not from here)`;
  if (t.status === "shared") return `on the line to the next pile (${(t.dz_m / k).toFixed(2)} ${name} up on the material: the volume is measured down to the ground, not from here)`;
  return t.status === "ok" ? `within ${(MAP.gc.tol_m / k).toFixed(2)} ${name} of the ground`
    : `${v.toFixed(2)} ${name} ${t.dz_m > 0 ? "above" : "below"} the ground`;
}

async function loadGround() {
  const sv = MAP.sv;
  if (!sv || !sv.map || !sv.piles.length) { MAP.gc = null; return; }
  try { const gc = await api("/api/groundcheck?id=" + encodeURIComponent(sv.id)); if (MAP.sv === sv) { MAP.gc = gc; renderPanel(); MAP.draw(); } }
  catch (e) { MAP.gc = null; }
}

// what the pile is measured down to, and the piles it touches (one pile or two?)
function baseCard(q) {
  const sv = MAP.sv, B = sv.bases || {};
  const used = q.base === "auto" && q.base_used ? ` <span class="muted small">(now: ${esc(q.base_used === "ground" ? "ground around the pile" : "along the outline")})</span>` : "";
  const near = (q.touching || []).map((id) => sv.piles.find((x) => x.id === id)).filter(Boolean);
  return `<label class="f">Measured down to${used}</label>
    <select id="qb">${Object.entries(B).map(([k, l]) => `<option value="${k}" ${k === q.base ? "selected" : ""}>${esc(l)}</option>`).join("")}
      ${B[q.base] ? "" : `<option selected>${esc(q.base)} (set on a computer)</option>`}</select>
    ${near.length ? `<div class="small" style="margin-top:8px">Touches ${near.map((o) => `<b>${esc(o.name)}</b>`).join(", ")}. Where piles touch, each one is measured down to the ground around them, not up on the material between them.</div>
      <div class="row" style="margin-top:6px;flex-wrap:wrap;gap:6px">${near.map((o) => `<button class="btn" data-join="${o.id}">One pile with ${esc(o.name)}</button>`).join("")}</div>` : ""}
    <div class="row" style="margin-top:6px"><button class="btn" id="qsplit">Split in two…</button></div>`;
}

// a pile in a bunker: straight along its three walls, measured from the ground at its open face
function bunkerCard(q) {
  const on = (q.bunker || []).length === 4;
  return `<div class="toes"><div class="muted small">In a bunker?</div>
    <div class="small ${on ? "" : "muted"}" style="margin-top:4px">${on
      ? `<span class="toe"><i style="background:#c9ccd1"></i>Straight along its three walls</span> · measured straight down at them, from the ground at the open face`
      : "Square the outline to the bunker's walls: straight along both sides and the back, the toe kept only across the open face."}</div>
    <div class="row" style="margin-top:6px;gap:6px"><button class="btn" id="qbfind">${on ? "Find the walls again" : "Square to its walls"}</button>
      <button class="btn" id="qbtap">Tap the walls…</button>${on ? '<button class="btn" id="qbclear">Not in a bunker</button>' : ""}</div></div>`;
}

// a tree over the toe: the toe under it is assumed from the real toe either side, the pile under the leaves
// from what can be seen of it
function hiddenCard(q) {
  const n = (q.hidden || []).length;
  return `<div class="toes"><div class="muted small">Toe hidden under a tree?</div>
    ${n ? `<div class="small" style="margin-top:4px"><span class="toe"><i style="background:#fff;border:2px dashed #555"></i>${n === 1 ? "1 stretch" : n + " stretches"} assumed</span>${q.assumed ? ` · <b>${esc(q.assumed)}</b> of the volume is under the cover` : ""}</div>` : ""}
    ${n ? "" : `<div class="small muted" style="margin-top:4px">First edit the outline out under the tree to where the toe should be, then mark that stretch: its height and the pile under the leaves are assumed from what can be seen.</div>`}
    <div class="row" style="margin-top:6px;gap:6px"><button class="btn" id="qhide">${n ? "Mark another" : "Mark the hidden toe…"}</button>${n ? '<button class="btn" id="qunhide">Clear</button>' : ""}</div></div>`;
}

function toeCard(q) {
  const r = MAP.gc && MAP.gc.piles[String(q.id)];
  if (!r) return MAP.sv.map ? `<div class="toes muted small">Checking toe points…</div>` : "";
  const off = r.high + r.low;
  const dot = (s, n) => n ? `<span class="toe"><i style="background:${TOE_CSS[s]}"></i>${n} ${TOE_WORDS[s]}</span>` : "";
  return `<div class="toes"><div class="muted small">Toe points</div>
    <div class="toelist">${dot("ok", r.ok)}${dot("high", r.high)}${dot("low", r.low)}${dot("shared", r.shared)}${dot("wall", r.wall)}${dot("hidden", r.hidden)}${dot("unknown", r.unknown)}</div>
    ${off ? `<button class="btn primary" id="qsnap" style="margin-top:8px;width:100%">Move ${off} flagged point${off > 1 ? "s" : ""} to the ground</button>` : ""}</div>`;
}

async function snapToes(q) {
  const r = MAP.gc && MAP.gc.piles[String(q.id)];
  const n = r ? r.high + r.low : 0;
  if (!n || !(await confirmSheet("Move toe points", `Move ${n} point${n > 1 ? "s" : ""} of ${q.name} onto the ground nearby? The volume is worked out again.`, "Move them"))) return;
  if (await change("/api/pile/snap-toes", { pile: q.id }, "Moving toe points…")) toast("Toe points moved to the ground");
}

const V3 = { el: null, view: null, pile: null, find: false, editing: false, edited: null, nsel: 0 };
function close3D(fromBack) {
  if (!V3.el) return;
  if (V3.view) V3.view.close();
  V3.el.remove(); Object.assign(V3, { el: null, view: null, pile: null, find: false, editing: false, edited: null, nsel: 0 });
  if (!fromBack && history.state && history.state.tpm3d) history.back();
  syncFocusBar();
}
// the bar at the foot of the 3D view: what Find or Edit toe is doing, and its buttons
function hint3D() {
  syncFocusBar();
  const el = V3.el && $(".v3hint", V3.el);
  if (!el) return;
  const set = (html, binds) => { el.innerHTML = html; el.classList.toggle("hidden", !html); for (const [id, fn] of Object.entries(binds || {})) $("#" + id, el).onclick = fn; };
  if (V3.find) {
    const fd = MAP.found || [], n = fd.filter((f) => f.pick).length;
    return set(`<span>${fd.length ? `Found ${fd.length}: tap one to add or leave it.` : "Tap a pile to find it, or drag a box around several. Two fingers move and zoom."}</span>
      <button class="btn" id="v3fx">Done</button>${fd.length ? `<button class="btn primary" id="v3fa" ${n ? "" : "disabled"}>Add ${n}</button>` : ""}`,
      Object.assign({ v3fx: () => focus3D("find") }, fd.length ? { v3fa: async () => { const id = V3.pile; await addFound(); open3D(id); } } : {}));
  }
  if (V3.editing || V3.edited) {
    const n = V3.nsel, total = V3.view ? (V3.view.outline() || []).length : 0, ok = n > 0 && total - n >= 3;
    return set(`<span>${V3.editing ? (n ? `${n} point${n === 1 ? "" : "s"} selected` : "Drag points over the surface · tap points to select them") : "Outline changed"}</span>
      ${V3.editing && n >= 2 ? '<button class="btn" id="v3eb">Between</button>' : ""}
      ${V3.editing ? `<button class="btn danger" id="v3ed" ${ok ? "" : "disabled"}>Delete point${n === 1 ? "" : "s"}</button>` : ""}
      ${V3.edited ? '<button class="btn" id="v3eu">Undo</button><button class="btn primary" id="v3es">Save outline</button>' : '<button class="btn" id="v3ex">Done</button>'}`,
      { ...(V3.editing && n >= 2 ? { v3eb: () => V3.view.selectBetween() } : {}),
        ...(V3.editing ? { v3ed: () => V3.view.deleteSelected() } : {}),
        ...(V3.edited ? { v3eu: () => open3D(V3.pile, { edit: V3.editing }), v3es: () => $("#v3save", V3.el).click() } : { v3ex: () => focus3D("edit") }) });
  }
  set("");
}
// Find stockpiles, Edit toe, Delete stockpile, from the bar over the 3D view
async function focus3D(f, q) {
  if (f === "find") {
    V3.find = !V3.find; V3.editing = false;
    if (V3.view) { V3.view.setPicking(false); V3.view.setFind(V3.find); V3.view.setFound(V3.find ? (MAP.found = MAP.found || []) : []); }
    if (!V3.find) MAP.found = null;
    return hint3D();
  }
  if (f === "edit") {
    if (!q) return toast("Tap a pile first, then Edit toe.");
    if (readOnly()) return toast(`${MAP.sv.locked_by} is editing this survey.`, 3500);
    if (V3.pile !== q.id) return open3D(q.id, { edit: true });
    V3.editing = !V3.editing; V3.find = false;
    if (V3.view) { V3.view.setFind(false); V3.view.setFound([]); V3.view.setPicking(V3.editing); }
    return hint3D();
  }
  if (f === "del") {
    if (!q) return toast("Tap a pile first, then Delete stockpile.");
    if (await deletePile(q)) open3D(null);
  }
}
async function open3D(pileId, opts = {}) {
  const sv = MAP.sv;
  if (!sv.map) { toast("This survey has no surface yet."); return; }
  close3D();
  const q = sv.piles.find((p) => p.id === pileId);
  const v = h(`<div class="viewer v3d"><div class="vhead">
      <button class="btn" id="v3close">‹ Close</button><div class="vname">${esc(q ? q.name : place(sv))} · 3D</div>
      ${q ? '<button class="btn hidden" id="v3undo">Undo</button><button class="btn primary hidden" id="v3save">Save outline</button><button class="btn" id="v3all">Whole site</button>' : ""}
      <button class="btn" id="v3focus">Hide menu</button></div>
    <div class="v3body"><div class="muted" style="padding:24px">Loading the surface…</div>${focusBar("f3")}<div class="hint v3hint hidden"></div></div>
    <div class="v3legend small">${["ok", "high", "low", "shared", "wall"].map((s) => `<span class="toe"><i style="background:${TOE_CSS[s]}"></i>${TOE_WORDS[s]}</span>`).join("")}</div>
    ${q && !readOnly() ? '<div class="v3tip small">Drag the outline\'s points over the surface to move them; one finger elsewhere turns the view.</div>' : ""}
    <div class="v3info hidden"></div></div>`);
  document.body.appendChild(v);
  Object.assign(V3, { el: v, pile: q ? q.id : null, find: false, editing: false, edited: null, nsel: 0 });
  history.pushState({ tpm3d: 1 }, "");
  $("#v3close", v).onclick = () => close3D();
  $("#v3focus", v).onclick = () => setFocus(true);
  bindFocusBar(v, "f3");
  if (q) $("#v3all", v).onclick = () => open3D(null);
  const body = $(".v3body", v), info = $(".v3info", v);
  try {
    const [terrain, mod] = await Promise.all([
      api(`/api/terrain?id=${encodeURIComponent(sv.id)}${q ? "&pile=" + q.id : ""}`), import("/view3d.js"),
      MAP.gc ? null : loadGround()]);
    if (V3.el !== v) return;
    $(".muted", body).remove();
    if (q) {
      $("#v3undo", v).onclick = () => open3D(pileId, { edit: V3.editing });
      $("#v3save", v).onclick = async () => {
        if (!V3.edited) return;
        const poly = V3.edited, again = V3.editing;
        close3D();
        if (await change("/api/pile", { pile: q.id, polygon: poly }, "Working out the volume…")) {
          MAP.gc = null;
          toast("Outline saved");
          open3D(q.id, { edit: again });
        }
      };
    }
    V3.view = await mod.open3d(body, { terrain, check: MAP.gc, piles: sv.piles, sel: pileId, editable: !!q && !readOnly(),
      onEdit: (poly) => { V3.edited = poly; $("#v3save", v).classList.remove("hidden"); $("#v3undo", v).classList.remove("hidden"); $("#v3all", v).classList.add("hidden"); hint3D(); },
      onSelectPoints: (n) => { V3.nsel = n; hint3D(); },
      onFindTap: (w) => findAt(w).then(hint3D),
      onFindArea: (ring) => findArea(ring).then(hint3D),
      onTapGround: (w) => {
        if (V3.editing) return;
        const hit = MAP.sv.piles.slice().reverse().find((p) => inside(w, p.polygon));
        selectPile(hit ? hit.id : null);
        V3.view.highlight(MAP.sel);
      },
      onPick: (d) => {
        if (!d) { info.classList.add("hidden"); return; }
        const t = d.point;
        info.innerHTML = `<b>${esc(d.pile.name)}</b>, point ${t.i + 1}: <span style="color:${TOE_CSS[t.status] || "#9a9a9a"}">●</span> ${esc(t.status === "moved" ? "moved: save the outline to check it against the ground" : offText(t))}`
          + (t.move && (t.status === "high" || t.status === "low") ? ` <button class="btn small" id="v3snap">Move flagged points</button>` : "");
        info.classList.remove("hidden");
        const b = $("#v3snap", info);
        if (b) b.onclick = async () => { const p = d.pile; close3D(); await snapToes(p); };
      } });
    if (q) MAP.sel = q.id;
    if (opts.edit && q && !readOnly()) { V3.editing = true; V3.view.setPicking(true); }
    hint3D();
  } catch (e) { body.innerHTML = `<div class="err" style="padding:24px">${esc(e.message)}</div>`; }
}

const VIEWER = { el: null };

function closeFile(fromBack) {
  if (!VIEWER.el) return;
  VIEWER.el.remove(); VIEWER.el = null;
  if (VIEWER.doc) { try { VIEWER.doc.destroy(); } catch (e) { /* */ } VIEWER.doc = null; }
  if (!fromBack && history.state && history.state.tpmViewer) history.back();
}

async function openFile(id, name) {
  closeFile();
  const url = `/api/file?id=${encodeURIComponent(id)}&name=${encodeURIComponent(name)}`;
  const ext = (name.split(".").pop() || "").toLowerCase();
  const v = h(`<div class="viewer"><div class="vhead">
      <button class="btn" id="vclose">‹ Close</button><div class="vname">${esc(name)}</div>
      <a class="btn" id="vsave" href="${url}" download="${esc(name)}">Share / save</a></div>
    <div class="vbody"><div class="muted" style="padding:24px">Opening…</div></div></div>`);
  document.body.appendChild(v);
  VIEWER.el = v;
  history.pushState({ tpmViewer: 1 }, "");                 // the phone's back gesture closes it too
  $("#vclose", v).onclick = () => closeFile();
  $("#vsave", v).onclick = async (e) => {
    if (!navigator.canShare) return;                       // plain download
    e.preventDefault();
    try {
      const blob = await (await fetch(url)).blob();
      const file = new File([blob], name, { type: blob.type });
      if (navigator.canShare({ files: [file] })) await navigator.share({ files: [file], title: name });
      else location.href = url;
    } catch (err) { if (err.name !== "AbortError") location.href = url; }
  };
  const body = $(".vbody", v);
  try {
    if (ext === "pdf") {
      const pdfjs = await import("/pdf.min.mjs");
      pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
      const doc = VIEWER.doc = await pdfjs.getDocument({ url, withCredentials: true }).promise;
      body.innerHTML = "";
      const w = body.clientWidth - 16, ratio = Math.min(window.devicePixelRatio || 1, 2.5);
      for (let i = 1; i <= doc.numPages; i++) {
        if (VIEWER.el !== v) return;
        const page = await doc.getPage(i);
        const vp1 = page.getViewport({ scale: 1 });
        const vp = page.getViewport({ scale: (w / vp1.width) * ratio });
        const c = document.createElement("canvas");
        c.width = vp.width; c.height = vp.height; c.style.width = `${w}px`;
        body.appendChild(c);
        await page.render({ canvasContext: c.getContext("2d"), viewport: vp }).promise;
      }
    } else if (["png", "jpg", "jpeg"].includes(ext)) {
      body.innerHTML = `<img src="${url}" alt="">`;
    } else if (ext === "csv") {
      const text = await (await fetch(url)).text();
      const rows = text.trim().split(/\r?\n/).map((r) => r.split(","));
      body.innerHTML = `<table class="t small" style="background:var(--surface)">${rows.map((r, i) => `<tr>${r.map((c) => i ? `<td>${esc(c)}</td>` : `<th>${esc(c)}</th>`).join("")}</tr>`).join("")}</table>`;
    } else {
      body.innerHTML = `<div style="padding:24px"><p>${esc(name)} can't be shown here.</p><p class="muted">Use <b>Share / save</b> to open it in another app (Excel, Files…).</p></div>`;
    }
  } catch (err) {
    body.innerHTML = `<div class="err" style="padding:24px">${esc(err.message || String(err))}</div>`;
  }
}

// The example zip goes to the phone's share sheet (Save to Files, Mail…) so the portal stays open behind it.
// Opening the zip's address directly leaves an iPhone home-screen app stuck on a file preview with no way back.
async function saveSample(url) {
  const d = busy("Making the zip…");
  let blob, name = "sample.zip";
  try {
    const r = await fetch(url, { credentials: "same-origin" });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "Couldn't make the zip.");
    const m = /filename="?([^";]+)"?/.exec(r.headers.get("Content-Disposition") || "");
    if (m) name = m[1];
    blob = await r.blob();
  } catch (e) { d(); return toast(e.message); }
  d();
  const file = new File([blob], name, { type: "application/zip" });
  const plain = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  };
  // iPhones only open the share sheet straight from a tap, so the zip waits here for one
  const share = () => {
    if (navigator.canShare && navigator.canShare({ files: [file] }))
      navigator.share({ files: [file], title: name }).catch((e) => { if (e.name !== "AbortError") plain(); });
    else plain();
  };
  sheet("The zip is ready", `<p>${esc(name)} · ${(blob.size / 1e6).toFixed(1)} MB</p>
    <p class="muted small">Choose <b>Save to Files</b>, then attach it where you were asked for it.</p>`,
    [["Close", null], ["Save or send…", share, "primary"]]);
}

// back on the Status page after the phone was locked or another app was used: show where things are now
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !MAP.on && (location.hash === "" || location.hash === "#status") && S.me)
    loadSurveys().then(() => { if (!MAP.on) viewStatus(); }).catch(() => {});
});
