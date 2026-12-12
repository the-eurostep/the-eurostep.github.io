import json
import datetime
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import time
import os
import requests

def parse_shooting_stat(stat_str):
    if "-" in stat_str:
        parts = stat_str.split("-")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            made = int(parts[0])
            att = int(parts[1])
            pct = f"{(made / att * 100):.1f}%" if att > 0 else "0.0%"
            return made, att, pct
    return 0, 0, "0.0%"

def http_get_json(url, timeout=15, tries=3):
    """GET con ritentativi: ritorna il JSON oppure None se fallisce sempre."""
    for attempt in range(tries):
        try:
            res = requests.get(url, timeout=timeout)
            if res.status_code == 200:
                return res.json()
            print(f"HTTP {res.status_code} per {url} (tentativo {attempt + 1})")
        except Exception as e:
            print(f"Errore per {url} (tentativo {attempt + 1}): {e}")
        time.sleep(1.5 * (attempt + 1))
    return None

def parse_nba_box_score(event_id):
    boxscore = {"homePlayers": [], "awayPlayers": []}
    url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={event_id}"
    time.sleep(0.2)
    data = http_get_json(url)
    if data:
        teams_stats = data.get("boxscore", {}).get("players", [])
        if len(teams_stats) >= 2:
            away_data = teams_stats[0].get("statistics", [{}])[0].get("athletes", [])
            home_data = teams_stats[1].get("statistics", [{}])[0].get("athletes", [])
            boxscore["awayPlayers"] = format_nba_players(away_data)
            boxscore["homePlayers"] = format_nba_players(home_data)
    return boxscore

def format_nba_players(athletes_raw):
    formatted = []
    for ath in athletes_raw:
        stats = ath.get("stats", [])
        name = ath.get("athlete", {}).get("displayName", "Player")
        
        min_val = stats[0] if len(stats) > 0 else "0"
        pts = int(stats[1]) if len(stats) > 1 and stats[1].isdigit() else 0
        
        fgm, fga, fg_pct = parse_shooting_stat(stats[2] if len(stats) > 2 else "0-0")
        tpm3, tpa3, tp_pct3 = parse_shooting_stat(stats[3] if len(stats) > 3 else "0-0")
        ftm, fta, ft_pct = parse_shooting_stat(stats[4] if len(stats) > 4 else "0-0")
        
        reb = int(stats[5]) if len(stats) > 5 and stats[5].isdigit() else 0
        ast = int(stats[6]) if len(stats) > 6 and stats[6].isdigit() else 0
        to = int(stats[7]) if len(stats) > 7 and stats[7].isdigit() else 0
        stl = int(stats[8]) if len(stats) > 8 and stats[8].isdigit() else 0
        blk = int(stats[9]) if len(stats) > 9 and stats[9].isdigit() else 0
        oreb = int(stats[10]) if len(stats) > 10 and stats[10].isdigit() else 0
        dreb = int(stats[11]) if len(stats) > 11 and stats[11].isdigit() else 0
        pf = int(stats[12]) if len(stats) > 12 and stats[12].isdigit() else 0
        plus_minus = stats[13] if len(stats) > 13 else "0"
        
        formatted.append({
            "name": name, "min": min_val, "fgm": fgm, "fga": fga, "fg_pct": fg_pct,
            "tpm3": tpm3, "tpa3": tpa3, "tp_pct3": tp_pct3, "ftm": ftm, "fta": fta,
            "ft_pct": ft_pct, "oreb": oreb, "dreb": dreb, "reb": reb, "ast": ast,
            "stl": stl, "blk": blk, "to": to, "pf": pf, "pts": pts, "plusMinus": plus_minus
        })
    return formatted

DATA_FILE = "nba-games-data.json"
TZ_NY = ZoneInfo("America/New_York")
SEASON_START = datetime(2026, 10, 20, tzinfo=TZ_NY).date()
SEASON_END = datetime(2027, 4, 11, tzinfo=TZ_NY).date()
# Finestra "recente" aggiornata ad ogni esecuzione: ultimi 4 giorni e prossimi 2 (ora di New York)
RECENT_BACK, RECENT_FWD = 4, 2


def load_existing():
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            return json.load(f).get("dates", {})
    except Exception:
        return {}


def build_game(ev):
    """Converte un evento ESPN nel formato del sito (senza box score)."""
    event_id = ev.get("id")
    raw_date = ev.get("date", "")
    if not raw_date or not event_id:
        return None, None
    utc_dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
    us_dt = utc_dt.astimezone(TZ_NY)
    date_str = us_dt.strftime("%Y-%m-%d")
    cet_dt = utc_dt.astimezone(ZoneInfo("Europe/Rome"))
    display_time = f"{us_dt.strftime('%H:%M')} ET / {cet_dt.strftime('%H:%M')} CET"

    competitions = ev.get("competitions", [{}])[0]
    home_team, away_team = {}, {}
    for comp in competitions.get("competitors", []):
        if comp.get("homeAway") == "home":
            home_team = comp
        else:
            away_team = comp
    status_type = competitions.get("status", {}).get("type", {}).get("name", "")
    is_played = status_type == "STATUS_FINAL"

    def tinfo(t, default):
        return t.get("team", {}).get("displayName", default), t.get("team", {}).get("logo", "the eurostep rounded.png")

    home_name, home_logo = tinfo(home_team, "Home")
    away_name, away_logo = tinfo(away_team, "Away")
    try:
        home_score = int(home_team.get("score", 0)) if is_played else 0
        away_score = int(away_team.get("score", 0)) if is_played else 0
    except (TypeError, ValueError):
        home_score = away_score = 0
    return date_str, {
        "id": event_id, "time": display_time,
        "status": "played" if is_played else "upcoming",
        "homeTeam": home_name, "homeLogo": home_logo, "homeScore": home_score,
        "awayTeam": away_name, "awayLogo": away_logo, "awayScore": away_score,
        "boxscore": None,
    }


def fetch_nba_games():
    full = os.environ.get("FULL_REFRESH", "0") == "1"
    existing = load_existing()
    if not existing:
        full = True
    today = datetime.now(TZ_NY).date()

    # Quali giorni scaricare
    days = set()
    if full:
        d = SEASON_START
        while d <= SEASON_END:
            days.add(d)
            d += timedelta(days=1)
    for off in range(-RECENT_BACK, RECENT_FWD + 1):
        days.add(today + timedelta(days=off))
    # Giorni passati che hanno ancora partite non concluse (es. sospese/ritardate)
    for ds, games in existing.items():
        try:
            d = datetime.strptime(ds, "%Y-%m-%d").date()
        except ValueError:
            continue
        if d < today and any(g.get("status") != "played" for g in games):
            days.add(d)
    days = sorted(x for x in days if SEASON_START <= x <= SEASON_END)
    print(f"=== Aggiornamento NBA: {len(days)} giorni ({'completo' if full else 'recente'}) ===")

    # Indice id -> (data, partita) dei dati esistenti: i dati vecchi NON si buttano mai
    by_id = {}
    for ds, games in existing.items():
        for g in games:
            by_id[g["id"]] = (ds, g)

    failed_days = 0
    for d in days:
        url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={d.strftime('%Y%m%d')}"
        data = http_get_json(url)
        if data is None:
            failed_days += 1      # si tiene quello che c'era
            continue
        for ev in data.get("events", []):
            date_str, game = build_game(ev)
            if not game:
                continue
            old = by_id.get(game["id"], (None, None))[1]
            if game["status"] == "played":
                # riusa il box score gia' completo, altrimenti (ri)scaricalo
                if old and old.get("boxscore") and (old["boxscore"].get("homePlayers") or old["boxscore"].get("awayPlayers")) \
                        and old.get("status") == "played":
                    game["boxscore"] = old["boxscore"]
                else:
                    game["boxscore"] = parse_nba_box_score(game["id"])
            by_id[game["id"]] = (date_str, game)

    # Ricostruzione del file ordinata per data e orario
    out = {}
    for _, (ds, g) in by_id.items():
        out.setdefault(ds, []).append(g)
    season_data = {"dates": {k: sorted(out[k], key=lambda g: (g["time"], g["id"])) for k in sorted(out)}}

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(season_data, f, ensure_ascii=False, indent=4)
    empty = sum(1 for gs in season_data["dates"].values() for g in gs
                if g["status"] == "played" and not (g["boxscore"] or {}).get("homePlayers"))
    print(f"=== Fatto. Giorni non scaricati: {failed_days}. Partite concluse senza box score: {empty} ===")


if __name__ == "__main__":
    fetch_nba_games()
