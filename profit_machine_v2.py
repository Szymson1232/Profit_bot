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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("BETCLIC_PRO_ENGINE")

DEFAULT_API_KEY = "ed94037f04a7311a57319cf74b9a83bf"
DEFAULT_TG_TOKEN = "9258087483:AAG8GBtZ4DSm2f-xtxGCvdNvhBxm1OrYbGo"
DEFAULT_TG_CHAT = "-1004306783026"

ODDS_API_KEY = os.getenv("ODDS_API_KEY", DEFAULT_API_KEY).strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", DEFAULT_TG_TOKEN).strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", DEFAULT_TG_CHAT).strip()

TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Warsaw"))
START_NOW = os.getenv("START_NOW", "true").strip().lower() in ("1", "true", "yes", "on")

DAY_DROP_HOUR = int(os.getenv("DAY_DROP_HOUR", "7"))
DAY_DROP_MINUTE = int(os.getenv("DAY_DROP_MINUTE", "0"))
NIGHT_DROP_HOUR = int(os.getenv("NIGHT_DROP_HOUR", "20"))
NIGHT_DROP_MINUTE = int(os.getenv("NIGHT_DROP_MINUTE", "0"))

STATE_FILE = os.getenv("SESSION_STATE_FILE", "betclic_session_events.json").strip()
UNIT_PLN = int(os.getenv("UNIT_PLN", "25"))

MIN_COUPONS_PER_SESSION = 3
MAX_COUPONS_PER_SESSION = 10
MAX_SINGLES_PER_SESSION = 1

LEG_MIN_ODDS = 1.20
LEG_MAX_ODDS = 2.45
BASE_URL = "https://api.the-odds-api.com/v4"

CORE_SPORT_HINTS = (
    "basketball_ncaab",
    "americanfootball_ncaaf",
    "americanfootball_nfl",
    "basketball_nba",
    "icehockey_nhl",
)

EXCLUDED_SPORT_PREFIXES = (
    "soccer",
    "horse_racing",
    "greyhound_racing",
)


def is_allowed_sport(sport: Dict[str, Any]) -> bool:
    key = str(sport.get("key") or "").strip().lower()
    if not key:
        return False
    if sport.get("active") is False:
        return False
    return not key.startswith(EXCLUDED_SPORT_PREFIXES)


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
        with open(STATE_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            same_sess = data.get("session") == sess_key
            raw_ids = data.get("used_ids")
            if same_sess and isinstance(raw_ids, list):
                return {str(item) for item in raw_ids if item}
    except Exception as exc:
        log.warning("Blad odczytu stanu: %s", exc)
    return set()


def save_used_events(sess_key: str, used_ids: Set[str]) -> None:
    try:
        folder = os.path.dirname(STATE_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp_path = STATE_FILE + ".tmp"
        payload = {
            "session": sess_key,
            "used_ids": sorted(used_ids),
        }
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, STATE_FILE)
    except Exception as exc:
        log.warning("Blad zapisu stanu: %s", exc)


def parse_dt(raw: Any) -> Optional[datetime]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        clean_iso = raw.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean_iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(TZ)
    except Exception:
        return None


def session_window(mode: str, now_dt: datetime) -> Tuple[datetime, datetime]:
    start_dt = now_dt - timedelta(minutes=15)
    today_20 = now_dt.replace(
        hour=NIGHT_DROP_HOUR,
        minute=NIGHT_DROP_MINUTE,
        second=0,
        microsecond=0,
    )
    if mode == "day":
        if now_dt < today_20:
            end_dt = today_20
        else:
            end_dt = today_20 + timedelta(days=1)
        return start_dt, end_dt

    if now_dt < today_20:
        end_dt = today_20
    else:
        noon_dt = now_dt.replace(hour=12, minute=0, second=0, microsecond=0)
        end_dt = noon_dt + timedelta(days=1)
    return start_dt, end_dt


def fetch_json(path: str, params: Dict[str, Any]) -> Any:
    try:
        url = f"{BASE_URL}{path}"
        resp = requests.get(url, params=params, timeout=25)
        if resp.status_code != 200:
            log.warning("API %s zwrocilo status %s", path, resp.status_code)
            return None
        return resp.json()
    except Exception as exc:
        log.warning("Blad zadania %s: %s", path, exc)
        return None


def sport_priority_bonus(sport_key: str) -> float:
    low = sport_key.lower()
    if any(low.startswith(prefix) for prefix in CORE_SPORT_HINTS):
        return 10.0
    return 4.0


def score_leg(best_odds: float, all_odds: List[float], sport_key: str) -> Dict[str, float]:
    avg_odds = mean(all_odds) if all_odds else best_odds
    if len(all_odds) >= 3:
        ref = median(sorted(all_odds)[:-1])
    elif len(all_odds) == 2:
        ref = sorted(all_odds)[0]
    else:
        ref = best_odds

    edge = (best_odds / ref) if ref > 0 else 1.0
    if len(all_odds) >= 2 and min(all_odds) > 0:
        spread = max(all_odds) / min(all_odds)
    else:
        spread = 1.0

    prob = (1.0 / best_odds) if best_odds > 0 else 0.0
    if best_odds <= 1.75:
        fav_bonus = 12.0
    elif best_odds <= 2.05:
        fav_bonus = 6.0
    else:
        fav_bonus = 0.0

    shot_bonus = 10.0 if (best_odds >= 2.20 and edge >= 1.05) else 0.0
    penalty = max(0.0, spread - 1.25) * 12.0

    raw_score = (
        (prob * 105.0)
        + (min(edge, 1.35) * 24.0)
        + sport_priority_bonus(sport_key)
        + fav_bonus
        + shot_bonus
        - penalty
    )
    return {
        "score": round(raw_score, 2),
        "edge": round(edge, 3),
        "avg": round(avg_odds, 2),
        "spread": round(spread, 2),
    }


def extract_picks_from_events(
    events: List[Dict[str, Any]],
    sport_key: str,
    sport_label: str,
    start_dt: datetime,
    end_dt: datetime,
    blocked: Set[str],
    strict: bool,
) -> List[Dict[str, Any]]:
    picks: List[Dict[str, Any]] = []
    max_allowed = LEG_MAX_ODDS if strict else 3.60

    for ev in events:
        if not isinstance(ev, dict):
            continue
        eid = str(ev.get("id") or "").strip()
        if not eid or eid in blocked:
            continue
        dt = parse_dt(ev.get("commence_time"))
        if dt is None or not (start_dt <= dt <= end_dt):
            continue
        home = str(ev.get("home_team") or "").strip()
        away = str(ev.get("away_team") or "").strip()
        if not home or not away:
            continue

        sides: Dict[str, List[Tuple[float, str]]] = {home: [], away: []}
        for bm in ev.get("bookmakers") or []:
            if not isinstance(bm, dict):
                continue
            bname = str(bm.get("title") or "Bookmaker")
            for mkt in bm.get("markets") or []:
                if not isinstance(mkt, dict) or mkt.get("key") != "h2h":
                    continue
                for out in mkt.get("outcomes") or []:
                    if not isinstance(out, dict):
                        continue
                    name = out.get("name")
                    price = out.get("price")
                    is_num = isinstance(price, (int, float)) and not isinstance(price, bool)
                    if name in sides and is_num:
                        val = float(price)
                        if LEG_MIN_ODDS <= val <= max_allowed:
                            sides[name].append((val, bname))

        for sel, entries in sides.items():
            if not entries:
                continue
            if strict and len(entries) < 2:
                continue
            best_p, best_bm = max(entries, key=lambda item: item[0])
            if best_p < LEG_MIN_ODDS:
                continue
            metrics = score_leg(best_p, [item[0] for item in entries], sport_key)
            if strict and metrics["spread"] > 1.65:
                continue
            picks.append({
                "event_id": eid,
                "sport_key": sport_key,
                "sport_label": sport_label,
                "home": home,
                "away": away,
                "selection": sel,
                "odds": round(best_p, 2),
                "avg_odds": metrics["avg"],
                "edge": metrics["edge"],
                "spread": metrics["spread"],
                "bookmaker": best_bm,
                "commence": dt,
                "score": metrics["score"],
            })

    return picks


def synergy_score(legs: List[Dict[str, Any]]) -> float:
    base = mean([leg["score"] for leg in legs])
    distinct_sports = len({leg["sport_key"] for leg in legs})
    diversity_bonus = (distinct_sports - 1) * 3.0
    return round(base + diversity_bonus, 2)


def calc_units(ctype: str, odds: float, score: float, edge: float, spread: float) -> int:
    if spread > 1.80:
        return 1
    if ctype == "AKO2":
        if odds <= 2.95 and score >= 68.0:
            return 4
        if odds <= 3.90 and score >= 62.0:
            return 3
        return 2 if score >= 54.0 else 1
    if ctype == "AKO3":
        if odds <= 4.20 and score >= 65.0:
            return 4
        if odds <= 5.50 and score >= 59.0:
            return 3
        return 2 if score >= 52.0 else 1
    if edge >= 1.10 and score >= 64.0:
        return 4
    if edge >= 1.06 and score >= 58.0:
        return 3
    return 2 if edge >= 1.04 else 1


def make_coupon(
    ctype: str,
    label: str,
    legs: List[Dict[str, Any]],
    odds: float,
    score: float,
    edge: float,
    spread: float,
) -> Dict[str, Any]:
    units = calc_units(ctype, odds, score, edge, spread)
    stake = units * UNIT_PLN
    return {
        "type": ctype,
        "label": label,
        "legs": legs,
        "odds": odds,
        "units": units,
        "stake_pln": stake,
        "potential_return": round(stake * odds, 2),
        "score": score,
        "edge": edge,
        "event_ids": {leg["event_id"] for leg in legs},
    }


def build_session_pack(picks: List[Dict[str, Any]], blocked: Set[str]) -> Tuple[List[Dict[str, Any]], Set[str]]:
    eligible = [p for p in picks if p["odds"] >= LEG_MIN_ODDS]
    best_per_event: Dict[str, Dict[str, Any]] = {}
    for p in sorted(eligible, key=lambda item: item["score"], reverse=True):
        eid = p["event_id"]
        if eid not in blocked and eid not in best_per_event:
            best_per_event[eid] = p

    ranked = sorted(best_per_event.values(), key=lambda item: item["score"], reverse=True)
    ako_candidates: List[Dict[str, Any]] = []
    single_candidates: List[Dict[str, Any]] = []

    pool = [p for p in ranked if LEG_MIN_ODDS <= p["odds"] <= LEG_MAX_ODDS]
    for a, b in combinations(pool[:42], 2):
        ako = round(a["odds"] * b["odds"], 2)
        if 1.50 <= ako <= 6.00:
            c_score = synergy_score([a, b])
            c_edge = max(a["edge"], b["edge"])
            c_spread = max(a["spread"], b["spread"])
            ako_candidates.append(
                make_coupon("AKO2", "AKO2", [a, b], ako, c_score, c_edge, c_spread)
            )

    for a, b, c in combinations(pool[:34], 3):
        ako = round(a["odds"] * b["odds"] * c["odds"], 2)
        if 1.95 <= ako <= 10.50:
            c_score = synergy_score([a, b, c])
            c_edge = max(a["edge"], b["edge"], c["edge"])
            c_spread = max(a["spread"], b["spread"], c["spread"])
            ako_candidates.append(
                make_coupon("AKO3", "AKO3", [a, b, c], ako, c_score, c_edge, c_spread)
            )

    for p in ranked:
        if 1.65 <= p["odds"] <= 3.60 and p["edge"] >= 1.04 and p["score"] >= 55.0:
            single_candidates.append(
                make_coupon(
                    "SINGLE",
                    "SINGIEL (BEZ PODATKU)",
                    [p],
                    p["odds"],
                    p["score"],
                    p["edge"],
                    p["spread"],
                )
            )

    ako_candidates.sort(key=lambda item: (item["score"], -item["odds"]), reverse=True)
    single_candidates.sort(key=lambda item: (item["score"], item["edge"]), reverse=True)

    selected: List[Dict[str, Any]] = []
    used: Set[str] = set()

    for c in ako_candidates:
        if len(selected) >= MAX_COUPONS_PER_SESSION:
            break
        if not (c["event_ids"] & blocked) and not (c["event_ids"] & used):
            selected.append(c)
            used |= c["event_ids"]

    singles_added = 0
    for s in single_candidates:
        if len(selected) >= MAX_COUPONS_PER_SESSION or singles_added >= MAX_SINGLES_PER_SESSION:
            break
        if not (s["
