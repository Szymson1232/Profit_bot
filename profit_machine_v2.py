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
logger = logging.getLogger("WALDEK_BENTLEY_ENGINE")

ODDS_API_KEY = os.getenv("ODDS_API_KEY", "80abbbc41c0248d52cabeba960fc144d").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "9258087483:AAG8GBtZ4DSm2f-xtxGCvdNvhBxm1OrYbGo").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "-1004306783026").strip()

TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Warsaw"))
START_NOW = os.getenv("START_NOW", "true").strip().lower() in ("1", "true", "yes", "on")

BANKROLL_START_PLN = float(os.getenv("BANKROLL_START_PLN", "500.00"))
BANKROLL_GOAL_PLN = float(os.getenv("BANKROLL_GOAL_PLN", "1500.00"))

DAY_DROP_HOUR = int(os.getenv("DAY_DROP_HOUR", "10"))
DAY_DROP_MINUTE = int(os.getenv("DAY_DROP_MINUTE", "0"))
EVENING_DROP_HOUR = int(os.getenv("EVENING_DROP_HOUR", "19"))
EVENING_DROP_MINUTE = int(os.getenv("EVENING_DROP_MINUTE", "30"))
NIGHT_DROP_HOUR = int(os.getenv("NIGHT_DROP_HOUR", "23"))
NIGHT_DROP_MINUTE = int(os.getenv("NIGHT_DROP_MINUTE", "15"))

PRE_SCAN_LEAD_MINUTES = int(os.getenv("PRE_SCAN_LEAD_MINUTES", "15"))
SCHEDULE_GRACE_MINUTES = int(os.getenv("SCHEDULE_GRACE_MINUTES", "6"))

SETTLE_BUFFER_MINUTES = int(os.getenv("SETTLE_BUFFER_MINUTES", "150"))
SKIP_DAY_WHEN_LOCKED = os.getenv("SKIP_DAY_WHEN_LOCKED", "true").strip().lower() in ("1", "true", "yes", "on")
SEND_DAY_SKIP_NOTICE = os.getenv("SEND_DAY_SKIP_NOTICE", "true").strip().lower() in ("1", "true", "yes", "on")
ENFORCE_VIRTUAL_CAP_ON_EVENING_NIGHT = os.getenv("ENFORCE_VIRTUAL_CAP_ON_EVENING_NIGHT", "false").strip().lower() in ("1", "true", "yes", "on")

OVERNIGHT_SLATE_CUTOFF_HOUR = int(os.getenv("OVERNIGHT_SLATE_CUTOFF_HOUR", "8"))
OVERNIGHT_SLATE_CUTOFF_MINUTE = int(os.getenv("OVERNIGHT_SLATE_CUTOFF_MINUTE", "30"))
MAX_COUPON_SPAN_HOURS = float(os.getenv("MAX_COUPON_SPAN_HOURS", "7.5"))
ALLOW_EXTENDED_HORIZON_FALLBACK = os.getenv("ALLOW_EXTENDED_HORIZON_FALLBACK", "false").strip().lower() in ("1", "true", "yes", "on")

STATE_FILE = os.getenv("SESSION_STATE_FILE", "waldek_session_events.json").strip()

# Stawka i jednostki: domyslnie 1j = 25 PLN, max standardowo 3j = 75 PLN (wyjatek WHALE do 4j = 100 PLN)
UNIT_PLN = int(os.getenv("UNIT_PLN", "25"))
MIN_UNITS = 1
MAX_UNITS = int(os.getenv("MAX_UNITS", "3"))
MAX_WHALE_UNITS = int(os.getenv("MAX_WHALE_UNITS", "4"))
MAX_SESSION_STAKE_PLN = int(os.getenv("MAX_SESSION_STAKE_PLN", "250"))

# Wyjatek na powtorzenie typu/druzyny w kolejnej sesji tylko jesli nowy kurs jest wyraznie lepszy
BET_IMPROVEMENT_MIN_DIFF = float(os.getenv("BET_IMPROVEMENT_MIN_DIFF", "0.08"))

MIN_COUPONS_PER_SESSION = int(os.getenv("MIN_COUPONS_PER_SESSION", "2"))
MAX_COUPONS_PER_SESSION = int(os.getenv("MAX_COUPONS_PER_SESSION", "4"))
MAX_SINGLES_PER_SESSION = int(os.getenv("MAX_SINGLES_PER_SESSION", "1"))
MIN_AKO_SHARE_PCT = float(os.getenv("MIN_AKO_SHARE_PCT", "65.0"))

LEG_MIN_ODDS = float(os.getenv("LEG_MIN_ODDS", "1.45"))
LEG_MAX_ODDS = float(os.getenv("LEG_MAX_ODDS", "2.40"))

AKO2_MIN_ODDS = float(os.getenv("AKO2_MIN_ODDS", "2.15"))
AKO2_MAX_ODDS = float(os.getenv("AKO2_MAX_ODDS", "3.50"))
AKO3_MIN_ODDS = float(os.getenv("AKO3_MIN_ODDS", "2.60"))
AKO3_MAX_ODDS = float(os.getenv("AKO3_MAX_ODDS", "4.60"))
TARGET_COUPON_ODDS = float(os.getenv("TARGET_COUPON_ODDS", "2.55"))

SINGLE_MIN_ODDS = float(os.getenv("SINGLE_MIN_ODDS", "1.75"))
SINGLE_MAX_ODDS = float(os.getenv("SINGLE_MAX_ODDS", "3.20"))
SINGLE_MIN_EDGE = float(os.getenv("SINGLE_MIN_EDGE", "1.07"))
SINGLE_MIN_HIT_SCORE = float(os.getenv("SINGLE_MIN_HIT_SCORE", "57.0"))

# --- MODUL ANOMALII RYNKOWYCH / STEAM & EXCHANGE RADAR ---
MIN_BOOKMAKERS_STRICT = int(os.getenv("MIN_BOOKMAKERS_STRICT", "3"))
SUSPICIOUS_SPREAD_ALERT = float(os.getenv("SUSPICIOUS_SPREAD_ALERT", "1.16"))
MAX_ALLOWED_SPREAD = float(os.getenv("MAX_ALLOWED_SPREAD", "1.65"))

STEAM_DROP_ALERT_PCT = float(os.getenv("STEAM_DROP_ALERT_PCT", "6.5"))
STEAM_DROP_WHALE_PCT = float(os.getenv("STEAM_DROP_WHALE_PCT", "11.0"))
EXCHANGE_GAP_ALERT_PCT = float(os.getenv("EXCHANGE_GAP_ALERT_PCT", "4.5"))
WHALE_MIN_ANOMALY_SCORE = float(os.getenv("WHALE_MIN_ANOMALY_SCORE", "72.0"))
WHALE_RADAR_INTERVAL_MIN = int(os.getenv("WHALE_RADAR_INTERVAL_MIN", "30"))
ENABLE_WHALE_RADAR_LOOP = os.getenv("ENABLE_WHALE_RADAR_LOOP", "true").strip().lower() in ("1", "true", "yes", "on")

SHARP_BOOKMAKER_TOKENS = (
    "betfair",
    "pinnacle",
    "matchbook",
    "smarkets",
    "betdaq",
    "lowvig",
    "betcris",
    "circa",
    "bookmaker",
)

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
    "basketball_nbl1",
    "basketball_wnbl",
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
    "melbourne tigers",
    "townsville crocodiles",
    "gold coast blaze",
    "hunter pirates",
    "west sydney razorbacks",
)

ESPN_INJURY_ENDPOINTS: Dict[str, str] = {
    "basketball_nba": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries",
    "icehockey_nhl": "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/injuries",
    "americanfootball_nfl": "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries",
    "baseball_mlb": "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/injuries",
}


def norm_team(name: str) -> str:
    return "".join(ch.lower() for ch in str(name or "") if ch.isalnum() or ch.isspace()).strip()


def make_pick_signature(event_id: str, selection: str) -> str:
    eid = str(event_id or "").strip()
    sel = norm_team(selection)
    return f"{eid}::{sel}" if eid else sel


def is_allowed_sport(sport: Dict[str, Any]) -> bool:
    if not isinstance(sport, dict):
        return False
    key = str(sport.get("key") or "").strip().lower()
    group = str(sport.get("group") or "").strip().lower()
    title = str(sport.get("title") or "").strip().lower()
    if not key or sport.get("active") is False:
        return False
    if (
        key in BLOCKED_SPORT_KEYS
        or "nbl" in key
        or "nbl" in group
        or "nbl" in title
        or "australia" in key
        or "australia" in group
        or "australia" in title
        or "australian" in key
        or "australian" in group
        or "australian" in title
    ):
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


def is_sharp_or_exchange(bm_key: str, bm_title: str) -> bool:
    combined = f"{bm_key} {bm_title}".lower()
    return any(tok in combined for tok in SHARP_BOOKMAKER_TOKENS)


def prettify_sport(sport: Dict[str, Any]) -> str:
    if not isinstance(sport, dict):
        return "Sport"
    title = str(sport.get("title") or "").strip()
    group = str(sport.get("group") or "").strip()
    if title and group and group.lower() not in title.lower():
        return f"{group} - {title}"
    return title or str(sport.get("key") or "Sport").replace("_", " ").title()


def session_key_for(mode: str, now_dt: datetime) -> str:
    return f"{now_dt.date().isoformat()}_{mode}"


def _default_state() -> Dict[str, Any]:
    return {
        "used_ids": [],
        "all_used_ids": [],
        "used_pick_odds": {},
        "alerted_whale_keys": [],
        "odds_snapshots": {},
        "open_coupons": [],
        "fired_slots": [],
        "bankroll_current_pln": BANKROLL_START_PLN,
        "betclic_ako_stake_pln": 0.0,
        "betclic_single_stake_pln": 0.0,
        "coupons_total": 0,
        "coupons_won": 0,
        "coupons_lost": 0,
    }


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


def prune_settled_open_coupons(state: Dict[str, Any], now_dt: datetime) -> Dict[str, Any]:
    raw_open = state.get("open_coupons")
    if not isinstance(raw_open, list):
        state["open_coupons"] = []
        return state
    still_open: List[Dict[str, Any]] = []
    for item in raw_open:
        if not isinstance(item, dict):
            continue
        settle_dt = parse_dt(item.get("settle_at"))
        if settle_dt is not None and now_dt >= settle_dt:
            continue
        still_open.append(item)
    state["open_coupons"] = still_open
    return state


def prune_old_snapshots(state: Dict[str, Any], now_dt: datetime) -> Dict[str, Any]:
    snaps = state.get("odds_snapshots")
    if not isinstance(snaps, dict):
        state["odds_snapshots"] = {}
        return state
    cutoff = now_dt - timedelta(hours=36)
    cleaned: Dict[str, Any] = {}
    for k, v in snaps.items():
        if not isinstance(v, dict):
            continue
        comm_dt = parse_dt(v.get("commence_iso"))
        seen_dt = parse_dt(v.get("last_seen_iso"))
        ref_dt = comm_dt or seen_dt
        if ref_dt is not None and ref_dt < cutoff:
            continue
        cleaned[k] = v
    if len(cleaned) > 1200:
        keys_sorted = sorted(cleaned.keys(), key=lambda x: str(cleaned[x].get("last_seen_iso") or ""))
        cleaned = {k: cleaned[k] for k in keys_sorted[-1200:]}
    state["odds_snapshots"] = cleaned
    return state


def prune_old_pick_odds(state: Dict[str, Any], now_dt: datetime) -> Dict[str, Any]:
    raw = state.get("used_pick_odds")
    if not isinstance(raw, dict):
        state["used_pick_odds"] = {}
        return state
    cutoff = now_dt - timedelta(hours=30)
    cleaned: Dict[str, Any] = {}
    for k, v in raw.items():
        if not isinstance(v, dict):
            continue
        used_dt = parse_dt(v.get("used_at"))
        if used_dt is not None and used_dt < cutoff:
            continue
        cleaned[str(k)] = v
    state["used_pick_odds"] = cleaned
    return state


def get_capital_snapshot(state: Dict[str, Any], now_dt: datetime) -> Dict[str, Any]:
    prune_settled_open_coupons(state, now_dt)
    open_list = [c for c in (state.get("open_coupons") or []) if isinstance(c, dict)]
    locked_pln = round(sum(float(c.get("stake_pln") or 0.0) for c in open_list), 2)
    base_bankroll = float(state.get("bankroll_current_pln") or BANKROLL_START_PLN)
    available_pln = round(max(0.0, base_bankroll - locked_pln), 2)

    latest_settle: Optional[datetime] = None
    for c in open_list:
        sdt = parse_dt(c.get("settle_at"))
        if sdt is not None and (latest_settle is None or sdt > latest_settle):
            latest_settle = sdt

    return {
        "open_coupons_count": len(open_list),
        "locked_pln": locked_pln,
        "available_pln": available_pln,
        "latest_settle_dt": latest_settle,
    }


def load_state() -> Dict[str, Any]:
    state = _default_state()
    if not os.path.exists(STATE_FILE):
        return state
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k, v in data.items():
                if v is not None:
                    state[k] = v
    except Exception as exc:
        logger.warning("Blad odczytu stanu sesji: %s", exc)
    now_dt = datetime.now(TZ)
    prune_settled_open_coupons(state, now_dt)
    prune_old_snapshots(state, now_dt)
    prune_old_pick_odds(state, now_dt)
    return state


def write_state_atomic(state: Dict[str, Any]) -> None:
    try:
        d = os.path.dirname(STATE_FILE)
        if d:
            os.makedirs(d, exist_ok=True)
        tmp = f"{STATE_FILE}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)
    except Exception as exc:
        logger.warning("Blad zapisu stanu sesji: %s", exc)


def record_fired_slot(slot_token: str) -> None:
    state = load_state()
    slots = [str(x) for x in (state.get("fired_slots") or []) if x]
    if slot_token not in slots:
        slots.append(slot_token)
    state["fired_slots"] = slots[-120:]
    write_state_atomic(state)


def get_fired_slots() -> Set[str]:
    state = load_state()
    return {str(x) for x in (state.get("fired_slots") or []) if x}


def load_used_events() -> Set[str]:
    state = load_state()
    used: Set[str] = set()
    for field in ("all_used_ids", "used_ids"):
        raw_list = state.get(field)
        if isinstance(raw_list, list):
            used.update(str(x).strip() for x in raw_list if x is not None and str(x).strip())
    return used


def _coupon_settle_iso(coupon: Dict[str, Any], fallback_dt: datetime) -> str:
    latest_leg_dt: Optional[datetime] = None
    for leg in coupon.get("legs") or []:
        if not isinstance(leg, dict):
            continue
        c_dt = leg.get("commence")
        if isinstance(c_dt, datetime):
            dt_aware = c_dt.astimezone(TZ) if c_dt.tzinfo else c_dt.replace(tzinfo=TZ)
        else:
            dt_aware = parse_dt(c_dt)
        if dt_aware is not None and (latest_leg_dt is None or dt_aware > latest_leg_dt):
            latest_leg_dt = dt_aware
    base_dt = latest_leg_dt if latest_leg_dt is not None else fallback_dt
    return (base_dt + timedelta(minutes=SETTLE_BUFFER_MINUTES)).isoformat()


def save_session_state(
    sess_key: str,
    used_ids: Set[str],
    session_ako_pln: float,
    session_single_pln: float,
    new_coupons: Optional[List[Dict[str, Any]]] = None,
    now_dt: Optional[datetime] = None,
    updated_snapshots: Optional[Dict[str, Any]] = None,
    alerted_whale_keys: Optional[List[str]] = None,
) -> Dict[str, Any]:
    ref_now = now_dt or datetime.now(TZ)
    state = load_state()
    existing = load_used_events()
    merged = sorted(existing | {str(x).strip() for x in used_ids if str(x).strip()})[-2000:]
    prev_ako = float(state.get("betclic_ako_stake_pln") or 0.0)
    prev_single = float(state.get("betclic_single_stake_pln") or 0.0)
    state["session"] = str(sess_key)
    state["used_ids"] = sorted(str(x).strip() for x in used_ids if str(x).strip())
    state["all_used_ids"] = merged
    state["betclic_ako_stake_pln"] = round(prev_ako + float(session_ako_pln or 0.0), 2)
    state["betclic_single_stake_pln"] = round(prev_single + float(session_single_pln or 0.0), 2)

    pick_odds_map = state.get("used_pick_odds") if isinstance(state.get("used_pick_odds"), dict) else {}
    if new_coupons:
        for c in new_coupons:
            if not isinstance(c, dict):
                continue
            for leg in c.get("legs") or []:
                if not isinstance(leg, dict):
                    continue
                sig = make_pick_signature(str(leg.get("event_id") or ""), str(leg.get("selection") or ""))
                leg_odds = float(leg.get("odds") or 0.0)
                if sig and leg_odds > 1.0:
                    prev_rec = pick_odds_map.get(sig) if isinstance(pick_odds_map.get(sig), dict) else {}
                    prev_best = float(prev_rec.get("best_odds") or 0.0)
                    pick_odds_map[sig] = {
                        "best_odds": round(max(prev_best, leg_odds), 2),
                        "last_odds": round(leg_odds, 2),
                        "selection": str(leg.get("selection") or ""),
                        "match": f"{leg.get('home', '')} vs {leg.get('away', '')}",
                        "used_at": ref_now.isoformat(),
                    }
    state["used_pick_odds"] = pick_odds_map

    if isinstance(updated_snapshots, dict):
        state["odds_snapshots"] = updated_snapshots
    if isinstance(alerted_whale_keys, list):
        prev_alerts = [str(x) for x in (state.get("alerted_whale_keys") or []) if x]
        state["alerted_whale_keys"] = sorted(set(prev_alerts) | set(alerted_whale_keys))[-800:]

    open_list = [c for c in (state.get("open_coupons") or []) if isinstance(c, dict)]
    if new_coupons:
        for idx, c in enumerate(new_coupons, start=1):
            if not isinstance(c, dict):
                continue
            settle_iso = _coupon_settle_iso(c, ref_now)
            open_list.append({
                "id": f"{sess_key}_{idx}_{int(ref_now.timestamp())}",
                "session": sess_key,
                "type": str(c.get("type") or ""),
                "odds": float(c.get("odds") or 0.0),
                "stake_pln": int(c.get("stake_pln") or 0),
                "potential_return": float(c.get("potential_return") or 0.0),
                "settle_at": settle_iso,
            })
    state["open_coupons"] = open_list[-60:]
    prune_old_snapshots(state, ref_now)
    prune_old_pick_odds(state, ref_now)
    write_state_atomic(state)
    return state


def get_betclic_ako_ratio(state: Dict[str, Any]) -> Tuple[float, float, float]:
    ako_pln = float(state.get("betclic_ako_stake_pln") or 0.0)
    single_pln = float(state.get("betclic_single_stake_pln") or 0.0)
    total = ako_pln + single_pln
    if total <= 0.0:
        return 100.0, ako_pln, total
    return round((ako_pln / total) * 100.0, 1), ako_pln, total


def fetch_espn_out_players(sport_key: str) -> Dict[str, List[str]]:
    url = ESPN_INJURY_ENDPOINTS.get(str(sport_key or "").lower())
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
    t_last = target.split()[-1] if target.split() else ""
    for k, players in out_map.items():
        k_tokens = set(k.split())
        k_last = k.split()[-1] if k.split() else ""
        if len(t_tokens & k_tokens) >= 2 or (t_last and k_last and t_last == k_last):
            return players
    return []


def fetch_sports() -> List[Dict[str, Any]]:
    logger.info("WALDEK: Pobieram aktywne ligi (NFL/NCAA, Hokej, Kosz [NO NBL], Tenis, Esport, Baseball | NO SOCCER)...")
    try:
        r = requests.get(f"{BASE_URL}/sports", params={"apiKey": ODDS_API_KEY, "all": "false"}, timeout=20)
        logger.info("Lista sportow: status=%s, remaining=%s", r.status_code, r.headers.get("x-requests-remaining", "?"))
        if r.status_code != 200:
            logger.warning("Blad pobierania listy sportow: status=%s body=%s", r.status_code, r.text[:200])
            return []
        data = r.json()
        allowed = [s for s in data if is_allowed_sport(s)] if isinstance(data, list) else []
        allowed.sort(key=lambda s: (0 if str(s.get("key") or "").lower() in EXPERT_LEAGUES else 1, str(s.get("key") or "")))
        logger.info("Aktywnych lig ze wszystkich 6 dyscyplin (NO SOCCER, NO NBL): %s -> %s", len(allowed), [s.get("key") for s in allowed])
        return allowed
    except Exception as exc:
        logger.warning("Wyjatek listy sportow: %s", exc)
        return []


def fetch_odds(sport_key: str) -> List[Dict[str, Any]]:
    try:
        r = requests.get(
            f"{BASE_URL}/sports/{sport_key}/odds",
            params={
                "apiKey": ODDS_API_KEY,
                "regions": "eu,uk,us,au",
                "markets": "h2h",
                "oddsFormat": "decimal",
            },
            timeout=20,
        )
        if r.status_code != 200:
            logger.warning("Odds API %s -> status=%s body=%s", sport_key, r.status_code, r.text[:160])
            return []
        data = r.json()
        events = [ev for ev in data if isinstance(ev, dict)] if isinstance(data, list) else []
        logger.info("Odds API %s -> eventow=%s (remaining=%s)", sport_key, len(events), r.headers.get("x-requests-remaining", "?"))
        return events
    except Exception as exc:
        logger.warning("Blad kursow %s: %s", sport_key, exc)
        return []


def evaluate_market_anomaly(
    event_id: str,
    selection: str,
    commence_dt: datetime,
    best_odds: float,
    entries: List[Tuple[float, str, bool]],
    snapshots: Dict[str, Any],
    now_dt: datetime,
) -> Dict[str, Any]:
    clean_entries = [(float(p), str(bm), bool(is_sh)) for p, bm, is_sh in entries if float(p) > 1.0]
    all_prices = [x[0] for x in clean_entries] or [best_odds]
    sharp_prices = [x[0] for x in clean_entries if x[2]]
    soft_prices = [x[0] for x in clean_entries if not x[2]]

    market_med = median(all_prices)
    sharp_med = median(sharp_prices) if sharp_prices else market_med
    soft_med = median(soft_prices) if soft_prices else market_med

    sharp_gap_pct = round(((best_odds / sharp_med) - 1.0) * 100.0, 2) if sharp_med > 0 else 0.0
    exchange_dump_pct = round(((soft_med / sharp_med) - 1.0) * 100.0, 2) if (sharp_prices and soft_prices and sharp_med > 0) else 0.0

    snap_key = f"{event_id}::{selection}"
    prev = snapshots.get(snap_key) if isinstance(snapshots.get(snap_key), dict) else None

    if prev is None:
        open_med = market_med
        peak_med = market_med
        open_sharp = sharp_med
    else:
        open_med = float(prev.get("open_med") or market_med)
        peak_med = max(float(prev.get("peak_med") or market_med), market_med)
        open_sharp = float(prev.get("open_sharp") or sharp_med)

    snapshots[snap_key] = {
        "open_med": round(open_med, 3),
        "peak_med": round(peak_med, 3),
        "last_med": round(market_med, 3),
        "open_sharp": round(open_sharp, 3),
        "last_sharp": round(sharp_med, 3),
        "commence_iso": commence_dt.isoformat(),
        "last_seen_iso": now_dt.isoformat(),
    }

    med_drop_pct = round(((peak_med - market_med) / peak_med) * 100.0, 2) if peak_med > 0 else 0.0
    sharp_drop_pct = round(((open_sharp - sharp_med) / open_sharp) * 100.0, 2) if open_sharp > 0 else 0.0
    steam_drop_pct = max(0.0, med_drop_pct, sharp_drop_pct)

    min_o = min(all_prices)
    max_o = max(all_prices)
    spread = (max_o / min_o) if len(all_prices) >= 2 and min_o > 0 else 1.0

    anomaly_score = 0.0
    reasons: List[str] = []

    if steam_drop_pct >= STEAM_DROP_ALERT_PCT:
        anomaly_score += min(45.0, steam_drop_pct * 3.1)
        reasons.append(f"ZJAZD KURSU -{steam_drop_pct:.1f}% (od {peak_med:.2f} -> {market_med:.2f})")

    if exchange_dump_pct >= EXCHANGE_GAP_ALERT_PCT:
        anomaly_score += min(35.0, exchange_dump_pct * 3.4)
        reasons.append(f"GIELDA/SHARP ZBIJA ({sharp_med:.2f} vs rynek {soft_med:.2f}, +{exchange_dump_pct:.1f}%)")
    elif sharp_gap_pct >= EXCHANGE_GAP_ALERT_PCT:
        anomaly_score += min(28.0, sharp_gap_pct * 2.8)
        reasons.append(f"PRZEWAGA NAD GIELDA +{sharp_gap_pct:.1f}% ({best_odds:.2f} vs sharp {sharp_med:.2f})")

    if spread >= SUSPICIOUS_SPREAD_ALERT:
        anomaly_score += min(24.0, (spread - 1.0) * 65.0)
        reasons.append(f"ROZSTAW RYNKU {spread:.2f}x ({min_o:.2f}-{max_o:.2f})")

    anomaly_score = round(anomaly_score, 1)

    whale_tier = "NONE"
    if (
        (steam_drop_pct >= STEAM_DROP_WHALE_PCT and (exchange_dump_pct >= 3.0 or spread >= SUSPICIOUS_SPREAD_ALERT))
        or (exchange_dump_pct >= 8.0 and best_odds >= 1.50)
        or (anomaly_score >= WHALE_MIN_ANOMALY_SCORE and (steam_drop_pct >= STEAM_DROP_ALERT_PCT or exchange_dump_pct >= EXCHANGE_GAP_ALERT_PCT))
    ):
        whale_tier = "WHALE_HEAVY"
    elif anomaly_score >= 38.0 or steam_drop_pct >= STEAM_DROP_ALERT_PCT or exchange_dump_pct >= EXCHANGE_GAP_ALERT_PCT:
        whale_tier = "SUSPICIOUS"

    return {
        "anomaly_score": anomaly_score,
        "steam_drop_pct": steam_drop_pct,
        "sharp_gap_pct": sharp_gap_pct,
        "exchange_dump_pct": exchange_dump_pct,
        "sharp_med": round(sharp_med, 2),
        "whale_tier": whale_tier,
        "anomaly_reasons": reasons,
    }


def score_leg_quality(
    best_odds: float,
    all_odds: List[float],
    is_expert: bool,
    opp_out_count: int,
    own_out_count: int,
    anomaly_info: Dict[str, Any],
) -> Dict[str, Any]:
    clean_odds = [float(x) for x in all_odds if isinstance(x, (int, float)) and not isinstance(x, bool) and float(x) > 1.0]
    if not clean_odds:
        clean_odds = [best_odds]
    avg_odds = mean(clean_odds)
    if len(clean_odds) >= 3:
        ref = median(sorted(clean_odds)[:-1])
    elif len(clean_odds) == 2:
        ref = sorted(clean_odds)[0]
    else:
        ref = best_odds

    edge = (best_odds / ref) if ref > 0 else 1.0
    min_o = min(clean_odds)
    max_o = max(clean_odds)
    spread = (max_o / min_o) if len(clean_odds) >= 2 and min_o > 0 else 1.0
    implied_prob = (1.0 / best_odds) if best_odds > 0 else 0.0
    expert_bonus = 2.5 if is_expert else 0.0

    anom_score = float(anomaly_info.get("anomaly_score") or 0.0)
    anom_bonus = min(14.0, anom_score * 0.18)
    discrepancy_flag = anomaly_info.get("whale_tier") in ("SUSPICIOUS", "WHALE_HEAVY") or (spread >= SUSPICIOUS_SPREAD_ALERT and edge >= 1.03)

    roster_net = opp_out_count - own_out_count
    roster_bonus = min(6.0, max(-4.0, roster_net * 1.25)) if (opp_out_count > 0 or own_out_count > 0) else 0.0

    spread_penalty_mult = 6.0 if discrepancy_flag else 16.0

    hit_score = round(
        (implied_prob * 100.0)
        + (min(edge, 1.35) * 20.0)
        + expert_bonus
        + anom_bonus
        + roster_bonus
        - max(0.0, spread - 1.28) * spread_penalty_mult,
        2,
    )
    return {
        "hit_score": hit_score,
        "edge": round(edge, 3),
        "avg": round(avg_odds, 2),
        "spread": round(spread, 2),
        "bookmakers_count": len(clean_odds),
        "discrepancy_flag": discrepancy_flag,
        "roster_net": roster_net,
    }


def extract_picks(
    events: List[Dict[str, Any]],
    sport_key: str,
    sport_label: str,
    start_dt: datetime,
    end_dt: datetime,
    blocked: Set[str],
    out_map: Dict[str, List[str]],
    snapshots: Dict[str, Any],
    now_dt: datetime,
    strict: bool = True,
    used_pick_odds: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    if not isinstance(events, list) or str(sport_key or "").lower() in BLOCKED_SPORT_KEYS:
        return []
    picks: List[Dict[str, Any]] = []
    is_expert = str(sport_key or "").lower() in EXPERT_LEAGUES
    eff_min = LEG_MIN_ODDS
    eff_max = LEG_MAX_ODDS if strict else SINGLE_MAX_ODDS
    seen_odds_map = used_pick_odds if isinstance(used_pick_odds, dict) else {}

    for ev in events:
        if not isinstance(ev, dict):
            continue
        eid = str(ev.get("id") or "").strip()
        if not eid:
            continue
        dt = parse_dt(ev.get("commence_time"))
        if dt is None or not (start_dt <= dt <= end_dt):
            continue

        home = str(ev.get("home_team") or "").strip()
        away = str(ev.get("away_team") or "").strip()
        if not home or not away or is_blocked_matchup(home, away):
            continue

        home_out = match_team_absences(home, out_map)
        away_out = match_team_absences(away, out_map)

        sides: Dict[str, List[Tuple[float, str, bool]]] = {home: [], away: []}
        for bm in ev.get("bookmakers") or []:
            if not isinstance(bm, dict):
                continue
            bm_key = str(bm.get("key") or "")
            bm_name = str(bm.get("title") or "Bookmaker")
            is_sharp = is_sharp_or_exchange(bm_key, bm_name)
            for mkt in bm.get("markets") or []:
                if not isinstance(mkt, dict) or mkt.get("key") != "h2h":
                    continue
                for o in mkt.get("outcomes") or []:
                    if not isinstance(o, dict):
                        continue
                    name = o.get("name")
                    price = o.get("price")
                    if name in sides and isinstance(price, (int, float)) and not isinstance(price, bool):
                        p = float(price)
                        if eff_min <= p <= eff_max:
                            sides[name].append((p, bm_name, is_sharp))

        for sel, entries in sides.items():
            if not entries:
                continue
            if strict and len(entries) < MIN_BOOKMAKERS_STRICT:
                continue
            best_p, best_bm, _ = max(entries, key=lambda x: x[0])
            rounded_p = round(best_p, 2)
            sig = make_pick_signature(eid, sel)
            prev_rec = seen_odds_map.get(sig) if isinstance(seen_odds_map.get(sig), dict) else None
            prev_best_odds = float(prev_rec.get("best_odds") or 0.0) if prev_rec else 0.0

            improved_odds = False
            if sig in seen_odds_map:
                if prev_best_odds > 0.0 and rounded_p >= round(prev_best_odds + BET_IMPROVEMENT_MIN_DIFF, 2):
                    improved_odds = True
                else:
                    continue
            elif eid in blocked:
                continue

            own_out = home_out if sel == home else away_out
            opp_out = away_out if sel == home else home_out
            opp_name = away if sel == home else home

            anom = evaluate_market_anomaly(eid, sel, dt, best_p, entries, snapshots, now_dt)
            info = score_leg_quality(best_p, [x[0] for x in entries], is_expert, len(opp_out), len(own_out), anom)
            if strict and info["spread"] > MAX_ALLOWED_SPREAD and anom["whale_tier"] == "NONE":
                continue

            roster_note = ""
            if len(opp_out) >= 2 and len(opp_out) > len(own_out):
                sample = ", ".join(opp_out[:3])
                roster_note = f"Braki u rywala ({opp_name} OUT: {sample})"

            odds_upgrade_note = ""
            if improved_odds and prev_best_odds > 0.0:
                odds_upgrade_note = f"Lepszy kurs niz wczesniej ({prev_best_odds:.2f} -> {rounded_p:.2f})"

            picks.append({
                "event_id": eid,
                "pick_sig": sig,
                "sport_key": sport_key,
                "sport_label": sport_label,
                "home": home,
                "away": away,
                "selection": sel,
                "odds": rounded_p,
                "avg_odds": info["avg"],
                "edge": info["edge"],
                "spread": info["spread"],
                "bookmakers_count": info["bookmakers_count"],
                "bookmaker": best_bm,
                "commence": dt,
                "hit_score": info["hit_score"],
                "discrepancy_flag": info["discrepancy_flag"],
                "whale_tier": anom["whale_tier"],
                "anomaly_score": anom["anomaly_score"],
                "steam_drop_pct": anom["steam_drop_pct"],
                "exchange_dump_pct": anom["exchange_dump_pct"],
                "sharp_med": anom["sharp_med"],
                "anomaly_reasons": anom["anomaly_reasons"],
                "roster_note": roster_note,
                "odds_upgrade_note": odds_upgrade_note,
                "is_expert": is_expert,
            })

    return picks


def pick_units(
    ctype: str,
    odds: float,
    hit_score: float,
    max_edge: float,
    has_discrepancy: bool,
    whale_tier: str = "NONE",
) -> int:
    # Twarda polityka jednostek: 1j = 25 PLN, max 3j = 75 PLN (wyjatek WHALE = 4j = 100 PLN)
    if whale_tier == "WHALE_HEAVY":
        return MAX_WHALE_UNITS
    if ctype == "AKO2":
        if hit_score >= 62.0 and odds <= 3.10:
            return min(MAX_UNITS, 3)
        if hit_score >= 54.0:
            return min(MAX_UNITS, 2)
        return 1
    if ctype == "AKO3":
        if hit_score >= 60.0 and odds <= 3.80:
            return min(MAX_UNITS, 2)
        return 1
    if has_discrepancy and max_edge >= 1.10 and hit_score >= 59.0:
        return min(MAX_UNITS, 3)
    return min(MAX_UNITS, 2)


def build_coupon(
    ctype: str,
    label: str,
    legs: List[Dict[str, Any]],
    odds: float,
    hit_score: float,
    max_edge: float,
    has_discrepancy: bool,
) -> Dict[str, Any]:
    tiers = [str(x.get("whale_tier") or "NONE") for x in legs]
    whale_tier = "WHALE_HEAVY" if "WHALE_HEAVY" in tiers else ("SUSPICIOUS" in tiers and "SUSPICIOUS" or "NONE")
    cap_u = MAX_WHALE_UNITS if whale_tier == "WHALE_HEAVY" else MAX_UNITS
    raw_units = pick_units(ctype, odds, hit_score, max_edge, has_discrepancy, whale_tier)
    units = max(MIN_UNITS, min(cap_u, raw_units))
    stake = units * UNIT_PLN
    return {
        "type": ctype,
        "label": label,
        "legs": legs,
        "odds": odds,
        "units": units,
        "stake_pln": stake,
        "potential_return": round(stake * odds, 2),
        "hit_score": hit_score,
        "max_edge": max_edge,
        "has_discrepancy": has_discrepancy,
        "whale_tier": whale_tier,
        "event_ids": {x["event_id"] for x in legs},
    }


def _within_coupon_span(legs: List[Dict[str, Any]]) -> bool:
    times = [x["commence"] for x in legs if isinstance(x.get("commence"), datetime)]
    if len(times) < 2:
        return True
    span_h = (max(times) - min(times)).total_seconds() / 3600.0
    return span_h <= MAX_COUPON_SPAN_HOURS


def compose_session_coupons(
    picks: List[Dict[str, Any]],
    blocked: Set[str],
    state: Dict[str, Any],
    max_stake_pln: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], Set[str]]:
    if not picks:
        return [], set()
    stake_cap = MAX_SESSION_STAKE_PLN if max_stake_pln is None else max(0, int(max_stake_pln))
    if stake_cap < UNIT_PLN:
        return [], set()

    seen_odds_map = state.get("used_pick_odds") if isinstance(state.get("used_pick_odds"), dict) else {}
    eligible: List[Dict[str, Any]] = []
    for p in picks:
        if not isinstance(p, dict):
            continue
        odds_val = float(p.get("odds") or 0.0)
        if odds_val < LEG_MIN_ODDS:
            continue
        eid = str(p.get("event_id") or "").strip()
        sig = str(p.get("pick_sig") or make_pick_signature(eid, str(p.get("selection") or "")))
        if sig in seen_odds_map:
            prev_rec = seen_odds_map.get(sig) if isinstance(seen_odds_map.get(sig), dict) else {}
            prev_best = float(prev_rec.get("best_odds") or 0.0)
            if prev_best <= 0.0 or round(odds_val, 2) < round(prev_best + BET_IMPROVEMENT_MIN_DIFF, 2):
                continue
        elif eid in blocked:
            continue
        eligible.append(p)

    best_by_ev: Dict[str, Dict[str, Any]] = {}
    for p in sorted(
        eligible,
        key=lambda x: (1 if x.get("whale_tier") == "WHALE_HEAVY" else 0, float(x.get("hit_score") or 0.0)),
        reverse=True,
    ):
        eid = str(p.get("event_id") or "").strip()
        if eid and eid not in best_by_ev:
            best_by_ev[eid] = p

    ranked = sorted(
        best_by_ev.values(),
        key=lambda x: (1 if x.get("whale_tier") == "WHALE_HEAVY" else 0, float(x.get("hit_score") or 0.0)),
        reverse=True,
    )
    ako_pool = [p for p in ranked if LEG_MIN_ODDS <= float(p.get("odds") or 0.0) <= LEG_MAX_ODDS]

    ako_candidates: List[Dict[str, Any]] = []
    single_candidates: List[Dict[str, Any]] = []

    for a, b in combinations(ako_pool[:60], 2):
        if a["event_id"] == b["event_id"] or not _within_coupon_span([a, b]):
            continue
        ako = round(float(a["odds"]) * float(b["odds"]), 2)
        if AKO2_MIN_ODDS <= ako <= AKO2_MAX_ODDS:
            ako_candidates.append(
                build_coupon(
                    "AKO2",
                    "AKO2 | BETCLIC 0% PODATKU",
                    [a, b],
                    ako,
                    round(mean([float(a["hit_score"]), float(b["hit_score"])]), 1),
                    max(float(a["edge"]), float(b["edge"])),
                    bool(a.get("discrepancy_flag") or b.get("discrepancy_flag")),
                )
            )

    for a, b, c in combinations(ako_pool[:40], 3):
        if len({a["event_id"], b["event_id"], c["event_id"]}) < 3 or not _within_coupon_span([a, b, c]):
            continue
        ako = round(float(a["odds"]) * float(b["odds"]) * float(c["odds"]), 2)
        if AKO3_MIN_ODDS <= ako <= AKO3_MAX_ODDS:
            ako_candidates.append(
                build_coupon(
                    "AKO3",
                    "AKO3 | BETCLIC 0% PODATKU",
                    [a, b, c],
                    ako,
                    round(mean([float(a["hit_score"]), float(b["hit_score"]), float(c["hit_score"])]), 1),
                    max(float(a["edge"]), float(b["edge"]), float(c["edge"])),
                    bool(a.get("discrepancy_flag") or b.get("discrepancy_flag") or c.get("discrepancy_flag")),
                )
            )

    for p in ranked:
        odds_val = float(p.get("odds") or 0.0)
        edge_val = float(p.get("edge") or 1.0)
        score_val = float(p.get("hit_score") or 0.0)
        w_tier = str(p.get("whale_tier") or "NONE")
        if odds_val <= 0.0:
            continue
        implied_real = min(92.0, round((1.0 / odds_val) * 100.0 * edge_val, 1))
        if w_tier == "WHALE_HEAVY" and 1.65 <= odds_val <= SINGLE_MAX_ODDS:
            single_candidates.append(
                build_coupon(
                    "SINGLE",
                    "WHALE SNIPER / PODEJRZANY RUCH RYNKU",
                    [p],
                    odds_val,
                    score_val,
                    edge_val,
                    True,
                )
            )
        elif SINGLE_MIN_ODDS <= odds_val <= SINGLE_MAX_ODDS:
            if edge_val >= SINGLE_MIN_EDGE and score_val >= SINGLE_MIN_HIT_SCORE and implied_real >= 34.0:
                single_candidates.append(
                    build_coupon(
                        "SINGLE",
                        "SINGLE / VALUE SNIPER",
                        [p],
                        odds_val,
                        score_val,
                        edge_val,
                        bool(p.get("discrepancy_flag")),
                    )
                )

    ako_candidates.sort(
        key=lambda x: (1 if x.get("whale_tier") == "WHALE_HEAVY" else 0, x["hit_score"], -abs(x["odds"] - TARGET_COUPON_ODDS)),
        reverse=True,
    )
    single_candidates.sort(
        key=lambda x: (1 if x.get("whale_tier") == "WHALE_HEAVY" else 0, x["has_discrepancy"], x["hit_score"], x["max_edge"]),
        reverse=True,
    )

    selected: List[Dict[str, Any]] = []
    used: Set[str] = set()
    spent_pln = 0

    base_ako_existing = float(state.get("betclic_ako_stake_pln") or 0.0)
    base_single_existing = float(state.get("betclic_single_stake_pln") or 0.0)
    added_singles = 0

    for s in single_candidates:
        if s.get("whale_tier") != "WHALE_HEAVY":
            continue
        if len(selected) >= MAX_COUPONS_PER_SESSION or added_singles >= MAX_SINGLES_PER_SESSION:
            break
        if spent_pln + s["stake_pln"] > stake_cap:
            continue
        if not (s["event_ids"] & used):
            selected.append(s)
            used |= s["event_ids"]
            spent_pln += s["stake_pln"]
            base_single_existing += s["stake_pln"]
            added_singles += 1

    for c in ako_candidates:
        if len(selected) >= MAX_COUPONS_PER_SESSION:
            break
        if spent_pln + c["stake_pln"] > stake_cap:
            continue
        if not (c["event_ids"] & used):
            selected.append(c)
            used |= c["event_ids"]
            spent_pln += c["stake_pln"]

    base_ako = base_ako_existing + sum(c["stake_pln"] for c in selected if c["type"] in ("AKO2", "AKO3"))

    for s in single_candidates:
        if len(selected) >= MAX_COUPONS_PER_SESSION or added_singles >= MAX_SINGLES_PER_SESSION:
            break
        if spent_pln + s["stake_pln"] > stake_cap:
            continue
        proj_total = base_ako + base_single_existing + s["stake_pln"]
        proj_ako_share = (base_ako / proj_total * 100.0) if proj_total > 0 else 100.0
        if proj_ako_share < MIN_AKO_SHARE_PCT:
            continue
        if not (s["event_ids"] & used):
            selected.append(s)
            used |= s["event_ids"]
            spent_pln += s["stake_pln"]
            base_single_existing += s["stake_pln"]
            added_singles += 1

    if len(selected) < MIN_COUPONS_PER_SESSION:
        rem_pool = [p for p in ranked if p["event_id"] not in used and float(p.get("odds") or 0.0) >= LEG_MIN_ODDS]
        for a, b in combinations(rem_pool[:60], 2):
            if len(selected) >= MIN_COUPONS_PER_SESSION:
                break
            ako = round(float(a["odds"]) * float(b["odds"]), 2)
            pair_ids = {a["event_id"], b["event_id"]}
            if len(pair_ids) == 2 and _within_coupon_span([a, b]) and AKO2_MIN_ODDS <= ako <= AKO2_MAX_ODDS and not (pair_ids & used):
                cand = build_coupon(
                    "AKO2",
                    "AKO2 | BETCLIC 0% PODATKU",
                    [a, b],
                    ako,
                    round(mean([float(a["hit_score"]), float(b["hit_score"])]), 1),
                    max(float(a["edge"]), float(b["edge"])),
                    bool(a.get("discrepancy_flag") or b.get("discrepancy_flag")),
                )
                if spent_pln + cand["stake_pln"] <= stake_cap:
                    selected.append(cand)
                    used |= pair_ids
                    spent_pln += cand["stake_pln"]

    if not selected:
        return [], set()

    return selected[:MAX_COUPONS_PER_SESSION], used


def clean_txt(val: Any) -> str:
    return "".join(ch for ch in str(val or "") if ch not in "*_`[")


def format_whale_alert_msg(whale_picks: List[Dict[str, Any]], now_dt: datetime) -> str:
    lines = [
        f"ð¨ *ALARM RYNKOWY / PODEJRZANY RUCH NA GIELDZIE* ð¨",
        f"Czas skanu: `{now_dt.strftime('%d.%m %H:%M')}` | Wykryto grube ruchy pieniedzy / zjazdy kursow â *WARTO WEJSC GRUBIEJ ({MAX_WHALE_UNITS}j = {MAX_WHALE_UNITS * UNIT_PLN} PLN)*:",
        f"--------------------",
    ]
    for idx, p in enumerate(whale_picks[:5], start=1):
        reasons_txt = " | ".join(clean_txt(r) for r in (p.get("anomaly_reasons") or [])) or "Ostry rozjazd sharp/gielda"
        rec_u = MAX_WHALE_UNITS if p.get("whale_tier") == "WHALE_HEAVY" else MAX_UNITS
        rec_pln = rec_u * UNIT_PLN
        lines.append(
            f"*#{idx} [{clean_txt(p['sport_label'])}]* - `{p['commence'].strftime('%d.%m %H:%M')}`\n"
            f"`{clean_txt(p['home'])} vs {clean_txt(p['away'])}`\n"
            f"ð Typ: *{clean_txt(p['selection'])}* @ *{p['odds']:.2f}* (sharp/gielda: `{p['sharp_med']:.2f}`, buk: {clean_txt(p['bookmaker'])})\n"
            f"ð Sygnal: _{reasons_txt}_\n"
            f"ð° Sugerowana stawka: *{rec_u}j ({rec_pln} PLN)* (graj jako SINGLE lub doklej do AKO2 na Betclic 0%)"
        )
    return "\n\n".join(lines)


def format_day_locked_notice(
    start_dt: datetime,
    end_dt: datetime,
    state: Dict[str, Any],
    cap_snapshot: Dict[str, Any],
    instant_drop: bool = False,
) -> str:
    prefix = "INSTANT DROP - " if instant_drop else ""
    ako_share, ako_pln, total_turnover = get_betclic_ako_ratio(state)
    latest_settle: Optional[datetime] = cap_snapshot.get("latest_settle_dt")
    settle_txt = latest_settle.strftime("%d.%m %H:%M") if isinstance(latest_settle, datetime) else "po zakonczeniu otwartych kuponow"
    return (
        f"*{prefix}WALDEK x BENTLEY [10:00 RANO PL â PAUZA / CHRONOLOGIA]*\n"
        f"Otwarte kupony: `{cap_snapshot.get('open_coupons_count', 0)}` | Zamrozone w grze: `{cap_snapshot.get('locked_pln', 0.0):.2f} PLN` | "
        f"Dostepne: `{cap_snapshot.get('available_pln', 0.0):.2f} PLN` (`1j = {UNIT_PLN} PLN`, max `{MAX_UNITS}j = {MAX_UNITS * UNIT_PLN} PLN`)\n"
        f"Rozliczenie otwartych kuponow: okolice `{settle_txt}`\n"
        f"Betclic Bez Podatku: AKO *{ako_share:.1f}%* (`{ako_pln:.0f}/{total_turnover:.0f} PLN`)\n"
        f"Decyzja: *SKIP SESJI DZIENNEJ* â brak wystarczajacej plynnosci / otwarte kupony w toku, nie pompujemy stawek na sile.\n"
        f"Okno skanu: `{start_dt.strftime('%d.%m %H:%M')}` - `{end_dt.strftime('%d.%m %H:%M')}`"
    )


def format_session_msg(
    mode: str,
    start_dt: datetime,
    end_dt: datetime,
    coupons: List[Dict[str, Any]],
    state: Dict[str, Any],
    instant_drop: bool = False,
) -> str:
    slot_map = {
        "day": "10:00 RANO",
        "evening": "19:30 WIECZOR",
        "night": "23:15 NOC (SKLADY/INJURY)",
    }
    slot_label = slot_map.get(mode, mode.upper())
    prefix = "INSTANT DROP - " if instant_drop else ""
    ako_share, ako_pln, total_turnover = get_betclic_ako_ratio(state)
    tax_status = "0% PODATKU AKTYWNE (AKO >= 50%)" if ako_share >= 50.0 else "UWAGA: AKO < 50% (DOGRAJ AKO)"
    won_c = int(state.get("coupons_won") or 0)
    tot_c = int(state.get("coupons_total") or 0)
    wr_txt = f"{won_c}/{tot_c} ({round(won_c / tot_c * 100, 1)}%)" if tot_c > 0 else "0/0 (START)"

    has_any_whale = any(c.get("whale_tier") == "WHALE_HEAVY" for c in coupons)
    whale_banner = f"\nð¥ *WYKRYTO PODEJRZANY RUCH RYNKU / GIELDY â STAWKA WHALE {MAX_WHALE_UNITS}j ({MAX_WHALE_UNITS * UNIT_PLN} PLN)!*" if has_any_whale else ""

    head = (
        f"*{prefix}WALDEK x BENTLEY [{slot_label} PL]*{whale_banner}\n"
        f"Bankroll: `{BANKROLL_START_PLN:.2f} PLN` -> Goal: `{BANKROLL_GOAL_PLN:.0f} PLN` | `1j = {UNIT_PLN} PLN` (Max `{MAX_UNITS}j = {MAX_UNITS * UNIT_PLN} PLN` | Cap `{MAX_SESSION_STAKE_PLN} PLN`)\n"
        f"Betclic Bez Podatku: AKO *{ako_share:.1f}%* (`{ako_pln:.0f}/{total_turnover:.0f} PLN`) | {tax_status}\n"
        f"Skutecznosc kuponow: `{wr_txt}` | Okno: `{start_dt.strftime('%d.%m %H:%M')}` - `{end_dt.strftime('%d.%m %H:%M')}`\n"
        f"--------------------"
    )
    if not coupons:
        return f"{head}\nPASS - brak nowych selekcji w tym oknie czasowym (albo kurs nie jest lepszy niz wczesniejszy typ)."

    ako_cnt = sum(1 for c in coupons if c["type"] in ("AKO2", "AKO3"))
    sng_cnt = len(coupons) - ako_cnt
    parts = [head]

    for idx, c in enumerate(coupons, start=1):
        tag = f"{clean_txt(c['label'])}"
        if c.get("whale_tier") == "WHALE_HEAVY":
            tag = f"ð¥ GRUBY RUCH / WHALE | {tag}"
        elif c.get("has_discrepancy"):
            tag += " | ROZSTAW/GIELDA ALERT"
        lines = [
            f"*KUPON #{idx} [{tag}]* | Kurs: *{c['odds']:.2f}* | "
            f"Stawka: *{c['units']}j ({c['stake_pln']} PLN)* | Do wyjecia (0% pod.): *{c['potential_return']:.2f} PLN*"
        ]
        for leg in c["legs"]:
            w_tier = leg.get("whale_tier")
            flag = " [ð¨ WHALE / STEAM!]" if w_tier == "WHALE_HEAVY" else (" [SPREAD/GIELDA!]" if leg.get("discrepancy_flag") else "")
            leg_block = (
                f"- *{clean_txt(leg['sport_label'])}* - `{leg['commence'].strftime('%d.%m %H:%M')}`{flag}\n"
                f"  `{clean_txt(leg['home'])} vs {clean_txt(leg['away'])}`\n"
                f"  Typ: *{clean_txt(leg['selection'])}* @ *{leg['odds']:.2f}* "
                f"(sr. `{leg['avg_odds']:.2f}`, sharp `{leg.get('sharp_med', leg['avg_odds']):.2f}`, edge `{leg['edge']:.2f}x`, {clean_txt(leg['bookmaker'])})"
            )
            if leg.get("odds_upgrade_note"):
                leg_block += f"\n  Wyjatek kursu: _{clean_txt(leg['odds_upgrade_note'])}_"
            if leg.get("anomaly_reasons"):
                leg_block += f"\n  Rynek/Gielda: _{clean_txt(' | '.join(leg['anomaly_reasons']))}_"
            if leg.get("roster_note"):
                leg_block += f"\n  Kadry: _{clean_txt(leg['roster_note'])}_"
            lines.append(leg_block)
        parts.append("\n".join(lines))

    total_u = sum(c["units"] for c in coupons)
    total_pln = sum(c["stake_pln"] for c in coupons)
    total_ret = round(sum(c["potential_return"] for c in coupons), 2)

    slot_buckets: Dict[str, List[Tuple[int, int, str]]] = {}
    for idx, c in enumerate(coupons, start=1):
        leg_times = [l["commence"] for l in (c.get("legs") or []) if isinstance(l.get("commence"), datetime)]
        earliest = min(leg_times) if leg_times else start_dt
        bucket_key = earliest.strftime("%H:%M")
        slot_buckets.setdefault(bucket_key, []).append((idx, int(c["stake_pln"]), c["type"]))

    plan_items = []
    for hhmm in sorted(slot_buckets.keys()):
        b_list = slot_buckets[hhmm]
        b_pln = sum(x[1] for x in b_list)
        k_labels = ", ".join(f"#{x[0]} ({x[2]} {x[1]} zÅ)" for x in b_list)
        plan_items.append(f"`{hhmm}` -> *{b_pln} PLN* [{k_labels}]")

    parts.append(
        f"--------------------\n"
        f"Paczka: *{len(coupons)}* kuponow (*{ako_cnt}x AKO* + *{sng_cnt}x SINGLE*) | "
        f"Razem do wplaty: *{total_u}j ({total_pln} PLN)* | Potencjalny zwrot: *{total_ret:.2f} PLN*\n"
        f"Harmonogram startu meczow: {' | '.join(plan_items)}"
    )
    return "\n\n".join(parts)


def send_tg(text: str) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        logger.warning("Brak konfiguracji Telegrama")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    for idx in range(0, len(text), 3900):
        chunk = text[idx : idx + 3900]
        try:
            r = requests.post(
                url,
                json={"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "parse_mode": "Markdown", "disable_web_page_preview": True},
                timeout=20,
            )
            if r.status_code != 200:
                r2 = requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "disable_web_page_preview": True}, timeout=20)
                logger.info("Wysylka TG (plain): status=%s", r2.status_code)
            else:
                logger.info("Wysylka TG: status=%s", r.status_code)
        except Exception as exc:
            logger.warning("Blad wysylki na Telegram: %s", exc)


def compute_session_window(mode: str, now_dt: datetime) -> Tuple[datetime, datetime]:
    if mode == "day":
        start_dt = now_dt - timedelta(minutes=10)
        end_dt = now_dt.replace(hour=23, minute=59, second=59, microsecond=0)
        return start_dt, end_dt

    if now_dt.hour < DAY_DROP_HOUR:
        slate_end = now_dt.replace(
            hour=OVERNIGHT_SLATE_CUTOFF_HOUR,
            minute=OVERNIGHT_SLATE_CUTOFF_MINUTE,
            second=0,
            microsecond=0,
        )
        if slate_end <= now_dt:
            slate_end = now_dt.replace(hour=DAY_DROP_HOUR, minute=0, second=0, microsecond=0)
    else:
        next_morning = now_dt + timedelta(days=1)
        slate_end = next_morning.replace(
            hour=OVERNIGHT_SLATE_CUTOFF_HOUR,
            minute=OVERNIGHT_SLATE_CUTOFF_MINUTE,
            second=0,
            microsecond=0,
        )

    start_dt = now_dt - timedelta(minutes=15)
    return start_dt, slate_end


def run_whale_radar() -> None:
    now = datetime.now(TZ)
    state = load_state()
    blocked = load_used_events()
    used_pick_odds = state.get("used_pick_odds") if isinstance(state.get("used_pick_odds"), dict) else {}
    snapshots = state.get("odds_snapshots") if isinstance(state.get("odds_snapshots"), dict) else {}
    already_alerted = set(str(x) for x in (state.get("alerted_whale_keys") or []) if x)

    mode = resolve_mode(now)
    start_dt, end_dt = compute_session_window(mode, now)
    sports = fetch_sports()
    new_whales: List[Dict[str, Any]] = []
    new_keys: List[str] = []

    for sp in sports:
        key = str(sp.get("key") or "").strip()
        if not key:
            continue
        ev_list = fetch_odds(key)
        picks = extract_picks(
            ev_list, key, prettify_sport(sp), start_dt, end_dt, blocked, {}, snapshots, now,
            strict=False, used_pick_odds=used_pick_odds,
        )
        for p in picks:
            if p.get("whale_tier") == "WHALE_HEAVY":
                w_key = f"{p['event_id']}::{p['selection']}"
                if w_key not in already_alerted:
                    already_alerted.add(w_key)
                    new_keys.append(w_key)
                    new_whales.append(p)

    state["odds_snapshots"] = snapshots
    if new_keys:
        prev_alerts = [str(x) for x in (state.get("alerted_whale_keys") or []) if x]
        state["alerted_whale_keys"] = sorted(set(prev_alerts) | set(new_keys))[-800:]
    prune_old_snapshots(state, now)
    write_state_atomic(state)

    if new_whales:
        new_whales.sort(key=lambda x: float(x.get("anomaly_score") or 0.0), reverse=True)
        logger.info("WHALE RADAR: Wykryto %s nowych podejrzanych ruchow rynkowych!", len(new_whales))
        send_tg(format_whale_alert_msg(new_whales, now))
    else:
        logger.info("WHALE RADAR: Brak nowych anomalii WHALE_HEAVY (snapshoty zaktualizowane).")


def run_session(mode: str, instant_drop: bool = False, is_prescan: bool = False) -> None:
    now = datetime.now(TZ)
    sess_key = session_key_for(mode, now)
    state = load_state()
    blocked = load_used_events()
    used_pick_odds = state.get("used_pick_odds") if isinstance(state.get("used_pick_odds"), dict) else {}
    snapshots = state.get("odds_snapshots") if isinstance(state.get("odds_snapshots"), dict) else {}
    start_dt, end_dt = compute_session_window(mode, now)

    cap_snap = get_capital_snapshot(state, now)
    min_required_day_cash = float(MIN_COUPONS_PER_SESSION * UNIT_PLN * 2)

    if mode == "day" and SKIP_DAY_WHEN_LOCKED:
        if cap_snap["open_coupons_count"] > 0 or cap_snap["available_pln"] < min_required_day_cash:
            logger.info(
                "WALDEK pomijam sesje DAY (chronologia): open=%s locked=%.2f available=%.2f (wymagane>=%.2f)",
                cap_snap["open_coupons_count"],
                cap_snap["locked_pln"],
                cap_snap["available_pln"],
                min_required_day_cash,
            )
            if SEND_DAY_SKIP_NOTICE and not is_prescan:
                send_tg(format_day_locked_notice(start_dt, end_dt, state, cap_snap, instant_drop=instant_drop))
            return

    effective_cap_pln = MAX_SESSION_STAKE_PLN
    if cap_snap["open_coupons_count"] > 0 and (mode == "day" or ENFORCE_VIRTUAL_CAP_ON_EVENING_NIGHT):
        effective_cap_pln = int(min(float(MAX_SESSION_STAKE_PLN), cap_snap["available_pln"]))
        if effective_cap_pln < MIN_COUPONS_PER_SESSION * UNIT_PLN:
            logger.info("WALDEK zbyt malo wolnych srodkow (%s PLN) na pelna paczke sesji=%s", effective_cap_pln, mode)
            return

    logger.info(
        "WALDEK start sesji=%s prescan=%s instant=%s okno=%s..%s cap=%s PLN (open=%s, virtual_locked=%.2f)",
        mode, is_prescan, instant_drop, start_dt.strftime("%d.%m %H:%M"), end_dt.strftime("%d.%m %H:%M"),
        effective_cap_pln, cap_snap["open_coupons_count"], cap_snap["locked_pln"],
    )
    sports = fetch_sports()
    all_picks: List[Dict[str, Any]] = []
    cached_odds: Dict[str, List[Dict[str, Any]]] = {}
    cached_injuries: Dict[str, Dict[str, List[str]]] = {}

    for idx, sp in enumerate(sports, start=1):
        key = str(sp.get("key") or "").strip()
        if not key:
            continue
        ev_list = fetch_odds(key)
        cached_odds[key] = ev_list
        out_map = fetch_espn_out_players(key)
        cached_injuries[key] = out_map
        all_picks.extend(
            extract_picks(
                ev_list, key, prettify_sport(sp), start_dt, end_dt, blocked, out_map, snapshots, now,
                strict=True, used_pick_odds=used_pick_odds,
            )
        )
        if idx % 8 == 0 or idx == len(sports):
            logger.info("Postep skanu: %s/%s lig, selekcji=%s", idx, len(sports), len(all_picks))

    if is_prescan:
        state["odds_snapshots"] = snapshots
        already_alerted = set(str(x) for x in (state.get("alerted_whale_keys") or []) if x)
        new_whales = []
        new_keys = []
        for p in all_picks:
            if p.get("whale_tier") == "WHALE_HEAVY":
                wk = f"{p['event_id']}::{p['selection']}"
                if wk not in already_alerted:
                    already_alerted.add(wk)
                    new_keys.append(wk)
                    new_whales.append(p)
        if new_keys:
            prev_alerts = [str(x) for x in (state.get("alerted_whale_keys") or []) if x]
            state["alerted_whale_keys"] = sorted(set(prev_alerts) | set(new_keys))[-800:]
        prune_old_snapshots(state, now)
        write_state_atomic(state)
        logger.info("PRESCAN [%s] zakonczony: zaktualizowano snapshoty, kandydatow=%s, nowe WHALE=%s", mode, len(all_picks), len(new_whales))
        if new_whales:
            new_whales.sort(key=lambda x: float(x.get("anomaly_score") or 0.0), reverse=True)
            send_tg(format_whale_alert_msg(new_whales, now))
        return

    if len(all_picks) < MIN_COUPONS_PER_SESSION * 2:
        seen = {(p["event_id"], p["selection"]) for p in all_picks}
        for sp in sports:
            key = str(sp.get("key") or "").strip()
            if not key:
                continue
            ev_list = cached_odds.get(key)
            if ev_list is None:
                ev_list = fetch_odds(key)
            out_map = cached_injuries.get(key, {})
            for p in extract_picks(
                ev_list, key, prettify_sport(sp), start_dt, end_dt, blocked, out_map, snapshots, now,
                strict=False, used_pick_odds=used_pick_odds,
            ):
                pair = (p["event_id"], p["selection"])
                if pair not in seen:
                    seen.add(pair)
                    all_picks.append(p)

    coupons, used = compose_session_coupons(all_picks, blocked, state, max_stake_pln=effective_cap_pln)
    if len(coupons) < MIN_COUPONS_PER_SESSION and ALLOW_EXTENDED_HORIZON_FALLBACK:
        for span_hours in (24, 48, 72):
            ext_start = now - timedelta(hours=2)
            ext_end = now + timedelta(hours=span_hours)
            extra_picks: List[Dict[str, Any]] = []
            for sp in sports:
                key = str(sp.get("key") or "").strip()
                if not key:
                    continue
                ev_list = cached_odds.get(key) or []
                out_map = cached_injuries.get(key, {})
                extra_picks.extend(
                    extract_picks(
                        ev_list, key, prettify_sport(sp), ext_start, ext_end, blocked, out_map, snapshots, now,
                        strict=True, used_pick_odds=used_pick_odds,
                    )
                )
            if extra_picks:
                merged_map = {(p["event_id"], p["selection"]): p for p in all_picks}
                for p in extra_picks:
                    merged_map.setdefault((p["event_id"], p["selection"]), p)
                coupons_ext, used_ext = compose_session_coupons(list(merged_map.values()), blocked, state, max_stake_pln=effective_cap_pln)
                if len(coupons_ext) > len(coupons):
                    coupons, used = coupons_ext, used_ext
                    start_dt, end_dt = ext_start, ext_end
                if len(coupons) >= MIN_COUPONS_PER_SESSION:
                    break

    session_ako_pln = sum(c["stake_pln"] for c in coupons if c["type"] in ("AKO2", "AKO3"))
    session_single_pln = sum(c["stake_pln"] for c in coupons if c["type"] == "SINGLE")
    whale_alert_keys = [
        f"{leg['event_id']}::{leg['selection']}"
        for c in coupons
        for leg in c.get("legs") or []
        if leg.get("whale_tier") == "WHALE_HEAVY"
    ]

    updated_state = save_session_state(
        sess_key,
        blocked | used if used else blocked,
        session_ako_pln,
        session_single_pln,
        new_coupons=coupons if used else None,
        now_dt=now,
        updated_snapshots=snapshots,
        alerted_whale_keys=whale_alert_keys,
    )

    logger.info("WALDEK wygenerowano kuponow: %s (zrodlowych selekcji: %s)", len(coupons), len(all_picks))
    send_tg(format_session_msg(mode, start_dt, end_dt, coupons, updated_state, instant_drop=instant_drop))


def resolve_mode(now_dt: datetime) -> str:
    minutes_now = now_dt.hour * 60 + now_dt.minute
    day_m = DAY_DROP_HOUR * 60 + DAY_DROP_MINUTE
    eve_m = EVENING_DROP_HOUR * 60 + EVENING_DROP_MINUTE
    night_m = NIGHT_DROP_HOUR * 60 + NIGHT_DROP_MINUTE
    if day_m <= minutes_now < eve_m:
        return "day"
    if eve_m <= minutes_now < night_m:
        return "evening"
    return "night"


def build_schedule_entries() -> List[Tuple[int, int, str, str]]:
    drop_specs = [
        (DAY_DROP_HOUR, DAY_DROP_MINUTE, "day"),
        (EVENING_DROP_HOUR, EVENING_DROP_MINUTE, "evening"),
        (NIGHT_DROP_HOUR, NIGHT_DROP_MINUTE, "night"),
    ]
    entries: List[Tuple[int, int, str, str]] = []
    for h, m, mode in drop_specs:
        drop_dt = datetime(2026, 1, 1, h, m)
        pre_dt = drop_dt - timedelta(minutes=PRE_SCAN_LEAD_MINUTES)
        entries.append((pre_dt.hour, pre_dt.minute, mode, "prescan"))
        entries.append((h, m, mode, "drop"))
    return entries


def check_and_run_due_slots(now: datetime, schedule_entries: List[Tuple[int, int, str, str]], fired: Set[str]) -> bool:
    ran_any = False
    today_str = now.date().isoformat()
    for sh, sm, mode, action in schedule_entries:
        slot_token = f"{today_str}_{mode}_{action}_{sh:02d}:{sm:02d}"
        if slot_token in fired:
            continue
        target_dt = now.replace(hour=sh, minute=sm, second=0, microsecond=0)
        diff_sec = (now - target_dt).total_seconds()
        if 0 <= diff_sec <= SCHEDULE_GRACE_MINUTES * 60:
            fired.add(slot_token)
            record_fired_slot(slot_token)
            logger.info("Harmonogram -> %s dla sesji=%s (plan %02d:%02d, opozn=%.0fs)", action, mode, sh, sm, diff_sec)
            run_session(mode, instant_drop=False, is_prescan=(action == "prescan"))
            ran_any = True
    return ran_any


def main() -> None:
    logger.info(
        "Start WALDEK ENGINE v28 [MAX 3j/75 PLN + ODDS UPGRADE + INSTANT DROP] (%s) | Bankroll %.2f -> %.0f PLN | Max: %dj (%d PLN)",
        TZ, BANKROLL_START_PLN, BANKROLL_GOAL_PLN, MAX_UNITS, MAX_UNITS * UNIT_PLN,
    )
    schedule_entries = build_schedule_entries()
    fired: Set[str] = get_fired_slots()
    last_radar_run = datetime.now(TZ)

    now_boot = datetime.now(TZ)
    boot_ran_scheduled = check_and_run_due_slots(now_boot, schedule_entries, fired)

    if START_NOW and not boot_ran_scheduled:
        try:
            initial_mode = resolve_mode(now_boot)
            run_session(initial_mode, instant_drop=True, is_prescan=False)
            last_radar_run = datetime.now(TZ)
        except Exception as exc:
            logger.exception("Blad natychmiastowego dropu na start: %s", exc)

    last_day = now_boot.date()

    while True:
        try:
            now = datetime.now(TZ)
            if now.date() != last_day:
                last_day = now.date()
                fired = {s for s in get_fired_slots() if s.startswith(now.date().isoformat())}

            scheduled_ran = check_and_run_due_slots(now, schedule_entries, fired)
            if scheduled_ran:
                last_radar_run = datetime.now(TZ)

            if (
                not scheduled_ran
                and ENABLE_WHALE_RADAR_LOOP
                and WHALE_RADAR_INTERVAL_MIN > 0
                and (now - last_radar_run).total_seconds() >= WHALE_RADAR_INTERVAL_MIN * 60
            ):
                last_radar_run = now
                logger.info("Uruchamiam WHALE RADAR (skan anomalii rynkowych / zjazdow kursow)...")
                run_whale_radar()

        except Exception as exc:
            logger.exception("Blad w petli harmonogramu: %s", exc)
        pytime.sleep(15)


if __name__ == "__main__":
    main()
