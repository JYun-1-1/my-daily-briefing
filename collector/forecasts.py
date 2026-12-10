from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from .article_links import prefer_publisher_links
from .news import fetch_feed
from .utils import iso_utc, normalize_url, parse_datetime, stable_id


ZONES = {"kr": ZoneInfo("Asia/Seoul"), "us": ZoneInfo("America/New_York")}
CENTRAL_BANK = {
    "kr": re.compile(r"한국은행|한은|금통위|금융통화위원|기준금리|최종금리"),
    "us": re.compile(r"\b(fed|fomc|federal reserve|fedwatch|federal funds)\b", re.I),
}
SIGNAL = {
    "kr": re.compile(r"전망|예상|관측|가능성|보인다|할 듯|할듯|내다|설문|컨센서스|POLL|프리뷰|점도표", re.I),
    "us": re.compile(r"\b(forecast|outlook|poll|survey|preview|consensus|expected|likely|expect\w*|will|could|should|dot plot|fedwatch)\b|\bis set to\b", re.I),
}
RATE = {
    "kr": re.compile(r"금리|(?:인상|인하|동결)|점도표|통화정책"),
    "us": re.compile(r"\b(rate[s]?|hike[s]?|cut[s]?|hold|pause|dot plot|fedwatch)\b", re.I),
}
SURVEY = re.compile(r"\b(poll|survey|consensus)\b|설문|컨센서스|전문가.{0,14}조사", re.I)
INSTITUTION = re.compile(r"증권|투자은행|연구원|연구소|리서치|금융기관|\b(bank of america|goldman sachs|jpmorgan|morgan stanley|nomura|citi|ubs|barclays|deutsche bank|wells fargo|abn amro)\b", re.I)
PREVIEW = re.compile(r"\b(preview|poll|survey|next meeting|this meeting|will|could|expected|expect[s]?)\b|POLL|프리뷰|설문|금통위.{0,16}(전망|예상)|회의.{0,16}(전망|예상)|회의 앞두|금통위 앞두|\d{1,2}일.{0,10}(금통위|기준금리)", re.I)
PAST_REFERENCE = re.compile(r"\blast (week|month|meeting)\b|지난\s*(회의|금통위|주|달)|\b(hiked|cut|held|raised) rates\b|금통위\s*리뷰", re.I)
KIND_PRIORITY = {"survey": 0, "official": 1, "institution": 2, "interview": 3, "analysis": 4}
MONTH_NUMBERS = {name.casefold(): n for n in range(1, 13) for name in (calendar.month_name[n], calendar.month_abbr[n])}
MONTH_WORD = "|".join(MONTH_NUMBERS)


def _kind(title: str, region: str, source: str) -> str | None:
    if not all(pattern[region].search(title) for pattern in (CENTRAL_BANK, SIGNAL, RATE)):
        return None
    if region == "kr" and CENTRAL_BANK["us"].search(title) and not re.search(r"한은|한국은행|금통위", title):
        return None
    if region == "us" and re.search(r"bank of korea|\bBOK\b|한국은행|금통위", title, re.I):
        return None
    if re.search(r"국고채 금리|장기채 금리|채권금리 POLL|treasury yield|mortgage rates?", title, re.I):
        return None
    if re.search(r"금리 전망치?를?\s*(상향|하향)한|fed\s+(chair\s+)?(nominee|nomination)\b", title, re.I):
        return None
    if SURVEY.search(title):
        return "survey"
    if INSTITUTION.search(f"{title} {source}"):
        return "institution"
    if re.search(r"인터뷰|\binterview\b", title, re.I):
        return "interview"
    return "analysis"


def _meeting_target(title: str, region: str, published: date, meetings: set[date]) -> date | None:
    if not PREVIEW.search(title) or PAST_REFERENCE.search(title):
        return None
    if region == "kr":
        explicit = [(int(m), int(d)) for m, d in re.findall(r"(\d{1,2})월\s*(\d{1,2})일", title)]
        months = {int(m) for m in re.findall(r"(?<!\d)(\d{1,2})월", title)}
        if not explicit and not months:
            days = {int(d) for d in re.findall(r"(?<!\d)(\d{1,2})일\s*(?:금통위|기준금리)", title)}
            matches = {day for day in meetings if day.day in days and 0 <= (day - published).days <= 14}
            if len(matches) == 1:
                return next(iter(matches))
    else:
        before = re.findall(rf"\b({MONTH_WORD})\.?\s+(\d{{1,2}})\b", title, re.I)
        after = [(m, d) for d, m in re.findall(rf"(?<!\d)(\d{{1,2}})\s+({MONTH_WORD})\b", title, re.I)]
        explicit = [(MONTH_NUMBERS[m.casefold()], int(d)) for m, d in before + after]
        months = {MONTH_NUMBERS[m.casefold()] for m in re.findall(rf"\b({MONTH_WORD})\b", title, re.I)}

    candidates = {day for day in meetings if abs((day - published).days) <= 70}
    if explicit:
        # FOMC previews can name either the opening or decision date.
        picked = {
            day for day in candidates
            if (day.month, day.day) in explicit or (
                region == "us" and ((day - timedelta(days=1)).month, (day - timedelta(days=1)).day) in explicit
            )
        }
        return next(iter(picked)) if len(picked) == 1 else None
    if len(months) == 1:
        picked = {day for day in candidates if day.month in months}
        return next(iter(picked)) if len(picked) == 1 else None
    if re.search(r"\b(this|next) week\b|이번\s*주|다음\s*주", title, re.I):
        start = published - timedelta(days=published.weekday())
        if re.search(r"\bnext week\b|다음\s*주", title, re.I):
            start += timedelta(days=7)
        picked = {day for day in meetings if start <= day < start + timedelta(days=7) and day >= published}
        return next(iter(picked)) if len(picked) == 1 else None
    return None


def _official_item(title: str, url: str, source: str, released: date, target: str, region: str) -> dict:
    published = datetime.combine(released, datetime.min.time(), tzinfo=ZONES[region])
    return {
        "title": title, "url": url, "source": source, "kind": "official",
        "published_at": iso_utc(published), "publication_date": released.isoformat(),
        "target_label": target, "source_id": f"forecast-{region}-official",
    }


def fetch_official(client, region: str, sources: dict, now: datetime) -> dict:
    today = now.astimezone(ZONES[region]).date()
    if region == "us":
        url = sources["fed_calendar"]
        soup = BeautifulSoup(client.get(url).content, "html.parser")
        releases = {}
        for link in soup.select("a[href]"):
            match = re.fullmatch(r"/monetarypolicy/fomcprojtabl(\d{8})\.htm", link["href"])
            if match:
                released = datetime.strptime(match[1], "%Y%m%d").date()
                if released <= today:
                    releases[released] = urljoin(url, link["href"])
        released = max(releases)
        link = releases[released]
        material = BeautifulSoup(client.get(link).content, "html.parser")
        dot_row = next(row for row in material.select("tr") if "Midpoint of target range or target level" in row.get_text(" ", strip=True))
        years = re.findall(r"\b20\d{2}\b", dot_row.get_text(" ", strip=True))
        if not years:
            raise ValueError("SEP projection years missing")
        target = f"{years[0]}–{years[-1]}년 말 · 장기"
        return _official_item("Summary of Economic Projections", link, "Federal Reserve", released, target, region)

    for year in (today.year, today.year - 1):
        url = sources["bok_schedule"].format(year=year)
        soup = BeautifulSoup(client.get(url).text, "html.parser")
        candidates = []
        for row in soup.select("#tableId tbody tr"):
            heading = row.find("th")
            match = re.search(r"(\d{1,2})월\s*(\d{1,2})일", heading.get_text(" ", strip=True)) if heading else None
            if not match or int(match[1]) not in (2, 5, 8, 11):
                continue
            released = date(year, int(match[1]), int(match[2]))
            link = row.select_one('a[href*="/bbs/B0000169/view.do"]')
            if link and released <= today:
                candidates.append((released, urljoin(url, link["href"]), link.get_text(" ", strip=True)))
        if candidates:
            released, link, title = max(candidates)
            material = BeautifulSoup(client.get(link).text, "html.parser")
            if not re.search(r"점도표|조건부\s*금리\s*전망", material.get_text(" ", strip=True)):
                raise ValueError("BOK policy projection not verified")
            month_index = released.year * 12 + released.month - 1 + 6
            target = f"6개월 후 ({month_index // 12}년 {month_index % 12 + 1}월)"
            return _official_item(title, link, "한국은행 · 조건부 전망", released, target, region)
    raise ValueError("BOK projection release not found")


def same_article(left: dict, right: dict) -> bool:
    if normalize_url(left["url"]) == normalize_url(right["url"]):
        return True
    left_date = parse_datetime(left.get("published_at"))
    right_date = parse_datetime(right.get("published_at"))
    left_title = re.sub(r"[^\w]+", " ", left["title"].casefold()).strip()
    right_title = re.sub(r"[^\w]+", " ", right["title"].casefold()).strip()
    return (
        left_date is not None and right_date is not None
        and abs(left_date - right_date) <= timedelta(days=3)
        and SequenceMatcher(None, left_title, right_title).ratio() >= 0.94
    )


def _primary_publisher(item: dict, allowed: list[str]) -> bool:
    if not item.get("publisher_url") and not item.get("via_google_news"):
        return True
    host = urlsplit(item.get("publisher_url") or "").hostname or ""
    if re.search(r"\breuters poll\b", item["title"], re.I) and not host.endswith(".reuters.com") and host != "reuters.com":
        return False
    if host in {"finance.yahoo.com", "www.finance.yahoo.com"} and re.search(r"\bpoll shows\b", item["title"], re.I):
        return False
    return any(host == domain or host.endswith(f".{domain}") for domain in allowed)


def select_forecasts(items: list[dict], policy: dict, region: str, settings: dict, now: datetime) -> list[dict]:
    today = now.astimezone(ZONES[region]).date()
    next_text = policy.get("next_decision_date")
    next_meeting = date.fromisoformat(next_text) if next_text else None
    meetings = {date.fromisoformat(entry["date"]) for entry in policy.get("schedule", [])}
    if next_meeting:
        meetings.add(next_meeting)
    completed = date.fromisoformat(policy["decision_date"]) if policy.get("decision_date") else None
    if completed:
        meetings.add(completed)

    ranked = []
    for raw in prefer_publisher_links(items):
        if not raw["url"]:
            continue
        published = parse_datetime(raw.get("published_at"))
        if not published or published > now:
            continue
        day = date.fromisoformat(raw["publication_date"]) if raw.get("publication_date") else published.astimezone(ZONES[region]).date()
        kind = raw.get("kind") or _kind(raw["title"], region, raw["source"])
        if not kind:
            continue
        age = (today - day).days
        if kind != "official" and age > settings["retention_days"] and not raw.get("stale"):
            continue
        # Re-evaluate inferred targets on every run, including feed outages.
        verified = raw.get("verified_meeting_date") or raw.get("meeting_date")
        meeting = date.fromisoformat(verified) if verified else _meeting_target(raw["title"], region, day, meetings)
        if kind != "official" and meeting and (meeting < today or (completed and meeting <= completed)):
            continue
        if kind != "official" and not meeting and completed and 0 <= (completed - day).days <= 7:
            same_cycle = re.search(r"이번.{0,10}(회의|금통위|주)|앞두|\b(this week|this meeting|ahead of|next week)\b", raw["title"], re.I)
            future = re.search(r"내년|차기|다음\s*(회의|달)|\bnext (year|month|meeting)\b", raw["title"], re.I)
            if same_cycle and not future and PREVIEW.search(raw["title"]):
                continue
        scope = "official" if kind == "official" else "next" if meeting and meeting == next_meeting else "general"
        item = {
            key: raw[key] for key in ("title", "url", "original_url", "relay_url", "publisher_url",
                                      "source", "published_at", "source_id", "verified_meeting_date", "target_label")
            if key in raw
        }
        item.update(
            id=raw.get("id") or stable_id(raw["url"], raw["title"]), kind=kind, scope=scope,
            publication_date=day.isoformat(), meeting_date=meeting.isoformat() if meeting else None,
            via_google_news=raw["via_google_news"],
            stale=bool(raw.get("stale")), older=kind != "official" and age > settings["recent_days"],
        )
        # Keep the official series available even outside the news retention window.
        tier = 0 if kind == "official" else 4 if item["older"] else 1 if kind == "survey" and scope == "next" else 2 if scope == "next" else 3
        ranked.append(((tier, item["stale"], KIND_PRIORITY[kind], -published.timestamp(), item["via_google_news"]), item))

    selected = []
    # Prefer publisher permalinks when multiple feeds carry the same story.
    for rank, item in sorted(ranked, key=lambda pair: (pair[1]["stale"], pair[1]["via_google_news"], pair[0])):
        duplicate = next((existing for _, existing in selected if same_article(item, existing)), None)
        if duplicate is None:
            selected.append((rank, item))
        elif item["relay_url"] and not duplicate["relay_url"] and normalize_url(item["url"]) == normalize_url(duplicate["url"]):
            duplicate["relay_url"] = item["relay_url"]
    selected.sort(key=lambda pair: pair[0])
    limit = settings[region]["max_count"]
    return [item for _, item in selected[:limit]]


def collect_forecasts(client, settings: dict, sources: dict, policies: dict, previous: dict, now: datetime, statuses: list[dict], logger) -> dict:
    result = {}
    for region, policy in policies.items():
        config = settings[region]
        old = previous.get(region, {}).get("items", [])
        items = []
        failures = set()
        official_id = f"forecast-{region}-official"

        def run(source_id, callback):
            try:
                fetched = callback()
            except Exception:
                logger.exception("Forecast source failed: %s", source_id)
                failures.add(source_id)
                fetched = []
            statuses.append({
                "id": source_id, "ok": source_id not in failures, "checked_at": iso_utc(now),
                "item_count": len(fetched), "message": "전망 출처를 갱신하지 못했습니다." if source_id in failures else None,
            })
            items.extend(fetched)

        run(official_id, lambda: [fetch_official(client, region, sources, now)])
        for feed in config["feeds"]:
            run(feed["id"], lambda: [
                item for item in fetch_feed(client, feed, "forecast")
                if _primary_publisher(item, config["publishers"])
            ])
        for item in config.get("references", []):
            reference = {**item, "source_id": f"forecast-{region}-verified-link"}
            if item.get("meeting_date"):
                reference["verified_meeting_date"] = item["meeting_date"]
            items.append(reference)
        current_references = {item["url"] for item in config.get("references", [])}
        for item in old:
            if item.get("kind") == "official" and official_id not in failures:
                continue
            if item.get("source_id") == f"forecast-{region}-verified-link" and item["url"] not in current_references:
                continue
            if (item.get("relay_url") or item.get("via_google_news")) and item.get("source_id") not in failures:
                # Current feeds already apply the publisher and topic rules.
                continue
            items.append({**item, "stale": item.get("source_id") in failures})
        result[region] = {
            "initial_count": config["initial_count"],
            "items": select_forecasts(items, policy or {}, region, settings, now),
        }
    return result
