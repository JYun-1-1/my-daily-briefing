from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def assert_url(value: str | None, label: str) -> None:
    if value is None:
        return
    parts = urlsplit(value)
    assert parts.scheme in {"http", "https"} and parts.netloc, f"invalid URL in {label}: {value}"


def assert_article_links(item: dict, label: str) -> None:
    original, relay = item["original_url"], item["relay_url"]
    for value in (item["url"], original, relay):
        assert_url(value, label)
    assert original or relay, f"article URL missing in {label}"
    assert item["url"] == (original or relay), f"wrong effective URL in {label}"
    assert not original or urlsplit(original).hostname != "news.google.com", label
    assert not relay or urlsplit(relay).hostname == "news.google.com", label
    assert item["via_google_news"] == (original is None), label


def validate() -> None:
    data = read(ROOT / "data" / "briefing.json")
    status = read(ROOT / "data" / "status.json")
    public_data = read(ROOT / "public" / "data" / "briefing.json")
    public_status = read(ROOT / "public" / "data" / "status.json")
    assert data == public_data, "canonical and public briefing.json differ"
    assert status == public_status, "canonical and public status.json differ"
    assert data["schema_version"] == 1
    assert status["schema_version"] == 1
    success = datetime.fromisoformat(data["generated_at"].replace("Z", "+00:00"))
    assert status["generated_at"] == data["generated_at"]
    assert status["version_id"] == data["version_id"]
    if "checked_at" in data:
        checked = datetime.fromisoformat(data["checked_at"].replace("Z", "+00:00"))
        assert status["checked_at"] == data["checked_at"]
        assert checked >= success
        if status["successful_sources"] == 0:
            assert status["economy_new_count"] == status["texans_new_count"] == 0
    assert data.get("economy", {}).get("bok"), "BOK policy data missing"
    assert data.get("economy", {}).get("fed"), "Fed policy data missing"
    assert data.get("texans"), "Texans data missing"
    assert re.fullmatch(r"\d+(?:\.\d+)?%", data["economy"]["bok"]["rate"])
    assert re.fullmatch(r"\d+(?:\.\d+)?–\d+(?:\.\d+)?%", data["economy"]["fed"]["rate"])
    for key in ("bok", "fed"):
        policy = data["economy"][key]
        change = policy.get("change_pp")
        if change is not None:
            assert isinstance(change, (int, float)) and not isinstance(change, bool) and abs(change) <= 30
            assert (policy["decision"] == ("인상" if change > 0 else "인하" if change < 0 else "동결")), key
        pending = policy.get("pending_decision_date")
        if pending:
            assert pending > policy["decision_date"]
            assert any(row["date"] == pending and row["status"] == "결과 확인 중" for row in policy["schedule"])
        if "pending_decision_date" in policy:
            for row in policy["schedule"]:
                if row["status"] == "완료":
                    assert row.get("rate") and row.get("result"), f"unconfirmed completed meeting in {key}"
        if policy.get("next_decision_date"):
            assert policy["next_decision_date"] > policy["decision_date"]
        if (policy.get("rate_verification") or {}).get("status") == "matched":
            assert policy["rate_verification"]["rate"] == policy["rate"]

    if groups := data["economy"].get("forecasts"):
        config = read(ROOT / "config/settings.json")["forecasts"]
        assert set(groups) == {"kr", "us"}
        for region, policy in (("kr", "bok"), ("us", "fed")):
            group = groups[region]
            assert group["initial_count"] == config[region]["initial_count"]
            assert 1 <= group["initial_count"] <= config[region]["max_count"]
            assert len(group["items"]) <= config[region]["max_count"]
            assert len({article["id"] for article in group["items"]}) == len(group["items"])
            for article in group["items"]:
                assert article["title"] and article["source"] and article["url"]
                assert_article_links(article, f"{region} forecast")
                date.fromisoformat(article["publication_date"])
                assert article["scope"] in {"general", "next", "official"}
                if article["scope"] == "next":
                    assert article["meeting_date"]
                    assert article["meeting_date"] == data["economy"][policy]["next_decision_date"]
                if article["scope"] == "official":
                    assert article["target_label"]
        general_ids = {item["id"] for item in data["news"]["economy"]}
        assert set(data["economy"]["forecast_news_duplicates"]) <= general_ids
        print(f"validated forecasts: {len(groups['kr']['items'])} KR, {len(groups['us']['items'])} US")

    for section in ("economy", "texans"):
        ids = set()
        items = data.get("news", {}).get(section, [])
        if "news_initial_count" in data:
            assert sum(item.get("top_eligible", False) for item in items) <= data["news_initial_count"]
        for item in items:
            assert item["id"] not in ids, f"duplicate article id in {section}: {item['id']}"
            ids.add(item["id"])
            assert item.get("title"), f"missing title in {section}"
            assert_article_links(item, f"{section} article")
            if points := item.get("rank_breakdown"):
                assert item["rank"] == sum(points.values()) and 0 <= item["rank"] <= 100
            for field in ("title", "summary"):
                value = item.get(field) or ""
                assert "<script" not in value.casefold(), f"unsafe markup in {section} {field}"

    print(
        f"validated {len(data['news']['economy'])} economy and "
        f"{len(data['news']['texans'])} Texans articles; "
        f"{status['successful_sources']} sources successful"
    )


if __name__ == "__main__":
    validate()

