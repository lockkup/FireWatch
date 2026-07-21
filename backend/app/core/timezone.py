from datetime import datetime
from zoneinfo import ZoneInfo

BANGKOK_TZ = ZoneInfo("Asia/Bangkok")


def now_bangkok() -> datetime:
    return datetime.now(BANGKOK_TZ)
