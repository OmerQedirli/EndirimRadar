#!/usr/bin/env python3
"""
Hər 1 saatdan bir deals.json faylını yeniləyən, mənbələri yoxlayan və bildiriş göndərən skript.
- sources_feed.json faylından yeni kampaniyaları deals.json-a əlavə edir
- checkedAt vaxtını Bakı vaxtı (UTC+4) ilə yeniləyir
- Vaxtı bitmiş kampaniyaları deals_expired.json faylına itkisiz arxivləyir
- Mənbələrin əlçatanlığını (HTTP status / timeout) yoxlayır
- TELEGRAM_BOT_TOKEN və TELEGRAM_CHAT_ID təyin edilibsə, yeni/böyük endirimləri göndərir
- Atomik şəkildə (temp fayl + os.replace) yazır
"""

from __future__ import annotations

import json
import os
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BAKU_TZ = timezone(timedelta(hours=4))

CHECKABLE_SOURCES: dict[str, str] = {
    "Bravo Supermarket": "https://bravosupermarket.az/special-offers/",
    "Birbank (Kapital Bank)": "https://birbank.az/landings/advent-calendar",
}


def now_baku() -> datetime:
    return datetime.now(BAKU_TZ)


def validate_date(date_str: str, fallback: str) -> str:
    try:
        datetime.strptime(date_str[:10], "%Y-%m-%d")
        return date_str[:10]
    except Exception:
        return fallback


def is_expired_end_date(end_date_str: str, now_dt: datetime) -> bool:
    if not end_date_str:
        return False
    try:
        end_dt = datetime.strptime(end_date_str[:10], "%Y-%m-%d").replace(
            hour=23, minute=59, second=59, tzinfo=BAKU_TZ
        )
        return end_dt < now_dt
    except ValueError:
        return False


def check_url_reachable(url: str, timeout: int = 10) -> bool:
    if not url or not url.startswith(("http://", "https://")):
        return False
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; EndirimRadarBot/1.0)",
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 400
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return False


def send_telegram_message(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": False,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        api_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            _ = resp.read()
    except Exception as exc:
        print(f"[Telegram xəbərdarlığı] Mesaj göndərilmədi: {exc}")


def atomic_write_json(target: Path, data: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def normalize_deal(deal: dict, today_str: str) -> dict | None:
    did = str(deal.get("id", "")).strip()
    if not did:
        return None

    start_date = validate_date(str(deal.get("startDate", today_str)), today_str)
    end_date = validate_date(str(deal.get("endDate", "2026-12-31")), "2026-12-31")
    percent = int(deal.get("percent", 0) or 0)

    return {
        "id": did,
        "place": deal.get("place", ""),
        "category": deal.get("category", "other"),
        "metro": deal.get("metro", "Bütün şəhər"),
        "address": deal.get("address", ""),
        "badge": deal.get("badge", "Aktiv"),
        "percent": percent,
        "title": deal.get("title", ""),
        "desc": deal.get("desc", ""),
        "startDate": start_date,
        "endDate": end_date,
        "url": deal.get("url", ""),
        "official": bool(deal.get("official", True)),
        "student": bool(deal.get("student", False)),
        "tags": deal.get("tags", ""),
    }


def refresh_deals(
    deals_file: Path,
    feed_file: Path | None = None,
    archive_file: Path | None = None,
    log_file: Path | None = None,
) -> dict:
    if not deals_file.exists():
        raise FileNotFoundError(f"Fayl tapılmadı: {deals_file}")

    raw = json.loads(deals_file.read_text(encoding="utf-8"))
    existing_deals = raw.get("deals", [])
    previous_ids = {
        str(d.get("id", "")).strip()
        for d in existing_deals
        if str(d.get("id", "")).strip()
    }

    feed_deals: list[dict] = []
    if feed_file and feed_file.exists():
        feed_raw = json.loads(feed_file.read_text(encoding="utf-8"))
        if isinstance(feed_raw, list):
            feed_deals = feed_raw
        elif isinstance(feed_raw, dict) and isinstance(feed_raw.get("deals"), list):
            feed_deals = feed_raw["deals"]

    now_dt = now_baku()
    today_str = now_dt.strftime("%Y-%m-%d")
    checked_at_str = now_dt.strftime("%Y-%m-%d %H:%M")

    seen_ids: set[str] = set()
    active_deals: list[dict] = []
    newly_expired: list[dict] = []
    newly_added_or_big: list[dict] = []

    for candidate in [*feed_deals, *existing_deals]:
        normalized = normalize_deal(candidate, today_str)
        if not normalized:
            continue
        did = normalized["id"]
        if did in seen_ids:
            continue
        seen_ids.add(did)

        if is_expired_end_date(normalized["endDate"], now_dt):
            expired_item = dict(normalized)
            expired_item["badge"] = "Müddəti bitib"
            newly_expired.append(expired_item)
        else:
            active_deals.append(normalized)
            if did not in previous_ids and normalized["percent"] >= 30:
                newly_added_or_big.append(normalized)

    counts_by_place: dict[str, int] = {}
    url_by_place: dict[str, str] = {}
    for d in active_deals:
        p = d["place"]
        if p:
            counts_by_place[p] = counts_by_place.get(p, 0) + 1
            if d.get("url") and p not in url_by_place:
                url_by_place[p] = d["url"]

    seen_places: set[str] = set()
    updated_sources: list[dict] = []
    for s in raw.get("sources", []):
        p = s.get("place")
        if p and p not in seen_places:
            seen_places.add(p)
            probe_url = CHECKABLE_SOURCES.get(p) or url_by_place.get(p, "")
            is_ok = check_url_reachable(probe_url) if probe_url else False
            updated_sources.append(
                {
                    "place": p,
                    "ok": is_ok,
                    "count": counts_by_place.get(p, 0),
                }
            )

    if archive_file and (newly_expired or archive_file.exists()):
        prev_archive: list[dict] = []
        if archive_file.exists():
            try:
                old_arch = json.loads(archive_file.read_text(encoding="utf-8"))
                if isinstance(old_arch.get("deals"), list):
                    prev_archive = old_arch["deals"]
            except Exception:
                prev_archive = []

        merged_expired: list[dict] = []
        seen_exp_ids: set[str] = set()
        for item in [*newly_expired, *prev_archive]:
            eid = str(item.get("id", "")).strip()
            if eid and eid not in seen_exp_ids:
                seen_exp_ids.add(eid)
                merged_expired.append(item)

        archive_payload = {
            "archivedAt": checked_at_str,
            "expiredCount": len(merged_expired),
            "deals": merged_expired,
        }
        atomic_write_json(archive_file, archive_payload)

    payload = {
        "checkedAt": checked_at_str,
        "refreshIntervalMinutes": int(raw.get("refreshIntervalMinutes", 60) or 60),
        "deals": active_deals,
        "sources": updated_sources,
    }
    atomic_write_json(deals_file, payload)

    if log_file:
        with log_file.open("a", encoding="utf-8") as lf:
            lf.write(f"[{checked_at_str}] Yenilendi. Aktiv say: {len(active_deals)}\n")

    for item in newly_added_or_big[:5]:
        msg = (
            f"EndirimRadar | {item['place']} ({item['badge']})\n"
            f"{item['title']}\n"
            f"Bitmə tarixi: {item['endDate']}"
            + (f"\n{item['url']}" if item.get("url") else "")
        )
        send_telegram_message(msg)

    return payload


if __name__ == "__main__":
    base_dir = Path(__file__).resolve().parent
    result = refresh_deals(
        deals_file=base_dir / "deals.json",
        feed_file=base_dir / "sources_feed.json",
        archive_file=base_dir / "deals_expired.json",
        log_file=base_dir / "updater.log",
    )
    print(
        f"[{result['checkedAt']}] Yeniləndi: {len(result['deals'])} aktiv qeyd, "
        f"{len(result['sources'])} mənbə."
    )