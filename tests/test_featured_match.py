from datetime import datetime, timedelta
import unittest

from src.featured_match import ISTANBUL, featured_match, render_featured_match


class FeaturedMatchTests(unittest.TestCase):
    def setUp(self):
        self.kickoff = datetime(2026, 12, 13, 19, tzinfo=ISTANBUL)
        self.fixture = {
            "match_id": "A", "date_time": "13.12.2026 19:00", "is_played": False,
        }
        self.fixtures = {"weeks": [{"matches": [self.fixture]}]}
        next_match = {**self.fixture, "week": 15, "home_team": "FENERBAHÇE A.Ş.",
                      "away_team": "TRABZONSPOR A.Ş.", "page_path": "match.html"}
        self.snapshot = {
            "generated_on": "2026-12-10", "n_sims_per_outcome": 8000, "page_path": "scenarios.html",
            "scenarios": [
                {"name": "Trabzonspor", "next_match": {**next_match, "is_home": False},
                 "baseline": {"champion": 0.6688}, "swing": 0.1569,
                 "outcomes": {"win": {"champion": 0.7475}, "draw": {"champion": 0.6484},
                              "loss": {"champion": 0.5906}}},
                {"name": "Fenerbahçe", "next_match": {**next_match, "is_home": True},
                 "baseline": {"champion": 0.0035}, "swing": 0.0087,
                 "outcomes": {"win": {"champion": 0.0092}, "draw": {"champion": 0.0024},
                              "loss": {"champion": 0.0005}}},
            ],
        }

    def select(self):
        return featured_match(self.snapshot, self.fixtures, self.kickoff - timedelta(minutes=1))

    def test_home_and_away_are_conditioned_on_the_same_result(self):
        match = self.select()
        self.assertEqual(match["focus"], "Trabzonspor")
        self.assertEqual(match["teams"][0]["options"], [0.0092, 0.0024, 0.0005])
        self.assertEqual(match["teams"][1]["options"], [0.5906, 0.6484, 0.7475])
        self.assertIn('data-chances="%59,1|%64,8|%74,8"', render_featured_match(match))

    def test_kickoff_played_or_rescheduled_match_is_not_offered(self):
        self.assertIsNone(featured_match(self.snapshot, self.fixtures, self.kickoff))
        self.fixture["is_played"] = True
        self.assertIsNone(self.select())
        self.fixture.update(is_played=False, date_time="14.12.2026 19:00")
        self.assertIsNone(self.select())
        self.assertEqual(render_featured_match(None), "")
