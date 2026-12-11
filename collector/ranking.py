from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timedelta

from .article_links import host, prefer_publisher_links
from .cover_events import cover_event, matches_game, policy_event
from .economy import release_at
from .forecasts import CENTRAL_BANK, PREVIEW, ZONES, _meeting_target
from .macro_events import macro_keys
from .utils import normalize_url, parse_datetime, title_similarity


def urls(item: dict) -> set[str]:
    return {normalize_url(value) for value in (item.get("original_url"), item.get("relay_url"), item.get("url")) if value}


def _past_policy_preview(title, published, policies):
    if not published or not (PREVIEW.search(title) or re.search(r"결정.{0,12}앞두|앞둔.{0,12}(결정|회의)|\bahead of\b", title, re.I)):
        return False
    future = re.search(r"차기|내년|다음\s*(?:달|회의|금통위)|next (?:year|month|meeting)|in 20\d{2}", title, re.I)
    mentions_us = CENTRAL_BANK["us"].search(title) or re.search(r"연준|연방준비제도", title)
    mentions_kr = re.search(r"한국은행|한은|금통위|금융통화위원", title)
    for region, policy in policies.items():
        mentions_bank = mentions_us if region == "us" else mentions_kr or (not mentions_us and CENTRAL_BANK["kr"].search(title))
        if not policy or not mentions_bank or not policy.get("decision_date"):
            continue
        zone = ZONES[region]
        dates = {date.fromisoformat(row["date"]) for row in policy.get("schedule", [])}
        completed = date.fromisoformat(policy["decision_date"])
        dates.add(completed)
        local_day = published.astimezone(zone).date()
        target = _meeting_target(title, region, local_day, dates)
        if target is None and not future and completed - timedelta(days=7) <= local_day <= completed:
            target = completed
        released = parse_datetime(policy.get("released_at")) or release_at(completed, zone)
        if target and target <= completed and published < released:
            return True
    return False


def _same_update(section: str, title: str, reason: str, published: datetime | None, policies: dict) -> str | None:
    # Preserve reporting that adds interpretation, market reaction, an interview, or a different update.
    if re.search(r"분석|기자간담회|의장|\b(analysis|reacts?|what|why|how|says?|interview|market|stocks?|yields?|treasuries|dot plot|minutes)\b", title, re.I):
        return None
    if section == "economy" and reason == "decision" and published:
        for region, policy in policies.items():
            if not policy or not CENTRAL_BANK[region].search(title) or not policy.get("decision_date"):
                continue
            day = date.fromisoformat(policy["decision_date"])
            announced = parse_datetime(policy.get("released_at")) or release_at(day, ZONES[region])
            if timedelta(0) <= published - announced <= timedelta(hours=24):
                return f"decision:{region}:{day}"
    if section == "texans" and reason == "injury" and re.search(r"\b(injured reserve|placed on IR|season.ending|miss (?:the )?season)\b", title, re.I):
        player = re.search(
            r"\b(?:[A-Z][a-z'’-]+ |(?:RB|QB|WR|TE|CB|LB|DE) )([A-Z][a-z'’-]+)(?=(?:'s)?\s+"
            r"(?i:on (?:injured reserve|ir)|with |will |injury\b|out |placed |heads? |goes |to miss))",
            title,
        )
        if player:
            return "injured-reserve:" + player[1].casefold()
    return None


def _score(item, rules, settings, time_score):
    title = item["title"]
    event = next((rule for rule in rules["importance"] if re.search(rule["pattern"], title, re.I)), None)
    if event and event["id"] == "release" and re.search(r"발표\s*(?:앞두|예정)|\b(?:will be released|what to expect|ahead of the release)\b", title, re.I):
        event = None
    importance = event["points"] if event else rules["default_importance"]
    topic = (settings["weights"]["relevance"] if re.search(rules["primary"], title, re.I) else
             rules["secondary_relevance"] if re.search(rules["secondary"], title, re.I) else 0)
    domain = host(item.get("original_url") or item.get("publisher_url"))
    trust = settings["default_source_points"]
    for tier in settings["source_tiers"]:
        if any(domain == name or domain.endswith("." + name) for name in tier["domains"]):
            trust = tier["points"]
            break
    points = {key: min(value, settings["weights"][key]) for key, value in
              {"freshness": time_score, "importance": importance, "relevance": topic, "source": trust}.items()}
    return points, event["id"] if event else "general"


def deduplicate_and_rank(items: list[dict], settings: dict, now: datetime, *, section: str,
                         policies: dict | None = None, texans: dict | None = None) -> list[dict]:
    rules = settings["sections"][section]
    weights = settings["weights"]
    last_game = (texans or {}).get("last_game") or {}
    next_game = (texans or {}).get("next_game") or {}
    candidates = []
    for item in prefer_publisher_links(items):
        if not item["url"]:
            continue
        published = parse_datetime(item.get("published_at"))
        age = (now - published).total_seconds() / 3600 if published else None
        if age is not None and age < 0:
            continue
        freshness = next((points for hours, points in settings["freshness_bands"] if age is not None and age <= hours), 0)
        points, reason = _score(item, rules, settings, freshness)
        if points["relevance"] < settings["min_relevance"] or points["importance"] < settings["min_importance"]:
            continue
        event_key = _same_update(section, item["title"], reason, published, policies or {})
        if section == "texans":
            pregame = reason in {"watch", "preview"} or re.search(r"\b(can .+ win|prediction|what to watch|before kickoff)\b", item["title"], re.I)
            still_relevant = re.search(rules["ongoing"], item["title"], re.I)
            if pregame and not still_relevant and last_game.get("status") == "FINAL" and matches_game(item["title"], last_game) and not matches_game(item["title"], next_game):
                continue
            if reason == "watch" and matches_game(item["title"], next_game):
                event_key = "watch:" + next_game["game_id"] if next_game.get("game_id") else None
        elif _past_policy_preview(item["title"], published, policies or {}):
            continue
        exceptional = bool(item.get("original_url") and points["source"] == weights["source"] and
                           re.search(rules["ongoing"], item["title"], re.I))
        limit = settings["exception_days"] if exceptional else settings["retention_days"]
        if age is not None and age > limit * 24:
            continue
        if age is None and not exceptional:
            continue
        item.update(rank=sum(points.values()), rank_breakdown=points, rank_reason=reason, top_eligible=False)
        candidates.append((item, age, event_key))

    candidates.sort(key=lambda row: (
        row[0]["rank"], bool(row[0]["original_url"]), len(row[0].get("summary") or ""), row[0].get("published_at") or ""
    ), reverse=True)
    kept = []
    for item, age, event in candidates:
        keys = urls(item)
        duplicate = next((existing for existing, past_age, past_event in kept if keys & urls(existing) or (
            event and event == past_event and age is not None and past_age is not None and abs(age - past_age) <= settings["duplicate_window_hours"]
        ) or (age is not None and past_age is not None and abs(age - past_age) <= settings["duplicate_window_hours"] and
              title_similarity(item["title"], existing["title"]) >= settings["title_similarity_threshold"])), None)
        if duplicate:
            if keys & urls(duplicate):
                for field in ("original_url", "relay_url"):
                    if not duplicate[field] and item[field]:
                        duplicate[field] = item[field]
                duplicate["url"] = duplicate["original_url"] or duplicate["relay_url"]
                duplicate["via_google_news"] = not bool(duplicate["original_url"])
            continue
        kept.append((item, age, event))

    # Preserve the existing 48h-first order, then consider the existing 72h window.
    eligible = [(item, age) for item, age, _ in kept if age is not None and not item.get("forecast_duplicate") and
                item["rank_breakdown"]["importance"] >= settings["cover_min_importance"] and
                any(age <= hours for hours in settings["cover_hours"])]
    eligible.sort(key=lambda row: next(i for i, hours in enumerate(settings["cover_hours"]) if row[1] <= hours))
    cover = []
    occurrences = Counter()
    limit = settings.get("cover_event_limit", 2)
    count = settings["initial_count"]
    releases = macro_keys([item for item, _ in eligible]) if limit and section == "economy" else {}
    for item, _ in eligible:
        if len(cover) == count:
            break
        events = ()
        if limit:
            published = parse_datetime(item["published_at"])
            if section == "economy":
                events = (releases.get(item["url"]), policy_event(item["title"], published, policies or {}))
            else:
                events = (cover_event(section, item["title"], item["rank_reason"], published, policies or {}, texans or {}),)
        keys = tuple(key for key in events if key is not None)
        if any(occurrences[key] >= limit for key in keys):
            continue
        occurrences.update(keys)
        item["top_eligible"] = True
        cover.append(item)
    return (cover + [item for item, _, _ in kept if not item["top_eligible"]])[:settings["max_count"]]
