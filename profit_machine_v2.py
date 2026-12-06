import os
import sys
import json
import time as pytime
import logging
from datetime import datetime, timedelta
from itertools import combinations
from statistics import mean, median
from typing import List, Dict, Any, Tuple, Set, Optional
from zoneinfo import ZoneInfo
import requests

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
    force=True,
)
logger = logging.getLogger("BENTLEY_VOULGARIS_ENGINE")

ODDS_API_KEY = os.getenv("ODDS_API_KEY", "4129bfcc441ff629a881421da8722487").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "9258087483:AAG8GBtZ4DSm2f-xtxGCvdNvhBxm1OrYbGo").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "-1004306783026").strip()

TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Warsaw"))
START_NOW = os.getenv("START_NOW", "true").strip().lower() in ("1", "true", "yes", "on")

BANKROLL_START_PLN = float(os.getenv("BANKROLL_START_PLN", "620.22"))
BANKROLL_GOAL_PLN = float(os.getenv("BANKROLL_GOAL_PLN", "1500.0"))

DAY_DROP_HOUR = 9
DAY_DROP_MINUTE = 0
NIGHT_DROP_HOUR = 22
NIGHT_DROP_MINUTE = 0

STATE_FILE = os.getenv("SESSION_STATE_FILE", "bentley_session_events.json").strip()

UNIT_PLN = int(os.getenv("UNIT_PLN", "25"))
MIN_UNITS = 2
MAX_UNITS = 4

MIN_COUPONS_PER_SESSION = int(os.getenv("MIN_COUPONS_PER_SESSION", "4"))
MAX_COUPONS_PER_SESSION = int(os.getenv("MAX_COUPONS_PER_SESSION", "5"))
MAX_SINGLES_PER_SESSION = int(os.getenv("MAX_SINGLES_PER_SESSION", "1"))

LEG_MIN_ODDS = float(os.getenv("LEG_MIN_ODDS", "1.42"))
LEG_MAX_ODDS = float(os.getenv("LEG_MAX_ODDS", "2.45"))

AKO2_MIN_ODDS = float(os.getenv("AKO2_MIN_ODDS", "1.95"))
AKO2_MAX_ODDS = float(os.getenv("AKO2_MAX_ODDS", "3.60"))
AKO3_MIN_ODDS = float(os.getenv("AKO3_MIN_ODDS", "2.40"))
AKO3_MAX_ODDS = float(os.getenv("AKO3_MAX_ODDS", "4.80"))
TARGET_COUPON_ODDS = float(os.getenv("TARGET_COUPON_ODDS", "2.45"))

SINGLE_MIN_ODDS = float(os.getenv("SINGLE_MIN_ODDS", "1.95"))
SINGLE_MAX_ODDS = float(os.getenv("SINGLE_MAX_ODDS", "3.20"))
SINGLE_MIN_EDGE = float(os.getenv("SINGLE_MIN_EDGE", "1.06"))
SINGLE_MIN_HIT_SCORE = float(os.getenv("SINGLE_MIN_HIT_SCORE", "56.0"))

MIN_BOOKMAKERS_STRICT = int(os.getenv("MIN_BOOKMAKERS_STRICT", "3"))
SUSPICIOUS_SPREAD_ALERT = float(os.getenv("SUSPICIOUS_SPREAD_ALERT", "1.18"))
MAX_ALLOWED_SPREAD = float(os.getenv("MAX_ALLOWED_SPREAD", "1.65"))
BASE_URL = "https://api.the-odds-api.com/v4"

EXPERT_LEAGUES = {
    "basketball_nba",
    "basketball_euroleague",
    "basketball_ncaab",
    "basketball_wncaab",
    "icehockey_nhl",
    "icehockey_ahl",
    "icehockey_champions_hockey_league",
    "icehockey_sweden_shl",
    "icehockey_finland_liiga",
    "icehockey_czech_extraleague",
    "icehockey_germany_del",
    "icehockey_norway_elitehockey",
    "icehockey_poland_phl",
    "americanfootball_nfl",
    "americanfootball_ncaaf",
    "baseball_mlb",
    "baseball_kbo",
    "baseball_npb",
}

ALLOWED_PREFIXES = (
    "americanfootball_",
    "icehockey_",
    "basketball_",
    "tennis_",
    "esports_",
    "baseball_",
)

ALLOWED_GROUPS = (
    "american football",
    "ice hockey",
    "basketball",
    "tennis",
    "esports",
    "e-sports",
    "baseball",
)

BLOCKED_SPORT_KEYS = {
    "basketball_nbl",
}

BLOCKED_TEAM_TOKENS = (
    "sydney kings",
    "melbourne united",
    "perth wildcats",
    "illawarra hawks",
    "adelaide 36ers",
    "brisbane bullets",
    "cairns taipans",
    "tasmania jackjumpers",
    "new zealand breakers",
    "south east melbourne phoenix",
)

ESPN_INJURY_ENDPOINTS: Dict[str, str] = {
    "basketball_nba": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries",
    "icehockey_nhl": "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/injuries",
    "americanfootball_nfl": "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries",
    "baseball_mlb": "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/injuries",
}


def is_allowed_sport(sport: Dict[str, Any]) -> bool:
    key = str(sport.get("key") or "").strip().lower()
    group = str(sport.get("group") or "").strip().lower()
    title = str(sport.get("title") or "").strip().lower()
    if not key or sport.get("active") is False:
        return False
    if key in BLOCKED_SPORT_KEYS or "nbl" in key or "australia" in title or "australian" in title:
        return False
    if (
        "soccer" in key
        or "soccer" in group
        or "soccer" in title
        or ("football" in group and "american" not in group and "australian" not in group)
        or key.startswith(("horse_racing", "greyhound_racing", "aussierules_"))
    ):
        return False
    if key.startswith(ALLOWED_PREFIXES):
        return True
    return any(g in group or g in title for g in ALLOWED_GROUPS)


def is_blocked_matchup(home: str, away: str) -> bool:
    combined = f"{home} {away}".lower()
    return any(tok in combined for tok in BLOCKED_TEAM_TOKENS)


def prettify_sport(sport: Dict[str, Any]) -> str:
    title = str(sport.get("title") or "").strip()
    group = str(sport.get("group") or "").strip()
    if title and group and group.lower() not in title.lower():
        return f"{group} — {title}"
    return title or str(sport.get("key") or "Sport").replace("_", " ").title()


def session_key_for(mode: str, now_dt: datetime) -> str:
    return f"{now_dt.date().isoformat()}_{mode}"


def load_used_events(sess_key: str) -> Set[str]:
    used: Set[str] = set()
    if not os.path.exists(STATE_FILE):
        return used
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            if isinstance(data.get("all_used_ids"), list):
                used.update(str(x) for x in data["all_used_ids"] if x)
            if isinstance(data.get("used_ids"), list):
                used.update(str(x) for x in data["used_ids"] if x)
    except Exception as exc:
        logger.warning("Blad odczytu stanu sesji: %s", exc)
    return used


def save_used_events(sess_key: str, used_ids: Set[str]) -> None:
    try:
        d = os.path.dirname(STATE_FILE)
        if d:
            os.makedirs(d, exist_ok=True)
        existing = load_used_events(sess_key)
        merged = sorted(existing | set(used_ids))[-2000:]
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"session": sess_key, "used_ids": sorted(used_ids), "all_used_ids": merged}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)
    except Exception as exc:
        logger.warning("Blad zapisu stanu sesji: %s", exc)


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


def norm_team(name: str) -> str:
    return "".join(ch.lower() for ch in str(name or "") if ch.isalnum() or ch.isspace()).strip()


def fetch_espn_out_players(sport_key: str) -> Dict[str, List[str]]:
    url = ESPN_INJURY_ENDPOINTS.get(sport_key.lower())
    if not url:
        return {}
    out_map: Dict[str, List[str]] = {}
    try:
        r = requests.get(url, timeout=12)
        if r.status_code != 200:
            return {}
        payload = r.json()
        groups = payload.get("injuries") if isinstance(payload, dict) else []
        if not isinstance(groups, list):
            return {}
        for team_block in groups:
            if not isinstance(team_block, dict):
                continue
            team_name = str(team_block.get("displayName") or "").strip()
            if not team_name:
                continue
            confirmed_out: List[str] = []
            for item in team_block.get("injuries") or []:
                if not isinstance(item, dict):
                    continue
                status = str(item.get("status") or "").strip().lower()
                if any(k in status for k in ("out", "injured reserve", "ir", "doubtful", "suspended")):
                    athlete = item.get("athlete") if isinstance(item.get("athlete"), dict) else {}
                    p_name = str(athlete.get("displayName") or athlete.get("shortName") or "").strip()
                    if p_name:
                        confirmed_out.append(f"{p_name} ({status.upper()})")
            if confirmed_out:
                out_map[norm_team(team_name)] = confirmed_out
    except Exception as exc:
        logger.warning("Brak raportu kontuzji ESPN dla %s: %s", sport_key, exc)
    return out_map


def match_team_absences(team_name: str, out_map: Dict[str, List[str]]) -> List[str]:
    if not out_map:
        return []
    target = norm_team(team_name)
    if not target:
        return []
    if target in out_map:
        return out_map[target]
    t_tokens = set(target.split())
    for k, players in out_map.items():
        k_tokens = set(k.split())
        if len(t_tokens & k_tokens) >= 2 or (len(t_tokens) >= 1 and target.split()[-1] == k.split()[-1]):
            return players
    return []


def fetch_sports() -> List[Dict[str, Any]]:
    logger.info("BENTLEY: Pobieram aktywne ligi (NFL/NCAA, Hokej, Kosz [NO NBL], Tenis, Esport, Baseball | NO SOCCER)...")
    try:
        r = requests.get(f"{BASE_URL}/sports", params={"api
