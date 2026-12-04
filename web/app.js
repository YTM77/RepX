// app.js: small helpers every page uses. Talks to the server, keeps who is logged in,
// and draws the top menu.

// Talking to the server
async function api(method, path, body) {
  const options = { method: method, headers: { "Content-Type": "application/json" } };
  if (body) options.body = JSON.stringify(body);
  const answer = await fetch(path, options);
  const data = await answer.json();
  if (!answer.ok) throw new Error(data.detail || "Something went wrong");
  return data;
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

// Top menu
function menu(page) {
  const pages = [["home.html", "Today"], ["plan.html", "Weekly plan"], ["progress.html", "Progress"],
                 ["chat.html", "Coach chat"]];
  const links = pages.map(p => '<a href="' + p[0] + '" class="' + (p[0] === page ? "on" : "") + '">' + p[1] + "</a>");
  document.getElementById("top").innerHTML =
    '<div class="logo">Rep<span>X</span></div><nav>' + links.join("") + "</nav>" +
    '<button onclick="logOut()">Log out</button>';
}
