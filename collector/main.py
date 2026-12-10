from __future__ import annotations

import argparse
import json
import logging
import os
import tempfile
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from .economy import fetch_bok, fetch_fed
from .article_links import link_fields
from .club_news import fetch_club_news
from .forecasts import collect_forecasts, same_article
from .http import HttpClient, HttpConfig
from .news import fetch_feed
from .ranking import deduplicate_and_rank
from .texans import fetch_texans
from .utils import iso_utc, normalize_url


LOGGER = logging.getLogger("my_daily_briefing")
ROOT = Path(__file__).resolve().parents[1]


def load_json(path: Path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return deepcopy(fallback)


def write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=path.parent, suffix=".tmp") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        temp_name = handle.name
    os.replace(temp_name, path)


def _safe_component(name, callback, previous, statuses, now):
    started = datetime.now(UTC)
    try:
        result = callback()
        statuses.append(
            {
                "id": name,
                "ok": True,
                "checked_at": iso_utc(now),
                "duration_ms": round((datetime.now(UTC) - started).total_seconds() * 1000),
                "message": None,
            }
        )
        return result
    except Exception:  # isolated source failure must not erase prior good data
        LOGGER.exception("Component failed: %s", name)
        statuses.append(
            {
                "id": name,
                "ok": False,
                "checked_at": iso_utc(now),
                "duration_ms": round((datetime.now(UTC) - started).total_seconds() * 1000),
                "message": "출처 응답을 처리하지 못했습니다.",
            }
        )
        return deepcopy(previous)


def collect(config: dict, previous: dict, now: datetime) -> tuple[dict, dict]:
    client = HttpClient(HttpConfig(**config["http"]))
    statuses: list[dict] = []
    previous_economy = previous.get("economy", {})
    policy_sources = config["sources"]["policy"]
    bok = _safe_component("bok-policy", lambda: fetch_bok(client, policy_sources, now, previous_economy.get("bok")), previous_economy.get("bok"), statuses, now)
    fed = _safe_component("fed-policy", lambda: fetch_fed(client, policy_sources, now, previous_economy.get("fed")), previous_economy.get("fed"), statuses, now)
    texans = _safe_component(
        "nflverse-texans",
        lambda: fetch_texans(client, config["sources"]["nfl"], now),
        previous.get("texans"),
        statuses,
        now,
    )

    policies = {"kr": bok, "us": fed}
    for key, policy in policies.items():
        if policy and policy.get("pending_decision_date"):
            statuses.append({"id": f"{key}-decision", "ok": False, "checked_at": iso_utc(now),
                             "message": f"{policy['pending_decision_date']} 결정 결과 확인 중"})
    economy = {"bok": bok, "fed": fed}
    featured = []
    if settings := config.get("forecasts"):
        forecasts = collect_forecasts(client, settings, policy_sources, policies,
                                     previous_economy.get("forecasts", {}), now, statuses, LOGGER)
        economy["forecasts"] = forecasts
        featured = [item for group in forecasts.values() for item in group["items"][:group["initial_count"]]]

    news_result = {}
    for section, config_key in (("economy", "economy_news"), ("texans", "texans_news")):
        gathered = [{key: value for key, value in item.items() if key != "forecast_duplicate"}
                    for item in previous.get("news", {}).get(section, [])]
        successful = 0
        for source in config["sources"][config_key]:
            if not source.get("enabled", True):
                continue
            try:
                items = (fetch_club_news(client, source, previous.get("news", {}).get(section, []))
                         if source["type"] == "club_index" else fetch_feed(client, source, section))
                gathered.extend(items)
                successful += 1
                statuses.append(
                    {
                        "id": source["id"],
                        "ok": True,
                        "checked_at": iso_utc(now),
                        "item_count": len(items),
                        "message": None,
                    }
                )
            except Exception:
                LOGGER.exception("Feed failed: %s", source["id"])
                statuses.append(
                    {
                        "id": source["id"],
                        "ok": False,
                        "checked_at": iso_utc(now),
                        "item_count": 0,
                        "message": "피드 응답을 처리하지 못했습니다.",
                    }
                )
        if successful or any(item.get("title") for item in gathered):
            if section == "economy" and featured:
                gathered = [{**item, "forecast_duplicate": True}
                            if item.get("title") and any(same_article(item, forecast) for forecast in featured)
                            else item for item in gathered]
            news_result[section] = deduplicate_and_rank(
                [item for item in gathered if item.get("title")], config["news"], now,
                section=section, policies=policies, texans=texans,
            )
        else:
            news_result[section] = [
                normalized for item in previous.get("news", {}).get(section, [])
                if (normalized := link_fields(item))["url"]
            ]

    if "forecasts" in economy:
        economy["forecast_news_duplicates"] = [
            article["id"] for article in news_result["economy"]
            if any(same_article(article, item) for item in featured)
        ]

    checked_at = iso_utc(now)
    successful_sources = sum(1 for item in statuses if item["ok"])
    generated_at = checked_at if successful_sources else previous.get("generated_at")
    version_id = now.strftime("%Y%m%dT%H%M%SZ") if successful_sources else previous.get("version_id")
    data = {
        "schema_version": 1,
        "generated_at": generated_at,
        "checked_at": checked_at,
        "version_id": version_id,
        "timezone": config["site"]["timezone"],
        "news_initial_count": config["news"]["initial_count"],
        "economy": economy,
        "texans": texans,
        "news": news_result,
        "source_status": statuses,
    }

    def count_new(section: str) -> int:
        def urls(item):
            normalized = link_fields(item)
            return {normalize_url(url) for url in (normalized["original_url"], normalized["relay_url"]) if url}

        old_items = previous.get("news", {}).get(section, [])
        old_ids = {item.get("id") for item in old_items}
        old_urls = set().union(*(urls(item) for item in old_items))
        return sum(item.get("id") not in old_ids and not (urls(item) & old_urls) for item in news_result[section])

    economy_new, texans_new = count_new("economy"), count_new("texans")
    old_texans = previous.get("texans") or {}
    old_last = (old_texans.get("last_game") or {}).get("game_id")
    new_last = ((texans or {}).get("last_game") or {}).get("game_id")
    status = {
        "schema_version": 1,
        "generated_at": generated_at,
        "checked_at": checked_at,
        "version_id": version_id,
        "economy_new_count": economy_new,
        "texans_new_count": texans_new,
        "rate_changed": bool(previous_economy) and any(
            (previous_economy.get(key) or {}).get("rate") != ((data["economy"].get(key) or {}).get("rate")) for key in ("bok", "fed")
        ),
        "texans_game_result_added": bool(new_last and new_last != old_last),
        "successful_sources": successful_sources,
        "failed_sources": sum(1 for item in statuses if not item["ok"]),
        "new_count_basis": "직전 정상 briefing.json과 비교하여 이번 수집에서 처음 확인된 기사 수",
    }
    return data, status


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect My Daily Briefing data")
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "settings.json")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "briefing.json")
    parser.add_argument("--status-output", type=Path, default=ROOT / "data" / "status.json")
    parser.add_argument("--public-dir", type=Path, default=ROOT / "public" / "data")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    config = load_json(args.config, {})
    if not config:
        raise SystemExit("Configuration is missing or invalid")
    previous = load_json(args.output, {})
    now = datetime.now(UTC)
    data, status = collect(config, previous, now)
    write_json_atomic(args.output, data)
    write_json_atomic(args.status_output, status)
    write_json_atomic(args.public_dir / "briefing.json", data)
    write_json_atomic(args.public_dir / "status.json", status)
    LOGGER.info("Wrote %s (%d economy, %d Texans articles)", args.output, len(data["news"]["economy"]), len(data["news"]["texans"]))
    if not data.get("economy", {}).get("bok") and not data.get("economy", {}).get("fed") and not data.get("texans"):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

