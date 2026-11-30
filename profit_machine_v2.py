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

DEFAULT_API_KEY = "2081d60fe601ccfb402ae3f893c006a9"
DEFAULT_TG_TOKEN = "9258087483:AAG8GBtZ4DSm2f-xtxGCvdNvhBxm1OrYbGo"
DEFAULT_TG_CHAT = "-1004306783026"

ODDS_API_KEY = os.getenv("ODDS_API_KEY", DEFAULT_API_KEY).strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", DEFAULT_TG_TOKEN).strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", DEFAULT_TG_CHAT).strip()

TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Warsaw"))
START_NOW = os.getenv("START_NOW", "true").strip().lower() in ("1", "true", "yes", "on")
SEND_PASS_MESSAGES = os.getenv("SEND_PASS_MESSAGES", "false").strip().lower() in ("1", "true", "yes", "on")

DAY_DROP_HOUR = int(os.getenv("DAY_DROP_HOUR", "7"))
DAY_DROP_MINUTE = int(os.getenv("DAY_DROP_MINUTE", "0"))
NIGHT_DROP_HOUR = int(os.getenv("NIGHT_DROP_HOUR", "20"))
NIGHT_DROP_MINUTE = int(os.getenv("NIGHT_DROP_MINUTE", "0"))

# Domyslnie scisle okno od 04:30 do 20:00 w dniu 30/11/2026 (Europe/Warsaw).
# Mozna nadpisac zmiennymi srodowiskowymi WINDOW_START_ISO / WINDOW_END_ISO.
DEFAULT_WINDOW_START = "2026-11-30T04:30:00+01:00"
DEFAULT_WINDOW_END = "2026-11-30T20:00:00+01:00"
STRICT_FIXED_WINDOW = os.getenv("STRICT_FIXED_WINDOW", "true").strip().lower() in ("1", "true", "yes", "on")

STATE_FILE = os.getenv("SESSION_STATE_FILE", "betclic_session_events.json").strip()
UNIT_PLN = int(os.getenv("UNIT_PLN", "25"))

MIN_COUPONS_PER_SESSION = int(os.getenv("MIN_COUPONS_PER_SESSION", "1"))
MAX_COUPONS_PER_SESSION = int(os.getenv("MAX_COUPONS_PER_SESSION", "4"))
MAX_AKO3_PER_SESSION = int(os.getenv("MAX_AKO3_PER_SESSION", "1"))
MAX_SINGLES_PER_SESSION = int(os.getenv("MAX_SINGLES_PER_SESSION", "1"))

LEG_MIN_ODDS = float(os.getenv("LEG_MIN_ODDS", "1.20"))
LEG_MAX_ODDS = float(os.getenv("LEG_MAX_ODDS", "2.35"))

AKO2_MIN_ODDS = float(os.getenv("AKO2_MIN_ODDS", "1.50"))
AKO2_MAX_ODDS = float(os.getenv("AKO2_MAX_ODDS", "5.20"))
AKO3_MIN_ODDS = float(os.getenv("AKO3_MIN_ODDS", "2.00"))
AKO3_MAX_ODDS = float(os.getenv("AKO3_MAX_ODDS", "8.50"))

SINGLE_MIN_ODDS = float(os.getenv("SINGLE_MIN_ODDS", "1.60"))
SINGLE_MAX_ODDS = float(os.getenv("SINGLE_MAX_ODDS", "3.20"))
SINGLE_MIN_EDGE = float(os.getenv("SINGLE_MIN_EDGE", "1.04"))
SINGLE_MIN_HIT_SCORE = float(os.getenv("SINGLE_MIN_HIT_SCORE", "55.0"))

MAX_SUSPICIOUS_SPREAD = float(os.getenv("MAX_SUSPICIOUS_SPREAD", "1.75"))
API_REGIONS = os.getenv("API_REGIONS", "eu,uk,us").strip()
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
    "politics",
)

EXCLUDED_SPORT_SUFFIXES = (
    "_winner",
    "_championship_winner",
    "_tournament_winner",
)

EXCLUDED_SPORT_SUBSTRINGS = (
    "_championship_",
    "super_bowl",
    "presidential_election",
    "outright",
    "futures",
)

ALLOWED_SPORT_GROUPS = (
    "basketball",
    "american football",
    "ice hockey",
    "tennis",
    "mma",
    "boxing",
    "esports",
    "volleyball",
    "handball",
    "rugby",
    "baseball",
    "table tennis",
    "darts",
)

# Ile maksymalnie dyscyplin skanowac w jednej sesji, zeby nie przepalac limitu API na martwe/futures rynki
MAX_SPORTS_TO_SCAN = int(os.getenv("MAX_SPORTS_TO_SCAN", "12"))


def is_allowed_sport(sport: Dict[str, Any]) -> bool:
    key = str(sport.get("key") or "").strip().lower()
    group = str(sport.get("group") or "").strip().lower()
    if not key:
        return False
    if sport.get("active") is False:
        return False
    if sport.get("has_outrights") is True:
        return False
    if key.startswith(EXCLUDED_SPORT_PREFIXES):
        return False
    if any(key.endswith(suf) for suf in EXCLUDED_SPORT_SUFFIXES):
        return False
    if any(sub in key for sub in EXCLUDED_SPORT_SUBSTRINGS):
        return False
    if group and not any(g in group for g in ALLOWED_SPORT_GROUPS):
        return False
    return True


def sport_scan_rank(sport: Dict[str, Any]) -> Tuple[int, str]:
    key = str(sport.get("key") or "").strip().lower()
    for idx, prefix in enumerate(CORE_SPORT_HINTS):
        if key.startswith(prefix):
            return (idx, key)
    if any(tag in key for tag in ("nba", "nhl", "nfl", "ncaab", "ncaaf", "euroleague", "tennis", "ufc", "mma", "hockey", "basketball")):
        return (10, key)
    return (20, key)


def prettify_sport(sport: Dict[str, Any]) -> str:
    title = str(sport.get("title") or "").strip()
    group = str(sport.get("group") or "").strip()
    if title and group and group.lower() not in title.lower():
        return f"{group} - {title}"
    return title or str(sport.get("key") or "Sport").replace("_", " ").title()


def session_key_for(mode: str, start_dt: datetime, end_dt: datetime) -> str:
    return f"{start_dt.strftime('%Y%m%d_%H%M')}_{end_dt.strftime('%Y%m%d_%H%M')}_{mode}"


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
    env_start = parse_dt(os.getenv("WINDOW_START_ISO", ""))
    env_end = parse_dt(os.getenv("WINDOW_END_ISO", ""))
    if env_start is not None and env_end is not None and env_end > env_start:
        return env_start, env_end

    fixed_start = parse_dt(DEFAULT_WINDOW_START)
    fixed_end = parse_dt(DEFAULT_WINDOW_END)
    if STRICT_FIXED_WINDOW and fixed_start is not None and fixed_end is not None:
        if now_dt <= fixed_end + timedelta(hours=4):
            effective_start = max(fixed_start, now_dt - timedelta(minutes=15))
            if effective_start < fixed_end:
                return effective_start, fixed_end
            return fixed_start, fixed_end

    start_dt = now_dt - timedelta(minutes=15)
    today_20 = now_dt.replace(
        hour=NIGHT_DROP_HOUR,
        minute=NIGHT_DROP_MINUTE,
        second=0,
        microsecond=0,
    )
    if mode == "day":
        end_dt = today_20 if now_dt < today_20 else (today_20 + timedelta(days=1))
        return start_dt, end_dt

    if now_dt < today_20:
        end_dt = today_20
    else:
        noon_next = now_dt.replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=1)
        end_dt = noon_next
    return start_dt, end_dt


def fetch_json(path: str, params: Dict[str, Any]) -> Any:
    for attempt in range(3):
        try:
            url = f"{BASE_URL}{path}"
            resp = requests.get(url, params=params, timeout=25)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                pytime.sleep(1.5 * (attempt + 1))
                continue
            log.warning("API %s zwrocilo status %s", path, resp.status_code)
            return None
        except Exception as exc:
            if attempt < 2:
                pytime.sleep(1.0 * (attempt + 1))
                continue
            log.warning("Blad zadania %s: %s", path, exc)
            return None
    return None


def sport_priority_bonus(sport_key: str) -> float:
    low = sport_key.lower()
    if any(low.startswith(prefix) for prefix in CORE_SPORT_HINTS):
        return 11.0
    return 4.5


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
        fav_bonus = 14.0
    elif best_odds <= 2.05:
        fav_bonus = 8.0
    else:
        fav_bonus = 1.0

    shot_bonus = 10.0 if (best_odds >= 2.20 and edge >= 1.05) else 0.0
    penalty = max(0.0, spread - 1.25) * 10.0

    raw_score = (
        (prob * 112.0)
        + (min(edge, 1.35) * 25.0)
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
    max_allowed = LEG_MAX_ODDS if strict else SINGLE_MAX_ODDS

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
            if strict and metrics["spread"] > MAX_SUSPICIOUS_SPREAD:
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
    diversity_bonus = (distinct_sports - 1) * 3.5
    return round(base + diversity_bonus, 2)


def calc_units(ctype: str, odds: float, score: float, edge: float, spread: float) -> int:
    if spread > 1.90:
        return 1
    if ctype == "AKO2":
        if odds <= 3.30 and score >= 63.0:
            return 4
        if odds <= 4.50 and score >= 57.0:
            return 3
        return 2 if score >= 50.0 else 1
    if ctype == "AKO3":
        if odds <= 4.80 and score >= 61.0:
            return 4
        if odds <= 6.50 and score >= 55.0:
            return 3
        return 2 if score >= 48.0 else 1
    if edge >= 1.08 and score >= 60.0:
        return 4
    if edge >= 1.04 and score >= 54.0:
        return 3
    return 2 if edge >= SINGLE_MIN_EDGE else 1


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
    for a, b in combinations(pool[:44], 2):
        ako = round(a["odds"] * b["odds"], 2)
        if AKO2_MIN_ODDS <= ako <= AKO2_MAX_ODDS:
            c_score = synergy_score([a, b])
            c_edge = max(a["edge"], b["edge"])
            c_spread = max(a["spread"], b["spread"])
            ako_candidates.append(
                make_coupon("AKO2", "AKO2", [a, b], ako, c_score, c_edge, c_spread)
            )

    for a, b, c in combinations(pool[:36], 3):
        ako = round(a["odds"] * b["odds"] * c["odds"], 2)
        if AKO3_MIN_ODDS <= ako <= AKO3_MAX_ODDS:
            c_score = synergy_score([a, b, c])
            c_edge = max(a["edge"], b["edge"], c["edge"])
            c_spread = max(a["spread"], b["spread"], c["spread"])
            ako_candidates.append(
                make_coupon("AKO3", "AKO3", [a, b, c], ako, c_score, c_edge, c_spread)
            )

    for p in ranked:
        if SINGLE_MIN_ODDS <= p["odds"] <= SINGLE_MAX_ODDS:
            if p["edge"] >= SINGLE_MIN_EDGE and p["score"] >= SINGLE_MIN_HIT_SCORE:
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
    ako2_added = 0
    ako3_added = 0
    singles_added = 0

    ako2_list = [c for c in ako_candidates if c["type"] == "AKO2"]
    ako3_list = [c for c in ako_candidates if c["type"] == "AKO3"]

    for c in ako2_list:
        if len(selected) >= MAX_COUPONS_PER_SESSION or ako2_added >= 2:
            break
        if c["score"] < 52.0:
            continue
        if not (c["event_ids"] & blocked) and not (c["event_ids"] & used):
            selected.append(c)
            used |= c["event_ids"]
            ako2_added += 1

    for c in ako3_list:
        if len(selected) >= MAX_COUPONS_PER_SESSION or ako3_added >= MAX_AKO3_PER_SESSION:
            break
        if c["score"] < 54.0:
            continue
        if not (c["event_ids"] & blocked) and not (c["event_ids"] & used):
            selected.append(c)
            used |= c["event_ids"]
            ako3_added += 1

    for s in single_candidates:
        if len(selected) >= MAX_COUPONS_PER_SESSION or singles_added >= MAX_SINGLES_PER_SESSION:
            break
        if not (s["event_ids"] & blocked) and not (s["event_ids"] & used):
            selected.append(s)
            used |= s["event_ids"]
            singles_added += 1

    # Jesli nie zebrano nic powyzej wysokiego progu, bierzemy max 1 najlepszy AKO2 albo singiel 1.20+
    if not selected:
        for c in ako2_list:
            if not (c["event_ids"] & blocked) and not (c["event_ids"] & used):
                selected.append(c)
                used |= c["event_ids"]
                break

    if not selected:
        rem = [
            p for p in ranked
            if p["event_id"] not in blocked
            and p["event_id"] not in used
            and p["odds"] >= LEG_MIN_ODDS
        ]
        if len(rem) >= 2:
            a, b = rem[0], rem[1]
            ako = round(a["odds"] * b["odds"], 2)
            c_score = synergy_score([a, b])
            c_edge = max(a["edge"], b["edge"])
            c_spread = max(a["spread"], b["spread"])
            selected.append(make_coupon("AKO2", "AKO2", [a, b], ako, c_score, c_edge, c_spread))
            used |= {a["event_id"], b["event_id"]}
        elif len(rem) == 1:
            p = rem[0]
            selected.append(make_coupon("SINGLE", "SINGIEL (BEZ PODATKU)", [p], p["odds"], p["score"], p["edge"], p["spread"]))
            used.add(p["event_id"])

    if not selected:
        return [], set()

    return selected[:MAX_COUPONS_PER_SESSION], used


def sanitize_tg(val: Any) -> str:
    return "".join(ch for ch in str(val or "") if ch not in "*_`[")


def format_session_msg(
    mode: str,
    start_dt: datetime,
    end_dt: datetime,
    coupons: List[Dict[str, Any]],
) -> str:
    tag = "SESJA DZIEN (07:00 PL)" if mode == "day" else "SESJA NOC (20:00 PL)"
    dt_from = start_dt.strftime("%d.%m %H:%M")
    dt_to = end_dt.strftime("%d.%m %H:%M")
    head = (
        f"*{tag} - BETCLIC PRO AKO (NO SOCCER)*\n"
        f"Okno: `{dt_from}` - `{dt_to}` | Min `1.20+` | `1j = {UNIT_PLN} PLN` (`1j-4j`)\n"
        f"--------------------"
    )
    if not coupons:
        return (
            f"{head}\n"
            f"PASS - brak jakosciowych selekcji `1.20+` "
            f"w oknie `{dt_from}` - `{dt_to}`."
        )

    ako_count = sum(1 for c in coupons if c["type"] != "SINGLE")
    sng_count = len(coupons) - ako_count
    blocks = [head]

    for idx, c in enumerate(coupons, start=1):
        lbl = sanitize_tg(c["label"])
        lines = [
            f"*#{idx} [{lbl}]* @ *{c['odds']:.2f}* | "
            f"Stawka: *{c['units']}j ({c['stake_pln']} PLN)* -> *{c['potential_return']:.2f} PLN*"
        ]
        for leg in c["legs"]:
            s_lbl = sanitize_tg(leg["sport_label"])
            s_dt = leg["commence"].strftime("%d.%m %H:%M")
            s_h = sanitize_tg(leg["home"])
            s_a = sanitize_tg(leg["away"])
            s_sel = sanitize_tg(leg["selection"])
            s_bk = sanitize_tg(leg["bookmaker"])
            lines.append(
                f"- *{s_lbl}* `{s_dt}`\n"
                f"  `{s_h} vs {s_a}`\n"
                f"  Typ: *{s_sel}* @ *{leg['odds']:.2f}* "
                f"(sr. `{leg['avg_odds']:.2f}`, {s_bk})"
            )
        blocks.append("\n".join(lines))

    total_u = sum(c["units"] for c in coupons)
    total_pln = sum(c["stake_pln"] for c in coupons)
    blocks.append(
        f"--------------------\n"
        f"Kuponow: *{len(coupons)}* (*{ako_count}x AKO* + *{sng_count}x SINGIEL*) | "
        f"Suma: *{total_u}j ({total_pln} PLN)*"
    )
    return "\n\n".join(blocks)


def send_tg_message(text: str) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    for start in range(0, len(text), 3900):
        chunk = text[start : start + 3900]
        try:
            res = requests.post(
                url,
                json={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "text": chunk,
                    "parse_mode": "Markdown",
                    "disable_web_page_preview": True,
                },
                timeout=25,
            )
            if res.status_code != 200:
                requests.post(
                    url,
                    json={
                        "chat_id": TELEGRAM_CHAT_ID,
                        "text": chunk,
                        "disable_web_page_preview": True,
                    },
                    timeout=25,
                )
        except Exception as exc:
            log.warning("Blad wysylki na Telegram: %s", exc)


def run_session(mode: str) -> None:
    now = datetime.now(TZ)
    start_dt, end_dt = session_window(mode, now)
    skey = session_key_for(mode, start_dt, end_dt)
    blocked = load_used_events(skey)

    log.info(
        "Sesja=%s okno=%s..%s min_leg=%.2f",
        mode,
        start_dt.strftime("%d.%m %H:%M"),
        end_dt.strftime("%d.%m %H:%M"),
        LEG_MIN_ODDS,
    )

    raw_sports = fetch_json("/sports", {"apiKey": ODDS_API_KEY, "all": "false"})
    if isinstance(raw_sports, list):
        allowed_sports = [s for s in raw_sports if isinstance(s, dict) and is_allowed_sport(s)]
        sports = sorted(allowed_sports, key=sport_scan_rank)[:MAX_SPORTS_TO_SCAN]
    else:
        sports = []

    log.info("Wybrano %d dyscyplin do skanu (limit=%d)", len(sports), MAX_SPORTS_TO_SCAN)
    commence_to_iso = end_dt.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")

    strict_picks: List[Dict[str, Any]] = []
    relaxed_picks: List[Dict[str, Any]] = []

    for sp in sports:
        skey_api = str(sp.get("key") or "").strip()
        if not skey_api:
            continue
        evs = fetch_json(
            f"/sports/{skey_api}/odds",
            {
                "apiKey": ODDS_API_KEY,
                "regions": API_REGIONS,
                "markets": "h2h",
                "oddsFormat": "decimal",
                "commenceTo": commence_to_iso,
            },
        )
        if isinstance(evs, list):
            label = prettify_sport(sp)
            strict_picks.extend(
                extract_picks_from_events(evs, skey_api, label, start_dt, end_dt, blocked, strict=True)
            )
            relaxed_picks.extend(
                extract_picks_from_events(evs, skey_api, label, start_dt, end_dt, blocked, strict=False)
            )

    picks = list(strict_picks)
    if len(picks) < MIN_COUPONS_PER_SESSION * 3:
        seen = {(p["event_id"], p["selection"]) for p in picks}
        for p in relaxed_picks:
            pair = (p["event_id"], p["selection"])
            if pair not in seen:
                seen.add(pair)
                picks.append(p)

    coupons, used = build_session_pack(picks, blocked)
    if coupons or SEND_PASS_MESSAGES:
        send_tg_message(format_session_msg(mode, start_dt, end_dt, coupons))
    else:
        log.info("Brak kuponow w oknie %s..%s - pomijam wysylke PASS.", start_dt.strftime("%d.%m %H:%M"), end_dt.strftime("%d.%m %H:%M"))
    if used:
        save_used_events(skey, blocked | used)


def current_mode(now_dt: datetime) -> str:
    return "day" if DAY_DROP_HOUR <= now_dt.hour < NIGHT_DROP_HOUR else "night"


def main() -> None:
    log.info("Start BETCLIC_PRO_ENGINE (%s)", TZ)
    if START_NOW:
        try:
            run_session(current_mode(datetime.now(TZ)))
        except Exception as exc:
            log.exception("Blad przy starcie: %s", exc)

    schedule_slots = {
        (DAY_DROP_HOUR, DAY_DROP_MINUTE): "day",
        (NIGHT_DROP_HOUR, NIGHT_DROP_MINUTE): "night",
    }
    fired: Set[Tuple[int, int]] = set()
    active_day = None

    while True:
        try:
            now = datetime.now(TZ)
            if now.date() != active_day:
                fired.clear()
                active_day = now.date()
            slot = (now.hour, now.minute)
            if slot in schedule_slots and slot not in fired:
                fired.add(slot)
                run_session(schedule_slots[slot])
        except Exception as exc:
            log.exception("Blad w petli glownej: %s", exc)
        pytime.sleep(20)


if __name__ == "__main__":
    main()
