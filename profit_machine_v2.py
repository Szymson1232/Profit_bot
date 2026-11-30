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
LEG_MIN = float(os.getenv("LEG_MIN_ODDS", "1.20"))
LEG_MAX = float(os.getenv("LEG_MAX_ODDS", "2.40"))
BASE_URL = "https://api.the-odds-api.com/v4"


def allowed_sport(sp: Dict[str, Any]) -> bool:
    k = str(sp.get("key") or "").strip().lower()
    if not k or sp.get("active") is False:
        return False
    return not k.startswith(("soccer", "horse_racing", "greyhound_racing"))


def fmt_sport(sp: Dict[str, Any]) -> str:
    t = str(sp.get("title") or "").strip()
    g = str(sp.get("group") or "").strip()
    return f"{g} — {t}" if t and g and g.lower() not in t.lower() else (t or "Sport")


def load_used(key: str) -> Set[str]:
    if not os.path.exists(STATE_FILE):
        return set()
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("session") == key and isinstance(d.get("used_ids"), list):
            return {str(x) for x in d["used_ids"] if x}
    except Exception as exc:
        log.warning("Load err: %s", exc)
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
    except Exception as exc:
        log.warning("Save err: %s", exc)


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


def api_get(path: str, params: Dict[str, Any]) -> Any:
    try:
        r = requests.get(f"{BASE_URL}{path}", params=params, timeout=25)
        if r.status_code != 200:
            log.warning("API %s status=%s", path, r.status_code)
            return None
        return r.json()
    except Exception as exc:
        log.warning("API %s err: %s", path, exc)
        return None


def score_pick(bp: float, prices: List[float]) -> Dict[str, float]:
    avg_p = mean(prices) if prices else bp
    if len(prices) >= 3:
        ref = median(sorted(prices)[:-1])
    elif len(prices) == 2:
        ref = sorted(prices)[0]
    else:
        ref = bp
    edge = (bp / ref) if ref > 0 else 1.0
    sp = (max(prices) / min(prices)) if len(prices) >= 2 and min(prices) > 0 else 1.0
    prob = (1.0 / bp) if bp > 0 else 0.0
    bonus = 8.0 if (bp >= 2.30 and edge >= 1.06) else 0.0
    sc = round((prob * 92.0) + (min(edge, 1.35) * 24.0) + bonus - max(0.0, sp - 1.20) * 14.0, 2)
    return {"score": sc, "edge": round(edge, 3), "avg": round(avg_p, 2), "spread": round(sp, 2)}


def extract_picks(
    events: List[Dict[str, Any]], skey: str, slabel: str, t0: datetime, t1: datetime, blocked: Set[str], strict: bool
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    hi = LEG_MAX if strict else 3.60
    for ev in events:
        if not isinstance(ev, dict):
            continue
        eid = str(ev.get("id") or "").strip()
        if not eid or eid in blocked:
            continue
        dt = parse_dt(ev.get("commence_time"))
        if dt is None or not (t0 <= dt <= t1):
            continue
        home, away = str(ev.get("home_team") or "").strip(), str(ev.get("away_team") or "").strip()
        if not home or not away:
            continue
        sides: Dict[str, List[Tuple[float, str]]] = {home: [], away: []}
        for bm in ev.get("bookmakers") or []:
            if not isinstance(bm, dict):
                continue
            bname = str(bm.get("title") or "Book")
            for mkt in bm.get("markets") or []:
                if not isinstance(mkt, dict) or mkt.get("key") != "h2h":
                    continue
                for o in mkt.get("outcomes") or []:
                    if not isinstance(o, dict):
                        continue
                    nm, pr = o.get("name"), o.get("price")
                    if nm in sides and isinstance(pr, (int, float)) and not isinstance(pr, bool):
                        p = float(pr)
                        if LEG
