import json
import logging
import os
import time as pytime
from datetime import datetime, timedelta
from itertools import combinations
from statistics import mean, median
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("BETCLIC_PRO")

API_KEY = os.getenv("ODDS_API_KEY", "ed94037f04a7311a57319cf74b9a83bf").strip()
TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "9258087483:AAG8GBtZ4DSm2f-xtxGCvdNvhBxm1OrYbGo").strip()
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "-1004306783026").strip()
TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Warsaw"))
START_NOW = os.getenv("START_NOW", "true").strip().lower() in ("1", "true", "yes", "on")

DAY_H, DAY_M = int(os.getenv("DAY_DROP_HOUR", "7")), int(os.getenv("DAY_DROP_MINUTE", "0"))
NIGHT_H, NIGHT_M = int(os.getenv("NIGHT_DROP_HOUR", "20")), int(os.getenv("NIGHT_DROP_MINUTE", "0"))
STATE_FILE = os.getenv("SESSION_STATE_FILE", "betclic_session_events.json").strip()
UNIT_PLN = int(os.getenv("UNIT_PLN", "25"))
MIN_CPN, MAX_CPN = 3, 10
LEG_MIN, LEG_MAX = 1.20, 2.45
BASE_URL = "https://api.the-odds-api.com/v4"
CORE_SPORTS = ("basketball_ncaab", "americanfootball_ncaaf", "americanfootball_nfl", "basketball_nba", "icehockey_nhl")


def ok_sport(sp: Dict[str, Any]) -> bool:
    k = str(sp.get("key") or "").strip().lower()
    return bool(k) and sp.get("active") is not False and not k.startswith(("soccer", "horse_racing", "greyhound_racing"))


def sport_name(sp: Dict[str, Any]) -> str:
    t, g = str(sp.get("title") or "").strip(), str(sp.get("group") or "").strip()
    return f"{g} - {t}" if t and g and g.lower() not in t.lower() else (t or "Sport")


def load_used(key: str) -> Set[str]:
    if not os.path.exists(STATE_FILE):
        return set()
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("session") == key and isinstance(d.get("used_ids"), list):
            return {str(x) for x in d["used_ids"] if x}
    except Exception as e:
        log.warning("Load err: %s", e)
    return set()


def save_used(key: str, used: Set[str]) -> None:
    try:
        d = os.path.dirname(STATE_FILE)
        if d:
            os.makedirs(d, exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"session": key, "used_ids": sorted(used)}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        log.warning("Save err: %s", e)


def parse_dt(raw: Any) -> Optional[datetime]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return (dt.replace(tzinfo=ZoneInfo("UTC")) if dt.tzinfo is None else dt).astimezone(TZ)
    except Exception:
        return None


def get_window(mode: str, now: datetime) -> Tuple[datetime, datetime]:
    t0 = now - timedelta(minutes=15)
    t20 = now.replace(hour=NIGHT_H, minute=NIGHT_M, second=0, microsecond=0)
    if mode == "day":
        return t0, (t20 if now < t20 else t20 + timedelta(days=1))
    return t0, (t20 if now < t20 else now.replace(hour=12, minute=0, second
