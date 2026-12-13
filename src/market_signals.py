"""Pre-kickoff 1X2 consensus. No closing or retrospective odds in live forecasts."""
import csv
import io
import json
import math
import statistics
import unicodedata
from datetime import datetime, timedelta, timezone

import requests
from src.config import PROCESSED_DIR

PATH = PROCESSED_DIR / "market_1x2_2026_2027.json"
SOURCE = "https://www.football-data.co.uk/fixtures.csv"
CLUBS = ("besiktas fenerbahce galatasaray trabzonspor basaksehir alanyaspor erzurumspor "
         "amed corum gaziantep genclerbirligi goztepe kasimpasa kocaelispor konyaspor rizespor samsunspor eyupspor").split()
ALIASES = {"istanbul buyuksehir":"basaksehir", "istanbul basaksehir":"basaksehir",
           "buyuksehyr":"basaksehir", "gaziantep fk":"gaziantep", "genclerbirligi":"genclerbirligi",
           "konya":"konyaspor", "erzurums bb":"erzurumspor", "erzurum bb":"erzurumspor",
           "corumspor":"corum", "amedspor":"amed", "rizespor":"rizespor"}

def club(s):
    s = unicodedata.normalize("NFKD", s.lower().replace("ı","i")).encode("ascii","ignore").decode().strip()
    if s in ALIASES:
        return ALIASES[s]
    keys = set(s.split()).intersection(CLUBS)
    return keys.pop() if len(keys)==1 else None

def consensus(row):
    lines = []
    for book in ("Avg","B365","BW","PS","WH","VC","BFD","BMGM","LB","BF"):
        try:
            odds = [float(row[book+k]) for k in "HDA"]
        except (ValueError, KeyError, TypeError):
            continue
        if not all(1 < x <= 1000 for x in odds):
            continue
        inv = [1/x for x in odds]
        if not .98 <= sum(inv) <= 1.28:
            continue
        norm = [x/sum(inv) for x in inv]
        if book == "Avg":
            return norm
        lines.append(norm)
    if len(lines) >= 2:
        med = [statistics.median(col) for col in zip(*lines)]
        return [x/sum(med) for x in med]

def key(home, away, date):
    a,b = club(home),club(away)
    return f"{date}:{a}:{b}" if a and b and a!=b else None

def read_cache():
    if not PATH.exists():
        return {}
    return json.loads(PATH.read_text())["events"]

def candidate(cache,home,away,kickoff,now,probs):
    if not kickoff or now>=kickoff:
        return None
    day = kickoff.astimezone(timezone(timedelta(hours=3))).date()
    data = cache.get(key(home,away,day))
    if not data:
        return None
    stamp = datetime.fromisoformat(data["observed"])
    if data.get("kickoff") and datetime.fromisoformat(data["kickoff"])!=kickoff:
        return None
    if not now-timedelta(hours=36)<=stamp<=now:
        return None
    values = data["probabilities"]
    if len(values)!=3 or not all(0<x<1 for x in values) or not math.isclose(sum(values),1,abs_tol=.001):
        return None
    mixed = {k:.7*probs[k]+.3*v for k,v in zip(("home","draw","away"),values)}
    total = sum(mixed.values())
    return {"version":"market30-v1","observed":data["observed"],
            "pick":max(mixed,key=mixed.get),"probabilities":{k:v/total for k,v in mixed.items()}}

def fixtures_csv():
    r = requests.get(SOURCE,timeout=20)
    r.raise_for_status()
    now = datetime.now(timezone.utc)
    events = {}
    for row in csv.DictReader(io.StringIO(r.content.decode("utf-8-sig",errors="replace"))):
        if row.get("Div")!="T1" or row.get("FTR") or row.get("FTHG"):
            continue
        for fmt in ("%d/%m/%Y","%d/%m/%y"):
            try:
                date=datetime.strptime(row["Date"],fmt).date()
                break
            except ValueError:
                continue
        else:
            continue
        if not now.date()<=date<=now.date()+timedelta(days=8):
            continue
        event=key(row["HomeTeam"],row["AwayTeam"],date)
        values=consensus(row)
        if event and values:
            events[event]={"probabilities":values,"observed":now.isoformat(),"source":"football-data"}
    return events

def american(value):
    n=int(value)
    if abs(n)<100:
        raise ValueError("Invalid US quote")
    return 1+(n/100 if n>0 else 100/-n)

def espn(day):
    url="https://site.api.espn.com/apis/site/v2/sports/soccer/tur.1/scoreboard"
    response=requests.get(url,params={"dates":day.strftime("%Y%m%d")},timeout=12)
    response.raise_for_status()
    now=datetime.now(timezone.utc)
    events={}
    for event in response.json().get("events",[]):
        if event.get("status",{}).get("type",{}).get("state")!="pre":
            continue
        kickoff=datetime.fromisoformat(event["date"].replace("Z","+00:00"))
        if kickoff <= now:
            continue
        game=event["competitions"][0]
        names={c["homeAway"]:c["team"]["displayName"] for c in game["competitors"]}
        event_key=key(names["home"],names["away"],kickoff.astimezone(timezone(timedelta(hours=3))).date())
        for line in game.get("odds") or []:
            if not line or not event_key:
                continue
            try:
                row={"Avg"+side[0].upper():american(line["moneyline"][side]["open"]["odds"])
                     for side in ("home","draw","away")}
            except (ValueError,KeyError,TypeError):
                continue
            values=consensus(row)
            if values:
                events[event_key]={"observed":now.isoformat(),"probabilities":values,
                                   "source":"espn-open","kickoff":kickoff.isoformat()}
                break
    return events

def trial(payload, cache, now, path=PROCESSED_DIR / "market_trial_2026_2027.json"):
    """Keep the first paired forecast; never infer a forecast from a result."""
    from src.build_season_fixture_predictions import kickoff_utc
    records = json.loads(path.read_text())["records"] if path.exists() else {}
    results = {}
    for week in payload["weeks"]:
        for match in week["matches"]:
            ko = kickoff_utc(match["date_time"])
            if not ko:
                continue
            teams = [match["home_team"], match["away_team"]]
            event = key(*teams, ko.astimezone(timezone(timedelta(hours=3))).date())
            uid = f"{match['match_id']}:{ko.isoformat()}:{event}"
            if match["is_played"]:
                if uid in records and ko < now:
                    parts = match["actual_score"].split("-")
                    if len(parts)==2 and all(s.strip().isdigit() for s in parts):
                        h,a = map(int,parts)
                        results[uid] = "home" if h>a else "away" if a>h else "draw"
                continue
            if uid in records or not now < ko <= now+timedelta(hours=48):
                continue
            base = dict(home=match["home_win_probability"], draw=match["draw_probability"],
                        away=match["away_win_probability"])
            total = sum(base.values())
            if not .99 <= total <= 1.01 or min(base.values()) < 0:
                continue
            base = {k:v/total for k,v in base.items()}
            blend = candidate(cache,*teams,ko,now,base)
            if blend:
                records[uid] = dict(teams=teams, predicted_at=now.isoformat(),
                                    source=cache[event]["source"], baseline=base, blend=blend)
    metrics = {}
    for arm in ("baseline","blend"):
        hits = loss = 0
        for uid,actual in results.items():
            p = records[uid][arm]
            if arm == "blend":
                p = p["probabilities"]
            hits += max(p,key=p.get)==actual
            loss += sum((v-(side==actual))**2 for side,v in p.items())
        metrics[arm] = dict(matches=len(results),hits=hits,
                            brier=loss/len(results) if results else None)
    path.write_text(json.dumps(dict(metrics=metrics,results=results,records=records),
                               indent=2,ensure_ascii=False))
    return metrics

def main():
    now=datetime.now(timezone.utc)
    events = {k:v for k,v in read_cache().items() if datetime.fromisoformat(v["observed"])>now-timedelta(hours=36)}
    fresh={}
    try:
        fresh.update(fixtures_csv())
    except (requests.RequestException,KeyError,ValueError) as e:
        print("::warning::CSV unavailable",type(e).__name__)
    today=now.astimezone(timezone(timedelta(hours=3))).date()
    for delta in range(3):
        try:
            for k,v in espn(today+timedelta(days=delta)).items():
                fresh.setdefault(k,v)
        except (requests.RequestException,KeyError,ValueError,IndexError) as e:
            print("::warning::ESPN unavailable",type(e).__name__)
    if not fresh:
        print("::warning::No valid T1 odds; keeping previous timestamp, expiry enforced.")
        return
    events.update(fresh)
    PATH.write_text(json.dumps({"events":events},indent=2))
    print("T1 upcoming 1X2 events:",list(fresh))

if __name__=="__main__":
    main()
