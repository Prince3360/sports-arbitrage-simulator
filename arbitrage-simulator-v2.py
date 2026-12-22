import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_URL = "https://api.prop-line.com/v1"
USE_LIVE_API = False  # Set to True to fetch live data from PropLine API

TOTAL_BUDGET_INR = 10000
FAVORITE_WEIGHT = 0.5
ROUND_STEP_INR = 10
MAX_IMPLIED_PROB = 0.99

DAILY_QUOTA_LIMIT = 30000
MAX_REQUESTS_PER_RUN = 500
RECHECK_COOLDOWN_HOURS = 6

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLE_SNAPSHOT_FILE = os.path.join(HERE, "arbsimulator_odds_snapshots_example.json")
USAGE_FILE = os.path.join(HERE, "arbsimulator_usage.json")
SPORTS_CACHE_FILE = os.path.join(HERE, "arbsimulator_sports_cache.json")
SNAPSHOT_FILE = os.path.join(HERE, "arbsimulator_odds_snapshots.json")
SECRETS_FILE = os.path.join(HERE, "secrets.json")

IST = timezone(timedelta(hours=5, minutes=30))
DESIRED_BOOK_KEYWORDS = []


PRIORITY_SPORT_KEYWORDS = [
    "nba", "euroleague", "ipl", "cricket", "t20", "atp", "wta",
    "epl", "premier_league", "champions_league", "la_liga", "serie_a",
    "bundesliga", "ligue_1", "nfl", "mlb", "nhl",
]


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:  
        json.dump(data, f, indent=2)  


secrets = load_json(SECRETS_FILE, {})
API_KEY = os.getenv("PROP_LINE_API_KEY") or secrets.get("prop_line_api_key", "")


class QuotaManager:
    def __init__(self, path=USAGE_FILE, daily_cap=DAILY_QUOTA_LIMIT, run_cap=MAX_REQUESTS_PER_RUN):
        self.path = path
        self.daily_cap = daily_cap
        self.run_cap = run_cap
        self.run_used = 0
        raw = load_json(path, {})
        if isinstance(raw, dict) and isinstance(raw.get("days"), dict):
            self.data = {
                "days": raw["days"],
                "daily_remaining": raw.get("daily_remaining"),
            }
        else:
            # Handle old {"YYYY-MM": count} files cleanly
            self.data = {"days": {}, "daily_remaining": None}

    def _today(self):
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    @property
    def daily_used(self):
        return self.data["days"].get(self._today(), 0)

    def can_request(self):
        rem = self.data.get("daily_remaining")
        if rem is not None and rem <= 0:
            return False
        return self.run_used < self.run_cap and self.daily_used < self.daily_cap

    def sync_headers(self, headers):
        if not headers:
            return
        raw_rem = headers.get("X-Daily-Remaining") or headers.get("RateLimit-Remaining")
        if raw_rem is not None:
            try:
                self.data["daily_remaining"] = int(raw_rem)
            except ValueError:
                pass
        save_json(self.path, self.data)

    def record_ok(self, headers=None):
        day = self._today()
        self.data["days"][day] = self.daily_used + 1
        self.run_used += 1
        self.sync_headers(headers)

    def status(self):
        rem = self.data.get("daily_remaining")
        rem_part = f" | left: {rem}" if rem is not None else ""  
        return f"run {self.run_used}/{self.run_cap} | today {self.daily_used}/{self.daily_cap}{rem_part}"  


quota = QuotaManager()


def api_get(endpoint, params=None, cooldown=0.8, retries=2):
    if not API_KEY:
        raise RuntimeError("No API key found. Add it to secrets.json or PROP_LINE_API_KEY.")  

    clean = {k: v for k, v in (params or {}).items() if v is not None}
    qs = f"?{urllib.parse.urlencode(clean)}" if clean else ""
    url = f"{BASE_URL}/{endpoint.lstrip('/')}{qs}"

    for attempt in range(retries + 1):
        if not quota.can_request():
            raise RuntimeError(f"hit quota limit ({quota.status()})")  

        time.sleep(cooldown)
        req = urllib.request.Request(
            url,
            headers={"X-API-Key": API_KEY, "Accept": "application/json", "User-Agent": "arb-sim/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                quota.record_ok(resp.headers)
                body = resp.read().decode("utf-8", errors="replace").strip()
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as e:
            quota.sync_headers(e.headers)
            msg = e.read().decode("utf-8", errors="replace")
            if e.code == 429 and attempt < retries:
                wait = min(float(e.headers.get("Retry-After") or 5), 30)
                time.sleep(wait)
                continue
            raise RuntimeError(f"HTTP {e.code} on /{endpoint}: {msg}")  
        except urllib.error.URLError as e:
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise RuntimeError(f"network error on /{endpoint}: {e}")  


def get_sports(force_refresh=False):
    cached = load_json(SPORTS_CACHE_FILE, {})
    if not force_refresh and cached.get("sports") and time.time() - cached.get("ts", 0) < 7 * 86400:
        print("using cached sports")  
        return cached["sports"]

    payload = api_get("sports")
    raw_list = payload if isinstance(payload, list) else payload.get("data", [])
    sports = [
        {
            "key": str(s["key"]),
            "title": str(s.get("title") or s["key"]),
        }
        for s in raw_list
        if s.get("active", True) is not False and s.get("key")  
    ]
    save_json(SPORTS_CACHE_FILE, {"ts": time.time(), "sports": sports})
    return sports


def pick_sports(sports):
    if not PRIORITY_SPORT_KEYWORDS:
        return sports
    picked = [
        s for s in sports
        if any(kw in f"{s['key']} {s['title']}".lower() for kw in PRIORITY_SPORT_KEYWORDS)
    ]
    return picked or sports


def parse_utc(iso_str):
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except ValueError:
        return None


def format_ist(iso_str):
    dt = parse_utc(iso_str)
    if not dt:
        return "unknown time"  
    mins = int((dt - datetime.now(timezone.utc)).total_seconds() // 60)
    rel = f"in {mins // 60}h {mins % 60}m" if mins >= 0 else "started"
    return f"{dt.astimezone(IST).strftime('%d %b %Y, %I:%M %p IST')} ({rel})"


def american_to_decimal(price):
    # api sometimes still sends american odds even when oddsFormat=decimal  
    if price is None:
        return None
    try:
        val = float(price)
    except (TypeError, ValueError):
        return None
    if val <= -100:
        dec = 1.0 + 100.0 / abs(val)
    elif val >= 100:
        dec = 1.0 + val / 100.0
    elif val > 1.0:
        dec = val
    else:
        return None
    return round(dec, 4)


def parse_h2h_books(bookmakers):
    books = {}
    if not bookmakers:  
        return books
    for b in bookmakers:
        key = str(b.get("key") or b.get("title") or "").lower().strip()  
        if not key:
            continue
        if DESIRED_BOOK_KEYWORDS and not any(kw in key for kw in DESIRED_BOOK_KEYWORDS):
            continue
        for m in b.get("markets", []):
            if m.get("key") == "h2h":  
                odds = {}
                for o in m.get("outcomes", []):
                    name = str(o.get("name", "")).strip()
                    dec = american_to_decimal(o.get("price"))
                    if name and dec and dec > 1.0:
                        odds[name] = dec
                if len(odds) in (2, 3):
                    books[key] = odds
                    break
    return books


def prune_store(store):
    now_ts = time.time()
    now_utc = datetime.now(timezone.utc)
    cooldown_sec = RECHECK_COOLDOWN_HOURS * 3600

    store["checked_sports"] = {
        k: ts for k, ts in store.get("checked_sports", {}).items() if now_ts - float(ts) < cooldown_sec
    }
    store["events"] = [
        ev for ev in store.get("events", [])
        if (dt := parse_utc(ev.get("start_time"))) is None or dt > now_utc
    ]
    return store


def fetch_events():
    print(f"scanning propline ({quota.status()})")  
    targets = pick_sports(get_sports())
    store = prune_store(load_json(SNAPSHOT_FILE, {"checked_sports": {}, "events": []}))
    by_id = {ev["fixture_id"]: ev for ev in store["events"] if "fixture_id" in ev}

    now = datetime.now(timezone.utc)
    earliest, latest = now + timedelta(minutes=5), now + timedelta(days=3)

    for sp in targets:
        if not quota.can_request():
            print(f"stopped early: {quota.status()}")  
            break
        key, title = sp["key"], sp["title"]
        if key in store["checked_sports"]:
            continue

        try:
            payload = api_get(f"sports/{key}/odds", {"markets": "h2h", "oddsFormat": "decimal"})
        except RuntimeError as err:
            print(f"  skipped {key}: {err}")  
            if "quota" in str(err):  
                break
            continue

        store["checked_sports"][key] = time.time()
        rows = payload if isinstance(payload, list) else payload.get("data", [])
        kept = 0
        for ev in rows:
            dt = parse_utc(ev.get("commence_time"))
            if dt and (dt < earliest or dt > latest):
                continue
            books = parse_h2h_books(ev.get("bookmakers", []))
            if len(books) >= 2:
                kept += 1
                eid = str(ev.get("id", ""))
                by_id[eid] = {
                    "fixture_id": eid,
                    "sport": title,
                    "match": f"{ev.get('home_team', 'Home')} vs {ev.get('away_team', 'Away')} ({title})",
                    "start_time": ev.get("commence_time"),
                    "books": books,
                }
        print(f"  {key}: kept {kept}/{len(rows)}")  

    store["events"] = list(by_id.values())
    save_json(SNAPSHOT_FILE, store)
    return store["events"]


def compute_stakes(best_prices, budget, fav_weight):
    outcomes = list(best_prices.keys())
    inv = {k: 1.0 / best_prices[k]["odds"] for k in outcomes}
    total_p = sum(inv.values())

    if len(outcomes) == 2 and total_p < 1.0:
        a, b = outcomes
        fav, dog = (a, b) if best_prices[a]["odds"] <= best_prices[b]["odds"] else (b, a)
        w = max(0.5, min(1.0, float(fav_weight)))
        eq_profit = budget / total_p - budget
        dog_profit = eq_profit * (2.0 * (1.0 - w))
        dog_stake = min(budget, (budget + dog_profit) / best_prices[dog]["odds"])
        stakes = {fav: budget - dog_stake, dog: dog_stake}
    else:
        stakes = {k: budget * (inv[k] / total_p) for k in outcomes}


    step = max(1, int(ROUND_STEP_INR))
    return {k: int(round((stakes[k]) / step) * step) for k in outcomes}


def display_labels(match_str, is_three_way):
    core = re.sub(r"\s*\([^)]*\)\s*$", "", str(match_str)).strip()
    parts = re.split(r"\s+vs\.?\s+", core, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) == 2:
        labels = {"team_1": parts[0].strip(), "team_2": parts[1].strip()}
    else:
        labels = {"team_1": "Team 1", "team_2": "Team 2"}
    if is_three_way:
        labels["draw"] = "Draw"
    return labels


def evaluate_arb(ev, budget=TOTAL_BUDGET_INR, fav_weight=FAVORITE_WEIGHT):
    books = ev["books"]
    lengths = [len(d) for d in books.values() if len(d) in (2, 3)]
    if not lengths:
        return None

    is_three_way = 3 in lengths
    slots = ["team_1", "team_2", "draw"] if is_three_way else ["team_1", "team_2"]
    best = {slot: {"book": None, "odds": 0.0} for slot in slots}

    # match by position instead of name so team typos/abbreviations don't break it  
    for book, odds_map in books.items():
        values = list(odds_map.values())
        if len(values) != len(slots):
            continue
        for slot, price in zip(slots, values):
            if price > best[slot]["odds"]:  
                best[slot] = {"book": book, "odds": float(price)}

    if any(v["odds"] <= 1.0 for v in best.values()):
        return None

    total_p = sum(1.0 / v["odds"] for v in best.values())
    if total_p >= MAX_IMPLIED_PROB:
        return None

    stakes = compute_stakes(best, budget, fav_weight)
    invested = sum(stakes.values())
    if invested <= 0:
        return None

    labels = display_labels(ev.get("match", ""), is_three_way)
    legs = {
        labels[slot]: {
            "book": best[slot]["book"],
            "odds": best[slot]["odds"],
            "stake": stakes[slot],
            "net": round(stakes[slot] * best[slot]["odds"] - invested, 2),
        }
        for slot in slots
    }
    min_profit = min(v["net"] for v in legs.values())
    return {
        "sport": ev["sport"],
        "match": ev["match"],
        "kickoff": format_ist(ev.get("start_time")),
        "market": f"{len(slots)}-Way",
        "is_true_arb": total_p < 1.0,
        "implied_pct": round(total_p * 100, 2),
        "invested": invested,
        "min_profit": min_profit,
        "roi_pct": round(min_profit / invested * 100, 2),
        "legs": legs,
    }


if __name__ == "__main__":
    if USE_LIVE_API:
        events = fetch_events()
    else:
         events = []
         if os.path.exists(SNAPSHOT_FILE):
            store = prune_store(load_json(SNAPSHOT_FILE, {"checked_sports": {}, "events": []}))
            events = store.get("events", [])
            if events:
                print(f"[OFFLINE] {len(events)} cached matches.")
            else:
                print("[OFFLINE] Snapshot file is empty or expired, checking example file...")

         if not events and os.path.exists(EXAMPLE_SNAPSHOT_FILE):
              store = load_json(EXAMPLE_SNAPSHOT_FILE, {"checked_sports": {}, "events": []})
              events = store.get("events", [])
              print(f"[DEMO] {len(events)} example matches (pruning disabled).")
         elif not events:
             print("No example snapshot file found. You also do not have any usable snapshot data. Please run with USE_LIVE_API=True at least once to fetch data, or download the example snapshot file from the repository.")


    found = 0
    for ev in events:
        res = evaluate_arb(ev)
        if not res:
            continue
        found += 1
        tag = "TRUE ARB" if res["is_true_arb"] else "NEAR ARB"
        print(f"[{tag}] {res['match']} ({res['market']}) | {res['kickoff']}")
        print(f"  Implied: {res['implied_pct']}% | In: INR {res['invested']} | Min profit: INR {res['min_profit']} ({res['roi_pct']}%)")
        for name, leg in res["legs"].items():
            print(f"  - {name}: INR {leg['stake']} @ {leg['odds']} on {leg['book']} (net {leg['net']})")

    if found == 0:
        print("No matches found in current pool.")