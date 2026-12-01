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

ODDS_API_KEY = os.getenv("ODDS_API_KEY", "a4d72fd5362e84904f1267c0c7ecb3a6").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "9258087483:AAG8GBtZ4DSm2f-xtxGCvdNvhBxm1OrYbGo").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "-1004306783026").strip()

TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Warsaw"))
START_NOW = os.getenv("START_NOW", "true").strip().lower() in ("1", "true", "yes", "on")

BANKROLL_START_PLN = float(os.getenv("BANKROLL_START_PLN", "1000.0"))
BANKROLL_GOAL_PLN = float(os.getenv("BANKROLL_GOAL_PLN", "2000.0"))

DAY_DROP_HOUR = int(os.getenv("DAY_DROP_HOUR", "9"))
DAY_DROP_MINUTE = int(os.getenv("DAY_DROP_MINUTE", "0"))
NIGHT_DROP_HOUR = int(os.getenv("NIGHT_DROP_HOUR", "22"))
NIGHT_DROP_MINUTE = int(os.getenv("NIGHT_DROP_MINUTE", "0"))

DAY_WINDOW_HOURS = int(os.getenv("DAY_WINDOW_HOURS", "24"))
NIGHT_WINDOW_HOURS = int(os.getenv("NIGHT_WINDOW_HOURS", "24"))

STATE_FILE = os.getenv("SESSION_STATE_FILE", "bentley_session_events.json").strip()

UNIT_PLN = int(os.getenv("UNIT_PLN", "25"))
MIN_UNITS = 1
MAX_UNITS = 5

MIN_COUPONS_PER_SESSION = int(os.getenv("MIN_COUPONS_PER_SESSION", "4"))
MAX_COUPONS_PER_SESSION = int(os.getenv("MAX_COUPONS_PER_SESSION", "10"))
MAX_SINGLES_PER_SESSION = int(os.getenv("MAX_SINGLES_PER_SESSION", "1"))

LEG_MIN_ODDS = float(os.getenv("LEG_MIN_ODDS", "1.05"))
LEG_MAX_ODDS = float(os.getenv("LEG_MAX_ODDS", "4.50"))

AKO2_MIN_ODDS = float(os.getenv("AKO2_MIN_ODDS", "1.25"))
AKO2_MAX_ODDS = float(os.getenv("AKO2_MAX_ODDS", "12.00"))
AKO3_MIN_ODDS = float(os.getenv("AKO3_MIN_ODDS", "1.35"))
AKO3_MAX_ODDS = float(os.getenv("AKO3_MAX_ODDS", "20.00"))
TARGET_COUPON_ODDS = float(os.getenv("TARGET_COUPON_ODDS", "2.10"))

SINGLE_MIN_ODDS = float(os.getenv("SINGLE_MIN_ODDS", "1.95"))
SINGLE_MAX_ODDS = float(os.getenv("SINGLE_MAX_ODDS", "3.20"))
SINGLE_MIN_EDGE = float(os.getenv("SINGLE_MIN_EDGE", "1.06"))
SINGLE_MIN_HIT_SCORE = float(os.getenv("SINGLE_MIN_HIT_SCORE", "56.0"))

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
    logger.info("BENTLEY: Pobieram WSZYSTKIE aktywne ligi (NFL/NCAA, Hokej, Kosz, Tenis, Esport, Baseball | NO SOCCER)...")
    try:
        r = requests.get(f"{BASE_URL}/sports", params={"apiKey": ODDS_API_KEY, "all": "false"}, timeout=20)
        logger.info("Lista sportow: status=%s, remaining=%s", r.status_code, r.headers.get("x-requests-remaining", "?"))
        if r.status_code != 200:
            logger.warning("Blad pobierania listy sportow: status=%s body=%s", r.status_code, r.text[:200])
            return []
        data = r.json()
        allowed = [s for s in data if isinstance(s, dict) and is_allowed_sport(s)] if isinstance(data, list) else []
        allowed.sort(key=lambda s: (0 if str(s.get("key") or "").lower() in EXPERT_LEAGUES else 1, str(s.get("key") or "")))
        logger.info("Aktywnych lig ze wszystkich 6 dyscyplin (NO SOCCER): %s -> %s", len(allowed), [s.get("key") for s in allowed])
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
        events = data if isinstance(data, list) else []
        logger.info("Odds API %s -> eventow=%s (remaining=%s)", sport_key, len(events), r.headers.get("x-requests-remaining", "?"))
        return events
    except Exception as exc:
        logger.warning("Blad kursow %s: %s", sport_key, exc)
        return []


def score_leg_quality(
    best_odds: float,
    all_odds: List[float],
    is_expert: bool,
    opp_out_count: int,
    own_out_count: int,
) -> Dict[str, Any]:
    avg_odds = mean(all_odds) if all_odds else best_odds
    if len(all_odds) >= 3:
        ref = median(sorted(all_odds)[:-1])
    elif len(all_odds) == 2:
        ref = sorted(all_odds)[0]
    else:
        ref = best_odds

    edge = (best_odds / ref) if ref > 0 else 1.0
    spread = (max(all_odds) / min(all_odds)) if len(all_odds) >= 2 and min(all_odds) > 0 else 1.0
    implied_prob = (1.0 / best_odds) if best_odds > 0 else 0.0
    expert_bonus = 3.0 if is_expert else 0.0
    discrepancy_flag = spread >= SUSPICIOUS_SPREAD_ALERT and edge >= 1.03

    roster_net = opp_out_count - own_out_count
    roster_bonus = min(6.0, max(-4.0, roster_net * 1.25)) if (opp_out_count > 0 or own_out_count > 0) else 0.0

    hit_score = round(
        (implied_prob * 100.0)
        + (min(edge, 1.35) * 20.0)
        + expert_bonus
        + roster_bonus
        - max(0.0, spread - 1.30) * 16.0,
        2,
    )
    return {
        "hit_score": hit_score,
        "edge": round(edge, 3),
        "avg": round(avg_odds, 2),
        "spread": round(spread, 2),
        "bookmakers_count": len(all_odds),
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
    strict: bool = True,
) -> List[Dict[str, Any]]:
    picks: List[Dict[str, Any]] = []
    is_expert = sport_key.lower() in EXPERT_LEAGUES
    max_odds = LEG_MAX_ODDS if strict else SINGLE_MAX_ODDS

    for ev in events:
        if not isinstance(ev, dict):
            continue
        eid = str(ev.get("id") or "").strip()
        if not eid or eid in blocked:
            continue
        dt = parse_dt(ev.get("commence_time"))
        if dt is None or not (start_dt <= dt <= end_dt):
            continue
        if sport_key != "day_filter_bypass":
            pass

        home = str(ev.get("home_team") or "").strip()
        away = str(ev.get("away_team") or "").strip()
        if not home or not away:
            continue

        home_out = match_team_absences(home, out_map)
        away_out = match_team_absences(away, out_map)

        sides: Dict[str, List[Tuple[float, str]]] = {home: [], away: []}
        for bm in ev.get("bookmakers") or []:
            if not isinstance(bm, dict):
                continue
            bm_name = str(bm.get("title") or "Bookmaker")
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
                        eff_min = 1.02 if not strict else LEG_MIN_ODDS
                        eff_max = 8.00 if not strict else max_odds
                        if eff_min <= p <= eff_max:
                            sides[name].append((p, bm_name))

        for sel, entries in sides.items():
            if not entries:
                continue
            if strict and len(entries) < 1:
                continue
            best_p, best_bm = max(entries, key=lambda x: x[0])
            own_out = home_out if sel == home else away_out
            opp_out = away_out if sel == home else home_out
            opp_name = away if sel == home else home

            info = score_leg_quality(best_p, [x[0] for x in entries], is_expert, len(opp_out), len(own_out))
            if strict and info["spread"] > 2.50:
                continue

            roster_note = ""
            if len(opp_out) >= 2 and len(opp_out) > len(own_out):
                sample = ", ".join(opp_out[:3])
                roster_note = f"Braki u rywala ({opp_name} OUT: {sample})"

            picks.append({
                "event_id": eid,
                "sport_key": sport_key,
                "sport_label": sport_label,
                "home": home,
                "away": away,
                "selection": sel,
                "odds": round(best_p, 2),
                "avg_odds": info["avg"],
                "edge": info["edge"],
                "spread": info["spread"],
                "bookmakers_count": info["bookmakers_count"],
                "bookmaker": best_bm,
                "commence": dt,
                "hit_score": info["hit_score"],
                "discrepancy_flag": info["discrepancy_flag"],
                "roster_note": roster_note,
                "is_expert": is_expert,
            })

    return picks


def pick_units(ctype: str, odds: float, hit_score: float, max_edge: float, has_discrepancy: bool) -> int:
    if ctype == "AKO2":
        if hit_score >= 65.0 and odds <= 2.85:
            return 5
        if hit_score >= 60.0 and odds <= 3.25:
            return 4
        if hit_score >= 54.0:
            return 3
        return 2
    if ctype == "AKO3":
        if hit_score >= 60.0 and odds <= 3.50:
            return 4
        if hit_score >= 53.0:
            return 3
        return 2
    if has_discrepancy and max_edge >= 1.12 and hit_score >= 64.0:
        return 4
    if max_edge >= 1.09 and hit_score >= 60.0:
        return 3
    return 2


def build_coupon(
    ctype: str,
    label: str,
    legs: List[Dict[str, Any]],
    odds: float,
    hit_score: float,
    max_edge: float,
    has_discrepancy: bool,
) -> Dict[str, Any]:
    units = max(MIN_UNITS, min(MAX_UNITS, pick_units(ctype, odds, hit_score, max_edge, has_discrepancy)))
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
        "event_ids": {x["event_id"] for x in legs},
    }


def compose_session_coupons(picks: List[Dict[str, Any]], blocked: Set[str]) -> Tuple[List[Dict[str, Any]], Set[str]]:
    eligible = [p for p in picks if p["odds"] >= LEG_MIN_ODDS and p["event_id"] not in blocked]
    best_by_ev: Dict[str, Dict[str, Any]] = {}
    for p in sorted(eligible, key=lambda x: x["hit_score"], reverse=True):
        eid = p["event_id"]
        if eid not in best_by_ev:
            best_by_ev[eid] = p

    ranked = sorted(best_by_ev.values(), key=lambda x: x["hit_score"], reverse=True)
    ako_pool = [p for p in ranked if LEG_MIN_ODDS <= p["odds"] <= LEG_MAX_ODDS]

    ako_candidates: List[Dict[str, Any]] = []
    single_candidates: List[Dict[str, Any]] = []

    for a, b in combinations(ako_pool[:60], 2):
        if a["event_id"] == b["event_id"]:
            continue
        ako = round(a["odds"] * b["odds"], 2)
        if AKO2_MIN_ODDS <= ako <= AKO2_MAX_ODDS:
            ako_candidates.append(
                build_coupon(
                    "AKO2",
                    "AKO2",
                    [a, b],
                    ako,
                    round(mean([a["hit_score"], b["hit_score"]]), 1),
                    max(a["edge"], b["edge"]),
                    bool(a["discrepancy_flag"] or b["discrepancy_flag"]),
                )
            )

    for a, b, c in combinations(ako_pool[:40], 3):
        if len({a["event_id"], b["event_id"], c["event_id"]}) < 3:
            continue
        ako = round(a["odds"] * b["odds"] * c["odds"], 2)
        if AKO3_MIN_ODDS <= ako <= AKO3_MAX_ODDS:
            ako_candidates.append(
                build_coupon(
                    "AKO3",
                    "AKO3",
                    [a, b, c],
                    ako,
                    round(mean([a["hit_score"], b["hit_score"], c["hit_score"]]), 1),
                    max(a["edge"], b["edge"], c["edge"]),
                    bool(a["discrepancy_flag"] or b["discrepancy_flag"] or c["discrepancy_flag"]),
                )
            )

    for p in ranked:
        implied_real = min(92.0, round((1.0 / p["odds"]) * 100.0 * p["edge"], 1))
        if SINGLE_MIN_ODDS <= p["odds"] <= SINGLE_MAX_ODDS:
            if p["edge"] >= 1.01 and p["hit_score"] >= 40.0 and implied_real >= 30.0:
                single_candidates.append(
                    build_coupon(
                        "SINGLE",
                        "LAST CHANCE / VALUE RISK",
                        [p],
                        p["odds"],
                        p["hit_score"],
                        p["edge"],
                        bool(p["discrepancy_flag"]),
                    )
                )

    ako_candidates.sort(key=lambda x: (x["hit_score"], -abs(x["odds"] - TARGET_COUPON_ODDS)), reverse=True)
    single_candidates.sort(key=lambda x: (x["has_discrepancy"], x["hit_score"], x["max_edge"]), reverse=True)

    selected: List[Dict[str, Any]] = []
    used: Set[str] = set()

    for c in ako_candidates:
        if len(selected) >= MAX_COUPONS_PER_SESSION:
            break
        if not (c["event_ids"] & used):
            selected.append(c)
            used |= c["event_ids"]

    added_singles = 0
    for s in single_candidates:
        if len(selected) >= MAX_COUPONS_PER_SESSION or added_singles >= 2:
            break
        if not (s["event_ids"] & used):
            selected.append(s)
            used |= s["event_ids"]
            added_singles += 1

    # Dociągamy kolejne unikalne pary AKO2 aż do MIN_COUPONS_PER_SESSION (min. 4 kupony), bez powtarzania event_id
    if len(selected) < MIN_COUPONS_PER_SESSION:
        rem_pool = [p for p in ranked if p["event_id"] not in used]
        for a, b in combinations(rem_pool[:60], 2):
            if len(selected) >= MIN_COUPONS_PER_SESSION:
                break
            ako = round(a["odds"] * b["odds"], 2)
            pair_ids = {a["event_id"], b["event_id"]}
            if len(pair_ids) == 2 and ako >= 1.15 and not (pair_ids & used):
                selected.append(
                    build_coupon(
                        "AKO2",
                        "AKO2",
                        [a, b],
                        ako,
                        round(mean([a["hit_score"], b["hit_score"]]), 1),
                        max(a["edge"], b["edge"]),
                        bool(a["discrepancy_flag"] or b["discrepancy_flag"]),
                    )
                )
                used |= pair_ids

    # Jeśli wciąż brakuje do MIN_COUPONS_PER_SESSION, dobieramy pojedyncze unikalne selekcje (zero powtórek meczów)
    if len(selected) < MIN_COUPONS_PER_SESSION:
        rem_pool = [p for p in ranked if p["event_id"] not in used]
        for p in rem_pool:
            if len(selected) >= MIN_COUPONS_PER_SESSION:
                break
            if p["event_id"] not in used:
                selected.append(
                    build_coupon(
                        "SINGLE",
                        "SINGLE / PICK",
                        [p],
                        p["odds"],
                        p["hit_score"],
                        p["edge"],
                        bool(p["discrepancy_flag"]),
                    )
                )
                used.add(p["event_id"])

    if not selected:
        return [], set()

    return selected[:MAX_COUPONS_PER_SESSION], used


def clean_txt(val: Any) -> str:
    return "".join(ch for ch in str(val or "") if ch not in "*_`[")


def format_session_msg(mode: str, start_dt: datetime, end_dt: datetime, coupons: List[Dict[str, Any]], test_run: bool = False) -> str:
    slot_label = "09:00 RANO/WIECZOR" if mode == "day" else "22:00 NOC"
    prefix = "TEST #0 - " if test_run else ""
    head = (
        f"*{prefix}BENTLEY x VOULGARIS [{slot_label} PL]*\n"
        f"Bankroll: `{BANKROLL_START_PLN:.0f} PLN` -> Goal: `{BANKROLL_GOAL_PLN:.0f} PLN` | `1j = {UNIT_PLN} PLN` (`1j-5j`)\n"
        f"Okno: `{start_dt.strftime('%d.%m %H:%M')}` - `{end_dt.strftime('%d.%m %H:%M')}` | NFL/NCAA, Hokej, Kosz, Tenis, Esport, Baseball (NO SOCCER)\n"
        f"--------------------"
    )
    if not coupons:
        return f"{head}\nPASS - brak wystarczajacej liczby mocnych selekcji pod min. `{MIN_COUPONS_PER_SESSION}` kuponow."

    ako_cnt = sum(1 for c in coupons if c["type"] in ("AKO2", "AKO3"))
    sng_cnt = len(coupons) - ako_cnt
    parts = [head]

    for idx, c in enumerate(coupons, start=0):
        tag = f"{clean_txt(c['label'])}"
        if c.get("has_discrepancy"):
            tag += " | ROZSTAW/GIEŁDA ALERT"
        lines = [
            f"*KUPON #{idx} [{tag}]* | Kurs: *{c['odds']:.2f}* | "
            f"Stawka: *{c['units']}j ({c['stake_pln']} PLN)* | Zwrot: *{c['potential_return']:.2f} PLN*"
        ]
        for leg in c["legs"]:
            flag = " [SPREAD!]" if leg.get("discrepancy_flag") else ""
            leg_block = (
                f"- *{clean_txt(leg['sport_label'])}* - `{leg['commence'].strftime('%d.%m %H:%M')}`{flag}\n"
                f"  `{clean_txt(leg['home'])} vs {clean_txt(leg['away'])}`\n"
                f"  Typ: *{clean_txt(leg['selection'])}* @ *{leg['odds']:.2f}* "
                f"(sr. `{leg['avg_odds']:.2f}`, edge `{leg['edge']:.2f}x`, {clean_txt(leg['bookmaker'])})"
            )
            if leg.get("roster_note"):
                leg_block += f"\n  Kadry: _{clean_txt(leg['roster_note'])}_"
            lines.append(leg_block)
        parts.append("\n".join(lines))

    total_u = sum(c["units"] for c in coupons)
    total_pln = sum(c["stake_pln"] for c in coupons)
    parts.append(
        f"--------------------\n"
        f"Paczka: *{len(coupons)}* kuponow (*{ako_cnt}x AKO* + *{sng_cnt}x SINGLE*) | "
        f"Suma stawek: *{total_u}j ({total_pln} PLN)*"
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


def run_session(mode: str, test_run: bool = False) -> None:
    now = datetime.now(TZ)
    sess_key = session_key_for(mode, now)
    blocked = load_used_events(sess_key)

    day_start_hour = int(os.getenv("DAY_EVENTS_START_HOUR", "8"))
    day_end_hour = int(os.getenv("DAY_EVENTS_END_HOUR", "21"))
    day_end_minute = int(os.getenv("DAY_EVENTS_END_MINUTE", "30"))
    night_end_hour = int(os.getenv("NIGHT_EVENTS_END_HOUR", "8"))
    night_end_minute = int(os.getenv("NIGHT_EVENTS_END_MINUTE", "30"))

    if mode == "day":
        # Bierzemy okno od teraz do konca dzisiejszego dnia (23:59), a przy brakach rozciągamy dalej w run_session
        start_dt = now - timedelta(minutes=30)
        end_dt = now.replace(hour=23, minute=59, second=59, microsecond=0)
    else:
        start_dt = now - timedelta(hours=2)
        end_dt = now + timedelta(hours=48)

    logger.info(
        "BENTLEY start sesji=%s test=%s okno=%s..%s kupony=%s..%s",
        mode, test_run, start_dt.strftime("%d.%m %H:%M"), end_dt.strftime("%d.%m %H:%M"), MIN_COUPONS_PER_SESSION, MAX_COUPONS_PER_SESSION,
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
        all_picks.extend(extract_picks(ev_list, key, prettify_sport(sp), start_dt, end_dt, blocked, out_map, strict=True))
        if idx % 8 == 0 or idx == len(sports):
            logger.info("Postep skanu: %s/%s lig, selekcji=%s", idx, len(sports), len(all_picks))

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
            for p in extract_picks(ev_list, key, prettify_sport(sp), start_dt, end_dt, blocked, out_map, strict=False):
                pair = (p["event_id"], p["selection"])
                if pair not in seen:
                    seen.add(pair)
                    all_picks.append(p)

    coupons, used = compose_session_coupons(all_picks, blocked)
    if len(coupons) < MIN_COUPONS_PER_SESSION:
        for span_hours in (24, 48, 72, 120):
            ext_start = now - timedelta(hours=6)
            ext_end = now + timedelta(hours=span_hours)
            extra_picks: List[Dict[str, Any]] = []
            for sp in sports:
                key = str(sp.get("key") or "").strip()
                if not key:
                    continue
                ev_list = cached_odds.get(key) or []
                out_map = cached_injuries.get(key, {})
                extra_picks.extend(extract_picks(ev_list, key, prettify_sport(sp), ext_start, ext_end, blocked, out_map, strict=False))
            if extra_picks:
                merged_map = {(p["event_id"], p["selection"]): p for p in all_picks}
                for p in extra_picks:
                    merged_map.setdefault((p["event_id"], p["selection"]), p)
                coupons_ext, used_ext = compose_session_coupons(list(merged_map.values()), blocked)
                if len(coupons_ext) > len(coupons):
                    coupons, used = coupons_ext, used_ext
                    start_dt, end_dt = ext_start, ext_end
                if len(coupons) >= MIN_COUPONS_PER_SESSION:
                    break

    # Jesli wczesniejsze zapisane `blocked` zablokowaly zbyt wiele meczow i nadal mamy < 4 kuponow,
    # probujemy zlozyc kupony z aktualnej puli z zachowaniem unikalnosci w samej paczce
    if len(coupons) < MIN_COUPONS_PER_SESSION:
        all_candidates: List[Dict[str, Any]] = []
        broad_start = now - timedelta(hours=12)
        broad_end = now + timedelta(hours=120)
        for sp in sports:
            key = str(sp.get("key") or "").strip()
            if not key:
                continue
            ev_list = cached_odds.get(key) or []
            out_map = cached_injuries.get(key, {})
            all_candidates.extend(extract_picks(ev_list, key, prettify_sport(sp), broad_start, broad_end, set(), out_map, strict=False))
        if all_candidates:
            coupons_unblocked, used_unblocked = compose_session_coupons(all_candidates, set())
            if len(coupons_unblocked) > len(coupons):
                coupons, used = coupons_unblocked, used_unblocked
                start_dt, end_dt = broad_start, broad_end
    logger.info("BENTLEY wygenerowano kuponow: %s (zrodlowych selekcji: %s)", len(coupons), len(all_picks))
    send_tg(format_session_msg(mode, start_dt, end_dt, coupons, test_run=test_run))
    if used:
        save_used_events(sess_key, blocked | used)


def resolve_mode(now_dt: datetime) -> str:
    return "day" if DAY_DROP_HOUR <= now_dt.hour < NIGHT_DROP_HOUR else "night"


def main() -> None:
    logger.info(
        "Start BENTLEY VOULGARIS ENGINE (%s) | Bankroll %.0f -> %.0f PLN | Drop 1: %02d:%02d | Drop 2: %02d:%02d",
        TZ, BANKROLL_START_PLN, BANKROLL_GOAL_PLN, DAY_DROP_HOUR, DAY_DROP_MINUTE, NIGHT_DROP_HOUR, NIGHT_DROP_MINUTE,
    )
    if START_NOW:
        try:
            run_session("night", test_run=True)
        except Exception as exc:
            logger.exception("Blad testowego dropu na start: %s", exc)

    schedule_map = {
        (DAY_DROP_HOUR, DAY_DROP_MINUTE): "day",
        (NIGHT_DROP_HOUR, NIGHT_DROP_MINUTE): "night",
    }
    fired: Set[Tuple[int, int]] = set()
    last_day = None

    while True:
        try:
            now = datetime.now(TZ)
            if now.date() != last_day:
                fired.clear()
                last_day = now.date()
            slot = (now.hour, now.minute)
            if slot in schedule_map and slot not in fired:
                fired.add(slot)
                run_session(schedule_map[slot], test_run=False)
        except Exception as exc:
            logger.exception("Blad w petli harmonogramu: %s", exc)
        pytime.sleep(20)


if __name__ == "__main__":
    main()
