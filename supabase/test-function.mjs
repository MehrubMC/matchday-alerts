// Tests for the Supabase function, run with:  node --test supabase/test-function.mjs
// They use a fake database, fake Discord and fake FPL, so no accounts or
// internet are needed. Node stands in for Deno here.

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

var here = path.dirname(fileURLToPath(import.meta.url));

var ENV = {
  SUPABASE_URL: "https://x.supabase.co",
  SUPABASE_SERVICE_ROLE_KEY: "service-key",
  DISCORD_CLIENT_ID: "client-id",
  DISCORD_CLIENT_SECRET: "client-secret"
};

// ---- a pretend Deno, so the function can be loaded ----
var serverHandler = null;
globalThis.Deno = {
  env: { get: function (name) { return ENV[name]; } },
  serve: function (handler) { serverHandler = handler; }
};

// ---- the fake outside world ----
var world;
function resetWorld() {
  world = {
    subscribers: [],
    nextId: 1,
    webhookPosts: [],
    webhookDeletes: [],
    webhookStatus: 204,
    discordWebhook: { id: "111", token: "tok", url: "https://discord.com/api/webhooks/111/tok" },
    discordUser: { id: "u1", username: "mehrub", global_name: "Mehrub" },
    tokenStatus: 200,
    fplEntry: { name: "My Team", current_event: 14 },
    fplPicks: [{ element: 1 }, { element: 2 }, { element: 3 }]
  };
}

function matchesFilters(row, params) {
  var ok = true;
  params.forEach(function (value, key) {
    if (key === "select" || key === "limit") { return; }
    if (value.indexOf("eq.") === 0) {
      if (String(row[key]) !== value.slice(3)) { ok = false; }
    }
  });
  return ok;
}

globalThis.fetch = async function (input, init) {
  var url = typeof input === "string" ? input : input.url;
  init = init || {};
  var method = init.method || "GET";
  var json = function (data, status) {
    return new Response(JSON.stringify(data), { status: status || 200, headers: { "Content-Type": "application/json" } });
  };

  if (url.indexOf("https://x.supabase.co/rest/v1/subscribers") === 0) {
    var parsed = new URL(url);
    var params = parsed.searchParams;
    if (method === "GET") {
      var rows = world.subscribers.filter(function (row) { return matchesFilters(row, params); });
      return json(rows);
    }
    if (method === "POST") {
      var row = JSON.parse(init.body);
      row.id = "id-" + world.nextId++;
      row.active = true;
      world.subscribers.push(row);
      return new Response("", { status: 201 });
    }
    if (method === "PATCH") {
      var patch = JSON.parse(init.body);
      world.subscribers.forEach(function (row) {
        if (matchesFilters(row, params)) { Object.assign(row, patch); }
      });
      return new Response(null, { status: 204 });
    }
    if (method === "DELETE") {
      world.subscribers = world.subscribers.filter(function (row) { return !matchesFilters(row, params); });
      return new Response(null, { status: 204 });
    }
  }

  if (url.startsWith("https://x.supabase.co/rest/v1/pipeline_runs?")) {
    var query = new URL(url).searchParams;
    if (query.has("status")) return json([{ created_at: "2026-12-15T10:00:00Z" }]);
    if (query.has("created_at")) return json([{ alerts: 2 }, { alerts: 4 }]);
    return json([{ run_id: "100", status: "failed", detail: "Could not load subscribers" }]);
  }
  if (url === "https://discord.com/api/oauth2/token") {
    if (world.tokenStatus !== 200) { return json({ error: "invalid_grant" }, world.tokenStatus); }
    var data = { access_token: "access", token_type: "Bearer", scope: "identify webhook.incoming" };
    if (world.discordWebhook) { data.webhook = world.discordWebhook; }
    return json(data);
  }
  if (url === "https://discord.com/api/users/@me") { return json(world.discordUser); }

  if (url.indexOf("https://discord.com/api/webhooks/") === 0) {
    if (method === "DELETE") { world.webhookDeletes.push(url); return new Response(null, { status: 204 }); }
    world.webhookPosts.push({ url: url, body: JSON.parse(init.body) });
    return new Response(world.webhookStatus === 204 ? null : "nope", { status: world.webhookStatus });
  }

  if (url === "https://fantasy.premierleague.com/api/bootstrap-static/") {
    return json({
      teams: [{ id: 10, name: "Man City" }, { id: 20, name: "Chelsea" }],
      elements: [
        { id: 1, web_name: "Haaland", first_name: "Erling", second_name: "Haaland", team: 10 },
        { id: 2, web_name: "Palmer", team: 20, status: "i", chance_of_playing_next_round: 0, news: "Knee" },
        { id: 3, web_name: "Doku", team: 10 },
        ...Array.from({ length: 12 }, (_, i) => ({ id: i + 4, web_name: "Player " + (i + 4), team: 20 }))
      ]
    });
  }
  if (url === "https://raw.githubusercontent.com/MehrubMC/matchday-alerts/main/watchlist.json") {
    return json({ players: ["Haaland", "Palmer", "Missing"], player_clubs: { Palmer: "Chelsea" } });
  }
  if (url === "https://fantasy.premierleague.com/api/entry/123/") {
    return world.fplEntry === null ? json({ detail: "no" }, 404) : json(world.fplEntry);
  }
  if (url === "https://fantasy.premierleague.com/api/entry/123/event/14/picks/") {
    return json({ picks: world.fplPicks });
  }
  if (url === "https://api.github.com/repos/MehrubMC/matchday-alerts/actions/workflows/matchday-alerts.yml/dispatches") {
    world.dispatch = JSON.parse(init.body);
    return json({ workflow_run_id: 123 });
  }
  throw new Error("The test didn't expect a request to " + url);
};

// ---- load the function once ----
var copy = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "fn-")), "index.mjs");
fs.copyFileSync(path.join(here, "functions", "api", "index.ts"), copy);
await import(pathToFileURL(copy).href);

async function call(body, method) {
  var request = new Request("https://x.supabase.co/functions/v1/api", {
    method: method || "POST",
    body: method === "GET" || method === "OPTIONS" ? undefined : (typeof body === "string" ? body : JSON.stringify(body))
  });
  var response = await serverHandler(request);
  var text = await response.text();
  return { status: response.status, data: text === "" ? null : JSON.parse(text), headers: response.headers };
}

async function signIn() {
  var result = await call({ action: "login", code: "abc", redirect_uri: "https://site/" });
  return result.data.token;
}

test("dashboard restricts metrics to the owner and totals deliveries", async function () {
  resetWorld();
  var request = { action: "admin", command: "dashboard", token: await signIn() };
  assert.equal((await call(request)).status, 403);
  try {
    ENV.ADMIN_DISCORD_ID = "u1";
    var data = (await call(request)).data;
    assert.equal(data.alerts_today, 6);
    assert.equal(data.recent[0].status, "failed");
    assert.equal(data.last_success, "2026-12-15T10:00:00Z");
    assert.equal(world.dispatch, undefined);
  } finally {
    delete ENV.ADMIN_DISCORD_ID;
  }
});

test("automatic sync requires an import and keeps only followed manual players", async function () {
  resetWorld();
  var request = { action: "save", token: await signIn(), settings: { auto_sync: true } };
  assert.equal((await call(request)).status, 400);
  Object.assign(request.settings, { sync_gameweek: 12, fpl_team_id: 123,
    players: ["A", "B"], manual_players: ["A", "Missing"] });
  var result = await call(request);
  assert.equal(result.data.settings.auto_sync, true);
  assert.deepEqual(result.data.settings.manual_players, ["A"]);
});

test("owner squad views use FPL without dispatching workflows", async function () {
  resetWorld();
  var token = await signIn();
  var request = { action: "admin", command: "squad", token: token };
  assert.equal((await call(request)).status, 403);
  try {
    ENV.ADMIN_DISCORD_ID = "u1";
    var result = await call(request);
    assert.deepEqual(result.data.skipped, ["Missing"]);
    assert.equal(result.data.players[0].name, "Palmer");
    assert.equal(result.data.players[0].chance, 0);
    assert.equal(result.data.players[1].chance, null);
    request.command = "my-squad";
    assert.equal((await call(request)).status, 400);
    world.subscribers[0].settings.fpl_team_id = 123;
    var picks = await call(request);
    assert.equal(picks.data.gameweek, 14);
    assert.equal(picks.data.players.length, 3);
    assert.equal(world.dispatch, undefined);
  } finally {
    delete ENV.ADMIN_DISCORD_ID;
  }
});

test("admin requires the configured owner and a valid command", async function () {
  resetWorld();
  var token = await signIn();
  var request = { action: "admin", command: "run", token: token, admin: true };
  try {
    ENV.ADMIN_GITHUB_TOKEN = "fake";
    assert.equal((await call(request)).status, 403);
    ENV.ADMIN_DISCORD_ID = "another";
    assert.equal((await call(request)).status, 403);
    ENV.ADMIN_DISCORD_ID = "u1";
    assert.equal((await call({ action: "get", token: token })).data.admin, true);
    request.command = "--demo; echo";
    assert.equal((await call(request)).status, 400);
    request.command = "replay";
    request.date = "2026-02-30";
    assert.equal((await call(request)).status, 400);
    assert.equal(world.dispatch, undefined);
    request.date = "2026-11-08";
    assert.equal((await call(request)).status, 400);
    world.subscribers[0].settings.players = ["Haaland"];
    assert.equal((await call(request)).data.runId, 123);
    assert.deepEqual(world.dispatch, { ref: "main", inputs: { flags: "--force --admin-only --date 2026-11-08" } });
    request.command = "force";
    assert.equal((await call(request)).status, 202);
    assert.equal(world.dispatch.inputs.flags, "--force --admin-only");
  } finally {
    delete ENV.ADMIN_DISCORD_ID;
    delete ENV.ADMIN_GITHUB_TOKEN;
  }
});

test("login creates a person and returns a token and empty settings", async function () {
  resetWorld();
  var result = await call({ action: "login", code: "abc", redirect_uri: "https://site/" });
  assert.equal(result.status, 200);
  assert.equal(result.data.username, "Mehrub");
  assert.equal(result.data.token.length, 64);
  assert.deepEqual(result.data.settings.players, []);
  assert.equal(world.subscribers.length, 1);
  assert.equal(world.subscribers[0].webhook_url, "https://discord.com/api/webhooks/111/tok");
});

test("only a hash of the token is stored, never the token", async function () {
  resetWorld();
  var token = await signIn();
  var stored = JSON.stringify(world.subscribers[0]);
  assert.equal(stored.indexOf(token), -1);
  assert.equal(world.subscribers[0].edit_token_hash.length, 64);
});

test("signing in again keeps settings, swaps the webhook and removes the old one", async function () {
  resetWorld();
  var first = await signIn();
  await call({ action: "save", token: first, settings: { players: ["Haaland"], clubs: ["Barcelona"] } });
  world.discordWebhook = { id: "222", token: "new", url: "https://discord.com/api/webhooks/222/new" };
  var second = await signIn();
  assert.equal(world.subscribers.length, 1);
  assert.deepEqual(world.subscribers[0].settings.players, ["Haaland"]);
  assert.equal(world.subscribers[0].webhook_url, "https://discord.com/api/webhooks/222/new");
  assert.deepEqual(world.webhookDeletes, ["https://discord.com/api/webhooks/111/tok"]);
  var oldToken = await call({ action: "get", token: first });
  assert.equal(oldToken.status, 401);
  var newToken = await call({ action: "get", token: second });
  assert.equal(newToken.status, 200);
});

test("login fails clearly when Discord makes no webhook", async function () {
  resetWorld();
  world.discordWebhook = null;
  var result = await call({ action: "login", code: "abc", redirect_uri: "https://site/" });
  assert.equal(result.status, 400);
  assert.match(result.data.error, /webhook/);
  assert.equal(world.subscribers.length, 0);
});

test("login fails when Discord rejects the code", async function () {
  resetWorld();
  world.tokenStatus = 400;
  var result = await call({ action: "login", code: "bad", redirect_uri: "https://site/" });
  assert.equal(result.status, 400);
});

test("login needs a code and a redirect address", async function () {
  resetWorld();
  var result = await call({ action: "login" });
  assert.equal(result.status, 400);
});

test("get returns the saved settings and rejects a wrong token", async function () {
  resetWorld();
  var token = await signIn();
  var good = await call({ action: "get", token: token });
  assert.equal(good.status, 200);
  assert.equal(good.data.username, "Mehrub");
  var bad = await call({ action: "get", token: "x".repeat(64) });
  assert.equal(bad.status, 401);
  var missing = await call({ action: "get" });
  assert.equal(missing.status, 401);
});

test("save cleans up the lists", async function () {
  resetWorld();
  var token = await signIn();
  var many = [];
  for (var i = 0; i < 60; i++) { many.push("Player " + i); }
  var result = await call({
    action: "save", token: token,
    settings: {
      players: ["  Haaland ", "haaland", "", "Palmer", "__proto__", 7].concat(many),
      clubs: ["Barcelona", "barcelona", "Liverpool"],
      player_clubs: { Haaland: "Man City", Palmer: "Chelsea", Ghost: "Nowhere" },
      fpl_team_id: "123"
    }
  });
  assert.equal(result.status, 200);
  var settings = result.data.settings;
  assert.equal(settings.players.length, 40);
  assert.deepEqual(settings.players.slice(0, 2), ["Haaland", "Palmer"]);
  assert.deepEqual(settings.clubs, ["Barcelona", "Liverpool"]);
  assert.deepEqual(settings.player_clubs, { Haaland: "Man City", Palmer: "Chelsea" });
  assert.equal(settings.fpl_team_id, 123);
  assert.deepEqual(world.subscribers[0].settings, settings);
});

test("save rejects missing settings and a bad team id becomes null", async function () {
  resetWorld();
  var token = await signIn();
  var none = await call({ action: "save", token: token });
  assert.equal(none.status, 400);
  var odd = await call({ action: "save", token: token, settings: { players: [], clubs: [], fpl_team_id: "abc" } });
  assert.equal(odd.data.settings.fpl_team_id, null);
});

test("signed-in users can search all players without a team ID", async function () {
  resetWorld();
  assert.equal((await call({ action: "players" })).status, 401);
  var result = await call({ action: "players", token: await signIn() });
  assert.equal(result.status, 200);
  assert.equal(result.data.players.length, 15);
  assert.deepEqual(result.data.players[0], { id: 1, name: "Haaland", full: "Erling Haaland", club: "Man City" });
});

test("importing an incomplete FPL squad fails", async function () {
  resetWorld();
  var token = await signIn();
  var result = await call({ action: "import_fpl", token: token, team_id: "123" });
  assert.equal(result.status, 502);
  assert.match(result.data.error, /incomplete squad/);
});

test("importing an FPL team returns the players with their clubs", async function () {
  resetWorld();
  var token = await signIn();
  world.fplPicks = Array.from({ length: 15 }, (_, i) => ({ element: i + 1 }));
  var result = await call({ action: "import_fpl", token: token, team_id: "123" });
  assert.equal(result.status, 200);
  assert.equal(result.data.team_name, "My Team");
  assert.equal(result.data.gameweek, 14);
  assert.deepEqual(result.data.players, [
    { id: 1, name: "Haaland", club: "Man City" },
    { id: 2, name: "Palmer", club: "Chelsea" },
    { id: 3, name: "Doku", club: "Man City" },
    ...Array.from({ length: 12 }, (_, i) => ({ id: i + 4, name: "Player " + (i + 4), club: "Chelsea" }))
  ]);
});

test("importing needs a sign-in, a sensible id, and an existing team", async function () {
  resetWorld();
  var token = await signIn();
  var anonymous = await call({ action: "import_fpl", team_id: "123" });
  assert.equal(anonymous.status, 401);
  var silly = await call({ action: "import_fpl", token: token, team_id: "abc" });
  assert.equal(silly.status, 400);
  world.fplEntry = null;
  var missing = await call({ action: "import_fpl", token: token, team_id: "123" });
  assert.equal(missing.status, 404);
});

test("a team with no gameweek yet gives a helpful message", async function () {
  resetWorld();
  var token = await signIn();
  world.fplEntry = { name: "New", current_event: null };
  var result = await call({ action: "import_fpl", token: token, team_id: "123" });
  assert.equal(result.status, 400);
  assert.match(result.data.error, /no picks/);
});

test("the test action posts to the person's own webhook", async function () {
  resetWorld();
  var token = await signIn();
  var result = await call({ action: "test", token: token });
  assert.equal(result.status, 200);
  assert.equal(world.webhookPosts.length, 1);
  assert.equal(world.webhookPosts[0].url, "https://discord.com/api/webhooks/111/tok");
  assert.match(world.webhookPosts[0].body.content, /Test alert/);
});

test("a deleted webhook pauses the person and asks them to sign in again", async function () {
  resetWorld();
  var token = await signIn();
  world.webhookStatus = 404;
  var result = await call({ action: "test", token: token });
  assert.equal(result.status, 410);
  assert.equal(world.subscribers[0].active, false);
});

test("deleting removes the person and their webhook", async function () {
  resetWorld();
  var token = await signIn();
  var result = await call({ action: "delete", token: token });
  assert.equal(result.status, 200);
  assert.equal(world.subscribers.length, 0);
  assert.deepEqual(world.webhookDeletes, ["https://discord.com/api/webhooks/111/tok"]);
  var again = await call({ action: "get", token: token });
  assert.equal(again.status, 401);
});

test("the webhook url is rebuilt if Discord doesn't send one", async function () {
  resetWorld();
  world.discordWebhook = { id: "333", token: "abc" };
  await signIn();
  assert.equal(world.subscribers[0].webhook_url, "https://discord.com/api/webhooks/333/abc");
});

test("preflight, wrong method, bad json and huge bodies are handled", async function () {
  resetWorld();
  var options = await call(null, "OPTIONS");
  assert.equal(options.status, 204);
  assert.equal(options.headers.get("access-control-allow-origin"), "*");
  var wrong = await call(null, "GET");
  assert.equal(wrong.status, 405);
  var broken = await call("not json");
  assert.equal(broken.status, 400);
  var huge = await call("x".repeat(25000));
  assert.equal(huge.status, 413);
  var unknown = await call({ action: "nope" });
  assert.equal(unknown.status, 400);
});
