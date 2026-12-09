import logging
import math
from datetime import datetime, timedelta, time
import pytz
import requests
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from config import (
    TELEGRAM_TOKEN,
    CHAT_ID,
    ODDS_API_KEY,
    BOT_NAME,
    TIMEZONE,
    UNIT_VALUE,
    DAY_SESSION_HOUR,
    DAY_SESSION_MINUTE,
    NIGHT_SESSION_HOUR,
    NIGHT_SESSION_MINUTE,
    RUN_ON_STARTUP,
    MIN_COUPON_ODDS,
    MIN_ODDS_AKO_LEG,
    MIN_ODDS_SINGLE,
    MAX_ODDS_SINGLE_LEG,
    MIN_COUPONS_PER_SESSION,
    MAX_COUPONS_PER_SESSION,
)
from database import (
    init_db,
    get_bankroll,
    session_already_sent,
    get_all_used_event_ids,
    save_session_coupons,
    get_pending_picks,
    update_pick_status,
    evaluate_pending_coupons,
    get_global_stats,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("BetonVIP")

TZ = pytz.timezone(TIMEZONE)

EXCLUDED_SPORT_PREFIXES = ("politics_", "entertainment_", "golf_")


def get_active_sports() -> list:
    url = "https://api.the-odds-api.com/v4/sports"
    resp = requests.get(url, params={"apiKey": ODDS_API_KEY}, timeout=15)
    resp.raise_for_status()
    sports = resp.json()

    valid = []
    for s in sports:
        key = s.get("key", "")
        if s.get("has_outrights"):
            continue
        if any(key.startswith(pref) for pref in EXCLUDED_SPORT_PREFIXES):
            continue
        valid.append(s)
    return valid


def get_session_window(session_type: str, now_pl: datetime):
    if session_type == "DAY":
        start_dt = max(
            now_pl + timedelta(minutes=15),
            now_pl.replace(hour=6, minute=15, second=0, microsecond=0),
        )
        end_dt = now_pl.replace(hour=21, minute=45, second=0, microsecond=0)
    else:
        base = now_pl if now_pl.hour >= 18 else now_pl - timedelta(days=1)
        start_dt = max(
            now_pl + timedelta(minutes=15),
            base.replace(hour=22, minute=15, second=0, microsecond=0),
        )
        end_dt = (base + timedelta(days=1)).replace(hour=5, minute=45, second=0, microsecond=0)
    return start_dt, end_dt


def format_point_str(pt: float, show_plus: bool = False) -> str:
    val_str = f"{pt:g}"
    if show_plus and pt > 0:
        return f"+{val_str}"
    return val_str


def analyze_event_quality(event: dict, sport_title: str) -> list:
    """
    Analizuje różnorodne rynki z oferty:
    - h2h (Results: 1 / 2)
    - spreads (Handicapy azjatyckie i punktowe: -1.5, +1.5, -4.5 itd.)
    - totals (Over / Under goli, punktów, gemów)
    - team_totals (Over / Under goli lub punktów konkretnej drużyny)
    """
    bookmakers = event.get("bookmakers", [])
    if len(bookmakers) < 3:
        return []

    home_team = event["home_team"]
    away_team = event["away_team"]
    candidates = []

    # 1. RYNKI RESULTS (H2H: 1 / 2)
    h2h_odds_map = {}
    for bm in bookmakers:
        for m in bm.get("markets", []):
            if m["key"] == "h2h":
                for out in m.get("outcomes", []):
                    h2h_odds_map.setdefault(out["name"], []).append(float(out["price"]))

    if len(h2h_odds_map) >= 2:
        avg_probs = {}
        median_prices = {}
        for outcome_name, prices in h2h_odds_map.items():
            if len(prices) < 3:
                continue
            med_p = sorted(prices)[len(prices) // 2]
            median_prices[outcome_name] = med_p
            avg_probs[outcome_name] = 1.0 / med_p

        total_implied = sum(avg_probs.values())
        if 1.00 <= total_implied <= 1.075 and len(avg_probs) == len(h2h_odds_map):
            for outcome_name, raw_prob in avg_probs.items():
                if outcome_name.lower() == "draw":
                    continue
                true_prob = raw_prob / total_implied
                best_price = median_prices[outcome_name]
                if MIN_ODDS_AKO_LEG <= best_price <= MAX_ODDS_SINGLE_LEG and true_prob >= 0.48:
                    p_list = h2h_odds_map[outcome_name]
                    spread = (max(p_list) - min(p_list)) / best_price
                    if spread <= 0.14:
                        ev_score = (true_prob * best_price) + (true_prob * 0.35) - (spread * 0.5)
                        candidates.append({
                            "event_id": event["id"],
                            "sport_key": event["sport_key"],
                            "sport_title": sport_title,
                            "home_team": home_team,
                            "away_team": away_team,
                            "commence_time": event["commence_time"],
                            "market": "h2h",
                            "market_label": "Result",
                            "selection": f"Wygrana: {outcome_name}",
                            "raw_outcome": outcome_name,
                            "point": None,
                            "odds": round(best_price, 2),
                            "true_prob": round(true_prob, 4),
                            "score": round(ev_score, 4),
                        })

    # 2. RYNKI HANDICAP (SPREADS)
    spreads_map = {}
    for bm in bookmakers:
        for m in bm.get("markets", []):
            if m["key"] == "spreads":
                for out in m.get("outcomes", []):
                    pt = out.get("point")
                    if pt is None:
                        continue
                    spreads_map.setdefault((out["name"], float(pt)), []).append(float(out["price"]))

    # Grupujemy po wartości bezwzględnej linii handicapu, aby sparować obie strony
    abs_lines = set(abs(k[1]) for k in spreads_map.keys())
    for abs_pt in abs_lines:
        # Szukamy pary (Home +pt / Away -pt) lub (Home -pt / Away +pt)
        for home_sign in (-1.0, 1.0):
            h_pt = round(home_sign * abs_pt, 2)
            a_pt = round(-home_sign * abs_pt, 2)
            h_prices = spreads_map.get((home_team, h_pt), [])
            a_prices = spreads_map.get((away_team, a_pt), [])
            if len(h_prices) < 3 or len(a_prices) < 3:
                continue

            med_h = sorted(h_prices)[len(h_prices) // 2]
            med_a = sorted(a_prices)[len(a_prices) // 2]
            imp_sum = (1.0 / med_h) + (1.0 / med_a)
            if 1.00 <= imp_sum <= 1.075:
                for team_name, pt_val, med_p, p_list in [
                    (home_team, h_pt, med_h, h_prices),
                    (away_team, a_pt, med_a, a_prices),
                ]:
                    true_prob = (1.0 / med_p) / imp_sum
                    if MIN_ODDS_AKO_LEG <= med_p <= MAX_ODDS_SINGLE_LEG and true_prob >= 0.49:
                        spread = (max(p_list) - min(p_list)) / med_p
                        if spread <= 0.13:
                            ev_score = (true_prob * med_p) + (true_prob * 0.36) - (spread * 0.5)
                            pt_txt = format_point_str(pt_val, show_plus=True)
                            candidates.append({
                                "event_id": event["id"],
                                "sport_key": event["sport_key"],
                                "sport_title": sport_title,
                                "home_team": home_team,
                                "away_team": away_team,
                                "commence_time": event["commence_time"],
                                "market": "spreads",
                                "market_label": "Handicap",
                                "selection": f"Handicap: {team_name} ({pt_txt})",
                                "raw_outcome": team_name,
                                "point": pt_val,
                                "odds": round(med_p, 2),
                                "true_prob": round(true_prob, 4),
                                "score": round(ev_score, 4),
                            })

    # 3. RYNKI OVER / UNDER (TOTALS)
    totals_map = {}
    for bm in bookmakers:
        for m in bm.get("markets", []):
            if m["key"] == "totals":
                for out in m.get("outcomes", []):
                    pt = out.get("point")
                    if pt is None:
                        continue
                    totals_map.setdefault((out["name"], float(pt)), []).append(float(out["price"]))

    lines = set(k[1] for k in totals_map.keys())
    for pt in lines:
        over_prices = totals_map.get(("Over", pt), [])
        under_prices = totals_map.get(("Under", pt), [])
        if len(over_prices) < 3 or len(under_prices) < 3:
            continue

        med_over = sorted(over_prices)[len(over_prices) // 2]
        med_under = sorted(under_prices)[len(under_prices) // 2]
        imp_sum = (1.0 / med_over) + (1.0 / med_under)

        if 1.00 <= imp_sum <= 1.07:
            for side, med_p, p_list in [("Over", med_over, over_prices), ("Under", med_under, under_prices)]:
                true_prob = (1.0 / med_p) / imp_sum
                if MIN_ODDS_AKO_LEG <= med_p <= MAX_ODDS_SINGLE_LEG and true_prob >= 0.49:
                    spread = (max(p_list) - min(p_list)) / med_p
                    if spread <= 0.12:
                        ev_score = (true_prob * med_p) + (true_prob * 0.36) - (spread * 0.5)
                        side_pl = "Over" if side == "Over" else "Under"
                        pt_txt = format_point_str(pt, show_plus=False)
                        candidates.append({
                            "event_id": event["id"],
                            "sport_key": event["sport_key"],
                            "sport_title": sport_title,
                            "home_team": home_team,
                            "away_team": away_team,
                            "commence_time": event["commence_time"],
                            "market": "totals",
                            "market_label": "Over/Under",
                            "selection": f"{side_pl} {pt_txt}",
                            "raw_outcome": side,
                            "point": pt,
                            "odds": round(med_p, 2),
                            "true_prob": round(true_prob, 4),
                            "score": round(ev_score, 4),
                        })

    # 4. RYNKI TEAM TOTALS (Over / Under drużyny)
    team_totals_map = {}
    for bm in bookmakers:
        for m in bm.get("markets", []):
            if m["key"] == "team_totals":
                for out in m.get("outcomes", []):
                    pt = out.get("point")
                    desc = out.get("description")  # Nazwa drużyny
                    if pt is None or not desc:
                        continue
                    team_totals_map.setdefault((desc, out["name"], float(pt)), []).append(float(out["price"]))

    tt_keys = set((k[0], k[2]) for k in team_totals_map.keys())
    for team_name, pt in tt_keys:
        over_prices = team_totals_map.get((team_name, "Over", pt), [])
        under_prices = team_totals_map.get((team_name, "Under", pt), [])
        if len(over_prices) < 3 or len(under_prices) < 3:
            continue

        med_over = sorted(over_prices)[len(over_prices) // 2]
        med_under = sorted(under_prices)[len(under_prices) // 2]
        imp_sum = (1.0 / med_over) + (1.0 / med_under)

        if 1.00 <= imp_sum <= 1.075:
            for side, med_p, p_list in [("Over", med_over, over_prices), ("Under", med_under, under_prices)]:
                true_prob = (1.0 / med_p) / imp_sum
                if MIN_ODDS_AKO_LEG <= med_p <= MAX_ODDS_SINGLE_LEG and true_prob >= 0.49:
                    spread = (max(p_list) - min(p_list)) / med_p
                    if spread <= 0.12:
                        ev_score = (true_prob * med_p) + (true_prob * 0.36) - (spread * 0.5)
                        pt_txt = format_point_str(pt, show_plus=False)
                        candidates.append({
                            "event_id": event["id"],
                            "sport_key": event["sport_key"],
                            "sport_title": sport_title,
                            "home_team": home_team,
                            "away_team": away_team,
                            "commence_time": event["commence_time"],
                            "market": "team_totals",
                            "market_label": "Team Over/Under",
                            "selection": f"{team_name} — {side} {pt_txt}",
                            "raw_outcome": f"{team_name}|{side}",
                            "point": pt,
                            "odds": round(med_p, 2),
                            "true_prob": round(true_prob, 4),
                            "score": round(ev_score, 4),
                        })

    if not candidates:
        return []

    # Z jednego meczu maksymalnie 1 najlepszy typ (brak duplikacji spotkań)
    candidates.sort(key=lambda x: x["score"], reverse=True)
    return [candidates[0]]


def fetch_quality_picks(session_type: str) -> list:
    now_pl = datetime.now(TZ)
    start_dt, end_dt = get_session_window(session_type, now_pl)
    if start_dt >= end_dt:
        return []

    used_events = get_all_used_event_ids()
    sports = get_active_sports()

    all_candidates = []
    priority_keywords = ("soccer", "basketball", "icehockey", "tennis", "americanfootball", "baseball")
    sports.sort(key=lambda s: 0 if any(k in s["key"] for k in priority_keywords) else 1)

    for sp in sports:
        sport_key = sp["key"]
        sport_title = sp["title"]
        try:
            url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds"
            params = {
                "apiKey": ODDS_API_KEY,
                "regions": "eu,uk",
                "markets": "h2h,spreads,totals,team_totals",
                "oddsFormat": "decimal",
                "commenceTimeFrom": start_dt.astimezone(pytz.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "commenceTimeTo": end_dt.astimezone(pytz.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            resp = requests.get(url, params=params, timeout=12)
            # Fallback jeśli dana niszowa liga nie obsługuje team_totals
            if resp.status_code == 422:
                params["markets"] = "h2h,spreads,totals"
                resp = requests.get(url, params=params, timeout=12)
            if resp.status_code != 200:
                continue

            events = resp.json()
            for ev in events:
                if ev["id"] in used_events:
                    continue
                best_for_event = analyze_event_quality(ev, sport_title)
                all_candidates.extend(best_for_event)
        except Exception as e:
            logger.warning(f"Błąd pobierania {sport_key}: {e}")
            continue

    all_candidates.sort(key=lambda x: x["score"], reverse=True)
    unique_picks = []
    seen_ids = set()
    for c in all_candidates:
        if c["event_id"] not in seen_ids:
            seen_ids.add(c["event_id"])
            unique_picks.append(c)

    return unique_picks


def assign_units(confidence_prob: float, is_ako: bool) -> int:
    if is_ako:
        if confidence_prob >= 0.54:
            return 4
        elif confidence_prob >= 0.45:
            return 3
        return 2
    else:
        if confidence_prob >= 0.68:
            return 5  # Gruba ryba 100 zł
        elif confidence_prob >= 0.60:
            return 4
        elif confidence_prob >= 0.54:
            return 3
        return 2


def pop_valid_ako2_pair(available: list) -> tuple:
    """
    Dobiera parę unikalnych zdarzeń z kursem łącznym >= MIN_COUPON_ODDS (1.80).
    Premiuje różnorodność rynków (np. Handicap + Over/Under lub Result + Handicap).
    """
    legs = [p for p in available if p["odds"] >= MIN_ODDS_AKO_LEG]
    best_pair = None
    best_pair_score = -1.0

    for i in range(len(legs)):
        for j in range(i + 1, len(legs)):
            a, b = legs[i], legs[j]
            combined_odds = round(a["odds"] * b["odds"], 2)
            if combined_odds >= MIN_COUPON_ODDS:
                diversity_bonus = 0.04 if a["market"] != b["market"] else 0.0
                pair_score = a["score"] + b["score"] + diversity_bonus
                if pair_score > best_pair_score:
                    best_pair_score = pair_score
                    best_pair = (a, b, combined_odds)

    if not best_pair:
        return None

    a, b, combined_odds = best_pair
    available.remove(a)
    available.remove(b)
    return a, b, combined_odds


def build_betclic_tax_free_coupons(picks: list) -> list:
    if len(picks) < 3:
        return []

    pool = list(picks)
    coupons = []

    # 1. Maksymalnie 2 kupony AKO2 o kursie łącznym >= 1.80
    for _ in range(2):
        pair_res = pop_valid_ako2_pair(pool)
        if not pair_res:
            break
        p1, p2, tot_odds = pair_res
        comb_prob = p1["true_prob"] * p2["true_prob"]
        units = assign_units(comb_prob, is_ako=True)
        stake = round(units * UNIT_VALUE, 2)
        coupons.append({
            "coupon_type": "AKO2",
            "picks": [p1, p2],
            "total_odds": tot_odds,
            "stake_units": units,
            "stake_pln": stake,
            "potential_win": round(stake * tot_odds, 2),
        })

    if not coupons:
        return []

    # 2. Kupony SINGLE wyłącznie z kursem >= 1.80
    valid_singles = [
        p for p in pool
        if MIN_ODDS_SINGLE <= p["odds"] <= MAX_ODDS_SINGLE_LEG
    ]
    max_singles = MAX_COUPONS_PER_SESSION - len(coupons)

    for sp in valid_singles[:max_singles]:
        pool.remove(sp)
        units = assign_units(sp["true_prob"], is_ako=False)
        stake = round(units * UNIT_VALUE, 2)
        coupons.append({
            "coupon_type": "SINGLE",
            "picks": [sp],
            "total_odds": sp["odds"],
            "stake_units": units,
            "stake_pln": stake,
            "potential_win": round(stake * sp["odds"], 2),
        })

    if len(coupons) < MIN_COUPONS_PER_SESSION:
        return []

    # 3. Gwarancja Betclic 0% podatku: suma stawek AKO2 >= suma stawek SINGLE
    ako_stake = sum(c["stake_pln"] for c in coupons if c["coupon_type"] == "AKO2")
    single_stake = sum(c["stake_pln"] for c in coupons if c["coupon_type"] == "SINGLE")

    if ako_stake < single_stake:
        for c in coupons:
            if c["coupon_type"] == "AKO2" and c["stake_units"] < 5:
                needed_units = math.ceil((single_stake - ako_stake) / UNIT_VALUE)
                add_u = min(5 - c["stake_units"], needed_units)
                c["stake_units"] += add_u
                c["stake_pln"] = round(c["stake_units"] * UNIT_VALUE, 2)
                c["potential_win"] = round(c["stake_pln"] * c["total_odds"], 2)
                ako_stake = sum(x["stake_pln"] for x in coupons if x["coupon_type"] == "AKO2")
                if ako_stake >= single_stake:
                    break

    final_coupons = [c for c in coupons if c["total_odds"] >= MIN_COUPON_ODDS]
    if len(final_coupons) < MIN_COUPONS_PER_SESSION:
        return []

    return final_coupons


def format_session_message(session_type: str, session_date: str, coupons: list) -> str:
    label = "SESJA DZIENNA (06:00)" if session_type == "DAY" else "SESJA NOCNA (22:00)"
    bankroll = get_bankroll()
    total_stake = sum(c["stake_pln"] for c in coupons)
    ako_stake = sum(c["stake_pln"] for c in coupons if c["coupon_type"] == "AKO2")
    ako_pct = round((ako_stake / total_stake) * 100, 1) if total_stake > 0 else 0

    lines = [
        f"🧠 <b>{BOT_NAME} | {label}</b>",
        f"📅 Data: <b>{session_date}</b> | Bankroll: <b>{bankroll:.2f} zł</b>",
        f"🛡 Betclic Bez Podatku: <b>{ako_pct}% stawek w AKO2</b> | Min. kurs: <b>{MIN_COUPON_ODDS:.2f}</b>
",
    ]

    for idx, c in enumerate(coupons, start=1):
        tag = "🔥 GRUBA RYBA" if c["stake_units"] == 5 else ("💎 QUALITY" if c["stake_units"] == 4 else "🎯 STANDARD")
        lines.append(
            f"<b>KUPON #{idx} [{c['coupon_type']}] — {c['stake_units']}j ({c['stake_pln']:.0f} zł)</b> | {tag}"
        )
        for p in c["picks"]:
            dt_utc = datetime.fromisoformat(p["commence_time"].replace("Z", "+00:00"))
            dt_pl = dt_utc.astimezone(TZ).strftime("%H:%M")
            lines.append(
                f"  • [{dt_pl}] <i>{p['sport_title']}</i>: <b>{p['home_team']} vs {p['away_team']}</b>
"
                f"    👉 [{p['market_label']}] <b>{p['selection']}</b> @ <b>{p['odds']:.2f}</b>"
            )
        lines.append(
            f"  💰 Kurs łączny: <b>{c['total_odds']:.2f}</b> | EWK (0% podatku): <b>{c['potential_win']:.2f} zł</b>
"
        )

    lines.append(f"📊 Łącznie w grze: <b>{total_stake:.0f} zł</b> ({int(total_stake // UNIT_VALUE)}j)")
    return "
".join(lines)


async def run_session(context: ContextTypes.DEFAULT_TYPE, session_type: str, force: bool = False):
    now_pl = datetime.now(TZ)
    session_date = now_pl.strftime("%Y-%m-%d")

    if not force and session_already_sent(session_date, session_type):
        logger.info(f"Sesja {session_type} na {session_date} już wysłana – pomijam.")
        return

    picks = fetch_quality_picks(session_type)
    coupons = build_betclic_tax_free_coupons(picks)

    if not coupons:
        await context.bot.send_message(
            chat_id=CHAT_ID,
            text=f"⚠️ <b>{BOT_NAME}</b>: Brak wystarczającej liczby pewnych spotkań spełniających kurs min. {MIN_COUPON_ODDS:.2f} oraz rygor jakościowy na sesję {session_type}. Czekamy na kolejną turę.",
            parse_mode="HTML",
        )
        return

    save_session_coupons(session_date, session_type, coupons)
    msg = format_session_message(session_type, session_date, coupons)
    await context.bot.send_message(chat_id=CHAT_ID, text=msg, parse_mode="HTML")


async def check_and_settle_results(context: ContextTypes.DEFAULT_TYPE):
    pending = get_pending_picks()
    if not pending:
        return

    sport_keys = set(p["sport_key"] for p in pending)
    completed_events = {}

    for sk in sport_keys:
        try:
            url = f"https://api.the-odds-api.com/v4/sports/{sk}/scores"
            resp = requests.get(
                url,
                params={"apiKey": ODDS_API_KEY, "daysFrom": 2},
                timeout=12,
            )
            if resp.status_code == 200:
                for ev in resp.json():
                    if ev.get("completed"):
                        completed_events[ev["id"]] = ev
        except Exception as e:
            logger.warning(f"Błąd pobierania wyników {sk}: {e}")

    for p in pending:
        ev = completed_events.get(p["event_id"])
        if not ev or not ev.get("scores"):
            continue

        scores = {s["name"]: float(s["score"]) for s in ev["scores"]}
        home_score = scores.get(p["home_team"])
        away_score = scores.get(p["away_team"])
        if home_score is None or away_score is None:
            continue

        score_str = f"{int(home_score)}:{int(away_score)}"
        status = "VOID"

        if p["market"] == "h2h":
            winner = p["home_team"] if home_score > away_score else (p["away_team"] if away_score > home_score else "Draw")
            target_team = p.get("raw_outcome") or ""
            if target_team == winner:
                status = "WON"
            elif p["home_team"] in p["selection"] and winner == p["home_team"]:
                status = "WON"
            elif p["away_team"] in p["selection"] and winner == p["away_team"]:
                status = "WON"
            else:
                status = "LOST"

        elif p["market"] == "spreads":
            pt = float(p["point"])
            target_team = p.get("raw_outcome") or ""
            if target_team == p["home_team"] or p["home_team"] in p["selection"]:
                adj_score = home_score + pt
                opp_score = away_score
            else:
                adj_score = away_score + pt
                opp_score = home_score

            if adj_score == opp_score:
                status = "VOID"
            elif adj_score > opp_score:
                status = "WON"
            else:
                status = "LOST"

        elif p["market"] == "totals":
            total_goals = home_score + away_score
            pt = float(p["point"])
            if total_goals == pt:
                status = "VOID"
            elif p.get("raw_outcome") == "Over" or "Over" in p["selection"]:
                status = "WON" if total_goals > pt else "LOST"
            else:
                status = "WON" if total_goals < pt else "LOST"

        elif p["market"] == "team_totals":
            pt = float(p["point"])
            raw = p.get("raw_outcome") or ""
            if "|" in raw:
                t_name, side = raw.split("|", 1)
            else:
                t_name = p["home_team"] if p["home_team"] in p["selection"] else p["away_team"]
                side = "Over" if "Over" in p["selection"] else "Under"

            team_goals = home_score if t_name == p["home_team"] else away_score
            if team_goals == pt:
                status = "VOID"
            elif side == "Over":
                status = "WON" if team_goals > pt else "LOST"
            else:
                status = "WON" if team_goals < pt else "LOST"

        update_pick_status(p["id"], status, score_str)

    settled_coupons = evaluate_pending_coupons()
    if settled_coupons:
        stats = get_global_stats()
        for c in settled_coupons:
            icon = "✅ WYGRANY" if c["status"] == "WON" else ("🔄 ZWROT" if c["status"] == "VOID" else "❌ PRZEGRANY")
            picks_lines = "
".join(
                [
                    f"  • {pk['home_team']} vs {pk['away_team']} ({pk['result_score']}) -> {pk['selection']} [{pk['status']}]"
                    for pk in c["picks"]
                ]
            )
            msg = (
                f"🏁 <b>ROZLICZENIE KUPONU #{c['id']} [{c['coupon_type']}] — {icon}</b>
"
                f"{picks_lines}
"
                f"💵 Stawka: <b>{c['stake_pln']:.0f} zł</b> | Wynik kuponu: <b>{c['profit_pln']:+.2f} zł</b>
"
                f"🏦 Aktualny Bankroll: <b>{c['new_bankroll']:.2f} zł</b>

"
                f"📈 <b>STATYSTYKI PICKÓW (WSZYSTKIE):</b>
"
                f"  • Trafione: <b>{stats['won_picks']}</b> | Nietrafione: <b>{stats['lost_picks']}</b> | Zwroty: <b>{stats['void_picks']}</b>
"
                f"  • Skuteczność picków: <b>{stats['win_rate']}%</b> | Zysk netto: <b>{stats['net_profit']:+.2f} zł</b> (ROI: {stats['roi']}%)"
            )
            await context.bot.send_message(chat_id=CHAT_ID, text=msg, parse_mode="HTML")


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    stats = get_global_stats()
    msg = (
        f"📊 <b>{BOT_NAME} — PODSUMOWANIE GLOBALNE</b>

"
        f"🏦 Bankroll: <b>{stats['bankroll']:.2f} zł</b> (Start: 500.00 zł)
"
        f"💰 Zysk / Strata: <b>{stats['net_profit']:+.2f} zł</b> (ROI: <b>{stats['roi']}%</b>)

"
        f"🎯 <b>Statystyki wszystkich picków:</b>
"
        f"  • Trafione (WON): <b>{stats['won_picks']}</b>
"
        f"  • Nietrafione (LOST): <b>{stats['lost_picks']}</b>
"
        f"  • Zwroty (VOID): <b>{stats['void_picks']}</b>
"
        f"  • W grze (PENDING): <b>{stats['pending_picks']}</b>
"
        f"  • Skuteczność: <b>{stats['win_rate']}%</b>

"
        f"🛡 Udział AKO w stawkach (Betclic 0%): <b>{stats['ako_share']}%</b>"
    )
    await update.message.reply_text(msg, parse_mode="HTML")


async def cmd_sesja_dzien(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⏳ Analizuję pełną ofertę (Results, Handicapy, Over/Under) na sesję dzienną...")
    await run_session(context, "DAY", force=True)


async def cmd_sesja_noc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⏳ Analizuję pełną ofertę (Results, Handicapy, Over/Under) na sesję nocną...")
    await run_session(context, "NIGHT", force=True)


async def startup_job(context: ContextTypes.DEFAULT_TYPE):
    if not RUN_ON_STARTUP:
        return
    now_pl = datetime.now(TZ)
    if now_pl.hour < 21:
        await run_session(context, "DAY", force=False)


def main():
    init_db()
    app = Application.builder().token(TELEGRAM_TOKEN).build()

    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("dzien", cmd_sesja_dzien))
    app.add_handler(CommandHandler("noc", cmd_sesja_noc))

    jq = app.job_queue

    jq.run_daily(
        lambda ctx: run_session(ctx, "DAY", force=False),
        time=time(hour=DAY_SESSION_HOUR, minute=DAY_SESSION_MINUTE, tzinfo=TZ),
        name="day_session",
    )

    jq.run_daily(
        lambda ctx: run_session(ctx, "NIGHT", force=False),
        time=time(hour=NIGHT_SESSION_HOUR, minute=NIGHT_SESSION_MINUTE, tzinfo=TZ),
        name="night_session",
    )

    jq.run_repeating(check_and_settle_results, interval=1200, first=60, name="settle_results")
    jq.run_once(startup_job, when=5)

    logger.info("Beton VIP uruchomiony!")
    app.run_polling()


if __name__ == "__main__":
    main()
