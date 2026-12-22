"""
Tests that use fake data, so no internet or API keys are needed.
Run them with:  python -m unittest test_pipeline.py -v
"""

import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import main

# a small fake watchlist so the tests don't depend on watchlist.json
WATCHLIST = {
    "clubs": [{"name": "Barcelona"}],
    "leagues": ["eng.1", "esp.1"],
    "player_league": "eng.1",
    "players": ["Haaland", "Groß", "Gibbs-White", "Walle Egeli"],
}

# fake fixtures in the same shape the ESPN parser produces
BARCA_FIXTURE = {"id": "1", "league": "esp.1", "timestamp": 1800000000,
                 "home": "Barcelona", "away": "Atletico Madrid"}
CITY_FIXTURE = {"id": "2", "league": "eng.1", "timestamp": 1800000000,
                "home": "Manchester City", "away": "Liverpool"}


# builds a fake lineup; names only, no slot numbers
def make_lineup(team_name, starters, subs):
    start_list = []
    for name in starters:
        start_list.append({"player": {"name": name}})
    sub_list = []
    for name in subs:
        sub_list.append({"player": {"name": name}})
    return {"team": {"name": team_name}, "formation": "4-3-3",
            "startXI": start_list, "substitutes": sub_list}


HAALAND = {"name": "Haaland", "team": "Man City", "status": "a", "news": "",
           "chance": None}


class TestNameMatching(unittest.TestCase):
    """
    Matching player and club names that different sites spell differently.
    """
    def test_short_name_matches(self):
        self.assertTrue(main.name_matches("Haaland", "E. Haaland"))

    def test_full_name_matches(self):
        self.assertTrue(main.name_matches("Haaland", "Erling Haaland"))

    def test_accents_and_eszett(self):
        self.assertTrue(main.name_matches("Groß", "Pascal Gross"))

    def test_hyphenated_name(self):
        self.assertTrue(main.name_matches("Gibbs-White", "Morgan Gibbs-White"))

    def test_two_word_name_uses_last_word(self):
        self.assertTrue(main.name_matches("Walle Egeli", "Walle Egeli"))

    def test_different_player_does_not_match(self):
        self.assertFalse(main.name_matches("Haaland", "Julian Alvarez"))

    def test_team_names_match_with_aliases(self):
        self.assertTrue(main.team_names_match("Man City", "Manchester City"))
        self.assertTrue(main.team_names_match("Spurs", "Tottenham Hotspur"))
        self.assertTrue(main.team_names_match("Brighton",
                                              "Brighton & Hove Albion"))
        self.assertFalse(main.team_names_match("Arsenal", "Chelsea"))


class TestEspnParsing(unittest.TestCase):
    """Turning ESPN's JSON into fixtures and lineups."""
    SCOREBOARD = {"events": [{
        "id": "401",
        "date": "2026-11-14T15:00Z",
        "competitions": [{"competitors": [
            {"homeAway": "home", "team": {"displayName": "Manchester City"}},
            {"homeAway": "away", "team": {"displayName": "Liverpool"}},
        ]}],
    }]}

    def test_scoreboard_is_parsed(self):
        fixtures = main.parse_scoreboard(self.SCOREBOARD, "eng.1")
        self.assertEqual(len(fixtures), 1)
        self.assertEqual(fixtures[0]["home"], "Manchester City")
        self.assertEqual(fixtures[0]["away"], "Liverpool")
        expected = datetime(2026, 11, 14, 15, 0,
                            tzinfo=timezone.utc).timestamp()
        self.assertEqual(fixtures[0]["timestamp"], expected)

    def test_odd_scoreboard_does_not_crash(self):
        self.assertEqual(main.parse_scoreboard({}, "eng.1"), [])
        self.assertEqual(main.parse_scoreboard({"events": [{"id": "1"}]},
                                               "eng.1"), [])

    def test_rosters_are_split_into_starters_and_subs(self):
        summary = {"rosters": [{
            "team": {"displayName": "Barcelona"},
            "formation": "4-3-3",
            "roster": [
                {"starter": True, "athlete": {"displayName": "Lamine Yamal"}},
                {"starter": False, "athlete": {"displayName": "Pedri"}},
            ],
        }]}
        lineups = main.parse_espn_rosters(summary)
        self.assertEqual(lineups[0]["team"]["name"], "Barcelona")
        self.assertEqual(len(lineups[0]["startXI"]), 1)
        self.assertEqual(len(lineups[0]["substitutes"]), 1)

    def test_lineup_not_announced_gives_empty_xi(self):
        summary = {"rosters": [{
            "team": {"displayName": "Barcelona"},
            "roster": [{"starter": True, "athlete": {"displayName": ""}}],
        }]}
        lineups = main.parse_espn_rosters(summary)
        self.assertEqual(lineups[0]["startXI"], [])


class TestRelevantFixtures(unittest.TestCase):
    """Deciding which matches are worth checking."""
    def test_all_fpl_league_matches_count(self):
        self.assertTrue(main.is_relevant_fixture(CITY_FIXTURE, WATCHLIST))

    def test_watched_club_in_other_league_counts(self):
        self.assertTrue(main.is_relevant_fixture(BARCA_FIXTURE, WATCHLIST))

    def test_unrelated_match_is_ignored(self):
        fixture = {"id": "3", "league": "esp.1", "timestamp": 1,
                   "home": "Sevilla", "away": "Getafe"}
        self.assertFalse(main.is_relevant_fixture(fixture, WATCHLIST))


class TestAlerts(unittest.TestCase):
    """What the lineup alert says for a match."""
    def test_watched_club_xi_is_shown(self):
        lineups = [make_lineup("Barcelona", ["Joan Garcia", "Gavi"], []),
                   make_lineup("Atletico Madrid", [], [])]
        message = main.build_lineup_message(BARCA_FIXTURE, lineups, [],
                                            WATCHLIST, [])
        self.assertIn("Lineup Alert: Barcelona vs Atletico Madrid", message)
        self.assertIn("Barcelona XI", message)
        self.assertIn("Gavi", message)

    def test_watched_player_on_bench_is_reported(self):
        lineups = [make_lineup("Manchester City", ["Phil Foden"],
                               ["Erling Haaland"])]
        message = main.build_lineup_message(CITY_FIXTURE, lineups, [],
                                            WATCHLIST, [HAALAND])
        self.assertIn("Haaland (Manchester City) is on the BENCH", message)

    def test_watched_player_starting_is_reported(self):
        lineups = [make_lineup("Manchester City", ["Erling Haaland"], [])]
        message = main.build_lineup_message(CITY_FIXTURE, lineups, [],
                                            WATCHLIST, [HAALAND])
        self.assertIn("Haaland (Manchester City) is STARTING", message)

    def test_injury_news_appears_for_the_matching_match(self):
        flag = {"name": "Haaland", "team": "Man City", "status": "d",
                "news": "Knock", "chance": 75}
        lineups = [make_lineup("Manchester City", ["Phil Foden"], [])]
        message = main.build_lineup_message(CITY_FIXTURE, lineups, [flag],
                                            WATCHLIST, [flag])
        self.assertIn("Knock", message)
        self.assertIn("75% chance", message)

    def test_injury_news_for_other_club_is_left_out(self):
        flag = {"name": "Palmer", "team": "Chelsea", "status": "i",
                "news": "Groin", "chance": 0}
        lineups = [make_lineup("Manchester City", ["Phil Foden"], [])]
        message = main.build_lineup_message(CITY_FIXTURE, lineups, [flag],
                                            WATCHLIST, [flag])
        self.assertNotIn("Groin", message)

    def test_nothing_relevant_gives_empty_message(self):
        lineups = [make_lineup("Manchester City", ["Phil Foden"], [])]
        message = main.build_lineup_message(CITY_FIXTURE, lineups, [],
                                            WATCHLIST, [])
        self.assertEqual(message, "")


class TestLeftOutOfSquad(unittest.TestCase):
    """Flagging my players who are missing from the whole matchday squad."""
    def test_player_missing_from_squad_is_flagged(self):
        lineups = [make_lineup("Manchester City", ["Phil Foden"],
                               ["Nico O'Reilly"])]
        message = main.build_lineup_message(CITY_FIXTURE, lineups, [],
                                            WATCHLIST, [HAALAND])
        self.assertIn("Haaland (Man City) is NOT in the matchday squad",
                      message)

    def test_unpublished_lineup_is_not_flagged(self):
        lineups = [make_lineup("Manchester City", [], [])]
        message = main.build_lineup_message(CITY_FIXTURE, lineups, [],
                                            WATCHLIST, [HAALAND])
        self.assertNotIn("NOT in the matchday squad", message)

    def test_player_from_other_club_is_ignored(self):
        lineups = [make_lineup("Manchester City", ["Phil Foden"], [])]
        chelsea_player = {"name": "Palmer", "team": "Chelsea", "status": "a",
                          "news": "", "chance": None}
        message = main.build_lineup_message(CITY_FIXTURE, lineups, [],
                                            WATCHLIST, [chelsea_player])
        self.assertNotIn("NOT in the matchday squad", message)


class TestFplLookup(unittest.TestCase):
    """Finding my players and their injury status in the FPL data."""
    FPL_DATA = {
        "teams": [{"id": 1, "name": "Man City"}, {"id": 2, "name": "Brighton"},
                  {"id": 3, "name": "Hull"}],
        "elements": [
            {"web_name": "Haaland", "team": 1, "status": "d",
             "news": "Knock", "chance_of_playing_next_round": 75},
            {"web_name": "Mendy", "team": 2, "status": "a", "news": "",
             "chance_of_playing_next_round": None},
            {"web_name": "Mendy", "team": 3, "status": "a", "news": "",
             "chance_of_playing_next_round": None},
        ],
    }

    def test_unique_player_gets_club_and_status(self):
        result = main.pick_player_clubs(self.FPL_DATA, {"players": ["Haaland"]})
        self.assertEqual(result[0]["team"], "Man City")
        self.assertEqual(result[0]["status"], "d")

    def test_ambiguous_name_is_skipped(self):
        result = main.pick_player_clubs(self.FPL_DATA, {"players": ["Mendy"]})
        self.assertEqual(result, [])

    def test_player_clubs_setting_fixes_ambiguity(self):
        wl = {"players": ["Mendy"], "player_clubs": {"Mendy": "Brighton"}}
        result = main.pick_player_clubs(self.FPL_DATA, wl)
        self.assertEqual(result[0]["team"], "Brighton")

    def test_only_unavailable_players_are_flagged(self):
        wl = {"players": ["Haaland", "Mendy"],
              "player_clubs": {"Mendy": "Brighton"}}
        clubs = main.pick_player_clubs(self.FPL_DATA, wl)
        flags = main.find_fpl_flags(clubs)
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["name"], "Haaland")


class TestClubInjuries(unittest.TestCase):
    """Club injuries from API-Football for watched clubs."""
    API_FIXTURES = [
        {"id": 11, "home": "Real Madrid", "away": "Getafe"},
        {"id": 12, "home": "FC Barcelona", "away": "Atletico Madrid"},
    ]
    INJURIES = [
        {"player": {"name": "Pedri", "type": "Missing Fixture",
                    "reason": "Knock"},
         "team": {"name": "Barcelona"}},
        {"player": {"name": "Some Guy", "type": "Missing Fixture",
                    "reason": "Illness"},
         "team": {"name": "Atletico Madrid"}},
    ]

    def test_match_is_found_by_team_names(self):
        self.assertEqual(main.find_api_fixture_id(self.API_FIXTURES,
                                                  BARCA_FIXTURE), 12)

    def test_unknown_match_gives_none(self):
        other = {"home": "Sevilla", "away": "Girona"}
        self.assertIsNone(main.find_api_fixture_id(self.API_FIXTURES, other))

    def test_only_watched_club_injuries_are_kept(self):
        kept = main.filter_club_injuries(self.INJURIES, WATCHLIST)
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["player"]["name"], "Pedri")

    def test_injuries_show_up_in_the_alert(self):
        kept = main.filter_club_injuries(self.INJURIES, WATCHLIST)
        lineups = [make_lineup("Barcelona", ["Joan Garcia"], [])]
        message = main.build_lineup_message(BARCA_FIXTURE, lineups, [],
                                            WATCHLIST, [], kept)
        self.assertIn("Pedri (Barcelona): Missing Fixture - Knock", message)
        self.assertNotIn("Some Guy", message)

    def test_no_api_key_means_no_injuries_and_no_crash(self):
        old_key = os.environ.pop("API_FOOTBALL_KEY", None)
        try:
            result = main.get_club_injuries(BARCA_FIXTURE, "2026-11-11",
                                            WATCHLIST)
            self.assertEqual(result, [])
        finally:
            if old_key is not None:
                os.environ["API_FOOTBALL_KEY"] = old_key


# builds a starting XI where the list order is ESPN's slot order (1 =
# goalkeeper)
def make_xi(names):
    xi = []
    for number, name in enumerate(names):
        xi.append({"player": {"name": name}, "place": number + 1})
    return xi


# Barcelona's lineup in slot order: goalkeeper, then slots 2 to 11 on ESPN's
# grid
FULL_XI = make_xi(["Joan Garcia", "Eric Garcia", "Joao Cancelo", "Marc Bernal",
                   "Frenkie de Jong", "Gerard Martin", "Fermin Lopez", "Pedri",
                   "Raphinha", "Lamine Yamal", "Karim Adeyemi"])

# a 4-2-3-1 lineup in slot order
LIVERPOOL_XI = make_xi(["Alisson Becker", "Jeremie Araujo", "Milos Kerkez",
                        "Alexis Mac Allister", "Jeremy Jacquet",
                        "Virgil van Dijk", "Rayan Barcola",
                        "Dominik Szoboszlai", "Alexander Isak",
                        "Florian Wirtz", "Rio Ngumoha"])


class TestFormationDrawing(unittest.TestCase):
    """Drawing the XI in its formation."""
    def test_short_name_uses_last_word(self):
        self.assertEqual(main.short_name("Lamine Yamal"), "Yamal")
        self.assertEqual(main.short_name("Gavi"), "Gavi")
        self.assertEqual(main.short_name("Frenkie de Jong"), "de Jong")

    def test_barcelona_433_is_drawn_left_to_right(self):
        shape = main.draw_formation("Barcelona", "4-3-3", FULL_XI)
        lines = shape.split("\n")
        self.assertEqual(lines[3].split(), ["Adeyemi", "Raphinha", "Yamal"])
        self.assertEqual(lines[4].split(), ["Pedri", "Lopez", "Bernal"])
        self.assertEqual(lines[5].split(),
                         ["Cancelo", "Martin", "de", "Jong", "Garcia"])
        self.assertEqual(lines[6].strip(), "Garcia")

    def test_liverpool_4231_is_drawn_left_to_right(self):
        shape = main.draw_formation("Liverpool", "4-2-3-1", LIVERPOOL_XI)
        lines = shape.split("\n")
        self.assertEqual(lines[3].strip(), "Isak")
        self.assertEqual(lines[4].split(), ["Ngumoha", "Wirtz", "Barcola"])
        self.assertEqual(lines[5].split(),
                         ["Mac", "Allister", "Szoboszlai"])
        self.assertEqual(lines[6].split(),
                         ["Kerkez", "van", "Dijk", "Jacquet", "Araujo"])
        self.assertEqual(lines[7].strip(), "Becker")

    def test_barcelona_4141_is_drawn_in_rows(self):
        xi = make_xi(["Joan Garcia", "Jules Kounde", "Gerard Martin", "Rodri",
                      "Pau Cubarsi", "Eric Garcia", "Karim Adeyemi",
                      "Fermin Lopez", "Raphinha", "Dani Olmo",
                      "Anthony Gordon"])
        lines = main.draw_formation("Barcelona", "4-1-4-1", xi).split("\n")
        self.assertEqual(lines[3].strip(), "Raphinha")
        self.assertEqual(sorted(lines[4].split()),
                         ["Adeyemi", "Gordon", "Lopez", "Olmo"])
        self.assertEqual(lines[5].strip(), "Rodri")
        self.assertEqual(lines[6].split(),
                         ["Martin", "Garcia", "Cubarsi", "Kounde"])
        self.assertEqual(lines[7].strip(), "Garcia")

    def test_formation_without_a_layout_is_not_drawn(self):
        self.assertEqual(main.draw_formation("Barcelona", "4-4-2", FULL_XI), "")

    def test_lineup_with_missing_places_is_not_drawn(self):
        no_places = []
        for entry in FULL_XI:
            no_places.append({"player": entry["player"]})
        self.assertEqual(main.draw_formation("Barcelona", "4-3-3", no_places),
                         "")

    def test_incomplete_lineup_is_not_drawn(self):
        self.assertEqual(main.draw_formation("Barcelona", "4-3-3",
                                             FULL_XI[:5]), "")

    def test_odd_formation_is_not_drawn(self):
        self.assertEqual(main.draw_formation("Barcelona", "?", FULL_XI), "")

    def test_alert_uses_the_drawing_for_a_full_xi(self):
        lineup = {"team": {"name": "Barcelona"}, "formation": "4-3-3",
                  "startXI": FULL_XI, "substitutes": []}
        message = main.build_lineup_message(BARCA_FIXTURE, [lineup], [],
                                            WATCHLIST, [])
        self.assertIn("```", message)
        self.assertIn("Yamal", message)

    def test_espn_places_put_starters_in_order(self):
        summary = {"rosters": [{
            "team": {"displayName": "Barcelona"}, "formation": "4-3-3",
            "roster": [
                {"starter": True, "formationPlace": "2",
                 "athlete": {"displayName": "Jules Kounde"}},
                {"starter": True, "formationPlace": "1",
                 "athlete": {"displayName": "Joan Garcia"}},
            ],
        }]}
        lineups = main.parse_espn_rosters(summary)
        self.assertEqual(lineups[0]["startXI"][0]["player"]["name"],
                         "Joan Garcia")


class TestWatchedMarkers(unittest.TestCase):
    """The * that marks my players in a drawing."""
    def test_watched_player_gets_a_star(self):
        shape = main.draw_formation("Barcelona", "4-3-3", FULL_XI, ["Yamal"])
        self.assertIn("Yamal*", shape)
        self.assertNotIn("Pedri*", shape)
        self.assertIn("* = on your watchlist", shape)

    def test_no_legend_when_nobody_is_watched(self):
        shape = main.draw_formation("Barcelona", "4-3-3", FULL_XI)
        self.assertNotIn("watchlist", shape)

    def test_team_with_watched_player_gets_a_drawing(self):
        city_xi = make_xi(["Trafford", "Lewis", "O'Reilly", "Gonzalez", "Dias",
                           "Gvardiol", "Silva", "Reijnders", "Marmoush",
                           "Foden", "Jeremy Doku"])
        lineup = {"team": {"name": "Manchester City"}, "formation": "4-2-3-1",
                  "startXI": city_xi, "substitutes": []}
        doku = {"name": "Doku", "team": "Man City", "status": "a", "news": "",
                "chance": None}
        message = main.build_lineup_message(CITY_FIXTURE, [lineup], [],
                                            WATCHLIST, [doku])
        self.assertIn("```", message)
        self.assertIn("Doku*", message)

    def test_team_without_watched_players_is_not_drawn(self):
        lineup = {"team": {"name": "Manchester City"}, "formation": "4-3-3",
                  "startXI": FULL_XI, "substitutes": []}
        message = main.build_lineup_message(CITY_FIXTURE, [lineup], [],
                                            WATCHLIST, [])
        self.assertEqual(message, "")


class TestBench(unittest.TestCase):
    """The bench list under each drawing."""
    BENCH = make_xi(["Wojciech Szczesny", "Eric Garcia", "Gavi"])

    def test_bench_is_listed_under_the_shape(self):
        shape = main.draw_formation("Barcelona", "4-3-3", FULL_XI, [],
                                    self.BENCH)
        self.assertIn("Bench: Szczesny, Garcia, Gavi", shape)

    def test_watched_bench_player_gets_a_star(self):
        shape = main.draw_formation("Barcelona", "4-3-3", FULL_XI, ["Gavi"],
                                    self.BENCH)
        self.assertIn("Gavi*", shape)
        self.assertIn("* = on your watchlist", shape)

    def test_empty_bench_adds_no_bench_line(self):
        shape = main.draw_formation("Barcelona", "4-3-3", FULL_XI, [], [])
        self.assertNotIn("Bench", shape)

    def test_long_bench_wraps_inside_the_block(self):
        many = make_xi(["Player Numberone", "Player Numbertwo",
                        "Player Numberthree", "Player Numberfour",
                        "Player Numberfive", "Player Numbersix"])
        shape = main.draw_formation("Barcelona", "4-3-3", FULL_XI, [], many)
        for line in shape.split("\n"):
            self.assertLessEqual(len(line), 42)

    def test_bench_shows_when_formation_cannot_be_drawn(self):
        lineup = {"team": {"name": "Barcelona"}, "formation": "4-3-3",
                  "startXI": FULL_XI[:3], "substitutes": self.BENCH}
        message = main.build_lineup_message(BARCA_FIXTURE, [lineup], [],
                                            WATCHLIST, [])
        self.assertIn("Bench: Szczesny, Garcia, Gavi", message)


# fake squad used for the pandas table tests
SQUAD = [
    {"name": "Raya", "team": "Arsenal", "status": "a", "news": "", "chance": None},
    {"name": "Palmer", "team": "Chelsea", "status": "i",
     "news": "Groin injury", "chance": 0},
    {"name": "Doku", "team": "Man City", "status": "d",
     "news": "Knock", "chance": 75},
]

# a tiny fake team-news page for the BeautifulSoup tests
NEWS_HTML = """
<ul class="news">
  <li><a href="/a">Haaland is back in training</a></li>
  <li><a href="https://other.com/b">Transfer rumours about a new winger</a></li>
  <li>Palmer's injury update: out for two games</li>
</ul>
"""


class TestSquadTable(unittest.TestCase):
    """The pandas table of my squad's status."""

    def test_injured_players_come_first(self):
        lines = main.squad_table(SQUAD).split("\n")
        self.assertIn("Palmer", lines[1])
        self.assertIn("Doku", lines[2])
        self.assertIn("Raya", lines[3])

    def test_table_has_a_header_and_chance_column(self):
        lines = main.squad_table(SQUAD).split("\n")
        self.assertEqual(lines[0].split(), ["Player", "Club", "Status", "Chance"])
        self.assertIn("75%", lines[2])
        self.assertTrue(lines[3].endswith("-"))

    def test_columns_line_up(self):
        lines = main.squad_table(SQUAD).split("\n")
        club_start = lines[0].index("Club")
        self.assertEqual(lines[1].index("Chelsea"), club_start)
        self.assertEqual(lines[2].index("Man City"), club_start)
        self.assertEqual(lines[3].index("Arsenal"), club_start)

    def test_empty_squad_gives_empty_text(self):
        self.assertEqual(main.squad_table([]), "")

    def test_deadline_message_has_table_and_details(self):
        flags = main.find_fpl_flags(SQUAD)
        message = main.build_deadline_message("Gameweek 12", flags,
                                              main.squad_table(SQUAD))
        self.assertIn("Gameweek 12", message)
        self.assertIn("```", message)
        self.assertIn("Palmer (Chelsea) [0% chance]: Groin injury", message)


class TestNewsScraping(unittest.TestCase):
    """Reading team-news headlines with BeautifulSoup."""

    def test_only_headlines_with_my_players_are_kept(self):
        wl = dict(WATCHLIST)
        wl["players"] = ["Haaland", "Palmer"]
        mentions = main.find_news_mentions(NEWS_HTML, "ul.news li",
                                           "https://example.com/news", wl)
        self.assertEqual(len(mentions), 2)
        self.assertIn("Haaland is back in training", mentions[0])

    def test_relative_links_are_made_absolute(self):
        mentions = main.find_news_mentions(NEWS_HTML, "ul.news li",
                                           "https://example.com/news",
                                           WATCHLIST)
        self.assertIn("<https://example.com/a>", mentions[0])

    def test_headline_without_a_link_still_counts(self):
        wl = dict(WATCHLIST)
        wl["players"] = ["Palmer"]
        mentions = main.find_news_mentions(NEWS_HTML, "ul.news li",
                                           "https://example.com/news", wl)
        self.assertEqual(len(mentions), 1)
        self.assertNotIn("<", mentions[0])

    def test_possessive_and_punctuation_do_not_hide_a_name(self):
        html = "<p>Palmer's knock is not serious.</p>"
        wl = dict(WATCHLIST)
        wl["players"] = ["Palmer"]
        self.assertEqual(len(main.find_news_mentions(html, "p", "https://x.com",
                                                     wl)), 1)

    def test_rss_titles_have_no_cdata_junk(self):
        rss = "<item><title><![CDATA[Haaland fit for derby]]></title></item>"
        wl = dict(WATCHLIST)
        wl["players"] = ["Haaland"]
        mentions = main.find_news_mentions(rss, "item title",
                                           "https://x.com", wl)
        self.assertEqual(mentions, ["Haaland fit for derby"])

    def test_page_with_no_matches_gives_nothing(self):
        html = "<ul class='news'><li>Weather looks good</li></ul>"
        self.assertEqual(main.find_news_mentions(html, "ul.news li",
                                                 "https://x.com", WATCHLIST), [])

    def test_pages_in_watchlist_json_are_complete(self):
        real = main.load_watchlist("watchlist.json")
        for page in real["news_pages"]:
            self.assertTrue(page["url"].startswith("https://"))
            self.assertTrue(page["name"])
            self.assertTrue(page["selector"])

    def test_no_pages_set_up_means_no_requests(self):
        self.assertEqual(main.scan_news_pages(WATCHLIST), [])


NOW = datetime(2026, 11, 14, 13, 0, tzinfo=timezone.utc)


def make_fixture(minutes_from_now, fixture_id="9"):
    kickoff = NOW.timestamp() + minutes_from_now * 60
    return {"id": fixture_id, "league": "eng.1", "timestamp": kickoff,
            "home": "Manchester City", "away": "Liverpool"}


def make_full_lineups(haaland_on_bench):
    city_subs = []
    if haaland_on_bench:
        city_subs = ["Erling Haaland"]
    return [make_lineup("Manchester City", ["Phil Foden"], city_subs),
            make_lineup("Liverpool", ["Mohamed Salah"], [])]


class TestMissedRuns(unittest.TestCase):
    """Late lineups, skipped runs, and never sending the same alert twice."""

    def test_lineups_are_out_needs_every_team(self):
        self.assertTrue(main.lineups_are_out(make_full_lineups(True)))
        half = [make_lineup("Manchester City", ["Phil Foden"], []),
                make_lineup("Liverpool", [], [])]
        self.assertFalse(main.lineups_are_out(half))
        self.assertFalse(main.lineups_are_out([]))

    def test_alert_is_built_once_the_lineup_is_out(self):
        with patch("main.fetch_lineups", return_value=make_full_lineups(True)):
            alerts = main.run_lineup_check([make_fixture(80)], NOW, WATCHLIST,
                                           False, [HAALAND], "2026-11-14", {})
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0][0], "lineup:9")
        self.assertIn("Haaland", alerts[0][1])

    def test_lineup_not_out_yet_means_try_again_next_run(self):
        empty = [make_lineup("Manchester City", [], []),
                 make_lineup("Liverpool", [], [])]
        with patch("main.fetch_lineups", return_value=empty):
            alerts = main.run_lineup_check([make_fixture(80)], NOW, WATCHLIST,
                                           False, [HAALAND], "2026-11-14", {})
        self.assertEqual(alerts, [])

    def test_a_late_lineup_still_gets_picked_up(self):
        with patch("main.fetch_lineups", return_value=make_full_lineups(True)):
            alerts = main.run_lineup_check([make_fixture(20)], NOW, WATCHLIST,
                                           False, [HAALAND], "2026-11-14", {})
        self.assertEqual(len(alerts), 1)

    def test_handled_match_is_not_fetched_again(self):
        with patch("main.fetch_lineups") as fetch:
            alerts = main.run_lineup_check([make_fixture(80)], NOW, WATCHLIST,
                                           False, [HAALAND], "2026-11-14",
                                           {"lineup:9": 1.0})
            self.assertEqual(alerts, [])
            fetch.assert_not_called()

    def test_matches_too_far_away_or_already_started_are_skipped(self):
        with patch("main.fetch_lineups") as fetch:
            far = main.run_lineup_check([make_fixture(240)], NOW, WATCHLIST,
                                        False, [HAALAND], "2026-11-14", {})
            started = main.run_lineup_check([make_fixture(-5)], NOW, WATCHLIST,
                                            False, [HAALAND], "2026-11-14", {})
            self.assertEqual(far, [])
            self.assertEqual(started, [])
            fetch.assert_not_called()

    def test_irrelevant_lineup_is_marked_handled_with_no_message(self):
        with patch("main.fetch_lineups", return_value=make_full_lineups(True)):
            alerts = main.run_lineup_check([make_fixture(80)], NOW, WATCHLIST,
                                           False, [], "2026-11-14", {})
        self.assertEqual(alerts, [("lineup:9", "")])

    def test_force_ignores_the_memory_and_the_timing(self):
        with patch("main.fetch_lineups", return_value=make_full_lineups(True)):
            alerts = main.run_lineup_check([make_fixture(500)], NOW, WATCHLIST,
                                           True, [HAALAND], "2026-11-14",
                                           {"lineup:9": 1.0})
        self.assertEqual(len(alerts), 1)


class TestDeadlineCheck(unittest.TestCase):
    """The pre-deadline alert goes out once per gameweek."""

    FPL = {"events": [{"is_next": True, "name": "Gameweek 12",
                       "deadline_time": "2026-11-14T15:00:00Z"}]}
    HURT = [{"name": "Doku", "team": "Man City", "status": "d",
             "news": "Knock", "chance": 75}]

    @patch("main.get_json")
    def test_squad_report(self, fetch):
        main.reset_run_caches()
        self.addCleanup(main.reset_run_caches)
        data = {"events": [dict(self.FPL["events"][0], id=12)],
                "teams": [{"id": 1, "name": "Man City"},
                          {"id": 2, "name": "Chelsea", "short_name": "CHE"}]}
        fetch.return_value = [{"team_h": 1, "team_a": 2}, {"team_h": 2, "team_a": 1}]
        start = NOW.replace(day=13, hour=15, minute=0)
        fit = [dict(self.HURT[0], status="a", chance=None, news="")]
        report = main.run_squad_report
        self.assertFalse(report(start.replace(hour=14), data, fit, {}))
        self.assertFalse(report(start.replace(day=14, hour=13), data, fit, {}))
        self.assertFalse(report(start, data, [], {}))
        fetch.assert_not_called()
        [(key, message)] = report(start, data, fit, {})
        self.assertIn("1 available", message)
        self.assertIn("CHE (H), CHE (A)", message)
        self.assertFalse(report(start, data, fit, {key: 1}))
        [(other_key, warning)] = report(start, data, self.HURT, {})
        self.assertIn("Knock", warning)
        self.assertIn("75%", warning)
        fetch.assert_called_once()
        self.assertTrue(main.run_early_injury_check(
            NOW, False, data, self.HURT, sent={other_key: 1}))

    def test_report_without_fixtures(self):
        [(key, message)] = main.run_squad_report(
            NOW.replace(hour=8), self.FPL, self.HURT, {})
        self.assertIn("Opponent data unavailable", message)
        self.assertIn("Doku", message)

    def test_alert_goes_out_inside_the_two_hour_window(self):
        alerts = main.run_early_injury_check(NOW, False, self.FPL, self.HURT)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0][0], "deadline:Gameweek 12")

    def test_it_only_goes_out_once(self):
        alerts = main.run_early_injury_check(
            NOW, False, self.FPL, self.HURT, None,
            {"deadline:Gameweek 12": 1.0})
        self.assertEqual(alerts, [])

    def test_too_early_gives_nothing(self):
        early = NOW.replace(hour=8)
        self.assertEqual(
            main.run_early_injury_check(early, False, self.FPL, self.HURT), [])

    def test_nothing_to_report_gives_nothing(self):
        fit = [{"name": "Doku", "team": "Man City", "status": "a", "news": "",
                "chance": None}]
        self.assertEqual(
            main.run_early_injury_check(NOW, False, self.FPL, fit), [])


class TestSentMemory(unittest.TestCase):
    """The file that remembers which alerts already went out."""

    def test_missing_file_gives_an_empty_memory(self):
        self.assertEqual(main.load_sent("/tmp/does-not-exist/sent.json"), {})

    def test_what_was_saved_comes_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state", "sent.json")
            main.save_sent({"lineup:9": NOW.timestamp()}, NOW, path)
            self.assertEqual(main.load_sent(path),
                             {"lineup:9": NOW.timestamp()})

    def test_old_entries_are_dropped(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "sent.json")
            old = NOW.timestamp() - 5 * 24 * 60 * 60
            main.save_sent({"lineup:1": old, "lineup:2": NOW.timestamp()},
                           NOW, path)
            self.assertEqual(list(main.load_sent(path)), ["lineup:2"])

    def test_a_broken_file_is_treated_as_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "sent.json")
            with open(path, "w") as file:
                file.write("not json")
            self.assertEqual(main.load_sent(path), {})


class TestHeadlineRule(unittest.TestCase):
    """A surname alone isn't enough when I know the player's club or first name."""

    PALMER = [{"name": "Palmer", "first_name": "Cole", "team": "Chelsea",
               "status": "a", "news": "", "chance": None}]
    WL = {"players": ["Palmer"]}

    def check(self, headline):
        html = "<p>" + headline + "</p>"
        return main.find_news_mentions(html, "p", "https://x.com", self.WL,
                                       self.PALMER)

    def test_surname_alone_is_not_enough(self):
        self.assertEqual(self.check("Palmer wins the county darts final"), [])

    def test_surname_plus_club_counts(self):
        self.assertEqual(len(self.check("Chelsea's Palmer ruled out")), 1)

    def test_surname_plus_first_name_counts(self):
        self.assertEqual(len(self.check("Cole Palmer returns to training")), 1)

    def test_club_nicknames_count_too(self):
        city = [{"name": "Haaland", "first_name": "Erling", "team": "Man City",
                 "status": "a", "news": "", "chance": None}]
        html = "<p>Manchester City striker Haaland is fit</p>"
        found = main.find_news_mentions(html, "p", "https://x.com",
                                        {"players": ["Haaland"]}, city)
        self.assertEqual(len(found), 1)

    def test_unknown_player_falls_back_to_the_surname(self):
        html = "<p>Palmer wins the county darts final</p>"
        found = main.find_news_mentions(html, "p", "https://x.com", self.WL, [])
        self.assertEqual(len(found), 1)

    def test_club_words_include_the_alias(self):
        words = main.club_words("Man City")
        self.assertIn("manchester", words)
        self.assertNotIn("man", words)


class FakeResponse:
    """A stand-in for a requests response."""

    def __init__(self, status_code=200, text="", data=None):
        self.status_code = status_code
        self.text = text
        self._data = data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise main.requests.exceptions.HTTPError(str(self.status_code))

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


CONFIG = {"leagues": ["eng.1", "esp.1"], "player_league": "eng.1",
          "news_pages": []}


class TestSubscribers(unittest.TestCase):
    """Loading people who signed up on the website."""

    def test_settings_become_a_watchlist(self):
        settings = {"players": ["Haaland"], "clubs": ["Barcelona"],
                    "player_clubs": {"Haaland": "Man City"}}
        wl = main.build_user_watchlist(settings, CONFIG)
        self.assertEqual(wl["clubs"], [{"name": "Barcelona"}])
        self.assertEqual(wl["players"], ["Haaland"])
        self.assertEqual(wl["leagues"], ["eng.1", "esp.1"])
        self.assertEqual(wl["player_clubs"], {"Haaland": "Man City"})

    def test_missing_settings_give_an_empty_watchlist(self):
        wl = main.build_user_watchlist({}, CONFIG)
        self.assertEqual(wl["players"], [])
        self.assertEqual(wl["clubs"], [])

    def test_people_with_nothing_to_watch_are_skipped(self):
        rows = [
            {"id": "a", "webhook_url": "https://hook/a",
             "settings": {"players": ["Haaland"], "clubs": []}},
            {"id": "b", "webhook_url": "https://hook/b",
             "settings": {"players": [], "clubs": []}},
            {"id": "c", "webhook_url": "https://hook/c", "settings": None},
        ]
        with patch("main.supabase_get_all", return_value=rows):
            users = main.load_subscribers(CONFIG)
        self.assertEqual([u["id"] for u in users], ["a"])
        self.assertEqual(users[0]["webhook_url"], "https://hook/a")

    def test_unreachable_database_gives_none(self):
        with patch("main.supabase_get_all", return_value=None):
            self.assertIsNone(main.load_subscribers(CONFIG))


class TestSupabaseCalls(unittest.TestCase):
    """The small helpers that talk to Supabase's REST API."""

    ENV = {"SUPABASE_URL": "https://x.supabase.co/",
           "SUPABASE_SERVICE_KEY": "secret"}

    def test_multi_user_mode_needs_both_settings(self):
        with patch.dict(os.environ, self.ENV):
            self.assertTrue(main.supabase_enabled())
        with patch.dict(os.environ, {"SUPABASE_URL": "https://x"}, clear=True):
            self.assertFalse(main.supabase_enabled())

    def test_request_sends_the_key_and_returns_json(self):
        with patch.dict(os.environ, self.ENV), patch(
                "main.requests.request",
                return_value=FakeResponse(200, "[1]", [1])) as call:
            result = main.supabase_request("GET", "subscribers", {"a": "b"})
        self.assertEqual(result, [1])
        args, kwargs = call.call_args
        self.assertEqual(args[1], "https://x.supabase.co/rest/v1/subscribers")
        self.assertEqual(kwargs["headers"]["apikey"], "secret")

    def test_new_style_secret_keys_are_only_sent_as_apikey(self):
        env = {"SUPABASE_URL": "https://x.supabase.co",
               "SUPABASE_SERVICE_KEY": "sb_secret_abc"}
        with patch.dict(os.environ, env), patch(
                "main.requests.request",
                return_value=FakeResponse(200, "[]", [])) as call:
            main.supabase_request("GET", "subscribers")
        headers = call.call_args[1]["headers"]
        self.assertEqual(headers["apikey"], "sb_secret_abc")
        self.assertNotIn("Authorization", headers)

    def test_empty_body_gives_an_empty_list(self):
        with patch.dict(os.environ, self.ENV), patch(
                "main.requests.request", return_value=FakeResponse(201, "")):
            self.assertEqual(main.supabase_request("POST", "sent_alerts"), [])

    def test_failed_request_gives_none(self):
        with patch.dict(os.environ, self.ENV), patch(
                "main.requests.request", return_value=FakeResponse(500, "no")):
            self.assertIsNone(main.supabase_request("GET", "subscribers"))

    def test_get_all_keeps_asking_until_a_short_page(self):
        pages = [[{"n": i} for i in range(1000)], [{"n": 1}, {"n": 2}]]
        with patch("main.supabase_request", side_effect=pages) as call:
            rows = main.supabase_get_all("subscribers", {})
        self.assertEqual(len(rows), 1002)
        self.assertEqual(call.call_args_list[1][0][2]["offset"], "1000")

    def test_sent_alerts_are_grouped_by_person(self):
        rows = [{"subscriber_id": "a", "key": "lineup:1",
                 "sent_at": "2026-12-05T14:45:00+00:00"},
                {"subscriber_id": "a", "key": "deadline:GW1",
                 "sent_at": "2026-12-05T04:00:00.123456+00:00"},
                {"subscriber_id": "b", "key": "lineup:1",
                 "sent_at": "2026-12-05T14:45:00Z"}]
        with patch("main.supabase_get_all", return_value=rows):
            sent = main.load_sent_from_db(NOW)
        self.assertEqual(sorted(sent["a"]), ["deadline:GW1", "lineup:1"])
        self.assertIn("lineup:1", sent["b"])


class TestWebhooks(unittest.TestCase):
    """Sending to a Discord webhook and reading what comes back."""

    def test_204_means_sent(self):
        with patch("main.requests.post", return_value=FakeResponse(204)):
            self.assertEqual(main.send_to_webhook("https://h", "hi"), "ok")

    def test_deleted_webhook_is_reported_as_gone(self):
        with patch("main.requests.post", return_value=FakeResponse(404, "x")):
            self.assertEqual(main.send_to_webhook("https://h", "hi"), "gone")

    def test_rate_limit_is_just_a_failure(self):
        with patch("main.requests.post", return_value=FakeResponse(429, "x")):
            self.assertEqual(main.send_to_webhook("https://h", "hi"), "failed")

    def test_network_error_is_a_failure(self):
        error = main.requests.exceptions.ConnectionError("down")
        with patch("main.requests.post", side_effect=error):
            self.assertEqual(main.send_to_webhook("https://h", "hi"), "failed")

    def test_long_messages_are_trimmed(self):
        with patch("main.requests.post",
                   return_value=FakeResponse(204)) as call:
            main.send_to_webhook("https://h", "x" * 3000)
        self.assertLess(len(call.call_args[1]["json"]["content"]), 2000)

    def test_delivery_stops_when_the_webhook_is_gone(self):
        user = {"id": "a", "webhook_url": "https://h"}
        with patch("main.send_to_webhook", return_value="gone") as call:
            result = main.deliver_alerts(user, [("k1", "one"), ("k2", "two")])
        self.assertTrue(result["gone"])
        self.assertEqual(result["handled"], [])
        self.assertEqual(call.call_count, 1)

    def test_empty_messages_are_handled_without_sending(self):
        user = {"id": "a", "webhook_url": "https://h"}
        with patch("main.send_to_webhook") as call:
            result = main.deliver_alerts(user, [("k1", "")])
        self.assertEqual(result["handled"], ["k1"])
        call.assert_not_called()

    def test_dry_run_sends_nothing_and_remembers_nothing(self):
        user = {"id": "a", "webhook_url": "https://h"}
        with patch("main.send_to_webhook") as call:
            result = main.deliver_alerts(user, [("k1", "text")], True)
        self.assertEqual(result["handled"], [])
        call.assert_not_called()


class TestSharedFetching(unittest.TestCase):
    """Everyone shares one request per page, lineup and league."""

    def setUp(self):
        main.reset_run_caches()

    def test_a_lineup_is_fetched_once_for_everyone(self):
        fixture = make_fixture(60)
        data = {"rosters": []}
        with patch("main.get_json", return_value=data) as call:
            main.fetch_lineups(fixture)
            main.fetch_lineups(fixture)
            main.fetch_lineups(fixture)
        self.assertEqual(call.call_count, 1)

    def test_a_news_page_is_fetched_once(self):
        with patch("main.requests.get",
                   return_value=FakeResponse(200, "<p>hi</p>")) as call:
            main.get_text("https://news.example/feed")
            main.get_text("https://news.example/feed")
        self.assertEqual(call.call_count, 1)

    def test_leagues_are_cached_for_the_day(self):
        board = {"events": [{"id": "1", "date": "2026-11-14T15:00Z",
                             "competitions": [{"competitors": [
                                 {"homeAway": "home",
                                  "team": {"displayName": "Arsenal"}},
                                 {"homeAway": "away",
                                  "team": {"displayName": "Chelsea"}}]}]}]}
        start = os.getcwd()
        with tempfile.TemporaryDirectory() as folder:
            os.chdir(folder)
            try:
                with patch("main.get_json", return_value=board) as call:
                    first = main.get_all_fixtures("2026-11-14", ["eng.1"])
                    second = main.get_all_fixtures("2026-11-14", ["eng.1"])
                self.assertEqual(call.call_count, 1)
                self.assertEqual(first, second)
                self.assertEqual(first[0]["home"], "Arsenal")
            finally:
                os.chdir(start)

    def test_a_failed_league_is_retried_next_time(self):
        start = os.getcwd()
        with tempfile.TemporaryDirectory() as folder:
            os.chdir(folder)
            try:
                with patch("main.get_json", return_value=None) as call:
                    self.assertEqual(
                        main.get_all_fixtures("2026-11-14", ["eng.1"]), [])
                    main.get_all_fixtures("2026-11-14", ["eng.1"])
                self.assertEqual(call.call_count, 2)
            finally:
                os.chdir(start)

    def test_fixtures_are_filtered_per_person(self):
        city = make_fixture(60)
        other = {"id": "5", "league": "esp.1", "timestamp": 1,
                 "home": "Sevilla", "away": "Getafe"}
        barca = {"id": "6", "league": "esp.1", "timestamp": 1,
                 "home": "Barcelona", "away": "Celta Vigo"}
        wl = {"clubs": [{"name": "Barcelona"}], "player_league": "eng.1"}
        kept = main.filter_fixtures([city, other, barca], wl)
        self.assertEqual([f["id"] for f in kept], ["9", "6"])


FPL_FOR_USERS = {
    "events": [{"is_next": True, "name": "Gameweek 15",
                "deadline_time": "2030-01-01T00:00:00Z"}],
    "teams": [{"id": 1, "name": "Man City"}, {"id": 2, "name": "Chelsea"}],
    "elements": [
        {"web_name": "Haaland", "first_name": "Erling", "team": 1,
         "status": "a", "news": "", "chance_of_playing_next_round": None},
        {"web_name": "Palmer", "first_name": "Cole", "team": 2,
         "status": "a", "news": "", "chance_of_playing_next_round": None},
    ],
}


def make_user(user_id, players, clubs):
    settings = {"players": players, "clubs": clubs, "player_clubs": {}}
    return {"id": user_id, "webhook_url": "https://hook/" + user_id,
            "watchlist": main.build_user_watchlist(settings, CONFIG)}


class TestManyPeople(unittest.TestCase):
    """The whole run for several subscribers at once."""

    def setUp(self):
        main.reset_run_caches()
        self.deactivated = []

    def lineup_out(self):
        return make_full_lineups(True)

    def test_each_person_gets_their_own_alert(self):
        fixture = make_fixture(60)
        one = make_user("one", ["Haaland"], [])
        two = make_user("two", [], ["Liverpool"])
        with patch("main.fetch_lineups", return_value=self.lineup_out()):
            first = main.process_user(one, NOW, "2026-11-14", False,
                                      FPL_FOR_USERS, [fixture], {})
            second = main.process_user(two, NOW, "2026-11-14", False,
                                       FPL_FOR_USERS, [fixture], {})
        self.assertIn("Haaland", first[0][1])
        self.assertNotIn("Haaland", second[0][1])
        self.assertIn("Liverpool XI", second[0][1])

    def test_someone_with_nothing_in_the_match_gets_no_message(self):
        fixture = make_fixture(60)
        stranger = make_user("x", ["Palmer"], ["Arsenal"])
        with patch("main.fetch_lineups", return_value=self.lineup_out()):
            alerts = main.process_user(stranger, NOW, "2026-11-14", False,
                                       FPL_FOR_USERS, [fixture], {})
        self.assertEqual(alerts, [("lineup:9", "")])

    def run_main(self, users, database, sent_calls):
        fixture = make_fixture(60)
        fixture["timestamp"] = datetime.now(timezone.utc).timestamp() + 3600

        def fake_send(url, message):
            sent_calls.append((url, message))
            return "gone" if url.endswith("gone") else "ok"

        def fake_save(rows):
            for row in rows:
                database.setdefault(row["subscriber_id"], {})[
                    row["key"]] = 1.0

        patches = [
            patch("sys.argv", ["main.py"]),
            patch("main.load_dotenv"),
            patch("main.load_watchlist", return_value=dict(CONFIG)),
            patch("main.supabase_enabled", return_value=True),
            patch("main.load_subscribers", return_value=users),
            patch("main.load_sent_from_db", side_effect=lambda now: database),
            patch("main.save_sent_to_db", side_effect=fake_save),
            patch("main.prune_sent_in_db"),
            patch("main.get_json", return_value=FPL_FOR_USERS),
            patch("main.get_all_fixtures", return_value=[fixture]),
            patch("main.fetch_lineups", return_value=self.lineup_out()),
            patch("main.send_to_webhook", side_effect=fake_send),
            patch("main.deactivate_subscriber",
                  side_effect=self.deactivated.append),
        ]
        for p in patches:
            p.start()
        try:
            main.main()
        finally:
            for p in patches:
                p.stop()

    def test_admin_replay_and_force_only_send_to_owner(self):
        owner = {"discord_user_id": "123", "webhook_url": "owner-hook",
                 "settings": {"players": ["Haaland"], "clubs": ["Liverpool"]}}
        with (
            patch.dict(os.environ, ADMIN_DISCORD_ID="123"),
            patch("main.load_dotenv"),
            patch("main.load_watchlist", return_value=CONFIG),
            patch("main.supabase_enabled", return_value=True),
            patch("main.supabase_request", return_value=[owner]) as db,
            patch("main.load_subscribers") as everyone,
            patch("main.save_sent_to_db") as save,
            patch("main.get_json", return_value=FPL_FOR_USERS),
            patch("main.get_all_fixtures", return_value=[make_fixture(60)]) as fixtures,
            patch("main.fetch_lineups", return_value=self.lineup_out()),
            patch("main.get_club_injuries", return_value=[]) as injuries,
            patch("main.run_early_injury_check", return_value=[]) as deadline,
            patch("main.send_to_webhook", return_value="ok") as send,
        ):
            args = ["main.py", "--force", "--admin-only"]
            with patch("sys.argv", args + ["--date", "2026-12-06"]):
                main.main()
            self.assertEqual(db.call_args.args[2]["discord_user_id"], "eq.123")
            self.assertEqual(fixtures.call_args.args[0], "2026-12-06")
            self.assertIn("Lineup Alert", send.call_args.args[1])
            self.assertIn("2026-12-06", send.call_args.args[1])
            injuries.assert_not_called()
            deadline.assert_not_called()
            with patch("sys.argv", args):
                main.main()
                deadline.assert_called_once()
                fixtures.return_value = []
                main.main()
                self.assertIn("No matching", send.call_args.args[1])
                db.return_value = []
                with self.assertRaises(SystemExit):
                    main.main()
            self.assertEqual([c.args[0] for c in send.call_args_list], ["owner-hook"] * 3)
            everyone.assert_not_called()
            save.assert_not_called()

    def test_everyone_is_alerted_once_and_not_again(self):
        users = [make_user("one", ["Haaland"], []),
                 make_user("two", [], ["Liverpool"])]
        database = {}
        calls = []
        self.run_main(users, database, calls)
        self.assertEqual(sorted(url for url, message in calls),
                         ["https://hook/one", "https://hook/two"])
        self.assertIn("lineup:9", database["one"])
        self.assertIn("lineup:9", database["two"])

        again = []
        self.run_main(users, database, again)
        self.assertEqual(again, [])

    def test_a_deleted_webhook_pauses_that_person(self):
        users = [make_user("gone", ["Haaland"], []),
                 make_user("fine", ["Haaland"], [])]
        calls = []
        self.run_main(users, {}, calls)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.deactivated, ["gone"])


class TestEmptyDayAndTiming(unittest.TestCase):
    """A day with no matches, and the check-window maths."""
    def test_no_fixtures_does_not_crash(self):
        now = datetime.now(timezone.utc)
        self.assertEqual(main.run_lineup_check([], now, WATCHLIST, False), [])

    def test_lookahead_covers_the_whole_stretch(self):
        self.assertTrue(main.within_lookahead(75, 90))
        self.assertTrue(main.within_lookahead(10, 90))
        self.assertTrue(main.within_lookahead(90, 90))

    def test_lookahead_ignores_the_past_and_the_far_future(self):
        self.assertFalse(main.within_lookahead(0, 90))
        self.assertFalse(main.within_lookahead(-20, 90))
        self.assertFalse(main.within_lookahead(180, 90))


if __name__ == "__main__":
    unittest.main()
