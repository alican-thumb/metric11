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
    if not now-timedelta(hours=36)<=stamp<=now:
        return None
    values = data["probabilities"]
    if len(values)!=3 or not all(0<x<1 for x in values) or not math.isclose(sum(values),1,abs_tol=.001):
        return None
    mixed = {k:.7*probs[k]+.3*v for k,v in zip(("home","draw","away"),values)}
    total = sum(mixed.values())
    return {"version":"market30-v1","observed":data["observed"],
            "pick":max(mixed,key=mixed.get),"probabilities":{k:v/total for k,v in mixed.items()}}

def main():
    r = requests.get(SOURCE,timeout=20)
    r.raise_for_status()
    now = datetime.now(timezone.utc)
    events = {k:v for k,v in read_cache().items() if datetime.fromisoformat(v["observed"])>now-timedelta(hours=36)}
    count=0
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
            events[event]={"probabilities":values,"observed":now.isoformat()}
            count+=1
    if not count:
        print("::warning::No valid T1 odds; keeping previous timestamp, expiry enforced.")
        return
    PATH.write_text(json.dumps({"source":SOURCE,"events":events},indent=2))
    print("T1 upcoming 1X2 events:",count)

if __name__=="__main__":
    main()
