from __future__ import annotations

import logging
import unittest
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from collector.economy import _bok_change, _fed_change, _fed_statement, _parse_bok_statement, _parse_fed_range, fetch_fed
from collector.article_links import prefer_publisher_links
from collector.forecasts import collect_forecasts, same_article, select_forecasts
from collector.main import ROOT, collect, load_json
from collector.ranking import deduplicate_and_rank
from collector.cover_events import cover_event
from collector.macro_events import macro_keys
from scripts.policy_collection_window import should_collect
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
        self.assertEqual((3.5, 3.75), _parse_fed_range("target range for the federal funds rate at 3‑1/2 to 3‑3/4 percent"))

    def test_fed_hike_cut_hold_and_compact_fractions(self):
        for verb, value, bounds, result in (
            ("raise", "by 0.25 percentage point to 4 to 4-1/4", (4, 4.25), "인상"),
            ("lower", "by 1/4 percentage point to 4.25 to 4.50", (4.25, 4.5), "인하"),
            ("maintain", "at 4¼ to 4½", (4.25, 4.5), "동결"),
        ):
            text = f"The Committee decided to {verb} the target range for the federal funds rate {value} percent."
            self.assertEqual((bounds, result), _fed_statement(text))
        self.assertEqual((3.25, "동결"), _parse_bok_statement("한국은행 기준금리를 현 수준인 3.25%에서 유지하기로"))

    def test_fed_meeting_lifecycle_and_confirmed_hold(self):
        def row(month, dates):
            return f'<div class="fomc-meeting"><div class="fomc-meeting__month">{month}</div><div class="fomc-meeting__date">{dates}</div></div>'
        def panel(year, rows):
            return f'<div><div class="panel-heading">{year} FOMC Meetings</div>{rows}</div>'
        calendar = panel(2026, row("December", "8-9")) + panel(2027, row("January", "26-27"))
        old = {"rate": "4.00–4.25%", "decision_date": "2026-10-28", "decision": "인상"}
        cfg = {"fed_calendar": "https://example.org/calendar"}
        def collect_at(now, published=False):
            from requests import HTTPError
            def get(url):
                if url == cfg["fed_calendar"]:
                    return SimpleNamespace(text=calendar)
                if not published:
                    raise HTTPError("404")
                return SimpleNamespace(content=('<p class="article__time">December 09, 2026</p>'
                                       'The Committee decided to maintain the target range for the federal funds rate at 4 to 4¼ percent.').encode())
            return fetch_fed(SimpleNamespace(get=get), cfg, now, old)
        before = collect_at(datetime(2026, 12, 9, 18, 59, tzinfo=UTC))
        pending = collect_at(datetime(2026, 12, 9, 19, 5, tzinfo=UTC))
        after = collect_at(datetime(2026, 12, 9, 19, 5, tzinfo=UTC), True)
        self.assertEqual(("예정", "2026-12-09"), (before["schedule"][0]["status"], before["next_decision_date"]))
        self.assertEqual(("결과 확인 중", "2026-10-28", "4.00–4.25%"),
                         (pending["schedule"][0]["status"], pending["decision_date"], pending["rate"]))
        self.assertEqual(("완료", "2026-12-09", "동결", "2027-01-27"),
                         (after["schedule"][0]["status"], after["decision_date"], after["decision"], after["next_decision_date"]))
        self.assertEqual(0, after["change_pp"])

    def test_official_change_amounts_are_signed(self):
        self.assertEqual(.25, _fed_change("The Committee decided to raise the target range for the federal funds rate by 1/4\u202fpercentage point", "인상"))
        self.assertEqual(-.5, _fed_change("The Committee decided to lower the target range for the federal funds rate by 50 basis points", "인하"))
        self.assertIsNone(_fed_change("The Committee decided to raise the target range for the federal funds rate to 4 to 4.25 percent", "인상"))
        self.assertEqual(.25, _bok_change("기준금리를 3.00%에서 3.25%로 0.25%p 상향 조정", 3.25, "인상", None))

    def test_supplemental_collection_uses_eastern_dst(self):
        for month, utc_hour in ((7, 18), (12, 19)):
            now = datetime(2026, month, 9, utc_hour, 20, tzinfo=UTC)
            data = {"economy": {"fed": {"next_decision_date": now.date().isoformat()}}}
            self.assertTrue(should_collect(data, now))
            self.assertFalse(should_collect(data, now - timedelta(hours=1)))


class NewsTest(unittest.TestCase):
    rules = load_json(ROOT / "config/settings.json", {})["news"]

    def test_cover_quota_keeps_highest_scores_and_defers_articles(self):
        now = datetime(2026, 12, 10, 6, tzinfo=UTC)
        policies = {"us": {"decision_date": "2026-12-09", "released_at": "2026-12-09T19:00:00Z"}}
        event_titles = [
            "VIEW Fed unanimously raises rates; Treasury yields pull back",
            "연준, 기준금리 0.25%p 인상…내년에도 두 차례 추가 인상 전망",
            "Why the Fed hiked rates after months of inflation surprises",
            "Short-End Treasuries Fall as Fed Hikes Rates, Signals More",
            "Stocks lose ground as Federal Reserve raises interest rates",
        ]
        alternatives = ["South Korean GDP rose on services demand", "US payrolls report shows hiring slowed",
                        "미국 11월 소비자물가 상승, 주거비 영향"]
        articles = [{"title": title, "url": f"https://example.org/news/{i}",
                     "published_at": (now - timedelta(hours=2 + i * 2)).isoformat()}
                    for i, title in enumerate(event_titles + alternatives)]
        # The third replacement is available only in the existing 72-hour window.
        articles[-1]["published_at"] = (now - timedelta(hours=50)).isoformat()
        baseline = deduplicate_and_rank(articles, {**self.rules, "cover_event_limit": None}, now,
                                       section="economy", policies=policies)
        ranked = deduplicate_and_rank(articles, self.rules, now, section="economy", policies=policies)
        event_scores = [a["rank"] for a in baseline if a["title"] in event_titles]
        self.assertEqual(5, len(event_scores))
        keys = {cover_event("economy", title, "decision", now, policies, {}) for title in event_titles}
        self.assertEqual({("policy", "us", now.date() - timedelta(days=1))}, keys)
        self.assertEqual(keys.pop(), cover_event("economy", "December Fed Rate Decision Recap", "decision", now, policies, {}))
        self.assertIsNone(cover_event("economy", "October FOMC statement revisited", "decision", now, policies, {}))
        cover, extra = ranked[:5], ranked[5:]
        event_cover = [a for a in cover if a["title"] in event_titles]
        self.assertEqual(sorted(event_scores, reverse=True)[:2], [a["rank"] for a in event_cover])
        self.assertEqual(set(alternatives), {a["title"] for a in cover} - set(event_titles))
        self.assertTrue(all(a["top_eligible"] for a in cover))
        self.assertTrue(all(not a["top_eligible"] for a in extra))
        self.assertEqual(len(articles), len({a["url"] for a in ranked}))
        self.assertEqual({a["url"]: a["rank_breakdown"] for a in baseline}, {a["url"]: a["rank_breakdown"] for a in ranked})
        fallback = deduplicate_and_rank(articles[:5], self.rules, now, section="economy", policies=policies)
        self.assertEqual(2, sum(item["top_eligible"] for item in fallback))
        self.assertEqual(5, len(fallback))

    def test_december_11_public_cpi_headlines_share_one_event_without_backfill(self):
        published = [
            ("CPI Report Live Updates: Inflation Edges Down", "www.nytimes.com", "2026-12-10T20:41:34Z"),
            ("美11월 소비자물가, 유가 하락에 오름세 꺾여…전월 대비 0.1%↓(종합)", "www.yna.co.kr", "2026-12-10T14:53:28Z"),
            ("美 11월 소비자물가 전월比 0.1% 하락…5개월 만에 내려", "www.sentv.co.kr", "2026-12-11T00:05:51Z"),
            ("소비자물가 5개월 만에 하락‥긴축 기조 유지", "imnews.imbc.com", "2026-12-10T21:34:57Z"),
            ("미 CPI 인플레 11월에 3.7%로 하락…월간 물가도 0.1% 떨어져 (종합)", "www.newsis.com", "2026-12-10T13:57:16Z"),
            ("Core CPI rises, Federal Reserve hikes rates, Nvidia cuts Huang pay to just $1", "finance.yahoo.com", "2026-12-10T14:41:04Z"),
            ("US inflation remains high, but lower gasoline prices offer some relief", "www.reuters.com", "2026-12-10T20:30:45Z"),
        ]
        articles = [{"url": f"https://news.google.com/rss/articles/cpi-{index}", "publisher_url": f"https://{domain}",
                     "title": title, "published_at": date} for index, (title, domain, date) in enumerate(published)]
        self.assertEqual({("release", "cpi", "us", "2026-11", None)}, set(macro_keys(articles).values()))
        now = datetime(2026, 12, 11, 0, 30, tzinfo=UTC)
        ranked = deduplicate_and_rank(articles, self.rules, now, section="economy")
        self.assertEqual(2, sum(item["top_eligible"] for item in ranked))
        self.assertEqual({item["url"] for item in articles}, {item["url"] for item in ranked})
        self.assertEqual(len(articles), len(ranked))

    def test_macro_releases_separate_country_series_period_and_vintage(self):
        titles = [
            "U.S. November Consumer Price Index fell", "미국 11월 소비자물가지수 발표", "한국 11월 소비자물가 상승",
            "U.S. October CPI report released", "U.S. November Producer Price Index rose", "美 11월 생산자물가지수 상승",
            "BLS November Nonfarm Payrolls Report Shows Slower Hiring", "미국 11월 비농업 고용지표 발표",
            "BEA Q3 GDP: second estimate released", "미국 3분기 경제성장률 잠정치 발표", "BEA Q3 GDP: final estimate released",
            "U.S. November Personal Consumption Expenditures price index rose", "미국 11월 개인소비지출 물가지수 발표",
            "Consumer Price Index fell in November", "U.S. January CPI report will be released next month",
        ]
        articles = [{"url": str(index), "title": title, "published_at": "2026-12-10T14:00:00Z"}
                    for index, title in enumerate(titles)]
        keys = macro_keys(articles)
        for first, second in ((0, 1), (4, 5), (6, 7), (8, 9), (11, 12)):
            self.assertIsNotNone(keys[str(first)])
            self.assertEqual(keys[str(first)], keys[str(second)])
        separate = [keys[str(index)] for index in (0, 2, 3, 4, 6, 8, 10, 11)]
        self.assertEqual(len(separate), len(set(separate)))
        self.assertIsNone(keys.get("13"))
        self.assertIsNone(keys.get("14"))

    def test_texans_injury_quota_keeps_other_players_and_abstains_from_backfill(self):
        titles = ["Texans injury updates: Danielle Hunter trending up for Commanders game",
                  "Danielle Hunter injury weighs on Texans defense", "Danielle Hunter questionable in Texans injury update",
                  "Texans injury update: Woody Marks recovering after ankle injury",
                  "Texans trade Danielle Hunter in offseason roster shakeup"]
        articles = [{"title": title, "url": f"https://example.org/injury/{i}", "published_at": "2026-12-10T18:00:00Z"}
                    for i, title in enumerate(titles)]
        ranked = deduplicate_and_rank(articles, self.rules, datetime(2026, 12, 11, tzinfo=UTC), section="texans")
        cover = [item for item in ranked if item["top_eligible"]]
        self.assertEqual(4, len(cover))
        self.assertEqual(2, sum(item["rank_reason"] == "injury" and "Danielle Hunter" in item["title"] for item in cover))
        self.assertTrue(any("Woody Marks" in item["title"] for item in cover))
        self.assertEqual(len(articles), len(ranked))

    def test_cover_events_distinguish_players_and_event_types(self):
        published = datetime(2026, 12, 10, tzinfo=UTC)
        def event(title, reason="injury", section="texans", texans=None):
            return cover_event(section, title, reason, published, {}, texans or {})
        first = event("Texans place David Montgomery on injured reserve")
        self.assertIsNotNone(first)
        self.assertEqual(first, event("David Montgomery's Injury Status for Rest of Texans' Season"))
        second = event("Texans place Woody Marks on injured reserve")
        self.assertIsNotNone(second)
        self.assertNotEqual(first, second)
        self.assertIsNone(event("Texans suffer season-ending injury"))
        self.assertNotEqual(first, event("Texans release David Montgomery", reason="analysis"))
        us_cpi = event("US November CPI rose as services rebounded", section="economy")
        self.assertIsNotNone(us_cpi)
        self.assertEqual(us_cpi, event("미국 11월 소비자물가 상승 발표", section="economy"))
        self.assertNotEqual(us_cpi, event("미국 10월 소비자물가 상승 발표", section="economy"))
        self.assertNotEqual(us_cpi, event("미국 11월 고용지표 발표", section="economy"))
        self.assertNotEqual(us_cpi, event("한국 11월 소비자물가 상승 발표", section="economy"))
        game = {"next_game": {"game_id": "2026_14_HOU_WAS", "opponent_name": "Washington Commanders", "round": "WEEK 14"}}
        preview = event("Texans Week 14 at Commanders: matchup preview", "preview", texans=game)
        self.assertIsNotNone(preview)
        self.assertIsNone(event("Texans Week 4 at Commanders: matchup preview", "preview", texans=game))
        self.assertNotEqual(preview, event("How to watch Texans at Commanders", "watch", texans=game))

    def test_macro_relevance_and_publication_age_bands(self):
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
        for hours, points in ((6, 40), (12, 35), (24, 30), (48, 20), (72, 10), (168, 3)):
            ranked = deduplicate_and_rank([{**items[0], "published_at": (now - timedelta(hours=hours)).isoformat()}],
                                          self.rules, now, section="economy")
            self.assertEqual(points, ranked[0]["rank_breakdown"]["freshness"])
            self.assertEqual(hours <= 72, ranked[0]["top_eligible"])
        ranked = deduplicate_and_rank(items, self.rules, now, section="economy")
        self.assertNotIn("https://publisher.example/local", {item["url"] for item in ranked})
        self.assertEqual([], deduplicate_and_rank([{**items[0], "published_at": None}], self.rules, now, section="economy"))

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
        result = deduplicate_and_rank(items, self.rules, now, section="economy")
        self.assertEqual(len(result), 1)

    def test_ended_events_and_watch_duplicate_while_analysis_stays(self):
        now = datetime(2026, 12, 10, 1, tzinfo=UTC)
        def item(key, title, stamp):
            return {"url": f"https://example.org/{key}", "title": title, "published_at": stamp}
        published = "2026-12-09T16:00:00Z"
        fed = {"decision_date": "2026-12-09", "released_at": "2026-12-09T19:00:00Z"}
        econ = [item("preview", "FOMC preview: Fed rate hike expected December 9", published),
                item("kr-preview", "뉴욕증시, 연준 기준금리 결정 앞두고 하락 출발", published),
                item("result", "Federal Reserve issues FOMC statement", "2026-12-09T19:00:00Z"),
                item("future", "Fed policy outlook for next year", published)]
        results = deduplicate_and_rank(econ, self.rules, now, section="economy", policies={"us": fed})
        self.assertEqual({"result", "future"}, {x["url"].rsplit("/", 1)[-1] for x in results})
        schedule = {"last_game": {"status": "FINAL", "opponent_name": "Pittsburgh Steelers", "round": "WEEK 13"},
                    "next_game": {"opponent_name": "Washington Commanders", "game_id": "week14"}}
        games = [item(key, title, published) for key, title in (
            ("old-watch", "How to watch Texans vs Steelers"), ("old-preview", "Texans vs Steelers matchup preview"),
            ("recap", "Texans lose to Steelers: postgame recap"),
            ("watch-one", "How to watch Texans vs Commanders"), ("watch-two", "Texans at Commanders TV channel"),
            ("injury", "Texans injury update: Player Test out for season"),
        )]
        results = deduplicate_and_rank(games, self.rules, now, section="texans", texans=schedule)
        self.assertEqual(3, len(results))
        self.assertEqual({"result", "injury", "watch"}, {x["rank_reason"] for x in results})
        self.assertTrue(all(not x["top_eligible"] for x in results if x["rank_reason"] == "watch"))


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
        self.assertEqual([item["kind"] for item in selected], ["official", "survey", "analysis", "analysis"])
        self.assertEqual([item["scope"] for item in selected], ["official", "next", "next", "general"])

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

