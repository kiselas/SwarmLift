import json
import unittest

import insights
import test_agency


class InsightsTest(unittest.TestCase):
    # Reuse the relay's temporary database, test tokens and simulated job client.
    setUp = test_agency.AgencyTest.setUp
    api = test_agency.AgencyTest.api
    policy = test_agency.AgencyTest.policy
    report = test_agency.AgencyTest.report
    publish = test_agency.AgencyTest.publish
    owner_api = test_agency.AgencyTest.owner_api
    form = test_agency.AgencyTest.form
    create = test_agency.AgencyTest.create
    assign = test_agency.AgencyTest.assign
    pull = test_agency.AgencyTest.pull
    finish = test_agency.AgencyTest.finish
    delegate = test_agency.AgencyTest.delegate

    def test_owner_only_and_final_answer_only(self):
        self.assertEqual(self.owner_api("insights")["overall"]["runs"], 0)
        self.owner_api("insights?days=1", code=400)
        self.api(self.codex, "insights", code=403)
        lead = self.create("Lead")
        child = self.create("QA", lead)
        run = self.assign(lead)
        path = f"insights/{run}"
        vote = dict(revision=0, rating="accepted")
        self.owner_api(path, vote, 409)
        self.owner_api(path + "/result", code=404)
        self.delegate(self.pull(), child)
        self.finish(self.pull(), "Child secret")
        self.finish(self.pull(), "Manager reply")
        self.api(self.codex, path + "/result", code=403)
        self.api(self.claude, path, vote, 403)
        self.assertEqual(self.owner_api(path + "/result"), {"answer": "Manager reply\n\nCheck one"})
        summary = self.owner_api("insights?days=7")
        for text in ("Child secret", "Manager reply", "Note for", "Explain the problem", "Project"):
            self.assertNotIn(text, json.dumps(summary))
        self.assertEqual(summary["team"][0]["members"], [[lead, None], [child, lead]])
        self.assertEqual(summary["overall"]["starts"], 3)
        self.assertIsNone(summary["overall"]["cost_per_accepted_microusd"])
        self.owner_api(path, vote)
        self.assertEqual(self.owner_api("insights")["overall"]["cost_per_accepted_microusd"], 300)
        self.assertEqual(self.pull(), {})

    def test_revision_and_clear(self):
        path = "insights/" + str(self.assign(self.create("Lead")))
        self.finish(self.pull())
        for data in (dict(rating=[], revision=0), dict(rating="accepted", revision=True),
                     dict(rating="accepted", revision=0, extra=True), dict(rating="no", revision=0)):
            self.owner_api(path, data, 400)
        first = dict(rating="rework", revision=0)
        self.assertEqual(self.owner_api(path, first), dict(rating="rework", revision=1))
        self.assertEqual(self.owner_api(path, first)["revision"], 1)
        self.owner_api(path, dict(rating="accepted", revision=0), 409)
        self.owner_api(path, dict(rating="rejected", revision=1))
        self.assertEqual(self.owner_api("insights")["overall"]["rejected"], 1)
        self.owner_api(path, dict(rating=None, revision=2))
        self.owner_api(path, first, 409)
        entry, = self.owner_api("insights")["reviews"]
        self.assertEqual(entry["revision"], 3)
        self.assertIsNone(entry["rating"])
        self.assertEqual(self.pull(), {})


class ComparisonTest(unittest.TestCase):
    def test_attempts_and_mixed_providers(self):
        missions = [dict(id=1, lead=3, created=0, finished=25, status="done", rating="accepted", revision=1),
                    dict(id=2, lead=3, created=0, finished=5, status="failed", rating=None, revision=0)]
        turns = [dict(run=1, agent=3, parent=None), dict(run=1, agent=4, parent=3),
                 dict(run=2, agent=3, parent=None)]
        usage = json.dumps(dict(provider="openai", model="model-a", cost_microusd=10))
        other = json.dumps(dict(provider="anthropic", model="model-b", cost_microusd=20))
        spans = [dict(run=1, agent=3, stage="plan", queued=0, started=1, finished=5, attempt=1, usage=usage),
                 dict(run=1, agent=4, stage="work", queued=5, started=8, finished=10, attempt=1, usage=other),
                 dict(run=1, agent=4, stage="work", queued=10, started=20, finished=25, attempt=2, usage=other),
                 dict(run=2, agent=3, stage="work", queued=0, started=1, finished=5, attempt=1, usage=usage)]
        data = insights.aggregate(missions, turns, spans)
        self.assertEqual(len(data["team"]), 2)
        self.assertIn((("anthropic", "model-b"), ("openai", "model-a")),
                      [group["members"] for group in data["providers"]])
        self.assertEqual(data["stages"][0], dict(agent=4, stage="work", starts=2, repeats=1, wait=13, work=7))
        overall = data["overall"]
        self.assertEqual(overall["cost_per_accepted_microusd"], 60)
        self.assertEqual(overall["elapsed_median"], 15)
        self.assertEqual(overall["wait_median"], 2)
        self.assertEqual(overall["failed"], 1)
        spans[1]["usage"] = None
        self.assertIsNone(insights.aggregate(missions, turns, spans)["overall"]["cost_per_accepted_microusd"])
        spans[1]["usage"] = other
        missions[1]["status"] = "done"
        self.assertIsNone(insights.aggregate(missions, turns, spans)["overall"]["cost_per_accepted_microusd"])

    def test_malformed_usage(self):
        for raw in ("{", "null", "[]", '{"cost_microusd":true}', '{"cost_microusd":-1}'):
            self.assertEqual(insights.usage_fields(raw), (None, ("unknown", "")))
        for model in ("<script>", "sk-example", "SK-EXAMPLE", "https://internal", None, [], "a" * 100):
            raw = json.dumps(dict(model=model, provider="openai", cost_microusd=0))
            self.assertEqual(insights.usage_fields(raw), (0, ("openai", "")))
