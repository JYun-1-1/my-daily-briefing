from __future__ import annotations

import logging
import unittest
from contextlib import ExitStack
from datetime import UTC, datetime
from unittest.mock import patch

from collector.economy import _parse_fed_range
from collector.article_links import prefer_publisher_links
from collector.forecasts import collect_forecasts, same_article, select_forecasts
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
    def test_initial_economy_direct_link_is_macro_relevant(self):
        now = datetime(2026, 12, 8, tzinfo=UTC)
        base = {"published_at": "2026-12-07T22:00:00Z"}
        items = [
            {**base, "title": "기준금리 전망과 연준 위원 발언", "score": 40,
             "url": "https://news.google.com/rss/articles/example"},
            {**base, "title": "부천시립 요양원 고용승계 공모", "score": 21,
             "url": "https://publisher.example/local"},
            {**base, "title": "한국 OECD 가입 30년 1인당 GDP 증가", "score": 20,
             "url": "https://publisher.example/gdp"},
        ]
        settings = {"initial_count": 1, "retention_days": 30, "max_count": 3, "title_similarity_threshold": 0.91}
        ranked = deduplicate_and_rank(items, settings, now, economy=True)
        self.assertEqual(ranked[0]["url"], "https://publisher.example/gdp")
        self.assertEqual(len(ranked), len(items))

    def test_resolves_only_one_exact_recent_publisher_match_without_fetching(self):
        relay = "https://news.google.com/rss/articles/item?oc=5"
        title = "Central bank holds rates steady after vote"
        published = "2026-12-07T01:00:00Z"
        item = {"title": title, "url": relay, "publisher_url": "https://www.publisher.example/",
                "published_at": published}
        primary = {"title": title, "url": "https://publisher.example/story/?k=1&b=2#section",
                   "published_at": published}
        resolved = prefer_publisher_links([item, primary])[0]
        self.assertEqual(resolved["url"], primary["url"])
        self.assertEqual(resolved["original_url"], primary["url"])
        self.assertEqual(resolved["relay_url"], relay)
        self.assertFalse(resolved["via_google_news"])
        for others in ([{**primary, "url": "https://other.example/story"}],
                       [{**primary, "title": title + " today"}],
                       [{**primary, "published_at": "2026-12-05T01:00:00Z"}],
                       [primary, {**primary, "url": "https://publisher.example/other"}]):
            result = prefer_publisher_links([item, *others])[0]
            self.assertIsNone(result["original_url"])
            self.assertEqual(result["url"], relay)
            self.assertTrue(result["via_google_news"])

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
        config.pop("forecasts")
        previous = {
            "generated_at": "2026-12-06T14:00:00Z",
            "version_id": "20261206T140000Z",
            "economy": {"bok": {"rate": "3.25%"}, "fed": {"rate": "3.75–4%"}},
            "texans": {"record": "5-7"},
            "news": {"economy": [{"id": "e", "url": "https://example.org/e"}],
                     "texans": [{"id": "t", "url": "https://news.google.com/rss/articles/t?oc=5"}]},
        }
        now = datetime(2026, 12, 7, tzinfo=UTC)
        with ExitStack() as stack:
            for name in ("fetch_bok", "fetch_fed", "fetch_texans", "fetch_feed", "fetch_club_news"):
                stack.enter_context(patch(f"collector.main.{name}", side_effect=RuntimeError("test failure")))
            stack.enter_context(self.assertLogs("my_daily_briefing", level="ERROR"))
            data, status = collect(config, previous, now)
        for key in ("generated_at", "version_id", "economy", "texans"):
            self.assertEqual(data[key], previous[key])
        for section in ("economy", "texans"):
            self.assertEqual(data["news"][section][0]["url"], previous["news"][section][0]["url"])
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


class ForecastTest(unittest.TestCase):
    now = datetime(2026, 12, 7, 8, tzinfo=UTC)
    policy = {
        "decision_date": "2026-11-26", "next_decision_date": "2026-12-09",
        "schedule": [{"date": "2026-11-26"}, {"date": "2026-12-09"}],
    }
    settings = {"recent_days": 14, "retention_days": 30, "kr": {"max_count": 8}, "us": {"max_count": 8}}

    def article(self, title, key, published="2026-12-04T10:00:00Z", **extra):
        return {"title": title, "url": f"https://example.org/{key}", "source": "Example",
                "published_at": published, **extra}

    def test_prefers_survey_and_keeps_latest_official_outside_retention(self):
        items = [
            self.article("Fed rate outlook for the next year", "general"),
            self.article("FOMC Preview: rate hike expected December 9", "preview"),
            self.article("Economist poll: Fed rate hike expected December 9", "poll"),
            self.article("Summary of Economic Projections", "sep", "2026-09-16T12:00:00Z",
                         kind="official", target_label="2026–2029년 말 · 장기"),
            self.article("Fed raises rates 25 basis points", "decision"),
        ]
        selected = select_forecasts(items, self.policy, "us", self.settings, self.now)
        self.assertEqual([item["kind"] for item in selected], ["survey", "official", "analysis", "analysis"])
        self.assertEqual([item["scope"] for item in selected], ["next", "official", "next", "general"])

    def test_drops_completed_dated_previews_in_both_languages(self):
        kr = [
            self.article("한은 26일 금통위 3.25% 인상 전망", "kr", "2026-11-23T12:00:00Z"),
            self.article("한은 기준금리 내년 1분기 인상 전망", "kr-general"),
        ]
        us = self.article("FOMC Preview: rate hike expected November 26", "us", "2026-11-23T12:00:00Z")
        self.assertEqual([item["scope"] for item in select_forecasts(kr, self.policy, "kr", self.settings, self.now)], ["general"])
        self.assertEqual(select_forecasts([us], self.policy, "us", self.settings, self.now), [])

    def test_prefers_publisher_permalink_and_filters_age(self):
        primary = self.article("FOMC rate hike outlook for next year", "primary")
        copy = {**primary, "url": "https://news.google.com/rss/articles/example"}
        expired = self.article("Fed rate outlook for 2027", "old", "2026-11-01T12:00:00Z")
        self.assertTrue(same_article(primary, copy))
        selected = select_forecasts([copy, primary, expired], self.policy, "us", self.settings, self.now)
        self.assertEqual([item["url"] for item in selected], [primary["url"]])

    def test_keeps_and_labels_previous_forecast_when_sources_fail(self):
        config = load_json(ROOT / "config" / "settings.json", {})
        config["forecasts"]["kr"]["references"] = []
        old = self.article("한국은행 기준금리 전망", "past", "2026-11-01T12:00:00Z",
                           source_id="forecast-kr-infomax", kind="analysis")
        statuses = []
        with ExitStack() as stack:
            for name in ("fetch_official", "fetch_feed"):
                stack.enter_context(patch(f"collector.forecasts.{name}", side_effect=RuntimeError("test failure")))
            stack.enter_context(self.assertLogs("my_daily_briefing"))
            result = collect_forecasts(None, config["forecasts"], {}, {"kr": self.policy},
                                       {"kr": {"items": [old]}}, self.now, statuses,
                                       logging.getLogger("my_daily_briefing"))
        self.assertEqual(len(result["kr"]["items"]), 1)
        self.assertTrue(result["kr"]["items"][0]["stale"])
        self.assertTrue(all(not entry["ok"] for entry in statuses))


if __name__ == "__main__":
    unittest.main()

