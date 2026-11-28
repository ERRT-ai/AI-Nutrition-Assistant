import json
from os import environ
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from chatbot_agent import build_context, build_graph
from nlp_api import app


MEAL = {
    "dish_name": "rice bowl",
    "dish_estimated_sodium_mg": 850,
    "dish_estimated_calories": 500,
    "ingredients": [{"name": "soy sauce", "estimated_sodium_mg": 480}],
}
PROFILE = {"age": 30, "gender": "female", "height_cm": 165, "weight_kg": 60, "goal": "maintain"}


def message(text: str, sources: list[str] | None = None) -> AIMessage:
    return AIMessage(content=json.dumps({
        "status": "answered", "answer": text, "source_ids": sources or [],
    }))


class ChatbotAgentTest(TestCase):
    def test_retries_wrong_unit_with_validation_feedback(self):
        model = Mock()
        model.invoke.side_effect = [message("This meal has 850 g sodium."), message("This meal has 850 mg sodium.")]
        context = build_context("What is the sodium?", "", MEAL, [])
        result = build_graph(model).invoke({"context": context, "fallback": "Template"})
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["attempts"], 2)
        self.assertIn("original units", model.invoke.call_args.args[0][1].content)
        self.assertEqual(result["answer"], "This meal has 850 mg sodium.")

    def test_falls_back_after_two_unsupported_citations(self):
        model = Mock()
        model.invoke.return_value = message("This meal has 850 mg sodium.", ["fake"])
        context = build_context("How much sodium?", "", MEAL, [])
        result = build_graph(model).invoke({"context": context, "fallback": "Template"})
        self.assertEqual(result["answer"], "Template")
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(model.invoke.call_count, 2)

    def test_unavailable_model_falls_back_without_retry(self):
        model = Mock()
        model.invoke.side_effect = TimeoutError
        context = build_context("Sodium?", "", MEAL, [])
        result = build_graph(model).invoke({"context": context, "fallback": "Template"})
        self.assertEqual(result["answer"], "Template")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(model.invoke.call_count, 1)

    def test_chat_turn_sends_prior_advice_and_preserves_meal(self):
        with patch("nlp_api.run_chatbot") as run:
            run.return_value = {
                "answer": "酱油估计贡献了 480 mg 的钠。", "status": "answered",
                "source_ids": [], "attempts": 1,
            }
            result = TestClient(app).post("/chat-turn", json={
                "user_text": "刚才为什么建议少放酱油？",
                "previous_meal_advice": "先少放酱油。",
                "meal": MEAL, "profile": PROFILE,
            }).json()
        self.assertTrue(result["ok"])
        self.assertEqual(result["meal"], MEAL)
        self.assertEqual(result["profile_updates"], {})
        self.assertTrue(result["meal_advice_reply"])
        context = run.call_args.args[0]
        self.assertEqual(context["previous_advice"], "先少放酱油。")
        self.assertEqual(context["meal"]["scope"], "single_meal")
        self.assertNotIn("profile", context)

    def test_profile_updates_use_existing_path(self):
        with patch("nlp_api.run_chatbot") as run:
            result = TestClient(app).post("/chat-turn", json={
                "user_text": "I am allergic to peanuts.",
                "meal": MEAL, "profile": PROFILE,
            }).json()
        self.assertTrue(result["ok"])
        self.assertIn("peanut", " ".join(result["profile"]["allergies"]))
        run.assert_not_called()

    def test_model_configuration_is_optional(self):
        with patch.dict(environ, {"PLATEWISE_CHAT_MODEL": ""}):
            result = TestClient(app).post("/chat-turn", json={
                "user_text": "How much sodium is in this meal?", "meal": MEAL, "profile": PROFILE,
            }).json()
        self.assertTrue(result["ok"])
        self.assertIn("850 mg", result["reply"])
        self.assertIsNone(result["chatbot"])
