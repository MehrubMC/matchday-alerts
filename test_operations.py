"""Regression tests for gameweek updates, retry safety and monitoring."""
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import main
import squad_sync


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.data = {
            "events": [{"is_current": True, "id": 12}],
            "teams": [{"id": 1, "name": "Arsenal"}],
            "elements": [{"id": i, "web_name": str(i), "team": 1} for i in range(15)]
        }
        self.user = {
            "id": "a", "updated_at": "2026-12-01T12:00:00+00:00",
            "settings": {"fpl_team_id": 123, "auto_sync": True, "sync_gameweek": 11,
                         "players": ["Old", "Keep"], "manual_players": ["Keep"],
                         "player_clubs": {"Keep": "Chelsea"}, "clubs": ["Barcelona"]},
            "watchlist": {"players": ["Old", "Keep"]}
        }
        self.fetch = Mock(return_value={"picks": [{"element": i} for i in range(15)]})
        self.save = Mock(return_value=[{"id": "a"}])

    def test_shares_picks_and_preserves_manual_follows(self):
        users = [self.user, dict(self.user, id="b", watchlist={})]
        self.assertEqual(squad_sync.refresh(users, self.data, self.fetch, self.save), 0)
        self.fetch.assert_called_once_with(123, 12)
        self.assertEqual(self.save.call_count, 2)
        self.assertIn("updated_at=eq.", self.save.call_args.args[1])
        for user in users:
            self.assertNotIn("Old", user["watchlist"]["players"])
            self.assertEqual(user["watchlist"]["player_clubs"]["Keep"], "Chelsea")
            self.assertEqual(user["settings"]["clubs"], ["Barcelona"])
            self.assertEqual(user["settings"]["sync_gameweek"], 12)

    def test_ids_survive_sync_and_override_stale_names_and_clubs(self):
        self.user["settings"]["player_ids"] = {"Keep": 99, "Old": 88}
        self.data["elements"][2]["web_name"] = "1"
        squad_sync.refresh([self.user], self.data, self.fetch, self.save)
        watch = self.user["watchlist"]
        self.assertEqual(set(watch["player_ids"].values()), set(range(15)) | {99})
        watch["players"] = ["Keep"]
        self.data["elements"].append(dict(id=99, web_name="New", team=1, status="a",
                                          news="", chance_of_playing_next_round=None))
        rows = main.pick_player_clubs(self.data, watch)
        self.assertEqual([(p["name"], p["team"]) for p in rows], [("New", "Arsenal")])
        watch["player_ids"]["Keep"] = 100
        self.assertEqual(main.pick_player_clubs(self.data, watch), [])

    def test_current_and_opted_out_squads_are_left_alone(self):
        for option in [{"auto_sync": False}, {"auto_sync": True, "sync_gameweek": 12}]:
            self.user["settings"].update(option)
            squad_sync.refresh([self.user], self.data, self.fetch, self.save)
        self.fetch.assert_not_called()

    def test_partial_picks_never_replace_the_snapshot(self):
        self.fetch.return_value["picks"].pop()
        self.assertEqual(squad_sync.refresh([self.user], self.data, self.fetch, self.save), 1)
        self.save.assert_not_called()

    def test_concurrent_edit_does_not_replace_the_watchlist(self):
        self.save.return_value = []
        self.assertEqual(squad_sync.refresh([self.user], self.data, self.fetch, self.save), 1)
        self.assertEqual(self.user["settings"]["sync_gameweek"], 11)


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        main.reset_run_caches()

    @patch("main.time.sleep")
    def test_retry_only_transient_errors(self, sleep):
        request = Mock(side_effect=[main.requests.Timeout(), Mock(status_code=503, headers={}),
                                    Mock(status_code=403)])
        self.assertEqual(main.retry_request(request).status_code, 403)
        self.assertEqual(sleep.call_count, 2)

    def test_history_unavailable_stops_delivery(self):
        with patch("main.supabase_get_all", return_value=None):
            with self.assertRaisesRegex(SystemExit, "read alert history"):
                main.load_sent_from_db(datetime.now(timezone.utc))

    def test_failed_history_write_stops_before_second_send(self):
        with patch("main.supabase_request", return_value=None), patch("main.send_to_webhook", return_value="ok") as send:
            with self.assertRaisesRegex(SystemExit, "save alert history"):
                main.deliver_alerts({"id": "a", "webhook_url": "test"},
                                    [("key", "one"), ("next", "two")], remember=True)
            send.assert_called_once_with("test", "one")

    def test_dashboard_reports_failure_without_exception_secrets(self):
        with (patch.dict(os.environ, GITHUB_RUN_ID="123"), patch("sys.argv", ["main.py"]),
              patch("main.supabase_enabled", return_value=True),
              patch("main.main", side_effect=ValueError("secret")),
              patch("main.supabase_request") as write):
            with self.assertRaises(ValueError):
                main.monitored_run()
            row = write.call_args.kwargs["body"]
            self.assertEqual(row["status"], "failed")
            self.assertNotIn("secret", str(row))

    def test_admin_runs_do_not_inflate_metrics(self):
        with (patch.dict(os.environ, GITHUB_RUN_ID="123"), patch("sys.argv", ["main.py", "--force"]),
              patch("main.supabase_enabled", return_value=True), patch("main.main"),
              patch("main.supabase_request") as write):
            main.monitored_run()
            write.assert_not_called()

    def test_delivery_failure_marks_both_actions_and_dashboard_failed(self):
        def failed_delivery():
            main.RUN_WARNINGS.add("Discord delivery failed")

        with (patch.dict(os.environ, GITHUB_RUN_ID="123"), patch("sys.argv", ["main.py"]),
              patch("main.supabase_enabled", return_value=True),
              patch("main.main", side_effect=failed_delivery),
              patch("main.supabase_request") as write):
            with self.assertRaisesRegex(SystemExit, "Discord delivery failed"):
                main.monitored_run()
            self.assertEqual(write.call_args.kwargs["body"]["status"], "failed")
