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
