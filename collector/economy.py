from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from requests import RequestException
import feedparser

from .http import HttpClient
from .utils import iso_utc


FED_BASE = "https://www.federalreserve.gov"
KST = ZoneInfo("Asia/Seoul")
ET = ZoneInfo("America/New_York")
MONTHS = {
    "January": 1,
    "February": 2,
    "March": 3,
    "April": 4,
    "May": 5,
    "June": 6,
    "July": 7,
    "August": 8,
    "September": 9,
    "October": 10,
    "November": 11,
    "December": 12,
    "Jan/Feb": 2,
    "Apr/May": 5,
    "Oct/Nov": 11,
}


def _decision(current: float, previous: float | None) -> str:
    if previous is None or current == previous:
        return "동결"
    return "인상" if current > previous else "인하"


def _dday(target: str | None, today: date) -> int | None:
    if not target:
        return None
    return (date.fromisoformat(target) - today).days


def release_at(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time(14) if zone == ET else time(10), tzinfo=zone)


def _meeting_status(meeting: dict, now: datetime, zone: ZoneInfo) -> str:
    if meeting.get("rate") and meeting.get("result"):
        return "완료"
    day = date.fromisoformat(meeting["date"])
    return "결과 확인 중" if release_at(day, zone) <= now else "예정"


def _finish(policy: dict, meetings: list[dict], now: datetime, zone: ZoneInfo) -> dict:
    today = now.astimezone(zone).date()
    for row in meetings:
        row["status"] = _meeting_status(row, now, zone)
    future = min((row["date"] for row in meetings if row["status"] == "예정"), default=None)
    pending = max((row["date"] for row in meetings if row["status"] == "결과 확인 중"), default=None)
    return {**policy, "next_decision_date": future, "dday": _dday(future, today),
            "pending_decision_date": pending if pending and pending > policy["decision_date"] else None,
            "schedule": sorted(meetings, key=lambda row: row["date"])}


def _parse_bok_statement(text: str) -> tuple[float, str] | None:
    clause = re.search(r"(?:한국은행\s*)?기준금리를\s*(.{1,120}?)(상향\s*조정|하향\s*조정|인상|인하|유지|동결)", text)
    if not clause:
        return None
    rates = re.findall(r"(\d+(?:\.\d+)?)\s*%", clause[1])
    if not rates:
        return None
    action = re.sub(r"\s+", "", clause[2])
    result = "인상" if action in {"상향조정", "인상"} else "인하" if action in {"하향조정", "인하"} else "동결"
    return float(rates[-1]), result


def _bok_change(text: str, rate: float, action: str, prior: float | None) -> float | None:
    if action == "동결":
        return 0.0
    clause = re.search(r"기준금리를\s*(.{1,120}?)(?:상향\s*조정|하향\s*조정|인상|인하)", text)
    if clause:
        rates = re.findall(r"(\d+(?:\.\d+)?)\s*%(?!\s*[pP])", clause[1])
        if len(rates) >= 2:
            return round(rate - float(rates[0]), 4)
    return round(rate - prior, 4) if prior is not None and _decision(rate, prior) == action else None


def fetch_bok(client: HttpClient, sources: dict, now: datetime, previous_policy: dict | None = None) -> dict:
    rate_url = sources["bok_rate"]
    soup = BeautifulSoup(client.get(rate_url).text, "html.parser")
    rate_table = None
    for table in soup.find_all("table"):
        if "기준금리" in table.get_text(" ", strip=True) and "변경일자" in table.get_text(" ", strip=True):
            rate_table = table
            break
    if rate_table is None:
        raise ValueError("BOK rate table not found")

    history = []
    carry_year = None
    for row in rate_table.find_all("tr"):
        cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])]
        joined = " ".join(cells)
        year_match = re.search(r"\b(20\d{2})\b", joined)
        date_match = re.search(r"(\d{1,2})월\s*(\d{1,2})일", joined)
        rate_match = re.search(r"(\d+\.\d+)\s*$", joined)
        if year_match:
            carry_year = int(year_match.group(1))
        if carry_year and date_match and rate_match:
            history.append(
                {
                    "date": date(carry_year, int(date_match.group(1)), int(date_match.group(2))),
                    "rate": float(rate_match.group(1)),
                }
            )
    if not history:
        raise ValueError("BOK rate history empty")
    history.sort(key=lambda item: item["date"])
    latest = history[-1]
    previous = history[-2] if len(history) > 1 else None

    today = now.astimezone(KST).date()
    years = (today.year, today.year + 1)
    meetings = []
    for year in years:
        schedule_url = sources["bok_schedule"].format(year=year)
        try:
            schedule_soup = BeautifulSoup(client.get(schedule_url).text, "html.parser")
        except RequestException:
            meetings.extend(row.copy() for row in (previous_policy or {}).get("schedule", [])
                            if date.fromisoformat(row["date"]).year == year)
            continue
        table = schedule_soup.find("table", id="tableId")
        if not table:
            continue
        for row in table.select("tbody tr"):
            header = row.find("th")
            if not header:
                continue
            match = re.search(r"(\d{1,2})월\s*(\d{1,2})일", header.get_text(" ", strip=True))
            if not match:
                continue
            meeting_date = date(year, int(match.group(1)), int(match.group(2)))
            conference = row.select_one('a[href*="/bbs/B0000169/view.do"]')
            meetings.append(
                {
                    "date": meeting_date.isoformat(),
                    "status": None,
                    "result": None,
                    "rate": None,
                    "source_url": schedule_url,
                    "_conference": urljoin(schedule_url, conference["href"]) if conference else None,
                }
            )

    by_day = {row["date"]: row for row in meetings}
    for day in sources.get("bok_announced_schedule", {}).get("dates", []):
        if date.fromisoformat(day).year in years:
            by_day.setdefault(day, {"date": day, "rate": None, "result": None,
                                    "source_url": sources["bok_announced_schedule"]["url"]})
    cached = {row["date"]: row for row in (previous_policy or {}).get("schedule", [])
              if row.get("rate") and row.get("result") and row.get("decision_verified")}
    releases = {}
    if rss := sources.get("bok_statement_rss"):
        try:
            for entry in feedparser.parse(client.get(rss).content).entries:
                date_match = re.fullmatch(r"통화정책방향\s*\((20\d\d)\.(\d{1,2})\.(\d{1,2})\.?\)", entry.get("title", "").strip())
                if date_match and entry.get("link"):
                    releases[date(*map(int, date_match.groups())).isoformat()] = entry.link
        except RequestException:
            pass
    for index, record in enumerate(history):
        day = record["date"].isoformat()
        if day in by_day and record["date"] <= today and index:
            by_day[day].update(rate=f"{record['rate']:.2f}%", result=_decision(record["rate"], history[index - 1]["rate"]),
                               source_url=rate_url, decision_verified=True,
                               change_pp=round(record["rate"] - history[index - 1]["rate"], 4))
    for day, meeting in sorted(by_day.items(), reverse=True):
        conference = meeting.pop("_conference", None)
        if day in cached:
            meeting.update({**meeting, **cached[day], "change_pp": cached[day].get("change_pp", meeting.get("change_pp"))})
        if date.fromisoformat(day) > today or (day < latest["date"].isoformat() and day not in releases):
            continue
        for url in dict.fromkeys(filter(None, (releases.get(day), conference))):
            try:
                statement = BeautifulSoup(client.get(url).text, "html.parser").get_text(" ", strip=True)
                parsed = _parse_bok_statement(statement)
            except RequestException:
                continue
            if parsed:
                previous_rate = next((r["rate"] for r in reversed(history) if r["date"].isoformat() < day), None)
                meeting.update(rate=f"{parsed[0]:.2f}%", result=parsed[1], source_url=url, decision_verified=True,
                               change_pp=_bok_change(statement, *parsed, previous_rate))
                break
    policy = {
        "institution": "한국은행",
        "rate": f"{latest['rate']:.2f}%",
        "decision_date": latest["date"].isoformat(),
        "decision": _decision(latest["rate"], previous["rate"] if previous else None),
        "change_pp": round(latest["rate"] - previous["rate"], 4) if previous else None,
        "outlook": {
            "label": "확인 가능한 정형 전망 데이터 없음",
            "type": "unavailable",
            "as_of": today.isoformat(),
            "source_url": None,
        },
        "source_url": rate_url,
        "schedule_source_url": sources["bok_schedule"].format(year=today.year),
    }
    confirmed = [row for row in by_day.values() if row.get("rate") and row.get("result") and row["date"] >= policy["decision_date"]]
    if confirmed:
        last = max(confirmed, key=lambda row: row["date"])
        policy.update(rate=last["rate"], decision_date=last["date"], decision=last["result"], source_url=last["source_url"],
                      change_pp=last.get("change_pp"))
    if (previous_policy or {}).get("decision_date", "") > policy["decision_date"]:
        policy.update({key: previous_policy[key] for key in ("rate", "decision_date", "decision", "source_url")})
        policy["change_pp"] = previous_policy.get("change_pp")
    history_rate = f"{latest['rate']:.2f}%"
    policy["rate_verification"] = {"status": "matched" if history_rate == policy["rate"] else "different",
                                   "source_url": rate_url, "rate": history_rate}
    return _finish(policy, list(by_day.values()), now, KST)


FED_NUMBER = r"(?:\d+(?:\.\d+)?(?:[- ]\d+/\d+|[¼½¾])?|\d+/\d+|[¼½¾])"
FED_FRACTION_PUNCTUATION = str.maketrans({"‑": "-", "‐": "-", "−": "-", "⁄": "/"})


def _parse_fed_range(text: str) -> tuple[float, float] | None:
    compact = re.sub(r"\s+", " ", text.translate(FED_FRACTION_PUNCTUATION))
    match = re.search(
        rf"target range.{{0,180}}?\b(?:at|to|of)\s+({FED_NUMBER})\s*(?:to|[–—-])\s*({FED_NUMBER})\s*(?:percent|%)",
        compact, re.I,
    )
    if not match:
        return None
    try:
        lower, upper = map(_fraction_to_float, match.groups())
    except (ValueError, ZeroDivisionError):
        return None
    return (lower, upper) if 0 <= lower < upper <= 30 else None


def _fraction_to_float(value: str) -> float:
    if value[-1:] in "¼½¾":
        return float(value[:-1] or 0) + {"¼": .25, "½": .5, "¾": .75}[value[-1]]
    if "/" in value:
        parts = re.split(r"[- ]", value, maxsplit=1)
        numerator, denominator = parts[-1].split("/", 1)
        return (float(parts[0]) if len(parts) == 2 else 0) + float(numerator) / float(denominator)
    return float(value)


def _fed_statement(text: str) -> tuple[tuple[float, float], str] | None:
    for paragraph in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text):
        action = re.search(r"\b(?:Committee|FOMC)\s+(?:decided|agreed|voted)\s+to\s+(raise|increase|lower|reduce|cut|maintain|keep|hold)\b", paragraph, re.I)
        if action and (rates := _parse_fed_range(paragraph[action.start():])):
            verb = action[1].casefold()
            return rates, "인상" if verb in {"raise", "increase"} else "인하" if verb in {"lower", "reduce", "cut"} else "동결"
    return None


def _fed_change(text: str, action: str) -> float | None:
    if action == "동결":
        return 0.0
    match = re.search(
        rf"\b(?:Committee|FOMC)\s+(?:decided|agreed|voted)\s+to\s+(?:raise|increase|lower|reduce|cut)\b"
        rf".{{0,120}}?\bby\s+({FED_NUMBER})\s*(percentage points?|basis points?)",
        text.translate(FED_FRACTION_PUNCTUATION), re.I,
    )
    if not match:
        return None
    try:
        magnitude = _fraction_to_float(match[1])
    except (ValueError, ZeroDivisionError):
        return None
    if match[2].lower().startswith("basis"):
        magnitude /= 100
    return round(magnitude if action == "인상" else -magnitude, 4)


def _fed_reference(text: str, meeting: date) -> tuple[float, float] | None:
    soup = BeautifulSoup(text, "html.parser")
    for effective in (meeting + timedelta(days=1), meeting):
        heading = soup.find(id=f"year{effective.year}") or soup.find(id=str(effective.year))
        if heading is None:
            heading = next((node for node in soup.find_all(["h3", "h4", "h5"]) if node.get_text(strip=True) == str(effective.year)), None)
        table = heading.find_next("table") if heading else None
        for row in table.find_all("tr") if table else []:
            cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])]
            if len(cells) >= 4 and cells[0] == f"{effective:%B} {effective.day}":
                return _parse_fed_range(f"target range at {cells[-1]} percent")
    return None


def _fed_meetings(soup: BeautifulSoup, years: tuple[int, int]) -> list[dict]:
    meetings = []
    for heading in soup.select(".panel-heading"):
        match = re.search(r"(20\d{2}) FOMC Meetings", heading.get_text(" ", strip=True))
        if not match or int(match.group(1)) not in years:
            continue
        year = int(match.group(1))
        panel = heading.parent
        for row in panel.select(".fomc-meeting"):
            month_node = row.select_one(".fomc-meeting__month")
            date_node = row.select_one(".fomc-meeting__date")
            if not month_node or not date_node:
                continue
            month_name = month_node.get_text(" ", strip=True)
            month = MONTHS.get(month_name)
            days = [int(value) for value in re.findall(r"\d{1,2}", date_node.get_text(" ", strip=True))]
            if not month or not days:
                continue
            end_day = days[-1]
            if "/" in month_name and len(days) > 1:
                month = MONTHS[month_name]
            meeting_date = date(year, month, end_day)
            statement = None
            for link in row.find_all("a", href=True):
                href = link["href"]
                if "pressreleases/monetary" in href and link.get_text(" ", strip=True).upper() == "HTML":
                    statement = urljoin(FED_BASE, href)
                    break
            meetings.append(
                {
                    "date": meeting_date.isoformat(),
                    "status": None,
                    "result": None,
                    "rate": None,
                    "source_url": statement or "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
                    "_statement_url": statement,
                }
            )
    return meetings


def fetch_fed(client: HttpClient, sources: dict, now: datetime, previous_policy: dict | None = None) -> dict:
    calendar_url = sources["fed_calendar"]
    soup = BeautifulSoup(client.get(calendar_url).text, "html.parser")
    today = now.astimezone(ET).date()
    non_decisions = set(sources.get("fed_non_decision_dates", []))
    meetings = [row for row in _fed_meetings(soup, (today.year - 1, today.year, today.year + 1))
                if row["date"] not in non_decisions]
    if not meetings:
        raise ValueError("FOMC meeting calendar empty")
    cached = {row["date"]: row for row in (previous_policy or {}).get("schedule", []) if row.get("decision_verified")}
    newest_due = max((row["date"] for row in meetings if release_at(date.fromisoformat(row["date"]), ET) <= now), default=None)
    for meeting in sorted(meetings, key=lambda item: item["date"], reverse=True):
        meeting_date = date.fromisoformat(meeting["date"])
        url = meeting.pop("_statement_url")
        if meeting["date"] in cached:
            meeting.update(cached[meeting["date"]])
            if meeting.get("change_pp") is not None or meeting["date"] != newest_due:
                continue
            url = url or meeting.get("source_url")
        if release_at(meeting_date, ET) > now:
            continue
        # Calendar links can lag the release. Only try the standard URL for a recent scheduled meeting.
        if not url and (today - meeting_date).days <= 7:
            url = f"{FED_BASE}/newsevents/pressreleases/monetary{meeting_date:%Y%m%d}a.htm"
        if not url or meeting_date.year < today.year and today.month > 2:
            continue
        try:
            material = BeautifulSoup(client.get(url).content, "html.parser", from_encoding="utf-8")
        except RequestException:
            continue
        released = material.select_one(".article__time")
        if released is None:
            continue
        try:
            if datetime.strptime(released.get_text(strip=True), "%B %d, %Y").date() != meeting_date:
                continue
        except ValueError:
            continue
        statement = material.get_text(" ", strip=True)
        if parsed := _fed_statement(statement):
            (lower, upper), action = parsed
            meeting.update(rate=f"{lower:.2f}–{upper:.2f}%", result=action, source_url=url,
                           decision_verified=True, released_at=iso_utc(release_at(meeting_date, ET)),
                           change_pp=_fed_change(statement, action))
    completed = [item for item in meetings if item.get("decision_verified")]
    old = previous_policy or {}
    if old.get("decision_date") and old.get("rate") and old.get("decision"):
        if not any(row["date"] == old["decision_date"] for row in completed):
            completed.append({"date": old["decision_date"], "rate": old["rate"],
                              "result": old["decision"], "source_url": old.get("source_url") or calendar_url,
                              "change_pp": old.get("change_pp")})
    if not completed:
        raise ValueError("Current federal funds target range not found")
    latest = max(completed, key=lambda item: item["date"])
    verification = {"status": "unavailable", "source_url": sources.get("fed_rate_reference")}
    if verification["source_url"]:
        try:
            rates = _fed_reference(client.get(verification["source_url"]).text, date.fromisoformat(latest["date"]))
            if rates:
                expected = f"{rates[0]:.2f}–{rates[1]:.2f}%"
                verification["status"] = "matched" if expected == latest["rate"] else "different"
                verification["rate"] = expected
        except RequestException:
            pass
    return _finish({
        "institution": "미국 연방준비제도",
        "rate": latest["rate"],
        "decision_date": latest["date"],
        "decision": latest["result"],
        "change_pp": latest.get("change_pp"),
        "released_at": latest.get("released_at"),
        "rate_verification": verification,
        "outlook": {
            "label": "확인 가능한 무료·무인증 정형 전망 데이터 없음",
            "type": "unavailable",
            "as_of": today.isoformat(),
            "source_url": None,
        },
        "source_url": latest["source_url"],
        "schedule_source_url": calendar_url,
    }, [row for row in meetings if date.fromisoformat(row["date"]).year >= today.year], now, ET)

