from __future__ import annotations

import unittest
from contextlib import ExitStack
from datetime import UTC, datetime
from unittest.mock import patch

from collector.economy import _parse_fed_range
from collector.main import ROOT, collect, load_json
from collector.news import deduplicate_and_rank
from collector.texans import _game_payload
from collector.utils import clean_text, normalize_title, normalize_url, stable_id


class UtilsTest(unittest.TestCase):
    def test_clean_text_removes_markup(self):
        self.assertEqual(clean_text("<p>Hello <strong>world</strong></p>"), "Hello world")

    def test_normalize_url_removes_tracking(self):
        self.assertEqual(
            normalize_url("https://www.example.com/story/?utm_source=test&id=7#top"),
            "https://example.com/story?id=7",
        )

    def test_title_and_id_are_stable(self):
        self.assertEqual(normalize_title("Fed holds rates — Example News"), "fed holds rates")
        self.assertEqual(stable_id("https://example.com/a", "Title"), stable_id("https://www.example.com/a/", "Title"))


class EconomyTest(unittest.TestCase):
    def test_fed_target_range_decimal(self):
        self.assertEqual(
            _parse_fed_range("The Committee decided to maintain the target range for the federal funds rate at 3.75 to 4 percent."),
            (3.75, 4.0),
        )

    def test_fed_target_range_fraction(self):
        self.assertEqual(
            _parse_fed_range("target range for the federal funds rate at 5-1/4 to 5-1/2 percent"),
            (5.25, 5.5),
        )


class NewsTest(unittest.TestCase):
    def test_deduplicates_similar_titles(self):
        now = datetime(2026, 12, 7, tzinfo=UTC)
        base = {
            "published_at": "2026-12-07T00:00:00Z",
            "score": 40,
            "category": "통화정책",
        }
        items = [
            {**base, "id": "1", "title": "Federal Reserve holds interest rates steady", "url": "https://example.com/a"},
            {**base, "id": "2", "title": "Federal Reserve holds interest rates steady", "url": "https://example.net/b"},
        ]
        result = deduplicate_and_rank(items, {"retention_days": 30, "max_count": 32, "title_similarity_threshold": 0.91}, now)
        self.assertEqual(len(result), 1)


class CollectionFallbackTest(unittest.TestCase):
    def test_all_sources_failed_preserves_data_and_success_time(self):
        config = load_json(ROOT / "config" / "settings.json", {})
        previous = {
            "generated_at": "2026-12-06T14:00:00Z",
            "version_id": "20261206T140000Z",
            "economy": {"bok": {"rate": "3.25%"}, "fed": {"rate": "3.75–4%"}},
            "texans": {"record": "5-7"},
            "news": {"economy": [{"id": "e"}], "texans": [{"id": "t"}]},
        }
        now = datetime(2026, 12, 7, tzinfo=UTC)
        with ExitStack() as stack:
            for name in ("fetch_bok", "fetch_fed", "fetch_texans", "fetch_feed"):
                stack.enter_context(patch(f"collector.main.{name}", side_effect=RuntimeError("test failure")))
            stack.enter_context(self.assertLogs("my_daily_briefing", level="ERROR"))
            data, status = collect(config, previous, now)
        for key in ("generated_at", "version_id", "economy", "texans", "news"):
            self.assertEqual(data[key], previous[key])
        self.assertNotEqual(status["checked_at"], status["generated_at"])
        self.assertEqual(status["successful_sources"], 0)
        self.assertEqual(status["economy_new_count"] + status["texans_new_count"], 0)


class TexansTest(unittest.TestCase):
    def test_playoff_tie_overtime_and_unspecified_time(self):
        row = {
            "home_team": "HOU", "away_team": "WAS", "home_score": "128",
            "away_score": "128", "game_type": "DIV", "week": "20",
            "gameday": "2027-01-16", "gametime": "", "overtime": "1.0",
        }
        game = _game_payload(row, {}, "FINAL")
        self.assertEqual((game["round"], game["result"], game["overtime"]), ("DIVISIONAL", "TIE", True))
        self.assertIsNone(game["date_kst"])
        self.assertEqual((game["schedule_date"], game["time_status"]), ("2027-01-16", "TBD"))


if __name__ == "__main__":
    unittest.main()

