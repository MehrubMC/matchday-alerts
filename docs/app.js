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
    title: "Premier League", country: "England EPL English",
    clubs: ["AFC Bournemouth", "Arsenal", "Aston Villa", "Brentford",
      "Brighton & Hove Albion", "Chelsea", "Coventry City", "Crystal Palace",
      "Everton", "Fulham", "Hull City", "Ipswich Town",
      "Leeds United", "Liverpool", "Manchester City", "Manchester United",
      "Newcastle United", "Nottingham Forest", "Sunderland", "Tottenham Hotspur"]
  },
  {
    title: "La Liga", country: "Spain Spanish LaLiga",
    clubs: ["Alavés", "Athletic Club", "Atlético Madrid", "Barcelona",
      "Celta Vigo", "Deportivo", "Elche", "Espanyol",
      "Getafe", "Levante", "Málaga", "Osasuna",
      "Racing Santander", "Rayo Vallecano", "Real Betis", "Real Madrid",
      "Real Sociedad", "Sevilla", "Valencia", "Villarreal"]
  },
  {
    title: "Bundesliga", country: "Germany German",
    clubs: ["1. FC Union Berlin", "Bayer Leverkusen", "Bayern Munich", "Borussia Dortmund",
      "Borussia Mönchengladbach", "Eintracht Frankfurt", "FC Augsburg", "FC Cologne",
      "Hamburg SV", "Mainz", "RB Leipzig", "SC Freiburg",
      "SC Paderborn 07", "SV Elversberg", "Schalke 04", "TSG Hoffenheim",
      "VfB Stuttgart", "Werder Bremen"]
  },
  {
    title: "Serie A", country: "Italy Italian",
    clubs: ["AC Milan", "AS Roma", "Atalanta", "Bologna",
      "Cagliari", "Como", "Fiorentina", "Frosinone",
      "Genoa", "Internazionale", "Juventus", "Lazio",
      "Lecce", "Monza", "Napoli", "Parma",
      "Sassuolo", "Torino", "Udinese", "Venezia"]
  },
  {
    title: "Ligue 1", country: "France French",
    clubs: ["AJ Auxerre", "AS Monaco", "Angers", "Brest",
      "Le Havre AC", "Le Mans", "Lens", "Lille",
      "Lorient", "Lyon", "Marseille", "Nice",
      "Paris FC", "Paris Saint-Germain", "Stade Rennais", "Strasbourg",
      "Toulouse", "Troyes"]
  },
  {
    title: "Saudi Pro League", country: "Saudi Arabia",
    clubs: ["Abha", "Al Ahli", "Al Diriyah", "Al Ettifaq",
      "Al Faisaly", "Al Fateh", "Al Fayha", "Al Hazem",
      "Al Hilal", "Al Ittihad", "Al Khaleej", "Al Kholood",
      "Al Nassr", "Al Qadsiah", "Al Riyadh", "Al Shabab",
      "Al Taawoun", "Neom SC"]
  },
  {
    title: "MLS", country: "Major League Soccer USA Canada",
    clubs: ["Atlanta United FC", "Austin FC", "CF Montréal", "Charlotte FC",
      "Chicago Fire FC", "Colorado Rapids", "Columbus Crew", "D.C. United",
      "FC Cincinnati", "FC Dallas", "Houston Dynamo FC", "Inter Miami CF",
      "LA Galaxy", "LAFC", "Minnesota United FC", "Nashville SC",
      "New England Revolution", "New York City FC", "Orlando City SC", "Philadelphia Union",
      "Portland Timbers", "Real Salt Lake", "Red Bull New York", "San Diego FC",
      "San Jose Earthquakes", "Seattle Sounders FC", "Sporting Kansas City", "St. Louis CITY SC",
      "Toronto FC", "Vancouver Whitecaps"]
  },
  {
    title: "Primeira Liga", country: "Portugal Portuguese Liga Portugal",
    clubs: ["Académico de Viseu", "Alverca", "Arouca", "Benfica",
      "Braga", "C.D. Nacional", "Casa Pia", "Estoril",
      "Estrela", "FC Famalicao", "FC Porto", "Gil Vicente",
      "Maritimo", "Moreirense", "Rio Ave", "Santa Clara",
      "Sporting CP", "Vitória de Guimaraes"]
  },
  {
    title: "Eredivisie", country: "Netherlands Dutch",
    clubs: ["ADO Den Haag", "AZ Alkmaar", "Ajax Amsterdam", "Excelsior",
      "FC Groningen", "FC Twente", "FC Utrecht", "Feyenoord Rotterdam",
      "Fortuna Sittard", "Go Ahead Eagles", "Heerenveen", "NEC Nijmegen",
      "PEC Zwolle", "PSV Eindhoven", "SC Cambuur", "Sparta Rotterdam",
      "Telstar", "Willem II"]
  },
  {
    title: "Süper Lig", country: "Turkey Turkish Türkiye",
    clubs: ["Alanyaspor", "Amed SFK", "Besiktas", "Caykur Rizespor",
      "Erzurum BB", "Eyupspor", "Fenerbahce", "Galatasaray",
      "Gaziantep FK", "Genclerbirligi", "Goztepe", "Istanbul Basaksehir",
      "Kasimpasa", "Kocaelispor", "Konyaspor", "Samsunspor",
      "Trabzonspor", "Çorum FK"]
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
  $("landing-nav").hidden = isSignedIn;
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
      resolve(action === "players" ? answers.import_fpl : answers[action]);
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
  $("health-body").hidden = true;
  setText("recent-checks", "");
  setText("metrics", "");
  clearSquad();
  $("admin-panel").hidden = true;
  $("admin-panel").open = false;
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
    openSettings(data.username, data.settings, data.admin);
    showMessage("You're connected. Import your squad or add players, then press Save.", "success");
  }).catch(function (error) {
    showMessage(error.message, "error");
  });
}


// ---------- showing the settings ----------

function openSettings(username, savedSettings, admin) {
  $("admin-panel").hidden = isDemo || admin !== true;
  settings = {
    players: savedSettings.players || [],
    clubs: savedSettings.clubs || [],
    player_ids: savedSettings.player_ids || {},
    player_clubs: savedSettings.player_clubs || {},
    fpl_team_id: savedSettings.fpl_team_id || null
  };
  setText("username", username || "there");
  settings.manual_players = savedSettings.manual_players || null;
  settings.sync_gameweek = savedSettings.sync_gameweek || null;
  $("auto-sync").checked = savedSettings.auto_sync === true;
  showSyncStatus();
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
  if (settings.manual_players) {
    settings.manual_players = settings.manual_players.filter(function (item) { return item !== name; });
  }
  delete settings.player_ids[name];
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
    if (settings.manual_players && settings.manual_players.indexOf(name) !== -1) {
      chip.appendChild(makeElement("small", "", "Manual"));
    }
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
  if (isOn && settings.clubs.length >= 25 && !hasClub(name)) {
    renderClubs();
    setText("club-status", "You can follow up to 25 clubs. Remove one to add another.");
    return;
  }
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
  var group = CLUB_GROUPS[0];
  holder.appendChild(makeElement("h3", "group-title", group.title));
  var grid = makeElement("div", "checks");
  var listed = new Set();
  group.clubs.forEach(function (name) {
    var club = clubDirectory.find(entry => entry.name === name);
    var saved = settings.clubs.find(value => club.names.includes(clubKey(value)));
    listed.add(saved || name);
    grid.appendChild(makeCheckbox(saved || name));
  });
  holder.appendChild(grid);

  var others = [];
  settings.clubs.forEach(function (name) {
    if (!listed.has(name)) {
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
  searchClubs();
}


// ---------- buttons ----------

var roster = null;
var loadingPlayers = false;

function searchKey(value) {
  return value.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "")
    .replace(/ø/g, "o").replace(/ł/g, "l").replace(/[.'’\-]/g, "").trim();
}

function searchPlayers() {
  var query = searchKey($("player-input").value);
  var box = $("player-results");
  box.replaceChildren();
  box.scrollTop = 0;
  setText("player-status", "");
  if (!query) return;
  if (!roster) {
    setText("player-status", "Loading players…");
    if (loadingPlayers) return;
    loadingPlayers = true;
    api("players").then(function (data) {
      roster = data.players;
      loadingPlayers = false;
      searchPlayers();
    }).catch(function () {
      loadingPlayers = false;
      if ($("player-input").value) {
        setText("player-status", "Search unavailable. Type the FPL display name and press Add.");
      }
    });
    return;
  }
  var matches = roster.filter(function (player) {
    return [player.name, player.full, player.club].some(function (field) {
      return field && searchKey(field).includes(query);
    });
  });
  setText("player-status", matches.length ? matches.length + " found" : "No matches. Check the spelling or add the FPL display name manually.");
  matches.forEach(function (player) {
    var label = player.full || player.name;
    if (!searchKey(label).includes(searchKey(player.name))) label += " (" + player.name + ")";
    var button = makeElement("button", "player-result", label);
    button.type = "button";
    button.appendChild(makeElement("small", "", player.club));
    button.onclick = function () { selectPlayer(player); };
    box.appendChild(button);
  });
}

function addPlayer() {
  var input = $("player-input");
  var name = input.value.replace(/\s+/g, " ").trim();
  if (!name || loadingPlayers) return;
  var query = searchKey(name);
  var exact = (roster || []).filter(function (p) {
    return searchKey(p.name) === query || searchKey(p.full || "") === query;
  });
  if (exact.length === 1) return selectPlayer(exact[0]);
  var results = $("player-results").children;
  if (results.length === 1) return results[0].click();
  if (results.length) {
    results[0].focus();
    return;
  }
  selectPlayer({ name: name });
}

function selectPlayer(player) {
  var name = player.name;
  var existing = settings.players.find(function (saved) {
    if (player.id && settings.player_ids[saved]) return settings.player_ids[saved] === player.id;
    return searchKey(saved) === searchKey(name);
  });
  if (existing) {
    if (!player.club || settings.player_ids[existing]) name = existing;
    if (settings.manual_players && existing !== name) {
      settings.manual_players = settings.manual_players.map(item => item === existing ? name : item);
    }
    settings.players[settings.players.indexOf(existing)] = name;
    if (existing !== name) delete settings.player_clubs[existing];
  } else {
    if (settings.players.length >= 40) {
      setText("player-status", "Remove a player before adding more than 40.");
      return;
    }
    if (settings.players.includes(name)) name += " #" + player.id;
    settings.players.push(name);
  }
  if (player.id) settings.player_ids[name] = player.id;
  if (player.club) settings.player_clubs[name] = player.club;
  if (!existing && settings.manual_players) settings.manual_players.push(name);
  $("player-input").value = "";
  searchPlayers();
  renderPlayers();
  $("player-input").focus();
  setText("player-status", existing ? name + " is already on your list." : name + " added.");
}

var clubAliases = {
  "Paris Saint-Germain": ["PSG"], "Internazionale": ["Inter Milan", "Inter"],
  "Manchester United": ["Man Utd", "Man United"], "Manchester City": ["Man City"],
  "Tottenham Hotspur": ["Spurs"], "Borussia Dortmund": ["BVB"],
  "Bayern Munich": ["Bayern München"], "Barcelona": ["Barça", "FC Barcelona"],
  "Sporting CP": ["Sporting Lisbon"], "Ajax Amsterdam": ["Ajax"],
  "LAFC": ["Los Angeles FC"], "Red Bull New York": ["New York Red Bulls"],
  "AFC Bournemouth": ["Bournemouth"], "Brighton & Hove Albion": ["Brighton"],
  "FC Cologne": ["Köln"], "Athletic Club": ["Athletic Bilbao"]
};

function clubKey(value) {
  return searchKey(value).replace(/ı/g, "i").replace(/\s/g, "");
}

var clubDirectory = CLUB_GROUPS.flatMap(function (group) {
  return group.clubs.map(function (name) {
    return {
      name: name, league: group.title,
      names: [name].concat(clubAliases[name] || []).map(clubKey),
      categories: [group.title, group.country].map(clubKey)
    };
  });
});

function searchClubs() {
  var query = clubKey($("club-input").value);
  var box = $("club-results");
  box.replaceChildren();
  box.scrollTop = 0;
  setText("club-status", "");
  if (!query) return [];
  var matches = clubDirectory.filter(function (club) {
    return club.names.concat(club.categories).some(key => key.includes(query));
  });
  setText("club-status", matches.length ? matches.length + " found" : "No matches. Press Add to follow a custom club.");
  matches.forEach(function (club) {
    var button = makeElement("button", "player-result", club.name);
    button.type = "button";
    button.disabled = settings.clubs.some(name => club.names.includes(clubKey(name)));
    button.appendChild(makeElement("small", "", (button.disabled ? "Following · " : "") + club.league));
    button.onclick = function () { followClub(club.name); };
    box.appendChild(button);
  });
  return matches;
}

function followClub(name) {
  if (settings.clubs.length >= 25) return toggleClub(name, true);
  $("club-input").value = "";
  toggleClub(name, true);
  setText("club-status", name + " added. Press Save when you're done.");
  $("club-input").focus();
}

function addClub() {
  var name = $("club-input").value.replace(/\s+/g, " ").trim();
  var key = clubKey(name);
  if (!key) return;
  var matches = searchClubs();
  if (!matches.length) {
    if (!settings.clubs.some(saved => clubKey(saved) === key)) followClub(name);
    return;
  }
  var index = matches.findIndex(club => club.names.includes(key));
  var results = $("club-results").children;
  if (index >= 0 || matches.length === 1) results[Math.max(index, 0)].click();
  else $("club-results").querySelector("button:enabled")?.focus();
}

function showSyncStatus() {
  var text = settings.sync_gameweek ? "Imported gameweek " + settings.sync_gameweek + "." : "";
  if ($("auto-sync").checked) {
    text += settings.sync_gameweek ? " Sync restores squad members at the next update." : "Import your squad to enable sync.";
  }
  setText("sync-status", text);
}

function saveSettings(extraText) {
  if ($("auto-sync").checked && !settings.sync_gameweek) {
    showSyncStatus();
    showMessage("Import your squad first or uncheck automatic sync.", "error");
    return Promise.resolve(false);
  }
  settings.auto_sync = $("auto-sync").checked;
  setText("save-status", "Saving...");
  return api("save", { settings: settings }).then(function (data) {
    settings = data.settings;
    settings.player_ids ||= {};
    showSyncStatus();
    renderPlayers();
    renderClubs();
    var summary = settings.players.length + " players and " + settings.clubs.length + " clubs";
    setText("save-status", (extraText ? extraText + " " : "") + "Saved: " + summary + ".");
    return true;
  }).catch(function (error) {
    setText("save-status", "");
    showMessage(error.message, "error");
    return false;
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
    var ids = {};
    data.players.forEach(function (player) {
      var name = player.name;
      var manualId = settings.manual_players?.includes(name) && settings.player_ids[name];
      if (names.includes(name) || (manualId && manualId !== player.id)) name += " #" + player.id;
      names.push(name);
      if (player.id) ids[name] = player.id;
      if (player.club) hints[name] = player.club;
    });
    // Older imports have no source information. Keep names outside the new squad.
    var manual = settings.manual_players || settings.players.filter(function (name) {
      return !settings.fpl_team_id || names.indexOf(name) === -1;
    });
    manual = manual.map(function (name) {
      var id = settings.player_ids[name];
      return (id && names.find(key => ids[key] === id)) || name;
    });
    manual.forEach(function (name) {
      if (names.indexOf(name) === -1) {
        names.push(name);
        if (settings.player_ids[name]) ids[name] = settings.player_ids[name];
        if (settings.player_clubs[name]) hints[name] = settings.player_clubs[name];
      }
    });
    if (names.length > 40 || ($("auto-sync").checked && manual.length > 25)) {
      throw new Error("Keep up to 25 manual follows to leave room for the FPL squad.");
    }
    settings.manual_players = manual;
    settings.sync_gameweek = data.gameweek;
    settings.players = names;
    settings.player_ids = ids;
    settings.player_clubs = hints;
    settings.fpl_team_id = parseInt(teamId, 10);
    renderPlayers();
    setText("import-status", "Imported " + names.length + " players from " + data.team_name + " (gameweek " + data.gameweek + "). Saving...");
    return saveSettings("");
  }).catch(function (error) {
    setText("import-status", error.message);
  }).then(function (saved) {
    $("import-button").disabled = false;
    if (saved === false) { setText("import-status", "Import was not saved. Please retry."); return; }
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
    openSettings(data.username, data.settings, data.admin);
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
  $("auto-sync").addEventListener("change", showSyncStatus);
  $("player-add").addEventListener("click", addPlayer);
  $("club-add").addEventListener("click", addClub);
  $("save-button").addEventListener("click", function () {
    hideMessage();
    saveSettings("");
  });
  $("test-button").addEventListener("click", sendTest);
  $("delete-button").addEventListener("click", deleteData);
  $("player-input").addEventListener("input", searchPlayers);
  $("player-input").addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      addPlayer();
    }
  });
  $("club-input").addEventListener("input", searchClubs);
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

function clearSquad() {
  $("squad-results").hidden = true;
  setText("squad-rows", "");
  setText("squad-status", "");
}

function showSquad(command) {
  clearSquad();
  setAdminBusy(true);
  setText("squad-status", "Checking FPL availability…");
  api("admin", { command: command }).then(function (data) {
    if ($("admin-panel").hidden) { return; }
    var title = "Watchlist · main";
    if (command === "my-squad") {
      title = data.team_name + " · Gameweek " + data.gameweek + " picks";
    }
    var summary = title + " · " + data.players.length + " players";
    if (data.skipped && data.skipped.length) {
      summary += ". No unique match for " + data.skipped.join(", ") + ".";
    }
    setText("squad-status", summary);
    data.players.forEach(function (player) {
      var row = makeElement("tr");
      var tone = ["out", "doubtful", "available"][player.order];
      row.appendChild(makeElement("td", "", player.name));
      row.appendChild(makeElement("td", "", player.club));
      row.appendChild(makeElement("td", player.status === "Unknown" ? "" : tone, player.status));
      row.appendChild(makeElement("td", "", player.chance == null ? "—" : player.chance + "%"));
      $("squad-rows").appendChild(row);
      if (player.news) {
        var detail = makeElement("tr");
        var news = makeElement("td", "news", player.news);
        news.colSpan = 4;
        detail.appendChild(news);
        $("squad-rows").appendChild(detail);
      }
    });
    $("squad-results").hidden = !data.players.length;
  }).catch(function (error) {
    setText("squad-status", error.message);
  }).then(function () {
    setAdminBusy(false);
  });
}

function runAdminCommand() {
  var command = this.getAttribute("data-command");
  if (command === "squad" || command === "my-squad") {
    showSquad(command);
    return;
  }
  var request = { command: command };
  if (command === "replay") {
    if (!$("replay-date").reportValidity()) { return; }
    request.date = $("replay-date").value;
  }
  var prompt = this.textContent + "? This can send Discord messages.";
  if (command === "force" || command === "replay") {
    prompt = "Send " + (request.date || "today's") + " alerts to your connected Discord channel only?";
  }
  if (command !== "subscribers" && !window.confirm(prompt)) { return; }

  var link = $("admin-run");
  link.hidden = true;
  setText("admin-status", "Requesting run…");
  setAdminBusy(true);
  api("admin", request).then(function (result) {
    setText("admin-status", "GitHub accepted the run. Check the logs for results.");
    link.href = "https://github.com/MehrubMC/matchday-alerts/actions";
    if (result.runId) { link.href += "/runs/" + result.runId; }
    link.hidden = false;
  }).catch(function (error) {
    setText("admin-status", error.message);
  }).then(function () {
    setAdminBusy(false);
  });
}

function setAdminBusy(busy) {
  for (var i = 0; i < adminButtons.length; i++) {
    adminButtons[i].disabled = busy;
  }
}

function refreshHealth() {
  if ($("admin-panel").hidden || $("refresh-health").disabled) return;
  $("refresh-health").disabled = true;
  $("health-body").hidden = true;
  setText("health-label", "Loading pipeline activity…");
  api("admin", { command: "dashboard" }).then(function (data) {
    if ($("admin-panel").hidden) return;
    var last = data.recent[0];
    if (!last) {
      setText("health-label", "Waiting for the first scheduled check");
      return;
    }
    var labels = { ok: "Healthy", failed: "Failed", warning: "Needs attention" };
    var stale = Date.now() - Date.parse(last.created_at) > 45 * 60 * 1000;
    var health = stale ? "No check in 45 minutes" : labels[last.status];
    setText("health-label", health + " · " + new Date(last.created_at).toLocaleString());
    $("health-label").className = stale || last.status !== "ok" ? "attention" : "";
    setText("last-success", data.last_success ? "Last successful check " +
      new Date(data.last_success).toLocaleString() : "No successful checks recorded");
    setText("metrics", "");
    function metric(label, count) {
      var box = makeElement("div");
      box.appendChild(makeElement("dt", "", label));
      box.appendChild(makeElement("dd", "", String(count)));
      $("metrics").appendChild(box);
    }
    metric("Active watchlists", last.subscribers);
    metric("Alerts today (UTC)", data.alerts_today);
    metric("Matches monitored", last.matches);
    metric("Pending lineups", last.pending);
    setText("recent-checks", "");
    data.recent.forEach(function (run) {
      var item = makeElement("li");
      var link = makeElement("a", "", new Date(run.created_at).toLocaleString());
      link.href = "https://github.com/MehrubMC/matchday-alerts/actions/runs/" + run.run_id + "/attempts/" + run.attempt;
      link.target = "_blank";
      link.rel = "noopener";
      item.appendChild(link);
      item.appendChild(makeElement("span", "", " · " + labels[run.status] + " · " + run.alerts + " sent"));
      if (run.detail) item.appendChild(makeElement("div", "attention", run.detail));
      $("recent-checks").appendChild(item);
    });
    $("health-body").hidden = false;
  }).catch(function (error) {
    setText("health-label", "Dashboard unavailable. " + error.message);
  }).then(function () {
    $("refresh-health").disabled = false;
  });
}

$("refresh-health").onclick = refreshHealth;
$("admin-panel").addEventListener("toggle", function () {
  if (this.open) refreshHealth();
});

var adminButtons = document.querySelectorAll("#admin-panel button[data-command]");
for (var i = 0; i < adminButtons.length; i++) {
  adminButtons[i].onclick = runAdminCommand;
}

start();
