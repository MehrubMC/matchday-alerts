"""
Matchday Lineup and Injury Alert Pipeline

Each time this script runs it does two checks:
  1. Pre-deadline: once the next FPL deadline is under 120 minutes away, send
     my squad's status and any injury news (and any team-news headlines that
     mention my players).
  2. Lineups: once a match is under 90 minutes from kickoff, look for the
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

Usage:
    python main.py                  normal run (what GitHub Actions does)
    python main.py --force          skip the timing windows (good for testing)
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
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

import demo_data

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


def log(text):
    """Print a message with the current UTC time in front of it."""
    print("[" + datetime.now(timezone.utc).strftime("%H:%M:%S") + "] " + text)


def load_watchlist(path="watchlist.json"):
    """Read watchlist.json (my players, clubs and leagues) into a dict."""
    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def get_json(url, params=None, extra_headers=None):
    """
    GET a URL and return the JSON. If anything goes wrong, log it and return
    None so one bad request can't crash the whole run.
    """
    headers = dict(HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    try:
        response = requests.get(url, headers=headers, params=params,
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

    wanted_clubs = watchlist.get("player_clubs", {})
    result = []
    for watch_name in watchlist["players"]:
        matches = []
        for player in fpl_data["elements"]:
            if name_matches(watch_name, player["web_name"]):
                matches.append(player)

        # if the name matches several players, use the club from watchlist.json
        # to pick one
        if watch_name in wanted_clubs:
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


def squad_table(player_clubs):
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
    for column in columns:
        width = max(table[column].str.len().max(), len(column)) + 2
        table[column] = table[column].str.ljust(width)
    text = table[columns].to_string(index=False, justify="left")
    return "\n".join(line.rstrip() for line in text.split("\n"))


def get_text(url):
    """GET a web page and return its HTML, or None if the request fails."""
    try:
        response = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.text
    except requests.exceptions.RequestException as error:
        log("Request failed for " + url + ": " + str(error))
        return None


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
                           watchlist=None, sent=None):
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
    log(gameweek + " deadline is in " + str(int(minutes_left)) + " minutes.")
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


def get_todays_fixtures(today_text, watchlist):
    """
    Fetch today's matches for every league in the watchlist. The result is
    cached for the day so all the runs only call ESPN once.
    """
    path = "cache/fixtures-" + today_text + ".json"
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)

    relevant = []
    failed = False
    for league in watchlist["leagues"]:
        # ESPN only accepts ONE date per request, in YYYYMMDD format
        data = get_json(ESPN_URL + "/" + league + "/scoreboard",
                        {"dates": today_text.replace("-", "")})
        if data is None:
            failed = True
            continue
        for fixture in parse_scoreboard(data, league):
            if is_relevant_fixture(fixture, watchlist):
                relevant.append(fixture)

    # don't cache a partial result, so a failed request gets retried next run
    if failed:
        return relevant

    os.makedirs("cache", exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(relevant, file)
    return relevant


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
    request fails.
    """
    data = get_json(ESPN_URL + "/" + fixture["league"] + "/summary",
                    {"event": fixture["id"]})
    if data is None:
        return []
    return parse_espn_rosters(data)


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
    path = "cache/apifootball-fixtures-" + today_text + ".json"
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)

    items = api_football_get("/fixtures", {"date": today_text})
    if items is None:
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
    there's no API key.
    """
    if not os.getenv("API_FOOTBALL_KEY"):
        return []
    api_fixtures = get_api_football_fixtures(today_text)
    fixture_id = find_api_fixture_id(api_fixtures, fixture)
    if fixture_id is None:
        log("Could not find this match in API-Football, skipping injuries.")
        return []
    items = api_football_get("/injuries", {"fixture": fixture_id})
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
                     today_text=None, sent=None):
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
    flags = find_fpl_flags(player_clubs)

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
            log("Lineups for " + name + " are not out yet.")
            continue

        club_injuries = []
        if is_club_fixture(fixture, watchlist):
            club_injuries = get_club_injuries(fixture, today_text, watchlist)

        message = build_lineup_message(fixture, lineups, flags, watchlist,
                                       player_clubs, club_injuries)
        alerts.append((key, message))
    return alerts


def send_discord(message):
    """
    Post a message to the Discord webhook. With no webhook set it prints the
    message instead, which is handy for testing.
    """
    url = os.getenv("DISCORD_WEBHOOK_URL")
    if not url:
        log("DISCORD_WEBHOOK_URL is not set, printing instead:")
        print(message)
        return False

    # Discord's limit is 2000 characters, so trim a little early to be safe
    if len(message) > 1900:
        message = message[:1900] + "..."

    try:
        response = requests.post(url, json={"content": message},
                                 timeout=TIMEOUT_SECONDS)
        # Discord answers 204 No Content when the webhook works
        if response.status_code in (200, 204):
            log("Alert sent to Discord.")
            return True
        log("Discord said " + str(response.status_code) + ": " + response.text)
        return False
    except requests.exceptions.RequestException as error:
        log("Could not reach Discord: " + str(error))
        return False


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


def main():
    """
    Entry point. Handles the command line options, then runs the pre-deadline
    and lineup checks and sends whatever alerts come out.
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

    # what has already been sent, so nothing goes out twice
    sent = {}
    if not force:
        sent = load_sent()

    alerts = []

    player_clubs = []
    # FPL data: which club each player is at, plus injury news
    fpl_data = get_json(FPL_URL + "/bootstrap-static/")
    if fpl_data is not None:
        player_clubs = pick_player_clubs(fpl_data, watchlist)
        alerts = alerts + run_early_injury_check(now, force, fpl_data,
                                                 player_clubs, watchlist, sent)

    # ESPN data: today's fixtures, then lineups for the ones coming up
    fixtures = get_todays_fixtures(today_text, watchlist)
    if len(fixtures) == 0:
        log("No relevant fixtures today.")
    alerts = alerts + run_lineup_check(fixtures, now, watchlist, force,
                                       player_clubs, today_text, sent)

    if len(alerts) == 0:
        log("Nothing to send this run.")
    for key, message in alerts:
        delivered = True
        if message != "":
            delivered = send_discord(message)
        # only remember it if it really went out (or there was nothing to send)
        if delivered and not force:
            sent[key] = now.timestamp()
    if not force:
        save_sent(sent, now)

    log("Done.")


if __name__ == "__main__":
    main()
