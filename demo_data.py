"""
Fake match data used by the --demo options. Nothing here comes from a real
API, it only exists so the demo works even when no match is on.
"""

# my watched players with their club and FPL status (the real script looks
# these up from FPL)
PLAYER_CLUBS = [
    {"name": "Haaland", "team": "Man City", "status": "a", "news": "",
     "chance": None},
    {"name": "Doku", "team": "Man City", "status": "d",
     "news": "Knock - 75% chance of playing", "chance": 75},
    {"name": "Isak", "team": "Liverpool", "status": "a", "news": "",
     "chance": None},
]

# demo 1: Man City vs Liverpool, with Haaland left out of the squad
CITY_FIXTURE = {
    "id": "1", "league": "eng.1", "timestamp": 1800000000,
    "home": "Manchester City", "away": "Liverpool",
}

# 'place' is ESPN's slot number for each starter (1 = goalkeeper, see
# FORMATION_LAYOUTS in main.py)
CITY_LINEUPS = [
    {
        "team": {"name": "Manchester City"},
        "formation": "4-2-3-1",
        "startXI": [
            {"player": {"name": "James Trafford"}, "place": 1},
            {"player": {"name": "Rico Lewis"}, "place": 2},
            {"player": {"name": "Nico O'Reilly"}, "place": 3},
            {"player": {"name": "Nico Gonzalez"}, "place": 4},
            {"player": {"name": "Ruben Dias"}, "place": 5},
            {"player": {"name": "Josko Gvardiol"}, "place": 6},
            {"player": {"name": "Bernardo Silva"}, "place": 7},
            {"player": {"name": "Tijjani Reijnders"}, "place": 8},
            {"player": {"name": "Omar Marmoush"}, "place": 9},
            {"player": {"name": "Phil Foden"}, "place": 10},
            {"player": {"name": "Jeremy Doku"}, "place": 11},
        ],
        "substitutes": [{"player": {"name": "Stefan Ortega"}},
            {"player": {"name": "Abdukodir Khusanov"}},
            {"player": {"name": "Mateo Kovacic"}},
            {"player": {"name": "Rayan Cherki"}},
            {"player": {"name": "Savinho"}}],
    },
    {
        "team": {"name": "Liverpool"},
        "formation": "4-2-3-1",
        "startXI": [
            {"player": {"name": "Alisson Becker"}, "place": 1},
            {"player": {"name": "Jeremie Frimpong"}, "place": 2},
            {"player": {"name": "Milos Kerkez"}, "place": 3},
            {"player": {"name": "Alexis Mac Allister"}, "place": 4},
            {"player": {"name": "Ibrahima Konate"}, "place": 5},
            {"player": {"name": "Virgil van Dijk"}, "place": 6},
            {"player": {"name": "Mohamed Salah"}, "place": 7},
            {"player": {"name": "Dominik Szoboszlai"}, "place": 8},
            {"player": {"name": "Hugo Ekitike"}, "place": 9},
            {"player": {"name": "Florian Wirtz"}, "place": 10},
            {"player": {"name": "Cody Gakpo"}, "place": 11},
        ],
        "substitutes": [{"player": {"name": "Giorgi Mamardashvili"}},
            {"player": {"name": "Joe Gomez"}},
            {"player": {"name": "Curtis Jones"}},
            {"player": {"name": "Conor Bradley"}},
            {"player": {"name": "Alexander Isak"}}],
    },
]


# demo 2: a Barcelona lineup with a club injury
BARCA_FIXTURE = {
    "id": "2", "league": "esp.1", "timestamp": 1800000000,
    "home": "Barcelona", "away": "Real Madrid",
}

BARCA_LINEUPS = [
    {
        "team": {"name": "Barcelona"},
        "formation": "4-3-3",
        "startXI": [
            {"player": {"name": "Joan Garcia"}, "place": 1},
            {"player": {"name": "Eric Garcia"}, "place": 2},
            {"player": {"name": "Joao Cancelo"}, "place": 3},
            {"player": {"name": "Marc Bernal"}, "place": 4},
            {"player": {"name": "Frenkie de Jong"}, "place": 5},
            {"player": {"name": "Gerard Martin"}, "place": 6},
            {"player": {"name": "Fermin Lopez"}, "place": 7},
            {"player": {"name": "Pedri"}, "place": 8},
            {"player": {"name": "Raphinha"}, "place": 9},
            {"player": {"name": "Lamine Yamal"}, "place": 10},
            {"player": {"name": "Karim Adeyemi"}, "place": 11},
        ],
        "substitutes": [{"player": {"name": "Wojciech Szczesny"}},
            {"player": {"name": "Gavi"}},
            {"player": {"name": "Ferran Torres"}},
            {"player": {"name": "Roony Bardghji"}},
            {"player": {"name": "Marc Casado"}}],
    },
    {
        "team": {"name": "Real Madrid"},
        "formation": "4-3-3",
        "startXI": [],
        "substitutes": [],
    },
]

# injuries as API-Football returns them (only Barcelona's get kept)
BARCA_INJURIES = [
    {"player": {"name": "Dani Olmo", "type": "Missing Fixture",
                "reason": "Hamstring"},
     "team": {"name": "Barcelona"}},
    {"player": {"name": "Vinicius Junior", "type": "Missing Fixture",
                "reason": "Illness"},
     "team": {"name": "Real Madrid"}},
]

# demo 3: a full squad for the pre-deadline alert
SQUAD = [
    {"name": "Raya", "first_name": "David", "team": "Arsenal", "status": "a", "news": "", "chance": None},
    {"name": "Calafiori", "first_name": "Riccardo", "team": "Arsenal", "status": "d",
     "news": "Knock - 50% chance of playing", "chance": 50},
    {"name": "Doku", "first_name": "Jeremy", "team": "Man City", "status": "d",
     "news": "Knock - 75% chance of playing", "chance": 75},
    {"name": "Haaland", "first_name": "Erling", "team": "Man City", "status": "a", "news": "",
     "chance": None},
    {"name": "Palmer", "first_name": "Cole", "team": "Chelsea", "status": "i",
     "news": "Groin injury - expected back in December", "chance": 0},
    {"name": "Isak", "first_name": "Alexander", "team": "Liverpool", "status": "a", "news": "",
     "chance": None},
    {"name": "Gibbs-White", "first_name": "Morgan", "team": "Nott'm Forest", "status": "a", "news": "",
     "chance": None},
    {"name": "Groß", "first_name": "Pascal", "team": "Brighton", "status": "a", "news": "",
     "chance": None},
]

# a fake team-news page, parsed with BeautifulSoup in the demo
NEWS_PAGE = {"name": "Demo Team News", "url": "https://example.com/news",
             "selector": "ul.team-news li"}

NEWS_HTML = """
<html><body><ul class="team-news">
  <li><a href="/news/haaland">Man City's Haaland back in training after a minor knock</a></li>
  <li><a href="/news/transfers">Club linked with a new winger in January</a></li>
  <li><a href="/news/palmer">Cole Palmer set to miss the next two games</a></li>
  <li><a href="/news/darts">Palmer wins the county darts final</a></li>
</ul></body></html>
"""
