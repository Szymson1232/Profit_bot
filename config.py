import os

# Klucze API z Railway Variables (z fallbackiem do wartości z Twojego screena)
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "
9258087483:AAG8GBtZ4DSm2f-xtxGCvdNvhBxm1OrYbGo")
CHAT_ID = os.getenv("CHAT_ID", "-1004306783026")
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "80abbbc41c0248d52cabeba960fc144d")

# Ustawienia Beton VIP
BOT_NAME = "BETON VIP"
TIMEZONE = "Europe/Warsaw"
INITIAL_BANKROLL = 500.0
UNIT_VALUE = 20.0  # 1j = 20 zł (max 5j = 100 zł)

# Harmonogram sesji (czas polski)
DAY_SESSION_HOUR = 6
DAY_SESSION_MINUTE = 0

NIGHT_SESSION_HOUR = 22
NIGHT_SESSION_MINUTE = 0

# Jeśli True -> bot po restarcie/deployu na Railway od razu wyśle aktualną sesję, jeśli jeszcze nie poszła dzisiaj
RUN_ON_STARTUP = os.getenv("RUN_ON_STARTUP", "true").lower() == "true"

# Wymogi kursowe i Betclic Bez Podatku 2.0
MIN_COUPON_ODDS = 1.80         # Twarde minimum kursu łącznego dla KAŻDEGO kuponu (SINGLE i AKO2)
MIN_ODDS_AKO_LEG = 1.20       # Minimalny kurs każdego zdarzenia w AKO2
MIN_ODDS_SINGLE = 1.80         # Singiel sam w sobie musi mieć kurs >= 1.80
MAX_ODDS_SINGLE_LEG = 2.35    # Górny sufit kursu pojedynczego zdarzenia (bez wariackich dogów)
MIN_COUPONS_PER_SESSION = 2
MAX_COUPONS_PER_SESSION = 4

# Baza SQLite (na Railway podepnij Volume pod /data lub zostaw domyślnie)
DB_PATH = os.getenv("DB_PATH", "beton_vip.db")
