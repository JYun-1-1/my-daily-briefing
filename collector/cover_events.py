"""Conservative event keys for the cover quota. These never deduplicate articles."""

import re
from datetime import date, datetime, timedelta

from .economy import release_at
from .forecasts import CENTRAL_BANK, MONTH_NUMBERS, MONTH_WORD, ZONES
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
    r"|\binterest[- ]rate (?:increase|reduction)\b"
    r"|(?:기준금리|금리).{0,22}(?:인상|인하|동결|올렸|올린|내렸|내린)|통화정책방향\s*\(20", re.I,
)
NOT_RESULT = re.compile(
    r"\b(?:will|could|may|expected to|set to|likely to|calls? (?:on|for)|ahead of|bets? on|fears?)\b"
    r".{0,38}\b(?:raise|hike|cut|lower|hold|keep|rate (?:hike|cut|hold))\b"
    r"|(?:인상|인하|동결)\s*(?:가능성|할 듯|할까|하나|전망|예상)|(?:예상|전망|가능성).{0,10}(?:인상|인하|동결)", re.I,
)
US = re.compile(r"\bU\.?S\b|미국|(?<![가-힣])美|\b(?i:United States|American|BLS|nonfarm)\b")
KR = re.compile(r"\b(?:South Korea|Korean|Statistics Korea)\b|한국|국내|통계청", re.I)
RELEASES = {
    "cpi": re.compile(r"\b(?:CPI|consumer price index|consumer prices)\b|소비자\s*물가", re.I),
    "jobs": re.compile(r"\b(?:jobs report|(?:nonfarm )?payrolls|employment situation)\b|고용보고서|고용\s*지표|비농업\s*고용", re.I),
}
PLAYER = r"([A-Z][A-Za-z’'.-]+ (?:[A-Z][A-Za-z’'.-]+|[A-Z]\.)(?: (?:Jr\.?|Sr\.?|II|III|IV))?)"
STOP_NAMES = {"a", "an", "and", "as", "commanders", "for", "foot", "houston", "injury", "latest", "of", "on", "out", "season", "texans", "the", "to", "when", "with", "will", "week", "report"}
INJURY_PLAYER = (
    re.compile(rf"\b(?i:place[sd]?|put[s]?|add[s]?|move[sd]?)\s+(?:(?:RB|QB|WR|TE|CB|LB|DE) )?{PLAYER}\s+(?i:on|to)\b"),
    re.compile(rf"\b{PLAYER}(?:['’]s)?\s+(?i:(?:season[- ]ending |foot |knee |ankle )?injury|out|placed|goes|headed|suffers?|return|ruled|rule out|status|will miss)\b"),
    re.compile(rf"\b(?i:injury update (?:on|for)|will)\s+{PLAYER}\s+(?i:return|miss|play)\b"),
)
ROSTER_PLAYER = re.compile(
    rf"\b((?i:signs?|signed|release[sd]?|waive[sd]?|trade[sd]?))\s+(?:(?:RB|QB|WR|TE|CB|LB|DE) )?{PLAYER}\b"
)


def _player_name(value: str) -> str | None:
    value = re.sub(r"['’]s$", "", value).casefold().replace(".", "").replace("’", "'")
    return None if set(value.split()) & STOP_NAMES else value


def _economy_event(title: str, published: datetime, policies: dict) -> tuple | None:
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
            if timedelta() <= published - announced <= timedelta(hours=72):
                return ("policy", region, day)

    kinds = [kind for kind, pattern in RELEASES.items() if pattern.search(title)]
    regions = [region for region, pattern in (("us", US), ("kr", KR)) if pattern.search(title)]
    if len(kinds) != 1 or len(regions) != 1 or not re.search(
        r"발표|공개|상승|하락|둔화|급등|증가|감소|\b(?:released|rose|fell|rises|falls|shows?|posted|beats?|misses?|adds?|added)\b", title, re.I,
    ) or re.search(r"전망|예상치?를?\s*(?:앞두|발표 예정)|발표\s*(?:앞두|예정|대기)|\b(?:ahead of|will be released|report (?:next|due)|data (?:next|due))\b", title, re.I):
        return None
    month = re.search(rf"\b({MONTH_WORD})\b|(?<!\d)(1[0-2]|[1-9])월", title, re.I)
    day = published.astimezone(ZONES[regions[0]]).date()
    if month:
        number = int(month[2]) if month[2] else MONTH_NUMBERS[month[1].casefold()]
        period = (day.year - (number > day.month), number)
    else:
        period = day
    return ("release", kinds[0], regions[0], period)


def cover_event(section: str, title: str, reason: str, published: datetime,
                policies: dict, texans: dict) -> tuple | None:
    if section == "economy":
        return _economy_event(title, published, policies)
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
