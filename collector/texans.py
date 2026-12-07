from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from .http import HttpClient


ET = ZoneInfo("America/New_York")
KST = ZoneInfo("Asia/Seoul")
PLAYOFF_ROUNDS = {"WC": "WILD CARD", "DIV": "DIVISIONAL", "CON": "CONFERENCE", "SB": "SUPER BOWL"}


def _score(value: str) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _game_time(row: dict) -> datetime | None:
    gameday = row.get("gameday")
    if not gameday:
        return None
    time_value = row.get("gametime") or "12:00"
    try:
        local = datetime.fromisoformat(f"{gameday}T{time_value}").replace(tzinfo=ET)
    except ValueError:
        return None
    return local.astimezone(KST)


def _round_label(row: dict) -> str:
    game_type = row.get("game_type")
    week = row.get("week", "")
    if game_type == "REG":
        return f"WEEK {week}"
    return PLAYOFF_ROUNDS.get(game_type) or PLAYOFF_ROUNDS.get(week) or "PLAYOFFS"


def _game_payload(row: dict, logos: dict, status: str) -> dict:
    is_home = row["home_team"] == "HOU"
    opponent = row["away_team"] if is_home else row["home_team"]
    hou_score = _score(row["home_score"] if is_home else row["away_score"])
    opponent_score = _score(row["away_score"] if is_home else row["home_score"])
    start = _game_time(row)
    outcome = None
    if status == "FINAL" and hou_score is not None and opponent_score is not None:
        outcome = "WIN" if hou_score > opponent_score else "LOSS" if hou_score < opponent_score else "TIE"
    return {
        "game_id": row.get("game_id"),
        "round": _round_label(row),
        "opponent": opponent,
        "opponent_name": logos.get(opponent, {}).get("name", opponent),
        "opponent_logo": logos.get(opponent, {}).get("logo"),
        "date_kst": start.isoformat() if start and row.get("gametime") else None,
        "schedule_date": row.get("gameday"),
        "time_status": "확정" if row.get("gametime") else "TBD",
        "home_away": "HOME" if is_home else "AWAY",
        "hou_score": hou_score,
        "opponent_score": opponent_score,
        "result": outcome,
        "overtime": str(row.get("overtime", "")).strip() in {"1", "1.0", "True", "true"},
        "status": status,
    }


def fetch_texans(client: HttpClient, sources: dict, now: datetime) -> dict:
    games_text = client.get(sources["games"]).content.decode("utf-8-sig")
    teams_text = client.get(sources["teams"]).content.decode("utf-8-sig")
    games = list(csv.DictReader(io.StringIO(games_text)))
    team_rows = list(csv.DictReader(io.StringIO(teams_text)))
    logos = {
        row["team_abbr"]: {
            "name": row.get("team_name") or row.get("team_nick") or row["team_abbr"],
            "logo": row.get("team_logo_espn") or row.get("team_logo_wikipedia") or None,
        }
        for row in team_rows
        if row.get("team_abbr")
    }
    current_kst = now.astimezone(KST)
    candidate_seasons = sorted(
        {int(row["season"]) for row in games if row.get("season", "").isdigit() and int(row["season"]) <= current_kst.year},
        reverse=True,
    )
    season = next(
        (
            value
            for value in candidate_seasons
            if any(row.get("season") == str(value) and "HOU" in (row.get("home_team"), row.get("away_team")) for row in games)
        ),
        current_kst.year,
    )
    team_games = [
        row
        for row in games
        if row.get("season") == str(season)
        and row.get("game_type") in {"REG", "POST", *PLAYOFF_ROUNDS}
        and "HOU" in (row.get("home_team"), row.get("away_team"))
    ]
    team_games.sort(key=lambda row: (_game_time(row) or datetime.max.replace(tzinfo=UTC)))
    completed = [
        row for row in team_games
        if _score(row.get("home_score")) is not None and _score(row.get("away_score")) is not None
    ]
    scheduled = [
        row for row in team_games
        if row not in completed and (_game_time(row) or datetime.max.replace(tzinfo=KST)) >= current_kst - timedelta(hours=24)
    ]

    regular_completed = [row for row in completed if row.get("game_type") == "REG"]
    wins = losses = ties = 0
    for row in regular_completed:
        is_home = row["home_team"] == "HOU"
        hou_score = _score(row["home_score"] if is_home else row["away_score"])
        opp_score = _score(row["away_score"] if is_home else row["home_score"])
        if hou_score is None or opp_score is None:
            continue
        if hou_score > opp_score:
            wins += 1
        elif hou_score < opp_score:
            losses += 1
        else:
            ties += 1
    record = f"{wins}-{losses}" + (f"-{ties}" if ties else "")
    last_game = _game_payload(completed[-1], logos, "FINAL") if completed else None
    next_game = None
    if scheduled:
        row = scheduled[0]
        start = _game_time(row)
        awaiting = start and row.get("gametime") and start < current_kst
        next_game = _game_payload(row, logos, "AWAITING_RESULT" if awaiting else "SCHEDULED")
    if next_game and next_game["date_kst"]:
        start_date = datetime.fromisoformat(next_game["date_kst"]).date()
        next_game["dday"] = (start_date - current_kst.date()).days
    status = "ACTIVE" if next_game else "OFFSEASON"
    return {
        "season": season,
        "record": record,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "last_game": last_game,
        "next_game": next_game,
        "status": status,
        "source_url": sources["games"],
        "attribution": sources["attribution"],
    }

