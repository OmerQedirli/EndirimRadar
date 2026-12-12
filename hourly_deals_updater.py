#!/usr/bin/env python3
"""
Hər 1 saatdan bir deals.json faylını yeniləyən və yoxlayan skript.
- checkedAt vaxtını Bakı vaxtı (UTC+4) ilə yeniləyir
- Vaxtı bitmiş (endDate < bugün) kampaniyaları ayırır / deaktiv edir
- Atomik şəkildə (temp fayl + os.replace) yazır
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BAKU_TZ = timezone(timedelta(hours=4))


def validate_date(date_str: str, fallback: str) -> str:
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
        return date_str
    except Exception:
        return fallback


def refresh_deals(deals_file: Path, archive_file: Path | None = None) -> dict:
    if not deals_file.exists():
        raise FileNotFoundError(f"Fayl tapılmadı: {deals_file}")

    raw = json.loads(deals_file.read_text(encoding="utf-8"))
    now_baku = datetime.now(BAKU_TZ)
    today_str = now_baku.strftime("%Y-%m-%d")
    checked_at_str = now_baku.strftime("%Y-%m-%d %H:%M")

    seen_ids: set[str] = set()
    active_deals: list[dict] = []
    expired_deals: list[dict] = []

    for deal in raw.get("deals", []):
        did = str(deal.get("id", "")).strip()
        if not did or did in seen_ids:
            continue
        seen_ids.add(did)

        start_date = validate_date(str(deal.get("startDate", today_str)), today_str)
        end_date = validate_date(str(deal.get("endDate", "2026-12-31")), "2026-12-31")

        normalized = {
            "id": did,
            "place": deal.get("place", ""),
            "category": deal.get("category", "other"),
            "metro": deal.get("metro", "Bütün şəhər"),
            "address": deal.get("address", ""),
            "badge": deal.get("badge", "Aktiv"),
            "percent": int(deal.get("percent", 0) or 0),
            "title": deal.get("title", ""),
            "desc": deal.get("desc", ""),
            "startDate": start_date,
            "endDate": end_date,
            "url": deal.get("url", ""),
            "official": bool(deal.get("official", True)),
            "student": bool(deal.get("student", False)),
            "tags": deal.get("tags", ""),
        }

        if end_date < today_str:
            normalized["badge"] = "Müddəti bitib"
            expired_deals.append(normalized)
        else:
            active_deals.append(normalized)

    counts_by_place: dict[str, int] = {}
    for d in active_deals:
        p = d["place"]
        counts_by_place[p] = counts_by_place.get(p, 0) + 1

    seen_places: set[str] = set()
    updated_sources: list[dict] = []
    for s in raw.get("sources", []):
        p = s.get("place")
        if p and p not in seen_places:
            seen_places.add(p)
            updated_sources.append({
                "place": p,
                "ok": True,
                "count": counts_by_place.get(p, 0),
            })

    if archive_file and expired_deals:
        archive_payload = {
            "archivedAt": checked_at_str,
            "expiredCount": len(expired_deals),
            "deals": expired_deals,
        }
        atomic_write_json(archive_file, archive_payload)

    payload = {
        "checkedAt": checked_at_str,
        "refreshIntervalMinutes": int(raw.get("refreshIntervalMinutes", 60) or 60),
        "deals": active_deals,
        "sources": updated_sources,
    }
    atomic_write_json(deals_file, payload)
    return payload


def atomic_write_json(target: Path, data: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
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


if __name__ == "__main__":
    base_dir = Path(__file__).resolve().parent
    result = refresh_deals(
        deals_file=base_dir / "deals.json",
        archive_file=base_dir / "deals_expired.json",
    )
    print(f"[{result['checkedAt']}] Yeniləndi: {len(result['deals'])} aktiv qeyd, {len(result['sources'])} mənbə.")
