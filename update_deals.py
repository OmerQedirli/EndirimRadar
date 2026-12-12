import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEALS_FILE = BASE_DIR / "deals.json"
LOG_FILE = BASE_DIR / "updater.log"

BAKU_TZ = timezone(timedelta(hours=4))


def now_baku() -> datetime:
    return datetime.now(BAKU_TZ)


def is_expired(end_date_str: str) -> bool:
    if not end_date_str:
        return False
    try:
        if len(end_date_str) > 10:
            dt = datetime.fromisoformat(end_date_str)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=BAKU_TZ)
            return dt < now_baku()
        d = datetime.strptime(end_date_str[:10], "%Y-%m-%d").replace(
            hour=23, minute=59, second=59, tzinfo=BAKU_TZ
        )
        return d < now_baku()
    except ValueError:
        return False


def main():
    if DEALS_FILE.exists():
        data = json.loads(DEALS_FILE.read_text(encoding="utf-8"))
    else:
        data = {"checkedAt": "", "deals": [], "sources": []}

    current_deals = data.get("deals", [])
    active_deals = [d for d in current_deals if not is_expired(d.get("endDate", ""))]

    data["deals"] = active_deals
    data["checkedAt"] = now_baku().strftime("%Y-%m-%d %H:%M")

    DEALS_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    with LOG_FILE.open("a", encoding="utf-8") as log:
        log.write(f"[{data['checkedAt']}] Yenilendi. Aktiv say: {len(active_deals)}\n")


if __name__ == "__main__":
    main()
