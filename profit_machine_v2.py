#!/usr/bin/env python3
"""
BETON VIP - Zautomatyzowany silnik selekcji i rozliczania kuponow pod Betclic (0% podatku).
Wersja v4.0 (SHARP SNIPER TUNED):
- Odblokowanie zbyt restrykcyjnych progow (marza, liczba bukmacherow na rynek, spread, EV, horyzont czasowy),
  ktore powodowaly puste wyniki przy odpalaniu /noc i /dzien.
- Zachowanie czystej puli 4 dyscyplin (Tenis, Hokej, Koszykowka w tym NBA/NCAA bez NBL, Futbol Amerykanski),
  czyste linie polowkowe .5, limity blowoutow, 1 najlepszy pick na mecz oraz kupony hybrydowe AKO2 + SINGLE.
"""

import logging
import os
import sqlite3
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# ==============================================================================
# KONFIGURACJA I STALE
# ==============================================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("BetonVIP")

TZ_WARSAW = ZoneInfo("Europe/Warsaw")

TELEGRAM_TOKEN = (
    os.getenv("TELEGRAM_TOKEN")
    or os.getenv("BOT_TOKEN")
    or "9258087483:AAG9x_sL222rEU9yn_M_07hwGKWZTgrhD8M"
).strip()
CHAT_ID = (
    os.getenv("CHANNEL_ID")
    or os.getenv("CHAT_ID")
    or os.getenv("TELEGRAM_CHAT_ID")
    or "-1004306783026"
).strip()
ODDS_API_KEY = (
    os.getenv("ODDS_API_KEY")
    or "1078f6552ddf0321a904123b62f3033d"
).strip()
DB_PATH = os.getenv("DB_PATH", "beton_vip.db").strip()

START_BANKROLL = float(os.getenv("START_BANKROLL", "500.0"))
INITIAL_PNL_OFFSET = float(os.getenv("INITIAL_PNL_OFFSET", "-330.0"))
GOAL_BANKROLL = float(os.getenv("GOAL_BANKROLL", "3000.0"))
UNIT_VALUE = float(os.getenv("UNIT_VALUE", "20.0"))  # 1j = 20 zl -> 1j-5j = 20-100 zl
MIN_COUPON_ODDS = float(os.getenv("MIN_COUPON_ODDS", "1.70"))
MIN_LEG_ODDS = float(os.getenv("MIN_LEG_ODDS", "1.15"))
MAX_LEG_ODDS = float(os.getenv("MAX_LEG_ODDS", "4.00"))
MIN_AKO_STAKE_SHARE = float(os.getenv("MIN_AKO_STAKE_SHARE", "0.50"))

# ==============================================================================
# FILTRY QUALITY PICKOW (DOSTROJONE POD REALNE KURSY I MARZE NA THE ODDS API)
# ==============================================================================
MIN_BOOKMAKERS_PER_MARKET = int(os.getenv("MIN_BOOKMAKERS_PER_MARKET", "1"))

MAX_H2H_IMPLIED_SUM = float(os.getenv("MAX_H2H_IMPLIED_SUM", "1.16"))
MAX_MARKET_IMPLIED_SUM = float(os.getenv("MAX_MARKET_IMPLIED_SUM", "1.18"))

MIN_H2H_TRUE_PROB = float(os.getenv("MIN_H2H_TRUE_PROB", "0.35"))
MIN_MARKET_TRUE_PROB = float(os.getenv("MIN_MARKET_TRUE_PROB", "0.35"))

MAX_MARKET_SPREAD = float(os.getenv("MAX_MARKET_SPREAD", "0.60"))
MIN_EDGE_EV = float(os.getenv("MIN_EDGE_EV", "-0.12"))

# Maksymalne rozmiary handicapow (odcinamy tylko skrajne blowouty)
MAX_ABS_SPREAD_BASKETBALL = float(os.getenv("MAX_ABS_SPREAD_BASKETBALL", "20.5"))
MAX_ABS_SPREAD_ICEHOCKEY = float(os.getenv("MAX_ABS_SPREAD_ICEHOCKEY", "4.5"))
MAX_ABS_SPREAD_FOOTBALL = float(os.getenv("MAX_ABS_SPREAD_FOOTBALL", "20.5"))
MAX_ABS_SPREAD_TENNIS = float(os.getenv("MAX_ABS_SPREAD_TENNIS", "8.5"))

SHARP_BOOKMAKERS = {
    "pinnacle",
    "betfair_ex_eu",
    "betfair_ex_uk",
    "matchbook",
    "smarkets",
    "lowvig",
    "betonlineag",
    "williamhill",
    "bet365",
    "unibet_eu",
    "unibet_uk",
}

# Wybrane dyscypliny (bez pilki noznej / soccer): Koszykowka, Hokej, Futbol Amerykanski
ALLOWED_SPORT_PREFIXES = (
    "basketball_",
    "icehockey_",
    "americanfootball_",
)

# Wycinamy tylko australijski kosz NBL (oraz ew. mecze pokazowe/all-star)
EXCLUDED_SPORT_KEYS = {
    "basketball_nbl",
}

EXCLUDED_SUBSTRINGS = (
    "nbl",
    "exhibition",
    "preseason",
    "all_star",
)

FALLBACK_SPORTS = [
    "basketball_nba",
    "basketball_ncaab",
    "basketball_wncaab",
    "basketball_euroleague",
    "icehockey_nhl",
    "icehockey_sweden_hockey_league",
    "icehockey_liiga",
    "americanfootball_nfl",
    "americanfootball_ncaaf",
]


def get_sport_category(sport_key: str) -> str:
    return sport_key.split("_", 1)[0].lower()


def is_sport_allowed(sport_key: str) -> bool:
    sk = sport_key.strip().lower()
    if not sk or sk in EXCLUDED_SPORT_KEYS:
        return False
    if any(sub in sk for sub in EXCLUDED_SUBSTRINGS):
        return False
    return sk.startswith(ALLOWED_SPORT_PREFIXES)


async def get_active_sports_list(client: httpx.AsyncClient) -> List[str]:
    raw = os.getenv("ODDS_SPORTS", "").strip()
    if raw:
        custom = [s.strip() for s in raw.split(",") if s.strip() and is_sport_allowed(s)]
        if custom:
            return custom

    if not ODDS_API_KEY:
        return [s for s in FALLBACK_SPORTS if is_sport_allowed(s)]

    url = "https://api.the-odds-api.com/v4/sports"
    try:
        resp = await client.get(url, params={"apiKey": ODDS_API_KEY}, timeout=15.0)
        if resp.status_code == 200:
            items = resp.json()
            if isinstance(items, list):
                active = [
                    it["key"]
                    for it in items
                    if it.get("active") and it.get("key") and is_sport_allowed(it["key"])
                ]
                if active:
                    return active
    except Exception as exc:
        logger.warning("Nie udalo sie pobrac dynamicznej listy sportow: %s", exc)

    return [s for s in FALLBACK_SPORTS if is_sport_allowed(s)]


def is_clean_half_line(point: float) -> bool:
    frac = round(abs(point) % 1.0, 2)
    return frac == 0.5


def is_spread_within_cap(sport_cat: str, point: float) -> bool:
    ap = abs(point)
    if sport_cat == "basketball":
        return ap <= MAX_ABS_SPREAD_BASKETBALL
    if sport_cat == "icehockey":
        return ap <= MAX_ABS_SPREAD_ICEHOCKEY
    if sport_cat == "americanfootball":
        return ap <= MAX_ABS_SPREAD_FOOTBALL
    if sport_cat == "tennis":
        return ap <= MAX_ABS_SPREAD_TENNIS
    return True


# ==============================================================================
# BAZA DANYCH SQLITE
# ==============================================================================
def get_db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_type TEXT NOT NULL,
            session_date TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(session_type, session_date)
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS coupons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_type TEXT NOT NULL,
            session_date TEXT NOT NULL,
            coupon_type TEXT NOT NULL,
            stake_units REAL NOT NULL,
            stake_pln REAL NOT NULL,
            total_odds REAL NOT NULL,
            potential_return_pln REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING',
            pnl_pln REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL,
            settled_at TEXT
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS picks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            coupon_id INTEGER NOT NULL,
            event_id TEXT NOT NULL,
            sport_key TEXT NOT NULL,
            match_title TEXT NOT NULL,
            commence_time TEXT NOT NULL,
            market_key TEXT NOT NULL,
            selection_label TEXT NOT NULL,
            point REAL,
            odds REAL NOT NULL,
            true_prob REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING',
            FOREIGN KEY (coupon_id) REFERENCES coupons(id)
        )
        """
    )

    effective_start_bankroll = max(0.0, START_BANKROLL + INITIAL_PNL_OFFSET)
    existing_br = cur.execute("SELECT value FROM state WHERE key = 'bankroll'").fetchone()
    settled_cnt = cur.execute("SELECT COUNT(*) AS c FROM coupons WHERE status != 'PENDING'").fetchone()["c"]
    if existing_br is None:
        cur.execute(
            "INSERT INTO state (key, value) VALUES ('bankroll', ?)",
            (f"{effective_start_bankroll:.2f}",),
        )
    elif float(existing_br["value"]) == START_BANKROLL and settled_cnt == 0:
        cur.execute(
            "UPDATE state SET value = ? WHERE key = 'bankroll'",
            (f"{effective_start_bankroll:.2f}",),
        )
    conn.commit()
    conn.close()


def get_bankroll() -> float:
    conn = get_db_connection()
    row = conn.execute("SELECT value FROM state WHERE key = 'bankroll'").fetchone()
    conn.close()
    if not row:
        return START_BANKROLL
    return float(row["value"])


def set_bankroll(amount: float) -> None:
    conn = get_db_connection()
    conn.execute(
        "INSERT OR REPLACE INTO state (key, value) VALUES ('bankroll', ?)",
        (f"{max(0.0, amount):.2f}",),
    )
    conn.commit()
    conn.close()


def session_already_sent(session_type: str, session_date: str) -> bool:
    conn = get_db_connection()
    row = conn.execute(
        "SELECT 1 FROM sessions WHERE session_type = ? AND session_date = ?",
        (session_type, session_date),
    ).fetchone()
    conn.close()
    return row is not None


def mark_session_sent(session_type: str, session_date: str) -> None:
    conn = get_db_connection()
    conn.execute(
        "INSERT OR IGNORE INTO sessions (session_type, session_date, created_at) VALUES (?, ?, ?)",
        (session_type, session_date, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()


def get_used_event_ids(session_type: Optional[str] = None, session_date: Optional[str] = None, force: bool = False) -> set:
    conn = get_db_connection()
    if force and session_type and session_date:
        rows = conn.execute(
            """
            SELECT DISTINCT p.event_id
            FROM picks p
            JOIN coupons c ON p.coupon_id = c.id
            WHERE c.status = 'PENDING' AND c.session_type = ? AND c.session_date = ?
            """,
            (session_type, session_date),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT DISTINCT event_id FROM picks WHERE status = 'PENDING'"
        ).fetchall()
    conn.close()
    return {r["event_id"] for r in rows}


# ==============================================================================
# POBIERANIE KURSOW I WYNIKOW Z THE ODDS API
# ==============================================================================
async def fetch_sport_odds(client: httpx.AsyncClient, sport_key: str) -> List[Dict[str, Any]]:
    if not ODDS_API_KEY:
        return []

    url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds"
    full_markets = "h2h,spreads,totals,team_totals"
    fallback_markets = "h2h,spreads,totals"

    for markets in (full_markets, fallback_markets):
        params = {
            "apiKey": ODDS_API_KEY,
            "regions": "eu,uk,us",
            "markets": markets,
            "oddsFormat": "decimal",
            "dateFormat": "iso",
        }
        try:
            resp = await client.get(url, params=params, timeout=15.0)
            if resp.status_code == 422 and markets == full_markets:
                continue
            if resp.status_code != 200:
                logger.warning("Odds API %s (%s): status %s", sport_key, markets, resp.status_code)
                return []
            data = resp.json()
            return data if isinstance(data, list) else []
        except Exception as exc:
            logger.warning("Blad pobierania kursow dla %s (%s): %s", sport_key, markets, exc)
            return []
    return []


async def collect_candidates(
    session_type: str, session_date: str, force: bool = False
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    now_utc = datetime.now(timezone.utc)
    now_warsaw = now_utc.astimezone(TZ_WARSAW)

    horizon_hours = 48
    used_events = get_used_event_ids(session_type=session_type, session_date=session_date, force=force)
    candidates: List[Dict[str, Any]] = []
    stats = {
        "sports": 0,
        "raw_events": 0,
        "skipped_used": 0,
        "skipped_time": 0,
        "in_window": 0,
    }

    async with httpx.AsyncClient() as client:
        sports = await get_active_sports_list(client)
        stats["sports"] = len(sports)
        logger.info("Skanowane ligi/turnieje (%d): %s", len(sports), ", ".join(sports))

        for sport_key in sports:
            if not is_sport_allowed(sport_key):
                continue
            events = await fetch_sport_odds(client, sport_key)
            stats["raw_events"] += len(events)
            for ev in events:
                event_id = ev.get("id")
                if not event_id:
                    continue
                if event_id in used_events:
                    stats["skipped_used"] += 1
                    continue

                commence_str = ev.get("commence_time")
                if not commence_str:
                    continue
                try:
                    commence_dt = datetime.fromisoformat(commence_str.replace("Z", "+00:00"))
                except ValueError:
                    continue

                if commence_dt <= now_utc + timedelta(minutes=5) or commence_dt > now_utc + timedelta(hours=horizon_hours):
                    stats["skipped_time"] += 1
                    continue

                stats["in_window"] += 1
                home_team = ev.get("home_team", "Home")
                away_team = ev.get("away_team", "Away")
                match_title = f"{home_team} vs {away_team}"
                local_kickoff = commence_dt.astimezone(TZ_WARSAW).strftime("%H:%M")

                bookmakers = ev.get("bookmakers") or []
                if len(bookmakers) < MIN_BOOKMAKERS_PER_MARKET:
                    continue

                ev_candidates = evaluate_event_markets(
                    event_id=event_id,
                    sport_key=sport_key,
                    home_team=home_team,
                    away_team=away_team,
                    match_title=match_title,
                    commence_time=commence_str,
                    local_kickoff=local_kickoff,
                    bookmakers=bookmakers,
                )
                candidates.extend(ev_candidates)

    candidates.sort(key=lambda c: c["quality_index"], reverse=True)
    logger.info(
        "Sesja %s (%s): sporty=%d, mecze=%d, w_oknie=%d, uzyte=%d, kandydaci=%d",
        session_type,
        now_warsaw.strftime("%Y-%m-%d %H:%M"),
        stats["sports"],
        stats["raw_events"],
        stats["in_window"],
        stats["skipped_used"],
        len(candidates),
    )
    return candidates, stats


def compute_weighted_market_odds(quotes: List[Tuple[str, float]]) -> Tuple[float, float, int]:
    weighted_sum = 0.0
    total_weight = 0.0
    sharp_count = 0
    prices_only = sorted(p for _, p in quotes)

    for bm_key, price in quotes:
        is_sharp = bm_key.lower() in SHARP_BOOKMAKERS
        w = 2.0 if is_sharp else 1.0
        if is_sharp:
            sharp_count += 1
        weighted_sum += price * w
        total_weight += w

    w_avg = weighted_sum / total_weight if total_weight > 0 else prices_only[0]
    idx = min(len(prices_only) - 1, int(len(prices_only) * 0.60))
    ref_odds = prices_only[idx]
    return w_avg, ref_odds, sharp_count


def evaluate_event_markets(
    event_id: str,
    sport_key: str,
    home_team: str,
    away_team: str,
    match_title: str,
    commence_time: str,
    local_kickoff: str,
    bookmakers: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    sport_cat = get_sport_category(sport_key)

    # 1. Rynek H2H (2-drogowy, bez remisow)
    h2h_quotes: Dict[str, List[Tuple[str, float]]] = {}
    for bm in bookmakers:
        bm_key = str(bm.get("key") or "")
        for mkt in bm.get("markets") or []:
            if mkt.get("key") != "h2h":
                continue
            for out in mkt.get("outcomes") or []:
                name = out.get("name")
                price = out.get("price")
                if not name or not isinstance(price, (int, float)) or price <= 1.01:
                    continue
                if name.strip().lower() == "draw":
                    continue
                h2h_quotes.setdefault(name, []).append((bm_key, float(price)))

    if len(h2h_quotes) == 2:
        stats_by_side: Dict[str, Tuple[float, float, int, List[float]]] = {}
        for outcome_name, q_list in h2h_quotes.items():
            if len(q_list) >= MIN_BOOKMAKERS_PER_MARKET:
                w_avg, ref_odds, sharp_cnt = compute_weighted_market_odds(q_list)
                stats_by_side[outcome_name] = (w_avg, ref_odds, sharp_cnt, [p for _, p in q_list])

        if len(stats_by_side) == 2:
            implied_sum = sum(1.0 / v[0] for v in stats_by_side.values())
            if implied_sum <= MAX_H2H_IMPLIED_SUM:
                for outcome_name, (w_avg, ref_odds, sharp_cnt, raw_prices) in stats_by_side.items():
                    if not (MIN_LEG_ODDS <= ref_odds <= MAX_LEG_ODDS):
                        continue
                    true_prob = (1.0 / w_avg) / implied_sum
                    spread = max(raw_prices) - min(raw_prices)
                    ev = (true_prob * ref_odds) - 1.0

                    if (
                        true_prob >= MIN_H2H_TRUE_PROB
                        and spread <= MAX_MARKET_SPREAD
                        and ev >= MIN_EDGE_EV
                    ):
                        quality_index = (
                            (true_prob * 100.0)
                            + (ev * 160.0)
                            + (sharp_cnt * 1.0)
                            + (len(raw_prices) * 0.35)
                            - (spread * 25.0)
                        )
                        found.append(
                            {
                                "event_id": event_id,
                                "sport_key": sport_key,
                                "sport_cat": sport_cat,
                                "match_title": match_title,
                                "commence_time": commence_time,
                                "local_kickoff": local_kickoff,
                                "market_key": "h2h",
                                "selection_label": f"Wygrana: {outcome_name}",
                                "point": None,
                                "odds": round(ref_odds, 2),
                                "true_prob": round(true_prob, 4),
                                "ev": round(ev, 4),
                                "spread": round(spread, 4),
                                "bookies_count": len(raw_prices),
                                "sharp_count": sharp_cnt,
                                "quality_index": round(quality_index, 4),
                            }
                        )

    # 2. Rynki liniowe: wylacznie czyste linie polowkowe (.5) w rozsadnym zakresie handicapow
    for mkt_key in ("spreads", "totals", "team_totals"):
        grouped: Dict[Tuple[str, float], List[Tuple[str, float]]] = {}
        for bm in bookmakers:
            bm_key = str(bm.get("key") or "")
            for mkt in bm.get("markets") or []:
                if mkt.get("key") != mkt_key:
                    continue
                for out in mkt.get("outcomes") or []:
                    name = out.get("name")
                    price = out.get("price")
                    point = out.get("point")
                    if (
                        not name
                        or not isinstance(price, (int, float))
                        or price <= 1.01
                        or not isinstance(point, (int, float))
                    ):
                        continue
                    pt_val = float(point)
                    if not is_clean_half_line(pt_val):
                        continue
                    if mkt_key == "spreads" and not is_spread_within_cap(sport_cat, pt_val):
                        continue
                    grouped.setdefault((str(name), pt_val), []).append((bm_key, float(price)))

        by_point: Dict[float, List[Tuple[str, List[Tuple[str, float]]]]] = {}
        for (name, pt), q_list in grouped.items():
            if len(q_list) >= MIN_BOOKMAKERS_PER_MARKET:
                by_point.setdefault(pt, []).append((name, q_list))

        for pt, legs in by_point.items():
            if len(legs) != 2:
                continue

            evaluated_legs = []
            for name, q_list in legs:
                w_avg, ref_odds, sharp_cnt = compute_weighted_market_odds(q_list)
                raw_prices = [p for _, p in q_list]
                evaluated_legs.append((name, w_avg, ref_odds, sharp_cnt, raw_prices))

            implied_sum = sum(1.0 / item[1] for item in evaluated_legs)
            if implied_sum > MAX_MARKET_IMPLIED_SUM:
                continue

            for name, w_avg, ref_odds, sharp_cnt, raw_prices in evaluated_legs:
                if not (MIN_LEG_ODDS <= ref_odds <= MAX_LEG_ODDS):
                    continue
                true_prob = (1.0 / w_avg) / implied_sum
                spread = max(raw_prices) - min(raw_prices)
                ev = (true_prob * ref_odds) - 1.0

                if (
                    true_prob >= MIN_MARKET_TRUE_PROB
                    and spread <= MAX_MARKET_SPREAD
                    and ev >= MIN_EDGE_EV
                ):
                    pt_fmt = f"{pt:+g}" if mkt_key == "spreads" else f"{pt:g}"
                    if mkt_key == "spreads":
                        label = f"Handicap: {name} ({pt_fmt})"
                    elif mkt_key == "totals":
                        label = f"{name} {pt_fmt}"
                    else:
                        label = f"Druzyna {name} {pt_fmt}"

                    quality_index = (
                        (true_prob * 100.0)
                        + (ev * 160.0)
                        + (sharp_cnt * 1.0)
                        + (len(raw_prices) * 0.35)
                        - (spread * 25.0)
                    )

                    found.append(
                        {
                            "event_id": event_id,
                            "sport_key": sport_key,
                            "sport_cat": sport_cat,
                            "match_title": match_title,
                            "commence_time": commence_time,
                            "local_kickoff": local_kickoff,
                            "market_key": mkt_key,
                            "selection_label": label,
                            "point": pt,
                            "odds": round(ref_odds, 2),
                            "true_prob": round(true_prob, 4),
                            "ev": round(ev, 4),
                            "spread": round(spread, 4),
                            "bookies_count": len(raw_prices),
                            "sharp_count": sharp_cnt,
                            "quality_index": round(quality_index, 4),
                        }
                    )

    if not found:
        return []

    found.sort(key=lambda c: c["quality_index"], reverse=True)
    return [found[0]]


# ==============================================================================
# BUDOWANIE KUPONOW HYBRYDOWYCH (AKO2 Z ROZNYCH DYSCYPLIN + SINGLE)
# ==============================================================================
def calculate_unit_stake(bankroll: float, confidence: float, ev: float) -> float:
    base_units = 2.0
    if confidence >= 0.55 and ev >= 0.01:
        base_units = 3.0
    elif confidence >= 0.60 and ev >= 0.02:
        base_units = 4.0

    scale = bankroll / START_BANKROLL if START_BANKROLL > 0 else 1.0
    units = round(base_units * max(0.5, min(2.0, scale)) * 2) / 2.0
    return max(1.0, min(5.0, units))


def build_coupons(candidates: List[Dict[str, Any]], bankroll: float) -> List[Dict[str, Any]]:
    if not candidates or bankroll < UNIT_VALUE:
        return []

    used_events: set = set()
    used_sport_cats: set = set()
    ako_coupons: List[Dict[str, Any]] = []
    single_coupons: List[Dict[str, Any]] = []

    for _ in range(2):
        available = [c for c in candidates if c["event_id"] not in used_events and c["odds"] >= MIN_LEG_ODDS]
        if len(available) < 2:
            break

        best_pair: Optional[Tuple[Dict[str, Any], Dict[str, Any], Tuple[int, int, int, float]]] = None
        for i in range(len(available)):
            for j in range(i + 1, len(available)):
                a, b = available[i], available[j]
                if a["event_id"] == b["event_id"]:
                    continue
                combo_odds = round(a["odds"] * b["odds"], 2)
                if combo_odds < MIN_COUPON_ODDS:
                    continue

                diff_sport = 1 if a["sport_cat"] != b["sport_cat"] else 0
                diff_league = 1 if a["sport_key"] != b["sport_key"] else 0
                novel_cats = len({a["sport_cat"], b["sport_cat"]} - used_sport_cats)
                quality_score = a["quality_index"] + b["quality_index"]

                rank_key = (diff_sport, novel_cats, diff_league, quality_score)
                if best_pair is None or rank_key > best_pair[2]:
                    best_pair = (a, b, rank_key)

        if best_pair:
            leg1, leg2, _ = best_pair
            used_events.add(leg1["event_id"])
            used_events.add(leg2["event_id"])
            used_sport_cats.add(leg1["sport_cat"])
            used_sport_cats.add(leg2["sport_cat"])

            total_odds = round(leg1["odds"] * leg2["odds"], 2)
            avg_prob = (leg1["true_prob"] + leg2["true_prob"]) / 2.0
            avg_ev = (leg1["ev"] + leg2["ev"]) / 2.0
            units = calculate_unit_stake(bankroll, avg_prob, avg_ev)
            stake_pln = round(units * UNIT_VALUE, 2)
            ako_coupons.append(
                {
                    "coupon_type": "AKO2",
                    "stake_units": units,
                    "stake_pln": stake_pln,
                    "total_odds": total_odds,
                    "potential_return_pln": round(stake_pln * total_odds, 2),
                    "legs": [leg1, leg2],
                }
            )

    if not ako_coupons:
        return []

    ako_stake_total = sum(c["stake_pln"] for c in ako_coupons)

    single_pool = [
        c for c in candidates if c["event_id"] not in used_events and c["odds"] >= MIN_COUPON_ODDS
    ]
    single_pool.sort(
        key=lambda c: (
            1 if c["sport_cat"] not in used_sport_cats else 0,
            c["quality_index"],
        ),
        reverse=True,
    )

    for c in single_pool:
        if len(single_coupons) >= 2:
            break
        if c["event_id"] in used_events:
            continue

        units = calculate_unit_stake(bankroll, c["true_prob"], c["ev"])
        stake_pln = round(units * UNIT_VALUE, 2)
        current_single_total = sum(s["stake_pln"] for s in single_coupons) + stake_pln
        total_stakes = ako_stake_total + current_single_total
        ako_share = ako_stake_total / total_stakes if total_stakes > 0 else 1.0

        if ako_share + 1e-9 < MIN_AKO_STAKE_SHARE:
            continue

        used_events.add(c["event_id"])
        used_sport_cats.add(c["sport_cat"])
        single_coupons.append(
            {
                "coupon_type": "SINGLE",
                "stake_units": units,
                "stake_pln": stake_pln,
                "total_odds": c["odds"],
                "potential_return_pln": round(stake_pln * c["odds"], 2),
                "legs": [c],
            }
        )

    coupons = ako_coupons + single_coupons
    if not coupons:
        return []
    return coupons


def save_coupons_to_db(session_type: str, session_date: str, coupons: List[Dict[str, Any]]) -> None:
    conn = get_db_connection()
    cur = conn.cursor()
    created_at = datetime.now(timezone.utc).isoformat()

    for cp in coupons:
        cur.execute(
            """
            INSERT INTO coupons (
                session_type, session_date, coupon_type, stake_units, stake_pln,
                total_odds, potential_return_pln, status, pnl_pln, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', 0.0, ?)
            """
            ,
            (
                session_type,
                session_date,
                cp["coupon_type"],
                cp["stake_units"],
                cp["stake_pln"],
                cp["total_odds"],
                cp["potential_return_pln"],
                created_at,
            ),
        )
        coupon_id = cur.lastrowid
        for leg in cp["legs"]:
            cur.execute(
                """
                INSERT INTO picks (
                    coupon_id, event_id, sport_key, match_title, commence_time,
                    market_key, selection_label, point, odds, true_prob, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING')
                """
                ,
                (
                    coupon_id,
                    leg["event_id"],
                    leg["sport_key"],
                    leg["match_title"],
                    leg["commence_time"],
                    leg["market_key"],
                    leg["selection_label"],
                    leg["point"],
                    leg["odds"],
                    leg["true_prob"],
                ),
            )

    conn.commit()
    conn.close()


SPORT_BADGES = {
    "tennis": "TENIS",
    "icehockey": "HOKEJ",
    "basketball": "KOSZ",
    "americanfootball": "NFL/NCAAF",
}


def format_session_message(
    session_type: str, session_date: str, bankroll: float, coupons: List[Dict[str, Any]]
) -> str:
    label = "SESJA NOCNA (22:00)" if session_type == "NIGHT" else "SESJA DZIENNA (06:00)"
    total_stake = sum(c["stake_pln"] for c in coupons)
    ako_stake = sum(c["stake_pln"] for c in coupons if c["coupon_type"] == "AKO2")
    ako_pct = (ako_stake / total_stake * 100.0) if total_stake > 0 else 0.0

    lines = [
        f"BETON VIP | {label} [SHARP SNIPER]",
        f"Data: {session_date} | Bankroll: {bankroll:.2f} zl",
        f"Betclic Bez Podatku: {ako_pct:.1f}% stawek w AKO2 | Min. kurs: {MIN_COUPON_ODDS:.2f}",
        "",
    ]

    for idx, cp in enumerate(coupons, start=1):
        cats = {leg["sport_cat"] for leg in cp["legs"]}
        tag = "HYBRYDA" if (cp["coupon_type"] == "AKO2" and len(cats) > 1) else "TOP PICK"
        lines.append(
            f"KUPON #{idx} [{cp['coupon_type']}] - {cp['stake_units']:g}j ({cp['stake_pln']:.2f} zl) | {tag}"
        )
        for leg in cp["legs"]:
            mkt_tag = leg["market_key"].upper()
            sport_tag = SPORT_BADGES.get(leg["sport_cat"], leg["sport_cat"].upper())
            prob_pct = leg["true_prob"] * 100.0
            ev_pct = leg["ev"] * 100.0
            lines.append(f" - [{leg['local_kickoff']}] [{sport_tag}] {leg['match_title']}")
            lines.append(
                f"   [{mkt_tag}] {leg['selection_label']} @ {leg['odds']:.2f} "
                f"(Szansa: {prob_pct:.1f}% | EV: {ev_pct:+.1f}% | Buki: {leg['bookies_count']})"
            )
        lines.append(f" Kurs laczny: {cp['total_odds']:.2f} | EWK: {cp['potential_return_pln']:.2f} zl")
        lines.append("")

    return "\n".join(lines).strip()


# ==============================================================================
# ROZLICZANIE WYNIKOW I STATYSTYKI
# ==============================================================================
async def settle_results_job() -> int:
    if not ODDS_API_KEY:
        return 0

    conn = get_db_connection()
    pending_picks = conn.execute(
        "SELECT DISTINCT event_id, sport_key FROM picks WHERE status = 'PENDING'"
    ).fetchall()
    conn.close()

    if not pending_picks:
        return 0

    sports_to_check = sorted({r["sport_key"] for r in pending_picks})
    scores_by_event: Dict[str, Dict[str, Any]] = {}

    async with httpx.AsyncClient() as client:
        for sport_key in sports_to_check:
            url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/scores"
            params = {
                "apiKey": ODDS_API_KEY,
                "daysFrom": 2,
                "dateFormat": "iso",
            }
            try:
                resp = await client.get(url, params=params, timeout=12.0)
                if resp.status_code != 200:
                    continue
                items = resp.json()
                if isinstance(items, list):
                    for it in items:
                        if it.get("id") and it.get("completed"):
                            scores_by_event[it["id"]] = it
            except Exception as exc:
                logger.warning("Blad pobierania wynikow dla %s: %s", sport_key, exc)

    if not scores_by_event:
        return 0

    conn = get_db_connection()
    cur = conn.cursor()

    for event_id, ev_data in scores_by_event.items():
        scores = ev_data.get("scores") or []
        home_name = ev_data.get("home_team")
        away_name = ev_data.get("away_team")
        home_score: Optional[float] = None
        away_score: Optional[float] = None

        for sc in scores:
            name = sc.get("name")
            val = sc.get("score")
            if val is None:
                continue
            try:
                num = float(val)
            except ValueError:
                continue
            if name == home_name:
                home_score = num
            elif name == away_name:
                away_score = num

        if home_score is None or away_score is None:
            continue

        pick_rows = cur.execute(
            "SELECT * FROM picks WHERE event_id = ? AND status = 'PENDING'",
            (event_id,),
        ).fetchall()

        for pr in pick_rows:
            outcome_status = resolve_single_pick(
                market_key=pr["market_key"],
                selection_label=pr["selection_label"],
                point=pr["point"],
                home_team=home_name or "",
                away_team=away_name or "",
                home_score=home_score,
                away_score=away_score,
            )
            if outcome_status:
                cur.execute(
                    "UPDATE picks SET status = ? WHERE id = ?",
                    (outcome_status, pr["id"]),
                )

    pending_coupons = cur.execute("SELECT * FROM coupons WHERE status = 'PENDING'").fetchall()
    bankroll = get_bankroll()
    newly_settled = 0

    for cp in pending_coupons:
        legs = cur.execute("SELECT status, odds FROM picks WHERE coupon_id = ?", (cp["id"],)).fetchall()
        if not legs:
            continue
        statuses = [l["status"] for l in legs]
        if any(s == "PENDING" for s in statuses):
            continue

        if any(s == "LOST" for s in statuses):
            pnl = -float(cp["stake_pln"])
            cur.execute(
                "UPDATE coupons SET status = 'LOST', pnl_pln = ?, settled_at = ? WHERE id = ?",
                (round(pnl, 2), datetime.now(timezone.utc).isoformat(), cp["id"]),
            )
            bankroll += pnl
            newly_settled += 1
        elif all(s == "VOID" for s in statuses):
            cur.execute(
                "UPDATE coupons SET status = 'VOID', pnl_pln = 0.0, settled_at = ? WHERE id = ?",
                (datetime.now(timezone.utc).isoformat(), cp["id"]),
            )
            newly_settled += 1
        else:
            effective_odds = 1.0
            for l in legs:
                if l["status"] == "WON":
                    effective_odds *= float(l["odds"])
            payout = float(cp["stake_pln"]) * effective_odds
            pnl = payout - float(cp["stake_pln"])
            cur.execute(
                "UPDATE coupons SET status = 'WON', pnl_pln = ?, settled_at = ? WHERE id = ?",
                (round(pnl, 2), datetime.now(timezone.utc).isoformat(), cp["id"]),
            )
            bankroll += pnl
            newly_settled += 1

    set_bankroll(bankroll)
    conn.commit()
    conn.close()
    return newly_settled


def resolve_single_pick(
    market_key: str,
    selection_label: str,
    point: Optional[float],
    home_team: str,
    away_team: str,
    home_score: float,
    away_score: float,
) -> Optional[str]:
    lbl = selection_label.lower()

    if market_key == "h2h":
        if home_team and home_team.lower() in lbl:
            if home_score > away_score:
                return "WON"
            return "VOID" if home_score == away_score else "LOST"
        if away_team and away_team.lower() in lbl:
            if away_score > home_score:
                return "WON"
            return "VOID" if away_score == home_score else "LOST"
        return None

    if market_key == "spreads" and point is not None:
        if home_team and home_team.lower() in lbl:
            diff = (home_score + point) - away_score
        elif away_team and away_team.lower() in lbl:
            diff = (away_score + point) - home_score
        else:
            return None
        if diff > 0:
            return "WON"
        if diff == 0:
            return "VOID"
        return "LOST"

    if market_key == "totals" and point is not None:
        total = home_score + away_score
        if "over" in lbl:
            if total > point:
                return "WON"
            return "VOID" if total == point else "LOST"
        if "under" in lbl:
            if total < point:
                return "WON"
            return "VOID" if total == point else "LOST"
        return None

    if market_key == "team_totals" and point is not None:
        if home_team and home_team.lower() in lbl:
            team_val = home_score
        elif away_team and away_team.lower() in lbl:
            team_val = away_score
        else:
            return None
        if "over" in lbl:
            if team_val > point:
                return "WON"
            return "VOID" if team_val == point else "LOST"
        if "under" in lbl:
            if team_val < point:
                return "WON"
            return "VOID" if team_val == point else "LOST"
        return None

    return None


def build_stats_text() -> str:
    conn = get_db_connection()
    cur = conn.cursor()

    bankroll = get_bankroll()
    settled_pnl_row = cur.execute(
        "SELECT COALESCE(SUM(pnl_pln), 0.0) AS p FROM coupons WHERE status != 'PENDING'"
    ).fetchone()
    settled_pnl = float(settled_pnl_row["p"]) if settled_pnl_row else 0.0
    pnl_total = INITIAL_PNL_OFFSET + settled_pnl

    stakes_row = cur.execute("SELECT COALESCE(SUM(stake_pln), 0.0) AS s FROM coupons").fetchone()
    total_staked = float(stakes_row["s"]) if stakes_row else 0.0
    roi_pct = (pnl_total / total_staked * 100.0) if total_staked > 0 else 0.0

    won_coupons = cur.execute("SELECT COUNT(*) AS c FROM coupons WHERE status = 'WON'").fetchone()["c"]
    lost_coupons = cur.execute("SELECT COUNT(*) AS c FROM coupons WHERE status = 'LOST'").fetchone()["c"]
    pending_coupons = cur.execute("SELECT COUNT(*) AS c FROM coupons WHERE status = 'PENDING'").fetchone()["c"]

    won_picks = cur.execute("SELECT COUNT(*) AS c FROM picks WHERE status = 'WON'").fetchone()["c"]
    lost_picks = cur.execute("SELECT COUNT(*) AS c FROM picks WHERE status = 'LOST'").fetchone()["c"]
    void_picks = cur.execute("SELECT COUNT(*) AS c FROM picks WHERE status = 'VOID'").fetchone()["c"]
    pending_picks = cur.execute("SELECT COUNT(*) AS c FROM picks WHERE status = 'PENDING'").fetchone()["c"]

    settled_coupons = won_coupons + lost_coupons
    coupon_hit_rate = (won_coupons / settled_coupons * 100.0) if settled_coupons > 0 else 0.0

    settled_picks = won_picks + lost_picks
    pick_hit_rate = (won_picks / settled_picks * 100.0) if settled_picks > 0 else 0.0

    ako_stake = float(
        cur.execute("SELECT COALESCE(SUM(stake_pln), 0.0) AS s FROM coupons WHERE coupon_type = 'AKO2'").fetchone()["s"]
    )
    ako_share = (ako_stake / total_staked * 100.0) if total_staked > 0 else 50.0

    conn.close()

    goal_pct = min(100.0, max(0.0, (bankroll / GOAL_BANKROLL) * 100.0)) if GOAL_BANKROLL > 0 else 0.0
    missing_pln = max(0.0, GOAL_BANKROLL - bankroll)
    sign = "+" if pnl_total >= 0 else ""

    return (
        "BETON VIP - PODSUMOWANIE GLOBALNE\n\n"
        f"Bankroll: {bankroll:.2f} zl (Start: {START_BANKROLL:.2f} zl)\n"
        f"Zysk / Strata: {sign}{pnl_total:.2f} zl (ROI: {roi_pct:+.1f}%)\n"
        f"Cel PS5 ({GOAL_BANKROLL:.0f} zl): {goal_pct:.1f}% (brakuje: {missing_pln:.2f} zl)\n\n"
        "Kupony:\n"
        f"Wygrane: {won_coupons} | Przegrane: {lost_coupons} | W grze: {pending_coupons}\n"
        f"Skutecznosc kuponow: {coupon_hit_rate:.1f}%\n\n"
        "Pojedyncze picki:\n"
        f"WON: {won_picks} | LOST: {lost_picks} | VOID: {void_picks} | PENDING: {pending_picks}\n"
        f"Skutecznosc pickow: {pick_hit_rate:.1f}%\n\n"
        f"Udzial AKO w stawkach: {ako_share:.1f}%"
    )


# ==============================================================================
# OBSLUGA SESJI I KOMEND TELEGRAM
# ==============================================================================
async def run_session(
    session_type: str,
    application: Application,
    force: bool = False,
    reply_chat_id: Optional[str] = None,
) -> None:
    now_warsaw = datetime.now(TZ_WARSAW)
    session_date = now_warsaw.strftime("%Y-%m-%d")

    if not force and session_already_sent(session_type, session_date):
        logger.info("Sesja %s na %s juz wyslana - pomijam.", session_type, session_date)
        return

    candidates, scan_stats = await collect_candidates(session_type, session_date=session_date, force=force)
    bankroll = get_bankroll()
    coupons = build_coupons(candidates, bankroll)

    bot = application.bot
    target_chat = CHAT_ID

    if not coupons:
        msg = (
            f"BETON VIP ({session_type} - {session_date}): Brak spotkan spelniajacych "
            f"kryteria jakosci i min. kursu {MIN_COUPON_ODDS:.2f}.\n"
            f"Skan: ligi={scan_stats['sports']}, mecze_API={scan_stats['raw_events']}, "
            f"w_oknie_48h={scan_stats['in_window']}, juz_w_grze={scan_stats['skipped_used']}, "
            f"po_filtrach={len(candidates)}."
        )
        if reply_chat_id:
            await bot.send_message(chat_id=reply_chat_id, text=msg)
        return

    save_coupons_to_db(session_type, session_date, coupons)
    mark_session_sent(session_type, session_date)

    formatted = format_session_message(session_type, session_date, bankroll, coupons)
    if target_chat:
        await bot.send_message(chat_id=target_chat, text=formatted)
    if reply_chat_id and reply_chat_id != target_chat:
        await bot.send_message(
            chat_id=reply_chat_id,
            text=f"Wyslano {len(coupons)} kuponow ({session_type}) na kanal {target_chat}.",
        )


async def day_session_job(application: Application) -> None:
    await run_session("DAY", application=application, force=False)


async def night_session_job(application: Application) -> None:
    await run_session("NIGHT", application=application, force=False)


async def startup_job(application: Application) -> None:
    now_warsaw = datetime.now(TZ_WARSAW)
    logger.info("Startup job uruchomiony o %s CET", now_warsaw.strftime("%Y-%m-%d %H:%M:%S"))
    await settle_results_job()


async def cmd_dzien(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    try:
        chat_id_str = str(update.effective_chat.id)
        await update.message.reply_text("Analizuje oferte (Kosz, Hokej, Futbol Am.) na sesje dzienna...")
        await run_session("DAY", application=context.application, force=True, reply_chat_id=chat_id_str)
    except Exception as exc:
        logger.error("Blad w cmd_dzien: %s\n%s", exc, traceback.format_exc())
        await update.message.reply_text(f"Blad podczas generowania sesji dziennej: {exc}")


async def cmd_noc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    try:
        chat_id_str = str(update.effective_chat.id)
        await update.message.reply_text("Analizuje oferte (Kosz, Hokej, Futbol Am.) na sesje nocna...")
        await run_session("NIGHT", application=context.application, force=True, reply_chat_id=chat_id_str)
    except Exception as exc:
        logger.error("Blad w cmd_noc: %s\n%s", exc, traceback.format_exc())
        await update.message.reply_text(f"Blad podczas generowania sesji nocnej: {exc}")


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    try:
        text = build_stats_text()
        await update.message.reply_text(text)
    except Exception as exc:
        logger.error("Blad w cmd_stats: %s\n%s", exc, traceback.format_exc())
        await update.message.reply_text(f"Blad odczytu statystyk: {exc}")


async def cmd_rozlicz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    try:
        await update.message.reply_text("Sprawdzam zakonczone mecze i rozliczam kupony...")
        settled = await settle_results_job()
        await update.message.reply_text(
            f"Rozliczono nowo zakonczone kupony: {settled}\n\n" + build_stats_text()
        )
    except Exception as exc:
        logger.error("Blad w cmd_rozlicz: %s\n%s", exc, traceback.format_exc())
        await update.message.reply_text(f"Blad rozliczania wynikow: {exc}")


async def cmd_diag(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    try:
        key_preview = f"{ODDS_API_KEY[:4]}...{ODDS_API_KEY[-4:]}" if len(ODDS_API_KEY) >= 8 else "BRAK"
        sports_count = 0
        sample_events = 0
        api_status = "brak"
        rem_req = "?"
        used_req = "?"

        async with httpx.AsyncClient() as client:
            resp = await client.get(
                "https://api.the-odds-api.com/v4/sports",
                params={"apiKey": ODDS_API_KEY},
                timeout=12.0,
            )
            api_status = str(resp.status_code)
            rem_req = resp.headers.get("x-requests-remaining", "?")
            used_req = resp.headers.get("x-requests-used", "?")
            if resp.status_code == 200:
                items = resp.json()
                active = [it["key"] for it in items if it.get("active") and is_sport_allowed(it.get("key", ""))]
                sports_count = len(active)
                for sk in active[:4]:
                    ev_resp = await client.get(
                        f"https://api.the-odds-api.com/v4/sports/{sk}/odds",
                        params={"apiKey": ODDS_API_KEY, "regions": "eu,uk,us", "markets": "h2h", "oddsFormat": "decimal"},
                        timeout=12.0,
                    )
                    if ev_resp.status_code == 200 and isinstance(ev_resp.json(), list):
                        sample_events += len(ev_resp.json())

        text = (
            f"DIAGNOSTYKA BETON VIP\n"
            f"Klucz API: {key_preview} | Status /sports: {api_status}\n"
            f"Requesty: uzyto {used_req} | pozostalo {rem_req}\n"
            f"Aktywne sporty (4 dysc.): {sports_count}\n"
            f"Mecze w pierwszych 4 ligach (h2h): {sample_events}"
        )
        await update.message.reply_text(text)
    except Exception as exc:
        await update.message.reply_text(f"Blad /diag: {exc}")


async def cmd_reset_bank(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    try:
        effective_start_bankroll = max(0.0, START_BANKROLL + INITIAL_PNL_OFFSET)
        conn = get_db_connection()
        conn.execute("UPDATE state SET value = ? WHERE key = 'bankroll'", (f"{effective_start_bankroll:.2f}",))
        conn.commit()
        conn.close()
        await update.message.reply_text(
            f"Zsynchronizowano bankroll do {effective_start_bankroll:.2f} zl (offset {INITIAL_PNL_OFFSET:+.2f} zl).\n\n"
            + build_stats_text()
        )
    except Exception as exc:
        await update.message.reply_text(f"Blad /reset_bank: {exc}")


async def post_init(application: Application) -> None:
    scheduler = AsyncIOScheduler(timezone=TZ_WARSAW)

    scheduler.add_job(
        day_session_job,
        trigger=CronTrigger(hour=6, minute=0, second=0, timezone=TZ_WARSAW),
        args=[application],
        id="day_session",
        replace_existing=True,
    )
    scheduler.add_job(
        night_session_job,
        trigger=CronTrigger(hour=22, minute=0, second=0, timezone=TZ_WARSAW),
        args=[application],
        id="night_session",
        replace_existing=True,
    )
    scheduler.add_job(
        settle_results_job,
        trigger="interval",
        minutes=20,
        id="settle_results",
        replace_existing=True,
    )
    scheduler.add_job(
        startup_job,
        trigger="date",
        run_date=datetime.now(TZ_WARSAW) + timedelta(seconds=4),
        args=[application],
        id="startup_job",
        replace_existing=True,
    )

    scheduler.start()
    application.bot_data["scheduler"] = scheduler
    logger.info("Beton VIP [SHARP SNIPER v4.0] uruchomiony!")


def main() -> None:
    if not TELEGRAM_TOKEN:
        raise RuntimeError("Brak TELEGRAM_TOKEN w zmiennych srodowiskowych ani wartosci domyslnej.")

    init_db()

    app = (
        Application.builder()
        .token(TELEGRAM_TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("dzien", cmd_dzien))
    app.add_handler(CommandHandler("noc", cmd_noc))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("rozlicz", cmd_rozlicz))
    app.add_handler(CommandHandler("diag", cmd_diag))
    app.add_handler(CommandHandler("reset_bank", cmd_reset_bank))

    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
