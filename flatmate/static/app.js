"use strict";
/* FlatMate front-end. No frameworks, no build step. All user text is inserted via esc() / textContent. */
const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const S = { token: null, me: null, tab: "discover", role: "seeker", view: null, pollTimer: null, areas: {} };
try { S.token = localStorage.getItem("fm_token"); } catch (e) {}

async function api(method, path, body) {
  const r = await fetch("/api/" + path, { method, headers: { "Content-Type": "application/json", ...(S.token ? { Authorization: "Bearer " + S.token } : {}) }, body: body ? JSON.stringify(body) : undefined });
  let d = {}; try { d = await r.json(); } catch (e) {}
  if (r.status === 401 && S.token && path !== "login") { logout(true); throw new Error("Session expired - please log in again"); }
  if (!r.ok) throw new Error(d.error || "Request failed (" + r.status + ")");
  return d;
}
function toast(m) { const t = $("#toast"); t.textContent = m; t.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 2800); }
const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };
function setToken(t) { S.token = t; try { t ? localStorage.setItem("fm_token", t) : localStorage.removeItem("fm_token"); } catch (e) {} }
function logout(silent) { if (!silent && S.token) api("POST", "logout").catch(() => {}); setToken(null); S.me = null; clearInterval(S.pollTimer); renderAuth(); }
const hourLabel = h => { const n = +h; return (n % 12 || 12) + (n < 12 ? " AM" : " PM"); };
const money = n => "₹" + Number(n).toLocaleString("en-IN");
const CL = { daily: "Cleans daily", weekly: "Weekly clean", rarely: "Rarely cleans" };
const SM = { no: "No smoking", outside: "Smokes outside", yes: "Smoker" };
const initial = n => esc((n || "?").trim()[0]?.toUpperCase());

/* ---------- Auth ---------- */
function renderAuth(mode = "login") {
  $("#app").innerHTML = `
  <div class="center" style="margin-top:18px"><h1>Flat<span style="color:var(--g)">Mate</span></h1>
  <p class="muted">Find people who <b style="color:var(--tx)">actually live like you</b>.<br>Chat · Verify IDs · Meet first.</p></div>
  <div class="card">
    <div class="seg"><button class="${mode === "login" ? "on" : ""}" data-m="login">Log in</button><button class="${mode === "register" ? "on" : ""}" data-m="register">Sign up</button></div>
    <form id="f" autocomplete="on">
      ${mode === "register" ? `<label>I am a…</label><div class="seg" id="rolesel"><button type="button" data-r="seeker" class="${S.role === "seeker" ? "on" : ""}">Looking for a flatmate/room</button><button type="button" data-r="host" class="${S.role === "host" ? "on" : ""}">Host with a room</button></div><label>Name</label><input name="name" required maxlength="60" autocomplete="name">` : ""}
      <label>Email</label><input name="email" type="email" required autocomplete="email">
      <label>Password</label><input name="password" type="password" required minlength="${mode === "register" ? 8 : 1}" autocomplete="${mode === "register" ? "new-password" : "current-password"}">
      ${mode === "register" ? `<p class="small muted">8+ characters with letters and numbers.</p>` : ""}
      <p class="err" id="err"></p><button style="width:100%">${mode === "login" ? "Log in" : "Create account"}</button>
    </form>
  </div>
  <div class="card"><h3>Just looking around?</h3><p class="small muted">Temporary logins last 24 hours, then the account is deleted automatically.</p>
    <div class="row wrap"><button class="sec sm" data-g="seeker">Temp login: Seeker</button><button class="sec sm" data-g="host">Temp login: Host</button></div>
    <p class="small muted" style="margin-top:12px">Demo accounts (password <code>Demo@1234</code>):</p>
    <div class="row wrap"><button class="sec sm" data-d="kabir@demo.in">Seeker: Kabir</button><button class="sec sm" data-d="host.priya@demo.in">Host: Priya</button><button class="sec sm" data-d="admin@flatmate.app">Admin</button></div></div>`;
  document.querySelectorAll("[data-m]").forEach(b => b.onclick = () => renderAuth(b.dataset.m));
  document.querySelectorAll("[data-r]").forEach(b => b.onclick = () => { S.role = b.dataset.r; renderAuth("register"); });
  $("#f").onsubmit = guard(async e => {
    e.preventDefault(); const d = Object.fromEntries(new FormData(e.target)); $("#err").textContent = "";
    try { const r = await api("POST", mode === "login" ? "login" : "register", mode === "login" ? d : { ...d, role: S.role }); await afterAuth(r); }
    catch (x) { $("#err").textContent = x.message; }
  });
  document.querySelectorAll("[data-g]").forEach(b => b.onclick = guard(async () => afterAuth(await api("POST", "guest", { role: b.dataset.g }))));
  document.querySelectorAll("[data-d]").forEach(b => b.onclick = guard(async () => afterAuth(await api("POST", "login", { email: b.dataset.d, password: b.dataset.d.startsWith("admin") ? "Admin@1234" : "Demo@1234" }))));
}
async function afterAuth(r) { setToken(r.token); S.me = r.user; S.tab = S.me.role === "admin" ? "admin" : (S.me.profile_complete ? "discover" : "me"); await boot(); }

/* ---------- Shell ---------- */
async function boot() {
  if (!S.token) return renderAuth();
  try { S.me = (await api("GET", "me")); S.areas = (await api("GET", "meta")).areas; } catch (e) { return renderAuth(); }
  clearInterval(S.pollTimer); S.pollTimer = setInterval(() => { if (S.tab === "chats" && S.view?.chat) refreshChat(); else refreshBadge(); }, 5000);
  render();
}
async function refreshBadge() { try { S.me.unread = (await api("GET", "me")).unread; const d = $(".tabs .dot"); if (d) { d.textContent = S.me.unread; d.hidden = !S.me.unread; } } catch (e) {} }
function render() {
  const tabs = S.me.role === "admin" ? [["admin", "🛠", "Admin"], ["me", "👤", "Me"]]
    : [["discover", "🔎", "Discover"], ["map", "🗺", "Map"], ["chats", "💬", "Chats"], ["meets", "🤝", "Meets"], ["me", "👤", "Me"]];
  const g = S.me.is_guest ? `<div class="banner">Temporary login - expires ${new Date(S.me.expires_at).toLocaleString()}. Everything is deleted after that.</div>` : "";
  $("#app").innerHTML = g + `<div id="view"></div><nav class="tabs"><div>${tabs.map(([k, i, l]) => `<button data-t="${k}" class="${S.tab === k ? "on" : ""}">${i}<br>${l}${k === "chats" ? `<span class="dot" ${S.me.unread ? "" : "hidden"}>${S.me.unread}</span>` : ""}</button>`).join("")}</div></nav>`;
  document.querySelectorAll("[data-t]").forEach(b => b.onclick = () => { S.tab = b.dataset.t; S.view = null; render(); });
  ({ discover: vDiscover, map: vMap, chats: vChats, meets: vMeets, me: vMe, admin: vAdmin }[S.tab])();
}

/* ---------- Discover ---------- */
function personCard(u) {
  const p = u.profile, role = u.role === "host";
  return `<div class="card"><div class="row"><div class="avatar ${role ? "h" : ""}">${initial(u.name)}</div>
    <div class="grow"><h3>${esc(u.name)}, ${esc(p.age)} ${u.verified ? `<span class="pill g">✓ ID verified</span>` : ""}</h3>
    <div class="small muted">${esc(p.occupation || "")} · ${esc(p.area)} · ${money(p.budget_min)}–${money(p.budget_max)}</div></div>
    <div class="center"><div class="score">${u.score ?? "–"}%</div><div class="small muted">match</div></div></div>
    <div class="bar" style="margin:10px 0"><i style="width:${u.score || 0}%"></i></div>
    <div class="row wrap"><span class="pill p">😴 ${hourLabel(p.sleep_hour)}</span><span class="pill g">🧽 ${CL[p.cleaning]}</span><span class="pill y">${SM[p.smoking]}</span><span class="pill b">${p.pets ? "🐶 Pets ok" : "No pets"}</span></div>
    ${p.bio ? `<p class="small">${esc(p.bio)}</p>` : ""}
    ${(u.listings || []).map(l => `<div class="small muted">🏠 ${esc(l.title)} - ${money(l.rent)}/mo</div>`).join("")}
    <div class="row" style="margin-top:10px"><button class="sm grow" data-chat="${u.id}" data-name="${esc(u.name)}">Chat (vibe check)</button><button class="sm sec" data-why="${u.id}">Why ${u.score ?? 0}%?</button></div>
    <div class="small muted why" id="why${u.id}" hidden>${Object.entries(u.breakdown || {}).map(([k, v]) => `${k}: ${v}`).join(" · ")}</div></div>`;
}
function bindPeople() {
  document.querySelectorAll("[data-chat]").forEach(b => b.onclick = () => { S.tab = "chats"; S.view = { chat: +b.dataset.chat, name: b.dataset.name }; render(); });
  document.querySelectorAll("[data-why]").forEach(b => b.onclick = () => { const e = $("#why" + b.dataset.why); e.hidden = !e.hidden; });
}
async function vDiscover() {
  const v = S.view ||= { role: S.me.role === "host" ? "seeker" : "host", area: "", verified: "", min: 0 };
  $("#view").innerHTML = `<h2>Discover</h2>
  ${!S.me.profile_complete ? `<div class="banner">Complete your profile to get better matches (bio, occupation, gender).</div>` : ""}
  <div class="seg"><button data-r="host" class="${v.role === "host" ? "on" : ""}">Rooms & hosts</button><button data-r="seeker" class="${v.role === "seeker" ? "on" : ""}">Flatmates</button></div>
  <div class="row"><select id="fa" class="grow"><option value="">All areas</option>${Object.keys(S.areas).map(a => `<option ${v.area === a ? "selected" : ""}>${esc(a)}</option>`).join("")}</select>
  <select id="fv"><option value="">Anyone</option><option value="1" ${v.verified ? "selected" : ""}>Verified only</option></select></div>
  <div id="list"><p class="muted center">Finding matches…</p></div>`;
  document.querySelectorAll("[data-r]").forEach(b => b.onclick = () => { v.role = b.dataset.r; vDiscover(); });
  $("#fa").onchange = e => { v.area = e.target.value; vDiscover(); }; $("#fv").onchange = e => { v.verified = e.target.value; vDiscover(); };
  try {
    const d = await api("GET", `discover?role=${v.role}&area=${encodeURIComponent(v.area)}&verified=${v.verified}`);
    $("#list").innerHTML = d.results.length ? d.results.map(personCard).join("") : `<div class="card center muted">No matches with these filters yet.</div>`; bindPeople();
  } catch (e) { $("#list").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}

/* ---------- Map (offline SVG, no tile server needed) ---------- */
const B = { la0: 12.82, la1: 13.01, lo0: 77.54, lo1: 77.79, W: 360, H: 420 };
const px = (la, lo) => [(lo - B.lo0) / (B.lo1 - B.lo0) * B.W, (B.la1 - la) / (B.la1 - B.la0) * B.H];
const unpx = (x, y) => [B.la1 - y / B.H * (B.la1 - B.la0), B.lo0 + x / B.W * (B.lo1 - B.lo0)];
function mapSvg(pins, opts = {}) {
  const areas = Object.entries(S.areas).map(([n, a]) => { const [x, y] = px(a.lat, a.lng); return `<text x="${x}" y="${y}" fill="#3b5249" font-size="10" text-anchor="middle">${esc(n)}</text>`; }).join("");
  const grid = [...Array(7)].map((_, i) => `<line x1="${i * 60}" y1="0" x2="${i * 60}" y2="${B.H}" stroke="#16231e"/>`).join("") + [...Array(8)].map((_, i) => `<line x1="0" y1="${i * 60}" x2="${B.W}" y2="${i * 60}" stroke="#16231e"/>`).join("");
  const dots = pins.map((p, i) => { const [x, y] = px(p.lat, p.lng); const c = p.type === "listing" ? "#fb6f9c" : "#34d399"; return `<g class="pin" data-i="${i}" style="cursor:pointer"><circle cx="${x}" cy="${y}" r="${p.type === "listing" ? 9 : 7}" fill="${c}" stroke="#0a0a0a" stroke-width="2"/>${p.type === "listing" ? `<text x="${x}" y="${y + 3.5}" font-size="9" text-anchor="middle">🏠</text>` : ""}</g>`; }).join("");
  return `<svg class="map" viewBox="0 0 ${B.W} ${B.H}" id="${opts.id || "map"}" role="img" aria-label="Map of Bengaluru with listings">${grid}${areas}${opts.extra || ""}${dots}</svg>`;
}
async function vMap() {
  $("#view").innerHTML = `<h2>Map</h2><p class="small muted"><span class="pill p">🏠 Rooms</span> <span class="pill g">● Flatmates (area only, for privacy)</span></p><div id="mw"><p class="muted center">Loading map…</p></div><div id="pinfo"></div>`;
  try {
    const d = await api("GET", "map"); $("#mw").innerHTML = mapSvg(d.pins);
    document.querySelectorAll(".pin").forEach(g => g.onclick = () => {
      const p = d.pins[+g.dataset.i];
      $("#pinfo").innerHTML = `<div class="card"><h3>${esc(p.title)} ${p.verified ? `<span class="pill g">✓</span>` : ""}</h3><div class="small muted">${esc(p.area)}${p.rent ? " · " + money(p.rent) + "/mo" : ""}${p.host ? " · Host " + esc(p.host) : ""}</div>
      <div class="row between" style="margin-top:8px"><span class="score">${p.score ?? "–"}% match</span><button class="sm" id="pc">Chat</button></div></div>`;
      $("#pc").onclick = () => { S.tab = "chats"; S.view = { chat: p.user_id, name: p.host || p.title }; render(); };
    });
  } catch (e) { $("#mw").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}

/* ---------- Chats ---------- */
async function vChats() {
  if (S.view?.chat) return openChat();
  $("#view").innerHTML = `<h2>Chats</h2><div id="cl"><p class="muted center">Loading…</p></div>`;
  try {
    const d = await api("GET", "conversations");
    $("#cl").innerHTML = d.conversations.length ? d.conversations.map(c => `<div class="card row" data-c="${c.user_id}" data-n="${esc(c.name)}" style="cursor:pointer"><div class="avatar">${initial(c.name)}</div><div class="grow"><h3>${esc(c.name)} ${c.verified ? `<span class="pill g">✓</span>` : ""}</h3><div class="small muted">${esc(c.last.slice(0, 60))}</div></div>${c.unread ? `<span class="pill p">${c.unread}</span>` : ""}</div>`).join("") : `<div class="card center muted">No chats yet. Find someone in Discover and say hi.</div>`;
    document.querySelectorAll("[data-c]").forEach(e => e.onclick = () => { S.view = { chat: +e.dataset.c, name: e.dataset.n }; vChats(); });
  } catch (e) { $("#cl").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}
function openChat() {
  const v = S.view;
  $("#view").innerHTML = `<div class="row between"><button class="sec sm" id="bk">← Back</button><h3>${esc(v.name)}</h3><button class="warn sm" id="mt">Meet</button></div>
  <div class="card"><div class="msgs" id="ms"></div></div>
  <form id="sf" class="row"><input id="mi" class="grow" maxlength="1000" placeholder="Say hi…" autocomplete="off"><button>Send</button></form>
  <div id="mform"></div>`;
  $("#bk").onclick = () => { S.view = null; vChats(); };
  $("#sf").onsubmit = guard(async e => { e.preventDefault(); const b = $("#mi").value.trim(); if (!b) return; $("#mi").value = ""; await api("POST", "messages", { to: v.chat, body: b }); refreshChat(); });
  $("#mt").onclick = () => { $("#mform").innerHTML = `<div class="card"><h3>Meet first</h3><label>When</label><input id="mw1" maxlength="80" placeholder="Sat 5 PM"><label>Where (public place)</label><input id="mp" maxlength="120" placeholder="Third Wave Coffee, Koramangala"><p class="small muted">Tip: meet in a public place and tell a friend.</p><button id="ms1" style="width:100%">Send request</button></div>`;
    $("#ms1").onclick = guard(async () => { await api("POST", "meetings", { to: v.chat, when: $("#mw1").value, place: $("#mp").value }); $("#mform").innerHTML = ""; toast("Meeting request sent"); }); };
  refreshChat();
}
async function refreshChat() {
  const v = S.view; if (!v?.chat || !$("#ms")) return;
  try {
    const d = await api("GET", "messages?with=" + v.chat), box = $("#ms"), atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
    box.innerHTML = d.messages.length ? d.messages.map(m => `<div class="bub ${m.from_id === S.me.id ? "me" : ""}">${esc(m.body)}</div>`).join("") : `<p class="muted center small">Start with a vibe check: sleep schedule, cleaning, guests.</p>`;
    if (atEnd) box.scrollTop = box.scrollHeight;
  } catch (e) {}
}

/* ---------- Meetings ---------- */
async function vMeets() {
  $("#view").innerHTML = `<h2>Meetings</h2><div id="ml"><p class="muted center">Loading…</p></div>`;
  try {
    const d = await api("GET", "meetings");
    $("#ml").innerHTML = d.meetings.length ? d.meetings.map(m => { const mine = m.from_id === S.me.id; return `<div class="card"><div class="row between"><h3>${esc(mine ? m.to_name : m.from_name)}</h3><span class="pill ${m.status === "accepted" ? "g" : m.status === "declined" ? "p" : "y"}">${esc(m.status)}</span></div><p>${esc(m.when_text)} · ${esc(m.place)}</p>${!mine && m.status === "pending" ? `<div class="row"><button class="sm grow" data-a="accepted" data-id="${m.id}">Accept</button><button class="sm sec" data-a="declined" data-id="${m.id}">Decline</button></div>` : ""}</div>`; }).join("") : `<div class="card center muted">No meetings yet. Chat first, then request to meet.</div>`;
    document.querySelectorAll("[data-a]").forEach(b => b.onclick = guard(async () => { await api("POST", "meetings/" + b.dataset.id, { status: b.dataset.a }); vMeets(); }));
  } catch (e) { $("#ml").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}

/* ---------- Profile / Me ---------- */
function vMe() {
  const m = S.me, p = m.profile, host = m.role === "host";
  const opt = (obj, cur) => Object.entries(obj).map(([k, v]) => `<option value="${k}" ${cur === k ? "selected" : ""}>${v}</option>`).join("");
  $("#view").innerHTML = `<div class="row between"><h2>My profile</h2><button class="sec sm" id="lo">Log out</button></div>
  <div class="card"><div class="row"><div class="avatar ${host ? "h" : ""}">${initial(m.name)}</div><div class="grow"><h3>${esc(m.name)}</h3><div class="small muted">${esc(m.email)} · ${host ? "Host" : m.role === "admin" ? "Admin" : "Seeker"}</div></div>
  ${m.verified === 2 ? `<span class="pill g">✓ Verified</span>` : m.verified === 1 ? `<span class="pill y">Pending</span>` : `<span class="pill p">Not verified</span>`}</div></div>
  ${m.role === "admin" ? "" : `<form class="card" id="pf"><label>Name</label><input name="name" value="${esc(m.name)}" maxlength="60" required>
  <div class="row"><div class="grow"><label>Age</label><input name="age" type="number" min="18" max="80" value="${esc(p.age)}"></div><div class="grow"><label>Gender</label><select name="gender"><option value="">–</option>${["M", "F", "Other"].map(g => `<option ${p.gender === g ? "selected" : ""}>${g}</option>`).join("")}</select></div></div>
  <label>Occupation</label><input name="occupation" value="${esc(p.occupation)}" maxlength="80">
  <label>About me</label><textarea name="bio" rows="3" maxlength="400">${esc(p.bio)}</textarea>
  <div class="row"><div class="grow"><label>Budget min ₹</label><input name="budget_min" type="number" step="500" value="${esc(p.budget_min)}"></div><div class="grow"><label>Budget max ₹</label><input name="budget_max" type="number" step="500" value="${esc(p.budget_max)}"></div></div>
  <label>Location</label><select name="area">${Object.keys(S.areas).map(a => `<option ${p.area === a ? "selected" : ""}>${esc(a)}</option>`).join("")}</select>
  <label>Sleep by</label><select name="sleep_hour">${[...Array(24).keys()].map(h => `<option value="${h}" ${p.sleep_hour === h ? "selected" : ""}>${hourLabel(h)}</option>`).join("")}</select>
  <label>Cleaning</label><select name="cleaning">${opt(CL, p.cleaning)}</select><label>Smoking</label><select name="smoking">${opt(SM, p.smoking)}</select>
  <label>Pets</label><select name="pets"><option value="0" ${p.pets ? "" : "selected"}>No pets</option><option value="1" ${p.pets ? "selected" : ""}>Pets are fine</option></select>
  <p class="err" id="perr"></p><button style="width:100%">Save profile</button></form>`}
  ${m.role !== "admin" && m.verified === 0 ? `<form class="card" id="vf"><h3>Verify your ID</h3><p class="small muted">Only the last 4 characters are collected. An admin reviews it.</p><label>ID type</label><select name="id_type"><option value="aadhaar">Aadhaar</option><option value="pan">PAN</option><option value="passport">Passport</option><option value="driving_licence">Driving licence</option></select><label>Last 4 characters</label><input name="id_last4" maxlength="4" required><button class="sec" style="width:100%;margin-top:10px">Submit for verification</button></form>` : ""}
  ${host ? `<div class="card"><h3>My listings</h3>${(m.listings || []).map(l => `<div class="row between" style="margin-top:8px"><div class="small">🏠 ${esc(l.title)} · ${money(l.rent)}<br><span class="muted">${esc(l.area)}</span></div><button class="sec sm" data-dl="${l.id}">Remove</button></div>`).join("") || `<p class="small muted">No listings yet.</p>`}
  <form id="lf"><label>Title</label><input name="title" maxlength="100" required><div class="row"><div class="grow"><label>Rent ₹</label><input name="rent" type="number" required></div><div class="grow"><label>Area</label><select name="area">${Object.keys(S.areas).map(a => `<option>${esc(a)}</option>`).join("")}</select></div></div>
  <label>Description</label><textarea name="description" rows="2" maxlength="500"></textarea><label>Tap the map to place the pin (optional)</label><div id="pickmap"></div><p class="small muted" id="pk">Pin: area centre</p><button style="width:100%;margin-top:6px">Add listing</button></form></div>` : ""}`;
  $("#lo").onclick = () => logout();
  if ($("#pf")) $("#pf").onsubmit = guard(async e => { e.preventDefault(); $("#perr").textContent = ""; const d = Object.fromEntries(new FormData(e.target)); d.pets = +d.pets;
    try { S.me = await api("PUT", "profile", d); toast("Profile saved"); vMe(); } catch (x) { $("#perr").textContent = x.message; } });
  if ($("#vf")) $("#vf").onsubmit = guard(async e => { e.preventDefault(); await api("POST", "verify", Object.fromEntries(new FormData(e.target))); S.me = await api("GET", "me"); toast("Submitted - pending review"); vMe(); });
  document.querySelectorAll("[data-dl]").forEach(b => b.onclick = guard(async () => { S.me = await api("DELETE", "listings/" + b.dataset.dl); vMe(); }));
  if (host) {
    let pick = null; const pm = $("#pickmap"); pm.innerHTML = mapSvg([]);
    $("#pickmap svg").onclick = e => { const s = e.currentTarget, r = s.getBoundingClientRect(); const [la, lo] = unpx((e.clientX - r.left) / r.width * B.W, (e.clientY - r.top) / r.height * B.H); pick = { lat: +la.toFixed(5), lng: +lo.toFixed(5) };
      const [x, y] = px(la, lo); s.querySelector(".mk")?.remove(); s.insertAdjacentHTML("beforeend", `<circle class="mk" cx="${x}" cy="${y}" r="8" fill="#fb6f9c" stroke="#fff" stroke-width="2"/>`); $("#pk").textContent = `Pin: ${pick.lat}, ${pick.lng}`; };
    $("#lf").onsubmit = guard(async e => { e.preventDefault(); const d = Object.fromEntries(new FormData(e.target)); if (pick) Object.assign(d, pick); S.me = await api("POST", "listings", d); toast("Listing added"); vMe(); });
  }
}

/* ---------- Admin ---------- */
async function vAdmin() {
  $("#view").innerHTML = `<h2>Admin</h2><div id="st"></div><h3>ID verifications</h3><div id="vl"><p class="muted">Loading…</p></div><div class="row" style="margin-top:12px"><button class="sec sm" id="cu">Run cleanup now</button></div><h3 style="margin-top:14px">Recent activity</h3><div id="au" class="small muted"></div>`;
  try {
    const [s, v, a] = await Promise.all([api("GET", "admin/stats"), api("GET", "admin/verifications"), api("GET", "admin/audit")]);
    $("#st").innerHTML = `<div class="card row wrap">${Object.entries(s).map(([k, x]) => `<div style="min-width:30%"><div class="score">${esc(x)}</div><div class="small muted">${esc(k.replace("_", " "))}</div></div>`).join("")}</div>`;
    $("#vl").innerHTML = v.items.length ? v.items.map(i => `<div class="card"><b>${esc(i.name)}</b> <span class="small muted">${esc(i.email)}</span><div class="small">${esc(i.id_type)} ending <b>${esc(i.id_last4)}</b></div><div class="row" style="margin-top:8px"><button class="sm grow" data-v="approved" data-id="${i.id}">Approve</button><button class="sm sec" data-v="rejected" data-id="${i.id}">Reject</button></div></div>`).join("") : `<div class="card muted center">Nothing pending 🎉</div>`;
    document.querySelectorAll("[data-v]").forEach(b => b.onclick = guard(async () => { await api("POST", "admin/verifications/" + b.dataset.id, { status: b.dataset.v }); vAdmin(); }));
    $("#au").innerHTML = a.items.slice(0, 15).map(i => `<div>${esc(i.at.slice(5, 16))} · ${esc(i.action)} ${esc(i.detail || "")}</div>`).join("");
    $("#cu").onclick = guard(async () => { const r = await api("POST", "admin/cleanup", {}); toast(`Removed ${r.guests_removed} guests, ${r.sessions_removed} sessions`); vAdmin(); });
  } catch (e) { $("#vl").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}

boot();
