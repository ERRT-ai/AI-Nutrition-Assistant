import unittest

from fastapi.testclient import TestClient

from nlp_api import app


PROFILE = {"age": 30, "gender": "female", "height_cm": 165, "weight_kg": 60, "goal": "maintain"}


class RecordQueryTest(unittest.TestCase):
    def setUp(self):
        self.api = TestClient(app)

    def turn(self, text, memory=None, **kwargs):
        response = self.api.post("/chat-turn", json={
            "user_text": text, "profile": PROFILE, "record_date": "2026-11-29",
            "record_memory": memory, **kwargs,
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_date_only_followup_inherits_both_metrics(self):
        first = self.turn("最近三天的糖和钠分别有多少？")
        self.assertEqual(first["record_query"], {
            "status": "ready", "start_date": "2026-11-27", "end_date": "2026-11-29",
            "metrics": ["sugar", "sodium"], "language": "zh",
        })
        second = self.turn("那昨天呢？", first["record_memory"])
        self.assertEqual(second["record_query"]["start_date"], "2026-11-28")
        self.assertEqual(second["record_query"]["end_date"], "2026-11-28")
        self.assertEqual(second["record_query"]["metrics"], ["sugar", "sodium"])

    def test_missing_fields_are_collected_across_turns(self):
        first = self.turn("已记录的钠总计多少？")
        self.assertEqual(first["record_query"]["status"], "clarify")
        self.assertEqual(first["record_query"]["missing"], ["period"])
        second = self.turn("昨天", first["record_memory"])
        self.assertEqual(second["record_query"]["metrics"], ["sodium"])
        self.assertIsNone(second["record_memory"]["pending_query"])

        first = self.turn("今天合计多少？")
        self.assertEqual(first["record_query"]["missing"], ["metrics"])
        second = self.turn("热量和糖", first["record_memory"])
        self.assertEqual(second["record_query"]["metrics"], ["calories", "sugar"])
        self.assertEqual(second["record_query"]["start_date"], "2026-11-29")

    def test_unsupported_period_does_not_inherit_prior_date(self):
        first = self.turn("今天查一下糖和钠")
        second = self.turn("那上个月的糖和钠呢？", first["record_memory"])
        self.assertEqual(second["record_query"]["status"], "clarify")
        self.assertEqual(second["record_query"]["missing"], ["period"])

    def test_independent_query_does_not_inherit_unrequested_metrics(self):
        first = self.turn("今天查一下糖和钠")
        second = self.turn("昨天记录的总数是多少？", first["record_memory"])
        self.assertEqual(second["record_query"]["missing"], ["metrics"])

    def test_unrelated_turns_delegate_and_clear_record_context(self):
        first = self.turn("今天查一下糖和钠")
        for text in ["那你喜欢糖吗？", "今天应该吃多少热量？", "今天为什么钠高？"]:
            with self.subTest(text=text):
                result = self.turn(text, first["record_memory"])
                self.assertNotIn("record_query", result)
                self.assertIsNone(result["record_memory"])

    def test_existing_write_flow_is_preserved(self):
        first = self.turn("今天查一下糖和钠")
        result = self.turn("I am allergic to peanuts.", first["record_memory"])
        self.assertNotIn("record_query", result)
        self.assertIn("peanut", result["profile"]["allergies"])

    def test_english_and_calendar_boundary(self):
        result = self.turn("How many calories did I log yesterday?", record_date="2026-01-01")
        self.assertEqual(result["record_query"], {
            "status": "ready", "start_date": "2025-12-31", "end_date": "2025-12-31",
            "metrics": ["calories"], "language": "en",
        })
