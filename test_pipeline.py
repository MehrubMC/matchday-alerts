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
