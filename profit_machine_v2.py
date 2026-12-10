#!/usr/bin/env python3
"""
BETON VIP - Zautomatyzowany silnik selekcji i rozliczania kuponow pod Betclic (0% podatku).
Wersja v2.1: lekko poluzowane filtry jakosciowe i kursowe (np. pod puchary i wczesne rynki),
z zachowaniem dyscypliny bankrolla, wymogu min. 1.80 kursu oraz min. 50% udzialu stawek w AKO2.
"""

import asyncio
import logging
import os
import sqlite3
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

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "9258087483:AAFCoA3N-65si-ucvDqUE6O7RPS4cbOb1uw").strip()
CHAT_ID = os.getenv("CHAT_ID", "-1004306783026").strip()
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()
DB_PATH = os.getenv("DB_PATH", "beton_vip.db").strip()

START_BANKROLL = float(os.getenv("START_BANKROLL", "500.0"))
UNIT_VALUE = float(os.getenv("UNIT_VALUE", "20.0"))  # 1j = 20 zl -> 1j-5j = 20-100 zl
MIN_COUPON_ODDS = float(os.getenv("MIN_COUPON_ODDS", "1.80"))
MIN_LEG_ODDS = float(os.getenv("MIN_LEG_ODDS", "1.20"))
MIN_AKO_STAKE_SHARE = float(os.getenv("MIN_AKO_STAKE_SHARE", "0.50"))

# Lekko poluzowane progi jakosci (z zachowaniem wysokich standardow)
MIN_H2H_TRUE_PROB = float(os.getenv("MIN_H2H_TRUE_PROB", "0.45"))
MIN_MARKET_TRUE_PROB = float(os.getenv("MIN_MARKET_TRUE_PROB", "0.46"))
MAX_H2H_IMPLIED_SUM = float(os.getenv("MAX_H2H_IMPLIED_SUM", "1.10"))
MAX_MARKET_IMPLIED_SUM = float(os.getenv("MAX_MARKET_IMPLIED_SUM", "1.12"))
MAX_MARKET_SPREAD = float(os.getenv("MAX_MARKET_SPREAD", "0.20"))
MIN_BOOKMAKERS_PER_MARKET = int(os.getenv("MIN_BOOKMAKERS_PER_MARKET", "2"))

# Domyslne sporty / ligi z The Odds API (mozna nadpisac przez ODDS_SPORTS w env)
DEFAULT_SPORTS = [
    "soccer_uefa_europa_league",
    "soccer_uefa_champs_league",
    "soccer_epl",
    "soccer_spain_la_liga",
    "soccer_germany_bundesliga",
    "soccer_italy_serie_a",
    "soccer_france_ligue_one",
    "basketball_nba",
    "basketball_ncaab",
    "basketball_euroleague",
    "icehockey_nhl",
]


def get_sports_list() -> List[str]:
    raw = os.getenv("ODDS_SPORTS", "").strip()
    if not raw:
        return DEFAULT_SPORTS
    items = [s.strip() for s in raw.split(",") if s.strip()]
    return items or DEFAULT_SPORTS


# ==============================================================================
# BAZA DANYCH SQLITE
# ==============================================================================
def get_db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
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
            coupon_type TEXT NOT NULL, -- SINGLE lub AKO2
            stake_units REAL NOT NULL,
            stake_pln REAL NOT NULL,
            total_odds REAL NOT NULL,
            potential_return_pln REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING', -- PENDING, WON, LOST, VOID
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
            market_key TEXT NOT NULL, -- h2h, spreads, totals, team_totals
            selection_label TEXT NOT NULL,
            point REAL,
            odds REAL NOT NULL,
            true_prob REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING', -- PENDING, WON, LOST, VOID
            FOREIGN KEY (coupon_id) REFERENCES coupons(id)
        )
        """
    )

    cur.execute(
        "INSERT OR IGNORE INTO state (key, value) VALUES ('bankroll', ?)",
        (f"{START_BANKROLL:.2f}",),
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


def get_used_event_ids() -> set:
    conn = get_db_connection()
    rows = conn.execute("SELECT DISTINCT event_id FROM picks").fetchall()
    conn.close()
    return {r["event_id"] for r in rows}


# ==============================================================================
# POBIERANIE KURSOÌW I WYNIKOW Z THE ODDS API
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
            "regions": "eu,uk",
            "markets": markets,
            "oddsFormat": "decimal",
            "dateFormat": "iso",
        }
        try:
            resp = await client.get(url, params=params, timeout=20.0)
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


async def collect_candidates(session_type: str) -> List[Dict[str, Any]]:
    """
    Zbiera i ocenia kandydatow pod sesje DAY lub NIGHT.
    """
    now_utc = datetime.now(timezone.utc)
    now_warsaw = now_utc.astimezone(TZ_WARSAW)

    if session_type == "NIGHT":
        horizon_hours = 20
    else:
        horizon_hours = 16

    used_events = get_used_event_ids()
    sports = get_sports_list()
    candidates: List[Dict[str, Any]] = []

    async with httpx.AsyncClient() as client:
        for sport_key in sports:
            events = await fetch_sport_odds(client, sport_key)
            for ev in events:
                event_id = ev.get("id")
                if not event_id or event_id in used_events:
                    continue

                commence_str = ev.get("commence_time")
                if not commence_str:
                    continue
                try:
                    commence_dt = datetime.fromisoformat(commence_str.replace("Z", "+00:00"))
                except ValueError:
                    continue

                # Pomijamy mecze juz zaczete lub zbyt odlegle
                if commence_dt <= now_utc + timedelta(minutes=10):
                    continue
                if commence_dt > now_utc + timedelta(hours=horizon_hours):
                    continue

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

    # Sortujemy po jakosci (wyzsze true_prob i nizszy spread)
    candidates.sort(key=lambda c: (c["true_prob"], -c["spread"]), reverse=True)
    logger.info(
        "Sesja %s (%s): znaleziono %d kandydatow po filtrach",
        session_type,
        now_warsaw.strftime("%Y-%m-%d %H:%M"),
        len(candidates),
    )
    return candidates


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
    """
    Ocenia rynki h2h, spreads, totals oraz team_totals ze lekko poluzowanymi progami.
    """
    found: List[Dict[str, Any]] = []

    # 1. Rynek H2H (bez remisow)
    h2h_quotes: Dict[str, List[float]] = {}
    for bm in bookmakers:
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
                h2h_quotes.setdefault(name, []).append(float(price))

    if len(h2h_quotes) >= 2:
        avg_prices = {k: sum(v) / len(v) for k, v in h2h_quotes.items() if len(v) >= MIN_BOOKMAKERS_PER_MARKET}
        if len(avg_prices) >= 2:
            implied_sum = sum(1.0 / p for p in avg_prices.values())
            if implied_sum <= MAX_H2H_IMPLIED_SUM:
                for outcome_name, avg_odds in avg_prices.items():
                    if avg_odds < MIN_LEG_ODDS:
                        continue
                    raw_prob = (1.0 / avg_odds) / implied_sum
                    spread = max(h2h_quotes[outcome_name]) - min(h2h_quotes[outcome_name])
                    if raw_prob >= MIN_H2H_TRUE_PROB and spread <= MAX_MARKET_SPREAD * 1.25:
                        found.append(
                            {
                                "event_id": event_id,
                                "sport_key": sport_key,
                                "match_title": match_title,
                                "commence_time": commence_time,
                                "local_kickoff": local_kickoff,
                                "market_key": "h2h",
                                "selection_label": f"Wygrana: {outcome_name}",
                                "point": None,
                                "odds": round(avg_odds, 2),
                                "true_prob": round(raw_prob, 4),
                                "spread": round(spread, 4),
                            }
                        )

    # 2. Rynki liniowe: spreads, totals, team_totals
    for mkt_key in ("spreads", "totals", "team_totals"):
        grouped: Dict[Tuple[str, float], List[float]] = {}
        for bm in bookmakers:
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
                    grouped.setdefault((str(name), float(point)), []).append(float(price))

        # Grupujemy po linii (point) aby oszacowac marze pary
        by_point: Dict[float, List[Tuple[str, List[float]]]] = {}
        for (name, pt), prices in grouped.items():
            if len(prices) >= MIN_BOOKMAKERS_PER_MARKET:
                by_point.setdefault(pt, []).append((name, prices))

        for pt, legs in by_point.items():
            if len(legs) < 2:
                continue
            avg_legs = [(name, prices, sum(prices) / len(prices)) for name, prices in legs]
            implied_sum = sum(1.0 / avg_p for _, _, avg_p in avg_legs)
            if implied_sum > MAX_MARKET_IMPLIED_SUM:
                continue

            for name, prices, avg_odds in avg_legs:
                if avg_odds < MIN_LEG_ODDS:
                    continue
                true_prob = (1.0 / avg_odds) / implied_sum
                spread = max(prices) - min(prices)
                if true_prob >= MIN_MARKET_TRUE_PROB and spread <= MAX_MARKET_SPREAD:
                    pt_fmt = f"{pt:+g}" if mkt_key == "spreads" else f"{pt:g}"
                    if mkt_key == "spreads":
                        label = f"Handicap: {name} ({pt_fmt})"
                    elif mkt_key == "totals":
                        label = f"{name} {pt_fmt}"
                    else:
                        label = f"Druzyna {name} {pt_fmt}"

                    found.append(
                        {
                            "event_id": event_id,
                            "sport_key": sport_key,
                            "match_title": match_title,
                            "commence_time": commence_time,
                            "local_kickoff": local_kickoff,
                            "market_key": mkt_key,
                            "selection_label": label,
                            "point": pt,
                            "odds": round(avg_odds, 2),
                            "true_prob": round(true_prob, 4),
                            "spread": round(spread, 4),
                        }
                    )

    return found


# ==============================================================================
# BUDOWANIE KUPONOW (AKO2 + SINGLE, MIN 1.80, MIN 50% STAWEK W AKO2)
# ==============================================================================
def calculate_unit_stake(bankroll: float, confidence: float) -> float:
    """
    Zwraca stawke w jednostkach (1j - 5j), bazujac na aktualnym bankrollu.
    """
    base_units = 2.0
    if confidence >= 0.56:
        base_units = 3.0
    elif confidence >= 0.62:
        base_units = 4.0

    # Skalowanie gdy bankroll mocno wzrosnie lub spadnie
    scale = bankroll / START_BANKROLL if START_BANKROLL > 0 else 1.0
    units = round(base_units * max(0.5, min(2.0, scale)) * 2) / 2.0
    return max(1.0, min(5.0, units))


def build_coupons(candidates: List[Dict[str, Any]], bankroll: float) -> List[Dict[str, Any]]:
    """
    SkÅada kupony AKO2 (min. 2 rozne mecze, kazda noga >= MIN_LEG_ODDS, kurs laczny >= MIN_COUPON_ODDS)
    oraz SINGLE (kurs >= MIN_COUPON_ODDS), pilnujac min. 50% udzialu stawek w AKO2.
    """
    if not candidates or bankroll < UNIT_VALUE:
        return []

    used_events: set = set()
    ako_coupons: List[Dict[str, Any]] = []
    single_coupons: List[Dict[str, Any]] = []

    # Najpierw budujemy do 2 kuponow AKO2
    for _ in range(2):
        available = [c for c in candidates if c["event_id"] not in used_events and c["odds"] >= MIN_LEG_ODDS]
        if len(available) < 2:
            break

        best_pair: Optional[Tuple[Dict[str, Any], Dict[str, Any], float]] = None
        for i in range(len(available)):
            for j in range(i + 1, len(available)):
                a, b = available[i], available[j]
                combo_odds = round(a["odds"] * b["odds"], 2)
                if combo_odds >= MIN_COUPON_ODDS:
                    score = (a["true_prob"] + b["true_prob"]) - 0.15 * (a["spread"] + b["spread"])
                    if best_pair is None or score > best_pair[2]:
                        best_pair = (a, b, score)

        if best_pair:
            leg1, leg2, _ = best_pair
            used_events.add(leg1["event_id"])
            used_events.add(leg2["event_id"])
            total_odds = round(leg1["odds"] * leg2["odds"], 2)
            avg_prob = (leg1["true_prob"] + leg2["true_prob"]) / 2.0
            units = calculate_unit_stake(bankroll, avg_prob)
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

    # Nastepnie do 2 kuponow SINGLE (z kursem >= MIN_COUPON_ODDS), zachowujac >= 50% stawek w AKO2
    for c in candidates:
        if len(single_coupons) >= 2:
            break
        if c["event_id"] in used_events:
            continue
        if c["odds"] < MIN_COUPON_ODDS:
            continue

        units = calculate_unit_stake(bankroll, c["true_prob"])
        stake_pln = round(units * UNIT_VALUE, 2)
        current_single_total = sum(s["stake_pln"] for s in single_coupons) + stake_pln
        total_stakes = ako_stake_total + current_single_total
        ako_share = ako_stake_total / total_stakes if total_stakes > 0 else 1.0

        if ako_share + 1e-9 < MIN_AKO_STAKE_SHARE:
            continue

        used_events.add(c["event_id"])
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
    if len(coupons) < 2:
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
            """,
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
                """,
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


def format_session_message(
    session_type: str, session_date: str, bankroll: float, coupons: List[Dict[str, Any]]
) -> str:
    label = "SESJA NOCNA (22:00)" if session_type == "NIGHT" else "SESJA DZIENNA (06:00)"
    total_stake = sum(c["stake_pln"] for c in coupons)
    ako_stake = sum(c["stake_pln"] for c in coupons if c["coupon_type"] == "AKO2")
    ako_pct = (ako_stake / total_stake * 100.0) if total_stake > 0 else 0.0

    lines = [
        f"BETON VIP | {label}",
        f"Data: {session_date} | Bankroll: {bankroll:.2f} zl",
        f"Betclic Bez Podatku: {ako_pct:.1f}% stawek w AKO2 | Min. kurs: {MIN_COUPON_ODDS:.2f}",
        "",
    ]

    for idx, cp in enumerate(coupons, start=1):
        lines.append(
            f"KUPON #{idx} [{cp['coupon_type']}] - {cp['stake_units']:g}j ({cp['stake_pln']:.2f} zl) | STANDARD"
        )
        for leg in cp["legs"]:
            mkt_tag = leg["market_key"].upper()
            lines.append(f" - [{leg['local_kickoff']}] {leg['match_title']}")
            lines.append(f"   [{mkt_tag}] {leg['selection_label']} @ {leg['odds']:.2f}")
        lines.append(f" Kurs laczny: {cp['total_odds']:.2f} | EWK: {cp['potential_return_pln']:.2f} zl")
        lines.append("")

    return "
".join(lines).strip()


# ==============================================================================
# ROZLICZANIE WYNIKOW I STATYSTYKI
# ==============================================================================
async def settle_results_job(context: Optional[ContextTypes.DEFAULT_TYPE] = None) -> None:
    if not ODDS_API_KEY:
        return

    conn = get_db_connection()
    pending_picks = conn.execute(
        "SELECT DISTINCT event_id, sport_key FROM picks WHERE status = 'PENDING'"
    ).fetchall()
    conn.close()

    if not pending_picks:
        return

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
                resp = await client.get(url, params=params, timeout=20.0)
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
        return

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

    # Aktualizacja statusow kuponow i bankrolla
    pending_coupons = cur.execute("SELECT * FROM coupons WHERE status = 'PENDING'").fetchall()
    bankroll = get_bankroll()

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
        elif all(s == "VOID" for s in statuses):
            cur.execute(
                "UPDATE coupons SET status = 'VOID', pnl_pln = 0.0, settled_at = ? WHERE id = ?",
                (datetime.now(timezone.utc).isoformat(), cp["id"]),
            )
        else:
            # Wszystkie nie-VOID wygrane; jesli byly zwroty (VOID), przeliczamy kurs z pozostalych nog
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

    set_bankroll(bankroll)
    conn.commit()
    conn.close()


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
            return "VOID" if home_score == away_score else "LOST"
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
    pnl_total = bankroll - START_BANKROLL

    stakes_row = cur.execute("SELECT COALESCE(SUM(stake_pln), 0.0) AS s FROM coupons").fetchone()
    total_staked = float(stakes_row["s"]) if stakes_row else 0.0
    roi_pct = (pnl_total / total_staked * 100.0) if total_staked > 0 else 0.0

    won_picks = cur.execute("SELECT COUNT(*) AS c FROM picks WHERE status = 'WON'").fetchone()["c"]
    lost_picks = cur.execute("SELECT COUNT(*) AS c FROM picks WHERE status = 'LOST'").fetchone()["c"]
    void_picks = cur.execute("SELECT COUNT(*) AS c FROM picks WHERE status = 'VOID'").fetchone()["c"]
    pending_picks = cur.execute("SELECT COUNT(*) AS c FROM picks WHERE status = 'PENDING'").fetchone()["c"]

    settled_picks = won_picks + lost_picks
    hit_rate = (won_picks / settled_picks * 100.0) if settled_picks > 0 else 0.0

    ako_stake = float(
        cur.execute("SELECT COALESCE(SUM(stake_pln), 0.0) AS s FROM coupons WHERE coupon_type = 'AKO2'").fetchone()["s"]
    )
    ako_share = (ako_stake / total_staked * 100.0) if total_staked > 0 else 50.0

    conn.close()

    sign = "+" if pnl_total >= 0 else ""
    return (
        "BETON VIP - PODSUMOWANIE GLOBALNE

"
        f"Bankroll: {bankroll:.2f} zl (Start: {START_BANKROLL:.2f} zl)
"
        f"Zysk / Strata: {sign}{pnl_total:.2f} zl (ROI: {roi_pct:+.1f}%)

"
        "Statystyki wszystkich pickow:
"
        f"Trafione (WON): {won_picks}
"
        f"Nietrafione (LOST): {lost_picks}
"
        f"Zwroty (VOID): {void_picks}
"
        f"W grze (PENDING): {pending_picks}
"
        f"Skutecznosc: {hit_rate:.1f}%

"
        f"Udzial AKO w stawkach: {ako_share:.1f}%"
    )


# ==============================================================================
# OBSLUGA SESJI I KOMEND TELEGRAM
# ==============================================================================
async def run_session(
    session_type: str,
    context: Optional[ContextTypes.DEFAULT_TYPE] = None,
    force: bool = False,
    reply_chat_id: Optional[str] = None,
) -> None:
    now_warsaw = datetime.now(TZ_WARSAW)
    session_date = now_warsaw.strftime("%Y-%m-%d")

    if not force and session_already_sent(session_type, session_date):
        logger.info("Sesja %s na %s juz wyslana - pomijam.", session_type, session_date)
        return

    candidates = await collect_candidates(session_type)
    bankroll = get_bankroll()
    coupons = build_coupons(candidates, bankroll)

    bot = context.bot if context else None
    target_chat = CHAT_ID

    if not coupons:
        msg = (
            f"BETON VIP ({session_type} - {session_date}): Brak spotkan spelniajacych "
            f"kryteria jakosci i min. kursu {MIN_COUPON_ODDS:.2f} w tym oknie."
        )
        if reply_chat_id and bot:
            await bot.send_message(chat_id=reply_chat_id, text=msg)
        return

    save_coupons_to_db(session_type, session_date, coupons)
    mark_session_sent(session_type, session_date)

    formatted = format_session_message(session_type, session_date, bankroll, coupons)
    if bot and target_chat:
        await bot.send_message(chat_id=target_chat, text=formatted)
    if reply_chat_id and reply_chat_id != target_chat and bot:
        await bot.send_message(
            chat_id=reply_chat_id,
            text=f"Wyslano {len(coupons)} kuponow ({session_type}) na kanal {target_chat}.",
        )


async def day_session_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    await run_session("DAY", context=context, force=False)


async def night_session_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    await run_session("NIGHT", context=context, force=False)


async def startup_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    now_warsaw = datetime.now(TZ_WARSAW)
    logger.info("Startup job uruchomiony o %s CET", now_warsaw.strftime("%Y-%m-%d %H:%M:%S"))
    await settle_results_job(context=context)
    if now_warsaw.hour < 21:
        await run_session("DAY", context=context, force=False)


async def cmd_dzien(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    chat_id_str = str(update.effective_chat.id)
    await update.message.reply_text("Analizuje oferte (Result, Handicap, Over/Under) na sesje dzienna...")
    await run_session("DAY", context=context, force=True, reply_chat_id=chat_id_str)


async def cmd_noc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    chat_id_str = str(update.effective_chat.id)
    await update.message.reply_text("Analizuje oferte (Result, Handicap, Over/Under) na sesje nocna...")
    await run_session("NIGHT", context=context, force=True, reply_chat_id=chat_id_str)


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    await settle_results_job(context=context)
    await update.message.reply_text(build_stats_text())


async def post_init(application: Application) -> None:
    scheduler = AsyncIOScheduler(timezone=TZ_WARSAW)

    scheduler.add_job(
        day_session_job,
        trigger=CronTrigger(hour=6, minute=0, second=0, timezone=TZ_WARSAW),
        args=[ContextTypes.DEFAULT_TYPE(application=application)],
        id="day_session",
        replace_existing=True,
    )
    scheduler.add_job(
        night_session_job,
        trigger=CronTrigger(hour=22, minute=0, second=0, timezone=TZ_WARSAW),
        args=[ContextTypes.DEFAULT_TYPE(application=application)],
        id="night_session",
        replace_existing=True,
    )
    scheduler.add_job(
        settle_results_job,
        trigger="interval",
        minutes=20,
        args=[ContextTypes.DEFAULT_TYPE(application=application)],
        id="settle_results",
        replace_existing=True,
    )
    scheduler.add_job(
        startup_job,
        trigger="date",
        run_date=datetime.now(TZ_WARSAW) + timedelta(seconds=4),
        args=[ContextTypes.DEFAULT_TYPE(application=application)],
        id="startup_job",
        replace_existing=True,
    )

    scheduler.start()
    application.bot_data["scheduler"] = scheduler
    logger.info("Beton VIP uruchomiony!")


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

    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
