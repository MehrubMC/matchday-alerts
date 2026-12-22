"""
Matchday Lineup and Injury Alert Pipeline

Each time this script runs it does three checks:
  1. Send a squad report 24 hours before the next FPL deadline.
  2. Pre-deadline: once the next FPL deadline is under 120 minutes away, send
     my squad's status and any injury news (and any team-news headlines that
     mention my players).
  3. Lineups: once a match is under 90 minutes from kickoff, look for the
     official lineup from ESPN on every run until it is out, then alert if it
     involves my watchlist.

It runs every 15 minutes (GitHub Actions or an outside timer), and each run
does its checks once and exits instead of looping forever. state/sent.json
remembers which alerts already went out, so a missed run doesn't mean a
missed alert and nothing is ever sent twice.

Data sources:
  - ESPN's public soccer API: fixtures and lineups (no key)
  - The official FPL API: club lookups and injury news (no key)
  - API-Football (optional free plan): injuries for watched clubs like Barcelona
  - Team-news web pages from watchlist.json, read with BeautifulSoup

Multi-user mode: if SUPABASE_URL and SUPABASE_SERVICE_KEY are set, the people
who signed up on the website (their players, clubs and Discord webhook) are
loaded from Supabase and each gets their own alerts. ESPN and FPL are only
fetched once per run however many people there are. Without those two
settings it runs for one person using watchlist.json and DISCORD_WEBHOOK_URL.

Usage:
    python main.py                  normal run (what GitHub Actions does)
    python main.py --force          skip the timing windows (good for testing)
                                    (with subscribers it only prints, never sends)
    python main.py --subscribers    count the people signed up
    python main.py --squad          print my squad's status table
    python main.py --test-alert     send a test message to Discord
    python main.py --demo           send sample lineup alerts (for presenting)
    python main.py --demo-deadline  send a sample pre-deadline alert
    python main.py --force --date 2026-11-08
                                    replay a past matchday with real lineups
"""

import json
import os
import re
import sys
import textwrap
import time
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

import demo_data
import squad_sync

# ESPN's unofficial public soccer API (no key needed)
ESPN_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer"
# the official Fantasy Premier League API (no key needed)
FPL_URL = "https://fantasy.premierleague.com/api"
# API-Football, only used if API_FOOTBALL_KEY is set
API_FOOTBALL_URL = "https://v3.football.api-sports.io"
# give up on a request after this many seconds so a run never hangs
TIMEOUT_SECONDS = 15
# some sites reject requests that don't send a User-Agent
HEADERS = {"User-Agent": "matchday-alerts-student-project"}

# start the pre-deadline check once the FPL deadline is this close
DEADLINE_MINUTES = 120
# start looking for lineups this many minutes before kickoff (they usually
# appear around 60 to 75 minutes before)
LINEUP_MINUTES = 90
# where the memory of already-sent alerts is kept, and how long to keep it
SENT_PATH = "state/sent.json"
KEEP_SENT_SECONDS = 3 * 24 * 60 * 60

# in multi-user mode only the last day of sent alerts is needed to avoid repeats
DB_SENT_SECONDS = 24 * 60 * 60

# things fetched during one run, so 100 people don't mean 100 requests
RUN_CACHE = {"pages": {}, "lineups": {}, "injuries": {}, "api_fixtures": {},
             "opponents": {}, "pending": {}}
RUN_STATS = {}
RUN_WARNINGS = set()


def log(text):
    """Print a message with the current UTC time in front of it."""
    print("[" + datetime.now(timezone.utc).strftime("%H:%M:%S") + "] " + text)


def load_watchlist(path="watchlist.json"):
    """Read watchlist.json (my players, clubs and leagues) into a dict."""
    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def retry_request(request, *args, **kwargs):
    """Only retry reads and writes that are safe to repeat."""
    for attempt in range(3):
        try:
            response = request(*args, **kwargs)
            if response.status_code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                return response
            delay = getattr(response, "headers", {}).get("Retry-After", "")
            if delay and (not delay.isdecimal() or int(delay) > 10):
                return response
        except (requests.Timeout, requests.ConnectionError):
            if attempt == 2:
                raise
            delay = ""
        time.sleep(int(delay) if delay else 2 ** attempt)


def get_json(url, params=None, extra_headers=None):
    """
    GET a URL and return the JSON. If anything goes wrong, log it and return
    None so one bad request can't crash the whole run.
    """
    headers = dict(HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    try:
        response = retry_request(requests.get, url, headers=headers, params=params,
                                timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as error:
        log("Request failed for " + url + ": " + str(error))
        return None
    except ValueError:
        log("Got something that was not JSON from " + url)
        return None


def get_option_value(arguments, option):
    """
    Find the value after an option, so '--date 2026-11-08' gives '2026-11-08'.
    Returns None if it's missing.
    """
    for index in range(len(arguments)):
        if arguments[index] == option and index + 1 < len(arguments):
            return arguments[index + 1]
    return None


def minutes_until(target_time, now):
    """How many minutes from now until a given time."""
    return (target_time - now).total_seconds() / 60


def within_lookahead(minutes_left, lookahead_minutes):
    """
    True if the time is still ahead of us but within the next
    lookahead_minutes. Checking a whole stretch of time instead of one narrow
    window means a late or skipped run doesn't make me miss an alert.
    """
    return 0 < minutes_left <= lookahead_minutes


def load_sent(path=SENT_PATH):
    """
    Read which alerts have already been handled (a dict of key to time).
    Returns an empty dict if there's no file yet or it can't be read.
    """
    try:
        with open(path, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def save_sent(sent, now, path=SENT_PATH):
    """Save the handled alerts, dropping old ones so the file stays tiny."""
    recent = {}
    for key in sent:
        if now.timestamp() - sent[key] < KEEP_SENT_SECONDS:
            recent[key] = sent[key]
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(recent, file)


def clean_name(text):
    """
    Lowercase a name and strip accents so 'Groß' and 'Gross' compare as equal.
    """
    # ß doesn't break apart like other accents, so swap it by hand
    text = text.replace("ß", "ss")
    text = unicodedata.normalize("NFKD", text)
    result = ""
    for character in text:
        if not unicodedata.combining(character):
            result = result + character
    return result.lower().strip()


def split_into_words(text):
    """
    Split a name into words and also split hyphenated words, so 'Egan-Riley'
    gives 'egan-riley', 'egan' and 'riley'.
    """
    words = []
    for word in clean_name(text).split(" "):
        if word == "":
            continue
        words.append(word)
        if "-" in word:
            for part in word.split("-"):
                words.append(part)
    return words


def name_matches(watch_name, other_name):
    """
    Sites write names differently ('E. Haaland' vs 'Erling Haaland'), so
    compare the last word of the watchlist name against the words in the other
    name.
    """
    watch_words = clean_name(watch_name).split(" ")
    last_word = watch_words[len(watch_words) - 1]
    return last_word in split_into_words(other_name)


# FPL and ESPN spell some clubs differently
TEAM_ALIASES = {
    "man city": "manchester city",
    "man utd": "manchester united",
    "spurs": "tottenham",
    "nott'm forest": "nottingham forest",
}


def team_names_match(first_name, second_name):
    """
    Compare club names even when sites spell them differently, like FPL's 'Man
    City' and ESPN's 'Manchester City'.
    """
    first = clean_name(first_name)
    second = clean_name(second_name)
    if first in TEAM_ALIASES:
        first = TEAM_ALIASES[first]
    if first == "" or second == "":
        return False
    return first in second or second in first


def is_watched_club(team_name, watchlist):
    """True if this team is one of the clubs in my watchlist."""
    for club in watchlist["clubs"]:
        if team_names_match(club["name"], team_name):
            return True
    return False


def pick_player_clubs(fpl_data, watchlist):
    """
    Look up each watchlist player in the FPL data and return their club,
    status and injury news. A name that matches two players (like Palmer) is
    skipped unless player_clubs in watchlist.json says which one.
    """
    team_names = {}
    for team in fpl_data["teams"]:
        team_names[team["id"]] = team["name"]

    by_id = {p["id"]: p for p in fpl_data["elements"] if "id" in p}
    ids = watchlist.get("player_ids", {})
    wanted_clubs = watchlist.get("player_clubs", {})
    result = []
    for watch_name in watchlist["players"]:
        player_id = ids.get(watch_name)
        if player_id is not None:
            if player_id not in by_id:
                log(f"Could not find FPL ID {player_id} for '{watch_name}'.")
                continue
            matches = [by_id[player_id]]
        else:
            matches = [p for p in fpl_data["elements"]
                       if name_matches(watch_name, p["web_name"])]

        # if the name matches several players, use the club from watchlist.json
        # to pick one
        if player_id is None and watch_name in wanted_clubs:
            narrowed = []
            for player in matches:
                club = team_names.get(player["team"], "")
                if team_names_match(club, wanted_clubs[watch_name]):
                    narrowed.append(player)
            matches = narrowed

        if len(matches) == 1:
            player = matches[0]
            result.append({
                "name": player["web_name"],
                "team": team_names.get(player["team"], "?"),
                "status": player["status"],
                "news": player["news"],
                "chance": player["chance_of_playing_next_round"],
                "first_name": player.get("first_name", ""),
            })
        elif len(matches) == 0:
            log("Could not find '" + watch_name + "' in FPL data.")
        else:
            log("'" + watch_name + "' matches " + str(len(matches))
                + " FPL players. Add it to player_clubs in watchlist.json.")
    return result


def find_fpl_flags(player_clubs):
    """Players who aren't fully available, or who have injury news attached."""
    flags = []
    for player in player_clubs:
        if player["status"] != "a" or player["news"]:
            flags.append(player)
    return flags


def get_next_fpl_deadline(fpl_data):
    """Find the next FPL gameweek and when its deadline is."""
    for event in fpl_data["events"]:
        if event.get("is_next"):
            deadline = datetime.strptime(event["deadline_time"],
                                         "%Y-%m-%dT%H:%M:%SZ")
            return event["name"], deadline.replace(tzinfo=timezone.utc)
    return None, None


def describe_flag(flag):
    """
    One line of injury news for a player, like 'Doku (Man City) [75% chance]:
    Knock'.
    """
    chance = ""
    if flag["chance"] is not None:
        chance = " [" + str(flag["chance"]) + "% chance]"
    news = flag["news"]
    if not news:
        news = "No details given"
    return flag["name"] + " (" + flag["team"] + ")" + chance + ": " + news


STATUS_NAMES = {"a": "Available", "d": "Doubtful", "i": "Injured",
                "s": "Suspended", "u": "Unavailable", "n": "Unavailable"}

# lower number = shown higher up in the squad table
STATUS_ORDER = {"i": 0, "s": 0, "u": 0, "n": 0, "d": 1, "a": 2}


def squad_table(player_clubs, opponents=None):
    """
    Turn my watchlist players into a neat text table (built with pandas):
    player, club, status and chance of playing. Players who are out or
    doubtful come first. Returns "" if there are no players.
    """
    if len(player_clubs) == 0:
        return ""

    rows = []
    for player in player_clubs:
        chance = "-"
        if player["chance"] is not None:
            chance = str(player["chance"]) + "%"
        rows.append({
            "Player": player["name"],
            "Club": player["team"],
            "Status": STATUS_NAMES.get(player["status"], "Unknown"),
            "Chance": chance,
            "order": STATUS_ORDER.get(player["status"], 2),
        })

    table = pd.DataFrame(rows)
    table = table.sort_values(["order", "Player"])

    # pad each column so the text lines up inside a Discord code block
    columns = ["Player", "Club", "Status", "Chance"]
    if opponents is not None:
        table["Opponent"] = table["Club"].map(opponents).fillna("Blank")
        columns.insert(2, "Opponent")
    for column in columns:
        width = max(table[column].str.len().max(), len(column)) + 2
        table[column] = table[column].str.ljust(width)
    text = table[columns].to_string(index=False, justify="left")
    return "\n".join(line.rstrip() for line in text.split("\n"))


def gameweek_opponents(fpl_data, event_id):
    """Share one fixture lookup across subscribers, including failed lookups."""
    cache = RUN_CACHE["opponents"]
    if event_id not in cache:
        fixtures = get_json(FPL_URL + "/fixtures/", {"event": event_id})
        teams = {t["id"]: t for t in fpl_data["teams"]}
        opponents = {}
        for fixture in fixtures if isinstance(fixtures, list) else []:
            home = teams.get(fixture.get("team_h"))
            away = teams.get(fixture.get("team_a"))
            if not home or not away:
                continue
            for team, rival, venue in [(home, away, "H"), (away, home, "A")]:
                code = rival.get("short_name", rival["name"])
                opponents.setdefault(team["name"], []).append(f"{code} ({venue})")
        cache[event_id] = {club: ", ".join(matches)
                           for club, matches in opponents.items()} or None
    return cache[event_id]


def run_squad_report(now, fpl_data, players, sent):
    """Leave the final two hours to the separate injury alert."""
    if not players:
        return []
    gameweek, deadline = get_next_fpl_deadline(fpl_data)
    if not deadline or not DEADLINE_MINUTES < minutes_until(deadline, now) <= 24 * 60:
        return []
    key = "squad:" + gameweek
    if key in sent:
        return []
    event = next(e for e in fpl_data["events"] if e.get("is_next"))
    opponents = gameweek_opponents(fpl_data, event["id"]) if "id" in event else None
    stamp = int(deadline.timestamp())
    available = sum(p["status"] == "a" for p in players)
    doubtful = sum(p["status"] == "d" for p in players)
    out = len(players) - available - doubtful
    lines = [f"**{gameweek} — Squad report**",
             f"Deadline <t:{stamp}:F> (<t:{stamp}:R>)",
             f"{available} available · {doubtful} doubtful · {out} unavailable",
             "```", squad_table(players, opponents), "```"]
    if opponents is None:
        lines.append("Opponent data unavailable.")
    flags = find_fpl_flags(players)
    if flags:
        lines.append("**Attention required**")
        lines.extend(describe_flag(p) for p in flags)
    return [(key, "\n".join(lines))]


def reset_run_caches():
    """Empty the per-run caches. Called once at the start of every run."""
    RUN_STATS.clear()
    RUN_STATS.update(subscribers=0, alerts=0, matches=0, pending=0)
    RUN_WARNINGS.clear()
    for name in RUN_CACHE:
        RUN_CACHE[name] = {}


def get_text(url):
    """
    GET a web page and return its HTML, or None if the request fails. The
    answer is remembered for the rest of the run, so a page that many people
    follow is only fetched once.
    """
    if url in RUN_CACHE["pages"]:
        return RUN_CACHE["pages"][url]
    try:
        response = retry_request(requests.get, url, headers=HEADERS, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        html = response.text
    except requests.exceptions.RequestException as error:
        log("Request failed for " + url + ": " + str(error))
        html = None
    RUN_CACHE["pages"][url] = html
    return html


def text_words(text):
    """
    Break a headline into clean lowercase words (no accents or punctuation).
    """
    cleaned = re.sub(r"[^a-z0-9\- ]", " ", clean_name(text))
    return split_into_words(cleaned)


GENERIC_CLUB_WORDS = ["fc", "afc", "man"]


def club_words(team_name):
    """
    Words that show a headline is about this club. 'Man City' gives
    'city' and 'manchester', so either way of writing it counts.
    """
    names = [clean_name(team_name)]
    if names[0] in TEAM_ALIASES:
        names.append(TEAM_ALIASES[names[0]])
    words = []
    for name in names:
        for word in text_words(name):
            if len(word) > 2 and word not in GENERIC_CLUB_WORDS:
                words.append(word)
    return words


def find_player_info(watch_name, player_clubs):
    """Look up a watchlist player's club and first name from the FPL data."""
    for player in player_clubs:
        if name_matches(watch_name, player["name"]):
            return player
    return None


def headline_mentions_player(words, watch_name, player_clubs):
    """
    True if a headline (as a list of words) is about this watchlist player.
    The surname has to be there, and when I know the player's club or first
    name, one of those has to be there too. That keeps a headline about some
    other Palmer out. If I don't know anything else about the player, the
    surname alone has to do.
    """
    last_word = clean_name(watch_name).split(" ")[-1]
    if last_word not in words:
        return False

    info = find_player_info(watch_name, player_clubs)
    if info is None:
        return True
    for word in split_into_words(info.get("first_name", "")):
        if word in words:
            return True
    for word in club_words(info["team"]):
        if word in words:
            return True
    return False


def find_news_mentions(html, selector, page_url, watchlist,
                       player_clubs=None):
    """
    Use BeautifulSoup to pull the headlines out of a page's HTML (the CSS
    selector says which elements are headlines) and keep the ones that
    are about a player on my watchlist. Takes plain HTML text, so the tests
    can feed it fake pages.
    """
    if player_clubs is None:
        player_clubs = []
    soup = BeautifulSoup(html, "html.parser")
    mentions = []
    for element in soup.select(selector):
        text = element.get_text(" ", strip=True)
        # RSS feeds wrap titles in CDATA, which html.parser leaves in the text
        text = text.replace("<![CDATA[", "").replace("]]>", "").strip()
        if text == "":
            continue

        words = text_words(text)
        found = False
        for watch_name in watchlist["players"]:
            if headline_mentions_player(words, watch_name, player_clubs):
                found = True
        if not found:
            continue

        # use the headline's own link if it has one
        link = element if element.name == "a" else element.find("a")
        mention = text[:140]
        if link is not None and link.get("href"):
            mention = mention + " <" + urljoin(page_url, link["href"]) + ">"
        mentions.append(mention)
    return mentions


def scan_news_pages(watchlist, player_clubs=None):
    """
    Check every page listed under "news_pages" in watchlist.json and return
    lines like "[Page name] headline that mentions my player". Does nothing
    if no pages are set up.
    """
    lines = []
    for page in watchlist.get("news_pages", []):
        html = get_text(page["url"])
        if html is None:
            continue
        mentions = find_news_mentions(html, page["selector"], page["url"],
                                      watchlist, player_clubs)
        for mention in mentions[:5]:
            lines.append("[" + page["name"] + "] " + mention)
    return lines


def build_deadline_message(gameweek, flags, table_text="", mentions=None):
    """
    Build the pre-deadline alert: squad table, injury details, news mentions.
    """
    if mentions is None:
        mentions = []

    lines = ["**Pre-deadline check** (" + gameweek + ")"]
    if table_text != "":
        lines.append("```")
        lines.append(table_text)
        lines.append("```")

    if len(flags) > 0:
        lines.append("**Injury news:**")
        for flag in flags:
            lines.append("- " + describe_flag(flag))

    if len(mentions) > 0:
        lines.append("**Team news mentions:**")
        for mention in mentions:
            lines.append("- " + mention)
    return "\n".join(lines)


def run_early_injury_check(now, force, fpl_data, player_clubs,
                           watchlist=None, sent=None, verbose=True):
    """
    The pre-deadline check. Once the FPL deadline is under 120 minutes away,
    build an alert with my squad's status and any injury news. It goes out
    once per gameweek, and every run until then checks again, so news that
    shows up late still gets through. Returns a list of (key, message)
    pairs, which is empty if there's nothing to send.
    """
    if sent is None:
        sent = {}
    gameweek, deadline = get_next_fpl_deadline(fpl_data)
    if deadline is None:
        log("No upcoming FPL deadline found.")
        return []

    key = "deadline:" + gameweek
    minutes_left = minutes_until(deadline, now)
    if verbose:
        log(gameweek + " deadline is in " + str(int(minutes_left))
            + " minutes.")
    if not force:
        if key in sent:
            return []
        if not within_lookahead(minutes_left, DEADLINE_MINUTES):
            return []

    flags = find_fpl_flags(player_clubs)
    mentions = []
    if watchlist is not None:
        mentions = scan_news_pages(watchlist, player_clubs)
    if len(flags) == 0 and len(mentions) == 0:
        if verbose:
            log("No injury news on your FPL players.")
        return []
    message = build_deadline_message(gameweek, flags, squad_table(player_clubs),
                                     mentions)
    return [(key, message)]


def parse_espn_time(text):
    """
    ESPN times look like '2026-11-14T15:00Z'. Turn that into a UTC timestamp.
    """
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def parse_scoreboard(data, league):
    """
    Turn an ESPN scoreboard response into a simple list of fixtures (id,
    league, kickoff time, home and away team).
    """
    fixtures = []
    for event in data.get("events", []):
        home = ""
        away = ""
        for competition in event.get("competitions", []):
            for competitor in competition.get("competitors", []):
                team_name = competitor.get("team", {}).get("displayName", "")
                if competitor.get("homeAway") == "home":
                    home = team_name
                elif competitor.get("homeAway") == "away":
                    away = team_name
        if home == "" or away == "" or "date" not in event:
            continue
        fixtures.append({
            "id": event["id"],
            "league": league,
            "timestamp": parse_espn_time(event["date"]),
            "home": home,
            "away": away,
        })
    return fixtures


def is_relevant_fixture(fixture, watchlist):
    """
    A match matters if it's in the league my FPL players are in, or if one of
    my watched clubs is playing.
    """
    if fixture["league"] == watchlist["player_league"]:
        return True
    if is_watched_club(fixture["home"], watchlist):
        return True
    if is_watched_club(fixture["away"], watchlist):
        return True
    return False


def get_all_fixtures(today_text, leagues):
    """
    Fetch today's matches for each league. Each league's result is cached for
    the day, so all the runs only call ESPN once per league. This returns every
    match, and filter_fixtures picks the ones a given person cares about.
    """
    fixtures = []
    for league in leagues:
        path = "cache/fixtures-" + today_text + "-" + league + ".json"
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as file:
                fixtures = fixtures + json.load(file)
            continue

        # ESPN only accepts ONE date per request, in YYYYMMDD format
        data = get_json(ESPN_URL + "/" + league + "/scoreboard",
                        {"dates": today_text.replace("-", "")})
        # a failed request isn't cached, so it gets retried on the next run
        if data is None:
            RUN_WARNINGS.add("Some fixture lists were unavailable")
            continue

        league_fixtures = parse_scoreboard(data, league)
        os.makedirs("cache", exist_ok=True)
        with open(path, "w", encoding="utf-8") as file:
            json.dump(league_fixtures, file)
        fixtures = fixtures + league_fixtures
    return fixtures


def filter_fixtures(fixtures, watchlist):
    """Keep only the matches that matter to this watchlist."""
    relevant = []
    for fixture in fixtures:
        if is_relevant_fixture(fixture, watchlist):
            relevant.append(fixture)
    return relevant


def get_todays_fixtures(today_text, watchlist):
    """Today's matches that matter to one watchlist (cached for the day)."""
    return filter_fixtures(get_all_fixtures(today_text, watchlist["leagues"]),
                           watchlist)


def get_place_number(entry):
    """
    ESPN numbers the starters 1 to 11 in 'formationPlace'. Returns 0 if it's
    missing.
    """
    place = str(entry.get("formationPlace", ""))
    if place.isdigit():
        return int(place)
    return 0


def get_place(item):
    """Sort key: a starter's formation slot number."""
    return item["place"]


def parse_espn_rosters(summary_data):
    """
    Turn an ESPN match summary into a lineup per team (starters and subs).
    Before a lineup is announced the names are empty, so the starting XI comes
    back empty.
    """
    lineups = []
    for team_roster in summary_data.get("rosters", []):
        starters = []
        substitutes = []
        for entry in team_roster.get("roster", []):
            name = entry.get("athlete", {}).get("displayName", "")
            if name == "":
                continue
            item = {"player": {"name": name}, "place": get_place_number(entry)}
            if entry.get("starter"):
                starters.append(item)
            else:
                substitutes.append(item)
        starters.sort(key=get_place)
        lineups.append({
            "team": {"name": team_roster.get("team", {}).get("displayName", "")},
            "formation": team_roster.get("formation") or "?",
            "startXI": starters,
            "substitutes": substitutes,
        })
    return lineups


def fetch_lineups(fixture):
    """
    Ask ESPN for the lineups of one match. Returns an empty list if the
    request fails. The answer is remembered for the rest of the run, so every
    person following the match shares one request.
    """
    key = fixture["league"] + ":" + str(fixture["id"])
    if key in RUN_CACHE["lineups"]:
        return RUN_CACHE["lineups"][key]
    data = get_json(ESPN_URL + "/" + fixture["league"] + "/summary",
                    {"event": fixture["id"]})
    lineups = []
    if data is not None:
        lineups = parse_espn_rosters(data)
    else:
        RUN_WARNINGS.add("An ESPN lineup request failed")
    RUN_CACHE["lineups"][key] = lineups
    return lineups


def api_football_get(path, params):
    """
    Call API-Football. Returns its 'response' list, or None if there's no key
    or anything goes wrong.
    """
    key = os.getenv("API_FOOTBALL_KEY")
    if not key:
        return None
    data = get_json(API_FOOTBALL_URL + path, params,
                    {"x-apisports-key": key})
    if data is None:
        return None
    if data.get("errors"):
        log("API-Football said: " + str(data["errors"]))
        return None
    return data.get("response", [])


def get_api_football_fixtures(today_text):
    """
    Today's matches from API-Football, cached for the day so it only costs one
    request.
    """
    if today_text in RUN_CACHE["api_fixtures"]:
        return RUN_CACHE["api_fixtures"][today_text]
    path = "cache/apifootball-fixtures-" + today_text + ".json"
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)

    items = api_football_get("/fixtures", {"date": today_text})
    if items is None:
        RUN_CACHE["api_fixtures"][today_text] = []
        return []

    fixtures = []
    for item in items:
        fixtures.append({
            "id": item["fixture"]["id"],
            "home": item["teams"]["home"]["name"],
            "away": item["teams"]["away"]["name"],
        })

    os.makedirs("cache", exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(fixtures, file)
    return fixtures


def find_api_fixture_id(api_fixtures, fixture):
    """
    Match an ESPN fixture to the same match in API-Football by comparing team
    names.
    """
    for api_fixture in api_fixtures:
        if (team_names_match(fixture["home"], api_fixture["home"])
                and team_names_match(fixture["away"], api_fixture["away"])):
            return api_fixture["id"]
    return None


def filter_club_injuries(items, watchlist):
    """Keep only the injuries that belong to my watched clubs."""
    kept = []
    for item in items:
        if is_watched_club(item["team"]["name"], watchlist):
            kept.append(item)
    return kept


def is_club_fixture(fixture, watchlist):
    """True if a watched club is playing in this match."""
    return (is_watched_club(fixture["home"], watchlist)
            or is_watched_club(fixture["away"], watchlist))


def get_club_injuries(fixture, today_text, watchlist):
    """
    Injuries for a watched club's match from API-Football. Skipped quietly if
    there's no API key. The match's injuries are fetched once per run and
    then filtered for each person's clubs.
    """
    if not os.getenv("API_FOOTBALL_KEY"):
        return []
    api_fixtures = get_api_football_fixtures(today_text)
    fixture_id = find_api_fixture_id(api_fixtures, fixture)
    if fixture_id is None:
        log("Could not find this match in API-Football, skipping injuries.")
        return []
    if fixture_id not in RUN_CACHE["injuries"]:
        RUN_CACHE["injuries"][fixture_id] = api_football_get(
            "/injuries", {"fixture": fixture_id})
    items = RUN_CACHE["injuries"][fixture_id]
    if items is None:
        return []
    return filter_club_injuries(items, watchlist)


def find_omitted_players(team_lineup, player_clubs):
    """
    Watched players whose club has announced a lineup but who are neither
    starting nor on the bench.
    """
    # no starters means the lineup isn't out yet, so don't say anyone is left
    # out
    if len(team_lineup["startXI"]) == 0:
        return []

    omitted = []
    for player in player_clubs:
        if not team_names_match(player["team"], team_lineup["team"]["name"]):
            continue

        in_squad = False
        for entry in team_lineup["startXI"]:
            if name_matches(player["name"], entry["player"]["name"]):
                in_squad = True
        for entry in team_lineup["substitutes"]:
            if name_matches(player["name"], entry["player"]["name"]):
                in_squad = True

        if not in_squad:
            omitted.append(player)
    return omitted


# lowercase bits of a surname that belong with it, like 'de Jong'
NAME_PARTS = ["de", "van", "ter", "von", "da", "dos", "di", "le", "el",
              "al", "mac"]


def short_name(full_name):
    """
    Shorten a name for the drawing: 'Lamine Yamal' becomes 'Yamal' and
    'Frenkie de Jong' becomes 'de Jong'.
    """
    words = full_name.split(" ")
    name = words[len(words) - 1]
    if len(words) > 2 and words[len(words) - 2].lower() in NAME_PARTS:
        name = words[len(words) - 2] + " " + name
    return name[:14]


def is_watched_name(full_name, watched_names):
    """True if this player is on my watchlist."""
    for watched in watched_names:
        if name_matches(watched, full_name):
            return True
    return False


def label_player(full_name, watched_names):
    """
    A player's short name for the drawing, with a * after it if they're on my
    watchlist.
    """
    label = short_name(full_name)
    if is_watched_name(full_name, watched_names):
        label = label + "*"
    return label


def bench_lines(substitutes, watched_names):
    """
    The 'Bench: ...' text, wrapped so it fits inside a Discord code block.
    """
    if len(substitutes) == 0:
        return []
    labels = []
    for entry in substitutes:
        labels.append(label_player(entry["player"]["name"], watched_names))
    return textwrap.wrap("Bench: " + ", ".join(labels), width=42,
                         subsequent_indent="       ")


# ESPN numbers each starter 1 to 11 on a fixed grid, not row by row (slot 1 is
# the keeper, 2 is the right back, 9 is the striker, and so on). Each list
# below is one row of the drawing, back to front, with the slot numbers in left
# to right order as you'd see them on the pitch.
FORMATION_LAYOUTS = {
    "4-3-3": [[3, 6, 5, 2], [8, 7, 4], [11, 9, 10]],
    "4-2-3-1": [[3, 6, 5, 2], [4, 8], [11, 10, 7], [9]],
    "4-1-4-1": [[3, 6, 5, 2], [4], [11, 8, 10, 7], [9]],
}


def draw_formation(team_name, formation, starters, watched_names=None,
                   substitutes=None):
    """
    Draw the starting XI in its formation, attackers at the top and the
    goalkeeper at the bottom, with the bench underneath. Returns an empty
    string if there's no layout for the formation or the slot numbers are
    missing.
    """
    if watched_names is None:
        watched_names = []
    if substitutes is None:
        substitutes = []
    layout = FORMATION_LAYOUTS.get(str(formation))
    if layout is None or len(starters) != 11:
        return ""

    labels = {}
    for entry in starters:
        labels[entry.get("place", 0)] = label_player(entry["player"]["name"],
                                                     watched_names)
    needed = [1]
    for row in layout:
        needed = needed + row
    for place in needed:
        if place not in labels:
            return ""

    row_texts = []
    for row in layout:
        names = []
        for place in row:
            names.append(labels[place])
        row_texts.append("   ".join(names))
    # rows are stored back to front, so flip them to put the attackers on top
    row_texts.reverse()
    # the goalkeeper (slot 1) goes at the bottom
    row_texts.append(labels[1])

    width = 0
    for text in row_texts:
        if len(text) > width:
            width = len(text)

    lines = ["```", team_name + " (" + str(formation) + ")", ""]
    for text in row_texts:
        lines.append(text.center(width).rstrip())
    bench = bench_lines(substitutes, watched_names)
    if len(bench) > 0:
        lines.append("")
        lines = lines + bench

    marked_any = False
    for line in lines:
        if "*" in line:
            marked_any = True
    if marked_any:
        lines.append("")
        lines.append("* = on your watchlist")
    lines.append("```")
    return "\n".join(lines)


def log_unknown_formation(team_name, formation, starters):
    """
    Log the slot numbers for a formation I haven't mapped yet, so a layout can
    be added later.
    """
    if len(starters) != 11 or str(formation) in FORMATION_LAYOUTS:
        return
    parts = []
    for entry in starters:
        parts.append(entry["player"]["name"] + "=" + str(entry.get("place", 0)))
    log("No drawing layout for " + str(formation) + " (" + team_name
        + "), showing a plain list. Places: " + ", ".join(parts))


def build_lineup_message(fixture, lineups, flags, watchlist, player_clubs,
                         club_injuries=None):
    """
    Build the Discord message for one match: the formations,
    starter/bench/left-out status for my players, and injury news. Returns an
    empty string if nothing is relevant.
    """
    if club_injuries is None:
        club_injuries = []
    lines = []

    for team_lineup in lineups:
        team_name = team_lineup["team"]["name"]

        # my players on this team, so they can be starred and the team gets
        # drawn
        team_watched = []
        for player in player_clubs:
            if team_names_match(player["team"], team_name):
                team_watched.append(player["name"])

        if is_watched_club(team_name, watchlist) or len(team_watched) > 0:
            starters = []
            for entry in team_lineup["startXI"]:
                starters.append(entry["player"]["name"])
            # draw the XI in formation, or fall back to a plain list of names
            shape = draw_formation(team_name, team_lineup["formation"],
                                   team_lineup["startXI"], team_watched,
                                   team_lineup["substitutes"])
            if shape != "":
                lines.append(shape)
            elif len(starters) > 0:
                log_unknown_formation(team_name, team_lineup["formation"],
                                      team_lineup["startXI"])
                lines.append("**" + team_name + " XI** ("
                             + str(team_lineup["formation"]) + "): "
                             + ", ".join(starters))
                for bench_line in bench_lines(team_lineup["substitutes"],
                                              team_watched):
                    lines.append(bench_line)

    for team_lineup in lineups:
        team_name = team_lineup["team"]["name"]
        for player in player_clubs:
            # only look at my players who play for this team
            if not team_names_match(player["team"], team_name):
                continue
            for entry in team_lineup["startXI"]:
                if name_matches(player["name"], entry["player"]["name"]):
                    lines.append("- " + player["name"] + " ("
                                 + team_name + ") is STARTING")
            for entry in team_lineup["substitutes"]:
                if name_matches(player["name"], entry["player"]["name"]):
                    lines.append("- " + player["name"] + " ("
                                 + team_name + ") is on the BENCH")

    for team_lineup in lineups:
        # my players who are in neither the XI nor the bench
        for player in find_omitted_players(team_lineup, player_clubs):
            lines.append("- " + player["name"] + " (" + player["team"]
                         + ") is NOT in the matchday squad")

    # FPL injury news for my players in this match
    news_lines = []
    for flag in flags:
        if (team_names_match(flag["team"], fixture["home"])
                or team_names_match(flag["team"], fixture["away"])):
            news_lines.append("- " + describe_flag(flag))
    if len(news_lines) > 0:
        lines.append("**Injury news:**")
        lines = lines + news_lines

    # injuries for watched clubs, from API-Football (needs a key)
    if len(club_injuries) > 0:
        lines.append("**Out / doubtful (club news):**")
        for item in club_injuries:
            lines.append("- " + item["player"]["name"] + " ("
                         + item["team"]["name"] + "): "
                         + str(item["player"]["type"]) + " - "
                         + str(item["player"]["reason"]))

    if len(lines) == 0:
        return ""
    title = "**Lineup Alert: " + fixture["home"] + " vs " + fixture["away"] + "**"
    return title + "\n" + "\n".join(lines)


def lineups_are_out(lineups):
    """True once every team in the match has an announced starting XI."""
    if len(lineups) == 0:
        return False
    for team_lineup in lineups:
        if len(team_lineup["startXI"]) == 0:
            return False
    return True


def run_lineup_check(fixtures, now, watchlist, force, player_clubs=None,
                     today_text=None, sent=None, replay=False):
    """
    The lineup check. Every match that kicks off within the next 90 minutes
    gets looked at on each run until its lineup is out. Then the alert is
    built once and the match is marked as handled. Returns a list of
    (key, message) pairs. The message is empty when the lineup came out but
    nothing in it matters to my watchlist.
    """
    if player_clubs is None:
        player_clubs = []
    if today_text is None:
        today_text = now.strftime("%Y-%m-%d")
    if sent is None:
        sent = {}
    flags = [] if replay else find_fpl_flags(player_clubs)

    alerts = []
    for fixture in fixtures:
        key = "lineup:" + str(fixture["id"])
        # skip matches I've already handled, unless --force is on
        if key in sent and not force:
            continue

        kickoff = datetime.fromtimestamp(fixture["timestamp"], timezone.utc)
        minutes_left = minutes_until(kickoff, now)
        if not force and not within_lookahead(minutes_left, LINEUP_MINUTES):
            continue

        name = fixture["home"] + " vs " + fixture["away"]
        log("Checking " + name + " (kickoff in " + str(int(minutes_left))
            + " min)")

        lineups = fetch_lineups(fixture)
        # not announced yet, so leave it and try again on the next run
        if not lineups_are_out(lineups):
            RUN_CACHE["pending"][key] = True
            log("Lineups for " + name + " are not out yet.")
            continue

        club_injuries = []
        if not replay and is_club_fixture(fixture, watchlist):
            club_injuries = get_club_injuries(fixture, today_text, watchlist)

        message = build_lineup_message(fixture, lineups, flags, watchlist,
                                       player_clubs, club_injuries)
        alerts.append((key, message))
    return alerts


def send_to_webhook(url, message):
    """
    Post a message to a Discord webhook. Returns "ok", "gone" (the webhook was
    deleted or isn't valid, so stop using it) or "failed" (try again later).
    """
    # Discord's limit is 2000 characters, so trim a little early to be safe
    if len(message) > 1900:
        message = message[:1900] + "..."

    try:
        response = requests.post(url, json={"content": message},
                                 timeout=TIMEOUT_SECONDS)
    except requests.exceptions.RequestException as error:
        log("Could not reach Discord: " + type(error).__name__)
        return "failed"

    # Discord answers 204 No Content when the webhook works
    if response.status_code in (200, 204):
        return "ok"
    log("Discord returned HTTP " + str(response.status_code))
    if response.status_code in (401, 404):
        return "gone"
    return "failed"


def send_discord(message, url=None):
    """
    Post a message to a Discord webhook (DISCORD_WEBHOOK_URL unless a url is
    given). With no webhook it prints the message instead, which is handy for
    testing. Returns True if it was sent.
    """
    if url is None:
        url = os.getenv("DISCORD_WEBHOOK_URL")
    if not url:
        log("DISCORD_WEBHOOK_URL is not set, printing instead:")
        print(message)
        return False
    result = send_to_webhook(url, message)
    if result == "ok":
        log("Alert sent to Discord.")
    return result == "ok"


def supabase_enabled():
    """True if the Supabase settings are there, which turns on multi-user mode."""
    return bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_KEY"))


def supabase_request(method, path, params=None, body=None, prefer=None):
    """
    Call Supabase's REST API with the service key (this key can read everyone's
    webhook, so it only ever lives in GitHub secrets). Returns the JSON, an
    empty list when there's no body, or None if the request failed.
    """
    key = os.getenv("SUPABASE_SERVICE_KEY")
    headers = {"apikey": key, "Content-Type": "application/json"}
    # the older service_role key is a JWT and also goes in Authorization,
    # but the newer sb_secret_... keys must only be sent as the apikey
    if not key.startswith("sb_"):
        headers["Authorization"] = "Bearer " + key
    if prefer:
        headers["Prefer"] = prefer
    url = os.getenv("SUPABASE_URL").rstrip("/") + "/rest/v1/" + path
    try:
        response = retry_request(requests.request, method, url, headers=headers,
                                    params=params, json=body,
                                    timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
    except requests.exceptions.RequestException as error:
        log("Supabase request failed for " + path.split("?")[0] + ": " + type(error).__name__)
        return None
    if response.text.strip() == "":
        return [] if method != "GET" else None
    try:
        return response.json()
    except ValueError:
        return None


def supabase_get_all(path, params):
    """
    Read every row of a query. Supabase returns at most 1000 rows at a time,
    so keep asking for the next page until a page comes back short.
    """
    rows = []
    offset = 0
    while True:
        page_params = dict(params)
        page_params["limit"] = "1000"
        page_params["offset"] = str(offset)
        page = supabase_request("GET", path, page_params)
        if not isinstance(page, list):
            return None
        rows = rows + page
        if len(page) < 1000:
            return rows
        offset = offset + 1000


def build_user_watchlist(settings, config):
    """
    Turn one person's saved settings (players, clubs, club hints) into the same
    kind of watchlist the rest of the code already understands. The leagues,
    the Premier League setting and the news pages are shared by everyone and
    come from watchlist.json.
    """
    clubs = []
    for name in settings.get("clubs", []):
        clubs.append({"name": name})
    return {
        "clubs": clubs,
        "leagues": config["leagues"],
        "player_league": config["player_league"],
        "players": settings.get("players", []),
        "player_ids": settings.get("player_ids", {}),
        "player_clubs": settings.get("player_clubs", {}),
        "news_pages": config.get("news_pages", []),
    }


def load_subscribers(config):
    """
    Everyone who signed up on the website and is still active, as a list of
    dicts with an id, a Discord webhook and a watchlist. People who haven't
    picked any players or clubs yet are skipped. Returns None if Supabase
    couldn't be reached.
    """
    rows = supabase_get_all("subscribers", {
        "active": "eq.true", "select": "id,webhook_url,settings,updated_at",
        "order": "id.asc"})
    if rows is None:
        return None
    users = []
    for row in rows:
        settings = row.get("settings") or {}
        if len(settings.get("players", [])) == 0 and \
                len(settings.get("clubs", [])) == 0 and not settings.get("auto_sync"):
            continue
        users.append({"id": row["id"], "webhook_url": row["webhook_url"],
                      "settings": settings, "updated_at": row.get("updated_at"),
                      "watchlist": build_user_watchlist(settings, config)})
    return users


def parse_db_time(text, fallback):
    """Turn a Supabase timestamp into a UTC timestamp number."""
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return fallback


def load_sent_from_db(now):
    """
    Which alerts were already sent in the last day, as a dict of subscriber id
    to a dict of key to time. Stop before sending if history is unavailable.
    """
    cutoff = datetime.fromtimestamp(now.timestamp() - DB_SENT_SECONDS,
                                    timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = supabase_get_all("sent_alerts", {
        "select": "subscriber_id,key,sent_at", "sent_at": "gte." + cutoff,
        "order": "subscriber_id.asc,key.asc"})
    sent_by_user = {}
    if rows is None:
        raise SystemExit("Cannot read alert history. Delivery paused to prevent duplicates.")
    for row in rows:
        user_sent = sent_by_user.setdefault(row["subscriber_id"], {})
        user_sent[row["key"]] = parse_db_time(row["sent_at"], now.timestamp())
    return sent_by_user


def save_sent_to_db(rows):
    """Remember newly sent alerts. Rows that already exist are ignored."""
    if len(rows) == 0:
        return
    saved = supabase_request("POST", "sent_alerts", {"on_conflict": "subscriber_id,key"},
                             rows, "resolution=ignore-duplicates,return=minimal")
    if saved is None:
        raise SystemExit("Cannot save alert history. Check Discord before retrying.")


def prune_sent_in_db(now):
    """Delete sent-alert rows older than a week so the table stays small."""
    cutoff = datetime.fromtimestamp(now.timestamp() - 7 * 24 * 60 * 60,
                                    timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    supabase_request("DELETE", "sent_alerts", {"sent_at": "lt." + cutoff},
                     None, "return=minimal")


def deactivate_subscriber(subscriber_id):
    """Stop sending to a person whose webhook no longer exists."""
    supabase_request("PATCH", "subscribers", {"id": "eq." + subscriber_id},
                     {"active": False}, "return=minimal")


def send_demo_alerts(watchlist):
    """
    Send sample alerts built from fake data so the demo doesn't depend on a
    match being played today.
    """
    log("Demo mode: sending sample alerts built from fake data.")
    flags = find_fpl_flags(demo_data.PLAYER_CLUBS)
    first = build_lineup_message(demo_data.CITY_FIXTURE, demo_data.CITY_LINEUPS,
                                 flags, watchlist, demo_data.PLAYER_CLUBS)
    club_injuries = filter_club_injuries(demo_data.BARCA_INJURIES, watchlist)
    second = build_lineup_message(demo_data.BARCA_FIXTURE,
                                  demo_data.BARCA_LINEUPS, flags, watchlist,
                                  demo_data.PLAYER_CLUBS, club_injuries)
    for message in [first, second]:
        send_discord("**[DEMO - sample data]**\n" + message)


def send_demo_deadline_alert(watchlist):
    """
    Send a sample pre-deadline alert (squad table plus a scraped headline).
    """
    log("Demo mode: sending a sample pre-deadline alert from fake data.")
    flags = find_fpl_flags(demo_data.SQUAD)
    mentions = []
    for line in find_news_mentions(demo_data.NEWS_HTML,
                                   demo_data.NEWS_PAGE["selector"],
                                   demo_data.NEWS_PAGE["url"], watchlist,
                                   demo_data.SQUAD):
        mentions.append("[" + demo_data.NEWS_PAGE["name"] + "] " + line)
    message = build_deadline_message("Gameweek 12", flags,
                                     squad_table(demo_data.SQUAD), mentions)
    send_discord("**[DEMO - sample data]**\n" + message)


def process_user(user, now, today_text, force, fpl_data, all_fixtures, sent,
                 verbose=True):
    """
    Run deadline checks for one person, then the lineup
    alerts for their matches. Returns a list of (key, message) pairs.
    """
    watchlist = user["watchlist"]
    player_clubs = []
    alerts = []
    if fpl_data is not None:
        player_clubs = pick_player_clubs(fpl_data, watchlist)
        if watchlist.get("player_ids"):
            # Use current FPL names for headlines and keep free-text follows.
            names = [p["name"] for p in player_clubs]
            names.extend(n for n in watchlist["players"] if n not in watchlist["player_ids"])
            watchlist = dict(watchlist, players=list(dict.fromkeys(names)))
        if not force:
            alerts.extend(run_squad_report(now, fpl_data, player_clubs, sent))
        alerts = alerts + run_early_injury_check(
            now, force, fpl_data, player_clubs, watchlist, sent, verbose)

    fixtures = filter_fixtures(all_fixtures, watchlist)
    alerts = alerts + run_lineup_check(fixtures, now, watchlist, force,
                                       player_clubs, today_text, sent)
    return alerts


def deliver_alerts(user, alerts, dry_run=False, remember=False):
    """
    Send one person's alerts to their webhook. Returns a dict with "handled"
    (keys to remember: sent, or nothing to send), "sent" (how many messages
    went out) and "gone" (True if their webhook doesn't exist any more).
    """
    result = {"handled": [], "sent": 0, "gone": False}
    for key, message in alerts:
        if message == "":
            result["handled"].append(key)
            continue
        if dry_run:
            print("--- dry run, would send to " + str(user["id"]) + " ---")
            print(message)
            continue
        if not user["webhook_url"]:
            log("DISCORD_WEBHOOK_URL is not set, printing instead:")
            print(message)
            continue
        outcome = send_to_webhook(user["webhook_url"], message)
        if outcome == "ok":
            log("Alert sent to Discord.")
            result["handled"].append(key)
            result["sent"] = result["sent"] + 1
            if remember:
                RUN_STATS["alerts"] += 1
                save_sent_to_db([{"subscriber_id": user["id"], "key": key}])
        elif outcome == "gone":
            result["gone"] = True
            return result
        else:
            RUN_WARNINGS.add("Discord delivery failed")
    return result


def show_subscribers(config):
    """Print how many people are signed up (never their webhooks)."""
    if not supabase_enabled():
        print("Supabase isn't set up, so this is running for one person.")
        return
    users = load_subscribers(config)
    if users is None:
        print("Could not load subscribers.")
        return
    print(str(len(users)) + " active subscribers with something to watch.")
    for user in users:
        wl = user["watchlist"]
        print("- " + str(len(wl["players"])) + " players, "
              + str(len(wl["clubs"])) + " clubs")


def run_admin_check(config, now, date, replay):
    """Only use the active owner's saved subscription, never the default webhook."""
    owner = os.getenv("ADMIN_DISCORD_ID", "").strip()
    if not owner.isdecimal():
        raise SystemExit("Set ADMIN_DISCORD_ID to your numeric Discord user ID in GitHub Actions.")
    if not supabase_enabled():
        missing = "SUPABASE_URL" if not os.getenv("SUPABASE_URL") else "SUPABASE_SERVICE_KEY"
        raise SystemExit("Missing GitHub Actions secret " + missing)
    rows = supabase_request("GET", "subscribers", {
        "discord_user_id": "eq." + owner, "active": "eq.true",
        "select": "discord_user_id,webhook_url,settings"
    })
    if not rows or len(rows) != 1 or rows[0]["discord_user_id"] != owner:
        raise SystemExit("Could not verify an active admin subscription.")
    row = rows[0]
    watchlist = build_user_watchlist(row["settings"], config)
    if not row["webhook_url"] or not (watchlist["players"] or watchlist["clubs"]):
        raise SystemExit("Connect Discord and save your watchlist first.")

    user = {"watchlist": watchlist, "webhook_url": row["webhook_url"]}
    fpl = get_json(FPL_URL + "/bootstrap-static/")
    fixtures = get_all_fixtures(date, config["leagues"])
    if replay:
        players = pick_player_clubs(fpl, watchlist) if fpl else []
        alerts = run_lineup_check(filter_fixtures(fixtures, watchlist), now,
                                  watchlist, True, players, date, replay=True)
    else:
        alerts = process_user(user, now, date, True, fpl, fixtures, {})

    label = "Replay" if replay else "Force today"
    prefix = "**" + label + " · " + date + "**\n"
    messages = [(key, prefix + text) for key, text in alerts if text]
    if not messages:
        messages = [("notice", prefix + "No matching alerts were available for your saved watchlist.")]
    result = deliver_alerts(user, messages)
    if result["sent"] != len(messages):
        raise SystemExit("Discord delivery failed. Check your connected channel.")


def main():
    """
    Entry point. Handles the command line options, then runs the pre-deadline
    and lineup checks for everyone (one person, or all the website sign-ups)
    and sends whatever alerts come out.
    """
    load_dotenv()
    arguments = sys.argv[1:]

    if "--test-alert" in arguments:
        send_discord("Test alert from the matchday pipeline. It works!")
        return

    force = "--force" in arguments
    watchlist = load_watchlist()

    if "--demo" in arguments:
        send_demo_alerts(watchlist)
        return

    if "--demo-deadline" in arguments:
        send_demo_deadline_alert(watchlist)
        return

    if "--subscribers" in arguments:
        show_subscribers(watchlist)
        return

    if "--squad" in arguments:
        fpl_data = get_json(FPL_URL + "/bootstrap-static/")
        if fpl_data is not None:
            print(squad_table(pick_player_clubs(fpl_data, watchlist)))
        return

    now = datetime.now(timezone.utc)
    today_text = now.strftime("%Y-%m-%d")

    # --date replays a past matchday (use it together with --force)
    date_option = get_option_value(arguments, "--date")
    if date_option is not None:
        try:
            datetime.strptime(date_option, "%Y-%m-%d")
        except ValueError:
            log("--date must look like 2026-11-08")
            return
        today_text = date_option
        log("Replaying fixtures for " + today_text)

    reset_run_caches()

    if "--admin-only" in arguments:
        if not force or ("--date" in arguments and date_option is None):
            raise SystemExit("Admin checks require --force and a valid date if supplied.")
        run_admin_check(watchlist, now, today_text, date_option is not None)
        return

    # who to run for, and what has already been sent to each of them
    multi = supabase_enabled()
    if not multi and (os.getenv("SUPABASE_URL") or os.getenv("SUPABASE_SERVICE_KEY")):
        raise SystemExit("Incomplete Supabase configuration. Check SUPABASE_URL and SUPABASE_SERVICE_KEY.")
    dry_run = False
    sent_by_user = {}
    if multi:
        users = load_subscribers(watchlist)
        if users is None:
            raise SystemExit("Could not load subscribers. No alerts were sent.")
        RUN_STATS["subscribers"] = len(users)
        log(str(len(users)) + " subscribers.")
        if force:
            # --force would otherwise message every subscriber
            dry_run = True
            log("--force with subscribers only prints, it never sends.")
        else:
            sent_by_user = load_sent_from_db(now)
    else:
        users = [{"id": "local", "watchlist": watchlist,
                  "webhook_url": os.getenv("DISCORD_WEBHOOK_URL", "")}]
        if not force:
            sent_by_user = {"local": load_sent()}

    # FPL data: which club each player is at, plus injury news
    fpl_data = get_json(FPL_URL + "/bootstrap-static/")

    if fpl_data is None:
        RUN_WARNINGS.add("FPL unavailable")
    elif multi and not force:
        def fetch_picks(team, week):
            return get_json(f"{FPL_URL}/entry/{team}/event/{week}/picks/")

        failures = squad_sync.refresh(users, fpl_data, fetch_picks, supabase_request)
        if failures:
            RUN_WARNINGS.add(f"{failures} squad updates deferred")

    # ESPN data: today's fixtures for every league anyone follows
    all_fixtures = get_all_fixtures(today_text, watchlist["leagues"])
    if len(all_fixtures) == 0:
        log("No relevant fixtures today.")

    total_sent = 0
    monitored = set()
    for index, user in enumerate(users):
        sent = sent_by_user.setdefault(user["id"], {})
        alerts = process_user(user, now, today_text, force, fpl_data,
                              all_fixtures, sent, index == 0)
        for match in filter_fixtures(all_fixtures, user["watchlist"]):
            monitored.add(match["id"])
        result = deliver_alerts(user, alerts, dry_run, remember=multi and not force)
        total_sent = total_sent + result["sent"]
        # Multi-user delivery saves confirmed sends immediately. Leave empty
        # results eligible for another check if data was temporarily missing.
        if not force and not multi:
            for key in result["handled"]:
                sent[key] = now.timestamp()
        if result["gone"] and multi and not dry_run:
            log("A webhook no longer exists, so that subscriber is paused.")
            deactivate_subscriber(user["id"])

    RUN_STATS["matches"] = len(monitored)
    RUN_STATS["pending"] = len(RUN_CACHE["pending"])
    if total_sent == 0:
        log("Nothing to send this run.")
    if not force:
        if multi:
            prune_sent_in_db(now)
        else:
            save_sent(sent_by_user["local"], now)

    log("Done.")


def monitored_run():
    """Only count normal checks in the dashboard, never demos or admin tests."""
    reset_run_caches()
    error = ""
    try:
        main()
        if RUN_WARNINGS:
            summary = ". ".join(sorted(RUN_WARNINGS))
            if "Discord delivery failed" in RUN_WARNINGS or "FPL unavailable" in RUN_WARNINGS:
                raise SystemExit(summary)
            log("::warning::" + summary)
    except SystemExit as exc:
        error = str(exc) if isinstance(exc.code, str) else "Pipeline stopped"
        raise
    except Exception as exc:
        error = "Unexpected " + type(exc).__name__
        raise
    finally:
        run_id = os.getenv("GITHUB_RUN_ID")
        if run_id and supabase_enabled() and len(sys.argv) == 1:
            status = "failed" if error else ("warning" if RUN_WARNINGS else "ok")
            row = dict(RUN_STATS, run_id=run_id, attempt=int(os.getenv("GITHUB_RUN_ATTEMPT", "1")),
                       status=status, detail=error or ". ".join(sorted(RUN_WARNINGS)))
            saved = supabase_request("POST", "pipeline_runs", body=row,
                                     prefer="resolution=ignore-duplicates,return=minimal")
            if saved is None:
                log("::warning::Could not save dashboard metrics. Check the pipeline_runs table.")


if __name__ == "__main__":
    monitored_run()
