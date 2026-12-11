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

# Poprawny odczyt zmiennych ze zrzutu Railway (bez nadpisywania ich na sztywno)
TELEGRAM_TOKEN: str = os.getenv(
    "TELEGRAM_TOKEN", "9258087483:AAG9x_sL222rEU9yn_M_07hwGKWZTgrhD8M"
).strip()
ODDS_API_KEY: str = os.getenv(
    "ODDS_API_KEY", "947ad3cd3933ce09ef91f5031b0c80f"
).strip()
CHANNEL_ID: str = os.getenv(
    "CHANNEL_ID", "-1004306783026"
).strip()
MIN_ODDS: float = float(os.getenv("MIN_ODDS", "1.70"))

# Sporty: koszykówka, hokej, futbol amerykański, tenis (bez piłki nożnej)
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


def fetch_candidates(session: str) -> tuple[List[str], str]:
    """Pobiera mecze z The Odds API i filtruje po oknie sesji oraz minimalnym kursie."""
    start_dt, end_dt, label = get_session_window(session)
    date_str = datetime.now().strftime("%Y-%m-%d")
    header = f"BETON VIP ({label} - {date_str}):"

    if not ODDS_API_KEY:
        return [], f"{header} Brak klucza ODDS_API_KEY."

    picks: List[str] = []

    for sport_key in SPORT_KEYS:
        url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/"
        params = {
            "apiKey": ODDS_API_KEY,
            "regions": "eu,us",
            "markets": "h2h",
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
                commence_raw = ev.get("commence_time")
                if not commence_raw:
                    continue
                try:
                    commence_dt = datetime.fromisoformat(commence_raw.replace("Z", "+00:00"))
                except ValueError:
                    continue

                if not (start_dt <= commence_dt <= end_dt):
                    continue

                home = ev.get("home_team", "Gospodarz")
                away = ev.get("away_team", "Gość")
                best_outcome: Optional[str] = None
                best_odds: float = 0.0

                for bookmaker in ev.get("bookmakers", []):
                    for market in bookmaker.get("markets", []):
                        if market.get("key") != "h2h":
                            continue
                        for outcome in market.get("outcomes", []):
                            price = float(outcome.get("price", 0.0))
                            name = outcome.get("name", "")
                            if price >= MIN_ODDS and price > best_odds:
                                best_odds = price
                                best_outcome = name

                if best_outcome:
                    sport_name = SPORT_LABELS.get(sport_key, sport_key)
                    picks.append(
                        f"• [{sport_name}] {home} vs {away} -> {best_outcome} (@{best_odds:.2f})"
                    )

        except requests.RequestException as exc:
            logger.error("Błąd zapytania dla %s: %s", sport_key, exc)

    if not picks:
        msg = (
            f"{header} Brak spotkan spelniajacych kryteria jakosci i min. kursu "
            f"{MIN_ODDS:.2f} w tym oknie (kandydatow po filtrach: 0)."
        )
        return [], msg

    lines = "\n".join(picks[:10])
    return picks, f"{header} Znaleziono {len(picks)} kandydatów:\n{lines}"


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
        f"Analizuje oferte (Tenis, Hokej, Kosz, Futbol Am.) na sesje {session_pl}..."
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
    logger.info("Start bota Profit, token: %s, channel: %s", masked, CHANNEL_ID)

    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("dzien", dzien_cmd))
    app.add_handler(CommandHandler("noc", noc_cmd))

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
