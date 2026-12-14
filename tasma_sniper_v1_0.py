#!/usr/bin/env python3
"""
DOUBLE-DOUBLE 2AKO BOT - Generator bezpiecznych kuponow 2AKO (~2.00) na dzien i noc.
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("Double2AkoBot")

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
DB_PATH = os.getenv("DB_PATH", "double_2ako.db").strip()

START_BANKROLL = float(os.getenv("START_BANKROLL", "500.0"))
STAKE_PLN = float(os.getenv("STAKE_PLN", "50.0"))
HORIZON_HOURS = float(os.getenv("HORIZON_HOURS", "24.0"))

TARGET_2AKO_ODDS = float(os.getenv("TARGET_2AKO_ODDS", "2.00"))
MIN_2AKO_ODDS = float(os.getenv("MIN_2AKO_ODDS", "1.75"))
MAX_2AKO_ODDS = float(os.getenv("MAX_2AKO_ODDS", "2.40"))
COUPONS_PER_SESSION = int(os.getenv("COUPONS_PER_SESSION", "1"))

SAFE_LEG_MIN_ODDS = float(os.getenv("SAFE_LEG_MIN_ODDS", "1.30"))
SAFE_LEG_MAX_ODDS = float(os.getenv("SAFE_LEG_MAX_ODDS", "1.65"))
SAFE_LEG_MIN_TRUE_PROB = float(os.getenv("SAFE_LEG_MIN_TRUE_PROB", "0.60"))
SAFE_LEG_MIN_EV = float(os.getenv("SAFE_LEG_MIN_EV", "-0.08"))

MAX_H2H_IMPLIED_SUM = float(os.getenv("MAX_H2H_IMPLIED_SUM", "1.12"))
MAX_MARKET_IMPLIED_SUM = float(os.getenv("MAX_MARKET_IMPLIED_SUM", "1.14"))
MAX_MARKET_SPREAD = float(os.getenv("MAX_MARKET_SPREAD", "0.35"))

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

EXCLUDED_SUBSTRINGS = (
    "exhibition",
    "preseason",
    "all_star",
)

SPORT_BADGES = {
    "icehockey": "HOKEJ",
    "basketball": "KOSZ",
    "americanfootball": "NFL",
    "soccer": "PILKA",
    "tennis": "TENIS",
    "baseball": "BASEBALL",
    "mma": "MMA",
    "boxing": "BOKS",
    "esports": "ESPORT",
}


def get_sport_category(sport_key: str) -> str:
    return sport_key.split("_", 1)[0].lower()


def is_sport_allowed(sport_key: str) -> bool:
    sk = sport_key.strip().lower()
    if not sk:
        return False
    return not any(sub in sk for sub in EXCLUDED_SUBSTRINGS)


def is_clean_half_line(point: float) -> bool:
    return round(abs(point) % 1.0, 2) == 0.5


def get_db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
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
    if cur.execute("SELECT 1 FROM state WHERE key = 'bankroll'").fetchone() is None:
        cur.execute(
            "INSERT INTO state (key, value) VALUES ('bankroll', ?)",
            (f"{START_BANKROLL:.2f}",),
        )
    conn.commit()
    conn.close()


def get_bankroll() -> float:
    conn = get_db_connection()
    row = conn.execute("SELECT value FROM state WHERE key = 'bankroll'").fetchone()
    conn.close()
    return float(row["value"]) if row else START_BANKROLL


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


def get_used_event_ids(
    session_type: Optional[str] = None,
    session_date: Optional[str] = None,
    force: bool = False,
) -> set:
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
        rows = conn.execute("SELECT DISTINCT event_id FROM picks WHERE status = 'PENDING'").fetchall()
    conn.close()
    return {r["event_id"] for r in rows}


async def get_active_sports(client: httpx.AsyncClient) -> List[str]:
    raw = os.getenv("ODDS_SPORTS", "").strip()
    if raw:
        return [s.strip() for s in raw.split(",") if s.strip() and is_sport_allowed(s)]
    if not ODDS_API_KEY:
        return []
    try:
        resp = await client.get(
            "https://api.the-odds-api.com/v4/sports",
            params={"apiKey": ODDS_API_KEY},
            timeout=15.0,
        )
        if resp.status_code == 200 and isinstance(resp.json(), list):
            return [
                it["key"]
                for it in resp.json()
                if it.get("active") and it.get("key") and is_sport_allowed(it["key"])
            ]
    except Exception as exc:
        logger.warning("Blad /sports: %s", exc)
    return []


async def fetch_sport_odds(client: httpx.AsyncClient, sport_key: str) -> List[Dict[str, Any]]:
    if not ODDS_API_KEY:
        return []
    url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds"
    for markets in ("h2h,spreads,totals", "h2h"):
        try:
            resp = await client.get(
                url,
                params={
                    "apiKey": ODDS_API_KEY,
                    "regions": "eu,uk,us",
                    "markets": markets,
                    "oddsFormat": "decimal",
                    "dateFormat": "iso",
                },
                timeout=15.0,
            )
            if resp.status_code == 422 and markets != "h2h":
                continue
            if resp.status_code == 200 and isinstance(resp.json(), list):
                return resp.json()
            return []
        except Exception as exc:
            logger.warning("Blad pobierania kursow %s: %s", sport_key, exc)
            return []
    return []


def compute_market_metrics(quotes: List[Tuple[str, float]]) -> Tuple[float, float, int, float]:
    w_sum = 0.0
    w_tot = 0.0
    sharp_cnt = 0
    prices = sorted(p for _, p in quotes)
    for bm, price in quotes:
        is_sharp = bm.lower() in SHARP_BOOKMAKERS
        w = 2.0 if is_sharp else 1.0
        if is_sharp:
            sharp_cnt += 1
        w_sum += price * w
        w_tot += w
    w_avg = w_sum / w_tot if w_tot > 0 else prices[0]
    ref_odds = prices[min(len(prices) - 1, int(len(prices) * 0.5))]
    spread = max(prices) - min(prices)
    return w_avg, ref_odds, sharp_cnt, spread


def evaluate_event_safe_picks(
    event_id: str,
    sport_key: str,
    match_title: str,
    commence_time: str,
    local_kickoff: str,
    bookmakers: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    sport_cat = get_sport_category(sport_key)
    picks: List[Dict[str, Any]] = []

    h2h_map: Dict[str, List[Tuple[str, float]]] = {}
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
                h2h_map.setdefault(str(name), []).append((bm_key, float(price)))

    if len(h2h_map) == 2:
        side_stats: Dict[str, Tuple[float, float, int, float, int]] = {}
        for name, q_list in h2h_map.items():
            if q_list:
                w_avg, ref_odds, sharp_cnt, spread = compute
