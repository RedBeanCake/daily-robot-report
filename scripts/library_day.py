"""Keep ledger identity stable across runner delays and reruns."""
from datetime import datetime, timedelta, timezone
import os
import sys
from zoneinfo import ZoneInfo

BEIJING = ZoneInfo("Asia/Shanghai")


def ledger_day(created, event):
    if created.tzinfo is None:
        raise ValueError("Expected timezone-aware GitHub timestamp")
    local = created.astimezone(BEIJING)
    if event == "workflow_dispatch":
        return local.date()
    if event != "schedule":
        raise ValueError("Unexpected trigger")
    # Latest eligible occurrence of the library cron (02:00 UTC, Mon-Fri).
    day = (local - timedelta(hours=10)).date()
    return day - timedelta(days=max(0, day.weekday() - 4))


if __name__ == "__main__":
    created = datetime.fromisoformat(sys.argv[1])
    print("LIBRARY_DAY=" + ledger_day(created, os.environ["GITHUB_EVENT_NAME"]).isoformat())
    print("LIBRARY_EXECUTION_DAY=" + datetime.now(timezone.utc).astimezone(BEIJING).date().isoformat())
