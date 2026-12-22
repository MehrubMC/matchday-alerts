# Automated Soccer Matchday Lineup and Injury Alert Pipeline

Python pipeline that checks soccer lineups and injury news against your own
watchlist and sends alerts to a private Discord channel. It runs on a schedule
through GitHub Actions.

[Open the site](https://mehrubmc.github.io/matchday-alerts/) · [Try the demo](https://mehrubmc.github.io/matchday-alerts/?demo=1)

## How the pieces fit together

```mermaid
flowchart LR
    Site[GitHub Pages] -->|Sign in and save| API[Supabase Edge Function]
    API -->|OAuth| Discord
    API <-->|Settings and metrics| DB[(Supabase)]
    API -->|Owner commands| Actions[GitHub Actions]
    Timer[15 minute schedule] --> Actions
    Actions --> Python[Python pipeline]
    Python <-->|Watchlists, history and metrics| DB
    Python -->|Read| Sources[ESPN, FPL and news feeds]
    Python -->|Personal alerts| Discord
    Actions -->|Failed jobs| Owner[Private owner channel]
```

## What it looks like

The admin screenshot uses sample data. Open **Recent checks** to see the last eight normal runs, their warning or error summaries and links to GitHub logs.

![Admin dashboard and squad availability with sample data](admin-example.png)

![Example Discord alert](docs/example-alert.png)

## Data sources

- **ESPN's public soccer API:** today's fixtures and official lineups
  (Premier League, La Liga, Champions League). It is unofficial and
  undocumented, so it could change without notice.
- **Official FPL API:** injury news and which club each of your players is at.
- **Team-news web pages (optional):** any page you list under `news_pages` in `watchlist.json`. The script reads its headlines with BeautifulSoup and picks out the ones that mention your players.
- **API-Football (optional, free plan):** injuries for watched clubs like
  Barcelona. Turn it on by adding `API_FOOTBALL_KEY`. The free plan only
  answers for matches within about a day of today, which is all this needs.
  It uses 1 request per day for fixtures plus 1 per watched-club match.

## The website (multi-user)

Anyone can use it without cloning anything. They open the website (`docs/`), click
**Add to Discord** to pick a server and channel, type their **FPL team ID** to
import their 15 players, tick the clubs they follow, and press Save. After that
alerts arrive on their own.

- **Website:** plain HTML, CSS and JavaScript in `docs/`, hosted on GitHub Pages.
- **Function:** `supabase/functions/api` finishes the Discord sign-in, imports FPL
  squads (FPL blocks browsers), saves settings and sends test alerts.
- **Database:** subscribers, sent_alerts and pipeline_runs store private settings, delivery history and aggregate run metrics.
- **Pipeline:** with `SUPABASE_URL` and `SUPABASE_SERVICE_KEY` set, one run loads
  every subscriber, fetches ESPN and FPL once, and sends each person only their
  own alerts. Without them it still runs for one person from `watchlist.json`.

### Automatic squad sync

Check **Automatically sync my FPL squad** and import your FPL team. When FPL publishes the next gameweek’s picks, the next normal run refreshes the saved squad. Transfers stay private until picks are published. Manual follows (up to 25) and followed clubs stay in place. Incomplete picks keep the previous squad until a later check. Uncheck the option and save to keep a snapshot instead.

### Owner controls

The server checks the signed-in Discord ID for every admin request. Watchlist squad reads the public watchlist on main. My FPL squad fetches the latest published picks for your saved team ID. Force today and Replay date send to the configured owner's connected channel only. Replay uses current club assignments and omits injury reports. Run checks now can notify all subscribers.

The dashboard shows active watchlists, deliveries since midnight UTC, distinct fixtures monitored for the day and lineups checked but still pending. It flags data older than 45 minutes. Only normal pipeline runs contribute. A database outage or a failure before Python starts may leave no record, so check Actions if the dashboard goes stale.

## What it does

1. **24 hours before the FPL deadline** the first scheduled check sends a squad report even if everyone is available.
   It lists matched players, opponents, home or away, availability, and playing chances.
   Discord shows the deadline in your time zone. Delayed checks can catch up until the final two hours.
2. **Once the next FPL deadline is under 120 minutes away:** sends (once per gameweek) a squad status table (built with
   pandas, injured and doubtful players first), the injury details, and any team-news
   headlines that mention your players.
3. **Once a match is under 90 minutes from kickoff:** looks for the official lineup on every run until ESPN has it, then pulls it for Premier
   League matches and matches involving your watched clubs. It alerts you if a
   watched player is starting, on the bench, or left out of the matchday squad
   entirely, and shows FPL injury news for players in that match. It also draws the starting XI in formation, with the bench listed underneath, for watched
   clubs and for teams with one of your players (marked with *).

Normal checks stay quiet when nothing matches. Single-user runs cache `state/sent.json`. Subscriber runs stop if they cannot read delivery history and record each confirmed message immediately. A crash between Discord accepting a message and saving its key can still cause a repeat. Missed checks can also miss a lineup window.

The pipeline retries transient data requests up to twice. It avoids retrying uncertain Discord posts in the same run. Failed jobs can notify a private owner webhook. Partial fixture coverage and deferred squad updates appear as dashboard warnings.

## Automated tests

The [test workflow](.github/workflows/tests.yml) runs on pushes and pull requests without service credentials. The local suite passed 128 Python, 22 function and 25 website tests using fake services. These tests do not verify live delivery.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -v
npm install --no-save --ignore-scripts jsdom@31.3.0
node --test supabase/test-function.mjs tests-web/site.test.mjs
```

## Setup

1. Make a Discord webhook (Server Settings > Integrations > Webhooks).
2. Local use: copy `.env.example` to `.env` and paste the webhook URL.
3. `pip install -r requirements.txt`
4. `python main.py --test-alert` sends a test message to Discord.
5. `python main.py --demo` sends two sample alerts (fake data) to Discord. Best for presenting.
6. `python main.py --force` skips timing windows. With Supabase configured it prints a dry run. Single-user mode can send real messages.
7. `python main.py --force --date 2026-11-08` replays a past matchday with real lineups from ESPN (change the date to any day with matches). Good for testing when there are no games today.
8. `python main.py --squad` prints your squad's status table from live FPL data.
9. `python main.py --demo-deadline` sends a sample pre-deadline alert (squad table and a scraped headline) from fake data.
10. `python -m unittest discover -v` runs the mock-data tests for the pipeline.
11. `node --test supabase/test-function.mjs` tests the function, and `node --test tests-web/site.test.mjs` tests the website (run `npm install jsdom` first). Neither needs any accounts.
12. `python main.py --subscribers` shows how many people are signed up (needs the Supabase settings).

## GitHub Actions

The workflow in `.github/workflows/matchday-alerts.yml` runs every 15 minutes.
GitHub's own schedule is unreliable (it can skip runs for hours), so it's best to also
trigger the workflow from a free outside timer such as cron-job.org that calls
GitHub's API every 15 minutes. To trigger it by hand: Actions tab > Matchday Alerts >
Run workflow, and type `--demo` or `--force` in the flags box.

## Customizing

Edit `watchlist.json`:

- `clubs`: clubs to follow fully (use the name ESPN shows, e.g. "Barcelona")
- `leagues`: ESPN league codes to check (`eng.1`, `esp.1`, `uefa.champions`, `ger.1`, `ita.1`, ...)
- `player_league`: the league your fantasy players play in (`eng.1` = Premier League)
- `players`: your fantasy players (last names work; accents are ignored)
- `news_pages`: optional team-news pages to scan before the FPL deadline, each with a
  `name`, a `url`, and a CSS `selector` for the headline elements, for example
  `{"name": "Club news", "url": "https://example.com/news", "selector": "article h2 a"}`.
  Leave it as `[]` to skip scraping.
  It ships with the BBC Sport and Sky Sports football RSS feeds, read with the selector
  `item title`. BBC allows its RSS feeds to be used with credit to "BBC Sport", which is why
  the page name is shown in front of every headline.
  RSS feeds work too (use a selector like `item title`) and are usually the
  friendlier choice, since sites publish them for programs to read.
- `player_clubs`: only needed if a name matches more than one FPL player, e.g.
  `{"Mendy": "Brighton"}`. The log tells you when this is needed.

## Known limits

- ESPN has no injury data. Injury news for your FPL players comes from FPL.
  Injuries for watched clubs like Barcelona need the optional API-Football key;
  without it you only get their starting XI.
- API-Football's free plan can't look at past dates, so `--date` replays won't
  show club injuries.
- ESPN only fills in lineups once they're officially announced. Until then each run
  tries again, and a match stops being checked at kickoff.
- The pre-deadline alert goes out once per gameweek, the first time there is something
  to report. Injury news that appears after that isn't sent again.
- A news headline only counts if it mentions the player's surname and also their
  club or first name, so a headline about some other Palmer is ignored.
- Names are matched by last name. If a name matches more than one FPL player,
  that player is skipped until you add them to `player_clubs`.
- "Not in the squad" only fires once the lineup is published.
- The formation drawing currently supports 4-3-3, 4-2-3-1 and 4-1-4-1. Other formations show a plain list
  of names, and the log prints each player's ESPN slot number so a new layout can be added.
