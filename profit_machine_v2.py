import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("profit_machine_gen2")

TELEGRAM_TOKEN: str = os.getenv(
    "TELEGRAM_TOKEN", "9258087483:AAG9x_sL222rEU9yn_M_07hwGKWZTgrhD8M"
).strip()
ODDS_API_KEY: str = os.getenv(
    "ODDS_API_KEY", "947ad3cd3933ce09ef91f5031b0c80f"
).strip()
CHANNEL_ID: str = os.getenv(
    "CHANNEL_ID", "-1004306783026"
).strip()

UNIT_VALUE_PLN: float = float(os.getenv("UNIT_VALUE_PLN", "22.0"))
MIN_UNIT_STAKE: int = 1
MAX_UNIT_STAKE: int = 5
MIN_COUPON_ODDS: float = float(os.getenv("MIN_COUPON_ODDS", "1.70"))
SINGLE_LEG_MIN_ODDS: float = float(os.getenv("SINGLE_LEG_MIN_ODDS", "1.70"))
SINGLE_LEG_MAX_ODDS: float = float(os.getenv("SINGLE_LEG_MAX_ODDS", "2.35"))
AKO_LEG_MIN_ODDS: float = float(os.getenv("AKO_LEG_MIN_ODDS", "1.28"))
AKO_LEG_MAX_ODDS: float = float(os.getenv("AKO_LEG_MAX_ODDS", "1.75"))
BETCLIC_QUALIFYING_LEG_MIN_ODDS: float = float(os.getenv("BETCLIC_QUALIFYING_LEG_MIN_ODDS", "1.20"))
TARGET_AKO_STAKE_SHARE: float = float(os.getenv("TARGET_AKO_STAKE_SHARE", "0.52"))
MIN_COUPONS_PER_SESSION: int = 3
MAX_COUPONS_PER_SESSION: int = 7
RUN_NIGHT_ON_STARTUP: bool = os.getenv("RUN_NIGHT_ON_STARTUP", "true").strip().lower() in ("1", "true", "yes", "on")
STARTUP_MIN_START_WAW: str = os.getenv("STARTUP_MIN_START_WAW", "01:15").strip()

WARSAW_TZ = ZoneInfo("Europe/Warsaw")
DAY_SCHEDULE_HOUR: int = int(os.getenv("DAY_SCHEDULE_HOUR", "7"))
DAY_SCHEDULE_MINUTE: int = int(os.getenv("DAY_SCHEDULE_MINUTE", "0"))
NIGHT_SCHEDULE_HOUR: int = int(os.getenv("NIGHT_SCHEDULE_HOUR", "22"))
NIGHT_SCHEDULE_MINUTE: int = int(os.getenv("NIGHT_SCHEDULE_MINUTE", "0"))

SPORT_KEYS: List[str] = [
    "basketball_nba",
    "basketball_euroleague",
    "icehockey_nhl",
    "americanfootball_nfl",
    "tennis_atp",
    "tennis_wta",
]

SPORT_LABELS: Dict[str, str] = {
    "basketball_nba": "KoszykÃ³wka (NBA)",
    "basketball_euroleague": "KoszykÃ³wka (Euroliga)",
    "icehockey_nhl": "Hokej (NHL)",
    "americanfootball_nfl": "Futbol AmerykaÅski (NFL)",
    "tennis_atp": "Tenis (ATP)",
    "tennis_wta": "Tenis (WTA)",
}

BANNED_TERMS: Tuple[str, ...] = (
    "nbl",
    "australian",
    "australia",
    "sydney kings",
    "melbourne united",
    "perth wildcats",
    "adelaide 36ers",
    "brisbane bullets",
    "cairns taipans",
    "illawarra hawks",
    "tasmania jackjumpers",
    "new zealand breakers",
    "south east melbourne phoenix",
    "soccer",
    "football_soccer",
    "draw",
    "tie",
    "remis",
)

MARKETS_PARAM: str = "h2h,spreads,totals"
SESSION_HISTORY: List[Dict[str, Any]] = []
LIFETIME_LEDGER: Dict[str, Any] = {
    "ako_qual_stake_pln": 0.0,
    "single_stake_pln": 0.0,
    "sessions_count": 0,
}


def is_banned(text: str) -> bool:
    low = text.lower()
    return any(term in low for term in BANNED_TERMS)


def is_draw_label(name: str) -> bool:
    clean = name.strip().lower()
    return clean in ("draw", "tie", "remis", "x")


def get_warsaw_session_window(
    session: str,
    min_start_waw: Optional[datetime] = None,
) -> Tuple[datetime, datetime, str]:
    now_waw = datetime.now(WARSAW_TZ)
    day_start_waw = now_waw.replace(hour=0, minute=0, second=0, microsecond=0)
    if session == "day":
        start_waw = day_start_waw + timedelta(hours=7)
        end_waw = day_start_waw + timedelta(hours=21, minutes=30)
        label = "SESJA DZIENNA (07:00)"
    else:
        if now_waw.hour < 12:
            start_waw = (day_start_waw - timedelta(days=1)) + timedelta(hours=21)
            end_waw = day_start_waw + timedelta(hours=7)
        else:
            start_waw = day_start_waw + timedelta(hours=21)
            end_waw = day_start_waw + timedelta(days=1, hours=7)
        label = "SESJA NOCNA (22:00)"
    if min_start_waw is not None and min_start_waw > start_waw:
        start_waw = min_start_waw
    return start_waw.astimezone(timezone.utc), end_waw.astimezone(timezone.utc), label


def parse_startup_cutoff_waw(now_waw: datetime, hhmm: str) -> datetime:
    try:
        parts = hhmm.strip().split(":")
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except (ValueError, IndexError):
        hour, minute = 1, 15
    return now_waw.replace(hour=hour, minute=minute, second=0, microsecond=0)


def format_market_pick(market_key: str, outcome: Dict[str, Any]) -> Optional[str]:
    raw_name = str(outcome.get("name", "")).strip()
    if not raw_name or is_draw_label(raw_name) or is_banned(raw_name):
        return None
    point = outcome.get("point")
    if market_key == "h2h":
        return f"[RESULT] {raw_name}"
    if market_key == "spreads":
        if point is None:
            return f"[HANDI] {raw_name}"
        val = float(point)
        sign = "+" if val > 0 else ""
        return f"[HANDI] {raw_name} ({sign}{val:g})"
    if market_key == "totals":
        low_name = raw_name.lower()
        if low_name not in ("over", "under"):
            return None
        if point is None:
            return f"[UNDER/OVER] {raw_name.upper()}"
        val = float(point)
        return f"[UNDER/OVER] {raw_name.upper()} {val:g}"
    return None


def compute_pick_quality(
    market_key: str,
    price: float,
    point: Any,
    bookmakers_count: int,
) -> Tuple[float, float, str]:
    score = 62.0 + min(bookmakers_count * 1.5, 12.0)
    if market_key in ("spreads", "totals"):
        score += 5.0
    elif market_key == "h2h":
        score += 3.0
    if 1.45 <= price <= 1.88:
        score += 8.0
    elif 1.28 <= price < 1.45 or 1.88 < price <= 2.10:
        score += 4.5
    else:
        score -= 2.0
    if market_key == "spreads" and point is not None:
        try:
            if float(point) < 0:
                score += 2.5
        except (TypeError, ValueError):
            pass
    score = max(35.0, min(96.0, score))
    implied_prob = 1.0 / max(price, 1.01)
    confidence = max(0.52, min(0.78, implied_prob + 0.06 + (score - 65.0) * 0.0022))
    if score >= 78.0 and price <= 1.85:
        risk_tier = "LOW RISK"
    elif score >= 65.0:
        risk_tier = "STANDARD"
    else:
        risk_tier = "MODERATE"
    return round(score, 2), round(confidence, 4), risk_tier


def determine_stake_units(
    combined_odds: float,
    avg_confidence: float,
    avg_quality: float,
    coupon_type: str,
) -> int:
    if avg_quality >= 82.0 and avg_confidence >= 0.66 and combined_odds <= 2.15:
        units = 5 if coupon_type == "SINGLE" else 4
    elif avg_quality >= 75.0 and avg_confidence >= 0.61 and combined_odds <= 2.35:
        units = 4 if coupon_type == "SINGLE" else 3
    elif avg_quality >= 67.0 and avg_confidence >= 0.57:
        units = 3 if coupon_type == "SINGLE" else 2
    elif avg_confidence < 0.55 or combined_odds > 2.85:
        units = 1
    else:
        units = 2
    return max(MIN_UNIT_STAKE, min(MAX_UNIT_STAKE, units))


def is_qualifying_betclic_ako(legs: List[Dict[str, Any]], coupon_type: str) -> bool:
    """Warunek kwalifikujÄcego AKO w promocji Betclic Bez Podatku: min. 2 nogi i kaÅ¼da >= 1.20."""
    if coupon_type != "AKO2" or len(legs) < 2:
        return False
    return all(float(leg.get("odds", 0.0)) >= BETCLIC_QUALIFYING_LEG_MIN_ODDS for leg in legs)


def rebalance_betclic_balance(coupons: List[Dict[str, Any]]) -> None:
    """
    Pilnuje balansu stawek miÄdzy kwalifikujÄcym AKO2 a SINGLE,
    aby udziaÅ stawek AKO2 utrzymywaÅ siÄ na bezpiecznym poziomie (>= 52% w sesji i ÅÄcznie).
    """
    if not coupons:
        return
    for _ in range(10):
        ako_stake = sum(c["stake_pln"] for c in coupons if c.get("betclic_qualifying_ako"))
        single_stake = sum(c["stake_pln"] for c in coupons if c["type"] == "SINGLE")
        total = ako_stake + single_stake
        if total <= 0 or single_stake <= 0:
            break
        share = ako_stake / total
        if share >= TARGET_AKO_STAKE_SHARE:
            break
        ako_coupons = [c for c in coupons if c.get("betclic_qualifying_ako") and c["units"] < MAX_UNIT_STAKE]
        if ako_coupons:
            target_ako = max(ako_coupons, key=lambda x: (x["quality"], x["confidence"]))
            target_ako["units"] += 1
            target_ako["stake_pln"] = round(target_ako["units"] * UNIT_VALUE_PLN, 2)
            target_ako["ewk_pln"] = round(target_ako["stake_pln"] * target_ako["odds"], 2)
            continue
        single_coupons = [c for c in coupons if c["type"] == "SINGLE" and c["units"] > MIN_UNIT_STAKE]
        if single_coupons:
            target_single = min(single_coupons, key=lambda x: (x["quality"], x["confidence"]))
            target_single["units"] -= 1
            target_single["stake_pln"] = round(target_single["units"] * UNIT_VALUE_PLN, 2)
            target_single["ewk_pln"] = round(target_single["stake_pln"] * target_single["odds"], 2)
            continue
        break


def fetch_raw_legs(
    session: str,
    min_start_waw: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    start_utc, end_utc, _ = get_warsaw_session_window(session, min_start_waw=min_start_waw)
    legs: List[Dict[str, Any]] = []
    for sport_key in SPORT_KEYS:
        if is_banned(sport_key):
            continue
        url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/"
        params = {
            "apiKey": ODDS_API_KEY,
            "regions": "eu,us",
            "markets": MARKETS_PARAM,
            "oddsFormat": "decimal",
        }
        try:
            resp = requests.get(url, params=params, timeout=15)
            if resp.status_code != 200:
                logger.warning("The Odds API %s -> HTTP %s: %s", sport_key, resp.status_code, resp.text[:180])
                continue
            events = resp.json()
            if not isinstance(events, list):
                continue
            for ev in events:
                sport_title = str(ev.get("sport_title", ""))
                sport_group = str(ev.get("sport_group", ""))
                if is_banned(sport_key) or is_banned(sport_title) or is_banned(sport_group):
                    continue
                commence_raw = ev.get("commence_time")
                if not commence_raw:
                    continue
                try:
                    commence_dt = datetime.fromisoformat(str(commence_raw).replace("Z", "+00:00"))
                except ValueError:
                    continue
                if not (start_utc <= commence_dt <= end_utc):
                    continue
                event_id = str(ev.get("id", f"{sport_key}_{commence_raw}"))
                home = str(ev.get("home_team", "Gospodarz")).strip()
                away = str(ev.get("away_team", "GoÅÄ")).strip()
                if is_banned(home) or is_banned(away):
                    continue
                commence_waw = commence_dt.astimezone(WARSAW_TZ).strftime("%H:%M")
                bookmakers = ev.get("bookmakers", [])
                bk_count = len(bookmakers)
                best_for_selection: Dict[str, Dict[str, Any]] = {}
                for bk in bookmakers:
                    for market in bk.get("markets", []):
                        m_key = str(market.get("key", ""))
                        if m_key not in ("h2h", "spreads", "totals"):
                            continue
                        for outcome in market.get("outcomes", []):
                            try:
                                price = float(outcome.get("price", 0.0))
                            except (TypeError, ValueError):
                                continue
                            if price < AKO_LEG_MIN_ODDS or price > SINGLE_LEG_MAX_ODDS:
                                continue
                            pick_label = format_market_pick(m_key, outcome)
                            if not pick_label:
                                continue
                            q_score, conf, r_tier = compute_pick_quality(
                                market_key=m_key,
                                price=price,
                                point=outcome.get("point"),
                                bookmakers_count=bk_count,
                            )
                            key_uniq = f"{m_key}:{pick_label}"
                            prev = best_for_selection.get(key_uniq)
                            if prev is None or price > prev["odds"]:
                                best_for_selection[key_uniq] = {
                                    "event_id": event_id,
                                    "sport_key": sport_key,
                                    "sport": SPORT_LABELS.get(sport_key, sport_key),
                                    "match": f"{home} vs {away}",
                                    "time_waw": commence_waw,
                                    "market": m_key,
                                    "pick": pick_label,
                                    "odds": round(price, 2),
                                    "quality": q_score,
                                    "confidence": conf,
                                    "risk_tier": r_tier,
                                }
                event_legs = sorted(
                    best_for_selection.values(),
                    key=lambda x: (x["quality"], x["confidence"]),
                    reverse=True,
                )[:2]
                legs.extend(event_legs)
        except requests.RequestException as exc:
            logger.error("BÅÄd sieci przy pobieraniu %s: %s", sport_key, exc)
    legs.sort(key=lambda x: (x["quality"], x["confidence"]), reverse=True)
    return legs


def build_vip_coupons(
    session: str,
    min_start_waw: Optional[datetime] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    now_waw = datetime.now(WARSAW_TZ)
    date_str = now_waw.strftime("%Y-%m-%d")
    _, _, session_label = get_warsaw_session_window(session, min_start_waw=min_start_waw)
    cutoff_note = f" | Start po {min_start_waw.strftime('%H:%M')}" if min_start_waw is not None else ""
    header_lines = [
        f"PROFIT VIP | {session_label}{cutoff_note}",
        f"Data: {date_str} | 1j = {UNIT_VALUE_PLN:.0f} zÅ | Stawki: 1j-5j | Min. kurs kuponu: {MIN_COUPON_ODDS:.2f}",
        "Rynki: HANDI, UNDER/OVER, RESULT | Betclic Bez Podatku (balans AKO2 >= 50% vs SINGLE)",
        "-" * 38,
    ]
    if not ODDS_API_KEY:
        return [], "\n".join(header_lines + ["Brak klucza ODDS_API_KEY."])
    legs = fetch_raw_legs(session, min_start_waw=min_start_waw)
    if not legs:
        return [], "\n".join(
            header_lines + ["Brak peÅnowartoÅciowych selekcji speÅniajÄcych kryteria w tym oknie."]
        )
    used_event_ids: set[str] = set()
    coupons: List[Dict[str, Any]] = []
    single_pool = [
        leg for leg in legs
        if SINGLE_LEG_MIN_ODDS <= leg["odds"] <= SINGLE_LEG_MAX_ODDS and leg["quality"] >= 70.0
    ]
    ako_pool = [
        leg for leg in legs
        if AKO_LEG_MIN_ODDS <= leg["odds"] <= AKO_LEG_MAX_ODDS
    ]
    idx_s = 0
    idx_a1 = 0
    while len(coupons) < MAX_COUPONS_PER_SESSION:
        added_in_step = False
        pair: Optional[Tuple[Dict[str, Any], Dict[str, Any]]] = None
        for i in range(idx_a1, len(ako_pool)):
            l1 = ako_pool[i]
            if l1["event_id"] in used_event_ids:
                continue
            for j in range(i + 1, len(ako_pool)):
                l2 = ako_pool[j]
                if l2["event_id"] in used_event_ids or l2["event_id"] == l1["event_id"]:
                    continue
                comb = round(l1["odds"] * l2["odds"], 2)
                if MIN_COUPON_ODDS <= comb <= 3.60:
                    pair = (l1, l2)
                    idx_a1 = i + 1
                    break
            if pair:
                break
        if pair and (len(coupons) % 2 == 0 or idx_s >= len(single_pool)):
            l1, l2 = pair
            comb_odds = round(l1["odds"] * l2["odds"], 2)
            avg_q = round((l1["quality"] + l2["quality"]) / 2.0, 2)
            avg_c = round((l1["confidence"] + l2["confidence"]) / 2.0, 4)
            risk = "LOW RISK" if avg_q >= 78.0 and comb_odds <= 2.35 else "STANDARD"
            units = determine_stake_units(comb_odds, avg_c, avg_q, "AKO2")
            stake_pln = round(units * UNIT_VALUE_PLN, 2)
            ewk_pln = round(stake_pln * comb_odds, 2)
            qual_ako = is_qualifying_betclic_ako([l1, l2], "AKO2")
            used_event_ids.add(l1["event_id"])
            used_event_ids.add(l2["event_id"])
            coupons.append({
                "type": "AKO2",
                "legs": [l1, l2],
                "odds": comb_odds,
                "units": units,
                "stake_pln": stake_pln,
                "ewk_pln": ewk_pln,
                "confidence": avg_c,
                "quality": avg_q,
                "risk": risk,
                "betclic_qualifying_ako": qual_ako,
            })
            added_in_step = True
        if len(coupons) < MAX_COUPONS_PER_SESSION:
            single_leg: Optional[Dict[str, Any]] = None
            while idx_s < len(single_pool):
                cand = single_pool[idx_s]
                idx_s += 1
                if cand["event_id"] not in used_event_ids and cand["odds"] >= MIN_COUPON_ODDS:
                    single_leg = cand
                    break
            if single_leg:
                comb_odds = single_leg["odds"]
                units = determine_stake_units(comb_odds, single_leg["confidence"], single_leg["quality"], "SINGLE")
                stake_pln = round(units * UNIT_VALUE_PLN, 2)
                ewk_pln = round(stake_pln * comb_odds, 2)
                used_event_ids.add(single_leg["event_id"])
                coupons.append({
                    "type": "SINGLE",
                    "legs": [single_leg],
                    "odds": comb_odds,
                    "units": units,
                    "stake_pln": stake_pln,
                    "ewk_pln": ewk_pln,
                    "confidence": single_leg["confidence"],
                    "quality": single_leg["quality"],
                    "risk": single_leg["risk_tier"],
                    "betclic_qualifying_ako": False,
                })
                added_in_step = True
        if not added_in_step:
            break
    if len(coupons) < MIN_COUPONS_PER_SESSION:
        remaining = [leg for leg in legs if leg["event_id"] not in used_event_ids]
        for i in range(len(remaining)):
            if len(coupons) >= MIN_COUPONS_PER_SESSION:
                break
            for j in range(i + 1, len(remaining)):
                l1, l2 = remaining[i], remaining[j]
                if l1["event_id"] == l2["event_id"]:
                    continue
                comb_odds = round(l1["odds"] * l2["odds"], 2)
                if comb_odds >= MIN_COUPON_ODDS:
                    avg_q = round((l1["quality"] + l2["quality"]) / 2.0, 2)
                    avg_c = round((l1["confidence"] + l2["confidence"]) / 2.0, 4)
                    units = determine_stake_units(comb_odds, avg_c, avg_q, "AKO2")
                    stake_pln = round(units * UNIT_VALUE_PLN, 2)
                    ewk_pln = round(stake_pln * comb_odds, 2)
                    qual_ako = is_qualifying_betclic_ako([l1, l2], "AKO2")
                    used_event_ids.add(l1["event_id"])
                    used_event_ids.add(l2["event_id"])
                    coupons.append({
                        "type": "AKO2",
                        "legs": [l1, l2],
                        "odds": comb_odds,
                        "units": units,
                        "stake_pln": stake_pln,
                        "ewk_pln": ewk_pln,
                        "confidence": avg_c,
                        "quality": avg_q,
                        "risk": "STANDARD",
                        "betclic_qualifying_ako": qual_ako,
                    })
                    break
    if len(coupons) < MIN_COUPONS_PER_SESSION:
        return [], "\n".join(
            header_lines + [f"Znaleziono tylko {len(coupons)} peÅnowartoÅciowych kuponÃ³w (wymagane min. {MIN_COUPONS_PER_SESSION})."]
        )
    rebalance_betclic_balance(coupons)
    total_units = sum(c["units"] for c in coupons)
    total_stake = round(sum(c["stake_pln"] for c in coupons), 2)
    total_ewk = round(sum(c["ewk_pln"] for c in coupons), 2)
    ako_stake = round(sum(c["stake_pln"] for c in coupons if c.get("betclic_qualifying_ako")), 2)
    single_stake = round(sum(c["stake_pln"] for c in coupons if c["type"] == "SINGLE"), 2)
    ako_share_pct = round((ako_stake / total_stake) * 100.0, 1) if total_stake > 0 else 0.0
    tax_status = "BEZ PODATKU (AKO >= 50%)" if ako_share_pct >= 50.0 else "UWAGA: AKO < 50%"
    blocks: List[str] = list(header_lines)
    for idx, c in enumerate(coupons, start=1):
        conf_pct = int(round(c["confidence"] * 100))
        tax_tag = "AKO 0% TAX" if c.get("betclic_qualifying_ako") else "SOLO/BALANS"
        blocks.append(
            f"KUPON #{idx} [{c['type']}] | Stawka: {c['units']}j ({c['stake_pln']:.2f} zÅ) | {c['risk']} (~{conf_pct}%) | {tax_tag}"
        )
        for leg in c["legs"]:
            blocks.append(f"  * [{leg['time_waw']}] {leg['sport']}: {leg['match']}")
            blocks.append(f"    -> {leg['pick']} @ {leg['odds']:.2f}")
        blocks.append(f"  Kurs ÅÄczny: {c['odds']:.2f} | EWK: {c['ewk_pln']:.2f} zÅ")
        blocks.append("")
    blocks.append("-" * 38)
    blocks.append(
        f"PODSUMOWANIE SESJI: {len(coupons)} kupony | Stawka: {total_units}j ({total_stake:.2f} zÅ) | Suma EWK: {total_ewk:.2f} zÅ"
    )
    blocks.append(
        f"BALANS BETCLIC: AKO2 {ako_stake:.2f} zÅ vs SINGLE {single_stake:.2f} zÅ -> UdziaÅ AKO: {ako_share_pct:.1f}% ({tax_status})"
    )
    report = "\n".join(blocks).strip()
    LIFETIME_LEDGER["ako_qual_stake_pln"] = round(LIFETIME_LEDGER["ako_qual_stake_pln"] + ako_stake, 2)
    LIFETIME_LEDGER["single_stake_pln"] = round(LIFETIME_LEDGER["single_stake_pln"] + single_stake, 2)
    LIFETIME_LEDGER["sessions_count"] += 1
    SESSION_HISTORY.append({
        "timestamp_waw": now_waw.strftime("%Y-%m-%d %H:%M"),
        "session": session,
        "coupons_count": len(coupons),
        "total_units": total_units,
        "total_stake_pln": total_stake,
        "total_ewk_pln": total_ewk,
        "ako_stake_pln": ako_stake,
        "single_stake_pln": single_stake,
        "ako_share_pct": ako_share_pct,
    })
    return coupons, report


async def execute_session(
    bot: Any,
    session: str,
    reply_target: Optional[Update] = None,
    min_start_waw: Optional[datetime] = None,
) -> None:
    session_pl = "dziennÄ (07:00)" if session == "day" else "nocnÄ (22:00)"
    cutoff_info = f" (wydarzenia po {min_start_waw.strftime('%H:%M')} PL)" if min_start_waw is not None else ""
    if reply_target and reply_target.message:
        await reply_target.message.reply_text(
            f"AnalizujÄ rynki (HANDI, UNDER/OVER, RESULT | balans AKO/SINGLE) pod sesjÄ {session_pl}{cutoff_info}..."
        )
    coupons, report = build_vip_coupons(session, min_start_waw=min_start_waw)
    if reply_target and reply_target.message:
        await reply_target.message.reply_text(report)
    if CHANNEL_ID and coupons:
        try:
            await bot.send_message(chat_id=CHANNEL_ID, text=report)
        except Exception as exc:
            logger.error("BÅÄd wysyÅki na kanaÅ %s: %s", CHANNEL_ID, exc)
            if reply_target and reply_target.message:
                await reply_target.message.reply_text(
                    f"Uwaga: nie udaÅo siÄ wysÅaÄ na kanaÅ ({CHANNEL_ID}): {exc}"
                )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    msg = "\n".join([
        "PROFIT VIP â nowa generacja aktywna.",
        f"1j = {UNIT_VALUE_PLN:.0f} zÅ | Stawki: 1j-5j | Kupony: SINGLE i AKO2 (min. kurs {MIN_COUPON_ODDS:.2f})",
        "Rynki: HANDI, UNDER/OVER, RESULT | Betclic Bez Podatku (balans AKO >= 50%).",
        "Harmonogram PL: 07:00 (dzieÅ) oraz 22:00 (noc) â po 3-7 kuponÃ³w.",
        "Komendy: /dzien, /noc, /stats",
    ])
    await update.message.reply_text(msg)


async def dzien_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await execute_session(context.bot, "day", reply_target=update)


async def noc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await execute_session(context.bot, "night", reply_target=update)


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    tot_ako = LIFETIME_LEDGER["ako_qual_stake_pln"]
    tot_single = LIFETIME_LEDGER["single_stake_pln"]
    tot_all = tot_ako + tot_single
    tot_share = round((tot_ako / tot_all) * 100.0, 1) if tot_all > 0 else 0.0
    if not SESSION_HISTORY:
        msg = "\n".join([
            "Brak wygenerowanych sesji w bieÅ¼Äcym cyklu.",
            f"Konfiguracja: 1j = {UNIT_VALUE_PLN:.0f} zÅ | Zakres stawek: 1j-5j | Min. kurs kuponu: {MIN_COUPON_ODDS:.2f}",
            "Zasada Betclic Bez Podatku: >= 50% stawek na AKO2 (nogi >= 1.20) chroni SINGLE przed 6% podatkiem.",
        ])
        await update.message.reply_text(msg)
        return
    last = SESSION_HISTORY[-1]
    lines = [
        "PROFIT VIP â STATYSTYKI SESJI I BALANS BETCLIC",
        f"Ostatnia sesja: {last['timestamp_waw']} ({last['session']})",
        f"Liczba kuponÃ³w: {last['coupons_count']} (zakres 3-7)",
        f"Suma stawek sesji: {last['total_units']}j ({last['total_stake_pln']:.2f} zÅ) | Suma EWK: {last['total_ewk_pln']:.2f} zÅ",
        f"Balans sesji: AKO2 {last['ako_stake_pln']:.2f} zÅ vs SINGLE {last['single_stake_pln']:.2f} zÅ ({last['ako_share_pct']:.1f}% AKO)",
        f"ÅÄczny bilans w logu: AKO2 {tot_ako:.2f} zÅ / SINGLE {tot_single:.2f} zÅ ({tot_share:.1f}% AKO)",
    ]
    await update.message.reply_text("\n".join(lines))


async def scheduled_day_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.info("Uruchamiam automatycznÄ sesjÄ dziennÄ (07:00 PL)...")
    await execute_session(context.bot, "day", reply_target=None)


async def scheduled_night_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.info("Uruchamiam automatycznÄ sesjÄ nocnÄ (22:00 PL)...")
    await execute_session(context.bot, "night", reply_target=None)


async def startup_night_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    now_waw = datetime.now(WARSAW_TZ)
    cutoff_waw = parse_startup_cutoff_waw(now_waw, STARTUP_MIN_START_WAW)
    logger.info(
        "Uruchamiam startowÄ sesjÄ nocnÄ po wgraniu (wydarzenia po %s PL)...",
        cutoff_waw.strftime("%H:%M"),
    )
    await execute_session(context.bot, "night", reply_target=None, min_start_waw=cutoff_waw)


async def post_init(application: Any) -> None:
    jq = application.job_queue
    if jq is None:
        logger.warning("JobQueue nie jest dostÄpne â zainstaluj python-telegram-bot[job-queue].")
        return
    day_time_waw = datetime.now(WARSAW_TZ).replace(
        hour=DAY_SCHEDULE_HOUR, minute=DAY_SCHEDULE_MINUTE, second=0, microsecond=0
    )
    night_time_waw = datetime.now(WARSAW_TZ).replace(
        hour=NIGHT_SCHEDULE_HOUR, minute=NIGHT_SCHEDULE_MINUTE, second=0, microsecond=0
    )
    jq.run_daily(scheduled_day_job, time=day_time_waw.timetz(), name="vip_session_day_0700_waw")
    jq.run_daily(scheduled_night_job, time=night_time_waw.timetz(), name="vip_session_night_2200_waw")
    logger.info(
        "Zaplanowano sesje PL: dzieÅ %02d:%02d, noc %02d:%02d (Europe/Warsaw).",
        DAY_SCHEDULE_HOUR, DAY_SCHEDULE_MINUTE, NIGHT_SCHEDULE_HOUR, NIGHT_SCHEDULE_MINUTE,
    )
    if RUN_NIGHT_ON_STARTUP:
        jq.run_once(startup_night_job, when=1, name="vip_startup_night_session")


def main() -> None:
    if not TELEGRAM_TOKEN:
        raise RuntimeError("Brak TELEGRAM_TOKEN.")
    masked = f"{TELEGRAM_TOKEN[:12]}...{TELEGRAM_TOKEN[-5:]}" if len(TELEGRAM_TOKEN) > 17 else "INVALID"
    logger.info(
        "Start PROFIT VIP Gen.2 | token=%s | channel=%s | 1j=%.2f PLN | min_odds=%.2f | startup_night=%s (%s)",
        masked, CHANNEL_ID, UNIT_VALUE_PLN, MIN_COUPON_ODDS, RUN_NIGHT_ON_STARTUP, STARTUP_MIN_START_WAW,
    )
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("dzien", dzien_cmd))
    app.add_handler(CommandHandler("noc", noc_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
