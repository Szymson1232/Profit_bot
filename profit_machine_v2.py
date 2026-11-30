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

DAY_WINDOW_HOURS = int(os.getenv("DAY_WINDOW_HOURS", "24"))
NIGHT_WINDOW_HOURS = int(os.getenv("NIGHT_WINDOW_HOURS", "24"))

STATE_FILE = os.getenv("SESSION_STATE_FILE", "betclic_session_events.json").strip()
UNIT_PLN = int(os.getenv("UNIT_PLN", "25"))

MIN_COUPONS_PER_SESSION = int(os.getenv("MIN_COUPONS_PER_SESSION", "3"))
MAX_COUPONS_PER_SESSION = int(os.getenv("MAX_COUPONS_PER_SESSION", "10"))
MAX_SINGLES_PER_SESSION = 1

LEG_MIN_ODDS = float(os.getenv("LEG_MIN_ODDS", "1.20"))
LEG_MAX_ODDS = float(os.getenv("LEG_MAX_ODDS", "2.45"))

AKO2_MIN_ODDS = float(os.getenv("AKO2_MIN_ODDS", "1.50"))
AKO2_MAX_ODDS = float(os.getenv("AKO2_MAX_ODDS", "5.80"))
AKO3_MIN_ODDS = float(os.getenv("AKO3_MIN_ODDS", "1.95"))
AKO3_MAX_ODDS = float(os.getenv("AKO3_MAX_ODDS", "10.00"))

SINGLE_MIN_ODDS = float(os.getenv("SINGLE_MIN_ODDS", "1.65"))
SINGLE_MAX_ODDS = float(os.getenv("SINGLE_MAX_ODDS", "3.60"))
SINGLE_MIN_EDGE = float(os.getenv("SINGLE_MIN_EDGE", "1.05"))
SINGLE_MIN_HIT_SCORE = float(os.getenv("SINGLE_MIN_HIT_SCORE", "50.0"))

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
        return f"{group} — {title}"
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
        log.warning("Błąd odczytu stanu: %s", exc)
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
        log.warning("Błąd zapisu stanu: %s", exc)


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


def fetch_json(path: str, params: Dict[str, Any]) -> Any:
    try:
        resp = requests.get(f"{BASE_URL}{path}", params=params, timeout=25)
        if resp.status_code != 200:
            log.warning("API %s zwróciło status %s", path, resp.status_code)
            return None
        return resp.json()
    except Exception as exc:
        log.warning("Błąd żądania %s: %s", path, exc)
        return None


def sport_priority_bonus(sport_key: str) -> float:
    k = sport_key.lower()
    if any(k.startswith(h) for h in CORE_SPORT_HINTS):
        return 6.0
    return 1.5


def score_leg(best_odds: float, all_odds: List[float], sport_key: str) -> Dict[str, float]:
    avg_odds = mean(all_odds) if all_odds else best_odds
    if len(all_odds) >= 3:
        ref = median(sorted(all_odds)[:-1])
    elif len(all_odds) == 2:
        ref = sorted(all_odds)[0]
    else:
        ref = best_odds

    edge = (best_odds / ref) if ref > 0 else 1.0
    spread = (max(all_odds) / min(all_odds)) if len(all_odds) >= 2 and min(all_odds) > 0 else 1.0
    prob = (1.0 / best_odds) if best_odds > 0 else 0.0
    shot_bonus = 8.5 if (best_odds >= 2.25 and edge >= 1.05) else 0.0
    penalty = max(0.0, spread - 1.20) * 14.0

    score = round(
        (prob * 90.0) + (min(edge, 1.35) * 24.0) + sport_priority_bonus(sport_key) + shot_bonus - penalty,
        2,
    )
    return {
        "score": score,
        "edge": round(edge, 3),
        "avg": round(avg_odds, 2),
        "spread": round(spread, 2),
    }


def extract_picks(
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
                    if name in sides and isinstance(price, (int, float)) and not isinstance(price, bool):
                        val = float(price)
                        if LEG_MIN_ODDS <= val <= max_allowed:
                            sides[name].append((val, bname))

        for sel, entries in sides.items():
            if not entries or (strict and len(entries) < 2):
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
    """Premiuje sensowne łączenie: różne sporty/ligi i brak zbijania wszystkich nóg w jedną minutę."""
    base = mean([leg["score"] for leg in legs])
    distinct_sports = len({leg["sport_key"] for leg in legs})
    diversity_bonus = (distinct_sports - 1) * 3.5

    times = [leg["commence"] for leg in legs]
    span_hours = abs((max(times) - min(times)).total_seconds()) / 3600.0 if len(times) > 1 else 0.0
    time_bonus = 2.0 if 1.0 <= span_hours <= 14.0 else 0.0

    return round(base + diversity_bonus + time_bonus, 2)


def calc_units(ctype: str, odds: float, score: float, edge: float, spread: float) -> int:
    if spread > MAX_SUSPICIOUS_SPREAD:
        return 1
    if ctype == "AKO2":
        if odds <= 2.55 and score >= 63.0:
            return 4
        if odds <= 3.50 and score >= 57.0:
            return 3
        return 2 if score >= 50.0 else 1
    if ctype == "AKO3":
        if odds <= 3.90 and score >= 59.0:
            return 3
        return 2 if score >= 51.0 else 1
    if edge >= 1.12 and score >= 60.0:
        return 3
    if edge >= SINGLE_MIN_EDGE:
        return 2
    return 1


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
    for p in sorted(eligible, key=lambda x: x["score"], reverse=True):
        eid = p["event_id"]
        if eid not in blocked and eid not in best_per_event:
            best_per_event[eid] = p

    ranked = sorted(best_per_event.values(), key=lambda x: x["score"], reverse=True)
    ako_candidates: List[Dict[str, Any]] = []
    single_candidates: List[Dict[str, Any]] = []

    pool = [p for p in ranked if LEG_MIN_ODDS <= p["odds"] <= LEG_MAX_ODDS]
    for a, b in combinations(pool[:42], 2):
        ako = round(a["odds"] * b["odds"], 2)
        if AKO2_MIN_ODDS <= ako <= AKO2_MAX_ODDS:
            ako_candidates.append(
                make_coupon(
                    "AKO2",
                    "AKO2",
                    [a, b],
                    ako,
                    synergy_score([a, b]),
                    max(a["edge"], b["edge"]),
                    max(a["spread"], b["spread"]),
                )
            )

    for a, b, c in combinations(pool[:34], 3):
        ako = round(a["odds"] * b["odds"] * c["odds"], 2)
        if AKO3_MIN_ODDS <= ako <= AKO3_MAX_ODDS:
            ako_candidates.append(
                make_coupon(
                    "AKO3",
                    "AKO3",
                    [a, b, c],
                    ako,
                    synergy_score([a, b, c]),
                    max(a["edge"], b["edge"], c["edge"]),
                    max(a["spread"], b["spread"], c["spread"]),
                )
            )

    for p in ranked:
        if SINGLE_MIN_ODDS <= p["odds"] <= SINGLE_MAX_ODDS:
            if p["edge"] >= SINGLE_MIN_EDGE and p["score"] >= SINGLE_MIN_HIT_SCORE:
                single_candidates.append(
                    make_coupon("SINGLE", "SINGIEL (BEZ PODATKU)", [p], p["odds"], p["score"], p["edge"], p["spread"])
                )

    ako_candidates.sort(key=lambda x: (x["score"], -x["odds"]), reverse=True)
    single_candidates.sort(key=lambda x: (x["score"], x["edge"]), reverse=True)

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
        if not (s["event_ids"] & blocked) and not (s["event_ids"] & used):
            selected.append(s)
            used |= s["event_ids"]
            singles_added += 1

    if len(selected) < MIN_COUPONS_PER_SESSION:
        rem = [p for p in ranked if p["event_id"] not in blocked and p["event_id"] not in used and p["odds"] >= LEG_MIN_ODDS]
        for a, b in combinations(rem[:36], 2):
            if len(selected) >= MIN_COUPONS_PER_SESSION:
                break
            ako = round(a["odds"] * b["odds"], 2)
            pair = {a["event_id"], b["event_id"]}
            if ako >= AKO2_MIN_ODDS and not (pair & used):
                selected.append(
                    make_coupon(
                        "AKO2",
                        "AKO2",
                        [a, b],
                        ako,
                        synergy_score([a, b]),
                        max(a["edge"], b["edge"]),
                        max(a["spread"], b["spread"]),
                    )
                )
                used |= pair

    if len(selected) < MIN_COUPONS_PER_SESSION:
        return [], set()

    return selected[:MAX_COUPONS_PER_SESSION], used


def sanitize_tg(val: Any) -> str:
    return "".join(ch for ch in str(val or "") if ch not in "*_`[")


def format_session_msg(mode: str, start_dt: datetime, end_dt: datetime, coupons: List[Dict[str, Any]]) -> str:
    title = "SESJA DZIEŃ (07:00 PL)" if mode == "day" else "SESJA NOC (20:00 PL)"
    head = (
        f"🔥💎 *{title} — BETCLIC PRO AKO (NO SOCCER)*\n"
        f"🕒 `{start_dt.strftime('%d.%m %H:%M')}` – `{end_dt.strftime('%d.%m %H:%M')}` | "
        f"Min `{LEG_MIN_ODDS:.2f}+` | `1j = {UNIT_PLN} PLN` (`1j–4j`)\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )
    if not coupons:
        return f"{head}\n🛑 *PASS* — mniej niż `{MIN_COUPONS_PER_SESSION}` jakościowe kupony `{LEG_MIN_ODDS:.2f}+`."

    ako_count = sum(1 for c in coupons if c["type"] != "SINGLE")
    sng_count = len(coupons) - ako_count
    blocks = [head]

    for idx, c in enumerate(coupons, start=1):
        lines = [
            f"*#{idx} [{sanitize_tg(c['label'])}]* @ *{c['odds']:.2f}* | "
            f"Stawka: *{c['units']}j ({c['stake_pln']} PLN)* -> *{c['potential_return']:.2f} PLN*"
        ]
        for leg in c["legs"]:
            lines.append(
                f"• *{sanitize_tg(leg['sport_label'])}* `{leg['commence'].strftime('%d.%m %H:%M')}`\n"
                f"  `{sanitize_tg(leg['home'])} vs {sanitize_tg(leg['away'])}`\n"
                f"  Typ: *{sanitize_tg(leg['selection'])}* @ *{leg['odds']:.2f}* "
                f"(śr. `{leg['avg_odds']:.2f}`, {sanitize_tg(leg['bookmaker'])})"
            )
        blocks.append("\n".join(lines))

    total_u = sum(c["units"] for c in coupons)
    total_pln = sum(c["stake_pln"] for c in coupons)
    blocks.append(
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 *{len(coupons)}* (*{ako_count}x AKO* + *{sng_count}x SINGIEL*) | "
        f"💰 Suma: *{total_u}j ({total_pln} PLN)*"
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
                json={"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "parse_mode": "Markdown", "disable_web_page_preview": True},
                timeout=25,
            )
            if res.status_code != 200:
                requests.post(
                    url,
                    json={"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "disable_web_page_preview": True},
                    timeout=25,
                )
        except Exception as exc:
            log.warning("Błąd wysyłki na Telegram: %s", exc)


def run_session(mode: str) -> None:
    now = datetime.now(TZ)
    skey = session_key_for(mode, now)
    blocked = load_used_events(skey)
    hours_ahead = DAY_WINDOW_HOURS if mode == "day" else NIGHT_WINDOW_HOURS
    start_dt = now - timedelta(minutes=15)
    end_dt = now + timedelta(hours=hours_ahead)

    log.info("Sesja=%s okno=%s..%s min_leg=%.2f", mode, start_dt.strftime("%d.%m %H:%M"), end_dt.strftime("%d.%m %H:%M"), LEG_MIN_ODDS)

    raw_sports = fetch_json("/sports", {"apiKey": ODDS_API_KEY, "all": "false"})
    sports = [s for s in raw_sports if isinstance(s, dict) and is_allowed_sport(s)] if isinstance(raw_sports, list) else []
    log.info("Aktywne sporty (bez piłki nożnej): %d", len(sports))

    picks: List[Dict[str, Any]] = []
    for sp in sports:
        skey_api = str(sp.get("key") or "").strip()
        if not skey_api:
            continue
        evs = fetch_json(
            f"/sports/{skey_api}/odds",
            {"apiKey": ODDS_API_KEY, "regions": "eu,uk,us,au", "markets": "h2h", "oddsFormat": "decimal"},
        )
        if isinstance(evs, list):
            picks.extend(extract_picks(evs, skey_api, prettify_sport(sp), start_dt, end_dt, blocked, strict=True))

    if len(picks) < MIN_COUPONS_PER_SESSION * 3:
        seen = {(p["event_id"], p["selection"]) for p in picks}
        for sp in sports:
            skey_api = str(sp.get("key") or "").strip()
            if not skey_api:
                continue
            evs = fetch_json(
                f"/sports/{skey_api}/odds",
                {"apiKey": ODDS_API_KEY, "regions": "eu,uk,us,au", "markets": "h2h", "oddsFormat": "decimal"},
            )
            if isinstance(evs, list):
                for p in extract_picks(evs, skey_api, prettify_sport(sp), start_dt, end_dt, blocked, strict=False):
                    pair = (p["event_id"], p["selection"])
                    if pair not in seen:
                        seen.add(pair)
                        picks.append(p)

    coupons, used = build_session_pack(picks, blocked)
    send_tg_message(format_session_msg(mode, start_dt, end_dt, coupons))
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
            log.exception("Błąd przy starcie: %s", exc)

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
            log.exception("Błąd w pętli głównej: %s", exc)
        pytime.sleep(20)


if __name__ == "__main__":
    main()
