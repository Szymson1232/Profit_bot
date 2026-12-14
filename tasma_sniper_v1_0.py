#!/usr/bin/env python3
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
logger = logging.getLogger("VipSessionBot")

TZ_WARSAW = ZoneInfo("Europe/Warsaw")

TELEGRAM_TOKEN = (
    os.getenv("TELEGRAM_TOKEN")
    or os.getenv("BOT_TOKEN")
    or "9258087483:AAGgWBbAdjQ5MGncRHuTjflWBdPG3aG49_o"
).strip()
CHAT_ID = (
    os.getenv("CHANNEL_ID")
    or os.getenv("CHAT_ID")
    or os.getenv("TELEGRAM_CHAT_ID")
    or "-1004306783026"
).strip()
ODDS_API_KEY = (
    os.getenv("ODDS_API_KEY")
    or "955b1fb8ffd4fc8d303caf3110a3dedd"
).strip()
DB_PATH = os.getenv("DB_PATH", "vip_session_37.db").strip()

START_BANKROLL = float(os.getenv("START_BANKROLL", "2000.0"))
STAKE_PLN = float(os.getenv("STAKE_PLN", "200.0"))
HORIZON_HOURS = float(os.getenv("HORIZON_HOURS", "36.0"))
RUN_ON_STARTUP = os.getenv("RUN_ON_STARTUP", "1").strip().lower() in ("1", "true", "yes", "on")
STRICT_MIN_COUPONS = os.getenv("STRICT_MIN_COUPONS", "0").strip().lower() in ("1", "true", "yes", "on")

MIN_COUPONS_PER_SESSION = int(os.getenv("MIN_COUPONS_PER_SESSION", "3"))
MAX_COUPONS_PER_SESSION = int(os.getenv("MAX_COUPONS_PER_SESSION", "7"))
SOLO_MIN_ODDS = float(os.getenv("SOLO_MIN_ODDS", "1.70"))
AKO_MIN_ODDS = float(os.getenv("AKO_MIN_ODDS", "2.00"))
MAX_AKO_ODDS = float(os.getenv("MAX_AKO_ODDS", "25.00"))
MIN_LEGS = int(os.getenv("MIN_LEGS", "2"))
MAX_LEGS = int(os.getenv("MAX_LEGS", "5"))

VIP_LEG_MIN_ODDS = float(os.getenv("VIP_LEG_MIN_ODDS", "1.20"))
VIP_LEG_MAX_ODDS = float(os.getenv("VIP_LEG_MAX_ODDS", "3.50"))
VIP_LEG_MIN_TRUE_PROB = float(os.getenv("VIP_LEG_MIN_TRUE_PROB", "0.22"))
VIP_LEG_MIN_EV = float(os.getenv("VIP_LEG_MIN_EV", "-0.25"))
VIP_MIN_SCORE = float(os.getenv("VIP_MIN_SCORE", "5.0"))

MAX_H2H_IMPLIED_SUM = float(os.getenv("MAX_H2H_IMPLIED_SUM", "1.35"))
MAX_MARKET_IMPLIED_SUM = float(os.getenv("MAX_MARKET_IMPLIED_SUM", "1.35"))
MAX_MARKET_SPREAD = float(os.getenv("MAX_MARKET_SPREAD", "1.50"))
MIN_BOOKMAKERS = int(os.getenv("MIN_BOOKMAKERS", "1"))

SHARP_BOOKMAKERS = {
    "pinnacle", "betfair_ex_eu", "betfair_ex_uk", "matchbook",
    "smarkets", "lowvig", "betonlineag", "williamhill", "bet365", "unibet_eu", "unibet_uk"
}

SPORT_BADGES = {
    "soccer": "PILKA", "basketball": "KOSZ", "icehockey": "HOKEJ",
    "americanfootball": "NFL", "tennis": "TENIS", "baseball": "BASEBALL",
    "esports": "ESPORT", "mma": "MMA", "boxing": "BOKS"
}

def get_sport_category(sport_key: str) -> str:
    return sport_key.split("_", 1)[0].lower()

def get_db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    return conn

def init_db() -> None:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    cur.execute("CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, session_type TEXT NOT NULL, session_date TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(session_type, session_date))")
    cur.execute("CREATE TABLE IF NOT EXISTS coupons (id INTEGER PRIMARY KEY AUTOINCREMENT, session_type TEXT NOT NULL, session_date TEXT NOT NULL, bet_type TEXT NOT NULL DEFAULT 'AKO', stake_pln REAL NOT NULL, total_odds REAL NOT NULL, potential_return_pln REAL NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING', pnl_pln REAL NOT NULL DEFAULT 0.0, created_at TEXT NOT NULL, settled_at TEXT)")
    cur.execute("CREATE TABLE IF NOT EXISTS picks (id INTEGER PRIMARY KEY AUTOINCREMENT, coupon_id INTEGER NOT NULL, event_id TEXT NOT NULL, sport_key TEXT NOT NULL, match_title TEXT NOT NULL, commence_time TEXT NOT NULL, market_key TEXT NOT NULL, selection_label TEXT NOT NULL, point REAL, odds REAL NOT NULL, true_prob REAL NOT NULL, ev REAL NOT NULL, vip_score REAL NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING', FOREIGN KEY (coupon_id) REFERENCES coupons(id))")
    if cur.execute("SELECT 1 FROM state WHERE key = 'bankroll'").fetchone() is None:
        cur.execute("INSERT INTO state (key, value) VALUES ('bankroll', ?)", (f"{START_BANKROLL:.2f}",))
    conn.commit()
    conn.close()

def get_bankroll() -> float:
    conn = get_db_connection()
    row = conn.execute("SELECT value FROM state WHERE key = 'bankroll'").fetchone()
    conn.close()
    return float(row["value"]) if row else START_BANKROLL

def session_already_sent(session_type: str, session_date: str) -> bool:
    conn = get_db_connection()
    row = conn.execute("SELECT 1 FROM sessions WHERE session_type = ? AND session_date = ?", (session_type, session_date)).fetchone()
    conn.close()
    return row is not None

def mark_session_sent(session_type: str, session_date: str) -> None:
    conn = get_db_connection()
    conn.execute("INSERT OR IGNORE INTO sessions (session_type, session_date, created_at) VALUES (?, ?, ?)", (session_type, session_date, datetime.now(timezone.utc).isoformat()))
    conn.commit()
    conn.close()

def get_used_event_ids(session_type: Optional[str] = None, session_date: Optional[str] = None, force: bool = False) -> set:
    conn = get_db_connection()
    if force and session_type and session_date:
        rows = conn.execute("SELECT DISTINCT p.event_id FROM picks p JOIN coupons c ON p.coupon_id = c.id WHERE c.status = 'PENDING' AND c.session_type = ? AND c.session_date = ?", (session_type, session_date)).fetchall()
    else:
        rows = conn.execute("SELECT DISTINCT event_id FROM picks WHERE status = 'PENDING'").fetchall()
    conn.close()
    return {r["event_id"] for r in rows}

async def get_active_sports(client: httpx.AsyncClient) -> List[str]:
    raw = os.getenv("ODDS_SPORTS", "").strip()
    if raw:
        return [s.strip() for s in raw.split(",") if s.strip()]
    if not ODDS_API_KEY:
        logger.warning("Brak ODDS_API_KEY")
        return []
    try:
        resp = await client.get("https://api.the-odds-api.com/v4/sports", params={"apiKey": ODDS_API_KEY}, timeout=15.0)
        rem = resp.headers.get("x-requests-remaining")
        used = resp.headers.get("x-requests-used")
        if rem is not None:
            logger.info("The Odds API kredyty: pozostalo=%s, zuzyto=%s", rem, used)
        if resp.status_code == 200 and isinstance(resp.json(), list):
            keys = [it["key"] for it in resp.json() if it.get("active") and it.get("key")]
            keys.sort(key=lambda k: (0 if k.startswith("soccer_") else 1, k))
            max_sp = int(os.getenv("MAX_SPORTS_PER_SCAN", "30"))
            return keys[:max_sp]
        logger.warning("Status /sports: %s | body=%s", resp.status_code, resp.text[:200])
    except Exception as exc:
        logger.warning("Blad /sports: %s", exc)
    return []

async def fetch_sport_odds(client: httpx.AsyncClient, sport_key: str) -> List[Dict[str, Any]]:
    if not ODDS_API_KEY:
        return []
    url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds"
    for markets in ("h2h,spreads,totals", "h2h"):
        try:
            resp = await client.get(url, params={"apiKey": ODDS_API_KEY, "regions": "eu,uk,us", "markets": markets, "oddsFormat": "decimal", "dateFormat": "iso"}, timeout=15.0)
            if resp.status_code == 422 and markets != "h2h":
                continue
            if resp.status_code == 200 and isinstance(resp.json(), list):
                return resp.json()
            logger.warning("The Odds API %s (%s) status=%s | %s", sport_key, markets, resp.status_code, resp.text[:160])
            return []
        except Exception as exc:
            logger.warning("Blad pobierania kursow %s: %s", sport_key, exc)
            return []
    return []

def compute_vip_metrics(quotes: List[Tuple[str, float]]) -> Tuple[float, float, int, float]:
    w_sum = 0.0
    w_tot = 0.0
    sharp_cnt = 0
    prices = sorted(p for _, p in quotes)
    for bm, price in quotes:
        is_sharp = bm.lower() in SHARP_BOOKMAKERS
        w = 2.5 if is_sharp else 1.0
        if is_sharp:
            sharp_cnt += 1
        w_sum += price * w
        w_tot += w
    w_avg = w_sum / w_tot if w_tot > 0 else prices[0]
    idx = max(0, min(len(prices) - 1, int(len(prices) * 0.45)))
    ref_odds = prices[idx]
    spread = max(prices) - min(prices)
    return w_avg, ref_odds, sharp_cnt, spread

def _score_candidate(true_prob: float, ev: float, sharp_cnt: int, bm_cnt: int, spread: float, imp_sum: float) -> float:
    return (true_prob * 110.0) + (ev * 140.0) + (sharp_cnt * 2.0) + (bm_cnt * 0.6) - (spread * 25.0) - (max(0.0, imp_sum - 1.0) * 50.0)

def evaluate_event_vip_picks(event_id: str, sport_key: str, match_title: str, commence_time: str, local_kickoff: str, bookmakers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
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
                h2h_map.setdefault(str(name), []).append((bm_key, float(price)))
    if len(h2h_map) in (2, 3):
        side_stats: Dict[str, Tuple[float, float, int, float, int]] = {}
        for name, q_list in h2h_map.items():
            if len(q_list) >= MIN_BOOKMAKERS:
                w_avg, ref_odds, sharp_cnt, spread = compute_vip_metrics(q_list)
                side_stats[name] = (w_avg, ref_odds, sharp_cnt, spread, len(q_list))
        if len(side_stats) == len(h2h_map):
            imp_sum = sum(1.0 / v[0] for v in side_stats.values())
            if imp_sum <= MAX_H2H_IMPLIED_SUM:
                for name, (w_avg, ref_odds, sharp_cnt, spread, bm_cnt) in side_stats.items():
                    true_prob = (1.0 / w_avg) / imp_sum
                    ev = (true_prob * ref_odds) - 1.0
                    score = _score_candidate(true_prob, ev, sharp_cnt, bm_cnt, spread, imp_sum)
                    if VIP_LEG_MIN_ODDS <= ref_odds <= VIP_LEG_MAX_ODDS and true_prob >= VIP_LEG_MIN_TRUE_PROB and ev >= VIP_LEG_MIN_EV and spread <= MAX_MARKET_SPREAD and score >= VIP_MIN_SCORE:
                        picks.append({"event_id": event_id, "sport_key": sport_key, "sport_cat": sport_cat, "match_title": match_title, "commence_time": commence_time, "local_kickoff": local_kickoff, "market_key": "h2h", "selection_label": f"Typ: {name}", "point": None, "odds": round(ref_odds, 2), "true_prob": round(true_prob, 4), "ev": round(ev, 4), "vip_score": round(score, 2)})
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
                    if not name or not isinstance(price, (int, float)) or price <= 1.01 or not isinstance(point, (int, float)):
                        continue
                    grouped.setdefault((str(name), float(point)), []).append((bm_key, float(price)))
        by_point: Dict[float, List[Tuple[str, List[Tuple[str, float]]]]] = {}
        for (name, pt), q_list in grouped.items():
            if len(q_list) >= MIN_BOOKMAKERS:
                by_point.setdefault(pt, []).append((name, q_list))
        for pt, legs in by_point.items():
            if len(legs) != 2:
                continue
            eval_legs = []
            for name, q_list in legs:
                w_avg, ref_odds, sharp_cnt, spread = compute_vip_metrics(q_list)
                eval_legs.append((name, w_avg, ref_odds, sharp_cnt, spread, len(q_list)))
            imp_sum = sum(1.0 / item[1] for item in eval_legs)
            if imp_sum > MAX_MARKET_IMPLIED_SUM:
                continue
            for name, w_avg, ref_odds, sharp_cnt, spread, bm_cnt in eval_legs:
                true_prob = (1.0 / w_avg) / imp_sum
                ev = (true_prob * ref_odds) - 1.0
                score = _score_candidate(true_prob, ev, sharp_cnt, bm_cnt, spread, imp_sum)
                if VIP_LEG_MIN_ODDS <= ref_odds <= VIP_LEG_MAX_ODDS and true_prob >= VIP_LEG_MIN_TRUE_PROB and ev >= VIP_LEG_MIN_EV and spread <= MAX_MARKET_SPREAD and score >= VIP_MIN_SCORE:
                    pt_fmt = f"{pt:+g}" if mkt_key == "spreads" else f"{pt:g}"
                    label = f"Handicap: {name} ({pt_fmt})" if mkt_key == "spreads" else f"{name} {pt_fmt}"
                    picks.append({"event_id": event_id, "sport_key": sport_key, "sport_cat": sport_cat, "match_title": match_title, "commence_time": commence_time, "local_kickoff": local_kickoff, "market_key": mkt_key, "selection_label": label, "point": pt, "odds": round(ref_odds, 2), "true_prob": round(true_prob, 4), "ev": round(ev, 4), "vip_score": round(score, 2)})
    if not picks:
        return []
    picks.sort(key=lambda p: p["vip_score"], reverse=True)
    return [picks[0]]

async def collect_vip_candidates(session_type: str, session_date: str, force: bool = False) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    now_utc = datetime.now(timezone.utc)
    used_events = get_used_event_ids(session_type=session_type, session_date=session_date, force=force)
    candidates: List[Dict[str, Any]] = []
    stats = {"sports": 0, "events": 0, "in_window": 0, "vip_picks": 0}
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
                if commence_dt <= now_utc + timedelta(minutes=2) or commence_dt > now_utc + timedelta(hours=HORIZON_HOURS):
                    continue
                stats["in_window"] += 1
                match_title = f"{ev.get('home_team', 'Home')} vs {ev.get('away_team', 'Away')}"
                local_kickoff = commence_dt.astimezone(TZ_WARSAW).strftime("%d.%m %H:%M")
                bookmakers = ev.get("bookmakers") or []
                if len(bookmakers) < MIN_BOOKMAKERS:
                    continue
                ev_picks = evaluate_event_vip_picks(event_id=event_id, sport_key=sport_key, match_title=match_title, commence_time=commence_str, local_kickoff=local_kickoff, bookmakers=bookmakers)
                stats["vip_picks"] += len(ev_picks)
                candidates.extend(ev_picks)
    logger.info("Statystyki skanu (%s): sports=%s events=%s in_window=%s vip_picks=%s", session_type, stats["sports"], stats["events"], stats["in_window"], stats["vip_picks"])
    candidates.sort(key=lambda p: p["vip_score"], reverse=True)
    return candidates, stats

def _combo_odds(legs: List[Dict[str, Any]]) -> float:
    prod = 1.0
    for leg in legs:
        prod *= float(leg["odds"])
    return round(prod, 2)

def build_session_coupons(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    coupons: List[Dict[str, Any]] = []
    blocked_events: set = set()
    stake = round(STAKE_PLN, 2)
    max_ako_slots = max(1, MAX_COUPONS_PER_SESSION - 1)
    for _ in range(max_ako_slots):
        if len(coupons) >= MAX_COUPONS_PER_SESSION:
            break
        pool = [c for c in candidates if c["event_id"] not in blocked_events]
        if len(pool) < MIN_LEGS:
            break
        best_legs: Optional[List[Dict[str, Any]]] = None
        best_metric = -1e9
        def backtrack(idx: int, cur: List[Dict[str, Any]], used_ev: set) -> None:
            nonlocal best_legs, best_metric
            if len(cur) > MAX_LEGS:
                return
            odds_now = _combo_odds(cur)
            if len(cur) >= MIN_LEGS and AKO_MIN_ODDS <= odds_now <= MAX_AKO_ODDS:
                avg_score = sum(x["vip_score"] for x in cur) / len(cur)
                metric = avg_score - (max(0, len(cur) - 3) * 2.5)
                if metric > best_metric:
                    best_metric = metric
                    best_legs = list(cur)
            if len(cur) == MAX_LEGS or odds_now > MAX_AKO_ODDS:
                return
            for i in range(idx, len(pool)):
                item = pool[i]
                if item["event_id"] in used_ev:
                    continue
                nxt_odds = round(odds_now * float(item["odds"]), 2)
                if nxt_odds > MAX_AKO_ODDS:
                    continue
                cur.append(item)
                used_ev.add(item["event_id"])
                backtrack(i + 1, cur, used_ev)
                used_ev.remove(item["event_id"])
                cur.pop()
        backtrack(0, [], set())
        if not best_legs:
            break
        for leg in best_legs:
            blocked_events.add(leg["event_id"])
        total_odds = _combo_odds(best_legs)
        coupons.append({"bet_type": "AKO", "stake_pln": stake, "total_odds": total_odds, "potential_return_pln": round(stake * total_odds, 2), "legs": best_legs})
        if len(coupons) >= MAX_COUPONS_PER_SESSION - 2 and len(coupons) >= MIN_COUPONS_PER_SESSION:
            break
    solo_pool = [c for c in candidates if c["event_id"] not in blocked_events and float(c["odds"]) >= SOLO_MIN_ODDS]
    for item in solo_pool:
        if len(coupons) >= MAX_COUPONS_PER_SESSION:
            break
        blocked_events.add(item["event_id"])
        total_odds = round(float(item["odds"]), 2)
        coupons.append({"bet_type": "SOLO", "stake_pln": stake, "total_odds": total_odds, "potential_return_pln": round(stake * total_odds, 2), "legs": [item]})
    if not coupons:
        return []
    if STRICT_MIN_COUPONS and len(coupons) < MIN_COUPONS_PER_SESSION:
        return []
    return coupons

def save_coupons(session_type: str, session_date: str, coupons: List[Dict[str, Any]]) -> None:
    conn = get_db_connection()
    cur = conn.cursor()
    created_at = datetime.now(timezone.utc).isoformat()
    for cp in coupons:
        cur.execute("INSERT INTO coupons (session_type, session_date, bet_type, stake_pln, total_odds, potential_return_pln, status, pnl_pln, created_at) VALUES (?, ?, ?, ?, ?, ?, 'PENDING', 0.0, ?)", (session_type, session_date, cp.get("bet_type", "AKO"), cp["stake_pln"], cp["total_odds"], cp["potential_return_pln"], created_at))
        coupon_id = cur.lastrowid
        for leg in cp["legs"]:
            cur.execute("INSERT INTO picks (coupon_id, event_id, sport_key, match_title, commence_time, market_key, selection_label, point, odds, true_prob, ev, vip_score, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING')", (coupon_id, leg["event_id"], leg["sport_key"], leg["match_title"], leg["commence_time"], leg["market_key"], leg["selection_label"], leg["point"], leg["odds"], leg["true_prob"], leg["ev"], leg["vip_score"]))
    conn.commit()
    conn.close()

def format_message(session_type: str, session_date: str, bankroll: float, coupons: List[Dict[str, Any]]) -> str:
    label = "DZIEN (3-7 KUPONOW | SOLO >= 1.70, AKO >= 2.00)" if session_type == "DAY" else "NOC (3-7 KUPONOW | SOLO >= 1.70, AKO >= 2.00)"
    lines = [f"VIP SELEKCJA | {label}", f"Data: {session_date} | Stawka: {STAKE_PLN:.2f} zl | Bankroll: {bankroll:.2f} zl", ""]
    for idx, cp in enumerate(coupons, start=1):
        btype = cp.get("bet_type", "AKO" if len(cp["legs"]) > 1 else "SOLO")
        typ_word = "typ" if len(cp["legs"]) == 1 else "typy"
        tag = f"{btype} [{len(cp['legs'])} {typ_word}]"
        lines.append(f"KUPON #{idx} {tag} | Stawka: {cp['stake_pln']:.2f} zl")
        for leg in cp["legs"]:
            badge = SPORT_BADGES.get(leg["sport_cat"], leg["sport_cat"].upper())
            lines.append(f" - [{leg['local_kickoff']}] [{badge}] {leg['match_title']}")
            lines.append(f"   {leg['selection_label']} @ {leg['odds']:.2f} (Szansa: {leg['true_prob']*100:.1f}% | EV: {leg['ev']*100:+.1f}% | VIP: {leg['vip_score']:.1f})")
        lines.append(f" KURS: {cp['total_odds']:.2f} | EWK: {cp['potential_return_pln']:.2f} zl")
        lines.append("")
    return "\n".join(lines).strip()

async def run_session(session_type: str, application: Application, force: bool = False, reply_chat_id: Optional[str] = None) -> None:
    now_warsaw = datetime.now(TZ_WARSAW)
    session_date = now_warsaw.strftime("%Y-%m-%d")
    if not force and session_already_sent(session_type, session_date):
        logger.info("Sesja %s na %s juz wyslana.", session_type, session_date)
        return
    candidates, stats = await collect_vip_candidates(session_type, session_date=session_date, force=force)
    coupons = build_session_coupons(candidates)
    bankroll = get_bankroll()
    if not coupons:
        msg = f"VIP ({session_type} - {session_date}): Brak kuponow spelniajacych kryteria (SOLO min. {SOLO_MIN_ODDS:.2f}, AKO min. {AKO_MIN_ODDS:.2f}).\nMecze w oknie: {stats['in_window']} | Selekcja VIP: {stats['vip_picks']}."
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
            await update.message.reply_text("Skladam sesje DZIENNA (3-7 kuponow: SOLO >= 1.70, AKO >= 2.00)...")
            await run_session("DAY", context.application, force=True, reply_chat_id=str(update.effective_chat.id))
        except Exception as exc:
            logger.error("Blad cmd_dzien: %s\n%s", exc, traceback.format_exc())
            await update.message.reply_text(f"Blad: {exc}")

async def cmd_noc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat and update.message:
        try:
            await update.message.reply_text("Skladam sesje NOCNA (3-7 kuponow: SOLO >= 1.70, AKO >= 2.00)...")
            await run_session("NIGHT", context.application, force=True, reply_chat_id=str(update.effective_chat.id))
        except Exception as exc:
            logger.error("Blad cmd_noc: %s\n%s", exc, traceback.format_exc())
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
    await update.message.reply_text(f"VIP SESSION STATS\nBankroll: {get_bankroll():.2f} zl | PnL: {pnl:+.2f} zl\nWON: {won} | LOST: {lost} | PENDING: {pend}")

async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    today = datetime.now(TZ_WARSAW).strftime("%Y-%m-%d")
    conn = get_db_connection()
    conn.execute("DELETE FROM sessions WHERE session_date = ?", (today,))
    conn.execute("DELETE FROM picks WHERE coupon_id IN (SELECT id FROM coupons WHERE session_date = ? AND status = 'PENDING')", (today,))
    conn.execute("DELETE FROM coupons WHERE session_date = ? AND status = 'PENDING'", (today,))
    conn.commit()
    conn.close()
    await update.message.reply_text(f"Zresetowano dzisiejsze sesje i oczekujace kupony ({today}).")

async def startup_runner(application: Application) -> None:
    logger.info("VIP SESSION BOT wystartowal.")
    if RUN_ON_STARTUP:
        now_w = datetime.now(TZ_WARSAW)
        sess = "NIGHT" if now_w.hour >= 18 or now_w.hour < 5 else "DAY"
        try:
            await run_session(sess, application=application, force=False, reply_chat_id=CHAT_ID or None)
        except Exception as exc:
            logger.warning("Startup sesja nie poszla: %s", exc)

async def post_init(application: Application) -> None:
    scheduler = AsyncIOScheduler(timezone=TZ_WARSAW)
    scheduler.add_job(run_session, trigger=CronTrigger(hour=8, minute=0, timezone=TZ_WARSAW), args=["DAY", application, False, CHAT_ID or None], id="vip_day_37", replace_existing=True)
    scheduler.add_job(run_session, trigger=CronTrigger(hour=20, minute=30, timezone=TZ_WARSAW), args=["NIGHT", application, False, CHAT_ID or None], id="vip_night_37", replace_existing=True)
    scheduler.add_job(startup_runner, trigger="date", run_date=datetime.now(TZ_WARSAW) + timedelta(seconds=2), args=[application], id="vip_startup_37", replace_existing=True)
    scheduler.start()
    application.bot_data["scheduler"] = scheduler

def main() -> None:
    print("Starting VIP SESSION BOT (3-7 coupons)...", flush=True)
    if not TELEGRAM_TOKEN:
        raise RuntimeError("Brak TELEGRAM_TOKEN")
    init_db()
    app = Application.builder().token(TELEGRAM_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("dzien", cmd_dzien))
    app.add_handler(CommandHandler("noc", cmd_noc))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("reset", cmd_reset))
    print("Polling Telegram updates...", flush=True)
    app.run_polling(drop_pending_updates=False)

if __name__ == "__main__":
    main()
