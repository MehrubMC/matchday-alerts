// @ts-nocheck
/*
  Matchday Alerts API (a Supabase Edge Function).

  The website talks to this one function. It does everything that needs a
  secret, so no secret ever reaches the browser:
    login       finish "Add to Discord" and create or update the person
    get         read a person's saved settings
    save        save a person's players and clubs
    import_fpl  look up an FPL team's 15 players (FPL blocks browsers, so
                it has to happen here)
    test        send a test message to the person's Discord channel
    delete      remove the person and their Discord webhook

  Every request is a POST with a JSON body like {"action": "get", "token": "..."}.
  The token is a random "edit token" made at login. Only its hash is stored.

  Secrets this needs (set with `supabase secrets set`):
    DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET, and optionally ALLOWED_ORIGIN.
  SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are provided automatically.
*/

var SUPABASE_URL = Deno.env.get("SUPABASE_URL");
var SERVICE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
var CLIENT_ID = Deno.env.get("DISCORD_CLIENT_ID");
var CLIENT_SECRET = Deno.env.get("DISCORD_CLIENT_SECRET");

// the website's address (like https://mehrubmc.github.io); "*" allows any site
var ALLOWED_ORIGIN = Deno.env.get("ALLOWED_ORIGIN") || "*";

var FPL_URL = "https://fantasy.premierleague.com/api";
var WEBHOOK_PREFIX = "https://discord.com/api/webhooks/";

// limits so nobody can stuff huge lists into the database
var MAX_PLAYERS = 40;
var MAX_CLUBS = 25;
var MAX_NAME_LENGTH = 40;
var MAX_BODY_LENGTH = 20000;

// the FPL player list is big, so remember it for ten minutes
var bootstrapCache = { at: 0, data: null };


function corsHeaders() {
  return {
    "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
    "Access-Control-Allow-Headers": "content-type",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Content-Type": "application/json"
  };
}

function reply(status, data) {
  return new Response(JSON.stringify(data), { status: status, headers: corsHeaders() });
}

function fail(status, message) {
  return reply(status, { error: message });
}

// A problem with a message that is safe to show the person.
function problem(status, message) {
  return { status: status, message: message };
}


// ---------- database (Supabase's REST API) ----------

async function db(method, path, body, prefer) {
  var headers = {
    "apikey": SERVICE_KEY,
    "Content-Type": "application/json"
  };
  // the older service_role key is a JWT and also goes in Authorization, but
  // the newer sb_secret_... keys must only be sent as the apikey
  if (SERVICE_KEY.indexOf("sb_") !== 0) {
    headers["Authorization"] = "Bearer " + SERVICE_KEY;
  }
  if (prefer) {
    headers["Prefer"] = prefer;
  }
  var response = await fetch(SUPABASE_URL + "/rest/v1/" + path, {
    method: method,
    headers: headers,
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  var text = await response.text();
  if (!response.ok) {
    console.error("Database error", method, path.split("?")[0], response.status);
    throw problem(500, "Database error. Please try again.");
  }
  if (text === "") {
    return [];
  }
  return JSON.parse(text);
}


// ---------- tokens ----------

function toHex(bytes) {
  return Array.from(bytes, function (byte) {
    return ("0" + byte.toString(16)).slice(-2);
  }).join("");
}

function randomToken() {
  var bytes = new Uint8Array(32);
  crypto.getRandomValues(bytes);
  return toHex(bytes);
}

async function sha256Hex(text) {
  var data = new TextEncoder().encode(text);
  var hash = await crypto.subtle.digest("SHA-256", data);
  return toHex(new Uint8Array(hash));
}

// Find the person who owns an edit token, or stop with a 401.
async function getSubscriber(token) {
  if (typeof token !== "string" || token.length < 20 || token.length > 200) {
    throw problem(401, "Please sign in again.");
  }
  var hash = await sha256Hex(token);
  var rows = await db("GET", "subscribers?edit_token_hash=eq." + hash + "&select=*&limit=1");
  if (rows.length === 0) {
    throw problem(401, "Please sign in again.");
  }
  return rows[0];
}


// ---------- cleaning up what the browser sends ----------

function cleanName(value) {
  if (typeof value !== "string") {
    return "";
  }
  return value.replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim().slice(0, MAX_NAME_LENGTH);
}

function cleanList(values, maxItems) {
  var result = [];
  var seen = {};
  if (!Array.isArray(values)) {
    return result;
  }
  for (var i = 0; i < values.length && result.length < maxItems; i++) {
    var name = cleanName(values[i]);
    var lower = name.toLowerCase();
    if (name === "" || lower === "__proto__" || lower === "constructor" || lower === "prototype") {
      continue;
    }
    if (seen[lower]) {
      continue;
    }
    seen[lower] = true;
    result.push(name);
  }
  return result;
}

function defaultSettings() {
  return { players: [], clubs: [], player_clubs: {}, fpl_team_id: null };
}

function cleanSettings(input) {
  if (!input || typeof input !== "object") {
    throw problem(400, "Your settings are missing.");
  }
  var players = cleanList(input.players, MAX_PLAYERS);
  var clubs = cleanList(input.clubs, MAX_CLUBS);

  // a club hint is only kept for a player who is still in the list
  var hints = {};
  var ids = {};
  var rawHints = {};
  if (input.player_clubs && typeof input.player_clubs === "object") {
    rawHints = input.player_clubs;
  }
  for (var i = 0; i < players.length; i++) {
    var id = input.player_ids?.[players[i]];
    if (Number.isSafeInteger(id) && id > 0) ids[players[i]] = id;
    var club = cleanName(rawHints[players[i]]);
    if (club !== "") {
      hints[players[i]] = club;
    }
  }

  var teamId = parseInt(input.fpl_team_id, 10);
  if (!(teamId > 0 && teamId < 100000000)) {
    teamId = null;
  }
  var settings = { players: players, clubs: clubs, player_ids: ids, player_clubs: hints, fpl_team_id: teamId };
  if (teamId && Array.isArray(input.manual_players) && Number.isInteger(input.sync_gameweek) &&
      input.sync_gameweek > 0 && input.sync_gameweek <= 38) {
    settings.manual_players = cleanList(input.manual_players, MAX_PLAYERS).filter(name => players.includes(name));
    settings.sync_gameweek = input.sync_gameweek;
    settings.auto_sync = input.auto_sync === true;
  }
  if (input.auto_sync === true && (!settings.auto_sync || settings.manual_players.length > 25)) {
    throw problem(400, "Import your FPL squad and keep at most 25 manual follows to sync.");
  }
  return settings;
}


// ---------- Discord ----------

// Remove a webhook from its Discord channel. Best effort: if it fails, the
// webhook just stays there, which does no harm.
async function deleteWebhook(url) {
  if (typeof url !== "string" || url.indexOf(WEBHOOK_PREFIX) !== 0) {
    return;
  }
  try {
    await fetch(url, { method: "DELETE" });
  } catch (error) {
    console.error("Could not delete a webhook", error);
  }
}

async function login(body) {
  var code = typeof body.code === "string" ? body.code : "";
  var redirectUri = typeof body.redirect_uri === "string" ? body.redirect_uri : "";
  if (code === "" || redirectUri === "") {
    throw problem(400, "Missing sign-in details. Please try again.");
  }

  // swap the one-time code for an access token (and the webhook Discord made)
  var form = new URLSearchParams();
  form.set("client_id", CLIENT_ID);
  form.set("client_secret", CLIENT_SECRET);
  form.set("grant_type", "authorization_code");
  form.set("code", code);
  form.set("redirect_uri", redirectUri);
  var tokenResponse = await fetch("https://discord.com/api/oauth2/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: form.toString()
  });
  var tokenData = await tokenResponse.json().catch(function () { return null; });
  if (!tokenResponse.ok || !tokenData) {
    throw problem(400, "Discord didn't accept the sign-in. Please try again.");
  }

  var webhook = tokenData.webhook;
  if (!webhook || !webhook.id || !webhook.token) {
    throw problem(400, "Discord didn't create a webhook. Pick a server and channel when it asks.");
  }
  var webhookUrl = webhook.url;
  if (typeof webhookUrl !== "string" || webhookUrl.indexOf(WEBHOOK_PREFIX) !== 0) {
    webhookUrl = WEBHOOK_PREFIX + webhook.id + "/" + webhook.token;
  }

  // who is this? (the identify permission)
  var userResponse = await fetch("https://discord.com/api/users/@me", {
    headers: { "Authorization": "Bearer " + tokenData.access_token }
  });
  var discordUser = await userResponse.json().catch(function () { return null; });
  if (!userResponse.ok || !discordUser || !discordUser.id) {
    throw problem(400, "Couldn't read your Discord account. Please try again.");
  }
  var username = cleanName(discordUser.global_name || discordUser.username || "");

  var token = randomToken();
  var hash = await sha256Hex(token);
  var now = new Date().toISOString();

  var existing = await db("GET", "subscribers?discord_user_id=eq." + encodeURIComponent(discordUser.id) + "&select=id,webhook_url,settings&limit=1");
  var settings = defaultSettings();
  if (existing.length > 0) {
    // signing in again: keep their settings, switch to the new channel
    var old = existing[0];
    await db("PATCH", "subscribers?id=eq." + old.id, {
      webhook_url: webhookUrl,
      discord_username: username,
      edit_token_hash: hash,
      active: true,
      updated_at: now
    }, "return=minimal");
    if (old.webhook_url !== webhookUrl) {
      await deleteWebhook(old.webhook_url);
    }
    if (old.settings) {
      settings = old.settings;
    }
  } else {
    await db("POST", "subscribers", {
      discord_user_id: discordUser.id,
      discord_username: username,
      webhook_url: webhookUrl,
      edit_token_hash: hash,
      settings: settings
    }, "return=minimal");
  }
  return reply(200, { token: token, username: username, settings: settings, admin: isOwner(discordUser.id) });
}


// ---------- FPL ----------

async function fplGet(path) {
  var response = await fetch(FPL_URL + path, {
    headers: { "User-Agent": "matchday-alerts-student-project" }
  });
  if (response.status === 404) {
    return null;
  }
  if (!response.ok) {
    throw problem(502, "The FPL site isn't answering right now. Try again in a minute.");
  }
  return await response.json();
}

async function getBootstrap() {
  var tenMinutes = 10 * 60 * 1000;
  if (bootstrapCache.data && Date.now() - bootstrapCache.at < tenMinutes) {
    return bootstrapCache.data;
  }
  var data = await fplGet("/bootstrap-static/");
  if (data === null) {
    throw problem(502, "The FPL site isn't answering right now. Try again in a minute.");
  }
  bootstrapCache = { at: Date.now(), data: data };
  return data;
}

async function listPlayers(body) {
  await getSubscriber(body.token);
  var boot = await getBootstrap();
  var clubs = new Map(boot.teams.map(team => [team.id, team.name]));
  return reply(200, {
    players: boot.elements.map(player => ({
      id: player.id, name: player.web_name,
      full: [player.first_name, player.second_name].filter(Boolean).join(" "),
      club: clubs.get(player.team) || ""
    }))
  });
}

async function importFpl(body) {
  await getSubscriber(body.token);
  var squad = await getPicks(body.team_id);
  if (squad.players.length !== 15 || new Set(squad.players.map(p => p.id)).size !== 15) {
    throw problem(502, "FPL returned an incomplete squad. Your saved players are unchanged. Try again later.");
  }
  var players = squad.players.map(function (player) {
    return { id: player.id, name: player.name, club: player.club };
  });
  return reply(200, { team_name: squad.team_name, gameweek: squad.gameweek, players: players });
}

async function getPicks(id) {
  var teamId = parseInt(id, 10);
  if (!(teamId > 0 && teamId < 100000000)) {
    throw problem(400, "Enter your FPL team ID (just the number).");
  }
  var entry = await fplGet("/entry/" + teamId + "/");
  if (entry === null) {
    throw problem(404, "There's no FPL team with that ID. Check the number.");
  }
  if (!entry.current_event) {
    throw problem(400, "That team has no picks yet. The season may not have started.");
  }
  var picks = await fplGet("/entry/" + teamId + "/event/" + entry.current_event + "/picks/");
  if (picks === null || !Array.isArray(picks.picks)) {
    throw problem(404, "Couldn't read that team's squad.");
  }

  var boot = await getBootstrap();
  var teamNames = {};
  for (var t = 0; t < boot.teams.length; t++) {
    teamNames[boot.teams[t].id] = boot.teams[t].name;
  }
  var elements = {};
  for (var e = 0; e < boot.elements.length; e++) {
    elements[boot.elements[e].id] = boot.elements[e];
  }

  var players = [];
  for (var p = 0; p < picks.picks.length; p++) {
    var element = elements[picks.picks[p].element];
    if (element) {
      players.push(squadRow(element, teamNames[element.team]));
    }
  }
  return { team_name: entry.name, gameweek: entry.current_event, players: players };
}

function squadRow(player, club) {
  var labels = { a: "Available", d: "Doubtful", i: "Injured", s: "Suspended", u: "Unavailable", n: "Unavailable" };
  var order = { i: 0, s: 0, u: 0, n: 0, d: 1, a: 2 };
  return {
    id: player.id, name: player.web_name, club: club || "", status: labels[player.status] || "Unknown",
    order: order[player.status] ?? 2, chance: player.chance_of_playing_next_round ?? null,
    news: player.news || ""
  };
}

function squadName(value) {
  return value.trim().toLowerCase().replace(/ß/g, "ss").normalize("NFKD").replace(/\p{M}/gu, "");
}

// Match the pipeline's surname and club hints, including hyphenated names.
function matchesWatch(player, surname, club, hint) {
  var words = squadName(player.web_name).split(" ");
  if (!words.some(word => word === surname || word.split("-").includes(surname))) { return false; }
  if (!hint) { return true; }
  var aliases = { "man city": "manchester city", "man utd": "manchester united",
    "spurs": "tottenham", "nott'm forest": "nottingham forest" };
  var team = squadName(club || "");
  var wanted = squadName(hint);
  if (team === wanted) { return true; }
  team = aliases[team] || team;
  return team && (team.includes(wanted) || wanted.includes(team));
}

async function watchlistSquad() {
  var response = await fetch("https://raw.githubusercontent.com/MehrubMC/matchday-alerts/main/watchlist.json");
  var list = response.ok ? await response.json().catch(() => null) : null;
  if (!Array.isArray(list?.players)) { throw problem(502, "Could not read watchlist.json from main."); }
  var boot = await getBootstrap();
  var clubs = new Map(boot.teams.map(team => [team.id, team.name]));
  var rows = [];
  var skipped = [];
  for (var name of list.players) {
    var surname = squadName(name).split(" ").pop();
    var hint = list.player_clubs?.[name];
    var id = list.player_ids?.[name];
    var matches = boot.elements.filter(player => id ? player.id === id : matchesWatch(player, surname, clubs.get(player.team), hint));
    if (matches.length === 1) {
      rows.push(squadRow(matches[0], clubs.get(matches[0].team)));
    } else {
      skipped.push(name);
    }
  }
  return { players: rows, skipped: skipped };
}

// ---------- the other actions ----------

function isOwner(id) {
  var owner = Deno.env.get("ADMIN_DISCORD_ID");
  return Boolean(owner && owner === id);
}

async function dashboard() {
  var midnight = new Date().toISOString().slice(0, 10) + "T00:00:00Z";
  var recent = await db("GET", "pipeline_runs?select=run_id,attempt,created_at,status,detail,subscribers,alerts,matches,pending&order=created_at.desc&limit=8");
  var today = await db("GET", "pipeline_runs?select=alerts&created_at=gte." + midnight + "&limit=1000");
  var success = await db("GET", "pipeline_runs?select=created_at&status=eq.ok&order=created_at.desc&limit=1");
  var sent = 0;
  for (var row of today) { sent += row.alerts; }
  return reply(200, { recent: recent, alerts_today: sent, last_success: success[0]?.created_at || null });
}

async function runCommand(body) {
  var subscriber = await getSubscriber(body.token);
  if (!isOwner(subscriber.discord_user_id)) {
    return fail(403, "Only the site owner can run commands.");
  }

  if (body.command === "dashboard") { return await dashboard(); }
  if (body.command === "squad" || body.command === "my-squad") {
    var squad;
    if (body.command === "my-squad") {
      var id = subscriber.settings.fpl_team_id;
      if (!id) { return fail(400, "Import your FPL squad below first."); }
      squad = await getPicks(id);
    } else {
      squad = await watchlistSquad();
    }
    squad.players.sort((a, b) => a.order - b.order || a.name.localeCompare(b.name));
    return reply(200, squad);
  }

  // Never forward arbitrary command lines from the browser.
  var flags;
  switch (body.command) {
    case "run": flags = ""; break;
    case "force": flags = "--force --admin-only"; break;
    case "demo": flags = "--demo"; break;
    case "demo-deadline": flags = "--demo-deadline"; break;
    case "test-alert": flags = "--test-alert"; break;
    case "subscribers": flags = "--subscribers"; break;
    case "replay":
      var date = body.date;
      if (typeof date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
          date.startsWith("0000") || !Number.isFinite(Date.parse(date)) ||
          new Date(date).toISOString().slice(0, 10) !== date) {
        return fail(400, "Choose a valid replay date.");
      }
      flags = "--force --admin-only --date " + date;
      break;
    default: return fail(400, "Unknown command.");
  }

  if (body.command === "force" || body.command === "replay") {
    if (!subscriber.active || !subscriber.webhook_url) {
      return fail(400, "Reconnect your Discord channel first.");
    }
    if (!subscriber.settings.players?.length && !subscriber.settings.clubs?.length) {
      return fail(400, "Save players or clubs to your watchlist first.");
    }
  }
  var key = Deno.env.get("ADMIN_GITHUB_TOKEN");
  if (!key) { return fail(503, "Set ADMIN_GITHUB_TOKEN in Supabase first."); }
  var url = "https://api.github.com/repos/MehrubMC/matchday-alerts/actions/workflows/matchday-alerts.yml/dispatches";
  var response = await fetch(url, {
    method: "POST",
    headers: {
      "Authorization": "Bearer " + key,
      "Accept": "application/vnd.github+json",
      "Content-Type": "application/json",
      "User-Agent": "matchday-alerts",
      "X-GitHub-Api-Version": "2026-03-10"
    },
    body: JSON.stringify({ ref: "main", inputs: { flags: flags } })
  });
  if (!response.ok) { return fail(502, "GitHub rejected the run. Check the workflow and token permissions."); }
  var run = await response.json().catch(function () { return {}; });
  return reply(202, { runId: run.workflow_run_id });
}

async function getSettings(body) {
  var subscriber = await getSubscriber(body.token);
  return reply(200, {
    username: subscriber.discord_username,
    admin: isOwner(subscriber.discord_user_id),
    settings: subscriber.settings,
    active: subscriber.active
  });
}

async function saveSettings(body) {
  var subscriber = await getSubscriber(body.token);
  var settings = cleanSettings(body.settings);
  await db("PATCH", "subscribers?id=eq." + subscriber.id, {
    settings: settings,
    updated_at: new Date().toISOString()
  }, "return=minimal");
  return reply(200, { settings: settings });
}

async function sendTest(body) {
  var subscriber = await getSubscriber(body.token);
  var response = await fetch(subscriber.webhook_url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content: "Test alert from Matchday Alerts. You're all set! Lineups and injury news for your players will show up in this channel." })
  });
  if (response.status === 404 || response.status === 401) {
    await db("PATCH", "subscribers?id=eq." + subscriber.id, { active: false }, "return=minimal");
    throw problem(410, "That Discord webhook doesn't exist any more. Click Add to Discord again.");
  }
  if (!response.ok) {
    throw problem(502, "Discord didn't accept the test message. Try again in a minute.");
  }
  return reply(200, { sent: true });
}

async function deleteAccount(body) {
  var subscriber = await getSubscriber(body.token);
  await db("DELETE", "subscribers?id=eq." + subscriber.id, undefined, "return=minimal");
  await deleteWebhook(subscriber.webhook_url);
  return reply(200, { deleted: true });
}


// ---------- the entry point ----------

async function handler(request) {
  if (request.method === "OPTIONS") {
    return new Response(null, { status: 204, headers: corsHeaders() });
  }
  if (request.method !== "POST") {
    return fail(405, "Use POST.");
  }
  if (!SUPABASE_URL || !SERVICE_KEY || !CLIENT_ID || !CLIENT_SECRET) {
    console.error("The function's secrets are not all set.");
    return fail(500, "The server isn't set up yet.");
  }

  var text = await request.text();
  if (text.length > MAX_BODY_LENGTH) {
    return fail(413, "That request is too big.");
  }
  var body;
  try {
    body = JSON.parse(text);
  } catch (error) {
    return fail(400, "That request wasn't understood.");
  }
  if (!body || typeof body !== "object") {
    return fail(400, "That request wasn't understood.");
  }

  try {
    if (body.action === "login") { return await login(body); }
    if (body.action === "get") { return await getSettings(body); }
    if (body.action === "admin") { return await runCommand(body); }
    if (body.action === "save") { return await saveSettings(body); }
    if (body.action === "players") { return await listPlayers(body); }
    if (body.action === "import_fpl") { return await importFpl(body); }
    if (body.action === "test") { return await sendTest(body); }
    if (body.action === "delete") { return await deleteAccount(body); }
    return fail(400, "Unknown action.");
  } catch (error) {
    if (error && error.status && error.message) {
      return fail(error.status, error.message);
    }
    console.error("Unexpected error", error);
    return fail(500, "Something went wrong on the server.");
  }
}

Deno.serve(handler);
