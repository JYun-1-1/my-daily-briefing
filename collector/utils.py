from __future__ import annotations

import hashlib
import html
import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from dateutil import parser as date_parser


TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gclid",
    "fbclid",
    "ocid",
}


def clean_text(value: str | None, max_length: int = 420) -> str:
    if not value:
        return ""
    decoded = html.unescape(value)
    text = BeautifulSoup(decoded, "html.parser").get_text(" ", strip=True) if "<" in decoded else decoded
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_length:
        return text
    return text[: max_length - 1].rstrip() + "…"


def normalize_url(value: str) -> str:
    parts = urlsplit(value.strip())
    query = [(key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True) if key.lower() not in TRACKING_PARAMS]
    host = parts.netloc.lower().removeprefix("www.")
    path = re.sub(r"/{2,}", "/", parts.path).rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower() or "https", host, path, urlencode(sorted(query)), ""))


def normalize_title(value: str) -> str:
    value = clean_text(value, 500).lower()
    value = re.sub(r"\s+[-|–—]\s+[^-|–—]{2,60}$", "", value)
    return re.sub(r"[^0-9a-z가-힣]+", " ", value).strip()


def stable_id(url: str, title: str = "") -> str:
    payload = f"{normalize_url(url)}\n{normalize_title(title)}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:20]


def parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = date_parser.parse(value)
    except (ValueError, TypeError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def title_similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, normalize_title(left), normalize_title(right)).ratio()


def infer_source_from_title(title: str, fallback: str) -> tuple[str, str]:
    match = re.match(r"^(.*?)\s+[-–—]\s+([^–—-]{2,80})$", title.strip())
    if not match:
        return title.strip(), fallback
    return match.group(1).strip(), match.group(2).strip()

