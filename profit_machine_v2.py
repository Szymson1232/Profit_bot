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
logger = logging.getLogger("profit_machine_odrodzenie")

TELEGRAM_TOKEN: str = os.getenv(
    "TELEGRAM_TOKEN", "9258087483:AAG9x_sL222rEU9yn_M_07hwGKWZTgrhD8M"
).strip()
ODDS_API_KEY: str = os.getenv(
    "ODDS_API_KEY", "947ad3cd3933ce09ef91f5031b0c80f"
).strip()
CHANNEL_ID: str = os.getenv(
    "CHANNEL_ID", "-1004306783026"
).strip()

BANKROLL_PLN: float = float(os.getenv("BANKROLL_PLN", "250.0"))
UNIT_VALUE_PLN: float = float(os.getenv("UNIT_VALUE_PLN", "15.0"))
MIN_UNIT_STAKE: int = 1
MAX_UNIT_STAKE: int = 4
MIN_COUPON_ODDS: float = float(os.getenv("MIN_COUPON_ODDS", "2.00"))
PEWNIAK_LEG_MIN_ODDS: float = float(os.getenv("PEWNIAK_LEG_MIN_ODDS", "1.18"))
PEWNIAK_LEG_MAX_ODDS: float = float(os.getenv("PEWNIAK_LEG_MAX_ODDS", "1.52"))
MAX_AKO_LEGS: int = int(os.getenv("MAX_AKO_LEGS", "4"))
MIN_AKO_LEGS: int = int(os.getenv("MIN_AKO_LEGS", "2"))
MIN_COUPONS_PER_SESSION: int = 3
MAX_COUPONS_PER_SESSION: int = 6
RUN_DAY_ON_STARTUP: bool = os.getenv("RUN_DAY_ON_STARTUP", "true").strip().lower() in ("1", "true", "yes", "on")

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


def is_standard_line(point: Any) -> bool:
    """
    Oferta bez azjatyckich handicapÃ³w i azjatyckich sum:
    dopuszczamy tylko linie poÅÃ³wkowe (.5) lub peÅne liczby caÅkowite
    (wykluczamy Äwiartkowe koÅcÃ³wki typu .25 / .75).
    """
    if point is None:
        return True
    try:
        val = float(point)
    except (TypeError, ValueError):
        return False
    rem = abs(val) % 1.0
    return abs(rem - 0.0) < 1e-6 or abs(rem - 0.5) < 1e-6


def get_warsaw_session_window(session: str) -> Tuple[datetime, datetime, str]:
    now_waw = datetime.now(WARSAW_TZ)
    day_start_waw = now_waw.replace(hour=0, minute=0, second=0, microsecond=0)
    if session == "day":
        start_waw = day_start_waw + timedelta(hours=7)
        end_waw = day_start_waw + timedelta(hours=23, minutes=59)
        if now_waw > start_waw:
            start_waw = now_waw
        label = "SESJA DZIENNA (ODRODZENIE)"
    else:
        if now_waw.hour < 12:
            start_waw = max(now_waw, (day_start_waw - timedelta(days=1)) + timedelta(hours=21))
            end_waw = day_start_waw + timedelta(hours=7)
        else:
            start_waw = max(now_waw, day_start_waw + timedelta(hours=21))
            end_waw = day_start_waw + timedelta(days=1, hours=7)
        label = "SESJA NOCNA (ODRODZENIE)"
    return start_waw.astimezone(timezone.utc), end_waw.astimezone(timezone.utc), label


def format_market_pick(market_key: str, outcome: Dict[str, Any]) -> Optional[str]:
    raw_name = str(outcome.get("name", "")).strip()
    if not raw_name or is_draw_label(raw_name) or is_banned(raw_name):
        return None
    point = outcome.get("point")
    if not is_standard_line(point):
        return None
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


def compute_pewniak_score(
    market_key: str,
    price: float,
    point: Any,
    bookmakers_count: int,
) -> Tuple[float, float, str]:
    score = 66.0 + min(bookmakers_count * 1.5, 12.0)
    if price <= 1.32:
        score += 12.0
    elif price <= 1.40:
        score += 8.0
    else:
        score += 4.0
    if market_key == "h2h":
        score += 4.0
    elif market_key in ("spreads", "totals"):
        score += 2.0
    if market_key == "spreads" and point is not None:
        try:
            if float(point) > 0:
                score += 2.0
        except (TypeError, ValueError):
            pass
    score = max(45.0, min(97.0, score))
    implied_prob = 1.0 / max(price, 1.01)
    confidence = max(0.62, min(0.86, implied_prob + 0.05 + (score - 70.0) * 0.002))
    risk_tier = "PEWNIAK" if score >= 76.0 else "SOLIDNY"
    return round(score, 2), round(confidence, 4), risk_tier


def determine_stake_units(avg_confidence: float, avg_quality: float, legs_count: int) -> int:
    """Wagi jednostkowe (1j-5j) do proporcjonalnego podziaÅu peÅnej kwoty bankrollu."""
    weight = 1
    if avg_quality >= 84.0 and avg_confidence >= 0.78 and legs_count <= 3:
        weight = 4
    elif avg_quality >= 77.0 and avg_confidence >= 0.72:
        weight = 3
    elif avg_quality >= 70.0:
        weight = 2
    return max(MIN_UNIT_STAKE, min(5, weight))


def apply_full_bankroll_stakes(coupons: List[Dict[str, Any]], bankroll: float) -> None:
    """Rozdysponowuje caÅÄ kwotÄ bankrollu na kupony sesji proporcjonalnie do ich wag."""
    if not coupons or bankroll <= 0:
        return
    weights = [max(1, int(c.get("weight", c.get("units", 1)))) for c in coupons]
    total_w = sum(weights)
    raw_stakes = [round((bankroll * w) / total_w, 2) for w in weights]
    diff = round(bankroll - sum(raw_stakes), 2)
    best_idx = max(range(len(coupons)), key=lambda i: (coupons[i]["quality"], coupons[i]["confidence"]))
    raw_stakes[best_idx] = round(raw_stakes[best_idx] + diff, 2)
    for idx, c in enumerate(coupons):
        stake = max(1.0, raw_stakes[idx])
        c["stake_pln"] = stake
        c["units"] = round(stake / max(UNIT_VALUE_PLN, 1.0), 2)
        c["ewk_pln"] = round(stake * c["odds"], 2)


def is_qualifying_betclic_ako(legs: List[Dict[str, Any]]) -> bool:
    if len(legs) < 2:
        return False
    return all(float(leg.get("odds", 0.0)) >= 1.20 for leg in legs)


def rebalance_betclic_balance(coupons: List[Dict[str, Any]]) -> None:
    """
    Pilnuje balansu stawek miÄdzy kwalifikujÄcym AKO a SINGLE (>= 52% w AKO),
    aby utrzymaÄ warunki promocji Betclic Bez Podatku przy bezpiecznym bankrollu.
    """
    if not coupons:
        return
    for _ in range(8):
        ako_stake = sum(c["stake_pln"] for c in coupons if c.get("betclic_qualifying_ako"))
        single_stake = sum(c["stake_pln"] for c in coupons if c["type"] == "SINGLE")
        total = ako_stake + single_stake
        if total <= 0 or single_stake <= 0:
            break
        if (ako_stake / total) >= 0.52:
            break
        ako_list = [c for c in coupons if c.get("betclic_qualifying_ako") and c["units"] < MAX_UNIT_STAKE]
        if ako_list:
            best_ako = max(ako_list, key=lambda x: (x["quality"], x["confidence"]))
            best_ako["units"] += 1
            best_ako["stake_pln"] = round(best_ako["units"] * UNIT_VALUE_PLN, 2)
            best_ako["ewk_pln"] = round(best_ako["stake_pln"] * best_ako["odds"], 2)
            continue
        single_list = [c for c in coupons if c["type"] == "SINGLE" and c["units"] > MIN_UNIT_STAKE]
        if single_list:
            weak_single = min(single_list, key=lambda x: (x["quality"], x["confidence"]))
            weak_single["units"] -= 1
            weak_single["stake_pln"] = round(weak_single["units"] * UNIT_VALUE_PLN, 2)
            weak_single["ewk_pln"] = round(weak_single["stake_pln"] * weak_single["odds"], 2)
            continue
        break


def fetch_raw_legs(session: str) -> List[Dict[str, Any]]:
    start_utc, end_utc, _ = get_warsaw_session_window(session)
    legs: List[Dict[str, Any]] = []
    for sport_key in SPORT_KEYS:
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
                            if price < PEWNIAK_LEG_MIN_ODDS or price > PEWNIAK_LEG_MAX_ODDS:
                                continue
                            pick_label = format_market_pick(m_key, outcome)
                            if not pick_label:
                                continue
                            q_score, conf, r_tier = compute_pewniak_score(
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
                )[:1]
                legs.extend(event_legs)
        except requests.RequestException as exc:
            logger.error("BÅÄd sieci przy pobieraniu %s: %s", sport_key, exc)
    legs.sort(key=lambda x: (x["quality"], x["confidence"]), reverse=True)
    return legs


def _build_ako_from_pool(
    pool: List[Dict[str, Any]],
    used_event_ids: set[str],
    max_legs: int,
) -> Optional[List[Dict[str, Any]]]:
    chosen: List[Dict[str, Any]] = []
    prod = 1.0
    for leg in pool:
        if leg["event_id"] in used_event_ids:
            continue
        if len(chosen) >= max_legs:
            break
        chosen.append(leg)
        prod *= leg["odds"]
        if len(chosen) >= MIN_AKO_LEGS and prod >= MIN_COUPON_ODDS:
            return chosen
    return None


def build_vip_coupons(session: str) -> Tuple[List[Dict[str, Any]], str]:
    now_waw = datetime.now(WARSAW_TZ)
    date_str = now_waw.strftime("%Y-%m-%d")
    _, _, session_label = get_warsaw_session_window(session)
    header_lines = [
        f"PROFIT VIP | ETAP: ODRODZENIE | {session_label}",
        f"Data: {date_str} | PeÅna pula: {BANKROLL_PLN:.2f} zÅ | Min. kurs: {MIN_COUPON_ODDS:.2f}",
        "Selekcja: PEWNIAKI (1.18-1.52) w AKO (2-4 zdarzenia) + SINGLE | Bez azjatyckich linii",
        "-" * 42,
    ]
    if not ODDS_API_KEY:
        return [], "\n".join(header_lines + ["Brak klucza ODDS_API_KEY."])
    legs = fetch_raw_legs(session)
    if not legs:
        return [], "\n".join(
            header_lines + ["Brak pewniakÃ³w speÅniajÄcych kryteria w tym przedziale czasowym."]
        )
    used_event_ids: set[str] = set()
    coupons: List[Dict[str, Any]] = []
    while len(coupons) < MAX_COUPONS_PER_SESSION:
        ako_legs = _build_ako_from_pool(legs, used_event_ids, max_legs=MAX_AKO_LEGS)
        if ako_legs:
            comb_odds = round(1.0, 2)
            mult = 1.0
            for lg in ako_legs:
                mult *= lg["odds"]
                used_event_ids.add(lg["event_id"])
            comb_odds = round(mult, 2)
            avg_q = round(sum(lg["quality"] for lg in ako_legs) / len(ako_legs), 2)
            avg_c = round(sum(lg["confidence"] for lg in ako_legs) / len(ako_legs), 4)
            units = determine_stake_units(avg_c, avg_q, len(ako_legs))
            stake_pln = round(units * UNIT_VALUE_PLN, 2)
            ewk_pln = round(stake_pln * comb_odds, 2)
            qual_ako = is_qualifying_betclic_ako(ako_legs)
            coupons.append({
                "type": f"AKO{len(ako_legs)}",
                "legs": ako_legs,
                "odds": comb_odds,
                "weight": units,
                "units": units,
                "stake_pln": stake_pln,
                "ewk_pln": ewk_pln,
                "confidence": avg_c,
                "quality": avg_q,
                "risk": "PEWNIAKI AKO",
                "betclic_qualifying_ako": qual_ako,
            })
        single_cand: Optional[Dict[str, Any]] = None
        for lg in legs:
            if lg["event_id"] not in used_event_ids and lg["odds"] >= MIN_COUPON_ODDS:
                single_cand = lg
                break
        if single_cand and len(coupons) < MAX_COUPONS_PER_SESSION:
            used_event_ids.add(single_cand["event_id"])
            comb_odds = single_cand["odds"]
            units = determine_stake_units(single_cand["confidence"], single_cand["quality"], 1)
            stake_pln = round(units * UNIT_VALUE_PLN, 2)
            ewk_pln = round(stake_pln * comb_odds, 2)
            coupons.append({
                "type": "SINGLE",
                "legs": [single_cand],
                "odds": comb_odds,
                "weight": units,
                "units": units,
                "stake_pln": stake_pln,
                "ewk_pln": ewk_pln,
                "confidence": single_cand["confidence"],
                "quality": single_cand["quality"],
                "risk": single_cand["risk_tier"],
                "betclic_qualifying_ako": False,
            })
        elif not ako_legs:
            break
    if len(coupons) < MIN_COUPONS_PER_SESSION:
        return [], "\n".join(
            header_lines + [f"Znaleziono tylko {len(coupons)} peÅnowartoÅciowych kuponÃ³w (wymagane min. {MIN_COUPONS_PER_SESSION})."]
        )
    apply_full_bankroll_stakes(coupons, BANKROLL_PLN)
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
    blocks.append("-" * 42)
    blocks.append(
        f"PODSUMOWANIE SESJI: {len(coupons)} kupony | ÅÄczna stawka: {total_stake:.2f} zÅ (100% puli) | Suma EWK: {total_ewk:.2f} zÅ"
    )
    blocks.append(
        f"BALANS BETCLIC: AKO {ako_stake:.2f} zÅ vs SINGLE {single_stake:.2f} zÅ -> UdziaÅ AKO: {ako_share_pct:.1f}% ({tax_status})"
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
) -> None:
    session_pl = "dziennÄ" if session == "day" else "nocnÄ"
    if reply_target and reply_target.message:
        await reply_target.message.reply_text(
            f"ODRODZENIE (ALL-IN SESJA): rozdysponowujÄ caÅÄ kwotÄ {BANKROLL_PLN:.2f} zÅ na kupony (kurs >= {MIN_COUPON_ODDS:.2f}) pod sesjÄ {session_pl}..."
        )
    coupons, report = build_vip_coupons(session)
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
        "PROFIT VIP â ETAP: ODRODZENIE aktywny.",
        f"Bankroll: {BANKROLL_PLN:.0f} zÅ | 1j = {UNIT_VALUE_PLN:.0f} zÅ (1j-4j) | Min. kurs: {MIN_COUPON_ODDS:.2f}",
        "Pewniaki (1.18-1.52) w AKO (2-4 zdarzenia) + SINGLE | Bez azjatyckich linii.",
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
            f"Bankroll: {BANKROLL_PLN:.0f} zÅ | 1j = {UNIT_VALUE_PLN:.0f} zÅ | Min. kurs kuponu: {MIN_COUPON_ODDS:.2f}",
        ])
        await update.message.reply_text(msg)
        return
    last = SESSION_HISTORY[-1]
    lines = [
        "PROFIT VIP â ODRODZENIE | STATYSTYKI SESJI",
        f"Ostatnia sesja: {last['timestamp_waw']} ({last['session']})",
        f"Liczba kuponÃ³w: {last['coupons_count']} | Stawka: {last['total_units']}j ({last['total_stake_pln']:.2f} zÅ) | EWK: {last['total_ewk_pln']:.2f} zÅ",
        f"Balans Betclic: AKO {last['ako_stake_pln']:.2f} zÅ vs SINGLE {last['single_stake_pln']:.2f} zÅ ({last['ako_share_pct']:.1f}% AKO)",
        f"ÅÄczny bilans w logu: AKO {tot_ako:.2f} zÅ / SINGLE {tot_single:.2f} zÅ ({tot_share:.1f}% AKO)",
    ]
    await update.message.reply_text("\n".join(lines))


async def scheduled_day_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.info("Uruchamiam automatycznÄ sesjÄ dziennÄ (ODRODZENIE)...")
    await execute_session(context.bot, "day", reply_target=None)


async def scheduled_night_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.info("Uruchamiam automatycznÄ sesjÄ nocnÄ (ODRODZENIE)...")
    await execute_session(context.bot, "night", reply_target=None)


async def startup_day_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.info("Uruchamiam startowÄ sesjÄ dziennÄ po wgraniu (ODRODZENIE)...")
    await execute_session(context.bot, "day", reply_target=None)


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
    if RUN_DAY_ON_STARTUP:
        jq.run_once(startup_day_job, when=1, name="vip_startup_day_session")


def main() -> None:
    if not TELEGRAM_TOKEN:
        raise RuntimeError("Brak TELEGRAM_TOKEN.")
    masked = f"{TELEGRAM_TOKEN[:12]}...{TELEGRAM_TOKEN[-5:]}" if len(TELEGRAM_TOKEN) > 17 else "INVALID"
    logger.info(
        "Start PROFIT VIP ODRODZENIE | token=%s | channel=%s | bankroll=%.2f | 1j=%.2f | min_odds=%.2f",
        masked, CHANNEL_ID, BANKROLL_PLN, UNIT_VALUE_PLN, MIN_COUPON_ODDS,
    )
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("dzien", dzien_cmd))
    app.add_handler(CommandHandler("noc", noc_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
