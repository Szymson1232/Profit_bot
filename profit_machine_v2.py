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
WIN_H = int(os.getenv("SESSION_WINDOW_HOURS", "24"))

STATE_FILE = os.getenv("SESSION_STATE_FILE", "betclic_session_events.json").strip()
UNIT_PLN = int(os.getenv("UNIT_PLN", "25"))
MIN_CPN = int(os.getenv("MIN_COUPONS_PER_SESSION", "3"))
MAX_CPN = int(os.getenv("MAX_COUPONS_PER_SESSION", "10"))
MAX_SNG = 1

LEG_MIN = float(os.getenv("LEG_MIN_ODDS", "1.20"))
LEG_MAX = float(os.getenv("LEG_MAX_ODDS", "2.40"))
AKO2_MIN, AKO2_MAX = 1.50, 5.50
AKO3_MIN, AKO3_MAX = 1.95, 9.50
SNG_MIN, SNG_MAX = 1.65, 3.60
SNG_MIN_EDGE, SNG_MIN_SCORE = 1.05, 52.0
MAX_SPREAD = 1.60
BASE_URL = "https://api.the-odds-api.com/v4"


def allowed_sport(sp: Dict[str, Any]) -> bool:
    k = str(sp.get("key") or "").strip().lower()
    if not k or sp.get("active") is False:
        return False
    return not k.startswith(("soccer", "horse_racing", "greyhound_racing"))


def fmt_sport(sp: Dict[str, Any]) -> str:
    t = str(sp.get("title") or "").strip()
    g = str(sp.get("group") or "").strip()
    return f"{g} — {t}" if t and g and g.lower() not in t.lower() else (t or str(sp.get("key") or "Sport"))


def sess_key(mode: str, dt: datetime) -> str:
    return f"{dt.date().isoformat()}_{mode}"


def load_used(key: str) -> Set[str]:
    if not os.path.exists(STATE_FILE):
        return set()
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("session") == key and isinstance(d.get("used_ids"), list):
            return {str(x) for x in d["used_ids"] if x}
    except Exception as e:
        log.warning("Stan load err: %s", e)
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
        log.warning("Stan save err: %s", e)


def parse_dt(raw: Any) -> Optional[datetime]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(TZ)
    except Exception:
        return None


def get_sports() -> List[Dict[str, Any]]:
    try:
        r = requests.get(f"{BASE_URL}/sports", params={"apiKey": API_KEY, "all": "false"}, timeout=25)
        if r.status_code != 200:
            log.warning("Sports status=%s", r.status_code)
            return []
        data = r.json()
        out = [s for s in data if isinstance(s, dict) and allowed_sport(s)] if isinstance(data, list) else []
        log.info("Sporty (bez piłki): %d", len(out))
        return out
    except Exception as e:
        log.warning("Sports err: %s", e)
        return []


def get_odds(sport_key: str) -> List[Dict[str, Any]]:
    try:
        r = requests.get(
            f"{BASE_URL}/sports/{sport_key}/odds",
            params={"apiKey": API_KEY, "regions": "eu,uk,us,au", "markets": "h2h", "oddsFormat": "decimal"},
            timeout=25,
        )
        if r.status_code != 200:
            return []
        data = r.json()
        return data if isinstance(data, list) else []
    except Exception as e:
        log.warning("Odds %s err: %s", sport_key, e
