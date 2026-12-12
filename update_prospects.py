#!/usr/bin/env python3
"""
Top European Prospects - aggiornamento automatico.

Cosa fa:
 1. Legge i file CSV con i voti (cartella ratings/): Player + 15 aree + Overall.
 2. Cerca sul sito FIBA i roster dei tornei indicati in prospects-config.json
    (solo per trovare l'ID FIBA dei giocatori dei tuoi file).
 3. Per i giocatori trovati legge il profilo FIBA: data di nascita, altezza, club, ruolo.
 4. Assegna ogni giocatore alla fascia d'eta' dalla data di nascita.
 5. Scrive prospects/age-20.csv ... age-16.csv (quelli letti dalla pagina) e
    un rapporto in data/prospects-report.md.

Rispetta robots.txt, aspetta tra una pagina e l'altra e conserva una cache
(data/fiba-cache.json) per non rileggere ogni volta le stesse pagine.
"""
import argparse
import csv
import datetime as dt
import difflib
import io
import json
import os
import pathlib
import re
import sys
import time
import unicodedata
import urllib.robotparser
from collections import OrderedDict, defaultdict

ROOT = pathlib.Path(__file__).resolve().parent
BASE = os.environ.get("FIBA_BASE", "https://www.fiba.basketball").rstrip("/")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36 TheEurostepBot/1.0 (+https://the-eurostep.github.io)")
ROBOTS_AGENT = "TheEurostepBot"

AREAS = OrderedDict([
    ("athleticism", "Athleticism"), ("basketballiq", "Basketball IQ"), ("intangibles", "Intangibles"),
    ("teamimpact", "Team impact"), ("ceiling", "Ceiling"), ("jumpshot", "Jumpshot"),
    ("finishing", "Finishing"), ("passing", "Passing"), ("physicality", "Physicality"),
    ("offballgame", "Off-ball game"), ("perimeterdefense", "Perimeter defense"),
    ("interiordefense", "Interior defense"), ("ballhandling", "Ball-handling"), ("postupgame", "Post-up game"),
    ("rebounding", "Rebounding"),
])
DATA_COLS = ["Player", "Nationality", "Height", "Date of birth"]
HEAD = DATA_COLS + list(AREAS.values()) + ["Overall"]
TABS = ["20", "19", "18", "17", "16"]


def norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def fold(s):
    """minuscolo, senza accenti, senza punteggiatura, spazi singoli"""
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("ø", "o").replace("ł", "l").replace("đ", "d").replace("ß", "ss")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def name_keys(name):
    f = fold(name)
    toks = f.split()
    return {f, " ".join(sorted(toks))} if toks else set()


def clean_country(t):
    """'TürkiyeTUR' / 'Türkiye TUR' -> 'Türkiye'"""
    t = " ".join(str(t or "").split())
    t2 = re.sub(r"\s*\(?\b[A-Z]{3}\)?$", "", t)
    t2 = re.sub(r"(?<=[a-zà-ÿ])[A-Z]{3}$", "", t2)
    return t2.strip() or t


def now():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    try:
        return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None


# --------------------------------------------------------------------------- CSV dei voti
def read_text(path):
    raw = pathlib.Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace")


def parse_csv_text(text):
    first = text.split("\n", 1)[0]
    delim = max([";", ",", "\t"], key=lambda d: first.count(d))
    return [r for r in csv.reader(io.StringIO(text), delimiter=delim)]


def num(v):
    m = re.match(r"^\s*(-?\d+(?:[.,]\d+)?)\s*$", str(v or ""))
    return float(m.group(1).replace(",", ".")) if m else None


def fmt_num(v):
    n = num(v)
    if n is None:
        return ""
    return str(int(n)) if n == int(n) else str(n)


def tab_hint(*texts):
    for t in texts:
        m = re.search(r"(?<!\d)(1[6-9]|20)(?!\d)", str(t or ""))
        if m:
            return m.group(1)
    return None


def read_ratings(folder, report):
    players = OrderedDict()
    files = sorted(pathlib.Path(folder).glob("*.csv"))
    for f in files:
        rows = parse_csv_text(read_text(f))
        hdr_i, best = None, 0
        for i, r in enumerate(rows[:15]):
            n = sum(1 for c in r if norm(c) in AREAS)
            if n > best:
                hdr_i, best = i, n
        if hdr_i is None or best < 6:
            report["errors"].append(f"{f.name}: non trovo la riga con i nomi delle 15 aree (ne servono almeno 6).")
            continue
        header = [norm(c) for c in rows[hdr_i]]
        title = " ".join(" ".join(r) for r in rows[:hdr_i])
        pcol = next((i for i, h in enumerate(header) if h in ("player", "name", "giocatore", "nome")), None)
        if pcol is None:
            report["errors"].append(f"{f.name}: manca la colonna del nome (Player).")
            continue
        idx = {h: i for i, h in enumerate(header) if h in AREAS or h == "overall"}
        extra = {}
        for label, keys in (("Nationality", ("nationality", "country")), ("Club", ("club", "team")),
                            ("Position", ("position",)), ("Height", ("height",)),
                            ("Date of birth", ("dateofbirth", "birthdate", "dob", "born")),
                            ("FIBA ID", ("fibaid", "fibaplayerid"))):
            j = next((i for i, h in enumerate(header) if h in keys), None)
            if j is not None:
                extra[label] = j
        hint = tab_hint(f.stem, title)
        count = 0
        for r in rows[hdr_i + 1:]:
            if pcol >= len(r) or not r[pcol].strip():
                continue
            name = r[pcol].strip()
            rec = {"name": name, "file": f.name, "hint": hint,
                   "ratings": {k: fmt_num(r[i]) if i < len(r) else "" for k, i in idx.items()},
                   "manual": {k: (r[j].strip() if j < len(r) else "") for k, j in extra.items()}}
            key = fold(name)
            if key in players:
                report["warnings"].append(f"Giocatore presente due volte: {name} ({players[key]['file']} e {f.name}). Vale l'ultimo.")
            players[key] = rec
            count += 1
        report["files"].append(f"{f.name}: {count} giocatori")
    return list(players.values())


# --------------------------------------------------------------------------- browser
class Fetcher:
    def __init__(self, delay):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(executable_path=os.environ.get("CHROME_PATH") or None)
        self.ctx = self.browser.new_context(user_agent=UA, locale="en-US")
        self.page = self.ctx.new_page()
        self.delay = delay
        self.last = 0.0
        self.rp = urllib.robotparser.RobotFileParser()
        self.robots_ok = False
        self.robots_info = ""
        try:
            resp = self.ctx.request.get(BASE + "/robots.txt", headers={"User-Agent": UA}, timeout=30000)
            st = resp.status
            if st == 200:
                self.rp.parse(resp.text().splitlines())
                self.robots_ok = True
                cd = self.rp.crawl_delay(ROBOTS_AGENT)
                if cd:
                    self.delay = max(self.delay, float(cd))
                self.robots_info = "robots.txt letto (HTTP 200)."
            elif st == 404:
                self.rp.parse([])
                self.robots_ok = True
                self.robots_info = "robots.txt assente (HTTP 404): nessuna restrizione dichiarata."
            else:
                self.robots_info = f"robots.txt NON leggibile: il sito ha risposto HTTP {st}. Per prudenza non leggo nulla."
        except Exception as e:
            self.robots_info = f"robots.txt NON leggibile ({e}). Per prudenza non leggo nulla."
        print(self.robots_info)
        self.dumps = 0

    def allowed(self, url):
        if not self.robots_ok:
            return False
        return self.rp.can_fetch(ROBOTS_AGENT, url)

    def open(self, url):
        """ritorna (status, anchors[(href,text)], body_text, html) oppure (None, ...) se vietato"""
        if not self.allowed(url):
            return None, [], "", ""
        wait = self.delay - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()
        status = 0
        try:
            resp = self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
            status = resp.status if resp else 0
            try:
                self.page.wait_for_load_state("networkidle", timeout=12000)
            except Exception:
                pass
            for _ in range(4):
                self.page.mouse.wheel(0, 2500)
                self.page.wait_for_timeout(400)
        except Exception as e:
            print("errore pagina", url, e)
            return status, [], "", ""
        anchors = self.page.evaluate(
            "() => [...document.querySelectorAll('a[href]')].map(a => [a.href, (a.textContent||'').replace(/\\s+/g,' ').trim()])")
        text = self.page.evaluate("() => document.body ? document.body.innerText : ''")
        return status, anchors, text, None

    def dump(self, label):
        if self.dumps >= 4:
            return
        self.dumps += 1
        d = ROOT / "debug"
        d.mkdir(exist_ok=True)
        safe = re.sub(r"[^a-z0-9]+", "-", label.lower())[:80]
        (d / f"{safe}.html").write_text(self.page.content(), encoding="utf-8")

    def close(self):
        try:
            self.browser.close()
            self.pw.stop()
        except Exception:
            pass


# --------------------------------------------------------------------------- FIBA: roster
def path_of(href):
    return re.sub(r"^https?://[^/]+", "", href).split("?")[0].split("#")[0].rstrip("/")


def clean_player_text(t, slug):
    t = re.sub(r"^[#\s\d]+", "", t or "").strip()
    t = re.sub(r"\b(Guard|Forward|Center|Centre|Point Guard|Shooting Guard|Small Forward|Power Forward)\b.*$", "", t).strip()
    return t if len(t) >= 3 else slug.replace("-", " ").title()


def scrape_event(fx, slug):
    """ritorna lista giocatori o None se il torneo non esiste"""
    status, anchors, text, _ = fx.open(f"{BASE}/en/events/{slug}/teams")
    if status is None:
        return "blocked"
    team_re = re.compile(rf"^/en/events/{re.escape(slug)}/teams/([^/]+)$")
    teams = OrderedDict()
    for href, t in anchors:
        m = team_re.match(path_of(href))
        if m and not re.match(r"^\d+-", m.group(1)):
            teams.setdefault(m.group(1), t)
    if status and status >= 400 or not teams:
        return None
    players = {}
    for team_slug, label in teams.items():
        st, anc, txt, _ = fx.open(f"{BASE}/en/events/{slug}/teams/{team_slug}")
        if st is None:
            continue
        p_re = re.compile(rf"^/en/events/{re.escape(slug)}/teams/{re.escape(team_slug)}/(\d+)-([^/]+)$")
        found = 0
        for href, t in anc:
            m = p_re.match(path_of(href))
            if not m:
                continue
            pid, pslug = m.group(1), m.group(2)
            rec = players.setdefault(pid, {"id": pid, "slug": pslug, "names": [], "team": team_slug,
                                          "team_name": "", "url": path_of(href)})
            nm = clean_player_text(t, pslug)
            if nm not in rec["names"]:
                rec["names"].append(nm)
            found += 1
        # nome della nazionale: dalla pagina, altrimenti dall'indirizzo
        tname = (label or "").strip()
        first = (txt or "").strip().splitlines()[0:1]
        for p in players.values():
            if p["team"] == team_slug and not p["team_name"]:
                p["team_name"] = tname if 2 < len(tname) < 40 and not re.search(r"\d", tname) else team_slug.replace("-", " ").title()
        if not found:
            fx.dump(f"{slug}-{team_slug}")
    return list(players.values())


def update_rosters(fx, cfg, cache, force, report, deadline):
    year_now = now().year
    events = []
    for y in cfg["years"]:
        for comp in cfg["competitions"]:
            for div in comp["divisions"]:
                events.append((y, comp["slug"].format(year=y, division=div)))
    for y, slug in events:
        if time.time() > deadline:
            report["warnings"].append("Tempo massimo raggiunto: alcuni tornei verranno letti alla prossima esecuzione.")
            break
        old = cache["events"].get(slug)
        age_days = (now() - parse_iso(old["fetched"])).days if old and parse_iso(old.get("fetched", "")) else None
        ttl = 7 if (old and old["status"] != "ok") else (14 if y >= year_now else 180)
        if old and not force and age_days is not None and age_days < ttl:
            continue
        res = scrape_event(fx, slug)
        if res == "blocked":
            report["warnings"].append(f"{slug}: pagina non consentita da robots.txt, saltata.")
            continue
        if res is None:
            if not old or old["status"] != "ok":
                cache["events"][slug] = {"fetched": iso(now()), "status": "missing", "players": []}
            continue
        if not res and old and old["status"] == "ok":
            report["warnings"].append(f"{slug}: nessun giocatore letto, tengo i dati precedenti.")
            continue
        cache["events"][slug] = {"fetched": iso(now()), "status": "ok", "year": y, "players": res}
        print(f"  {slug}: {len(res)} giocatori")


# --------------------------------------------------------------------------- FIBA: profilo
LABELS = ("Date of Birth", "Height", "Club", "Position")
DATE_FORMATS = ("%b %d, %Y", "%B %d, %Y", "%d/%m/%Y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y")


def parse_profile_text(text):
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    label_re = re.compile(r"^(Date of Birth|Height|Club|Position)\b\s*[:\-]?\s*(.*)$", re.I)
    out = {}
    for i, l in enumerate(lines):
        m = label_re.match(l)
        if not m:
            continue
        key = m.group(1).lower()
        val = m.group(2).strip()
        if not val:
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            val = "" if label_re.match(nxt) else nxt
        if val and key not in out:
            out[key] = val
    res = {"dob": "", "height": "", "club": out.get("club", ""), "position": out.get("position", "")}
    d = out.get("date of birth", "")
    for f in DATE_FORMATS:
        try:
            res["dob"] = dt.datetime.strptime(d, f).strftime("%Y-%m-%d")
            break
        except ValueError:
            pass
    m = re.search(r"(\d{2,3})\s*cm", out.get("height", ""))
    if m:
        res["height"] = m.group(1)
    return res


def fetch_profile(fx, rec):
    urls = [f"/en/players/{rec['id']}-{rec['slug']}", rec["url"]]
    best = None
    for u in urls:
        st, anc, txt, _ = fx.open(BASE + u)
        if st is None:
            continue
        p = parse_profile_text(txt)
        if p["dob"] or p["height"]:
            return p
        best = best or p
    if best is None:
        return None
    fx.dump(f"profile-{rec['id']}")
    return best


# --------------------------------------------------------------------------- unione
def build_index(cache):
    """id -> record piu' recente ; chiavi nome -> set(id)"""
    byid, order = {}, []
    evs = sorted(((e.get("year", 0), s, e) for s, e in cache["events"].items() if e["status"] == "ok"),
                 key=lambda x: (x[0], x[1]))
    for y, s, e in evs:
        for p in e["players"]:
            rec = dict(p)
            rec["event"] = s
            rec["year"] = y
            byid[p["id"]] = rec  # i tornei piu' recenti sovrascrivono
    idx = defaultdict(set)
    for pid, rec in byid.items():
        for nm in rec["names"] + [rec["slug"].replace("-", " ")]:
            for k in name_keys(nm):
                idx[k].add(pid)
    return byid, idx


def parse_dob(s):
    for f in DATE_FORMATS + ("%d-%m-%Y", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(s.strip(), f).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def tab_for(dob, ref_year):
    age = ref_year - int(dob[:4])
    if age > 20:
        return "old"
    return "16" if age <= 16 else str(age)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="rilegge tutti i roster e i profili")
    ap.add_argument("--max-minutes", type=float, default=100)
    ap.add_argument("--delay", type=float, default=1.5)
    args = ap.parse_args()
    deadline = time.time() + args.max_minutes * 60

    cfg = json.loads((ROOT / "prospects-config.json").read_text(encoding="utf-8"))
    report = {"errors": [], "warnings": [], "files": [], "lines": []}
    cache_path = ROOT / "data" / "fiba-cache.json"
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    cache.setdefault("events", {})
    cache.setdefault("profiles", {})

    rdir = next((d for d in ROOT.iterdir() if d.is_dir() and d.name.lower() == "ratings"), None)
    if rdir is None:
        print("ERRORE: non trovo la cartella 'ratings' (con i CSV dei voti) nella cartella principale del repository.")
        return 1
    ratings = read_ratings(rdir, report)
    if not ratings:
        print(f"ERRORE: nessun giocatore letto da {rdir.name}/*.csv.")
        for e in report["errors"]:
            print("ERRORE:", e)
        return 1

    ref_year = cfg.get("reference_year") or now().year

    fx = None
    try:
        fx = Fetcher(args.delay)
        report["lines"].insert(0, "ROBOTS  " + fx.robots_info)
        if fx.robots_ok and not fx.rp.can_fetch(ROBOTS_AGENT, BASE + "/en/events/"):
            report["lines"].insert(1, "ROBOTS  Il robots.txt di FIBA vieta la lettura delle pagine dei tornei: non leggo nulla.")
        print("Roster dei tornei...")
        if fx.robots_ok:
            update_rosters(fx, cfg, cache, args.refresh, report, deadline)
        byid, idx = build_index(cache)

        # 1) trovo l'ID FIBA di ogni giocatore
        resolved = {}
        for r in ratings:
            pid = re.sub(r"\D", "", r["manual"].get("FIBA ID", ""))
            if pid:
                if pid in byid:
                    resolved[r["name"]] = pid
                else:
                    report["warnings"].append(f"{r['name']}: l'ID FIBA {pid} non risulta nei tornei letti.")
                continue
            cands = set()
            for k in name_keys(r["name"]):
                cands |= idx.get(k, set())
            if len(cands) == 1:
                resolved[r["name"]] = next(iter(cands))
            elif len(cands) > 1:
                opts = ", ".join(f"{byid[c]['names'][0]} ({byid[c]['team_name']}, ID {c})" for c in sorted(cands))
                report["lines"].append(f"AMBIGUO  {r['name']}: {opts}. Aggiungi la colonna 'FIBA ID' nel tuo file.")
            else:
                close = difflib.get_close_matches(fold(r["name"]), [fold(byid[i]["names"][0]) for i in byid], n=1, cutoff=0.85)
                hint = ""
                if close:
                    hit = next(i for i in byid if fold(byid[i]["names"][0]) == close[0])
                    hint = f" Forse intendevi: {byid[hit]['names'][0]} (ID {hit})?"
                report["lines"].append(f"NON TROVATO  {r['name']}.{hint}")

        # 2) profili (cache 30 giorni)
        need = sorted(set(resolved.values()))
        print(f"Profili da controllare: {len(need)}")
        for pid in need:
            if time.time() > deadline:
                report["warnings"].append("Tempo massimo raggiunto: alcuni profili verranno letti alla prossima esecuzione.")
                break
            old = cache["profiles"].get(pid)
            age_days = (now() - parse_iso(old["fetched"])).days if old and parse_iso(old.get("fetched", "")) else None
            if old and not args.refresh and age_days is not None and age_days < 30 and old["data"].get("dob"):
                continue
            prof = fetch_profile(fx, byid[pid])
            if prof and (prof["dob"] or prof["height"]):
                cache["profiles"][pid] = {"fetched": iso(now()), "data": prof}
            elif not old:
                report["warnings"].append(f"Profilo FIBA illeggibile per ID {pid} ({byid[pid]['names'][0]}).")
    finally:
        if fx:
            fx.close()

    # 3) scrivo le tabelle
    tabs = {t: [] for t in TABS}
    for r in ratings:
        pid = resolved.get(r["name"])
        rec = byid.get(pid) if pid else None
        prof = cache["profiles"].get(pid, {}).get("data", {}) if pid else {}
        man = r["manual"]
        val = {
            "Nationality": clean_country(man.get("Nationality") or (rec["team_name"] if rec else "")),
            "Height": fmt_num(man.get("Height", "")) or prof.get("height", ""),
            "Date of birth": parse_dob(man.get("Date of birth", "")) or prof.get("dob", ""),
        }
        tab = tab_for(val["Date of birth"], ref_year) if val["Date of birth"] else None
        if tab == "old":
            report["lines"].append(f"TROPPO GRANDE  {r['name']} (nato nel {val['Date of birth'][:4]}): non pubblicato.")
            continue
        if tab is None:
            tab = r["hint"] if r["hint"] in TABS else None
            if tab is None:
                report["lines"].append(f"SENZA DATA DI NASCITA  {r['name']}: non pubblicato (aggiungila a mano nel tuo file).")
                continue
            report["lines"].append(f"SENZA DATA DI NASCITA  {r['name']}: messo nella fascia {tab} dal nome del file.")
        row = [r["name"], val["Nationality"], val["Height"], val["Date of birth"]]
        row += [r["ratings"].get(k, "") for k in AREAS] + [r["ratings"].get("overall", "")]
        tabs[tab].append(row)

    out = ROOT / "prospects"
    out.mkdir(exist_ok=True)
    for t in TABS:
        rows = sorted(tabs[t], key=lambda x: -(num(x[-1]) if num(x[-1]) is not None else -1))
        with open(out / f"age-{t}.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEAD)
            w.writerows(rows)
        report["files"].append(f"prospects/age-{t}.csv: {len(rows)} giocatori")

    cache_path.parent.mkdir(exist_ok=True)
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")

    ok = [s for s, e in cache["events"].items() if e["status"] == "ok"]
    miss = [s for s, e in cache["events"].items() if e["status"] != "ok"]
    md = [f"# Rapporto prospects ({now().strftime('%Y-%m-%d %H:%M UTC')})", "",
          f"Anno di riferimento per le fasce d'eta': {ref_year}", ""]
    md += ["## File", *[f"- {x}" for x in report["files"]], ""]
    md += ["## Da controllare", *([f"- {x}" for x in report["lines"]] or ["- niente"]), ""]
    if report["errors"]:
        md += ["## Errori", *[f"- {x}" for x in report["errors"]], ""]
    if report["warnings"]:
        md += ["## Avvisi", *[f"- {x}" for x in report["warnings"]], ""]
    md += [f"## Tornei letti ({len(ok)})", *[f"- {s}: {len(cache['events'][s]['players'])} giocatori" for s in ok], "",
           f"## Tornei non trovati ({len(miss)})", *[f"- {s}" for s in miss], ""]
    (ROOT / "data" / "prospects-report.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    sys.exit(main())
