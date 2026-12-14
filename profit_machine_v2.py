#!/usr/bin/env python3
"""
TASMA SNIPER v1.0 - Generator tasm z pewniakow + quality snipy pod Betclic (0% podatku).
- Stala stawka: 25.00 zl na tasme.
- Baza nog: pewniaki w widełkach ~1.15 - 1.65 z wysokim prawdopodobienstwem.
- Quality Sniper: dopuszcza 1-2 mocne picki z wyzszym kursem (1.66 - 2.60), jesli maja bardzo wysoki EV / true_prob.
- Cel kursu tasmowego: ~40.0 (aby przy 25 zl wyciagac okolice 1000 zl / kafla).
- Horyzont czasowy: 72h (3 najblizsze dni).
- Dyscypliny: Koszykowka, Hokej, Futbol Amerykanski (bez pilki noznej i bez NBL).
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
logger = logging.getLogger("TasmaSniper")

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
DB_PATH = os.getenv("DB_PATH", "tasma_sniper.db").strip()

START_BANKROLL = float(os.getenv("START_BANKROLL", "500.0"))
INITIAL_PNL_OFFSET = float(os.getenv("INITIAL_PNL_OFFSET", "-330.0"))
GOAL_BANKROLL = float(os.getenv("GOAL_BANKROLL", "3000.0"))

STAKE_PLN = float(os.getenv("STAKE_PLN", "25.0"))
HORIZON_HOURS = float(os.getenv("HORIZON_HOURS", "72.0"))

# Parametry tasm i kursow
TARGET_TASMA_ODDS = float(os.getenv("TARGET_TASMA_ODDS", "40.0"))
MIN_TASMA_ODDS = float(os.getenv("MIN_TASMA_ODDS", "25.0"))
MAX_TASMA_ODDS = float(os.getenv("MAX_TASMA_ODDS", "85.0"))
MIN_TASMA_LEGS = int(os.getenv("MIN_TASMA_LEGS", "6"))
MAX_TASMA_LEGS = int(os.getenv("MAX_TASMA_LEGS", "12"))
MAX_TASMAS_PER_SESSION = int(os.getenv("MAX_TASMAS_PER_SESSION", "2"))

# Pewniaki vs Quality Snipy
PEWNIAK_MIN_ODDS = float(os.getenv("PEWNIAK_MIN_ODDS", "1.15"))
PEWNIAK_MAX_ODDS = float(os.getenv("PEWNIAK_MAX_ODDS", "1.65"))
PEWNIAK_MIN_TRUE_PROB = float(os.getenv("PEWNIAK_MIN_TRUE_PROB", "0.55"))

SNIPER_MIN_ODDS = float(os.getenv("SNIPER_MIN_ODDS", "1.66"))
SNIPER_MAX_ODDS = float(os.getenv("SNIPER_MAX_ODDS", "2.60"))
SNIPER_MIN_TRUE_PROB = float(os.getenv("SNIPER_MIN_TRUE_PROB", "0.42"))
SNIPER_MIN_EV = float(os.getenv("SNIPER_MIN_EV", "-0.02"))
MAX_SNIPERS_PER_TASMA = int(os.getenv("MAX_SNIPERS_PER_TASMA", "2"))

MIN_BOOKMAKERS_PER_MARKET = int(os.getenv("MIN_BOOKMAKERS_PER_MARKET", "1"))
MAX_H2H_IMPLIED_SUM = float(os.getenv("MAX_H2H_IMPLIED_SUM", "1.16"))
MAX_MARKET_IMPLIED_SUM = float(os.getenv("MAX_MARKET_IMPLIED_SUM", "1.18"))
MAX_MARKET_SPREAD = float(os.getenv("MAX_MARKET_SPREAD", "0.65"))
MIN_PEWNIAK_EV = float(os.getenv("MIN_PEWNIAK_EV",
