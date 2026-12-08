from __future__ import annotations

import re
import unicodedata
from datetime import timedelta
from urllib.parse import urlsplit

from .utils import parse_datetime


def safe_link(value: str | None) -> str | None:
    if not isinstance(value, str) or not value or any(ch.isspace() or ord(ch) < 32 for ch in value):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme in {"http", "https"} and parts.hostname and parts.username is None:
            return value
    except ValueError:
        pass
    return None


def host(value: str | None) -> str:
    link = safe_link(value)
    return (urlsplit(link).hostname or "").removeprefix("www.") if link else ""


def link_fields(item: dict) -> dict:
    """Normalize current and legacy records without rewriting a usable URL."""
    link = safe_link(item.get("url"))
    original = safe_link(item.get("original_url")) or (link if host(link) != "news.google.com" else None)
    if host(original) == "news.google.com":
        original = None
    relay = safe_link(item.get("relay_url")) or (link if host(link) == "news.google.com" else None)
    if host(relay) != "news.google.com":
        relay = None
    return {**item, "url": original or relay, "original_url": original, "relay_url": relay,
            "via_google_news": original is None and relay is not None}


def _title(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def prefer_publisher_links(items: list[dict]) -> list[dict]:
    """Match relay items against independent public publisher metadata. Never fetch the relay."""
    normalized = [link_fields(item) for item in items]
    direct = {}
    for item in normalized:
        url = item["original_url"]
        published = parse_datetime(item.get("published_at"))
        if not url or item["relay_url"] or not published:
            continue
        key = (host(url), _title(item["title"]))
        direct.setdefault(key, []).append((url, published))
    for index, item in enumerate(normalized):
        if not item["via_google_news"]:
            continue
        publisher = host(item.get("publisher_url"))
        published = parse_datetime(item.get("published_at"))
        title = _title(item["title"])
        if not publisher or not published or len(re.sub(r"\W", "", title)) < 12:
            continue
        matches = {
            url for url, date in direct.get((publisher, title), ())
            if abs(date - published) <= timedelta(days=1)
        }
        if len(matches) == 1:
            normalized[index] = link_fields({**item, "original_url": next(iter(matches))})
    return normalized
