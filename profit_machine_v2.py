import itertools
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def get_warsaw_tz():
    try:
        return ZoneInfo("Europe/Warsaw")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=1))


TZ = get_warsaw_tz()
HOURS = (7, 21)

BOT_ID = "9115089592"
ODDS_KEY = os.getenv("ODDS_API_KEY", "").strip() or "2264b5b480b101bce64d511e7a932886"
TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or "9115089592:AAHLuJyM4vlKl8GmurXYaayvqOrjAOnkiC0"
ENV_CHAT = os.getenv("TELEGRAM_CHAT_ID", "").strip()

BANKROLL_START = 50.0
TARGET_ODDS = 2.50
MIN_ODDS = 2.15
MAX_ODDS = 3.10
MAX_START_HOURS = 36
START_MIN_HOUR = 11
START_MAX_HOUR = 21
START_MAX_MINUTE = 30
STATE_PATH = Path("challenge_state.json")
SPORTS = [
    "basketball_nba",
    "icehockey_nhl",
    "soccer_epl",
    "soccer_poland_ekstraklasa",
]


def log(msg):
    ts = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
    print("[" + ts + "] " + str(msg), flush=True)


def fetch_json(url, params=None):
    full_url = url
    if params:
        full_url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(full_url, headers={"User-Agent": "ChallengeBot/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        log("HTTP " + str(err.code) + " dla " + url)
        return None
    except Exception as err:
        log("Blad GET: " + str(err))
        return None


def load_state():
    if STATE_PATH.exists():
        try:
            txt = STATE_PATH.read_text(encoding="utf-8").strip()
            if txt:
                return json.loads(txt)
        except Exception:
            pass
    data = {
        "series": 1,
        "step": 0,
        "bankroll": BANKROLL_START,
        "last_slot": None,
        "chat_id": None,
    }
    save_state(data)
    return data


def save_state(data):
    try:
        STATE_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as err:
        log("Blad zapisu stanu: " + str(err))


def resolve_chat_id(state):
    if ENV_CHAT and ENV_CHAT != BOT_ID:
        return ENV_CHAT

    saved = str(state.get("chat_id") or "").strip()
    if saved and saved != BOT_ID:
        return saved

    updates_url = "https://api.telegram.org/bot" + TG_TOKEN + "/getUpdates"
    data = fetch_json(updates_url)
    if isinstance(data, dict) and data.get("ok"):
        for item in reversed(data.get("result", [])):
            msg = item.get("message") or item.get("channel_post") or item.get("my_chat_member") or {}
            chat = msg.get("chat") or {}
            cid = chat.get("id")
            if cid is not None and str(cid) != BOT_ID:
                cid_str = str(cid)
                state["chat_id"] = cid_str
                save_state(state)
                log("Wykryto chat_id: " + cid_str)
                return cid_str
    return None


def send_telegram(state, text):
    chat_id = resolve_chat_id(state)
    if not chat_id:
        log("Brak chat_id: wyslij dowolna wiadomosc do bota na Telegramie.")
        return

    url = "https://api.telegram.org/bot" + TG_TOKEN + "/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    raw = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        headers={"Content-Type": "application/json", "User-Agent": "ChallengeBot/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
        log("Wyslano na Telegram (chat_id=" + str(chat_id) + ").")
    except urllib.error.HTTPError as err:
        detail = ""
        try:
            detail = err.read().decode("utf-8", errors="ignore")[:180]
        except Exception:
            detail = ""
        log("Blad Telegram HTTP " + str(err.code) + " | " + detail)
    except Exception as err:
        log("Blad Telegram: " + str(err))


def parse_dt(raw_val):
    return datetime.fromisoformat(str(raw_val).replace("Z", "+00:00")).astimezone(TZ)


def allowed_hour_for_start(ev_dt):
    if START_MIN_HOUR <= ev_dt.hour < START_MAX_HOUR:
        return True
    if ev_dt.hour == START_MAX_HOUR and ev_dt.minute <= START_MAX_MINUTE:
        return True
    return False


def extract_legs_from_event(ev, now_dt, max_dt, strict_start_window=False):
    commence = ev.get("commence_time")
    if not commence:
        return []
    try:
        ev_dt = parse_dt(commence)
    except Exception:
        return []
    if ev_dt <= now_dt or ev_dt > max_dt:
        return []
    if strict_start_window and not allowed_hour_for_start(ev_dt):
        return []

    ev_id = str(ev.get("id") or "")
    match_name = str(ev.get("home_team", "")) + " vs " + str(ev.get("away_team", ""))
    ev_key = ev_id or (match_name + "@" + ev_dt.isoformat())
    match_time = ev_dt.strftime("%d.%m %H:%M CET")

    best_by_outcome = {}
    for bm in ev.get("bookmakers", []):
        bm_title = str(bm.get("title", "Bookmaker"))
        for mkt in bm.get("markets", []):
            if mkt.get("key") != "h2h":
                continue
            for out in mkt.get("outcomes", []):
                sel = str(out.get("name", "")).strip()
                if not sel:
                    continue
                try:
                    price = float(out.get("price", 0.0))
                except Exception:
                    continue
                if price < 1.15 or price > 5.50:
                    continue
                prev = best_by_outcome.get(sel)
                if prev is None or abs(price - 1.58) < abs(prev["odds"] - 1.58):
                    best_by_outcome[sel] = {
                        "ev_key": ev_key,
                        "match": match_name,
                        "time": match_time,
                        "bm": bm_title,
                        "pick": sel,
                        "odds": round(price, 2),
                    }

    return list(best_by_outcome.values())


def fetch_all_events():
    events_by_sport = {}
    for sp in SPORTS:
        url = "https://api.the-odds-api.com/v4/sports/" + sp + "/odds"
        params = {
            "apiKey": ODDS_KEY,
            "regions": "eu",
            "markets": "h2h",
            "oddsFormat": "decimal",
        }
        items = fetch_json(url, params)
        if isinstance(items, list):
            events_by_sport[sp] = items
            log("Sport " + sp + ": pobrano " + str(len(items)) + " meczow.")
        else:
            events_by_sport[sp] = []
        time.sleep(0.2)
    return events_by_sport


def collect_legs_from_cache(events_by_sport, strict_start_window=False):
    now_dt = datetime.now(TZ)
    max_dt = now_dt + timedelta(hours=MAX_START_HOURS)
    legs = []

    for sp in SPORTS:
        for ev in events_by_sport.get(sp, []):
            legs.extend(
                extract_legs_from_event(
                    ev,
                    now_dt,
                    max_dt,
                    strict_start_window=strict_start_window,
                )
            )

    return legs


def build_best_combo(legs, size, tier_penalty):
    if len(legs) < size:
        return None

    sorted_legs = sorted(legs, key=lambda x: abs(x["odds"] - (1.58 if size == 2 else 1.38)))[:30]
    best_coupon = None
    best_score = 99999.0

    for combo in itertools.combinations(sorted_legs, size):
        unique_events = {leg["ev_key"] for leg in combo}
        if len(unique_events) != size:
            continue

        total_odd = 1.0
        for leg in combo:
            total_odd *= float(leg["odds"])
        total_odd = round(total_odd, 2)

        if MIN_ODDS <= total_odd <= MAX_ODDS:
            score = tier_penalty + abs(total_odd - TARGET_ODDS)
            if score < best_score:
                best_score = score
                kind = "SINGIEL" if size == 1 else ("AKO2" if size == 2 else "AKO3")
                best_coupon = {
                    "kind": kind,
                    "legs": list(combo),
                    "odds": total_odd,
                }

    return best_coupon


def pick_from_legs(legs):
    if not legs:
        return None

    candidates = [
        build_best_combo(legs, 2, 0.0),
        build_best_combo(legs, 3, 0.45),
        build_best_combo(legs, 1, 1.10),
    ]
    valid = [c for c in candidates if c is not None]
    if not valid:
        return None

    order_rank = {"AKO2": 0, "AKO3": 1, "SINGIEL": 2}
    valid.sort(key=lambda c: (order_rank.get(c["kind"], 9), abs(c["odds"] - TARGET_ODDS)))
    return valid[0]


def find_best_coupon(strict_start_window=False):
    events_by_sport = fetch_all_events()
    legs = collect_legs_from_cache(events_by_sport, strict_start_window=strict_start_window)
    coupon = pick_from_legs(legs)
    if coupon:
        return coupon, strict_start_window

    # Fallback na pelne okno 36h bez zawezania godziny startu meczu, zeby nie dawac pustego PASS
    if strict_start_window:
        fallback_legs = collect_legs_from_cache(events_by_sport, strict_start_window=False)
        coupon = pick_from_legs(fallback_legs)
        if coupon:
            return coupon, False

    return None, strict_start_window


def run_session(state, label, strict_start_window=False):
    log("Sesja: " + label)
    coupon, used_strict = find_best_coupon(strict_start_window=strict_start_window)
    bankroll = float(state.get("bankroll", BANKROLL_START))
    series = int(state.get("series", 1))

    if coupon:
        step = int(state.get("step", 0)) + 1
        state["step"] = step
        save_state(state)
        odd = float(coupon["odds"])
        ret = round(bankroll * odd, 2)
        prof = round(ret - bankroll, 2)
        win_mode = "11:00-21:30" if used_strict else "36h_ALL"
        leg_lines = []
        for leg in coupon["legs"]:
            leg_lines.append(
                "• <b>"
                + leg["match"]
                + "</b> ("
                + leg["time"]
                + ") — <b>"
                + leg["pick"]
                + "</b> @ <b>"
                + f"{leg['odds']:.2f}"
                + "</b> ["
                + leg["bm"]
                + "]"
            )
        msg = (
            "<b>CHALLENGE #" + str(series) + " | KROK #" + str(step) + " (" + coupon["kind"] + ")</b>\n"
            + "Sesja: <b>" + label + "</b> (" + win_mode + ")\n"
            + "\n".join(leg_lines)
            + "\nKurs laczny: <b>" + f"{odd:.2f}" + "</b>\n"
            + "Stawka: <b>" + f"{bankroll:.2f}" + " PLN</b>\n"
            + "Zwrot: <b>" + f"{ret:.2f}" + " PLN</b> (+" + f"{prof:.2f}" + " PLN)"
        )
    else:
        save_state(state)
        msg = (
            "<b>CHALLENGE #" + str(series) + " | " + label + "</b>\n"
            + "Bankroll: <b>" + f"{bankroll:.2f}" + " PLN</b>\n"
            + "Decyzja: <b>PASS</b>\n"
            + "Brak kuponu AKO2/AKO3/SINGIEL w widelkach " + str(MIN_ODDS) + "-" + str(MAX_ODDS) + "."
        )

    send_telegram(state, msg)
    log("Koniec sesji " + label + ": " + (coupon["kind"] if coupon else "PASS"))


def main():
    state = load_state()
    log("Bot online. Seria #" + str(state["series"]) + ", bankroll " + f"{float(state['bankroll']):.2f}" + " PLN")
    try:
        run_session(state, "START_SESSION", strict_start_window=True)
    except Exception as err:
        log("Blad sesji startowej: " + str(err))

    while True:
        try:
            now_dt = datetime.now(TZ)
            if now_dt.hour in HOURS and now_dt.minute == 0:
                slot = now_dt.strftime("%Y-%m-%d") + " " + f"{now_dt.hour:02d}" + ":00 CET"
                if state.get("last_slot") != slot:
                    state["last_slot"] = slot
                    run_session(state, slot, strict_start_window=False)
        except Exception as err:
            log("Blad petli: " + str(err))
        time.sleep(30)


if __name__ == "__main__":
    main()
