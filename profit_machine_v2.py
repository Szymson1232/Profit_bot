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
log = logging.getLogger("BETCLIC_PRO_ENGINE")

ODDS_API_KEY = os.getenv("ODDS_API_KEY", "ed94037f04a7311a57319cf74b9a83bf").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "9258087483:AAG8GBtZ4DSm2f-xtxGCvdNvhBxm1OrYbGo").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "-1004306783026").strip()

TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Warsaw"))
START_NOW = os.getenv("START_NOW", "true").strip().lower() in ("1", "true", "yes", "on")

DAY_DROP_HOUR = int(os.getenv("DAY_DROP_HOUR", "7"))
DAY_DROP_MINUTE = int(os.getenv("DAY_DROP_MINUTE", "0"))
NIGHT_DROP_HOUR = int(os.getenv("NIGHT_DROP_HOUR", "20"))
NIGHT_DROP_MINUTE = int(os.getenv("NIGHT_DROP_MINUTE", "0"))

STATE_FILE = os.getenv("SESSION_STATE_FILE", "betclic_session_events.json").strip()
UNIT_PLN = int(os.getenv("UNIT_PLN", "25"))

MIN_COUPONS_PER_SESSION = int(os.getenv("MIN_COUPONS_PER_SESSION", "3"))
MAX_COUPONS_PER_SESSION = int(os.getenv("MAX_COUPONS_PER_SESSION", "10"))
MAX_SINGLES_PER_SESSION = 1

LEG_MIN_ODDS = float(os.getenv("LEG_MIN_ODDS", "1.20"))
LEG_MAX_ODDS = float(os.getenv("LEG_MAX_ODDS", "2.45"))

AKO2_MIN_ODDS = float(os.getenv("AKO2_MIN_ODDS", "1.50"))
AKO2_MAX_ODDS = float(os.getenv("AKO2_MAX_ODDS", "6.00"))
AKO3_MIN_ODDS = float(os.getenv("AKO3_MIN_ODDS", "1.95"))
AKO3_MAX_ODDS = float(os.getenv("AKO3_MAX_ODDS", "10.50"))

SINGLE_MIN_ODDS = float(os.getenv("SINGLE_MIN_ODDS", "1.65"))
SINGLE_MAX_ODDS = float(os.getenv("SINGLE_MAX_ODDS", "3.60"))
SINGLE_MIN_EDGE = float(os.getenv("SINGLE_MIN_EDGE", "1.04"))
SINGLE_MIN_HIT_SCORE = float(os.getenv("SINGLE_MIN_HIT_SCORE", "55.0"))

MAX_SUSPICIOUS_SPREAD = float(os.getenv("MAX_SUSPICIOUS_SPREAD", "1.65"))
BASE_URL = "https://api.the-odds-api.com/v4"

CORE_SPORT_HINTS = (
    "basketball_ncaab",
    "americanfootball_ncaaf",
    "americanfootball_nfl",
    "basketball_nba",
    "icehockey_nhl",
)


def is_allowed_sport(sport: Dict[str, Any]) -> bool:
    key = str(sport.get("key") or "").strip().lower()
    if not key or sport.get("active") is False:
        return False
    excluded = ("soccer", "horse_racing", "greyhound_racing")
    return not key.startswith(excluded)


def prettify_sport(sport: Dict[str, Any]) -> str:
    title = str(sport.get("title") or "").strip()
    group = str(sport.get("group") or "").strip()
    if title and group and group.lower() not in title.lower():
        return f"{group} - {title}"
    return title or str(sport.get("key") or "Sport").replace("_", " ").title()


def session_key_for(mode: str, now_dt: datetime) -> str:
    return f"{now_dt.date().isoformat()}_{mode}"


def load_used_events(sess_key: str) -> Set[str]:
    if not os.path.exists(STATE_FILE):
        return set()
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("session") == sess_key and isinstance(data.get("used_ids"), list):
            return {str(x) for x in data["used_ids"] if x}
    except Exception as exc:
        log.warning("Blad odczytu stanu: %s", exc)
    return set()


def save_used_events(sess_key: str, used_ids: Set[str]) -> None:
    try:
        folder = os.path.dirname(STATE_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp_path = STATE_FILE + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump({"session": sess_key, "used_ids": sorted(used_ids)}, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, STATE_FILE)
    except Exception as exc:
        log.warning("Blad zapisu stanu: %s",
