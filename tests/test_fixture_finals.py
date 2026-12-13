from datetime import datetime, timezone
from src.collect_tff_season_fixture import fill_finals


def test_only_full_time_exact_match_and_missing_score():
    now = datetime(2026,12,13,18,tzinfo=timezone.utc)
    match = dict(home_team="Fenerbahçe", away_team="Trabzonspor",
                 date_time="13.12.2026 19:00", score="-")
    sides = [dict(homeAway=side,team={"displayName":team},score=score)
             for side,team,score in [("away","Trabzonspor","1"),("home","Fenerbahce","3")]]
    status = dict(name="STATUS_SECOND_HALF", state="in")
    event = dict(status={"type":status},date="2026-12-13T16:00Z",id="fake",
                 competitions=[{"competitors":sides}])

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"events":[event]}

    def run():
        fill_finals([dict(matches=[match])],now,lambda *a,**k: Response())
        return match["score"]

    assert run()=="-"
    status.update(name="STATUS_FULL_TIME",state="post")
    event["date"]="2026-12-13T16:01Z"
    assert run()=="-"
    event["date"]="2026-12-13T16:00Z"
    match["home_team"]="Göztepe"
    assert run()=="-"
    match["home_team"]="Fenerbahçe"
    assert run()=="3 - 1"
    assert match["score_source"]=="espn-ft"
    match["score"]="2 - 1"
    assert run()=="2 - 1"
