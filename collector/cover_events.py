"""Conservative event keys for the cover quota. These never deduplicate articles."""

import re
from datetime import date, datetime, timedelta

from .economy import release_at
from .forecasts import CENTRAL_BANK, MONTH_NUMBERS, MONTH_WORD, ZONES
from .macro_events import macro_key, macro_mention
from .utils import parse_datetime


def matches_game(title: str, game: dict) -> bool:
    nickname = game.get("opponent_name", "").split()
    terms = [nickname[-1]] if nickname else []
    if re.search(r"\b(?:vs\.?|at|against)\b", title, re.I) and game.get("opponent"):
        terms.append(game["opponent"])
    if game.get("round", "").startswith("WEEK "):
        terms.append(game["round"])
    return bool(terms and re.search(r"\b(?:" + "|".join(map(re.escape, terms)) + r")\b", title, re.I))


POLICY_RESULT = re.compile(
    r"\b(?:rais(?:e[sd]?|ing)|hik(?:e[sd]?|ing)|cut[s]?|lowers?|lowered|holds?|held|keeps?|kept|left)\b"
    r".{0,45}\b(?:rates?|range|federal funds)\b|\b(?:rate (?:hike|cut|hold)|fomc statement)\b"
    r"|\b(?:interest[- ]rate (?:increase|reduction)|(?:fed|fomc) (?:interest )?rate decision)\b"
    r"|(?:기준금리|금리).{0,22}(?:인상|인하|동결|올렸|올린|내렸|내린|결정)|통화정책방향\s*\(20", re.I,
)
NOT_RESULT = re.compile(
    r"\b(?:will|could|may|expected to|set to|likely to|calls? (?:on|for)|ahead of|bets? on|fears?)\b"
    r".{0,38}\b(?:raise|hike|cut|lower|hold|keep|rate (?:hike|cut|hold))\b"
    r"|(?:인상|인하|동결)\s*(?:가능성|할 듯|할까|하나|전망|예상)|(?:예상|전망|가능성).{0,10}(?:인상|인하|동결)"
    r"|\b(?:next|upcoming|ahead of)\b.{0,28}\b(?:fed|fomc|rate decision)\b|금리\s*결정\s*(?:앞두|예정)|(?:차기|다음)\s*(?:금리 결정|금통위)", re.I,
)
US = re.compile(r"\bU\.?S\b|미국|(?<![가-힣])美|\b(?i:United States|American|BLS|nonfarm)\b")
MEETING_MONTH = re.compile(
    rf"\b({MONTH_WORD})\.?\s+(?:FOMC|Fed (?:meeting|(?:interest )?rate (?:decision|hike|cut|hold))|Federal Reserve meeting)\b"
    r"|(?<!\d)(1[0-2]|[1-9])월\s*(?:금통위|금융통화위원회|FOMC|연준\s*(?:회의|(?:기준)?금리\s*결정))", re.I,
)
PLAYER = r"([A-Z][A-Za-z’'.-]+ (?:[A-Z][A-Za-z’'.-]+|[A-Z]\.)(?: (?:Jr\.?|Sr\.?|II|III|IV))?)"
STOP_NAMES = {"a", "an", "and", "as", "commanders", "for", "foot", "houston", "injury", "latest", "of", "on", "out", "season", "texans", "the", "to", "when", "with", "will", "week", "report"}
INJURY_PLAYER = (
    re.compile(rf"\b(?i:place[sd]?|put[s]?|add[s]?|move[sd]?)\s+(?:(?:RB|QB|WR|TE|CB|LB|DE) )?{PLAYER}\s+(?i:on|to)\b"),
    re.compile(rf"\b{PLAYER}(?:['’]s)?\s+(?i:(?:season[- ]ending |foot |knee |ankle )?injury|out|placed|goes|headed|suffers?|returns?|recovering|limited|questionable|trending|ruled|rule out|status|will miss)\b"),
    re.compile(rf"\b(?i:injury update (?:on|for)|will)\s+{PLAYER}\s+(?i:return|miss|play)\b"),
)
ROSTER_PLAYER = re.compile(
    rf"\b((?i:signs?|signed|release[sd]?|waive[sd]?|trade[sd]?))\s+(?:(?:RB|QB|WR|TE|CB|LB|DE) )?{PLAYER}\b"
)


def _player_name(value: str) -> str | None:
    value = re.sub(r"['’]s$", "", value).casefold().replace(".", "").replace("’", "'")
    return None if set(value.split()) & STOP_NAMES else value


def policy_event(title: str, published: datetime, policies: dict) -> tuple | None:
    banks = [region for region, pattern in (
        ("us", CENTRAL_BANK["us"].search(title) or re.search(r"연준|연방준비제도", title)
         or (US.search(title) and "기준금리" in title)),
        ("kr", re.search(r"한국은행|한은|금통위|금융통화위원|\b(?:Bank of Korea|BOK)\b", title, re.I)),
    ) if pattern]
    clauses = re.split(r"[…;—]|\.{3,}", title)
    if len(banks) == 1 and any(POLICY_RESULT.search(clause) and not NOT_RESULT.search(clause) for clause in clauses):
        region = banks[0]
        policy = policies.get(region) or {}
        if policy.get("decision_date"):
            day = date.fromisoformat(policy["decision_date"])
            announced = parse_datetime(policy.get("released_at")) or release_at(day, ZONES[region])
            months = {int(match[2]) if match[2] else MONTH_NUMBERS[match[1].casefold()]
                      for match in MEETING_MONTH.finditer(title)}
            if (not months or day.month in months) and timedelta() <= published - announced <= timedelta(hours=72):
                return ("policy", region, day)

    return None


def cover_event(section: str, title: str, reason: str, published: datetime,
                policies: dict, texans: dict) -> tuple | None:
    if section == "economy":
        if event := policy_event(title, published, policies):
            return event
        mention = macro_mention({"title": title}, published)
        return macro_key(mention, []) if mention else None
    if reason == "injury":
        for pattern in INJURY_PLAYER:
            names = {_player_name(match[1]) for match in pattern.finditer(title)} - {None}
            if len(names) == 1:
                return ("injury", names.pop())
            if len(names) > 1:
                return None
    if match := ROSTER_PLAYER.search(title):
        if name := _player_name(match[2]):
            action = match[1].casefold()
            return ("roster", next(verb for verb in ("sign", "releas", "waiv", "trad") if action.startswith(verb)), name)
    game_kind = "injury-report" if reason == "injury" and re.search(r"\binjury report\b|부상자 명단", title, re.I) else reason
    if game_kind in {"result", "preview", "watch", "injury-report"}:
        # The same opponent may play twice. Use the expected game, and leave unanchored stories alone.
        game = texans.get("last_game" if game_kind == "result" else "next_game") or {}
        week = re.search(r"\bweek\s+\d+\b", title, re.I)
        if game.get("game_id") and (not week or week[0].casefold() == game.get("round", "").casefold()) and matches_game(title, game):
            return ("game", game_kind, game["game_id"])
    return None
