"""Refresh public FPL picks once per gameweek without replacing manual follows."""

from datetime import datetime, timezone
from urllib.parse import urlencode


def merge_picks(settings, data, picks, week):
    teams = {team["id"]: team["name"] for team in data["teams"]}
    players = {player["id"]: player for player in data["elements"]}
    names = []
    hints = {}
    ids = {}
    saved_ids = settings.get("player_ids", {})
    if not isinstance(picks, list) or len(picks) != 15:
        return None
    for pick in picks:
        player = players.get(pick.get("element"))
        if not player or player["team"] not in teams:
            return None
        name = player["web_name"]
        if player["id"] in ids.values():
            return None
        manual_id = saved_ids.get(name) if name in settings["manual_players"] else None
        if name in names or (manual_id and manual_id != player["id"]):
            name = f'{name} #{player["id"]}'
        ids[name] = player["id"]
        names.append(name)
        hints[name] = teams[player["team"]]
    manual = []
    for name in settings["manual_players"]:
        player_id = saved_ids.get(name)
        if player_id in ids.values():
            manual.append(next(key for key in ids if ids[key] == player_id))
            continue
        manual.append(name)
        club = settings.get("player_clubs", {}).get(name)
        if name not in names:
            names.append(name)
            if player_id is not None:
                ids[name] = player_id
            if club:
                hints[name] = club
    if len(names) > 40:
        return None
    return dict(settings, manual_players=manual, players=names, player_ids=ids, player_clubs=hints, sync_gameweek=week)


def refresh(users, data, fetch_picks, save):
    """Keep the saved snapshot on incomplete data or a concurrent website edit."""
    week = next((event["id"] for event in data["events"] if event.get("is_current")), None)
    if not week:
        return 0
    cache = {}
    failures = 0
    for user in users:
        settings = user.get("settings", {})
        if not settings.get("auto_sync") or settings.get("sync_gameweek") == week:
            continue
        team = settings.get("fpl_team_id")
        if not team or not user.get("updated_at"):
            failures += 1
            continue
        if team not in cache:
            cache[team] = fetch_picks(team, week) or {}
        updated = merge_picks(settings, data, cache[team].get("picks"), week)
        if not updated:
            failures += 1
            continue
        # An edit made while we fetched picks takes priority over this run.
        query = urlencode({"id": "eq." + user["id"], "updated_at": "eq." + user["updated_at"],
                           "active": "eq.true", "select": "id"})
        rows = save("PATCH", "subscribers?" + query, body={
            "settings": updated, "updated_at": datetime.now(timezone.utc).isoformat()
        }, prefer="return=representation")
        if not rows:
            failures += 1
            continue
        user["settings"] = updated
        user["watchlist"]["player_ids"] = updated["player_ids"]
        user["watchlist"]["players"] = updated["players"]
        user["watchlist"]["player_clubs"] = updated["player_clubs"]
    return failures
