from __future__ import annotations

import json
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from requests import RequestException

from .article_links import host, link_fields
from .utils import clean_text, iso_utc, parse_datetime, stable_id

CLUB = "houstontexans.com"
ARTICLE_PATH = re.compile(r"/news/[a-z0-9][a-z0-9-]+")


def fetch_club_news(client, source: dict, previous: list[dict]) -> list[dict]:
    """Use the public team news index and the linked articles' public metadata."""
    index = source["url"]
    soup = BeautifulSoup(client.get(index).content, "html.parser")
    links = list(dict.fromkeys(
        urljoin(index, anchor["href"]) for anchor in soup.select('a.d3-o-media-object[href][aria-label]')
        if ARTICLE_PATH.fullmatch(anchor["href"])
    ))[:8]
    if not links:
        raise ValueError("No article links in team news index")
    cached = {
        item["url"]: item for item in previous
        if item.get("source_id") == source["id"] and item.get("published_at")
    }
    items = []
    for url in links:
        if url in cached:
            items.append(link_fields(cached[url]))
            continue
        try:
            response = client.get(url)
        except RequestException:
            # A restriction or failed connection must not trigger a crawl of more pages.
            if not items:
                raise
            break
        if host(response.url) != CLUB:
            continue
        article = BeautifulSoup(response.content, "html.parser")
        canonical = article.select_one('link[rel="canonical"][href]')
        if not canonical or canonical["href"] != url:
            continue
        for script in article.select('script[type="application/ld+json"]'):
            try:
                metadata = json.loads(script.get_text())
            except (TypeError, ValueError):
                continue
            if not isinstance(metadata, dict):
                continue
            title = clean_text(metadata.get("headline"), 500)
            published = parse_datetime(metadata.get("datePublished"))
            if title and published:
                items.append(link_fields({
                    "id": stable_id(url, title), "title": title, "url": url,
                    "source": source["name"], "source_id": source["id"],
                    "published_at": iso_utc(published), "category": source["category"],
                    "official": True, "score": 30,
                }))
                break
    return items
