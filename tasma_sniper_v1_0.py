#!/usr/bin/env python3
"""
DOUBLE-DOUBLE 2AKO BOT - Generator bezpiecznych kuponow 2AKO (~2.00) na dzien i noc.
- Dwa kupony po 2 typy (2AKO) na dobe: sesja DZIENNA (np. 06:00 CET) i NOCNA (np. 20:00 CET).
- Kazdy kupon celuje w kurs laczny ok. 2.00 (domyslnie 1.75 - 2.35, cel 2.00; kazda noga ok. 1.32 - 1.62).
- Pobiera realne picki z The Odds API i filtruje po wysokim prawdopodobienstwie / niskim ryzyku.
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

# Parametry bezpiecznego 2AKO (~2.00)
TARGET_2AKO_ODDS = float(os.getenv("TARGET_2AKO_ODDS", "2.00"))
MIN_2AKO_ODDS = float(os.getenv("MIN_2AKO_ODDS", "1.75"))
MAX_2AKO_ODDS = float(os.getenv("MAX_2AKO_ODDS", "2.40"))
COUPONS_PER_SESSION = int(os.getenv("COUPONS_PER_SESSION", "1"))

# Widełki bezpiecznych pojedynczych nog pod 2AKO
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


def set_bankroll(val: float) -> None:
    conn = get_db_connection()
    conn.execute(
        "INSERT OR REPLACE INTO state (key, value) VALUES ('bankroll', ?)",
        (f"{max(0.0, val):.2f}",),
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

    # 1. Bezpieczne H2H (2-drogowe bez remisu)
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
                w_avg, ref_odds, sharp_cnt, spread = compute_market_metrics(q_list)
                side_stats[name] = (w_avg, ref_odds, sharp_cnt, spread, len(q_list))

        if len(side_stats) == 2:
            imp_sum = sum(1.0 / v[0] for v in side_stats.values())
            if imp_sum <= MAX_H2H_IMPLIED_SUM:
                for name, (w_avg, ref_odds, sharp_cnt, spread, bm_cnt) in side_stats.items():
                    true_prob = (1.0 / w_avg) / imp_sum
                    ev = (true_prob * ref_odds) - 1.0
                    if (
                        SAFE_LEG_MIN_ODDS <= ref_odds <= SAFE_LEG_MAX_ODDS
                        and true_prob >= SAFE_LEG_MIN_TRUE_PROB
                        and ev >= SAFE_LEG_MIN_EV
                        and spread <= MAX_MARKET_SPREAD
                    ):
                        score = (true_prob * 150.0) + (ev * 120.0) + (sharp_cnt * 1.5) + (bm_cnt * 0.4) - (spread * 30.0)
                        picks.append(
                            {
                                "event_id": event_id,
                                "sport_key": sport_key,
                                "sport_cat": sport_cat,
                                "match_title": match_title,
                                "commence_time": commence_time,
                                "local_kickoff": local_kickoff,
                                "market_key": "h2h",
                                "selection_label": f"Wygrana: {name}",
                                "point": None,
                                "odds": round(ref_odds, 2),
                                "true_prob": round(true_prob, 4),
                                "ev": round(ev, 4),
                                "safety_score": round(score, 4),
                            }
                        )

    # 2. Bezpieczne linie .5 (spreads / totals)
    for mkt_key in ("spreads", "totals"):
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
                    grouped.setdefault((str(name), pt_val), []).append((bm_key, float(price)))

        by_point: Dict[float, List[Tuple[str, List[Tuple[str, float]]]]] = {}
        for (name, pt), q_list in grouped.items():
            by_point.setdefault(pt, []).append((name, q_list))

        for pt, legs in by_point.items():
            if len(legs) != 2:
                continue
            eval_legs = []
            for name, q_list in legs:
                w_avg, ref_odds, sharp_cnt, spread = compute_market_metrics(q_list)
                eval_legs.append((name, w_avg, ref_odds, sharp_cnt, spread, len(q_list)))

            imp_sum = sum(1.0 / item[1] for item in eval_legs)
            if imp_sum > MAX_MARKET_IMPLIED_SUM:
                continue

            for name, w_avg, ref_odds, sharp_cnt, spread, bm_cnt in eval_legs:
                true_prob = (1.0 / w_avg) / imp_sum
                ev = (true_prob * ref_odds) - 1.0
                if (
                    SAFE_LEG_MIN_ODDS <= ref_odds <= SAFE_LEG_MAX_ODDS
                    and true_prob >= SAFE_LEG_MIN_TRUE_PROB
                    and ev >= SAFE_LEG_MIN_EV
                    and spread <= MAX_MARKET_SPREAD
                ):
                    pt_fmt = f"{pt:+g}" if mkt_key == "spreads" else f"{pt:g}"
                    label = f"Handicap: {name} ({pt_fmt})" if mkt_key == "spreads" else f"{name} {pt_fmt}"
                    score = (true_prob * 150.0) + (ev * 120.0) + (sharp_cnt * 1.5) + (bm_cnt * 0.4) - (spread * 30.0)
                    picks.append(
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
                            "safety_score": round(score, 4),
                        }
                    )

    if not picks:
        return []
    picks.sort(key=lambda p: p["safety_score"], reverse=True)
    return [picks[0]]


async def collect_safe_candidates(
    session_type: str, session_date: str, force: bool = False
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    now_utc = datetime.now(timezone.utc)
    used_events = get_used_event_ids(session_type=session_type, session_date=session_date, force=force)
    candidates: List[Dict[str, Any]] = []
    stats = {"sports": 0, "events": 0, "in_window": 0, "safe_picks": 0}

    async with httpx.AsyncClient() as client:
        sports = await get_active_sports(client)
        stats["sports"] = len(sports)

        for sport_key in sports:
            events = await fetch_sport_odds(client, sport_key)
            stats["events"] += len(events)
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

                if commence_dt <= now_utc + timedelta(minutes=5) or commence_dt > now_utc + timedelta(hours=HORIZON_HOURS):
                    continue

                stats["in_window"] += 1
                match_title = f"{ev.get('home_team', 'Home')} vs {ev.get('away_team', 'Away')}"
                local_kickoff = commence_dt.astimezone(TZ_WARSAW).strftime("%d.%m %H:%M")
                bookmakers = ev.get("bookmakers") or []
                if not bookmakers:
                    continue

                ev_picks = evaluate_event_safe_picks(
                    event_id=event_id,
                    sport_key=sport_key,
                    match_title=match_title,
                    commence_time=commence_str,
                    local_kickoff=local_kickoff,
                    bookmakers=bookmakers,
                )
                stats["safe_picks"] += len(ev_picks)
                candidates.extend(ev_picks)

    candidates.sort(key=lambda p: p["safety_score"], reverse=True)
    return candidates, stats


def build_2ako_coupons(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    coupons: List[Dict[str, Any]] = []
    used_events: set = set()
    pool = [c for c in candidates if c["event_id"] not in used_events]

    best_pair: Optional[Tuple[Dict[str, Any], Dict[str, Any], float]] = None
    best_diff = 999.0

    for _ in range(COUPONS_PER_SESSION):
        avail = [c for c in pool if c["event_id"] not in used_events]
        best_pair = None
        best_diff = 999.0

        for i in range(len(avail)):
            for j in range(i + 1, len(avail)):
                a, b = avail[i], avail[j]
                if a["event_id"] == b["event_id"]:
                    continue
                combo = round(float(a["odds"]) * float(b["odds"]), 2)
                if MIN_2AKO_ODDS <= combo <= MAX_2AKO_ODDS:
                    diff = abs(combo - TARGET_2AKO_ODDS)
                    quality = a["safety_score"] + b["safety_score"] - (diff * 25.0)
                    if diff < best_diff or (abs(diff - best_diff) < 0.03 and quality > (best_pair[0]["safety_score"] + best_pair[1]["safety_score"] - abs(best_pair[2] - TARGET_2AKO_ODDS) * 25.0)):
                        best_diff = diff
                        best_pair = (a, b, combo)

        if not best_pair:
            break

        leg_a, leg_b, total_odds = best_pair
        used_events.add(leg_a["event_id"])
        used_events.add(leg_b["event_id"])

        stake = round(STAKE_PLN, 2)
        ewk = round(stake * total_odds, 2)
        coupons.append(
            {
                "stake_pln": stake,
                "total_odds": total_odds,
                "potential_return_pln": ewk,
                "legs": [leg_a, leg_b],
            }
        )

    return coupons


def save_coupons(session_type: str, session_date: str, coupons: List[Dict[str, Any]]) -> None:
    conn = get_db_connection()
    cur = conn.cursor()
    created_at = datetime.now(timezone.utc).isoformat()
    for cp in coupons:
        cur.execute(
            """
            INSERT INTO coupons (
                session_type, session_date, stake_pln, total_odds, potential_return_pln, status, pnl_pln, created_at
            ) VALUES (?, ?, ?, ?, ?, 'PENDING', 0.0, ?)
            """,
            (session_type, session_date, cp["stake_pln"], cp["total_odds"], cp["potential_return_pln"], created_at),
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


def format_message(session_type: str, session_date: str, bankroll: float, coupons: List[Dict[str, Any]]) -> str:
    label = "DZIEN (2AKO ~2.00)" if session_type == "DAY" else "NOC (2AKO ~2.00)"
    lines = [
        f"DOUBLE 2AKO | {label}",
        f"Data: {session_date} | Stawka: {STAKE_PLN:.2f} zl | Bankroll: {bankroll:.2f} zl",
        "",
    ]
    for idx, cp in enumerate(coupons, start=1):
        lines.append(f"KUPON #{idx} [2AKO] | Stawka: {cp['stake_pln']:.2f} zl")
        for leg in cp["legs"]:
            badge = SPORT_BADGES.get(leg["sport_cat"], leg["sport_cat"].upper())
            lines.append(f" - [{leg['local_kickoff']}] [{badge}] {leg['match_title']}")
            lines.append(f"   {leg['selection_label']} @ {leg['odds']:.2f} (Szansa: {leg['true_prob']*100:.1f}%)")
        lines.append(f" AKO: {cp['total_odds']:.2f} | EWK: {cp['potential_return_pln']:.2f} zl")
        lines.append("")
    return "
".join(lines).strip()


async def run_session(
    session_type: str,
    application: Application,
    force: bool = False,
    reply_chat_id: Optional[str] = None,
) -> None:
    now_warsaw = datetime.now(TZ_WARSAW)
    session_date = now_warsaw.strftime("%Y-%m-%d")

    if not force and session_already_sent(session_type, session_date):
        logger.info("Sesja %s na %s juz wyslana.", session_type, session_date)
        return

    candidates, stats = await collect_safe_candidates(session_type, session_date=session_date, force=force)
    coupons = build_2ako_coupons(candidates)
    bankroll = get_bankroll()

    if not coupons:
        msg = (
            f"DOUBLE 2AKO ({session_type} - {session_date}): Brak pary w widełkach {MIN_2AKO_ODDS:.2f}-{MAX_2AKO_ODDS:.2f}.
"
            f"Mecze w oknie: {stats['in_window']} | Bezpieczne nogi: {stats['safe_picks']}."
        )
        if reply_chat_id:
            await application.bot.send_message(chat_id=reply_chat_id, text=msg)
        return

    save_coupons(session_type, session_date, coupons)
    mark_session_sent(session_type, session_date)
    text = format_message(session_type, session_date, bankroll, coupons)

    if CHAT_ID:
        await application.bot.send_message(chat_id=CHAT_ID, text=text)
    if reply_chat_id and reply_chat_id != CHAT_ID:
        await application.bot.send_message(chat_id=reply_chat_id, text=text)


async def cmd_dzien(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat and update.message:
        try:
            await update.message.reply_text("Skladam bezpieczne 2AKO (~2.00) na sesje DZIENNA...")
            await run_session("DAY", context.application, force=True, reply_chat_id=str(update.effective_chat.id))
        except Exception as exc:
            logger.error("Blad cmd_dzien: %s
%s", exc, traceback.format_exc())
            await update.message.reply_text(f"Blad: {exc}")


async def cmd_noc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat and update.message:
        try:
            await update.message.reply_text("Skladam bezpieczne 2AKO (~2.00) na sesje NOCNA...")
            await run_session("NIGHT", context.application, force=True, reply_chat_id=str(update.effective_chat.id))
        except Exception as exc:
            logger.error("Blad cmd_noc: %s
%s", exc, traceback.format_exc())
            await update.message.reply_text(f"Blad: {exc}")


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    conn = get_db_connection()
    won = conn.execute("SELECT COUNT(*) AS c FROM coupons WHERE status = 'WON'").fetchone()["c"]
    lost = conn.execute("SELECT COUNT(*) AS c FROM coupons WHERE status = 'LOST'").fetchone()["c"]
    pend = conn.execute("SELECT COUNT(*) AS c FROM coupons WHERE status = 'PENDING'").fetchone()["c"]
    pnl = conn.execute("SELECT COALESCE(SUM(pnl_pln), 0.0) AS p FROM coupons WHERE status != 'PENDING'").fetchone()["p"]
    conn.close()
    await update.message.reply_text(
        f"DOUBLE 2AKO STATS
Bankroll: {get_bankroll():.2f} zl | PnL: {pnl:+.2f} zl
WON: {won} | LOST: {lost} | PENDING: {pend}"
    )


async def post_init(application: Application) -> None:
    scheduler = AsyncIOScheduler(timezone=TZ_WARSAW)
    scheduler.add_job(
        run_session,
        trigger=CronTrigger(hour=6, minute=0, timezone=TZ_WARSAW),
        args=["DAY", application, False, None],
        id="day_2ako",
        replace_existing=True,
    )
    scheduler.add_job(
        run_session,
        trigger=CronTrigger(hour=20, minute=0, timezone=TZ_WARSAW),
        args=["NIGHT", application, False, None],
        id="night_2ako",
        replace_existing=True,
    )
    scheduler.start()
    application.bot_data["scheduler"] = scheduler
    logger.info("DOUBLE 2AKO BOT uruchomiony.")


def main() -> None:
    if not TELEGRAM_TOKEN:
        raise RuntimeError("Brak TELEGRAM_TOKEN")
    init_db()
    app = Application.builder().token(TELEGRAM_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("dzien", cmd_dzien))
    app.add_handler(CommandHandler("noc", cmd_noc))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
