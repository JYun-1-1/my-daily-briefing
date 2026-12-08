from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import quote_plus, urlsplit

import feedparser
from zoneinfo import ZoneInfo

from .http import HttpClient
from .article_links import host, link_fields, prefer_publisher_links, safe_link
from .utils import (
    clean_text,
    infer_source_from_title,
    iso_utc,
    normalize_url,
    parse_datetime,
    stable_id,
    title_similarity,
)


ECONOMY_KEYWORDS = {
    "통화정책": (40, ("기준금리", "한국은행", "금융통화위원회", "연준", "federal reserve", "fomc", "interest rate", "powell", "통화정책", "금리 인하", "금리 인상")),
    "경제지표": (20, ("cpi", "pce", "inflation", "고용", "실업률", "소비자물가", "경제성장률", "gdp", "jobs report", "payroll")),
    "주요 이슈": (20, ("관세", "무역", "원유", "oil", "global economy", "세계 경제", "가계부채", "부동산")),
    "금융시장": (10, ("환율", "원달러", "국채", "채권", "treasury", "yield", "금융시장", "dollar")),
    "경제정책": (10, ("재정정책", "정부 정책", "예산", "fiscal", "treasury department")),
}

PRIMARY_MACRO_HEADLINE = re.compile(
    r"기준금리|금통위|금융통화위원회|소비자물가|경제성장률|국내총생산|실업률|고용지표|"
    r"\b(FOMC|GDP|CPI|PCE|fed funds rate|interest rates?|payrolls?)\b",
    re.IGNORECASE,
)


def google_news_url(query: str, locale: str, country: str) -> str:
    language = "ko" if locale == "ko" else "en-US"
    ceid = f"{country}:{'ko' if locale == 'ko' else 'en'}"
    return f"https://news.google.com/rss/search?q={quote_plus(query)}&hl={language}&gl={country}&ceid={ceid}"


def classify_economy(text: str, fallback: str) -> tuple[str, int]:
    lowered = text.casefold()
    best = (fallback, 0)
    for category, (weight, keywords) in ECONOMY_KEYWORDS.items():
        hits = sum(1 for keyword in keywords if keyword.casefold() in lowered)
        if hits and weight + min(hits, 4) > best[1]:
            best = (category, weight + min(hits, 4))
    return best


def _entry_image(entry) -> str | None:
    for field in ("media_content", "media_thumbnail"):
        values = entry.get(field, []) or []
        for value in values:
            url = value.get("url")
            if url and url.startswith("https://"):
                return url
    return None


def fetch_feed(client: HttpClient, source: dict, section: str) -> list[dict]:
    url = source.get("url")
    if source["type"] == "google_news":
        url = google_news_url(source["query"], source["locale"], source["country"])
    response = client.get(url)
    parsed = feedparser.parse(response.content)
    if parsed.bozo and not parsed.entries:
        raise ValueError(f"RSS parse failed: {source['id']}: {parsed.bozo_exception}")

    items: list[dict] = []
    for entry in parsed.entries:
        raw_title = clean_text(entry.get("title"), 500)
        raw_url = entry.get("link", "").strip()
        if not raw_title or not safe_link(raw_url):
            continue
        publisher_url = safe_link(entry.get("source", {}).get("href"))
        if source["type"] == "google_news" and host(raw_url) != "news.google.com":
            if not publisher_url or host(raw_url) != host(publisher_url) or urlsplit(raw_url).path in {"", "/"}:
                continue
        title = raw_title
        publisher = source["name"]
        if source["type"] == "google_news":
            title, publisher = infer_source_from_title(raw_title, source["name"])
            publisher = clean_text(entry.get("source", {}).get("title"), 100) or publisher
        summary = clean_text(entry.get("summary") or entry.get("description"), 420)
        published_text = entry.get("published") or entry.get("updated")
        published = parse_datetime(published_text)
        if published and source.get("timezone"):
            # This publisher emits local ISO datetimes without an offset.
            try:
                local = datetime.fromisoformat(published_text)
            except ValueError:
                local = None
            if local and local.tzinfo is None:
                published = local.replace(tzinfo=ZoneInfo(source["timezone"]))
        author = clean_text(entry.get("author"), 100) or None
        category = source.get("category", section)
        score = 0
        if section == "economy":
            category, score = classify_economy(f"{title} {summary}", category)
            if source.get("topic_only") and not score:
                continue
        elif section == "texans":
            lowered = f"{title} {summary}".casefold()
            if "houston texans" not in lowered and "texans" not in lowered:
                continue
            score = 30 if source.get("official") else 20
            if any(word in lowered for word in ("injury", "roster", "trade", "contract", "coach", "draft")):
                score += 4
        items.append(
            link_fields({
                "id": stable_id(raw_url, title),
                "title": title,
                "url": raw_url,
                "source": publisher,
                **({"publisher_url": publisher_url} if publisher_url else {}),
                "source_id": source["id"],
                "author": author,
                "published_at": iso_utc(published),
                "summary": summary or None,
                "image_url": _entry_image(entry),
                "category": category,
                "official": bool(source.get("official")),
                "score": score,
            })
        )
    return items


def deduplicate_and_rank(items: list[dict], settings: dict, now: datetime, *, economy: bool = False) -> list[dict]:
    retention = now - timedelta(days=settings["retention_days"])
    candidates = []
    for item in prefer_publisher_links(items):
        if not item["url"]:
            continue
        published = parse_datetime(item.get("published_at"))
        if published and published < retention:
            continue
        candidates.append(item)

    candidates.sort(key=lambda item: (bool(item["original_url"]), item.get("published_at") or ""), reverse=True)
    kept: list[dict] = []
    seen_urls: dict[str, dict] = {}
    for item in candidates:
        url = normalize_url(item["url"])
        if url in seen_urls:
            if item["relay_url"] and not seen_urls[url]["relay_url"]:
                seen_urls[url]["relay_url"] = item["relay_url"]
            continue
        duplicate = False
        item_time = parse_datetime(item.get("published_at"))
        for existing in kept:
            existing_time = parse_datetime(existing.get("published_at"))
            close_in_time = not item_time or not existing_time or abs(item_time - existing_time) <= timedelta(hours=72)
            if close_in_time and title_similarity(item["title"], existing["title"]) >= settings["title_similarity_threshold"]:
                duplicate = True
                break
        if duplicate:
            continue
        seen_urls[url] = item
        kept.append(item)

    for item in kept:
        published = parse_datetime(item.get("published_at"))
        age_hours = max(0, (now - published).total_seconds() / 3600) if published else 720
        item["rank"] = round(float(item.get("score", 0)) + max(0, 18 - age_hours / 12), 2)
    kept.sort(key=lambda item: (item.get("rank", 0), item.get("published_at") or ""), reverse=True)
    initial = min(settings.get("initial_count", 0), settings["max_count"])
    if economy and initial and not any(item["original_url"] for item in kept[:initial]):
        # Give one recent, directly sourced macro headline a place in the initial edition.
        for index, item in enumerate(kept[initial:], start=initial):
            if not item["original_url"]:
                continue
            published = parse_datetime(item.get("published_at"))
            if published and now - timedelta(days=2) <= published <= now and PRIMARY_MACRO_HEADLINE.search(item["title"]):
                kept.insert(initial - 1, kept.pop(index))
                break
    return kept[: settings["max_count"]]

