// Matchday Alerts website. Plain JavaScript, no build step.
//
// The flow:
//   1. "Add to Discord" sends the person to Discord to pick a server and channel.
//   2. Discord sends them back here with a one-time ?code=... in the address.
//   3. We give that code to the Supabase function, which finishes the sign-in
//      and hands back a private "edit token". We keep it in this browser.
//   4. Every later request (import squad, save, test) sends that token.
// Nothing secret ever lives in this file.

var TOKEN_KEY = "matchday_token";
var STATE_KEY = "matchday_state";

// the person's settings while they edit them
var settings = { players: [], clubs: [], player_clubs: {}, fpl_team_id: null };

var CLUB_GROUPS = [
  {
    title: "Premier League",
    clubs: ["Arsenal", "Aston Villa", "Bournemouth", "Brentford", "Brighton",
      "Chelsea", "Coventry City", "Crystal Palace", "Everton", "Fulham",
      "Hull City", "Ipswich Town", "Leeds United", "Liverpool",
      "Manchester City", "Manchester United", "Newcastle United",
      "Nottingham Forest", "Sunderland", "Tottenham Hotspur"]
  },
  {
    title: "Europe",
    clubs: ["Barcelona", "Real Madrid", "Atletico Madrid", "Bayern Munich",
      "Borussia Dortmund", "Paris Saint-Germain", "Inter Milan", "AC Milan",
      "Juventus", "Napoli"]
  }
];

var DEMO_SETTINGS = {
  players: ["Raya", "Gabriel", "Calafiori", "Doku", "Rogers", "Gibbs-White",
    "Palmer", "Haaland", "Isak", "Dubravka"],
  clubs: ["Barcelona"],
  player_clubs: { Haaland: "Man City", Doku: "Man City", Palmer: "Chelsea" },
  fpl_team_id: 123456
};


// ---------- small helpers ----------

function $(id) {
  return document.getElementById(id);
}

function makeElement(tag, className, text) {
  var element = document.createElement(tag);
  if (className) {
    element.className = className;
  }
  if (text !== undefined) {
    element.textContent = text;
  }
  return element;
}

function clearElement(element) {
  while (element.firstChild) {
    element.removeChild(element.firstChild);
  }
}

function parseQuery(search) {
  var result = {};
  var text = search.charAt(0) === "?" ? search.slice(1) : search;
  if (text === "") {
    return result;
  }
  var pairs = text.split("&");
  for (var i = 0; i < pairs.length; i++) {
    var parts = pairs[i].split("=");
    var key = decodeURIComponent(parts[0]);
    var value = parts.length > 1 ? decodeURIComponent(parts.slice(1).join("=").replace(/\+/g, " ")) : "";
    result[key] = value;
  }
  return result;
}

function randomString() {
  var bytes = new Uint8Array(16);
  window.crypto.getRandomValues(bytes);
  var text = "";
  for (var i = 0; i < bytes.length; i++) {
    text = text + ("0" + bytes[i].toString(16)).slice(-2);
  }
  return text;
}

function redirectUri() {
  if (CONFIG.REDIRECT_URI) {
    return CONFIG.REDIRECT_URI;
  }
  return window.location.origin + window.location.pathname;
}

function storageGet(key, where) {
  try {
    return where.getItem(key);
  } catch (error) {
    return null;
  }
}

function storageSet(key, value, where) {
  try {
    where.setItem(key, value);
  } catch (error) {
    // private browsing can block storage; the person just signs in again later
  }
}

function storageRemove(key, where) {
  try {
    where.removeItem(key);
  } catch (error) {
    // nothing to do
  }
}

function showMessage(text, kind) {
  var box = $("message");
  box.textContent = text;
  box.className = "message" + (kind ? " " + kind : "");
  box.hidden = false;
}

function hideMessage() {
  $("message").hidden = true;
}

function setText(id, text) {
  $(id).textContent = text;
}

function showSignedIn(isSignedIn) {
  $("signed-in").hidden = !isSignedIn;
  $("signed-out").hidden = isSignedIn;
}


// ---------- talking to the Supabase function ----------

var isDemo = false;

function demoApi(action, extra) {
  var answers = {
    login: { token: "demo", username: "Demo", settings: DEMO_SETTINGS },
    get: { username: "Demo", settings: DEMO_SETTINGS, active: true },
    save: { settings: extra.settings },
    test: { sent: true },
    delete: { deleted: true },
    import_fpl: {
      team_name: "Demo FC",
      gameweek: 14,
      players: [
        { name: "Raya", club: "Arsenal" }, { name: "Gabriel", club: "Arsenal" },
        { name: "Calafiori", club: "Arsenal" }, { name: "Doku", club: "Man City" },
        { name: "Palmer", club: "Chelsea" }, { name: "Haaland", club: "Man City" },
        { name: "Isak", club: "Liverpool" }
      ]
    }
  };
  return new Promise(function (resolve) {
    window.setTimeout(function () {
      resolve(answers[action]);
    }, 250);
  });
}

function api(action, extra) {
  if (isDemo) {
    return demoApi(action, extra || {});
  }
  var body = { action: action };
  var token = storageGet(TOKEN_KEY, window.localStorage);
  if (token) {
    body.token = token;
  }
  for (var key in extra) {
    if (Object.prototype.hasOwnProperty.call(extra, key)) {
      body[key] = extra[key];
    }
  }
  return fetch(CONFIG.API_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  }).then(function (response) {
    return response.json().then(function (data) {
      if (!response.ok || data.error) {
        var problem = new Error(data.error || "Something went wrong. Please try again.");
        problem.status = response.status;
        throw problem;
      }
      return data;
    });
  });
}


// ---------- signing in ----------

function buildAuthorizeUrl(stateValue) {
  return "https://discord.com/oauth2/authorize" +
    "?client_id=" + encodeURIComponent(CONFIG.DISCORD_CLIENT_ID) +
    "&response_type=code" +
    "&scope=" + encodeURIComponent("identify webhook.incoming") +
    "&redirect_uri=" + encodeURIComponent(redirectUri()) +
    "&state=" + encodeURIComponent(stateValue);
}

function startLogin() {
  if (CONFIG.DISCORD_CLIENT_ID.indexOf("YOUR_") === 0) {
    showMessage("This site isn't connected to Discord yet. The site owner needs to fill in config.js.", "error");
    return;
  }
  var stateValue = randomString();
  storageSet(STATE_KEY, stateValue, window.sessionStorage);
  window.location.href = buildAuthorizeUrl(stateValue);
}

function signOut(text) {
  storageRemove(TOKEN_KEY, window.localStorage);
  settings = { players: [], clubs: [], player_clubs: {}, fpl_team_id: null };
  showSignedIn(false);
  if (text) {
    showMessage(text, "success");
  }
}

function finishLogin(code) {
  showMessage("Finishing sign-in...");
  api("login", { code: code, redirect_uri: redirectUri() }).then(function (data) {
    storageSet(TOKEN_KEY, data.token, window.localStorage);
    hideMessage();
    openSettings(data.username, data.settings);
    showMessage("You're connected. Import your squad or add players, then press Save.", "success");
  }).catch(function (error) {
    showMessage(error.message, "error");
  });
}


// ---------- showing the settings ----------

function openSettings(username, savedSettings) {
  settings = {
    players: savedSettings.players || [],
    clubs: savedSettings.clubs || [],
    player_clubs: savedSettings.player_clubs || {},
    fpl_team_id: savedSettings.fpl_team_id || null
  };
  setText("username", username || "there");
  $("fpl-id").value = settings.fpl_team_id ? String(settings.fpl_team_id) : "";
  showSignedIn(true);
  renderPlayers();
  renderClubs();
}

function removePlayer(name) {
  var kept = [];
  for (var i = 0; i < settings.players.length; i++) {
    if (settings.players[i] !== name) {
      kept.push(settings.players[i]);
    }
  }
  settings.players = kept;
  delete settings.player_clubs[name];
  renderPlayers();
}

function renderPlayers() {
  var box = $("players");
  clearElement(box);
  if (settings.players.length === 0) {
    box.appendChild(makeElement("span", "empty", "No players yet. Import your FPL squad above or add one below."));
    return;
  }
  settings.players.forEach(function (name) {
    var chip = makeElement("span", "chip", name);
    var club = settings.player_clubs[name];
    if (club) {
      chip.appendChild(makeElement("small", "", club));
    }
    var remove = makeElement("button", "", "\u00d7");
    remove.type = "button";
    remove.setAttribute("aria-label", "Remove " + name);
    remove.addEventListener("click", function () {
      removePlayer(name);
    });
    chip.appendChild(remove);
    box.appendChild(chip);
  });
}

function hasClub(name) {
  return settings.clubs.indexOf(name) !== -1;
}

function toggleClub(name, isOn) {
  var kept = [];
  for (var i = 0; i < settings.clubs.length; i++) {
    if (settings.clubs[i] !== name) {
      kept.push(settings.clubs[i]);
    }
  }
  if (isOn) {
    kept.push(name);
  }
  settings.clubs = kept;
  renderClubs();
}

function makeCheckbox(name) {
  var label = makeElement("label");
  var box = document.createElement("input");
  box.type = "checkbox";
  box.checked = hasClub(name);
  box.addEventListener("change", function () {
    toggleClub(name, box.checked);
  });
  label.appendChild(box);
  label.appendChild(document.createTextNode(" " + name));
  return label;
}

function renderClubs() {
  var holder = $("clubs");
  clearElement(holder);
  var listed = {};
  CLUB_GROUPS.forEach(function (group) {
    holder.appendChild(makeElement("h3", "group-title", group.title));
    var grid = makeElement("div", "checks");
    group.clubs.forEach(function (name) {
      listed[name] = true;
      grid.appendChild(makeCheckbox(name));
    });
    holder.appendChild(grid);
  });

  // clubs the person typed in themselves
  var others = [];
  settings.clubs.forEach(function (name) {
    if (!listed[name]) {
      others.push(name);
    }
  });
  if (others.length > 0) {
    holder.appendChild(makeElement("h3", "group-title", "Your other clubs"));
    var grid2 = makeElement("div", "checks");
    others.forEach(function (name) {
      grid2.appendChild(makeCheckbox(name));
    });
    holder.appendChild(grid2);
  }
}


// ---------- buttons ----------

function addPlayer() {
  var input = $("player-input");
  var name = input.value.replace(/\s+/g, " ").trim();
  if (name === "") {
    return;
  }
  var lower = name.toLowerCase();
  for (var i = 0; i < settings.players.length; i++) {
    if (settings.players[i].toLowerCase() === lower) {
      input.value = "";
      return;
    }
  }
  settings.players.push(name);
  input.value = "";
  renderPlayers();
}

function addClub() {
  var input = $("club-input");
  var name = input.value.replace(/\s+/g, " ").trim();
  if (name === "") {
    return;
  }
  var lower = name.toLowerCase();
  for (var i = 0; i < settings.clubs.length; i++) {
    if (settings.clubs[i].toLowerCase() === lower) {
      input.value = "";
      return;
    }
  }
  settings.clubs.push(name);
  input.value = "";
  renderClubs();
}

function saveSettings(extraText) {
  setText("save-status", "Saving...");
  return api("save", { settings: settings }).then(function (data) {
    settings = data.settings;
    renderPlayers();
    renderClubs();
    var summary = settings.players.length + " players and " + settings.clubs.length + " clubs";
    setText("save-status", (extraText ? extraText + " " : "") + "Saved: " + summary + ".");
  }).catch(function (error) {
    setText("save-status", "");
    showMessage(error.message, "error");
  });
}

function importSquad() {
  var teamId = $("fpl-id").value.trim();
  if (!/^[0-9]+$/.test(teamId)) {
    setText("import-status", "Enter your FPL team ID using just numbers.");
    return;
  }
  setText("import-status", "Importing...");
  $("import-button").disabled = true;
  api("import_fpl", { team_id: teamId }).then(function (data) {
    var names = [];
    var hints = {};
    data.players.forEach(function (player) {
      names.push(player.name);
      if (player.club) {
        hints[player.name] = player.club;
      }
    });
    settings.players = names;
    settings.player_clubs = hints;
    settings.fpl_team_id = parseInt(teamId, 10);
    renderPlayers();
    setText("import-status", "Imported " + names.length + " players from " + data.team_name + " (gameweek " + data.gameweek + "). Saving...");
    return saveSettings("");
  }).catch(function (error) {
    setText("import-status", error.message);
  }).then(function () {
    $("import-button").disabled = false;
    if ($("import-status").textContent.indexOf("Saving...") !== -1) {
      setText("import-status", "Squad imported and saved.");
    }
  });
}

function sendTest() {
  hideMessage();
  $("test-button").disabled = true;
  api("test").then(function () {
    showMessage("Sent! Check your Discord channel.", "success");
  }).catch(function (error) {
    showMessage(error.message, "error");
  }).then(function () {
    $("test-button").disabled = false;
  });
}

function deleteData() {
  var sure = window.confirm("Delete your data and remove the Matchday Alerts webhook from your Discord channel? You'll stop getting alerts.");
  if (!sure) {
    return;
  }
  api("delete").then(function () {
    signOut("Your data was deleted and the webhook was removed.");
  }).catch(function (error) {
    showMessage(error.message, "error");
  });
}


// ---------- start ----------

function loadSignedInPage() {
  api("get").then(function (data) {
    hideMessage();
    openSettings(data.username, data.settings);
    if (data.active === false) {
      showMessage("Your Discord webhook stopped working, so alerts are paused. Sign out and click Add to Discord again.", "error");
    }
  }).catch(function (error) {
    if (error.status === 401) {
      signOut("");
    } else {
      showMessage(error.message, "error");
    }
  });
}

function start() {
  $("add-to-discord").addEventListener("click", startLogin);
  $("signout-button").addEventListener("click", function () {
    signOut("You're signed out. Your alerts keep running.");
  });
  $("import-button").addEventListener("click", importSquad);
  $("player-add").addEventListener("click", addPlayer);
  $("club-add").addEventListener("click", addClub);
  $("save-button").addEventListener("click", function () {
    hideMessage();
    saveSettings("");
  });
  $("test-button").addEventListener("click", sendTest);
  $("delete-button").addEventListener("click", deleteData);
  $("player-input").addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      addPlayer();
    }
  });
  $("club-input").addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      addClub();
    }
  });
  $("fpl-id").addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      importSquad();
    }
  });

  var query = parseQuery(window.location.search);

  // ?demo=1 shows the signed-in page with sample data and saves nothing
  if (query.demo === "1") {
    isDemo = true;
    showMessage("Demo mode: this shows sample data and nothing is saved.");
    api("get").then(function (data) {
      openSettings(data.username, data.settings);
    });
    return;
  }

  // coming back from Discord
  if (query.code || query.error) {
    window.history.replaceState(null, "", window.location.pathname);
    if (query.error) {
      showMessage("Sign-in was cancelled. Click Add to Discord to try again.", "error");
      return;
    }
    var savedState = storageGet(STATE_KEY, window.sessionStorage);
    storageRemove(STATE_KEY, window.sessionStorage);
    if (!savedState || savedState !== query.state) {
      showMessage("That sign-in link didn't match. Please click Add to Discord again.", "error");
      return;
    }
    if (query.iss && query.iss !== "https://discord.com") {
      showMessage("That sign-in didn't come from Discord, so it was ignored.", "error");
      return;
    }
    finishLogin(query.code);
    return;
  }

  if (storageGet(TOKEN_KEY, window.localStorage)) {
    loadSignedInPage();
  }
}

start();
