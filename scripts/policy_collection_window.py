"""Gate supplemental runs using the latest confirmed official decision calendar."""
import json
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


def should_collect(data: dict, now: datetime) -> bool:
    for key, timezone, hour in (("bok", "Asia/Seoul", 10), ("fed", "America/New_York", 14)):
        policy = data.get("economy", {}).get(key) or {}
        zone = ZoneInfo(timezone)
        days = {row["date"] for row in policy.get("schedule", []) if row.get("date")}
        if day := policy.get("next_decision_date"):
            days.add(day)
        for day in days:
            if day <= (policy.get("decision_date") or ""):
                continue
            announced = datetime.combine(date.fromisoformat(day), time(hour), zone)
            if timedelta(0) <= now - announced <= timedelta(hours=4):
                return True
    return False


if __name__ == "__main__":
    snapshot = Path(__file__).resolve().parents[1] / "data" / "briefing.json"
    print(str(should_collect(json.loads(snapshot.read_text(encoding="utf-8")), datetime.now(UTC))).lower())
