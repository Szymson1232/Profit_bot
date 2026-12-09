import sqlite3
from datetime import datetime
import pytz
from config import DB_PATH, INITIAL_BANKROLL, TIMEZONE


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS state (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS coupons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_date TEXT NOT NULL,
            session_type TEXT NOT NULL,
            coupon_type TEXT NOT NULL,
            stake_units INTEGER NOT NULL,
            stake_pln REAL NOT NULL,
            total_odds REAL NOT NULL,
            potential_win REAL NOT NULL,
            status TEXT DEFAULT 'PENDING',
            profit_pln REAL DEFAULT 0.0,
            created_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS picks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            coupon_id INTEGER NOT NULL,
            event_id TEXT NOT NULL,
            sport_key TEXT NOT NULL,
            sport_title TEXT NOT NULL,
            home_team TEXT NOT NULL,
            away_team TEXT NOT NULL,
            commence_time TEXT NOT NULL,
            market TEXT NOT NULL,
            selection TEXT NOT NULL,
            raw_outcome TEXT,
            point REAL,
            odds REAL NOT NULL,
            status TEXT DEFAULT 'PENDING',
            result_score TEXT,
            FOREIGN KEY (coupon_id) REFERENCES coupons(id)
        )
    """)

    cur.execute("SELECT value FROM state WHERE key = 'bankroll'")
    if cur.fetchone() is None:
        cur.execute("INSERT INTO state (key, value) VALUES ('bankroll', ?)", (str(INITIAL_BANKROLL),))

    conn.commit()
    conn.close()


def get_bankroll() -> float:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT value FROM state WHERE key = 'bankroll'")
    row = cur.fetchone()
    conn.close()
    return float(row["value"]) if row else INITIAL_BANKROLL


def update_bankroll(delta: float) -> float:
    current = get_bankroll()
    new_val = round(current + delta, 2)
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("UPDATE state SET value = ? WHERE key = 'bankroll'", (str(new_val),))
    conn.commit()
    conn.close()
    return new_val


def session_already_sent(session_date: str, session_type: str) -> bool:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*) as cnt FROM coupons WHERE session_date = ? AND session_type = ?",
        (session_date, session_type),
    )
    cnt = cur.fetchone()["cnt"]
    conn.close()
    return cnt > 0


def get_all_used_event_ids() -> set:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT event_id FROM picks")
    rows = cur.fetchall()
    conn.close()
    return {r["event_id"] for r in rows}


def save_session_coupons(session_date: str, session_type: str, coupons_data: list) -> list:
    conn = get_conn()
    cur = conn.cursor()
    tz = pytz.timezone(TIMEZONE)
    now_str = datetime.now(tz).isoformat()
    saved_ids = []

    for c in coupons_data:
        cur.execute(
            """
            INSERT INTO coupons (
                session_date, session_type, coupon_type, stake_units,
                stake_pln, total_odds, potential_win, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
            """,
            (
                session_date,
                session_type,
                c["coupon_type"],
                c["stake_units"],
                c["stake_pln"],
                c["total_odds"],
                c["potential_win"],
                now_str,
            ),
        )
        coupon_id = cur.lastrowid
        saved_ids.append(coupon_id)

        for p in c["picks"]:
            cur.execute(
                """
                INSERT INTO picks (
                    coupon_id, event_id, sport_key, sport_title,
                    home_team, away_team, commence_time,
                    market, selection, raw_outcome, point, odds, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING')
                """,
                (
                    coupon_id,
                    p["event_id"],
                    p["sport_key"],
                    p["sport_title"],
                    p["home_team"],
                    p["away_team"],
                    p["commence_time"],
                    p["market"],
                    p["selection"],
                    p.get("raw_outcome"),
                    p.get("point"),
                    p["odds"],
                ),
            )

    conn.commit()
    conn.close()
    return saved_ids


def get_pending_picks():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM picks WHERE status = 'PENDING'")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def update_pick_status(pick_id: int, status: str, result_score: str):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "UPDATE picks SET status = ?, result_score = ? WHERE id = ?",
        (status, result_score, pick_id),
    )
    conn.commit()
    conn.close()


def evaluate_pending_coupons() -> list:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM coupons WHERE status = 'PENDING'")
    pending_coupons = [dict(r) for r in cur.fetchall()]

    settled_notifications = []

    for c in pending_coupons:
        cur.execute("SELECT * FROM picks WHERE coupon_id = ?", (c["id"],))
        picks = [dict(r) for r in cur.fetchall()]

        statuses = [p["status"] for p in picks]
        if "PENDING" in statuses:
            continue

        if "LOST" in statuses:
            c_status = "LOST"
            profit = -c["stake_pln"]
            delta = -c["stake_pln"]
        else:
            effective_odds = 1.0
            for p in picks:
                if p["status"] == "WON":
                    effective_odds *= p["odds"]
                elif p["status"] == "VOID":
                    effective_odds *= 1.0

            effective_odds = round(effective_odds, 2)
            if all(s == "VOID" for s in statuses):
                c_status = "VOID"
                delta = 0.0
                profit = 0.0
            else:
                c_status = "WON"
                win_amount = round(c["stake_pln"] * effective_odds, 2)
                delta = round(win_amount - c["stake_pln"], 2)
                profit = delta

        cur.execute(
            "UPDATE coupons SET status = ?, profit_pln = ? WHERE id = ?",
            (c_status, profit, c["id"]),
        )
        conn.commit()

        new_bankroll = update_bankroll(delta)
        c["status"] = c_status
        c["profit_pln"] = profit
        c["picks"] = picks
        c["new_bankroll"] = new_bankroll
        settled_notifications.append(c)

    conn.close()
    return settled_notifications


def get_global_stats() -> dict:
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("SELECT status, COUNT(*) as cnt FROM picks GROUP BY status")
    pick_counts = {r["status"]: r["cnt"] for r in cur.fetchall()}

    won_picks = pick_counts.get("WON", 0)
    lost_picks = pick_counts.get("LOST", 0)
    void_picks = pick_counts.get("VOID", 0)
    pending_picks = pick_counts.get("PENDING", 0)

    decided_picks = won_picks + lost_picks
    win_rate = round((won_picks / decided_picks) * 100, 1) if decided_picks > 0 else 0.0

    cur.execute("SELECT COALESCE(SUM(stake_pln), 0) as total_staked FROM coupons WHERE status != 'PENDING'")
    total_staked = float(cur.fetchone()["total_staked"])

    cur.execute("SELECT COALESCE(SUM(profit_pln), 0) as net_profit FROM coupons WHERE status != 'PENDING'")
    net_profit = round(float(cur.fetchone()["net_profit"]), 2)

    roi = round((net_profit / total_staked) * 100, 1) if total_staked > 0 else 0.0

    cur.execute("SELECT COALESCE(SUM(stake_pln), 0) as all_staked FROM coupons")
    all_staked = float(cur.fetchone()["all_staked"])

    cur.execute("SELECT COALESCE(SUM(stake_pln), 0) as ako_staked FROM coupons WHERE coupon_type = 'AKO2'")
    ako_staked = float(cur.fetchone()["ako_staked"])

    ako_share = round((ako_staked / all_staked) * 100, 1) if all_staked > 0 else 100.0

    conn.close()
    return {
        "bankroll": get_bankroll(),
        "won_picks": won_picks,
        "lost_picks": lost_picks,
        "void_picks": void_picks,
        "pending_picks": pending_picks,
        "win_rate": win_rate,
        "net_profit": net_profit,
        "roi": roi,
        "ako_share": ako_share,
    }
