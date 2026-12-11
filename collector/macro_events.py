"""Identify economic releases for TOP 5 diversity without changing article scores."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .article_links import host
from .forecasts import MONTH_NUMBERS, MONTH_WORD
from .utils import parse_datetime


SERIES = {name: re.compile(pattern, re.I) for name, pattern in {
    "cpi": r"\b(?:CPI|consumer price(?: index|s))\b|소비자\s*물가(?:지수)?",
    "ppi": r"\b(?:PPI|producer price(?: index|s))\b|생산자\s*물가(?:지수)?",
    "jobs": r"\b(?:non[ -]?farm(?: payrolls?)?|jobs report|payrolls|employment situation)\b|고용보고서|고용\s*지표|비농업\s*고용",
    "gdp": r"\b(?:GDP|gross domestic product)\b|경제\s*성장률|국내\s*총생산",
    "pce": r"\b(?:PCE|personal consumption expenditures)\b|개인\s*소비\s*지출(?:\s*물가(?:지수)?)?",
}.items()}
REGIONS = {name: re.compile(pattern, re.I) for name, pattern in {
    "us": r"(?<![A-Za-z])(?:U\.S\.?|(?-i:US))(?![A-Za-z])|\b(?:United States|BLS|BEA)\b|미국|(?<![가-힣])(?:美|미(?=\s*(?:\d{1,2}월|CPI|PPI|PCE|GDP|소비자|생산자|비농업)))",
    "kr": r"\b(?:South Korea(?:n)?|Korean|Statistics Korea)\b|한국|국내|통계청|국가데이터처",
    "uk": r"\b(?:UK|U\.K\.|Britain|British|ONS)\b|영국",
    "eu": r"\b(?:Eurozone|Euro area|Eurostat)\b|유로존|유로지역",
    "cn": r"\b(?:China|Chinese)\b|중국",
    "jp": r"\b(?:Japan|Japanese)\b|일본",
    "ca": r"\b(?:Canada|Canadian)\b|캐나다",
    "au": r"\b(?:Australia|Australian)\b|호주",
    "de": r"\b(?:Germany|German)\b|독일",
}.items()}
REGION_ZONES = {region: ZoneInfo(zone) for region, zone in {
    "us": "America/New_York", "kr": "Asia/Seoul", "uk": "Europe/London", "eu": "Europe/Brussels",
    "cn": "Asia/Shanghai", "jp": "Asia/Tokyo", "ca": "America/Toronto", "au": "Australia/Sydney", "de": "Europe/Berlin",
}.items()}
AGENCIES = {"bls.gov": "us", "bea.gov": "us", "kostat.go.kr": "kr", "mods.go.kr": "kr", "bok.or.kr": "kr"}
US_NEWSROOMS = {"nytimes.com", "wsj.com", "cnbc.com", "cbsnews.com", "morningstar.com"}
RESULT = re.compile(
    r"발표|공개|상승|하락|떨어져|떨어졌|내렸|내려|둔화|급등|증가|감소|오름세|\d\s*%"
    r"|\b(?:release[ds]?|report|live updates|rose|fell|ris(?:e|es|ing)|falls?|show(?:s|ed)?|posted|beats?|misses?|adds?|added|eased?|decline[ds]?|edg(?:e[ds]?|ing)|grew|shrank|backs?|cements?)\b", re.I,
)
PREVIEW = re.compile(
    r"발표\s*(?:앞두|예정|대기)|발표\s*전\b|\b(?:ahead of|preview|what to expect|will (?:be released|land|show)|(?:report|data) (?:next|due))\b", re.I,
)
MONTH = re.compile(rf"\b({MONTH_WORD})\b|(?<!\d)(1[0-2]|[1-9])\s*월", re.I)
QUARTER = re.compile(r"\bQ([1-4])\b|(?<!\d)([1-4])\s*분기|\b(first|second|third|fourth)[ -]quarter\b", re.I)
YEAR = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
FULL_DATE = re.compile(rf"(?<!\d)\d{{1,2}}\s*월\s*\d{{1,2}}\s*일|\b(?:{MONTH_WORD})\.?\s+\d{{1,2}}\b", re.I)
STREAK = re.compile(r"(\d+)\s*개월\s*만에|first\s+(?:\w+\s+){0,2}in\s+(\d+)\s+months?", re.I)
FUEL = re.compile(r"\b(?:gas(?:oline)?|energy|fuel) (?:prices?|costs?)\b|휘발유|유가|에너지\s*가격", re.I)
INFLATION = re.compile(r"\binflation\b|인플레(?:이션)?", re.I)
FED_CONTEXT = re.compile(r"\b(?:Fed|FOMC|Federal Reserve|White House)\b|연준|연방준비제도", re.I)
VALUE = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*%")
STAGES = {name: re.compile(pattern, re.I) for name, pattern in {
    "advance": r"속보치|\b(?:advance|first|preliminary) estimate\b",
    "second": r"잠정치|\bsecond estimate\b",
    "final": r"확정치|\b(?:final|third) estimate\b",
}.items()}
RELEASE_WINDOW = timedelta(hours=30)


@dataclass(frozen=True)
class Mention:
    kind: str
    region: str | None
    period: str | None
    stage: str | None
    published: datetime
    publisher: str
    streak: str | None
    fuel: bool
    values: frozenset[str]
    fed_context: bool
    confirmed_headline: bool


def _report_period(text: str, day: date) -> str | None:
    text = FULL_DATE.sub("", text)
    year = YEAR.search(text)
    if quarter := QUARTER.search(text):
        number = int(quarter[1] or quarter[2] or ("first", "second", "third", "fourth").index(quarter[3].casefold()) + 1)
        return f"{int(year[1]) if year else day.year - (number > (day.month + 2) // 3)}-Q{number}"
    if month := MONTH.search(text):
        number = int(month[2]) if month[2] else MONTH_NUMBERS[month[1].casefold()]
        return f"{int(year[1]) if year else day.year - (number > day.month)}-{number:02d}"
    return year[1] if year else None


def macro_mention(item: dict, published: datetime) -> Mention | None:
    title = item["title"]
    clauses = re.split(r"[…;‥—]|\.{3,}", title)
    results = {kind for clause in clauses if RESULT.search(clause) and not PREVIEW.search(clause)
             for kind, pattern in SERIES.items() if pattern.search(clause)}
    mentioned = {kind for kind, pattern in SERIES.items() if pattern.search(title)}
    fuel = bool(FUEL.search(title))
    values = frozenset(VALUE.findall(title))
    # An inflation follow-up needs corroboration from a named CPI report before it can get a key.
    if not mentioned and INFLATION.search(title) and (fuel or (values and MONTH.search(title))):
        mentioned = {"cpi"}
    choices = results or mentioned
    if len(choices) != 1:
        return None
    kind = next(iter(choices))
    publisher = host(item.get("original_url") or item.get("publisher_url"))
    summary = item.get("summary") or ""
    if source := item.get("source"):
        summary = summary.removesuffix(" " + source)
    context = f"{title} {summary}"
    regions = {region for region, pattern in REGIONS.items() if pattern.search(context)}
    regions.update(region for domain, region in AGENCIES.items() if publisher == domain or publisher.endswith("." + domain))
    if len(regions) > 1:
        return None
    region = next(iter(regions), None)
    local_day = published.astimezone(REGION_ZONES[region]).date() if region else published.date()
    period = _report_period(title, local_day) or _report_period(summary, local_day)
    stage = next((stage for stage, pattern in STAGES.items() if pattern.search(title)), None)
    streak = STREAK.search(title)
    return Mention(kind, region, period, stage, published, publisher, (streak[1] or streak[2]) if streak else None,
                   fuel, values, bool(FED_CONTEXT.search(context)), bool(results))


def macro_key(mention: Mention, anchors: list[Mention]) -> tuple | None:
    close = [anchor for anchor in anchors if anchor.kind == mention.kind
             and (not mention.region or anchor.region == mention.region)
             and (not mention.period or anchor.period == mention.period)
             and (not mention.stage or anchor.stage == mention.stage)
             and -timedelta(hours=8) <= mention.published - anchor.published <= RELEASE_WINDOW]
    keys = {(anchor.region, anchor.period, anchor.stage) for anchor in close}
    if len({key[:2] for key in keys}) == 1 and any(key[2] for key in keys):
        keys = {key for key in keys if key[2]}
    if mention.confirmed_headline and mention.region and mention.period:
        if mention.stage or len(keys) != 1:
            return ("release", mention.kind, mention.region, mention.period, mention.stage)
    if len(keys) == 1:
        region, period, stage = next(iter(keys))
        newsroom = region == "us" and mention.publisher.removeprefix("www.") in US_NEWSROOMS
        streak = mention.streak and any(anchor.streak == mention.streak for anchor in close)
        price = (mention.period or mention.fuel) and any(mention.values & anchor.values for anchor in close)
        fuel = mention.fuel and any(anchor.fuel for anchor in close)
        if mention.region or newsroom or streak or price or fuel or (region == "us" and mention.fed_context):
            return ("release", mention.kind, region, period, stage)
    if mention.confirmed_headline and mention.region and not keys:
        local_day = mention.published.astimezone(REGION_ZONES[mention.region]).date()
        return ("release", mention.kind, mention.region, local_day, mention.stage)
    return None


def macro_keys(items: list[dict]) -> dict[str, tuple | None]:
    mentions = [(item["url"], macro_mention(item, published)) for item in items
                if (published := parse_datetime(item.get("published_at")))]
    anchors = [mention for _, mention in mentions if mention and mention.confirmed_headline and mention.region and mention.period]
    return {url: macro_key(mention, anchors) for url, mention in mentions if mention}
