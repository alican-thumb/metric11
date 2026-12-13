from datetime import datetime, timedelta, timezone
from src.market_signals import candidate, consensus, key

def test_pre_match_market():
    odds = consensus({"AvgH":"2", "AvgD":"3.5", "AvgA":"3.9"})
    assert abs(sum(odds)-1)<1e-8
    assert consensus({"AvgCH":"2","AvgCD":"3.5","AvgCA":"3.9"}) is None
    assert consensus({"AvgH":"NaN","AvgD":"3","AvgA":"4"}) is None
    now = datetime(2026,12,13,12,tzinfo=timezone.utc)
    ko = now+timedelta(hours=4)
    event=key("Fenerbahce","Trabzonspor",ko.date())
    assert event==key("FENERBAHÇE A.Ş.","TRABZONSPOR A.Ş.",ko.date())
    def run(when, timestamp):
        cache={event:{"observed":timestamp.isoformat(),"probabilities":odds}}
        return candidate(cache,"Fenerbahce","Trabzonspor",ko,when,dict(home=.34,draw=.30,away=.36))
    assert run(now,now)["pick"]=="home"
    assert run(now,now+timedelta(minutes=1)) is None
    assert run(now,now-timedelta(days=2)) is None
    assert run(ko,now) is None
    assert key("fake","Fenerbahce",ko.date()) is None

def test_trial_no_backfill_or_rewrite(tmp_path):
    import json
    from src.market_signals import trial
    now = datetime(2026,12,13,12,tzinfo=timezone.utc)
    path = tmp_path/"trial.json"
    match = dict(match_id=1,date_time="13.12.2026 19:00",home_team="Fenerbahçe",
                 away_team="Trabzonspor",is_played=False,home_win_probability=.34,
                 draw_probability=.30,away_win_probability=.36)
    data = {"weeks":[{"matches":[match]}]}
    cache = {key("Fenerbahce","Trabzonspor",now.date()):dict(source="test",
             observed=now.isoformat(),probabilities=[.60,.20,.20])}
    trial(data,cache,now,path)
    before = path.read_bytes()
    match.update(home_win_probability=.4,away_win_probability=.3)
    trial(data,cache,now+timedelta(minutes=1),path)
    assert path.read_bytes()==before
    match.update(is_played=True,actual_score="2 - 0")
    data["weeks"][0]["matches"].append(dict(match,match_id=2))
    scores = trial(data,cache,now+timedelta(hours=7),path)
    assert len(json.loads(path.read_text())["records"]) == 1
    assert scores["baseline"]["hits"]==0 and scores["blend"]["hits"]==1
