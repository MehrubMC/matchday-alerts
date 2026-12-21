// Tests for the website, run with:  node --test tests-web/site.test.mjs
// They open docs/index.html in a pretend browser (jsdom, install it with
// `npm install jsdom`) and use a fake server, so no accounts are needed.

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";

var here = path.dirname(fileURLToPath(import.meta.url));
var docs = path.join(here, "..", "docs");
var html = fs.readFileSync(path.join(docs, "index.html"), "utf8");
var configJs = fs.readFileSync(path.join(docs, "config.js"), "utf8");
var appJs = fs.readFileSync(path.join(docs, "app.js"), "utf8");

var SITE = "https://mehrubmc.github.io/matchday-alerts/";

function tick() {
  return new Promise(function (resolve) { setTimeout(resolve, 20); });
}

async function settle() {
  for (var i = 0; i < 8; i++) { await tick(); }
}

// the demo's fake server pauses for a quarter of a second
async function slowSettle() {
  await new Promise(function (resolve) { setTimeout(resolve, 450); });
}

// Open the page. options: query, token, state, answer(action, body) -> {status, data}
function openPage(options) {
  options = options || {};
  var dom = new JSDOM(html, {
    url: SITE + (options.query || ""),
    runScripts: "outside-only",
    pretendToBeVisual: true
  });
  var window = dom.window;
  var calls = [];
  window.__confirmAnswer = options.confirm === undefined ? true : options.confirm;
  window.confirm = function () { return window.__confirmAnswer; };
  window.fetch = function (url, init) {
    var body = JSON.parse(init.body);
    calls.push(body);
    var result = options.answer ? options.answer(body.action, body) : { status: 200, data: {} };
    return Promise.resolve({
      ok: result.status >= 200 && result.status < 300,
      status: result.status,
      json: function () { return Promise.resolve(structuredClone(result.data)); }
    });
  };
  if (options.token) { window.localStorage.setItem("matchday_token", options.token); }
  if (options.state) { window.sessionStorage.setItem("matchday_state", options.state); }
  window.eval(configJs);
  window.CONFIG.DISCORD_CLIENT_ID = options.clientId || "YOUR_DISCORD_CLIENT_ID";
  window.eval(appJs);
  return { window: window, document: window.document, calls: calls };
}

function visible(page, id) {
  return !page.document.getElementById(id).hidden;
}

test("admin squad renders news safely and clears old rows on error", async function () {
  var page = openPage({ token: "owner", confirm: false, answer: function (action, body) {
    if (action === "get") { return { status: 200, data: { admin: true, settings: {} } }; }
    if (body.command === "my-squad") { return { status: 400, data: { error: "Import first" } }; }
    return { status: 200, data: { players: [
      { name: "Palmer", club: "Chelsea", status: "Injured", order: 0, chance: 0, news: "<b>Knee</b>" }
    ] } };
  } });
  await settle();
  page.document.querySelector('[data-command="squad"]').click();
  await settle();
  var rows = page.document.getElementById("squad-rows");
  assert.match(rows.textContent, /0%<b>Knee/);
  assert.equal(rows.querySelector("b"), null);
  assert.equal(visible(page, "admin-run"), false);
  page.document.querySelector('[data-command="my-squad"]').click();
  await settle();
  assert.equal(rows.textContent, "");
  assert.equal(page.document.getElementById("squad-status").textContent, "Import first");
});

test("only the owner sees the panel and can confirm a replay", async function () {
  for (var admin of [false, true]) {
    var page = openPage({ token: "token", answer: function (action) {
      return { status: 200, data: action === "get" ? { settings: {}, admin: admin } : { runId: 123 } };
    } });
    await settle();
    assert.equal(visible(page, "admin-panel"), admin);
    if (!admin) { continue; }
    var button = page.document.querySelector('[data-command="replay"]');
    page.document.getElementById("replay-date").value = "2026-11-08";
    page.window.__confirmAnswer = false;
    button.click();
    assert.equal(page.calls.some(function (c) { return c.action === "admin"; }), false);
    page.window.__confirmAnswer = true;
    button.click();
    await settle();
    assert.deepEqual(page.calls.at(-1), { action: "admin", token: "token", command: "replay", date: "2026-11-08" });
    assert.match(page.document.getElementById("admin-run").href, /runs\/123$/);
  }
});

var SAVED = { players: ["Haaland", "Palmer"], clubs: ["Barcelona", "Bayern Munich"],
  player_clubs: { Haaland: "Man City" }, fpl_team_id: 123 };

function normalAnswers(action, body) {
  if (action === "login") { return { status: 200, data: { token: "t".repeat(64), username: "Mehrub", settings: { players: [], clubs: [], player_clubs: {}, fpl_team_id: null } } }; }
  if (action === "get") { return { status: 200, data: { username: "Mehrub", settings: SAVED, active: true } }; }
  if (action === "save") { return { status: 200, data: { settings: body.settings } }; }
  if (action === "import_fpl") { return { status: 200, data: { team_name: "My Team", gameweek: 14, players: [{ id: 42, name: "Haaland", club: "Man City" }, { id: 43, name: "Doku", club: "Man City" }] } }; }
  if (action === "test") { return { status: 200, data: { sent: true } }; }
  if (action === "delete") { return { status: 200, data: { deleted: true } }; }
  return { status: 400, data: { error: "Unknown" } };
}

test("a new visitor sees the sign-up page, not the settings", function () {
  var page = openPage({ clientId: "123" });
  assert.equal(visible(page, "signed-out"), true);
  assert.equal(visible(page, "signed-in"), false);
  assert.equal(page.calls.length, 0);
});

test("the Discord link asks for the webhook permission and carries a state", function () {
  var page = openPage({ clientId: "999" });
  var url = page.window.buildAuthorizeUrl("abc123");
  assert.ok(url.indexOf("https://discord.com/oauth2/authorize?") === 0);
  assert.ok(url.indexOf("client_id=999") !== -1);
  assert.ok(url.indexOf("response_type=code") !== -1);
  assert.ok(url.indexOf("scope=identify%20webhook.incoming") !== -1);
  assert.ok(url.indexOf("redirect_uri=" + encodeURIComponent(SITE)) !== -1);
  assert.ok(url.indexOf("state=abc123") !== -1);
});

test("a site that isn't connected to Discord yet says so", function () {
  var page = openPage();
  page.document.getElementById("add-to-discord").click();
  assert.match(page.document.getElementById("message").textContent, /config\.js/);
});

test("coming back from Discord signs the person in", async function () {
  var page = openPage({ query: "?code=thecode&state=s1", state: "s1", answer: normalAnswers });
  await settle();
  assert.equal(page.calls.length, 1);
  assert.equal(page.calls[0].action, "login");
  assert.equal(page.calls[0].code, "thecode");
  assert.equal(page.calls[0].redirect_uri, SITE);
  assert.equal(visible(page, "signed-in"), true);
  assert.equal(page.document.getElementById("username").textContent, "Mehrub");
  assert.equal(page.window.localStorage.getItem("matchday_token").length, 64);
  assert.equal(page.window.location.search, "");
});

test("a sign-in with the wrong state is rejected before anything is sent", async function () {
  var page = openPage({ query: "?code=thecode&state=evil", state: "s1", answer: normalAnswers });
  await settle();
  assert.equal(page.calls.length, 0);
  assert.equal(visible(page, "signed-in"), false);
  assert.match(page.document.getElementById("message").textContent, /didn't match/);
});

test("a sign-in with no saved state is rejected", async function () {
  var page = openPage({ query: "?code=thecode&state=s1", answer: normalAnswers });
  await settle();
  assert.equal(page.calls.length, 0);
});

test("a sign-in from somewhere other than Discord is rejected", async function () {
  var page = openPage({ query: "?code=c&state=s1&iss=https%3A%2F%2Fevil.example", state: "s1", answer: normalAnswers });
  await settle();
  assert.equal(page.calls.length, 0);
  assert.match(page.document.getElementById("message").textContent, /didn't come from Discord/);
});

test("cancelling on Discord shows a friendly message", async function () {
  var page = openPage({ query: "?error=access_denied", answer: normalAnswers });
  await settle();
  assert.match(page.document.getElementById("message").textContent, /cancelled/);
  assert.equal(page.calls.length, 0);
});

test("a failed login shows the server's message", async function () {
  var page = openPage({ query: "?code=c&state=s1", state: "s1",
    answer: function () { return { status: 400, data: { error: "Discord didn't create a webhook." } }; } });
  await settle();
  assert.match(page.document.getElementById("message").textContent, /webhook/);
  assert.equal(visible(page, "signed-in"), false);
});

test("a returning visitor sees their saved players and clubs", async function () {
  var page = openPage({ token: "x".repeat(64), answer: normalAnswers });
  await settle();
  assert.equal(page.calls[0].action, "get");
  assert.equal(page.calls[0].token, "x".repeat(64));
  assert.equal(visible(page, "signed-in"), true);
  var chips = page.document.querySelectorAll("#players .chip");
  assert.equal(chips.length, 2);
  assert.match(chips[0].textContent, /Haaland/);
  assert.match(chips[0].textContent, /Man City/);
  var checked = [];
  page.document.querySelectorAll("#clubs input:checked").forEach(function (box) { checked.push(box.parentNode.textContent.trim()); });
  assert.deepEqual(checked.sort(), ["Barcelona", "Bayern Munich"]);
});

test("an expired token quietly signs the person out", async function () {
  var page = openPage({ token: "x".repeat(64), answer: function () { return { status: 401, data: { error: "Please sign in again." } }; } });
  await settle();
  assert.equal(visible(page, "signed-out"), true);
  assert.equal(page.window.localStorage.getItem("matchday_token"), null);
});

test("dashboard refresh shows stale data and renders errors as text", async function () {
  var page = openPage({ token: "owner", answer: function (action) {
    if (action === "get") return { status: 200, data: { admin: true, settings: {} } };
    return { status: 200, data: { alerts_today: 7, recent: [
      { created_at: "2020-01-01", run_id: "42", attempt: 1, detail: "<b>Error</b>",
        status: "failed", subscribers: 4, matches: 3, alerts: 1, pending: 2 }
    ] } };
  } });
  await settle();
  page.document.getElementById("admin-panel").open = true;
  await settle();
  assert.match(page.document.getElementById("health-label").textContent, /45 minutes/);
  assert.equal(page.document.querySelectorAll("#metrics dd")[1].textContent, "7");
  assert.equal(page.document.querySelector("#recent-checks b"), null);
  assert.match(page.document.querySelector("#recent-checks a").href, /runs\/42\/attempts\/1/);
});

test("opting in replaces old picks and preserves manual players", async function () {
  var page = openPage({ token: "x", answer: function (action, body) {
    if (action === "get") return { status: 200, data: { settings: {
      players: ["Old", "Manual"], manual_players: ["Manual"], sync_gameweek: 13, fpl_team_id: 123
    } } };
    return normalAnswers(action, body);
  } });
  await settle();
  page.document.getElementById("auto-sync").click();
  page.document.getElementById("import-button").click();
  await settle();
  assert.equal(page.calls.at(-1).settings.auto_sync, true);
  assert.deepEqual(page.calls.at(-1).settings.players, ["Haaland", "Doku", "Manual"]);
});

test("importing a squad fills the players and saves them", async function () {
  var page = openPage({ token: "x".repeat(64), answer: normalAnswers });
  await settle();
  page.document.getElementById("fpl-id").value = "123";
  page.document.getElementById("import-button").click();
  await settle();
  var actions = page.calls.map(function (call) { return call.action; });
  assert.deepEqual(actions, ["get", "import_fpl", "save"]);
  var saved = page.calls[2].settings;
  assert.deepEqual(saved.players, ["Haaland", "Doku", "Palmer"]);
  assert.deepEqual(saved.manual_players, ["Palmer"]);
  assert.equal(saved.sync_gameweek, 14);
  assert.deepEqual(saved.player_ids, { Haaland: 42, Doku: 43 });
  assert.equal(saved.auto_sync, false);
  assert.deepEqual(saved.player_clubs, { Haaland: "Man City", Doku: "Man City" });
  assert.equal(saved.fpl_team_id, 123);
  assert.match(page.document.getElementById("import-status").textContent, /imported and saved/);
});

test("a team ID that isn't a number is caught before asking the server", async function () {
  var page = openPage({ token: "x".repeat(64), answer: normalAnswers });
  await settle();
  page.document.getElementById("fpl-id").value = "abc";
  page.document.getElementById("import-button").click();
  await settle();
  assert.equal(page.calls.length, 1);
  assert.match(page.document.getElementById("import-status").textContent, /numbers/);
});

test("search builds a watchlist without an FPL import", async function () {
  var page = openPage({ token: "x".repeat(64), answer(action, body) {
    if (action === "players") return { status: 200, data: { players: [
      { name: "Doku", full: "Jérémy Doku", club: "Man City" },
      { name: "Saka", full: "Bukayo Saka", club: "Arsenal" }
    ] } };
    return normalAnswers(action, body);
  } });
  await settle();
  var doc = page.document;
  var input = doc.getElementById("player-input");
  for (var term of ["jeremy", "Arsenal", "saka"]) {
    input.value = term;
    input.dispatchEvent(new page.window.Event("input"));
    await tick();
    assert.equal(doc.querySelectorAll(".player-result").length, 1);
    doc.querySelector(".player-result").click();
    assert.equal(input.value, "");
  }
  doc.getElementById("save-button").click();
  await settle();
  var saved = page.calls.at(-1).settings;
  assert.deepEqual(saved.players, ["Haaland", "Palmer", "Doku", "Saka"]);
  assert.equal(saved.player_clubs.Saka, "Arsenal");
  assert.equal(saved.player_clubs.Doku, "Man City");
  assert.equal(page.calls.filter(c => c.action === "players").length, 1);
});

test("club search covers all ten leagues and saves fixture names once", async function () {
  var page = openPage({ token: "x".repeat(64), answer: normalAnswers });
  await settle();
  var doc = page.document;
  var input = doc.getElementById("club-input");
  function search(term) {
    input.value = term;
    input.dispatchEvent(new page.window.Event("input"));
    return Array.from(doc.querySelectorAll("#club-results button"));
  }
  var cases = [
    ["Man Utd", "Manchester United", "Premier League"],
    ["atletico", "Atlético Madrid", "La Liga"],
    ["BVB", "Borussia Dortmund", "Bundesliga"],
    ["Inter Milan", "Internazionale", "Serie A"],
    ["PSG", "Paris Saint-Germain", "Ligue 1"],
    ["Al-Nassr", "Al Nassr", "Saudi Pro League"],
    ["Miami", "Inter Miami CF", "MLS"],
    ["sporting lisbon", "Sporting CP", "Primeira Liga"],
    ["PSV", "PSV Eindhoven", "Eredivisie"],
    ["Fenerbahçe", "Fenerbahce", "Süper Lig"]
  ];
  assert.equal(search("MLS").length, 30);
  assert.equal(search("dutch").length, 18);
  assert.equal(search("not a real club").length, 0);
  for (var [term, name, league] of cases) {
    var button = search(term).find(b => b.firstChild.textContent === name);
    assert.equal(button.querySelector("small").textContent, league);
    button.click();
    assert.equal(input.value, "");
    assert.ok(search(term).find(b => b.firstChild.textContent === name).disabled);
  }
  doc.getElementById("save-button").click();
  await settle();
  assert.deepEqual(page.calls.at(-1).settings.clubs, SAVED.clubs.concat(cases.map(c => c[1])));
});

test("adding, removing and ticking things then saving sends the right lists", async function () {
  var page = openPage({ token: "x".repeat(64), answer: normalAnswers });
  await settle();
  var doc = page.document;
  doc.getElementById("player-input").value = "  Doku  ";
  doc.getElementById("player-add").click();
  doc.getElementById("player-input").value = "doku";
  doc.getElementById("player-add").click();
  doc.querySelector("#players .chip button").click();
  var arsenal = Array.from(doc.querySelectorAll("#clubs label")).find(function (l) { return l.textContent.trim() === "Arsenal"; });
  arsenal.querySelector("input").click();
  doc.getElementById("club-input").value = "Ajax";
  doc.getElementById("club-add").click();
  doc.getElementById("save-button").click();
  await settle();
  var saved = page.calls[page.calls.length - 1];
  assert.equal(saved.action, "save");
  assert.deepEqual(saved.settings.players, ["Palmer", "Doku"]);
  assert.deepEqual(saved.settings.clubs.sort(), ["Ajax Amsterdam", "Arsenal", "Barcelona", "Bayern Munich"]);
  assert.equal(saved.settings.player_clubs.Haaland, undefined);
  assert.match(doc.getElementById("save-status").textContent, /Saved: 2 players and 4 clubs/);
});

test("player names are shown as plain text, never as HTML", async function () {
  var page = openPage({ token: "x".repeat(64), answer: function (action) {
    if (action === "get") { return { status: 200, data: { username: "<b>x</b>", settings: { players: ["<img src=x onerror=alert(1)>"], clubs: [], player_clubs: {}, fpl_team_id: null }, active: true } }; }
    return { status: 200, data: {} };
  } });
  await settle();
  assert.equal(page.document.querySelectorAll("#players img").length, 0);
  assert.equal(page.document.querySelectorAll("#username b").length, 0);
  assert.match(page.document.querySelector("#players .chip").textContent, /<img/);
});

test("the test button asks the server to send a test alert", async function () {
  var page = openPage({ token: "x".repeat(64), answer: normalAnswers });
  await settle();
  page.document.getElementById("test-button").click();
  await settle();
  assert.equal(page.calls[page.calls.length - 1].action, "test");
  assert.match(page.document.getElementById("message").textContent, /Sent/);
});

test("deleting asks first, and only deletes when the person agrees", async function () {
  var declined = openPage({ token: "x".repeat(64), answer: normalAnswers, confirm: false });
  await settle();
  declined.document.getElementById("delete-button").click();
  await settle();
  assert.equal(declined.calls.length, 1);

  var agreed = openPage({ token: "x".repeat(64), answer: normalAnswers, confirm: true });
  await settle();
  agreed.document.getElementById("delete-button").click();
  await settle();
  assert.equal(agreed.calls[agreed.calls.length - 1].action, "delete");
  assert.equal(visible(agreed, "signed-out"), true);
  assert.equal(agreed.window.localStorage.getItem("matchday_token"), null);
});

test("a paused webhook is called out when the page opens", async function () {
  var page = openPage({ token: "x".repeat(64), answer: function (action) {
    return { status: 200, data: { username: "Mehrub", settings: SAVED, active: false } };
  } });
  await settle();
  assert.match(page.document.getElementById("message").textContent, /paused/);
});

test("demo mode shows sample data and never calls the server", async function () {
  var page = openPage({ query: "?demo=1", answer: normalAnswers });
  await slowSettle();
  assert.equal(page.window.localStorage.getItem("matchday_token"), null);
  assert.equal(page.calls.length, 0);
  assert.equal(visible(page, "signed-in"), true);
  assert.ok(page.document.querySelectorAll("#players .chip").length > 5);
  assert.match(page.document.getElementById("message").textContent, /Demo mode/);
  page.document.getElementById("save-button").click();
  await slowSettle();
  assert.equal(page.calls.length, 0);
  assert.match(page.document.getElementById("save-status").textContent, /Saved/);
});
