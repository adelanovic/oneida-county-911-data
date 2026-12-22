import importlib.util
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("watchdog", root / ".github/watchdog.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class WatchdogTests(unittest.TestCase):
    def test_slots(self):
        now = datetime(2026, 12, 21, tzinfo=timezone.utc)
        self.assertEqual(guard.due(now, guard.SLOTS)[0].day, 20)
        for hour, minute, mode in guard.SLOTS:
            instant = now.replace(hour=hour, minute=minute)
            self.assertEqual(guard.due(instant, guard.SLOTS), (instant, mode))
            workflow = (root / ".github/workflows" / guard.WORKFLOW).read_text()
            self.assertTrue(any(line.strip().startswith(f"- cron: '{minute} ")
                                and str(hour) in line.split()[3].split(",")
                                for line in workflow.splitlines()))

    def test_dispatch_only_when_missing(self):
        start = datetime(2026, 12, 21, 13, tzinfo=timezone.utc)
        run = dict(id=1, status="completed", display_title="daily", conclusion="success",
                   created_at="2026-12-21T13:10:00Z", html_url="run")
        def decide(*runs):
            return guard.decide(runs, start, "daily")
        self.assertEqual(decide(), "missing")
        self.assertEqual(decide(dict(run, display_title="recovery")), "missing")
        self.assertEqual(decide(dict(run, created_at="2026-12-21T12:10:00Z")), "missing")
        self.assertEqual(decide(dict(run, status="queued")), "busy")
        self.assertEqual(decide(run), "covered")
        self.assertEqual(decide(run, dict(run, id=2, conclusion="failure")), "review")

    @patch.object(guard.subprocess, "run")
    def test_late_watchdog_checks_each_slot(self, dispatch):
        for stamp in ["2026-12-21T22:15:00+00:00", "2026-12-22T02:44:00+00:00"]:
            guard.check_slots(datetime.fromisoformat(stamp), [dict(
                id=1, status="completed", display_title="Oneida recovery", conclusion="success",
                created_at="2026-12-21T20:00:00Z", html_url="run")], "sample/repo")
            dispatch.assert_called_once()
            self.assertEqual(dispatch.call_args.args[0][-1], "mode=daily")
            dispatch.reset_mock()
