// app.js: small helpers every screen uses. Talks to the server, keeps who is logged in,
// draws the bottom tab bar, the icons and the readiness ring.

// Talking to the server
async function api(method, path, body) {
  const options = { method: method, headers: { "Content-Type": "application/json" } };
  if (body) options.body = JSON.stringify(body);
  const answer = await fetch(path, options);
  const data = await answer.json();
  if (!answer.ok) throw new Error(data.detail || "Something went wrong");
  return data;
}

function safe(text) {
  const box = document.createElement("span");
  box.textContent = text;
  return box.innerHTML;
}

function nice(name) {
  return name.replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
}

// Who is logged in
function athleteId() {
  const id = localStorage.getItem("athlete_id");
  if (!id) window.location = "index.html";
  return id;
}

function logOut() {
  localStorage.removeItem("athlete_id");
  window.location = "index.html";
}

// Icons
const ICONS = {
  today: '<path d="M12 3c2 3 5 4.5 5 9a5 5 0 0 1-10 0c0-2 1-3.5 2-4.5 0 2 1 3 2 3 0-3-1-5 1-7.5z"/>',
  plan: '<rect x="4" y="5" width="16" height="15" rx="3"/><path d="M8 3v4M16 3v4M4 10h16"/>',
  history: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  progress: '<path d="M5 19V11M12 19V5M19 19v-6"/>',
  coach: '<path d="M5 17.5V7a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H9l-4 3.5z"/>',
  camera: '<rect x="3" y="7" width="13" height="11" rx="3"/><path d="M16 11l5-3v9l-5-3"/>',
  weight: '<path d="M6 8v8M18 8v8M3 10v4M21 10v4M6 12h12"/>',
  up: '<path d="M12 19V6M6 11l6-6 6 6"/>',
  send: '<path d="M12 19V6M6 11l6-6 6 6"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
};

function icon(name) {
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" ' +
         'stroke-linejoin="round">' + ICONS[name] + "</svg>";
}

// Tab bar
function tabs(page) {
  const pages = [["home.html", "today", "Today"], ["plan.html", "plan", "Plan"], ["history.html", "history", "History"],
                 ["progress.html", "progress", "Progress"], ["chat.html", "coach", "Coach"]];
  const bar = document.createElement("nav");
  bar.className = "tabs";
  bar.innerHTML = pages.map(p => '<a href="' + p[0] + '" class="' + (p[0] === page ? "on" : "") + '">' +
                                 icon(p[1]) + p[2] + "</a>").join("");
  document.body.appendChild(bar);
}

// Readiness ring
function ring(score) {
  const full = 2 * Math.PI * 40;
  const color = score === null ? "#d1d1d6" : score < 40 ? "#ff9500" : "#16a34a";
  const part = score === null ? 0 : full * score / 100;
  return '<div class="ring"><svg width="92" height="92"><circle cx="46" cy="46" r="40" stroke="#eeeef0" stroke-width="9" ' +
         'fill="none"/><circle cx="46" cy="46" r="40" stroke="' + color + '" stroke-width="9" fill="none" stroke-linecap="round" ' +
         'stroke-dasharray="' + part + " " + full + '"/></svg><b>' + (score === null ? "-" : score) + "</b></div>";
}

// Dates
function longDate(day) {
  const d = day ? new Date(day) : new Date();
  return d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
}
