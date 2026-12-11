import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import requests
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("profit_machine_v2")

TELEGRAM_TOKEN: str = os.getenv(
    "TELEGRAM_TOKEN", "9258087483:AAG9x_sL222rEU9yn_M_07hwGKWZTgrhD8M"
).strip()
ODDS_API_KEY: str = os.getenv(
    "ODDS_API_KEY", "947ad3cd3933ce09ef91f5031b0c80f"
).strip()
CHANNEL_ID: str = os.getenv(
    "CHANNEL_ID", "-1004306783026"
).strip()

# Zakres kursów na pojedynczy typ pod sensowne AKO2/AKO3 (bez kosmicznych kursów na Draw/dogi)
MIN_ODDS: float = float(os.getenv("MIN_ODDS", "1.45"))
MAX_ODDS: float = float(os.getenv("MAX_ODDS", "2.15"))

# Wykluczone ligi/sporty (np. piłka nożna, australijski NBL)
EXCLUDED_KEYS: tuple[str, ...] = ("soccer", "nbl", "australian")

# Sporty: koszykówka, hokej, futbol amerykański, tenis
SPORT_KEYS: List[str] = [
    "basketball_nba",
    "basketball_euroleague",
    "icehockey_nhl",
    "americanfootball_nfl",
    "tennis_atp",
    "tennis_wta",
]

SPORT_LABELS: Dict[str, str] = {
    "basketball_nba": "Kosz (NBA)",
    "basketball_euroleague": "Kosz (Euroliga)",
    "icehockey_nhl": "Hokej (NHL)",
    "americanfootball_nfl": "Futbol Am. (NFL)",
    "tennis_atp": "Tenis (ATP)",
    "tennis_wta": "Tenis (WTA)",
}

# Rynki w The Odds API: h2h (zwycięzca), spreads (handi), totals (overy/undery)
MARKETS_PARAM: str = "h2h,spreads,totals"


def get_session_window(session: str) -> tuple[datetime, datetime, str]:
    """Zwraca okno czasowe (UTC) dla sesji dziennej ('day') lub nocnej ('night')."""
    now_utc = datetime.now(timezone.utc)
    start_of_day = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)

    if session == "day":
        start_dt = start_of_day + timedelta(hours=6)
        end_dt = start_of_day + timedelta(hours=20)
        label = "DAY"
    else:
        start_dt = start_of_day + timedelta(hours=20)
        end_dt = start_of_day + timedelta(days=1, hours=6)
        label = "NIGHT"

    return start_dt, end_dt, label


def is_excluded_sport(sport_key: str, sport_title: str = "") -> bool:
    haystack = f"{sport_key} {sport_title}".lower()
    return any(bad in haystack for bad in EXCLUDED_KEYS)


def is_draw_outcome(name: str) -> bool:
    return name.strip().lower() in ("draw", "tie", "remis")


def format_outcome_label(market_key: str, outcome: Dict[str, Any]) -> Optional[str]:
    name = str(outcome.get("name", "")).strip()
    if not name or is_draw_outcome(name):
        return None

    point = outcome.get("point")
    if market_key == "h2h":
        return name
    if market_key == "spreads":
        if point is None:
            return f"Handi {name}"
        sign = "+" if float(point) > 0 else ""
        return f"Handi {name} ({sign}{float(point):g})"
    if market_key == "totals":
        if point is None:
            return name
        return f"{name} {float(point):g}"
    return None


def score_candidate(market_key: str, price: float, point: Any) -> float:
    """Preferuje rozsądny kurs w widełkach (środek ok. 1.72) oraz rynki handi/totals/h2h."""
    dist_penalty = abs(price - 1.72) * 10.0
    market_bonus = 0.0
    if market_key in ("spreads", "totals"):
        market_bonus -= 1.2
    if market_key == "spreads" and point is not None and float(point) < 0:
        # Lekki plus za faworyta na handi
        market_bonus -= 0.4
    return dist_penalty + market_bonus


def fetch_candidates(session: str) -> tuple[List[Dict[str, Any]], str]:
    """Pobiera rynki h2h, spreads i totals z The Odds API i wybiera kandydatów."""
    start_dt, end_dt, label = get_session_window(session)
    date_str = datetime.now().strftime("%Y-%m-%d")
    header = f"BETON VIP ({label} - {date_str}):"

    if not ODDS_API_KEY:
        return [], f"{header} Brak klucza ODDS_API_KEY."

    best_per_event: List[Dict[str, Any]] = []

    for sport_key in SPORT_KEYS:
        if is_excluded_sport(sport_key):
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
                logger.warning(
                    "Odds API %s status %s: %s",
                    sport_key,
                    resp.status_code,
                    resp.text[:200],
                )
                continue

            events: List[Dict[str, Any]] = resp.json()
            for ev in events:
                sport_title = str(ev.get("sport_title", ""))
                if is_excluded_sport(sport_key, sport_title):
                    continue

                commence_raw = ev.get("commence_time")
                if not commence_raw:
                    continue
                try:
                    commence_dt = datetime.fromisoformat(commence_raw.replace("Z", "+00:00"))
                except ValueError:
                    continue

                if not (start_dt <= commence_dt <= end_dt):
                    continue

                home = str(ev.get("home_team", "Gospodarz")).strip()
                away = str(ev.get("away_team", "Gość")).strip()

                best_pick: Optional[Dict[str, Any]] = None
                best_score: float = float("inf")

                for bookmaker in ev.get("bookmakers", []):
                    for market in bookmaker.get("markets", []):
                        m_key = str(market.get("key", ""))
                        if m_key not in ("h2h", "spreads", "totals"):
                            continue

                        for outcome in market.get("outcomes", []):
                            try:
                                price = float(outcome.get("price", 0.0))
                            except (TypeError, ValueError):
                                continue

                            if not (MIN_ODDS <= price <= MAX_ODDS):
                                continue

                            label_text = format_outcome_label(m_key, outcome)
                            if not label_text:
                                continue

                            point_val = outcome.get("point")
                            c_score = score_candidate(m_key, price, point_val)
                            if c_score < best_score:
                                best_score = c_score
                                sport_name = SPORT_LABELS.get(sport_key, sport_key)
                                best_pick = {
                                    "sport": sport_name,
                                    "match": f"{home} vs {away}",
                                    "pick": label_text,
                                    "odds": price,
                                    "score": c_score,
                                    "line": f"• [{sport_name}] {home} vs {away} -> {label_text} (@{price:.2f})",
                                }

                if best_pick:
                    best_per_event.append(best_pick)

        except requests.RequestException as exc:
            logger.error("Błąd zapytania dla %s: %s", sport_key, exc)

    best_per_event.sort(key=lambda item: item["score"])

    if not best_per_event:
        msg = (
            f"{header} Brak spotkan spelniajacych kryteria i widełki "
            f"{MIN_ODDS:.2f}-{MAX_ODDS:.2f} w tym oknie (kandydatow po filtrach: 0)."
        )
        return [], msg

    top_picks = best_per_event[:8]
    lines = "\n".join(item["line"] for item in top_picks)

    ako_lines: List[str] = []
    if len(top_picks) >= 2:
        ako2_odds = top_picks[0]["odds"] * top_picks[1]["odds"]
        ako_lines.append(f"AKO2 propozycja: @{ako2_odds:.2f} (2 najlepsze typy)")
    if len(top_picks) >= 3:
        ako3_odds = top_picks[0]["odds"] * top_picks[1]["odds"] * top_picks[2]["odds"]
        ako_lines.append(f"AKO3 propozycja: @{ako3_odds:.2f} (3 najlepsze typy)")

    ako_block = ("\n\n" + "\n".join(ako_lines)) if ako_lines else ""
    summary = (
        f"{header} Wybrano {len(top_picks)} kandydatów "
        f"(h2h / handi / over-under, kursy {MIN_ODDS:.2f}-{MAX_ODDS:.2f}):\n"
        f"{lines}{ako_block}"
    )
    return top_picks, summary


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    text = "\n".join([
        "Profit bot aktywny.",
        "Komendy:",
        "/dzien — analiza sesji dziennej",
        "/noc — analiza sesji nocnej",
    ])
    await update.message.reply_text(text)


async def run_session_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, session: str
) -> None:
    if not update.message:
        return

    session_pl = "dzienna" if session == "day" else "nocna"
    await update.message.reply_text(
        f"Analizuje oferte (h2h, handi, over/under; bez piłki i NBL) na sesje {session_pl}..."
    )

    picks, summary = fetch_candidates(session)
    await update.message.reply_text(summary)

    if CHANNEL_ID and picks:
        try:
            await context.bot.send_message(chat_id=CHANNEL_ID, text=summary)
        except Exception as exc:
            logger.error("Nie udało się wysłać na kanał %s: %s", CHANNEL_ID, exc)


async def dzien_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await run_session_command(update, context, "day")


async def noc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await run_session_command(update, context, "night")


def main() -> None:
    masked = f"{TELEGRAM_TOKEN[:12]}...{TELEGRAM_TOKEN[-5:]}" if len(TELEGRAM_TOKEN) > 17 else "INVALID"
    logger.info(
        "Start bota Profit, token: %s, channel: %s, markets: %s",
        masked,
        CHANNEL_ID,
        MARKETS_PARAM,
    )

    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("dzien", dzien_cmd))
    app.add_handler(CommandHandler("noc", noc_cmd))

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
