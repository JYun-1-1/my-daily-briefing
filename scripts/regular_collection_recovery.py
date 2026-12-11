"""Decide whether the most recent regular slot has reached the public site."""
import json
from datetime import UTC, datetime, timedelta
from urllib.request import Request, urlopen


SLOT_HOURS_UTC = (3, 9, 14, 22)
STATUS_URL = "https://jyun-1-1.github.io/my-daily-briefing/data/status.json"


def latest_slot(now: datetime) -> datetime:
    utc = now.astimezone(UTC)
    start = utc.replace(minute=0, second=0, microsecond=0)
    for hour in reversed(SLOT_HOURS_UTC):
        if start.hour >= hour:
            return start.replace(hour=hour)
    return (start - timedelta(days=1)).replace(hour=SLOT_HOURS_UTC[-1])


def needs_collection(status: dict, now: datetime) -> bool:
    try:
        generated = datetime.fromisoformat(status["generated_at"])
        if generated.tzinfo is None:
            return True
        return not latest_slot(now) <= generated <= now
    except (KeyError, TypeError, ValueError):
        return True


if __name__ == "__main__":
    now = datetime.now(UTC)
    try:
        request = Request(f"{STATUS_URL}?slot-check={now.timestamp():.0f}", headers={"Cache-Control": "no-cache"})
        with urlopen(request, timeout=12) as response:
            status = json.load(response)
    except (OSError, ValueError):
        status = {}
    print(str(needs_collection(status, now)).lower())
