from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from .http import HttpClient


FED_BASE = "https://www.federalreserve.gov"
KST = ZoneInfo("Asia/Seoul")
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


def fetch_bok(client: HttpClient, sources: dict, now: datetime) -> dict:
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
        schedule_soup = BeautifulSoup(client.get(schedule_url).text, "html.parser")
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
            official_link = next((urljoin(schedule_url, a.get("href")) for a in row.find_all("a") if a.get("href", "").startswith("/portal/")), schedule_url)
            meetings.append(
                {
                    "date": meeting_date.isoformat(),
                    "status": "완료" if meeting_date <= today else "예정",
                    "result": None,
                    "rate": None,
                    "source_url": official_link,
                }
            )

    current_rate = None
    for meeting in sorted(meetings, key=lambda item: item["date"]):
        meeting_date = date.fromisoformat(meeting["date"])
        if meeting_date > today:
            continue
        prior_rate = current_rate
        applicable = [item for item in history if item["date"] <= meeting_date]
        if applicable:
            current_rate = applicable[-1]["rate"]
        meeting["rate"] = f"{current_rate:.2f}%" if current_rate is not None else None
        meeting["result"] = _decision(current_rate, prior_rate) if current_rate is not None else None

    future = [item for item in meetings if date.fromisoformat(item["date"]) > today]
    next_meeting = min(future, key=lambda item: item["date"], default=None)
    return {
        "institution": "한국은행",
        "rate": f"{latest['rate']:.2f}%",
        "decision_date": latest["date"].isoformat(),
        "decision": _decision(latest["rate"], previous["rate"] if previous else None),
        "next_decision_date": next_meeting["date"] if next_meeting else None,
        "dday": _dday(next_meeting["date"], today) if next_meeting else None,
        "outlook": {
            "label": "확인 가능한 정형 전망 데이터 없음",
            "type": "unavailable",
            "as_of": today.isoformat(),
            "source_url": None,
        },
        "source_url": rate_url,
        "schedule_source_url": sources["bok_schedule"].format(year=today.year),
        "schedule": sorted(meetings, key=lambda item: item["date"]),
    }


def _parse_fed_range(text: str) -> tuple[float, float] | None:
    compact = re.sub(r"\s+", " ", text)
    patterns = (
        r"target range for the federal funds rate at (\d+(?:\.\d+)?(?:-\d+/\d+)?) to (\d+(?:\.\d+)?(?:-\d+/\d+)?) percent",
        r"target range .*? (\d+(?:\.\d+)?)\s*(?:to|–|-)\s*(\d+(?:\.\d+)?) percent",
    )
    for pattern in patterns:
        match = re.search(pattern, compact, re.I)
        if match:
            return (_fraction_to_float(match.group(1)), _fraction_to_float(match.group(2)))
    return None


def _fraction_to_float(value: str) -> float:
    if "-" in value and "/" in value:
        whole, fraction = value.split("-", 1)
        numerator, denominator = fraction.split("/", 1)
        return float(whole) + float(numerator) / float(denominator)
    return float(value)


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


def fetch_fed(client: HttpClient, sources: dict, now: datetime) -> dict:
    calendar_url = sources["fed_calendar"]
    soup = BeautifulSoup(client.get(calendar_url).text, "html.parser")
    today = now.astimezone(KST).date()
    meetings = _fed_meetings(soup, (today.year, today.year + 1))
    if not meetings:
        raise ValueError("FOMC meeting calendar empty")
    previous_range = None
    for meeting in sorted(meetings, key=lambda item: item["date"]):
        meeting_date = date.fromisoformat(meeting["date"])
        meeting["status"] = "완료" if meeting_date <= today else "예정"
        if meeting_date > today or not meeting["_statement_url"]:
            continue
        statement_soup = BeautifulSoup(client.get(meeting["_statement_url"]).text, "html.parser")
        rate_range = _parse_fed_range(statement_soup.get_text(" ", strip=True))
        if rate_range:
            meeting["rate"] = f"{rate_range[0]:g}–{rate_range[1]:g}%"
            if previous_range is None or rate_range == previous_range:
                meeting["result"] = "동결"
            else:
                meeting["result"] = "인상" if rate_range[1] > previous_range[1] else "인하"
            previous_range = rate_range

    completed = [item for item in meetings if item["status"] == "완료" and item["rate"]]
    if not completed:
        raise ValueError("Current federal funds target range not found")
    latest = max(completed, key=lambda item: item["date"])
    future = [item for item in meetings if item["status"] == "예정"]
    next_meeting = min(future, key=lambda item: item["date"], default=None)
    for meeting in meetings:
        meeting.pop("_statement_url", None)
    return {
        "institution": "미국 연방준비제도",
        "rate": latest["rate"],
        "decision_date": latest["date"],
        "decision": latest["result"],
        "next_decision_date": next_meeting["date"] if next_meeting else None,
        "dday": _dday(next_meeting["date"], today) if next_meeting else None,
        "outlook": {
            "label": "확인 가능한 무료·무인증 정형 전망 데이터 없음",
            "type": "unavailable",
            "as_of": today.isoformat(),
            "source_url": None,
        },
        "source_url": latest["source_url"],
        "schedule_source_url": calendar_url,
        "schedule": sorted(meetings, key=lambda item: item["date"]),
    }

