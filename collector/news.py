from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import quote_plus, urlsplit

import feedparser
from zoneinfo import ZoneInfo

from .http import HttpClient
from .article_links import host, link_fields, prefer_publisher_links, safe_link
from .utils import (
    clean_text,
    infer_source_from_title,
    iso_utc,
    parse_datetime,
    stable_id,
)


ECONOMY_KEYWORDS = {
    "통화정책": (40, ("기준금리", "한국은행", "금융통화위원회", "연준", "federal reserve", "fomc", "interest rate", "powell", "통화정책", "금리 인하", "금리 인상")),
    "경제지표": (20, ("cpi", "pce", "inflation", "고용", "실업률", "소비자물가", "경제성장률", "gdp", "jobs report", "payroll")),
    "주요 이슈": (20, ("관세", "무역", "원유", "oil", "global economy", "세계 경제", "가계부채", "부동산")),
    "금융시장": (10, ("환율", "원달러", "국채", "채권", "treasury", "yield", "금융시장", "dollar")),
    "경제정책": (10, ("재정정책", "정부 정책", "예산", "fiscal", "treasury department")),
}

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
        published_text = entry.get("published")
        published = parse_datetime(published_text)
        if published and source.get("timezone"):
            # This publisher emits local ISO datetimes without an offset.
            try:
                local = datetime.fromisoformat(published_text)
            except ValueError:
                local = None
            if local and local.tzinfo is None:
                published = local.replace(tzinfo=ZoneInfo(source["timezone"]))
        elif published and not re.search(r"(?i)Z$|[+-]\d{2}:?\d{2}$|\b(?:GMT|UTC)\b", published_text):
            published = None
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
